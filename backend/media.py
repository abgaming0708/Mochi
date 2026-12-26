"""
media.py - read & control whatever is playing on Windows (Spotify, YouTube in
Chrome/Edge, ...) through the Global System Media Transport Controls (GSMTC),
the same API that powers the volume flyout's media card.

How it works
------------
* A background thread runs its own asyncio loop (winrt calls are async).
* We subscribe to winrt EVENTS (session changed, media properties changed,
  playback changed, timeline changed). Events arrive on random COM threads,
  so handlers only do `loop.call_soon_threadsafe(self._poke)`.
* `_poke()` sets a flag; one refresher task debounces bursts of events and
  then reads the full state once, pushing it to `on_state(dict)`.
* A slow heartbeat (every 3 s) does a couple of cheap sync calls to notice
  things events miss, and recreates the session manager if it broke (e.g.
  explorer.exe restarted). No heavy polling.

Everything that talks to winrt is inside try/except: a broken session can
make the card show "idle", but it can never crash Mochi.
"""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
from concurrent.futures import Future
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from . import colors
from .logger import get_logger
from .safety import ModuleStatus, asyncio_exception_handler

log = get_logger("media")

# GSMTC playback status numbers (GlobalSystemMediaTransportControlsSessionPlaybackStatus)
STATUS_CLOSED, STATUS_OPENED, STATUS_CHANGING, STATUS_STOPPED, STATUS_PLAYING, STATUS_PAUSED = range(6)

HEARTBEAT_SECONDS = 3.0
DEBOUNCE_SECONDS = 0.12
ART_RECHECKS = (0.6, 1.6, 4.0, 9.0)  # seconds after a new song: look at its picture again
IDLE_RECREATE_SECONDS = 60.0  # while nothing plays, rebuild the manager this often

BROWSERS = {
    "chrome": "Chrome",
    "msedge": "Edge",
    "edge": "Edge",
    "firefox": "Firefox",
    "brave": "Brave",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
}

UNSET = ("<unset>",)  # "we have never published anything yet"

IDLE_STATE: dict[str, Any] = {
    "status": "idle",
    "title": "",
    "artist": "",
    "album": "",
    "app_id": "",
    "source": {"kind": "none", "name": ""},
    "position": 0.0,
    "duration": 0.0,
    "sampled_at": 0,
    "art_id": None,
}


# --------------------------------------------------------------------------- #
# Pure helpers (easy to unit-test, no winrt needed)
# --------------------------------------------------------------------------- #
def classify_source(app_id: str) -> dict[str, str]:
    """
    Turn a session's AppUserModelID into a badge.
      "Spotify.exe" / "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify" -> Spotify
      "Chrome" / "chrome.exe" / "MSEdge"                              -> YouTube (browser)
    Windows only tells us WHICH APP plays, not which website, so any browser
    session is shown as YouTube with the browser name next to it.
    """
    low = (app_id or "").lower()
    if not low:
        return {"kind": "none", "name": ""}
    if "spotify" in low:
        return {"kind": "spotify", "name": "Spotify"}
    for key, nice in BROWSERS.items():
        if key in low:
            return {"kind": "youtube", "name": f"YouTube · {nice}"}
    # "Something.exe" -> "Something";  "Pkg_123!App" -> "App"
    name = app_id.split("!")[-1].split("\\")[-1]
    if name.lower().endswith(".exe"):
        name = name[:-4]
    return {"kind": "other", "name": name[:24] or "Media"}


def status_name(code: int, previous: str = "paused") -> str:
    if code == STATUS_PLAYING:
        return "playing"
    if code == STATUS_CHANGING:  # between tracks - keep showing what we had
        return previous if previous != "idle" else "paused"
    return "paused"


def pick_session(current: Any, sessions: list[Any], status_of: Callable[[Any], int]) -> Any:
    """
    Windows' "current" session is usually right, but if it's paused while
    another app is actually playing, prefer the one that's playing.
    """
    def safe_status(s):
        try:
            return status_of(s)
        except Exception:
            return -1

    if current is not None and safe_status(current) == STATUS_PLAYING:
        return current
    for s in sessions:
        if safe_status(s) == STATUS_PLAYING:
            return s
    return current if current is not None else (sessions[0] if sessions else None)


def to_seconds(value: Any) -> float:
    """winrt TimeSpan arrives as datetime.timedelta (or int ticks in some builds)."""
    if value is None:
        return 0.0
    if hasattr(value, "total_seconds"):
        return max(0.0, value.total_seconds())
    return max(0.0, float(value) / 10_000_000)  # 100-ns ticks


