"""
battery.py - battery level in the sidebar + friendly alerts.

  * "Plug in" when it drops to the low threshold (default 20%) while unplugged.
  * "Unplug to save battery health" at the high threshold (default 90%) while charging.
Each alert fires once, and re-arms only after the level moves back past the
threshold (hysteresis), so you never get spammed. Checks once a minute
(every 20 s near a threshold); a desktop without a battery just shows nothing.
"""

from __future__ import annotations

import time
from typing import Any, Callable

import psutil

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("battery")


class BatteryAlerts:
    """Pure alert logic (unit-tested): feed readings, get back which alert to show."""

    def __init__(self) -> None:
        self.low_armed = True
        self.high_armed = True

    def check(self, percent: float, plugged: bool, low: int, high: int) -> str | None:
        alert = None
        if not plugged and percent <= low and self.low_armed:
            alert, self.low_armed = "low", False
        if plugged or percent > low + 3:
            self.low_armed = True
        if plugged and percent >= high and self.high_armed:
            alert, self.high_armed = "high", False
        if not plugged or percent < high - 3:
            self.high_armed = True
        return alert


class BatteryModule(FeatureModule):
    name = "battery"
    title = "Battery"
    description = "Battery level in the sidebar and plug/unplug reminders"

    def __init__(self, app, read: Callable[[], Any] = psutil.sensors_battery) -> None:
        super().__init__(app)
        self._read = read
        self.alerts = BatteryAlerts()
        self.reading: dict | None = None

    def on_start(self) -> None:
        self.spawn(self._loop, "battery")

    def thresholds(self) -> tuple[int, int]:
        return int(self.app.settings.get("battery_low") or 20), int(self.app.settings.get("battery_high") or 90)

    @property
    def actions(self):
        return {"set_thresholds": self.set_thresholds}

    def set_thresholds(self, low: int, high: int) -> None:
        low, high = int(low), int(high)
        if not (5 <= low <= 50 and 60 <= high <= 100):
            raise ValueError("Low must be 5-50% and high 60-100%")
        self.app.settings.update({"battery_low": low, "battery_high": high})
        self.push()

    def sample(self) -> dict | None:
        b = self._read()
        if b is None:
            return None
        low, high = self.thresholds()
        reading = {"percent": round(b.percent), "plugged": bool(b.power_plugged),
                   "secs_left": b.secsleft if isinstance(b.secsleft, int) and b.secsleft > 0 else None}
        alert = self.alerts.check(b.percent, bool(b.power_plugged), low, high)
        if alert == "low":
            self.notify("🔋 Battery low", f"{reading['percent']}% left — time to plug in!",
                        kind="battery", icon="battery-low")
        elif alert == "high":
            self.notify("🔌 Battery at " + f"{reading['percent']}%", "Unplug to keep your battery healthy.",
                        kind="battery", icon="battery-charging")
        if self.reading and reading["plugged"] and not self.reading["plugged"]:
            self.notify("🔌 Charger connected", f"{reading['percent']}%", sound=False,
                        kind="battery", icon="battery-charging", island_only=True)
        changed = reading != self.reading
        self.reading = reading
        if changed:
            self.push()
        return reading

    def _loop(self) -> None:
        wait = 60.0
        while not self.stopping.is_set():
            try:
                r = self.sample()
                if r is None:
                    wait = 600   # no battery (desktop PC): check rarely
                else:
                    low, high = self.thresholds()
                    near = abs(r["percent"] - low) <= 3 or abs(r["percent"] - high) <= 3
                    wait = 20 if near else 60
            except Exception:
                log.exception("battery read failed")
                wait = 120
            self._wait(wait)

    def _wait(self, seconds: float) -> None:
        """Sleep, but notice within 3 s when the charger is plugged in or pulled out
        (the reading comes straight from Windows' memory, so asking is almost free)."""
        end = time.monotonic() + seconds
        while not self.stopping.wait(min(3.0, max(0.0, end - time.monotonic()))) and time.monotonic() < end:
            if self.reading:
                b = self._read()
                if b is not None and bool(b.power_plugged) != self.reading["plugged"]:
                    return

    def on_wake_from_sleep(self) -> None:
        self.spawn(self.sample, "battery-wake")

    def snapshot(self) -> dict:
        low, high = self.thresholds()
        return {"reading": self.reading, "low": low, "high": high}
