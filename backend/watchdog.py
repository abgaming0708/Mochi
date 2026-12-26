"""
watchdog.py - the tiny launcher process that keeps Mochi alive.

    Mochi.exe            -> watchdog: owns the single-instance mutex, starts
                            "Mochi.exe --child" and restarts it if it crashes.
    Mochi.exe --child    -> the real app (backend/app.py).

Restart policy: wait 1 s, then 5 s, then 30 s between restarts. If the app
crashes 5 times within 2 minutes, stop trying and show a tray notification
with "Try again" / "Open logs" / "Quit" instead of looping forever.
A clean exit (code 0, i.e. the user chose Quit) ends the watchdog too.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Callable

from . import paths
from .logger import get_logger

log = get_logger("watchdog")

BACKOFF = [1, 5, 30]
MAX_CRASHES = 5
WINDOW_SECONDS = 120
CREATE_NO_WINDOW = 0x08000000


class CrashTracker:
    """Pure restart-policy logic (unit-tested)."""

    def __init__(self, max_crashes: int = MAX_CRASHES, window: float = WINDOW_SECONDS,
                 backoff: list[int] | None = None, clock: Callable[[], float] = time.monotonic):
        self.max_crashes = max_crashes
        self.window = window
        self.backoff = backoff or list(BACKOFF)
        self.clock = clock
        self.crashes: deque[float] = deque()

    def record_crash(self) -> None:
        now = self.clock()
        self.crashes.append(now)
        while self.crashes and now - self.crashes[0] > self.window:
            self.crashes.popleft()

    def should_give_up(self) -> bool:
        return len(self.crashes) >= self.max_crashes

    def next_delay(self) -> int:
        idx = min(len(self.crashes), len(self.backoff)) - 1
        return self.backoff[max(idx, 0)]

    def reset(self) -> None:
        self.crashes.clear()


def child_command(extra: list[str]) -> list[str]:
    if paths.is_frozen():
        return [sys.executable, "--child", *extra]
    return [sys.executable, str(paths.resource_root() / "mochi.py"), "--child", *extra]


def run_watchdog(first_args: list[str]) -> int:
    tracker = CrashTracker()
    args = list(first_args)
    while True:
        cmd = child_command(args)
        log.info("Starting app: %s", cmd)
        started = time.monotonic()
        try:
            code = subprocess.call(cmd, creationflags=CREATE_NO_WINDOW, cwd=str(paths.resource_root()))
        except Exception:
            log.exception("Could not start child")
            code = -1
        if code == 0:
            log.info("App exited normally")
            return 0

        log.error("App exited with code %s after %.0fs", code, time.monotonic() - started)
        tracker.record_crash()
        if tracker.should_give_up():
            log.error("Too many crashes - giving up and notifying the user")
            if not _ask_user_after_crashes():
                return 1
            tracker.reset()
            args = []
            continue
        delay = tracker.next_delay()
        log.info("Restarting in %ss", delay)
        time.sleep(delay)
        args = ["--quiet"]  # after a crash, come back quietly (island/tray)


def _ask_user_after_crashes() -> bool:
    """Show a tray icon + notification. Returns True for 'Try again'."""
    import pystray

    from .tray import load_icon_image

    choice = {"retry": False}
    done = threading.Event()

    def retry(icon, _item):
        choice["retry"] = True
        icon.stop()

    def open_logs(_icon, _item):
        os.startfile(paths.logs_dir())  # noqa: S606

    def quit_(icon, _item):
        icon.stop()

    icon = pystray.Icon("Mochi-watchdog", load_icon_image(), "Mochi stopped", pystray.Menu(
        pystray.MenuItem("Try again", retry, default=True),
        pystray.MenuItem("Open logs folder", open_logs),
        pystray.MenuItem("Quit", quit_),
    ))

    def setup(ic):
        ic.visible = True
        try:
            ic.notify("Mochi crashed 5 times in 2 minutes, so it stopped restarting. "
                      "Right-click the tray icon to try again or open the logs.", "Mochi needs a break")
        except Exception:
            pass
        done.set()

    icon.run(setup)
    return choice["retry"]
