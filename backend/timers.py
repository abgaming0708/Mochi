"""
timers.py - countdown timers, stopwatch, alarms and the sleep timer.

Everything is stored in the database, so it all survives an app restart:
a timer that should have ended while Mochi was closed fires as soon as Mochi
starts again (late alarms more than 10 minutes old are skipped instead).

One scheduler thread sleeps until the next thing is due (Event.wait), so an
idle Mochi with no timers costs nothing. The UI does its own per-second
countdown from `ends_at`, only while it's visible.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("timers")

MAX_TIMER = 24 * 3600
SLEEP_FADE = 120          # seconds of volume fade before pausing
ALARM_GRACE = 600         # ring an alarm up to 10 min late (e.g. Mochi was starting); older = skip


def parse_days(days: Any) -> list[int]:
    """[0, 2, 4] / "0,2,4" -> sorted unique weekday numbers (Mon=0)."""
    if isinstance(days, str):
        days = [d for d in days.split(",") if d.strip()]
    out = sorted({int(d) for d in (days or [])})
    if any(d < 0 or d > 6 for d in out):
        raise ValueError("days must be 0..6")
    return out


def alarm_due(alarm: dict, now: datetime) -> datetime | None:
    """The most recent time this alarm should have rung (today), or None if not today."""
    days = parse_days(alarm["days"])
    if days and now.weekday() not in days:
        return None
    due = now.replace(hour=alarm["hour"], minute=alarm["minute"], second=0, microsecond=0)
    return due if due <= now else None


def next_alarm_time(alarm: dict, now: datetime) -> datetime:
    days = parse_days(alarm["days"])
    for offset in range(0, 8):
        day = now + timedelta(days=offset)
        t = day.replace(hour=alarm["hour"], minute=alarm["minute"], second=0, microsecond=0)
        if t > now and (not days or t.weekday() in days):
            return t
    return now + timedelta(days=7)


class TimersModule(FeatureModule):
    name = "timers"
    title = "Timers & alarms"
    description = "Countdown timers, stopwatch, alarms and the sleep timer"

    def on_start(self) -> None:
        self._wake = threading.Event()
        self.spawn(self._loop, "timers")

    def on_stop(self) -> None:
        self._wake.set()

    def kick(self) -> None:
        """Something changed: recompute the schedule now and refresh the UI."""
        self._wake.set()
        self.push()

    def on_wake_from_sleep(self) -> None:
        self.kick()

    # ================================================================ actions
    @property
    def actions(self):
        return {
            "start_timer": self.start_timer, "pause_timer": self.pause_timer,
            "resume_timer": self.resume_timer, "cancel_timer": self.cancel_timer,
            "sw_start": self.sw_start, "sw_pause": self.sw_pause, "sw_lap": self.sw_lap, "sw_reset": self.sw_reset,
            "add_alarm": self.add_alarm, "toggle_alarm": self.toggle_alarm, "delete_alarm": self.delete_alarm,
            "start_sleep": self.start_sleep, "cancel_sleep": self.cancel_sleep,
        }

    # ---- countdown timers
    def start_timer(self, seconds: float, label: str = "") -> dict:
        seconds = float(seconds)
        if not 1 <= seconds <= MAX_TIMER:
            raise ValueError("A timer can be 1 second to 24 hours")
        tid = self.db.execute("INSERT INTO timers(label, duration, ends_at, state) VALUES(?, ?, ?, 'running')",
                              (str(label)[:60], seconds, time.time() + seconds))
        log.info("Timer %s started: %ss %r", tid, seconds, label)
        self.kick()
        return {"id": tid}

    def pause_timer(self, id: int) -> None:
        row = self.db.one("SELECT * FROM timers WHERE id = ? AND state = 'running'", (int(id),))
        if row:
            self.db.execute("UPDATE timers SET state='paused', remaining=?, ends_at=NULL WHERE id=?",
                            (max(0.0, row["ends_at"] - time.time()), row["id"]))
        self.kick()

    def resume_timer(self, id: int) -> None:
        row = self.db.one("SELECT * FROM timers WHERE id = ? AND state = 'paused'", (int(id),))
        if row:
            self.db.execute("UPDATE timers SET state='running', ends_at=?, remaining=NULL WHERE id=?",
                            (time.time() + row["remaining"], row["id"]))
        self.kick()

    def cancel_timer(self, id: int) -> None:
        self.db.execute("DELETE FROM timers WHERE id = ?", (int(id),))
        self.kick()

    # ---- stopwatch (one, with laps)
    def _sw(self) -> dict:
        return self.db.kv_get("stopwatch", {"running": False, "started": None, "elapsed": 0.0, "laps": []})

    def sw_start(self) -> None:
        sw = self._sw()
        if not sw["running"]:
            sw.update(running=True, started=time.time())
            self.db.kv_set("stopwatch", sw)
        self.push()

    def sw_pause(self) -> None:
        sw = self._sw()
        if sw["running"]:
            sw.update(running=False, elapsed=sw["elapsed"] + time.time() - sw["started"], started=None)
            self.db.kv_set("stopwatch", sw)
        self.push()

    def sw_lap(self) -> None:
        sw = self._sw()
        total = sw["elapsed"] + (time.time() - sw["started"] if sw["running"] else 0)
        sw["laps"] = (sw["laps"] + [round(total, 2)])[-99:]
        self.db.kv_set("stopwatch", sw)
        self.push()

    def sw_reset(self) -> None:
        self.db.kv_set("stopwatch", None)
        self.push()

    # ---- alarms
    def add_alarm(self, hour: int, minute: int, label: str = "", days: Any = (), action: str = "sound") -> dict:
        hour, minute = int(hour), int(minute)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("Invalid time")
        if action not in ("sound", "music"):
            raise ValueError("action must be sound or music")
        days_s = ",".join(map(str, parse_days(days)))
        aid = self.db.execute("INSERT INTO alarms(label, hour, minute, days, action) VALUES(?,?,?,?,?)",
                              (str(label)[:60], hour, minute, days_s, action))
        self.kick()
        return {"id": aid}

    def toggle_alarm(self, id: int, enabled: bool) -> None:
        self.db.execute("UPDATE alarms SET enabled=?, last_fired=NULL WHERE id=?", (1 if enabled else 0, int(id)))
        self.kick()

    def delete_alarm(self, id: int) -> None:
        self.db.execute("DELETE FROM alarms WHERE id=?", (int(id),))
        self.kick()

    # ---- sleep timer
    def start_sleep(self, minutes: float | None = None, end_of_song: bool = False) -> dict:
        if end_of_song:
            st = self.app.media.state if self.app.media else {}
            if st.get("status") != "playing" or not st.get("duration"):
                raise ValueError("Nothing with a known length is playing right now")
            seconds = max(5.0, st["duration"] - st["position"] - (time.time() * 1000 - st["sampled_at"]) / 1000)
            mode = "song"
        else:
            minutes = float(minutes or 0)
            if not 1 <= minutes <= 600:
                raise ValueError("Sleep timer must be 1-600 minutes")
            seconds, mode = minutes * 60, "time"
        self.db.kv_set("sleep", {"ends_at": time.time() + seconds, "mode": mode, "fade": None})
        log.info("Sleep timer: %.0fs (%s)", seconds, mode)
        self.kick()
        return {"seconds": seconds}

    def cancel_sleep(self) -> None:
        sleep = self.db.kv_get("sleep")
        if sleep and sleep.get("fade"):
            self._set_volume(sleep["fade"]["app_id"], sleep["fade"]["original"])
        self.db.kv_set("sleep", None)
        self.kick()

    # ============================================================= scheduler
    def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                wait = self._process(time.time())
            except Exception:
                log.exception("timers tick failed")
                wait = 5
            self._wake.wait(timeout=max(0.05, min(wait, 60)))
            self._wake.clear()

    def _process(self, now: float) -> float:
        """Fire whatever is due. Returns seconds until the next thing needs attention."""
        next_in = 3600.0
        changed = False

        for t in self.db.query("SELECT * FROM timers WHERE state = 'running'"):
            if t["ends_at"] <= now:
                self.db.execute("DELETE FROM timers WHERE id = ?", (t["id"],))
                label = t["label"] or f"{round(t['duration'] / 60)} min timer"
                self.notify("⏰ Time's up!", f"{label} is done", sound=False, kind="timer", icon="hourglass")
                self.app.notifier.chime(repeat=2)
                self.app.bridge.emit("celebrate", {"reason": "timer"})
                changed = True
            else:
                next_in = min(next_in, t["ends_at"] - now)

        next_in = min(next_in, self._process_alarms(datetime.fromtimestamp(now)))
        sleep_wait = self._process_sleep(now)
        if sleep_wait is not None:
            next_in = min(next_in, sleep_wait)

        if changed:
            self.push()
        return next_in

    def _process_alarms(self, now: datetime) -> float:
        next_in = 3600.0
        for a in self.db.query("SELECT * FROM alarms WHERE enabled = 1"):
            due = alarm_due(a, now)
            key = due.strftime("%Y-%m-%d %H:%M") if due else None
            if due and a["last_fired"] != key:
                if (now - due).total_seconds() <= ALARM_GRACE:
                    self._ring(a)
                once = not a["days"]
                self.db.execute("UPDATE alarms SET last_fired=?, enabled=? WHERE id=?",
                                (key, 0 if once else 1, a["id"]))
                self.push()
            next_in = min(next_in, (next_alarm_time(a, now) - now).total_seconds())
        return next_in

    def _ring(self, alarm: dict) -> None:
        label = alarm["label"] or "Alarm"
        log.info("Alarm ringing: %s", label)
        played_music = False
        if alarm["action"] == "music" and self.app.media and self.app.media.state.get("status") == "paused":
            self.app.media_action("play_pause")  # resume your music
            played_music = True
        if not played_music:
            self.app.notifier.chime(repeat=3)
        self.notify("⏰ " + label, f"It's {alarm['hour']:02d}:{alarm['minute']:02d}", sound=False, force=True,
                    kind="timer", icon="alarm-clock", sticky=True)

    def _set_volume(self, app_id: str, value: float) -> None:
        if self.app.volume and app_id:
            self.app.volume.set(app_id, value)

    def _process_sleep(self, now: float) -> float | None:
        sleep = self.db.kv_get("sleep")
        if not sleep:
            return None
        remaining = sleep["ends_at"] - now
        media = self.app.media
        if remaining > SLEEP_FADE:
            return remaining - SLEEP_FADE

        fade = sleep.get("fade")
        if fade is None and media and self.app.volume:
            app_id = media.current_app_id()
            original = self.app.volume.get(app_id) if app_id else None
            fade = {"app_id": app_id, "original": original, "length": max(1.0, remaining)}
            sleep["fade"] = fade
            self.db.kv_set("sleep", sleep)

        if remaining > 0:
            if fade and fade.get("original") is not None:
                self._set_volume(fade["app_id"], fade["original"] * remaining / fade["length"])
            return 0.5  # smooth fade: ~2 small volume steps per second

        # time's up: pause, then put the volume back for next time
        if media and media.state.get("status") == "playing":
            self.app.media_action("play_pause")
        if fade and fade.get("original") is not None:
            def restore():
                time.sleep(1.5)
                self._set_volume(fade["app_id"], fade["original"])
            threading.Thread(target=restore, daemon=True).start()
        self.db.kv_set("sleep", None)
        self.notify("🌙 Sleep timer", "Music paused. Good night!", sound=False, kind="timer", icon="moon")
        self.push()
        return None

    # ================================================================ UI data
    def snapshot(self) -> dict:
        now = time.time()
        sleep = self.db.kv_get("sleep")
        return {
            "now": now * 1000,
            "timers": [
                {"id": t["id"], "label": t["label"], "duration": t["duration"], "state": t["state"],
                 "ends_at": t["ends_at"] * 1000 if t["ends_at"] else None, "remaining": t["remaining"]}
                for t in self.db.query("SELECT * FROM timers ORDER BY id")
            ],
            "stopwatch": {**self._sw(), "started": (self._sw()["started"] or 0) * 1000},
            "alarms": [
                {**a, "days": parse_days(a["days"]), "enabled": bool(a["enabled"]),
                 "next": next_alarm_time(a, datetime.now()).timestamp() * 1000 if a["enabled"] else None}
                for a in self.db.query("SELECT * FROM alarms ORDER BY hour, minute")
            ],
            "sleep": {"ends_at": sleep["ends_at"] * 1000, "mode": sleep["mode"],
                      "fading": bool(sleep.get("fade"))} if sleep else None,
        }
