"""
player.py - opens Spotify or YouTube Music for you and starts the music.

    play_pause()        something is open -> normal play/pause; nothing open -> start(your choice)
    start("spotify")    the Spotify / YouTube buttons
    play_song("...")    finds a song on YouTube's normal search page and opens it in YouTube Music

No Spotify or YouTube web API and no login: we open the app exactly like you would, wait until
it shows up in Windows' media controls (media.py), and press "play" there.
  * Spotify       "spotify:" link -> the desktop app. It continues where you stopped.
  * YouTube Music the installed app if there is one (sound may start by itself in installed web
                  apps), otherwise your default browser. The link decides what plays; the default
                  is your personal "My Supermix".
A page that is minimised doesn't start playing, so the window is opened normally and only
minimised once the music runs ("tidy" setting).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import winreg
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import requests

from . import winutil
from .logger import get_logger

log = get_logger("player")

NAMES = {"spotify": "Spotify", "youtube": "YouTube Music"}
SUPERMIX = "https://music.youtube.com/watch?list=RDTMAK5uy_kset8DisdE7LSD4TNjEVvrKRTmG7a56sY"
YOUTUBE_HOSTS = {"music.youtube.com", "www.youtube.com", "youtube.com", "youtu.be"}
BROWSER_EXES = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe"}
START_TIMEOUT = 45.0     # a cold Spotify start took 15 s
RETRY_AFTER = 15.0       # YouTube normally plays within 5 s; if its page got stuck, open it once more
POLL = 1.0
TIDY_DELAY = 1.5         # let the player settle before its window is minimised
TIDY_WATCH = 8.0         # Spotify's window can show up after its music: look for it this long


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #
def clean_youtube_url(text: str) -> str:
    """Only https links to YouTube are ever opened. Empty = back to the default mix."""
    text = (text or "").strip()
    if not text:
        return ""
    if any(c.isspace() or c in "\"'<>" or ord(c) < 32 for c in text) or len(text) > 500:
        raise ValueError("That doesn't look like a YouTube link")
    parts = urlsplit(text)
    if parts.scheme != "https" or parts.netloc.lower() not in YOUTUBE_HOSTS:
        raise ValueError("Please paste a link that starts with https://music.youtube.com or https://www.youtube.com")
    return text


def first_video(page: str) -> tuple[str, str] | None:
    """(id, title) of the first normal result on YouTube's search page. Adverts have other names."""
    m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})".{0,4000}?"title":\{"runs":\[\{"text":("(?:[^"\\]|\\.){1,300}")', page, re.S)
    if not m:
        return None
    try:
        return m[1], json.loads(m[2])
    except ValueError:
        return m[1], ""


def find_song(query: str) -> tuple[str, str] | None:
    """Reads the page your browser would show. No login, no key; YouTube sees only the search words."""
    r = requests.get("https://www.youtube.com/results", params={"search_query": query[:200]},
                     headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}, timeout=(5, 10))
    r.raise_for_status()
    return first_video(r.text)


def clean_player(patch: dict) -> dict:
    """Check what the Settings page sends."""
    out: dict = {}
    if patch.get("default") in NAMES:
        out["default"] = patch["default"]
    if "tidy" in patch:
        out["tidy"] = bool(patch["tidy"])
    if "youtube_url" in patch:
        out["youtube_url"] = clean_youtube_url(str(patch["youtube_url"]))
    return out


def web_app_command(target: str, arguments: str, url: str) -> list[str] | None:
    """The command that opens an installed web app (Brave/Chrome/Edge shortcut) at `url`."""
    app_id = re.search(r"--app-id=([a-p]{32})(?=\s|$)", arguments)
    if not app_id or not re.fullmatch(r"(chrome|msedge|brave)(_proxy)?\.exe", Path(target).name.lower()):
        return None
    profile = re.search(r'--profile-directory=(?:"([^"]+)"|(\S+))', arguments)
    command = [target]
    if profile:
        command.append(f"--profile-directory={profile.group(1) or profile.group(2)}")
    return [*command, f"--app-id={app_id.group(1)}", f"--app-launch-url-for-shortcuts-menu-item={url}"]


