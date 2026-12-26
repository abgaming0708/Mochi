"""
hotkeys.py - global hotkeys with the `keyboard` library.

`keyboard` uses a low-level keyboard hook, so it never "fails" when another
app owns the same shortcut - both would fire. To detect conflicts we first
ask Windows itself with RegisterHotKey(): if Windows says the combo is taken,
we skip it, log it, and the Settings page shows a warning.
"""

from __future__ import annotations

import ctypes
from typing import Any, Callable

from .logger import get_logger

log = get_logger("hotkeys")

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "windows": 0x8}
MOD_NOREPEAT = 0x4000
VKS = {
    "space": 0x20, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "home": 0x24, "end": 0x23,
}


def parse_combo(combo: str) -> tuple[int, int]:
    """'ctrl+alt+m' -> (modifier flags, virtual-key code)."""
    mods, vk = 0, None
    for part in combo.lower().replace(" ", "").split("+"):
        if part in MODS:
            mods |= MODS[part]
        elif part in VKS:
            vk = VKS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            vk = 0x6F + int(part[1:])  # F1 = 0x70
        else:
            raise ValueError(f"unknown key {part!r} in {combo!r}")
    if vk is None:
        raise ValueError(f"no main key in {combo!r}")
    return mods, vk


def is_taken_by_other_app(combo: str) -> bool:
    """Try to register the hotkey with Windows for a split second."""
    try:
        mods, vk = parse_combo(combo)
        user32 = ctypes.windll.user32
        hotkey_id = 0xB00B
        if user32.RegisterHotKey(None, hotkey_id, mods | MOD_NOREPEAT, vk):
            user32.UnregisterHotKey(None, hotkey_id)
            return False
        return True
    except Exception:
        log.debug("conflict probe failed for %s", combo, exc_info=True)
        return False


class HotkeyService:
    def __init__(self, keyboard_module: Any = None, probe: Callable[[str], bool] = is_taken_by_other_app):
        self._kb = keyboard_module
        self._probe = probe
        self._handles: list[Any] = []
        self.warnings: dict[str, str] = {}
        self.used: dict[str, str] = {}       # action -> the combo that really works

    def _keyboard(self):
        if self._kb is None:
            import keyboard  # imported lazily so tests don't need a real hook

            self._kb = keyboard
        return self._kb

    def start(self, combos: dict[str, str], actions: dict[str, Callable[[], None]],
              suppress: set[str] | frozenset = frozenset(),
              fallbacks: dict[str, str] | None = None) -> dict[str, str]:
        """Register every hotkey; return {action: warning} for the ones that failed.
        `fallbacks` = a second choice for when another app already owns the first one."""
        self.stop()
        self.warnings, self.used = {}, {}
        for name, combo in combos.items():
            action = actions.get(name)
            if not combo or action is None:
                continue
            if self._probe(combo):
                msg = f"{combo} is already used by another app"
                other = (fallbacks or {}).get(name)
                usable = bool(other) and not self._probe(other)
                self.warnings[name] = f"{msg}, so Mochi uses {other}" if usable else msg
                log.warning("Hotkey %s: %s", name, self.warnings[name])
                if not usable:
                    continue
                combo = other
            try:
                # suppress=True swallows the keys (e.g. Alt+Space would otherwise open the window menu)
                handle = self._keyboard().add_hotkey(combo, self._safe(name, action), suppress=name in suppress)
                self._handles.append(handle)
                self.used[name] = combo
                log.info("Hotkey %s -> %s", combo, name)
            except Exception as e:
                log.warning("Hotkey %s (%s) failed: %s", name, combo, e)
                self.warnings[name] = f"{combo} could not be registered"
        return self.warnings

    @staticmethod
    def _safe(name: str, fn: Callable[[], None]) -> Callable[[], None]:
        def run():
            try:
                fn()
            except Exception:
                log.exception("hotkey action %s failed", name)

        return run

    def stop(self) -> None:
        for h in self._handles:
            try:
                self._keyboard().remove_hotkey(h)
            except Exception:
                pass
        self._handles = []