def live_position(position: float, duration: float, last_updated: Any, playing: bool,
                  now: datetime | None = None) -> float:
    """
    The timeline is only reported occasionally; if music is playing, add the
    time that passed since the last report. Bad timestamps (Chrome sometimes
    sends year 1601) are ignored instead of producing silly positions.
    """
    pos = position
    if playing and isinstance(last_updated, datetime):
        now = now or datetime.now(timezone.utc)
        lu = last_updated if last_updated.tzinfo else last_updated.replace(tzinfo=timezone.utc)
        drift = (now - lu).total_seconds()
        if 0 <= drift < 6 * 3600:
            pos += drift
    if duration > 0:
        pos = min(pos, duration)
    return max(0.0, pos)


# --------------------------------------------------------------------------- #
# The service
# --------------------------------------------------------------------------- #
async def _default_manager_factory():
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    return await Manager.request_async()


async def _read_thumbnail(thumb_ref) -> bytes | None:
    """IRandomAccessStreamReference -> raw image bytes."""
    from winrt.windows.storage.streams import Buffer, InputStreamOptions

    stream = await thumb_ref.open_read_async()
    try:
        size = int(stream.size)
        if size <= 0 or size > 10_000_000:
            return None
        buf = Buffer(size)
        result = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
        return bytes(result)
    finally:
        try:
            stream.close()
        except Exception:
            pass