# --------------------------------------------------------------------------- #
# Windows side (replaced by a fake in the tests)
# --------------------------------------------------------------------------- #
class Launcher:
    in_app = False                           # did the last YouTube link open in its own app window?

    def installed(self, source: str) -> bool:
        if source != "spotify":
            return True                      # any browser will do
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "spotify"))
            return True
        except OSError:
            return False

    def open(self, source: str, url: str) -> None:
        if source == "spotify":
            os.startfile("spotify:")  # noqa: S606 - fixed link, opens the Spotify app
            return
        command = self._youtube_music_app(url) if urlsplit(url).netloc == "music.youtube.com" else None
        self.in_app = bool(command)
        if command:
            subprocess.Popen(command, close_fds=True)  # noqa: S603 - the user's own shortcut, no shell
        else:
            os.startfile(url)  # noqa: S606 - checked by clean_youtube_url

    def _youtube_music_app(self, url: str) -> list[str] | None:
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            shell = comtypes.client.CreateObject("WScript.Shell", dynamic=True)
            for base in (os.environ.get("APPDATA"), os.environ.get("PROGRAMDATA")):
                folder = Path(base or "") / "Microsoft/Windows/Start Menu/Programs"
                for link in folder.rglob("YouTube Music*.lnk") if base and folder.is_dir() else ():
                    shortcut = shell.CreateShortcut(str(link))
                    command = web_app_command(shortcut.TargetPath, shortcut.Arguments, url)
                    if command and Path(command[0]).is_file():
                        return command
        except Exception:
            log.warning("Couldn't look for the YouTube Music app; using the browser", exc_info=True)
        return None

    def windows(self, source: str) -> dict[int, bool]:
        """{window: is it minimised} of the player. In a browser only windows showing YouTube
        count, so your other browser windows are never touched."""
        if source == "spotify":
            found = list(winutil.windows_of({"spotify.exe"}))
        else:
            found = [h for h, title in winutil.windows_of(BROWSER_EXES).items() if "YouTube" in title]
        return {h: winutil.is_minimized(h) for h in found}

    def restore(self, hwnd: int) -> None:
        winutil.show_no_activate(hwnd, True)

    def close(self, hwnd: int) -> None:
        winutil.close_window(hwnd)

    def minimize(self, hwnd: int) -> None:
        winutil.minimize(hwnd)


