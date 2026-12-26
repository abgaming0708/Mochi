"""
app.py - MochiApp wires every module together.

Threads at a glance
-------------------
  main thread     : pywebview GUI loop (must be the main thread)
  media-loop      : asyncio loop for winrt (media.py)
  volume          : COM worker for pycaw (volume.py)
  data            : weather + prayer refresh loop
  housekeeping    : keeps windows on-screen when monitors change
  wake-watcher    : sleep/wake detection (power.py)
  show-event      : "second launch" listener (winutil.py)
  tray            : pystray message loop
  keyboard hook   : owned by the `keyboard` library

Every module is started inside its own try/except ("crash isolation"): if
hotkeys fail, music still works, and the failing card shows a small error.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import webview

from . import paths, person, prayer, startup, weather, winutil
from .api import Api
from .db import Database
from .features import FEATURES
from .modules import ModuleManager
from .notify import Notifier
from .bridge import Bridge
from .hotkeys import HotkeyService
from .island import IslandController, clean_settings
from .lyrics import LyricsService
from .logger import get_logger
from .media import MediaService
from .rhythm import Rhythm
from .place import Place
from .player import Player, clean_player
from .power import WakeWatcher
from .safety import ModuleStatus, start_thread
from .settings import Settings
from .tray import Tray
from .volume import VolumeService

log = get_logger("app")

MAIN_TITLE = "Mochi"
POPUP_TITLE = "Mochi Popup"
POPUP_SIZE = (660, 460)       # logical px: launcher / clipboard / quick-ask
MAIN_SIZE = (900, 600)
STARTUP_DELAY = 10.0         # seconds to wait after login before network work
WEATHER_EVERY = 30 * 60
PRAYER_EVERY = 6 * 3600
RETRY_AFTER_ERROR = 120


class MochiApp:
    def __init__(self, startup_launch: bool = False, quiet: bool = False) -> None:
        self.startup_launch = startup_launch
        self.quiet = quiet or startup_launch
        self.settings = Settings()
        self.status = ModuleStatus()
        self.bridge = Bridge()
        self.status.on_change(lambda snap: self.bridge.emit("modules", snap))
        self.api = Api(self)

        # v2+: database, notifications and the feature modules (timers, tools, AI...)
        try:
            self.db = Database()
        except Exception:
            log.exception("Database unavailable - using a temporary in-memory one")
            self.db = Database(":memory:")
        self.notifier = Notifier(is_dnd=lambda: bool(self.settings.get("dnd")),
                                 fallback=lambda t, b: self.tray.notify(t, b) if self.tray else None)
        self.modules = ModuleManager(self)
        for feature in FEATURES:
            self.modules.register(feature(self))

        self.media: MediaService | None = None
        self.volume: VolumeService | None = None
        self.hotkeys: HotkeyService | None = None
        self.tray: Tray | None = None
        self.wake: WakeWatcher | None = None
        self.lyrics: LyricsService | None = None
        self.show_listener: winutil.ShowEventListener | None = None
        self.quit_listener: winutil.ShowEventListener | None = None

        self.player = Player(self.settings, media=lambda: self.media,
                             emit=lambda state: self.bridge.emit("player", state),
                             toast=lambda title, body: self.notifier.toast(title, body, sound=False))
        self.island = IslandController(self)
        self.notifier.island = self.island.offer

        self.rhythm = Rhythm(lambda bars: self.bridge.send("main", "rhythm", bars),
                             visible=lambda: not self._quitting and self.bridge.is_active("main"))

        self.main_window = None
        self.popup_window = None
        self.popup_mode: str | None = None
        self._popup_prev_hwnd = 0
        self.main_visible = False
        self._quitting = False
        self._data_wakeup = threading.Event()
        self.place = Place(self.settings, self.bridge, self.request_data_refresh)
        self._last_volume_app = None
        self._lyrics_key: str | None = None
        self.window_mode = "normal"          # "normal" | "maximized" | "fullscreen"
        self._trust_ok, self._trust_checked_at = True, -10.0
        self._restore_rect: tuple[int, int, int, int] | None = None

    # ================================================================== run
    def run(self) -> int:
        # Pages are loaded straight from disk as file:// URLs. (A plain path would make
        # pywebview start a hidden web server on 127.0.0.1 - Mochi doesn't need one.)
        frontend = paths.resource("frontend")
        main_url = (frontend / "index.html").as_uri()
        bg = "#16131d" if self.settings.get("theme") == "dark" else "#f6f1f7"
        self.island.suppressed = self.quiet and self.settings.get("startup_mode") == "tray"

        self.main_window = webview.create_window(
            MAIN_TITLE, url=main_url, js_api=self.api,
            width=MAIN_SIZE[0], height=MAIN_SIZE[1], frameless=True, easy_drag=False,
            resizable=False, hidden=self.quiet, background_color=bg,
        )
        self._guard("island", self.island.create_window)
        # One hidden popup window shared by the launcher, clipboard history and quick-ask AI.
        # It's created up front so opening it is instant (show, don't create).
        self.popup_window = webview.create_window(
            POPUP_TITLE, url=(frontend / "popup.html").as_uri(), js_api=self.api,
            width=POPUP_SIZE[0], height=POPUP_SIZE[1], frameless=True, easy_drag=False,
            resizable=False, on_top=True, hidden=True, background_color="#1d1925", min_size=(300, 200),
        )
        self.bridge.attach("main", self.main_window)
        self.bridge.attach("popup", self.popup_window)
        self.bridge.set_active("popup", False)
        self.popup_window.events.loaded += lambda: self._guard("popup", self._on_popup_loaded)
        self.popup_window.events.closing += lambda: self._quitting
        self.bridge.set_active("main", not self.quiet)
        self.main_visible = not self.quiet

        w = self.main_window.events
        w.closing += self._on_main_closing
        w.loaded += lambda: self._guard("main-window", self._on_main_loaded)
        w.minimized += lambda: self.bridge.set_active("main", False)
        w.restored += lambda: self._main_is_back(self.main_visible)

        webview.start(self._after_gui_started, private_mode=True, debug=False)
        log.info("GUI loop ended")
        self._shutdown()
        return 0

    def pages_trusted(self) -> bool:
        """True if every Mochi window shows one of Mochi's own file:// pages.
        Checked (cached for 2 s) before every API call, so even if a window were somehow
        navigated to a website, that site could not use Mochi's Python API."""
        now = time.monotonic()
        if self._trust_ok and now - self._trust_checked_at < 2:   # only "all good" is cached
            return True
        from urllib.parse import unquote

        base = unquote(paths.resource("frontend").as_uri()).lower().rstrip("/") + "/"
        ok = True
        for w in (self.main_window, self.popup_window, self.island.window):
            try:
                url = w.get_current_url() if w is not None else None
            except Exception:
                url = None
            if url and not unquote(url).lower().startswith(base):
                log.error("SECURITY: window %r is showing %s", getattr(w, "title", "?"), url)
                ok = False
        self._trust_ok, self._trust_checked_at = ok, now
        return ok

    def _guard(self, name: str, fn, *args) -> Any:
        """Crash isolation: run fn, report failure for `name`, keep going."""
        try:
            result = fn(*args)
            if name in self.status.snapshot() and not self.status.snapshot()[name]["ok"]:
                self.status.set_ok(name)
            return result
        except Exception as e:
            log.exception("module %s failed", name)
            self.status.set_error(name, f"{type(e).__name__}: {e}")
            return None

    def _after_gui_started(self) -> None:
        """Runs on a worker thread once the GUI loop is up."""
        self._guard("startup", startup.ensure, bool(self.settings.get("launch_at_startup")))
        self._guard("tray", self._start_tray)
        self._guard("media", self._start_media)
        self._guard("lyrics", self._start_lyrics)
        self._guard("feature-modules", self.modules.start_enabled)
        self.bridge.emit("module_list", self.modules.listing())
        self._guard("hotkeys", self._start_hotkeys)
        self._guard("island", self.island.start)
        self._guard("power", self._start_wake_watcher)
        self._guard("single-instance", self._start_show_listener)
        start_thread("data", self._data_loop, status=self.status)
        start_thread("housekeeping", self._housekeeping_loop, status=self.status)

    # ============================================================== modules
    def _start_tray(self) -> None:
        self.tray = Tray({
            "show_main": self.show_main,
            "toggle_island": self.toggle_island,
            "play_pause": lambda: self.media_action("play_pause"),
            "next": lambda: self.media_action("next"),
            "previous": lambda: self.media_action("previous"),
            "quit": self.quit,
        }, is_island=lambda: self.island.wanted)
        self.tray.start()
        self.status.set_ok("tray")

    def _start_media(self) -> None:
        self.volume = VolumeService()
        self.media = MediaService(self._on_media_state, self._on_art, status=self.status)
        self.media.start()

    def _start_lyrics(self) -> None:
        def on_result(result: dict) -> None:
            self.bridge.emit("lyrics", result)
            if result.get("status") == "offline":
                # forget this track after a minute, so the next media update asks again
                key = result.get("key")
                threading.Timer(60, lambda: self._lyrics_key == key and setattr(self, "_lyrics_key", None)).start()

        self.lyrics = LyricsService(on_result)

    def _module_running(self, name: str):
        m = self.modules.get(name)
        return m if m and m.running else None

    def _in_thread(self, fn):
        """Hotkey callbacks must return fast: do the real work on a short-lived thread."""
        return lambda: threading.Thread(target=lambda: self._guard("hotkeys", fn), daemon=True).start()

    def _start_hotkeys(self) -> None:
        self.hotkeys = HotkeyService()
        warnings = self.hotkeys.start(self.settings.get("hotkeys") or {}, {
            "play_pause": lambda: self.media_action("play_pause"),
            "next": lambda: self.media_action("next"),
            "previous": lambda: self.media_action("previous"),
            "toggle_island": self._in_thread(self.toggle_island),
            "screenshot": self._in_thread(lambda: self._module_running("screenshot") and self._module_running("screenshot").capture()),
            "clipboard": self._in_thread(lambda: self._module_running("clipboard") and self.open_popup("clipboard")),
            "launcher": self._in_thread(lambda: self._module_running("launcher") and self.open_popup("launcher")),
            "ask": self._in_thread(lambda: self._module_running("ai") and self.open_popup("ask")),
            "talk": lambda: self._module_running("voice") and self._module_running("voice").hold(),
        }, suppress={"launcher", "talk"}, fallbacks={"toggle_island": "ctrl+alt+i", "talk": "ctrl+alt+j"})
        self.bridge.emit("hotkey_warnings", warnings)
        if warnings:
            self.status.set_error("hotkeys", "; ".join(warnings.values()))
        else:
            self.status.set_ok("hotkeys")

    def _start_wake_watcher(self) -> None:
        self.wake = WakeWatcher(self._on_wake)
        self.wake.start()

    def _start_show_listener(self) -> None:
        self.show_listener = winutil.ShowEventListener(self.show_main)
        self.show_listener.start()
        self.quit_listener = winutil.ShowEventListener(self.quit, winutil.QUIT_EVENT_NAME)
        self.quit_listener.start()

    # ================================================================ media
    def _on_media_state(self, state: dict) -> None:
        self.bridge.emit("media", state)
        self._guard("lyrics", self._maybe_fetch_lyrics, state)
        app_id = state.get("app_id")
        if app_id != self._last_volume_app:
            self._last_volume_app = app_id
            self._push_volume(app_id)

    def _maybe_fetch_lyrics(self, state: dict) -> None:
        """Ask for lyrics once per track (the key matches what the page computes)."""
        if state.get("status") == "idle" or not state.get("title"):
            if self._lyrics_key != "":
                self._lyrics_key = ""
                self.bridge.emit("lyrics", {"key": "", "status": "idle", "lines": [], "plain": ""})
            return
        key = f"{state['title']}|{state.get('artist', '')}"
        if key == self._lyrics_key or not self.lyrics:
            return
        if self.settings.get("lyrics_online") is False:   # privacy switch in Settings
            self._lyrics_key = key
            self.bridge.emit("lyrics", {"key": key, "status": "off", "lines": [], "plain": ""})
            return
        self._lyrics_key = key
        self.bridge.emit("lyrics", {"key": key, "status": "loading", "lines": [], "plain": ""})
        self.lyrics.request(key, state["title"], state.get("artist", ""), state.get("album", ""),
                            state.get("duration", 0))

    def _on_art(self, art: dict) -> None:
        self.bridge.emit("art", art)

    def _push_volume(self, app_id: str | None) -> None:
        if not app_id or not self.volume:
            self.bridge.emit("volume", {"app_id": app_id, "value": None})
            return
        threading.Thread(
            target=lambda: self.bridge.emit("volume", {"app_id": app_id, "value": self.volume.get(app_id)}),
            name="volume-read", daemon=True,
        ).start()

    def media_action(self, action: str, *args) -> None:
        if not self.media:
            return
        # play also opens Spotify / YouTube Music when nothing is running
        target = self.player if action == "play_pause" else self.media
        getattr(target, action)(*args)

    def set_volume(self, value: float) -> bool:
        if not self.media or not self.volume:
            return False
        return self.volume.set(self.media.current_app_id(), value)

    # ======================================================= weather/prayer
    def request_data_refresh(self) -> None:
        self._data_wakeup.set()

    def _data_loop(self) -> None:
        if self.startup_launch:
            # Don't compete with Windows for CPU/network right after login.
            self._data_wakeup.wait(STARTUP_DELAY)
        else:
            time.sleep(0.5)
        next_weather = next_prayer = 0.0
        prayer_day = None
        while not self._quitting:
            now = time.time()
            today = time.strftime("%Y-%m-%d")
            forced = self._data_wakeup.is_set()
            self._data_wakeup.clear()

            spot = self.place.spot()
            if spot is None:
                # The right prayer times or none: nothing is fetched or shown until we know where you are.
                for event in ("weather", "prayer"):
                    self.bridge.emit(event, {"waiting": True})
                next_weather = next_prayer = 0.0
                self._data_wakeup.wait()     # place.py wakes us with the answer
                continue

            if forced or now >= next_weather:
                w = self._guard("weather", weather.fetch, spot, self.place.name) or {"error": "unavailable"}
                self.bridge.emit("weather", w)
                next_weather = now + (RETRY_AFTER_ERROR if "error" in w else WEATHER_EVERY)

            if forced or now >= next_prayer or prayer_day != today:
                p = self._guard("prayer", prayer.fetch, self.settings.get("prayer"), spot) or {"error": "unavailable"}
                self.bridge.emit("prayer", p)
                prayer_day = today
                next_prayer = now + (RETRY_AFTER_ERROR if "error" in p else PRAYER_EVERY)

            self._data_wakeup.wait(30)  # checks the date every 30 s; wakes instantly when forced

    # ================================================================= wake
    def _on_wake(self, gap: float) -> None:
        log.info("Refreshing everything after wake")
        if self.media:
            self.media.recreate()
        self.request_data_refresh()
        self.bridge.emit("wake", {"gap": gap})
        for m in self.modules.modules.values():
            if m.running and hasattr(m, "on_wake_from_sleep"):
                self._guard(m.name, m.on_wake_from_sleep)
        self._guard("island", self.island.on_wake_from_sleep)

    # ============================================================== windows
    def _main_hwnd(self) -> int:
        return winutil.find_hwnd(MAIN_TITLE)

    def _bind_file_drop(self) -> None:
        """Files dropped on the window: give the real path to the hash checker.
        This also stops a dropped file from REPLACING the page (default browser behaviour)."""
        from webview.dom import DOMEventHandler

        def on_drop(event):
            files = (event.get("dataTransfer") or {}).get("files") or []
            path = files[0].get("pywebviewFullPath") if files else None
            m = self._module_running("hashes")
            if m:
                self._guard("hashes", m.on_drop, path)

        doc = self.main_window.dom.document
        doc.events.dragover += DOMEventHandler(lambda e: None, True, True, debounce=300)
        doc.events.drop += DOMEventHandler(on_drop, True, True)

    def _on_main_loaded(self) -> None:
        self._guard("file-drop", self._bind_file_drop)
        self._guard("place", self._let_page_find_place)
        hwnd = self._main_hwnd()
        if not hwnd:
            return
        winutil.round_corners(hwnd)
        self._restore_main_position(hwnd)

    def _let_page_find_place(self) -> None:
        """The page may ask Windows where you are once you said yes (place.js), without WebView2's own question."""
        from System import Action

        form = self.main_window.native

        def prepare():
            if not getattr(form, "mochi_place", False):
                form.mochi_place = True
                form.browser.webview.CoreWebView2.PermissionRequested += self._on_permission

        form.Invoke(Action(prepare))
        self.place.ready = True
        self.place.emit()

    def _on_permission(self, _sender, args) -> None:
        try:
            from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind as Kind, CoreWebView2PermissionState as State

            if args.PermissionKind != Kind.Geolocation:
                return
            # SECURITY: only for Mochi's own page on this disk, and only while you want to be found
            allowed = self.place.mode == "auto" and str(args.Uri).startswith("file:///")
            args.State = State.Allow if allowed else State.Deny
            args.SavesInProfile = False
        except Exception:
            log.exception("Could not answer the location question")

    def _restore_main_position(self, hwnd: int) -> None:
        saved = self.settings.get("window") or {}
        l, t, r, b = winutil.get_rect(hwnd)
        w, h = r - l, b - t
        x, y = saved.get("x"), saved.get("y")
        mode = saved.get("mode", "normal")
        if x is None or y is None or not winutil.is_on_screen((x, y, x + w, y + h)):
            x, y = winutil.center_in(winutil.primary_work_area(), w, h)
        winutil.move(hwnd, x, y)
        if mode in ("maximized", "fullscreen") and self.window_mode == "normal":
            self.set_window_mode(mode)  # reopen the way you left it

    def _save_main_position(self) -> None:
        hwnd = self._main_hwnd()
        if hwnd and self.main_visible and not winutil.is_minimized(hwnd):
            # remember the *normal* position, plus whether it was maximised/fullscreen
            l, t, _, _ = self._restore_rect if self.window_mode != "normal" and self._restore_rect \
                else winutil.get_rect(hwnd)
            self.settings.update({"window": {"x": l, "y": t, "mode": self.window_mode}})

    def _on_main_closing(self):
        """Alt+F4 / taskbar close: hide to tray instead (unless we're quitting)."""
        if self._quitting:
            return True
        threading.Timer(0.01, self.hide_main).start()  # can't hide from inside the event
        return False

    def show_main(self) -> None:
        self.main_visible = True
        self._main_is_back(True)
        self.main_window.show()
        self.main_window.restore()
        hwnd = self._main_hwnd()
        if hwnd:
            l, t, r, b = winutil.get_rect(hwnd)
            if not winutil.is_on_screen((l, t, r, b)):
                self._restore_main_position(hwnd)
            winutil.bring_to_front(hwnd)

    def _main_is_back(self, visible: bool) -> None:
        self.bridge.set_active("main", visible)
        if visible and self.media:
            self.media.refresh()              # the song may have moved on while Mochi was away

    def hide_main(self) -> None:
        self._save_main_position()
        self.main_visible = False
        self.bridge.set_active("main", False)
        self.main_window.hide()

    def set_window_mode(self, mode: str) -> None:
        """normal / maximized (fills the screen above the taskbar) / fullscreen (whole monitor).
        Done with Win32 directly: correct on scaled displays and on whichever monitor Mochi is."""
        if mode not in ("normal", "maximized", "fullscreen"):
            return
        hwnd = self._main_hwnd()
        if not hwnd or mode == self.window_mode:
            return
        if self.window_mode == "normal":
            self._restore_rect = winutil.get_rect(hwnd)
        if mode == "normal":
            l, t, r, b = self._restore_rect or winutil.get_rect(hwnd)
            if not winutil.is_on_screen((l, t, r, b)):
                l, t = winutil.center_in(winutil.primary_work_area(), r - l, b - t)
            winutil.move(hwnd, l, t, r - l, b - t)
        else:
            area = winutil.work_area_for(hwnd) if mode == "maximized" else winutil.monitor_rect_for(hwnd)
            l, t, r, b = area
            winutil.move(hwnd, l, t, r - l, b - t)
        winutil.round_corners(hwnd, rounded=(mode == "normal"))
        self.window_mode = mode
        log.info("Window mode -> %s", mode)
        self.bridge.emit("window_mode", {"mode": mode})

    def toggle_maximize(self) -> None:
        self.set_window_mode("normal" if self.window_mode == "maximized" else "maximized")

    def toggle_fullscreen(self) -> None:
        self.set_window_mode("normal" if self.window_mode == "fullscreen" else "fullscreen")

    def minimize_main(self) -> None:
        self.bridge.set_active("main", False)
        self.main_window.minimize()

    # ---------------------------------------------------------------- popup
    def _popup_hwnd(self) -> int:
        return winutil.find_hwnd(POPUP_TITLE)

    def _on_popup_loaded(self) -> None:
        hwnd = self._popup_hwnd()
        if hwnd:
            winutil.hide_from_taskbar(hwnd)
            winutil.round_corners(hwnd)

    def open_popup(self, mode: str) -> None:
        """Show the shared popup (launcher / clipboard / ask) centred on the active monitor."""
        if mode not in ("launcher", "clipboard", "ask"):
            raise ValueError(mode)
        self._popup_prev_hwnd = winutil.foreground_hwnd()
        hwnd = self._popup_hwnd()
        if hwnd:
            l, t, r, b = winutil.work_area_for(self._popup_prev_hwnd or hwnd)
            s = winutil.scale_for(hwnd)
            w, h = round(POPUP_SIZE[0] * s), round(POPUP_SIZE[1] * s)
            winutil.move(hwnd, l + (r - l - w) // 2, t + (b - t) // 5, w, h)
        self.popup_mode = mode
        self.bridge.set_active("popup", True)
        self.popup_window.show()
        if hwnd:
            winutil.bring_to_front(hwnd)
        self.popup_window.run_js(f"typeof Popup !== \"undefined\" && Popup.open({json.dumps(mode)})")

    def hide_popup(self) -> None:
        if self.popup_mode is None:
            return
        self.popup_mode = None
        self.bridge.set_active("popup", False)
        self.popup_window.hide()

    def paste_into_previous_window(self) -> None:
        """Clipboard history: put focus back where you were and press Ctrl+V for you."""
        prev = self._popup_prev_hwnd
        self.hide_popup()
        if prev:
            winutil.bring_to_front(prev, restore=False)
            time.sleep(0.15)
            import keyboard

            keyboard.send("ctrl+v")

    def toggle_island(self) -> None:
        """Ctrl+Alt+M, the title bar button and the tray menu."""
        self.island.toggle()

    def _housekeeping_loop(self) -> None:
        """Every 5 s: keep windows on a real monitor (monitor unplugged, DPI changed...)."""
        while not self._quitting:
            time.sleep(5)
            try:
                if self.main_visible:
                    hwnd = self._main_hwnd()
                    if hwnd and not winutil.is_minimized(hwnd) and not winutil.is_on_screen(winutil.get_rect(hwnd)):
                        log.info("Main window was off-screen; moving it back")
                        self._restore_main_position(hwnd)
            except Exception:
                log.debug("housekeeping tick failed", exc_info=True)

    # ============================================================= settings
    def public_settings(self) -> dict:
        s = self.settings.all()
        s["name_known"] = bool(person.clean_name(s["user_name"]))
        s["user_name"] = person.call_me(self.settings)
        s["location"] = {k: v for k, v in s["location"].items() if k in ("mode", "name")}   # the page needs no position
        s["startup_registered"] = startup.read_entry() is not None
        s["hotkey_warnings"] = self.hotkeys.warnings if self.hotkeys else {}
        s["hotkeys_used"] = self.hotkeys.used if self.hotkeys else {}
        s["monitors"] = [
            {"id": "primary", "name": "Main display"},
            *({"id": m["id"], "name": f"Display {i}  ({m['rect'][2] - m['rect'][0]}×{m['rect'][3] - m['rect'][1]})"}
              for i, m in enumerate(winutil.list_monitors(), 1)),
        ]
        s["logs_path"] = str(paths.logs_dir())
        return s

    def update_settings(self, patch: dict) -> dict:
        allowed = {"theme", "launch_at_startup", "startup_mode", "user_name", "welcomed", "show_lyrics", "dnd",
                   "show_mascot", "mascot_bedtime", "lan_auto_scan", "lyrics_online", "rhythm", "island", "player", "voice"}
        clean = {k: v for k, v in patch.items() if k in allowed}
        if "user_name" in clean:
            clean["user_name"] = person.clean_name(clean["user_name"])
        if "welcomed" in clean:
            clean["welcomed"] = bool(clean["welcomed"])
        if "island" in clean:
            clean["island"] = clean_settings(clean["island"])
        if "player" in clean:
            clean["player"] = clean_player(clean["player"])
        if "voice" in clean:
            clean["voice"] = {k: t(clean["voice"][k]) for k, t in (("speak", bool), ("voice", str)) if k in clean["voice"]}
        if "rhythm" in clean:
            clean["rhythm"] = bool(clean["rhythm"])
        self.settings.update(clean)
        if "launch_at_startup" in clean:
            self._guard("startup", startup.ensure, bool(clean["launch_at_startup"]))
        result = self.public_settings()
        self.bridge.emit("settings", result)
        return result

    # ================================================================= quit
    def quit(self) -> None:
        if self._quitting:
            return
        log.info("Quitting")
        self._save_main_position()
        self._quitting = True
        self._data_wakeup.set()
        self.bridge.close()                  # from here on nobody may wait for a page that's going away
        self.modules.get("voice").cancel()   # closes the microphone if you're talking right now
        self.rhythm.set(False)
        self.island.stop()
        self.player.stop()
        for window in (self.popup_window, self.island.window, self.main_window):
            try:
                if window is not None:
                    window.destroy()
            except Exception:
                pass

    def _shutdown(self) -> None:
        self._quitting = True
        for name, fn in (
            ("hotkeys", lambda: self.hotkeys and self.hotkeys.stop()),
            ("media", lambda: self.media and self.media.stop()),
            ("volume", lambda: self.volume and self.volume.shutdown()),
            ("tray", lambda: self.tray and self.tray.stop()),
            ("lyrics", lambda: self.lyrics and self.lyrics.stop()),
            ("feature-modules", self.modules.stop_all),
            ("db", self.db.close),
            ("power", lambda: self.wake and self.wake.stop()),
            ("show-event", lambda: self.show_listener and self.show_listener.stop()),
            ("quit-event", lambda: self.quit_listener and self.quit_listener.stop()),
        ):
            try:
                fn()
            except Exception:
                log.debug("shutdown of %s failed", name, exc_info=True)
