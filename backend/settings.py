"""
settings.py - load/save settings.json safely.

Safety rules:
  * Writes are ATOMIC: write settings.json.tmp, then os.replace() it over the
    real file. A crash mid-write can never leave a half-written settings file.
  * A corrupted file is backed up (settings.corrupt-<time>.json) and defaults are used.
  * Missing keys are filled from DEFAULTS, so adding new settings in future
    versions (v2 timers, v4 cyber...) never breaks old settings files.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import paths
from .logger import get_logger

log = get_logger("settings")

# Everything the user can configure. The prayer section is the "config file"
# for the calculation method & school (see README for the list of methods).
DEFAULTS: dict[str, Any] = {
    "user_name": "",                 # "" = the first name of your Windows account (person.py)
    "welcomed": False,               # Mochi has asked for your name and place (welcome.js)
    "theme": "dark",                 # "dark" | "light"
    "launch_at_startup": True,
    "startup_mode": "island",        # what to show after login: "island" | "tray"
    "location": {                    # where you are (place.py); Mochi asks once
        "mode": "ask",               # "ask" | "auto" (Windows finds you) | "city" (you typed one)
        "name": "",
        "latitude": None,
        "longitude": None,
    },
    "prayer": {
        # "auto" = the authority nearest to you, or an Aladhan method id: 1 = University of Islamic
        # Sciences, Karachi, 2 = ISNA, 3 = Muslim World League, 4 = Umm al-Qura, 5 = Egyptian ...
        "method": "auto",
        # 0 = Shafi (standard Asr), 1 = Hanafi (later Asr)
        "school": 1,
    },
    "hotkeys": {
        "play_pause": "ctrl+alt+space",
        "next": "ctrl+alt+right",
        "previous": "ctrl+alt+left",
        "toggle_island": "ctrl+alt+m",
        "screenshot": "ctrl+alt+s",
        "clipboard": "ctrl+alt+v",
        "launcher": "alt+space",
        "ask": "ctrl+alt+a",
        "talk": "ctrl+alt+t",        # hold it while you speak
    },
    "window": {"x": None, "y": None, "mode": "normal"},  # last position (physical px) + normal/maximized/fullscreen
    "show_lyrics": True,
    "lyrics_online": True,           # look lyrics up on lrclib.net (sends the song title + artist)
    "rhythm": True,                  # the glow behind the record follows the PC's sound (never recorded)
    "dnd": False,
    "battery_low": 20,
    "battery_high": 90,
    "clipboard_paused": False,
    "lan_auto_scan": True,           # look for new devices on your own network every 15 min
    "lan_trusted": [],               # networks YOU approved for background scans ("subnet|router MAC")
    "ai_model": "",                  # chosen Ollama model (Mochi only ever talks to 127.0.0.1:11434)
    "show_mascot": True,
    "mascot_bedtime": True,          # the mascot yawns and suggests sleep after 1 AM           # look for new devices on your own network every 15 min                    # Mochi's own notifications (toasts + chimes)
    "gemini": {"enabled": False, "model": "gemini-helium", "private": False},   # optional cloud helper; the key is NOT here
    "modules": {},                   # feature on/off switches, e.g. {"downloads": true}
    "pomodoro": {"focus": 25, "short": 5, "long": 15, "every": 4, "dim_to": 0.3, "block_sites": False},
    "focus": {"sites": ["youtube.com", "instagram.com", "facebook.com", "tiktok.com", "x.com"]},
    "player": {                      # what the play button opens when nothing is playing (player.py)
        "default": "spotify",        # "spotify" | "youtube"
        "tidy": True,                # minimise the player's window once the music runs
        "youtube_url": "",           # "" = your personal "My Supermix"
    },
    "voice": {"speak": True, "voice": ""},   # answers read aloud, and by which Windows voice
    "island": {
        "enabled": True,
        "monitor": "primary",        # or a display id such as "\\\\.\\DISPLAY2"
        "fade_idle": True,           # fade out after 5 s with nothing to show
        "bubble": True,              # music + timer = a second little island
        "speed": "normal",           # "normal" | "fast"
        "offset": 0,                 # dragged this far from the centre (logical px)
        # True = shown on the island, False = a normal Windows toast (track: not shown)
        "alerts": {"track": True, "timer": True, "battery": True, "usb": True, "student": True, "network": True},
    },
}


def migrate(raw: dict) -> dict:
    """Carry choices over from older versions (the pill became the island)."""
    if raw.get("startup_mode") == "pill":
        raw["startup_mode"] = "island"
    hotkeys = raw.get("hotkeys")
    if isinstance(hotkeys, dict) and "toggle_pill" in hotkeys:
        hotkeys.setdefault("toggle_island", hotkeys.pop("toggle_pill"))
    raw.pop("pill_visible", None)
    return raw


def deep_merge(base: dict, override: dict) -> dict:
    """Return base updated recursively with override (neither is modified)."""
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class Settings:
    """Thread-safe settings store. Use get()/update(); never edit .data directly."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else paths.settings_file()
        self._lock = threading.RLock()
        self.data: dict[str, Any] = self._load()

    # ---------------------------------------------------------------- loading
    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return copy.deepcopy(DEFAULTS)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("settings root is not an object")
            return deep_merge(DEFAULTS, migrate(raw))
        except Exception as e:  # corrupted JSON, wrong types, unreadable file...
            backup = self.path.with_name(f"settings.corrupt-{int(time.time())}.json")
            log.error("settings.json is corrupted (%s); backing up to %s and using defaults", e, backup.name)
            try:
                os.replace(self.path, backup)
            except OSError:
                log.exception("Could not back up corrupted settings")
            return copy.deepcopy(DEFAULTS)

    # ----------------------------------------------------------------- access
    def get(self, key: str, default: Any = None) -> Any:
        """Dotted keys work: get("prayer.method")."""
        with self._lock:
            node: Any = self.data
            for part in key.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return copy.deepcopy(node)

    def all(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self.data)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Merge `patch` into settings, save atomically, return the new settings."""
        with self._lock:
            self.data = deep_merge(self.data, patch)
            self.save()
            return copy.deepcopy(self.data)

    # ----------------------------------------------------------------- saving
    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".json.tmp")
            try:
                tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
                os.replace(tmp, self.path)  # atomic on the same drive
            except OSError:
                log.exception("Failed to save settings")
