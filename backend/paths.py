"""
paths.py - every file/folder location Mochi uses, in one place.

Two kinds of paths:
  * RESOURCES: files that ship with the app (frontend HTML/CSS/JS, icon).
    When running from source they live next to this repo; when packaged by
    PyInstaller they live inside the bundle (sys._MEIPASS).
  * USER DATA: settings, logs and caches in %APPDATA%\\Mochi.
    Tests point this somewhere else with the MOCHI_HOME environment variable.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Mochi"


def is_frozen() -> bool:
    """True when running as a PyInstaller-built .exe."""
    return getattr(sys, "frozen", False)


def resource_root() -> Path:
    """Folder that contains frontend/ and assets/."""
    if is_frozen():
        # PyInstaller unpacks data files to sys._MEIPASS (the _internal folder in --onedir).
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    # backend/paths.py -> project root is one level up.
    return Path(__file__).resolve().parent.parent


def resource(*parts: str) -> Path:
    return resource_root().joinpath(*parts)


def speech_model() -> Path:
    """The speech model: beside Mochi.exe when the installer downloaded it, else inside the app."""
    beside = Path(sys.executable).parent / "speech-model"
    return beside if is_frozen() and (beside / "model.bin").is_file() else resource("speech-model")


def data_dir() -> Path:
    """%APPDATA%\\Mochi (created on first use)."""
    override = os.environ.get("MOCHI_HOME")
    if override:
        base = Path(override)
    else:
        base = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def logs_dir() -> Path:
    d = data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def settings_file() -> Path:
    return data_dir() / "settings.json"


# Windows "known folders" (they can be moved, e.g. to OneDrive, so never guess the path)
FOLDERID_PICTURES = "{33E28130-4E1E-4676-835A-98395C3BC3BB}"
FOLDERID_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"


def known_folder(guid: str, fallback: str) -> Path:
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        u = uuid.UUID(guid)
        g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            path = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
            return path
    except Exception:
        pass
    return Path.home() / fallback


def pictures_dir() -> Path:
    return known_folder(FOLDERID_PICTURES, "Pictures")


def downloads_dir() -> Path:
    return known_folder(FOLDERID_DOWNLOADS, "Downloads")
