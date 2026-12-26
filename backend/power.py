"""
power.py - notice when the laptop wakes from sleep/hibernate.

Simple and dependable trick: a thread wakes up every `interval` seconds. While
the PC sleeps, the thread is frozen too - so if far more wall-clock time
passed than we slept for, the computer must have been asleep. (A big manual
clock change triggers it too, which is harmless: we just refresh.)
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from .logger import get_logger

log = get_logger("power")


def detected_wake(previous_wall: float, now_wall: float, interval: float, threshold: float = 20.0) -> bool:
    """True if the gap between two ticks is much longer than the tick interval."""
    return (now_wall - previous_wall) > interval + threshold


class WakeWatcher:
    def __init__(self, on_wake: Callable[[float], None], interval: float = 5.0, threshold: float = 20.0,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] | None = None):
        self.on_wake = on_wake
        self.interval = interval
        self.threshold = threshold
        self._clock = clock
        self._stop = threading.Event()
        self._sleep = sleep or (lambda s: self._stop.wait(s))

    def start(self) -> None:
        threading.Thread(target=self.run, name="wake-watcher", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def tick(self, previous: float) -> float:
        """One step of the loop; split out so tests can drive it."""
        now = self._clock()
        if detected_wake(previous, now, self.interval, self.threshold):
            gap = now - previous
            log.info("Wake from sleep detected (gap %.0fs) - refreshing", gap)
            try:
                self.on_wake(gap)
            except Exception:
                log.exception("on_wake handler failed")
        return now

    def run(self) -> None:
        last = self._clock()
        while not self._stop.is_set():
            self._sleep(self.interval)
            last = self.tick(last)
