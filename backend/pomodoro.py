"""
pomodoro.py - focus / short break / long break cycles + focus statistics.

  * Lengths come from settings "pomodoro" (default 25/5/15, long break every 4).
  * On a break the playing app's volume drops to 30% of where it was; when
    focus starts again it goes back to exactly where it was.
  * Every completed focus block (and every manual focus-mode session, see
    focus.py) is logged in the focus_log table. stats() turns that into the
    heatmap, streak and weekly total for the Stats view.
  * Optionally blocks distracting sites for the whole run (focus.py).
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("pomodoro")

DEFAULTS = {"focus": 25, "short": 5, "long": 15, "every": 4, "dim_to": 0.3, "block_sites": False}


# --------------------------------------------------------------------------- #
# Stats (pure functions, unit-tested)
# --------------------------------------------------------------------------- #
def daily_minutes(rows: list[dict], days: int, today: date) -> dict[str, float]:
    """{ "2026-12-21": 75.0, ... } for the last `days` days (zeros included)."""
    start = today - timedelta(days=days - 1)
    out = {(start + timedelta(days=i)).isoformat(): 0.0 for i in range(days)}
    for r in rows:
        d = datetime.fromtimestamp(r["started"]).date().isoformat()
        if d in out:
            out[d] += float(r["minutes"])
    return out


def streak(per_day: dict[str, float], today: date, min_minutes: float = 1) -> int:
    """Consecutive days with focus, counting back from today (or yesterday if today is still empty)."""
    n, d = 0, today
    if per_day.get(d.isoformat(), 0) < min_minutes:
        d -= timedelta(days=1)
    while per_day.get(d.isoformat(), 0) >= min_minutes:
        n += 1
        d -= timedelta(days=1)
    return n


def stats(rows: list[dict], today: date | None = None, weeks: int = 20) -> dict[str, Any]:
    today = today or date.today()
    per_day = daily_minutes(rows, weeks * 7, today)
    monday = today - timedelta(days=today.weekday())
    week = sum(m for d, m in per_day.items() if date.fromisoformat(d) >= monday)
    return {
        "days": [{"date": d, "minutes": round(m, 1)} for d, m in per_day.items()],
        "streak": streak(per_day, today),
        "week_minutes": round(week, 1),
        "today_minutes": round(per_day.get(today.isoformat(), 0), 1),
        "sessions": len(rows),
    }


class PomodoroModule(FeatureModule):
    name = "pomodoro"
    title = "Pomodoro & stats"
    description = "Focus cycles that soften your music on breaks, plus focus stats"

    def on_start(self) -> None:
        self._wake = threading.Event()
        self.spawn(self._loop, "pomodoro")

    def on_stop(self) -> None:
        self._wake.set()

    def on_wake_from_sleep(self) -> None:
        self._wake.set()
        self.push()

    # ---------------------------------------------------------------- state
    def config(self) -> dict:
        return {**DEFAULTS, **(self.app.settings.get("pomodoro") or {})}

    def _state(self) -> dict:
        return self.db.kv_get("pomodoro", {"phase": "idle", "round": 0, "ends_at": None, "remaining": None,
                                           "phase_started": None, "dim": None})

    def _save(self, st: dict) -> None:
        self.db.kv_set("pomodoro", st)
        self._wake.set()
        self.push()

    @property
    def actions(self):
        return {"start": self.start_run, "pause": self.pause, "resume": self.resume, "skip": self.skip,
                "stop": self.stop_run, "set_config": self.set_config, "stats": self.get_stats}

    def set_config(self, **cfg) -> dict:
        clean = {}
        for k in ("focus", "short", "long"):
            if k in cfg:
                v = float(cfg[k])
                if not 1 <= v <= 240:
                    raise ValueError(f"{k} must be 1-240 minutes")
                clean[k] = v
        if "every" in cfg:
            clean["every"] = max(1, min(12, int(cfg["every"])))
        if "block_sites" in cfg:
            clean["block_sites"] = bool(cfg["block_sites"])
        self.app.settings.update({"pomodoro": clean})
        self.push()
        return self.config()

    def start_run(self) -> None:
        st = self._state()
        if st["phase"] != "idle":
            return
        self._enter("focus", {"phase": "idle", "round": 0, "dim": None})
        if self.config()["block_sites"]:
            focus = self.app.modules.get("focus")
            if focus and focus.running:
                focus.start_session(minutes=None, source="pomodoro")

    def pause(self) -> None:
        st = self._state()
        if st["phase"] != "idle" and st["ends_at"]:
            st["remaining"], st["ends_at"] = max(0, st["ends_at"] - time.time()), None
            self._save(st)

    def resume(self) -> None:
        st = self._state()
        if st["phase"] != "idle" and st["remaining"] is not None:
            st["ends_at"], st["remaining"] = time.time() + st["remaining"], None
            self._save(st)

    def skip(self) -> None:
        st = self._state()
        if st["phase"] != "idle":
            self._advance(st, completed=False)

    def stop_run(self) -> None:
        st = self._state()
        if st["phase"] == "focus":
            self._log_focus(st)
        self._restore_volume(st)
        self.db.kv_set("pomodoro", None)
        focus = self.app.modules.get("focus")
        if focus and focus.running:
            focus.end_pomodoro_session()
        self._wake.set()
        self.push()

    # ---------------------------------------------------------- transitions
    def _enter(self, phase: str, st: dict) -> None:
        minutes = self.config()[phase]
        st.update(phase=phase, ends_at=time.time() + minutes * 60, remaining=None, phase_started=time.time())
        if phase == "focus":
            self._restore_volume(st)
        else:
            self._dim_volume(st)
        log.info("Pomodoro -> %s (%s min), round %s", phase, minutes, st["round"])
        self._save(st)

    def _advance(self, st: dict, completed: bool) -> None:
        cfg = self.config()
        if st["phase"] == "focus":
            self._log_focus(st)
            st["round"] += 1
            nxt = "long" if st["round"] % cfg["every"] == 0 else "short"
            if completed:
                self.notify("🍅 Focus done!", f"Time for a {'long' if nxt == 'long' else 'short'} break "
                                             f"({int(cfg[nxt])} min). Music turned down.",
                            kind="timer", icon="coffee")
                self.app.bridge.emit("celebrate", {"reason": "pomodoro"})
        else:
            nxt = "focus"
            if completed:
                self.notify("🍅 Break's over", f"Back to focus for {int(cfg['focus'])} min. Music back up.",
                            kind="timer", icon="target")
        self._enter(nxt, st)

    def _log_focus(self, st: dict) -> None:
        if not st.get("phase_started"):
            return
        ended = time.time()
        minutes = (ended - st["phase_started"]) / 60
        if st.get("remaining") is not None:  # paused: count only the time actually spent
            minutes = max(0, self.config()["focus"] - st["remaining"] / 60)
        if minutes >= 1:
            self.db.execute("INSERT INTO focus_log(kind, started, ended, minutes) VALUES('pomodoro', ?, ?, ?)",
                            (st["phase_started"], ended, round(minutes, 2)))

    def _dim_volume(self, st: dict) -> None:
        if st.get("dim") or not (self.app.media and self.app.volume):
            return
        app_id = self.app.media.current_app_id()
        original = self.app.volume.get(app_id) if app_id else None
        if original is not None:
            self.app.volume.set(app_id, original * self.config()["dim_to"])
            st["dim"] = {"app_id": app_id, "original": original}

    def _restore_volume(self, st: dict) -> None:
        dim = st.get("dim")
        if dim and self.app.volume:
            self.app.volume.set(dim["app_id"], dim["original"])
        st["dim"] = None

    def _loop(self) -> None:
        while not self.stopping.is_set():
            wait = 3600.0
            try:
                st = self._state()
                if st["phase"] != "idle" and st["ends_at"]:
                    left = st["ends_at"] - time.time()
                    if left <= 0:
                        self._advance(st, completed=True)
                        continue
                    wait = left
            except Exception:
                log.exception("pomodoro tick failed")
                wait = 10
            self._wake.wait(timeout=min(wait, 3600))
            self._wake.clear()

    # ------------------------------------------------------------------ UI
    def get_stats(self) -> dict:
        since = time.time() - 20 * 7 * 86400
        return stats(self.db.query("SELECT started, minutes FROM focus_log WHERE started >= ?", (since,)))

    def snapshot(self) -> dict:
        st = self._state()
        cfg = self.config()
        total = cfg.get(st["phase"], cfg["focus"]) * 60 if st["phase"] != "idle" else cfg["focus"] * 60
        return {
            "phase": st["phase"], "round": st["round"], "config": cfg, "total": total,
            "ends_at": st["ends_at"] * 1000 if st["ends_at"] else None, "remaining": st["remaining"],
            "stats": self.get_stats(),
        }