@dataclass
class Player:
    settings: object
    media: Callable[[], object]              # returns the MediaService (or None)
    emit: Callable[[dict], None]             # -> "player" event for the pages
    toast: Callable[[str, str], None]
    launcher: Launcher = field(default_factory=Launcher)
    find: Callable[[str], tuple[str, str] | None] = find_song
    timeout: float = START_TIMEOUT
    retry_after: float = RETRY_AFTER
    poll: float = POLL
    tidy_delay: float = TIDY_DELAY
    tidy_watch: float = TIDY_WATCH

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._job: tuple[str, threading.Event] | None = None      # (source, cancel)
        self._song_windows: set[int] = set()                      # app windows opened for one song

    # ------------------------------------------------------------- commands
    def play_pause(self) -> None:
        media = self.media()
        if media is None:
            return
        if media.state.get("status", "idle") != "idle":
            media.play_pause()
        else:
            self.start(self._default())

    def _default(self) -> str:
        choice = self._cfg().get("default", "spotify")
        # Spotify chosen but not installed: YouTube always works
        return choice if choice in NAMES and self.launcher.installed(choice) else "youtube"

    def _cfg(self) -> dict:
        return self.settings.get("player") or {}

    def play_song(self, query: str) -> str:
        """Find it and start it. Returns the title; the music follows a few seconds later."""
        query = " ".join(str(query).split())
        if not query:
            raise ValueError("Which song?")
        try:
            found = self.find(query)
        except requests.RequestException:
            log.warning("YouTube search failed", exc_info=True)
            raise ValueError("I can't reach YouTube right now.") from None
        if not found:
            raise ValueError("I couldn't find that on YouTube.")
        self.start("youtube", f"https://music.youtube.com/watch?v={found[0]}")
        return found[1].split("|")[0].strip() or query      # "Song | Film | Singer | ..." is a lot to say

    def start(self, source: str, song: str | None = None) -> None:
        """Play from this source, opening it first if needed. Returns at once.
        `song` = a link that must be opened, even if the player is already open."""
        if source not in NAMES:
            raise ValueError(f"unknown player {source!r}")
        with self._lock:
            if self._job:
                if self._job[0] == source and not song:
                    return                   # already on it: a second click must not open it twice
                self._job[1].set()           # changed your mind: forget the other one
            cancel = threading.Event()
            self._job = (source, cancel)
        threading.Thread(target=self._run, args=(source, cancel, song), name="player-start", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            if self._job:
                self._job[1].set()

    # ------------------------------------------------------------- the work
    def _run(self, source: str, cancel: threading.Event, song: str | None = None) -> None:
        error, before = "", None
        try:
            error, before = self._open_and_play(source, cancel, song)
        except Exception:
            log.exception("Starting %s failed", source)
            error = f"{NAMES[source]} couldn't be opened"
        with self._lock:
            if self._job is None or self._job[1] is not cancel:
                return                       # a newer request took over: it reports from now on
            self._job = None
        if error:
            log.warning("%s", error)
            self.toast("No music yet", error)
        self.emit({"source": source, "phase": "error" if error else "idle", "message": error})
        if song and before is not None and not error:
            self._replace_song_window(source, before)
        if before is not None and not error and self._cfg().get("tidy", True):
            try:
                self._tidy(source, before)
            except Exception:
                log.exception("Couldn't minimise %s", source)

    def _open_and_play(self, source: str, cancel: threading.Event, song: str | None = None) -> tuple[str, dict | None]:
        """Returns (a friendly error or "", the windows from before if we opened the player)."""
        name = NAMES[source]
        media = self.media()
        if media is None:
            return "Windows' media controls aren't ready yet", None
        self.emit({"source": source, "phase": "opening", "message": f"Opening {name}…"})

        before: dict[int, bool] = {}
        if song:
            media.pause_all()
        opened = bool(song) or media.play_source(source) == "none"
        if opened:
            if not self.launcher.installed(source):
                return "Spotify isn't installed on this PC", None
            before = self.launcher.windows(source)
            log.info("Opening %s", name)
            url = song or self._cfg().get("youtube_url") or SUPERMIX
            self.launcher.open(source, url)

        started = time.monotonic()
        retried = False
        while not cancel.wait(self.poll):
            # A player from before is still there, paused: pressing play would bring back its old song.
            answer = media.play_source(source, press=False) if song and before else media.play_source(source)
            if answer == "playing":
                log.info("%s is playing after %.0f s", name, time.monotonic() - started)
                return "", before if opened else None
            if opened and source == "youtube":
                for hwnd, minimised in self._new_windows(source, before).items():
                    if minimised:
                        self.launcher.restore(hwnd)      # a minimised page never starts playing
                stuck = (answer == "none" or bool(song)) and time.monotonic() - started > self.retry_after
                windows = self._new_windows(source, before) if stuck and not retried else {}
                if windows:                              # only a window we opened ourselves
                    retried = True
                    log.info("%s seems stuck; opening it again", name)
                    for hwnd in windows:
                        self.launcher.close(hwnd)
                    self.launcher.open(source, url)
            if time.monotonic() - started > self.timeout:
                return f"{name} is open but didn't start. Press play there once, then Mochi can take over.", None
        return "", None

    def _replace_song_window(self, source: str, before: dict[int, bool]) -> None:
        """Every song gets a new app window: close the one from the song before. Browser windows
        are left alone, they can hold your other tabs."""
        try:
            for hwnd in self._song_windows & set(self.launcher.windows(source)) & set(before):
                self.launcher.close(hwnd)
            self._song_windows = set(self._new_windows(source, before)) if self.launcher.in_app else set()
        except Exception:
            log.exception("Couldn't close the last song's window")

    def _tidy(self, source: str, before: dict[int, bool]) -> None:
        """Minimise each window of the player once. If you bring it back, it stays."""
        done: set[int] = set()
        time.sleep(self.tidy_delay)
        end = time.monotonic() + self.tidy_watch
        while True:
            for hwnd in self._new_windows(source, before):
                if hwnd not in done:
                    done.add(hwnd)
                    self.launcher.minimize(hwnd)
            if time.monotonic() >= end:
                return
            time.sleep(self.poll)

    def _new_windows(self, source: str, before: dict[int, bool]) -> dict[int, bool]:
        """Windows that appeared since we opened the player. Yours from before are never touched."""
        return {h: m for h, m in self.launcher.windows(source).items() if h not in before}
