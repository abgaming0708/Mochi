"""
startup.py - "Launch at startup" via the per-user Run key (no admin needed):
    HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run   "Mochi" = <command>

The command always uses a console-less executable:
  * packaged:  "C:\\...\\Mochi\\Mochi.exe" --startup
  * dev mode:  "C:\\...\\pythonw.exe" "C:\\...\\mochi.py" --startup
ensure() is called on every launch, so if the .exe was moved the entry is
repaired automatically.
"""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

from . import paths
from .logger import get_logger

log = get_logger("startup")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "Mochi"


def pythonw_path() -> Path:
    """pythonw.exe next to the running interpreter (works inside a venv too)."""
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return candidate if candidate.exists() else exe


def expected_command() -> str:
    if paths.is_frozen():
        return f'"{Path(sys.executable).resolve()}" --startup'
    script = paths.resource_root() / "mochi.py"
    return f'"{pythonw_path()}" "{script}" --startup'


def read_entry() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return value
    except FileNotFoundError:
        return None


def enable() -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, expected_command())
    log.info("Startup entry set: %s", expected_command())


def disable() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE_NAME)
        log.info("Startup entry removed")
    except FileNotFoundError:
        pass


def ensure(wanted: bool) -> bool:
    """Make the registry match the setting. Returns True if something changed."""
    current = read_entry()
    if wanted and current != expected_command():
        enable()  # creates it, or repairs a stale path
        return True
    if not wanted and current is not None:
        disable()
        return True
    return False
