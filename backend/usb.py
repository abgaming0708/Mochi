"""
usb.py - a toast when a USB drive is plugged in or removed, plus a log.

Every 2 seconds we read one number: GetLogicalDrives() (a bitmask of drive
letters). Only when it changes do we look at the new/removed letter's type and
label. That's about as cheap as watching anything can be.
"""

from __future__ import annotations

import ctypes
import string
import time
from ctypes import wintypes

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("usb")

POLL = 2.0
DRIVE_TYPES = {2: "USB drive", 3: "Disk", 4: "Network drive", 5: "CD/DVD", 6: "RAM disk"}


def drive_letters(mask: int) -> set[str]:
    return {string.ascii_uppercase[i] for i in range(26) if mask >> i & 1}


def drive_info(letter: str) -> tuple[str, str]:
    """(kind, label) for 'E'."""
    root = f"{letter}:\\"
    kind = DRIVE_TYPES.get(ctypes.windll.kernel32.GetDriveTypeW(root), "Drive")
    label = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(root, label, 261, None, None, None, None, 0)
    return kind, (label.value if ok else "")


class UsbModule(FeatureModule):
    name = "usb"
    title = "USB alerts"
    description = "A toast when a USB drive is plugged in or removed"

    def __init__(self, app, get_mask=lambda: ctypes.windll.kernel32.GetLogicalDrives(), info=drive_info) -> None:
        super().__init__(app)
        self._mask, self._info = get_mask, info
        self._kinds: dict[str, tuple[str, str]] = {}

    def on_start(self) -> None:
        self._known = drive_letters(self._mask())
        for d in self._known:
            try:
                self._kinds[d] = self._info(d)
            except Exception:
                pass
        self.spawn(self._loop, "usb")

    @property
    def actions(self):
        return {"clear_log": self.clear_log}

    def _loop(self) -> None:
        while not self.stopping.wait(POLL):
            try:
                self.check()
            except Exception:
                log.exception("USB check failed")

    def check(self) -> list[tuple[str, str]]:
        now = drive_letters(self._mask())
        events = []
        for d in sorted(now - self._known):
            kind, label = self._info(d)
            self._kinds[d] = (kind, label)
            if kind in ("USB drive", "Disk"):          # USB sticks and external disks
                events.append(("added", d))
                self._log("added", d, label, kind)
                self.notify("🔌 USB plugged in", f"{label or kind} ({d}:)", kind="usb")
        for d in sorted(self._known - now):
            kind, label = self._kinds.pop(d, ("Drive", ""))
            if kind in ("USB drive", "Disk"):
                events.append(("removed", d))
                self._log("removed", d, label, kind)
                self.notify("⏏️ USB removed", f"{label or kind} ({d}:)", sound=False, kind="usb")
        self._known = now
        if events:
            self.push()
        return events

    def _log(self, action: str, drive: str, label: str, kind: str) -> None:
        log.info("USB %s: %s: %s", action, drive, label)
        self.db.execute("INSERT INTO usb_events(at, action, drive, label, kind) VALUES(?,?,?,?,?)",
                        (time.time(), action, drive, label, kind))
        self.db.execute("DELETE FROM usb_events WHERE id NOT IN (SELECT id FROM usb_events ORDER BY id DESC LIMIT 200)")

    def clear_log(self) -> None:
        self.db.execute("DELETE FROM usb_events")
        self.push()

    def snapshot(self) -> dict:
        rows = self.db.query("SELECT * FROM usb_events ORDER BY id DESC LIMIT 100")
        return {"events": [{**r, "at": r["at"] * 1000} for r in rows],
                "drives": [{"letter": d, "kind": k, "label": l} for d, (k, l) in sorted(self._kinds.items())]}
