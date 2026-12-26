"""
student.py - weekly class timetable + assignment/viva deadlines, with reminders.

Reminders (toasts):
  * 10 minutes before each class
  * 1 day and 2 hours before each deadline
Each reminder is remembered in reminders_sent, so you never get it twice, even
across restarts. The thread sleeps until the next reminder is due.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("student")

_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
CLASS_LEAD = 10 * 60
DEADLINE_LEADS = {"1d": 24 * 3600, "2h": 2 * 3600}
KINDS = ("assignment", "viva", "exam", "quiz", "other")


def _text(value: Any, field: str, max_len: int = 80, required: bool = True) -> str:
    s = str(value or "").strip()[:max_len]
    if required and not s:
        raise ValueError(f"{field} is required")
    return s


def _hhmm(value: str) -> str:
    if not _HHMM.match(str(value)):
        raise ValueError("Times must look like 09:30")
    return str(value)


def class_occurrences(cls: dict, start: datetime, days: int = 8) -> list[datetime]:
    """Start datetimes of this class from `start` (inclusive) for `days` days."""
    h, m = map(int, cls["start"].split(":"))
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        if d.weekday() == cls["day"]:
            out.append(d.replace(hour=h, minute=m, second=0, microsecond=0))
    return out


def next_class(classes: list[dict], now: datetime) -> dict | None:
    """The class happening now, or the next one within a week."""
    best = None
    for c in classes:
        for t in class_occurrences(c, now.replace(hour=0, minute=0, second=0, microsecond=0)):
            eh, em = map(int, c["end"].split(":"))
            end = t.replace(hour=eh, minute=em)
            if end > now and (best is None or t < best[0]):
                best = (t, c, end)
    if not best:
        return None
    t, c, end = best
    return {**c, "starts_at": t.timestamp() * 1000, "ends_at": end.timestamp() * 1000, "ongoing": t <= now}


def due_reminders(classes: list[dict], deadlines: list[dict], now: datetime) -> tuple[list[tuple[str, str, str]], float]:
    """([(key, title, body) due now], seconds until the next reminder)."""
    due, next_in = [], 3600.0
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for c in classes:
        for t in class_occurrences(c, today - timedelta(days=1), days=9):
            at = t - timedelta(seconds=CLASS_LEAD)
            if at <= now < t:
                room = f" in {c['room']}" if c["room"] else ""
                due.append((f"class:{c['id']}:{t:%Y-%m-%d}", f"📚 {c['subject']} in 10 min",
                            f"Starts at {t:%H:%M}{room}"))
            elif at > now:
                next_in = min(next_in, (at - now).total_seconds())
    for d in deadlines:
        if d["done"]:
            continue
        due_at = datetime.fromtimestamp(d["due"])
        for tag, lead in DEADLINE_LEADS.items():
            at = due_at - timedelta(seconds=lead)
            if at <= now < due_at:
                when = "tomorrow" if tag == "1d" else "in 2 hours"
                due.append((f"dl:{d['id']}:{tag}", f"⏳ {d['title']} due {when}",
                            f"{d['subject'] or d['kind'].title()} · {due_at:%a %d %b, %H:%M}"))
            elif at > now:
                next_in = min(next_in, (at - now).total_seconds())
    return due, next_in


def urgency(due: float, now: float) -> str:
    left = due - now
    if left < 0:
        return "overdue"
    if left < 24 * 3600:
        return "urgent"
    if left < 3 * 24 * 3600:
        return "soon"
    return "later"


class StudentModule(FeatureModule):
    name = "student"
    title = "Student mode"
    description = "Class timetable, deadlines and reminders"

    def on_start(self) -> None:
        self._wake = threading.Event()
        self.spawn(self._loop, "student")

    def on_stop(self) -> None:
        self._wake.set()

    def on_wake_from_sleep(self) -> None:
        self._wake.set()

    def _changed(self) -> None:
        self._wake.set()
        self.push()

    @property
    def actions(self):
        return {"add_class": self.add_class, "update_class": self.update_class, "delete_class": self.delete_class,
                "add_deadline": self.add_deadline, "update_deadline": self.update_deadline,
                "set_done": self.set_done, "delete_deadline": self.delete_deadline,
                "next_class": self.get_next_class}

    # ---------------------------------------------------------------- classes
    def _class_fields(self, subject, room, day, start, end) -> tuple:
        day = int(day)
        if not 0 <= day <= 6:
            raise ValueError("day must be 0 (Mon) .. 6 (Sun)")
        start, end = _hhmm(start), _hhmm(end)
        if end <= start:
            raise ValueError("A class must end after it starts")
        return _text(subject, "Subject"), _text(room, "Room", 40, False), day, start, end

    def add_class(self, subject, day, start, end, room="") -> dict:
        cid = self.db.execute('INSERT INTO classes(subject, room, day, start, "end") VALUES(?,?,?,?,?)',
                              self._class_fields(subject, room, day, start, end))
        self._changed()
        return {"id": cid}

    def update_class(self, id, subject, day, start, end, room="") -> None:
        self.db.execute('UPDATE classes SET subject=?, room=?, day=?, start=?, "end"=? WHERE id=?',
                        (*self._class_fields(subject, room, day, start, end), int(id)))
        self._changed()

    def delete_class(self, id) -> None:
        self.db.execute("DELETE FROM classes WHERE id=?", (int(id),))
        self._changed()

    # --------------------------------------------------------------- deadlines
    def _due(self, due) -> float:
        """Accepts epoch milliseconds (from JS) or an ISO string."""
        if isinstance(due, (int, float)):
            return float(due) / 1000
        return datetime.fromisoformat(str(due)).timestamp()

    def add_deadline(self, title, due, subject="", kind="assignment", priority=2) -> dict:
        if kind not in KINDS:
            raise ValueError("unknown kind")
        did = self.db.execute("INSERT INTO deadlines(title, subject, kind, due, priority) VALUES(?,?,?,?,?)",
                              (_text(title, "Title"), _text(subject, "Subject", 60, False), kind,
                               self._due(due), max(1, min(3, int(priority)))))
        self._changed()
        return {"id": did}

    def update_deadline(self, id, title, due, subject="", kind="assignment", priority=2) -> None:
        if kind not in KINDS:
            raise ValueError("unknown kind")
        self.db.execute("UPDATE deadlines SET title=?, subject=?, kind=?, due=?, priority=? WHERE id=?",
                        (_text(title, "Title"), _text(subject, "Subject", 60, False), kind,
                         self._due(due), max(1, min(3, int(priority))), int(id)))
        self.db.execute("DELETE FROM reminders_sent WHERE key LIKE ?", (f"dl:{int(id)}:%",))
        self._changed()

    def set_done(self, id, done=True) -> None:
        self.db.execute("UPDATE deadlines SET done=? WHERE id=?", (1 if done else 0, int(id)))
        self._changed()

    def delete_deadline(self, id) -> None:
        self.db.execute("DELETE FROM deadlines WHERE id=?", (int(id),))
        self._changed()

    # -------------------------------------------------------------- reminders
    def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                due, next_in = due_reminders(self._classes(), self._deadlines(), datetime.now())
                for key, title, body in due:
                    if not self.db.one("SELECT 1 FROM reminders_sent WHERE key=?", (key,)):
                        self.db.execute("INSERT INTO reminders_sent(key, sent) VALUES(?, ?)", (key, time.time()))
                        self.notify(title, body, kind="student")
                # forget reminders older than 30 days
                self.db.execute("DELETE FROM reminders_sent WHERE sent < ?", (time.time() - 30 * 86400,))
            except Exception:
                log.exception("student reminders failed")
                next_in = 60
            self._wake.wait(timeout=max(1.0, min(next_in + 0.5, 3600)))
            self._wake.clear()

    # ---------------------------------------------------------------------- UI
    def _classes(self) -> list[dict]:
        return self.db.query('SELECT id, subject, room, day, start, "end", source FROM classes ORDER BY day, start')

    def _deadlines(self) -> list[dict]:
        return self.db.query("SELECT * FROM deadlines ORDER BY done, due")

    def get_next_class(self) -> dict | None:
        return next_class(self._classes(), datetime.now())

    def snapshot(self) -> dict:
        now = time.time()
        return {
            "classes": self._classes(),
            "next_class": self.get_next_class(),
            "deadlines": [{**d, "due": d["due"] * 1000, "done": bool(d["done"]), "urgency": urgency(d["due"], now)}
                          for d in self._deadlines()],
        }