class MediaService:
    def __init__(
        self,
        on_state: Callable[[dict], None],
        on_art: Callable[[dict], None],
        status: ModuleStatus | None = None,
        manager_factory: Callable[[], Awaitable[Any]] = _default_manager_factory,
        thumbnail_reader: Callable[[Any], Awaitable[bytes | None]] = _read_thumbnail,
        heartbeat: float = HEARTBEAT_SECONDS,
    ) -> None:
        self.on_state = on_state
        self.on_art = on_art
        self.status = status
        self._factory = manager_factory
        self._read_thumb = thumbnail_reader
        self._heartbeat_s = heartbeat

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake: asyncio.Event | None = None

        self._manager = None
        self._manager_tokens: list[tuple[str, Any]] = []
        self._session = None
        self._session_tokens: list[tuple[str, Any]] = []
        self._session_app = ""

        self.state: dict[str, Any] = dict(IDLE_STATE)
        self._track: tuple | None = None            # (app, title, artist) we're showing
        self._art_id: str | None = None             # which picture was sent last
        self._art_due = False                       # look at the picture on the next refresh
        self._art_timers: list = []
        self._report: tuple | None = None           # the player's last position report...
        self._report_seen = datetime.now(timezone.utc)   # ...and when we first saw it
        self._last_sig: tuple | None = UNSET  # forces the very first state to be published
        self._idle_since = time.monotonic()
        self.refresh_count = 0  # handy for tests and the stress script

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="media-loop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._loop:
            self._loop.call_soon_threadsafe(lambda: None)

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._loop.set_exception_handler(asyncio_exception_handler)
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        except Exception:
            log.exception("media loop died")
            self._set_error("Media loop stopped")
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    async def _main(self) -> None:
        self._wake = asyncio.Event()
        refresher = asyncio.create_task(self._refresher())
        while not self._stop.is_set():
            await self._heartbeat()
            await asyncio.sleep(self._heartbeat_s)
        refresher.cancel()
        await self._drop_manager()

    # ------------------------------------------------------- thread-safe API
    def _submit(self, coro) -> Future | None:
        if not self._loop or self._loop.is_closed():
            coro.close()
            return None
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def play_pause(self) -> None:
        self._submit(self._command("try_toggle_play_pause_async"))

    def pause_all(self, timeout: float = 5.0) -> None:
        """Silence everything that plays (before another song is opened). Not for the media loop."""
        future = self._submit(self._pause_all())
        if future:
            try:
                future.result(timeout)
            except Exception:
                log.warning("pause_all failed", exc_info=True)

    async def _pause_all(self) -> None:
        await self._ensure_manager()
        for session in list(self._manager.get_sessions()):
            if int(session.get_playback_info().playback_status) == STATUS_PLAYING:
                await session.try_pause_async()
        self._poke()

    def play_source(self, kind: str, timeout: float = 5.0, press: bool = True) -> str:
        """Press play on this source ("spotify"/"youtube"; see classify_source) and pause the others.
        Returns "none" (it isn't open), "waiting" (asked it to play) or "playing".
        press=False only looks: a new page starts by itself, and "play" could wake up an older one.
        Blocks for a moment: call it from a worker thread, never from the media loop."""
        future = self._submit(self._play_source(kind, press))
        if future is None:
            return "none"
        try:
            return future.result(timeout)
        except Exception:
            log.warning("play_source(%s) failed", kind, exc_info=True)
            return "waiting"             # unknown: the caller asks again

    async def _play_source(self, kind: str, press: bool = True) -> str:
        await self._ensure_manager()
        ours, others = [], []
        for session in list(self._manager.get_sessions()):
            playing = int(session.get_playback_info().playback_status) == STATUS_PLAYING
            if classify_source(session.source_app_user_model_id)["kind"] == kind:
                ours.append((playing, session))
            elif playing:
                others.append(session)
        if not ours:
            return "none"
        if not any(playing for playing, _ in ours):
            if press:
                await ours[0][1].try_play_async()
                self._poke()
            return "waiting"
        for session in others:           # only now, so there's no silence if ours won't start
            await session.try_pause_async()
        self._poke()
        return "playing"

    def next(self) -> None:
        self._submit(self._command("try_skip_next_async"))

    def previous(self) -> None:
        self._submit(self._command("try_skip_previous_async"))

    def seek(self, seconds: float) -> None:
        ticks = int(max(0.0, float(seconds)) * 10_000_000)
        self._submit(self._command("try_change_playback_position_async", ticks))

    def recreate(self) -> None:
        """Throw away the session manager and build a new one (wake from sleep, errors)."""
        self._submit(self._drop_manager_and_refresh())

    def current_app_id(self) -> str:
        return self.state.get("app_id", "")

    # ------------------------------------------------------------ internals
    def _poke(self) -> None:
        """Called (on our loop) whenever *anything* might have changed."""
        if self._wake is not None:
            self._wake.set()

    def _poke_threadsafe(self, *_args) -> None:
        """winrt event handler: runs on a random COM thread."""
        loop = self._loop
        if loop and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._poke)
            except RuntimeError:
                pass  # loop shutting down

    async def _refresher(self) -> None:
        while True:
            await self._wake.wait()
            await asyncio.sleep(DEBOUNCE_SECONDS)  # merge bursts of events
            self._wake.clear()
            try:
                await self._refresh()
            except Exception:
                log.exception("refresh failed")

    async def _command(self, method: str, *args) -> None:
        try:
            await self._ensure_manager()
            session = self._choose_session()
            if session is None:
                return
            await getattr(session, method)(*args)
        except Exception:
            log.exception("media command %s failed", method)
        self._poke()

    async def _ensure_manager(self) -> None:
        if self._manager is not None:
            return
        self._manager = await self._factory()
        self._manager_tokens = []
        for event in ("current_session_changed", "sessions_changed"):
            try:
                token = getattr(self._manager, f"add_{event}")(self._poke_threadsafe)
                self._manager_tokens.append((event, token))
            except Exception:
                log.exception("Could not subscribe to %s", event)
        log.info("Media session manager ready")
        if self.status:
            self.status.set_ok("media")

    async def _drop_manager(self) -> None:
        self._detach_session()
        if self._manager is not None:
            for event, token in self._manager_tokens:
                try:
                    getattr(self._manager, f"remove_{event}")(token)
                except Exception:
                    pass
        self._manager = None
        self._manager_tokens = []

    async def _drop_manager_and_refresh(self) -> None:
        log.info("Recreating media session manager")
        await self._drop_manager()
        self._last_sig = UNSET
        self._poke()

    def _choose_session(self):
        m = self._manager
        if m is None:
            return None
        current = m.get_current_session()
        try:
            sessions = list(m.get_sessions())
        except Exception:
            sessions = []
        return pick_session(current, sessions, lambda s: int(s.get_playback_info().playback_status))

    def _attach_session(self, session) -> None:
        """Subscribe to the per-session events of the session we are showing."""
        app = session.source_app_user_model_id if session else ""
        if session is not None and app == self._session_app and self._session is not None:
            return
        self._detach_session()
        self._session, self._session_app = session, app
        if session is None:
            return
        for event in ("media_properties_changed", "playback_info_changed", "timeline_properties_changed"):
            try:
                handler = self._on_properties if event == "media_properties_changed" else self._poke_threadsafe
                token = getattr(session, f"add_{event}")(handler)
                self._session_tokens.append((event, token))
            except Exception:
                log.debug("subscribe %s failed", event, exc_info=True)
        log.info("Now following media session: %s", app)

    def _detach_session(self) -> None:
        if self._session is not None:
            for event, token in self._session_tokens:
                try:
                    getattr(self._session, f"remove_{event}")(token)
                except Exception:
                    pass
        self._session, self._session_tokens, self._session_app = None, [], ""

    async def _heartbeat(self) -> None:
        """Cheap check every few seconds; also our self-healing point."""
        try:
            await self._ensure_manager()
            session = self._choose_session()
            if session is None:
                sig = None
                if time.monotonic() - self._idle_since > IDLE_RECREATE_SECONDS:
                    # A manager can go stale (explorer.exe restart). Rebuilding is cheap.
                    self._idle_since = time.monotonic()
                    await self._drop_manager()
            else:
                info = session.get_playback_info()
                tl = session.get_timeline_properties()
                sig = (session.source_app_user_model_id, int(info.playback_status),
                       str(getattr(tl, "last_updated_time", "")))
            if sig != self._last_sig:
                self._poke()
        except Exception as e:
            log.warning("media heartbeat failed (%s); will recreate manager", e)
            self._set_error("Reconnecting to Windows media…")
            await self._drop_manager()
            self._poke()

    async def _refresh(self) -> None:
        self.refresh_count += 1
        await self._ensure_manager()
        session = self._choose_session()
        self._attach_session(session)

        if session is None:
            self._last_sig = None
            if self.state.get("status") != "idle":
                self._idle_since = time.monotonic()
            self._track = None
            self._publish(dict(IDLE_STATE))
            return

        app_id = session.source_app_user_model_id or ""
        props = await session.try_get_media_properties_async()
        info = session.get_playback_info()
        tl = session.get_timeline_properties()
        code = int(info.playback_status)
        self._last_sig = (app_id, code, str(getattr(tl, "last_updated_time", "")))

        status = status_name(code, self.state.get("status", "paused"))
        duration = to_seconds(getattr(tl, "end_time", None)) - to_seconds(getattr(tl, "start_time", None))

        title = (props.title or "") if props else ""
        artist = (props.artist or "") if props else ""
        album = (props.album_title or "") if props else ""
        thumb = getattr(props, "thumbnail", None) if props else None

        track = (app_id, title, artist)
        if track != self._track:
            self._track, self._art_due = track, True
            self._recheck_art_later()
        position = live_position(to_seconds(tl.position), duration, self._report_time(tl, *track, code),
                                 status == "playing")
        sampled_at = int(time.time() * 1000)          # before the picture: reading it takes a moment
        if self._art_due:
            self._art_due = False
            await self._update_art(thumb)

        self._publish({
            "status": status,
            "title": title,
            "artist": artist,
            "album": album,
            "app_id": app_id,
            "source": classify_source(app_id),
            "position": round(position, 2),
            "duration": round(duration, 2),
            "sampled_at": sampled_at,
            "art_id": self._art_id,
        })
        if self.status:
            self.status.set_ok("media")

    def _report_time(self, tl, *what) -> datetime:
        """When the player reported this position. Some browsers send a nonsense time (year 1601):
        then it's the moment we first saw this report, or the song would keep jumping back."""
        updated = getattr(tl, "last_updated_time", None)
        report = (*what, str(tl.position), str(updated))
        if report != self._report:
            self._report, self._report_seen = report, datetime.now(timezone.utc)
        ok = isinstance(updated, datetime) and updated.year >= 2000
        return updated if ok else self._report_seen

    def _recheck_art_later(self) -> None:
        """Players publish a new title first and its picture a moment later (until then Windows
        still hands out the PREVIOUS song's cover). So look again a few times."""
        def look() -> None:
            self._art_due = True
            self._poke()

        for timer in self._art_timers:
            timer.cancel()
        self._art_timers = [self._loop.call_later(s, look) for s in ART_RECHECKS] if self._loop else []

    def _on_properties(self, *_args) -> None:
        """winrt event: title, artist or picture changed."""
        self._art_due = True
        self._poke_threadsafe()

    def refresh(self) -> None:
        """Look at the player again now (a Mochi window came back on screen)."""
        self._poke_threadsafe()

    async def _update_art(self, thumb) -> None:
        """Send the cover if it's a different picture. Its id comes from the picture itself, so a
        late picture gets a new id and two songs from one album share one."""
        data = None
        if thumb is not None:
            try:
                data = await asyncio.wait_for(self._read_thumb(thumb), timeout=3)
            except Exception:
                log.debug("thumbnail read failed", exc_info=True)
        art_id = hashlib.md5(data, usedforsecurity=False).hexdigest()[:12] if data else "none"
        if art_id == self._art_id:
            return
        self._art_id = art_id
        url, accent = None, colors.DEFAULT_ACCENT
        if data:
            # Pillow work is CPU-bound: keep it off the event loop.
            loop = asyncio.get_running_loop()
            url = await loop.run_in_executor(None, colors.art_to_data_url, data)
            accent = colors.pastelize(await loop.run_in_executor(None, colors.dominant_color, data))
        try:
            self.on_art({"id": art_id, "url": url, "accent": list(accent)})
        except Exception:
            log.exception("on_art callback failed")

    def _publish(self, state: dict) -> None:
        self.state = state
        try:
            self.on_state(state)
        except Exception:
            log.exception("on_state callback failed")

    def _set_error(self, msg: str) -> None:
        if self.status:
            self.status.set_error("media", msg)
