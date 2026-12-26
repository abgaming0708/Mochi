"""
notes.py - quick markdown notes + a to-do list with due dates.
The AI assistant uses the same functions (add_note, add_todo...), and the
Home page shows the open to-dos.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("notes")

MAX_TITLE, MAX_BODY, MAX_TODO = 120, 50_000, 300


def parse_due(due: Any) -> float | None:
    """epoch ms (from JS) / ISO string (from the AI) / None -> epoch seconds."""
    if due in (None, "", 0):
        return None
    if isinstance(due, (int, float)):
        return float(due) / 1000
    return datetime.fromisoformat(str(due).replace("Z", "")).timestamp()


class NotesModule(FeatureModule):
    name = "notes"
    title = "Notes & to-dos"
    description = "Markdown notes and a to-do list (shown on Home, used by the AI)"

    @property
    def actions(self):
        return {"add_note": self.add_note, "update_note": self.update_note, "delete_note": self.delete_note,
                "pin_note": self.pin_note, "add_todo": self.add_todo, "set_todo_done": self.set_todo_done,
                "delete_todo": self.delete_todo, "update_todo": self.update_todo}

    # -------------------------------------------------------------- notes
    def add_note(self, title: str = "", body: str = "") -> dict:
        now = time.time()
        nid = self.db.execute("INSERT INTO notes(title, body, created, updated) VALUES(?,?,?,?)",
                              (str(title)[:MAX_TITLE], str(body)[:MAX_BODY], now, now))
        self.push()
        return {"id": nid}

    def update_note(self, id: int, title: str, body: str) -> None:
        self.db.execute("UPDATE notes SET title=?, body=?, updated=? WHERE id=?",
                        (str(title)[:MAX_TITLE], str(body)[:MAX_BODY], time.time(), int(id)))
        self.push()

    def pin_note(self, id: int, pinned: bool = True) -> None:
        self.db.execute("UPDATE notes SET pinned=? WHERE id=?", (1 if pinned else 0, int(id)))
        self.push()

    def delete_note(self, id: int) -> None:
        self.db.execute("DELETE FROM notes WHERE id=?", (int(id),))
        self.push()

    # -------------------------------------------------------------- to-dos
    def add_todo(self, text: str, due: Any = None) -> dict:
        text = str(text).strip()[:MAX_TODO]
        if not text:
            raise ValueError("A to-do needs some text")
        tid = self.db.execute("INSERT INTO todos(text, due, created) VALUES(?,?,?)", (text, parse_due(due), time.time()))
        self.push()
        return {"id": tid}

    def update_todo(self, id: int, text: str, due: Any = None) -> None:
        self.db.execute("UPDATE todos SET text=?, due=? WHERE id=?", (str(text).strip()[:MAX_TODO], parse_due(due), int(id)))
        self.push()

    def set_todo_done(self, id: int, done: bool = True) -> None:
        self.db.execute("UPDATE todos SET done=? WHERE id=?", (1 if done else 0, int(id)))
        self.push()

    def delete_todo(self, id: int) -> None:
        self.db.execute("DELETE FROM todos WHERE id=?", (int(id),))
        self.push()

    def open_todos(self) -> list[dict]:
        return self.db.query("SELECT id, text, due FROM todos WHERE done=0 ORDER BY due IS NULL, due, id")

    def snapshot(self) -> dict:
        notes = self.db.query("SELECT * FROM notes ORDER BY pinned DESC, updated DESC")
        todos = self.db.query("SELECT * FROM todos ORDER BY done, due IS NULL, due, id DESC")
        return {
            "notes": [{**n, "pinned": bool(n["pinned"]), "updated": n["updated"] * 1000} for n in notes],
            "todos": [{**t, "done": bool(t["done"]), "due": t["due"] * 1000 if t["due"] else None} for t in todos],
        }
