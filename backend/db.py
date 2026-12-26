"""
db.py - Mochi's local SQLite database: %APPDATA%\\Mochi\\mochi.db

  * One connection shared by all threads, protected by a lock (SQLite calls are
    tiny, so this never blocks anything noticeably).
  * WAL journal mode: a crash or power cut can't corrupt committed data.
  * MIGRATIONS: a list of SQL scripts. The database remembers how many it has
    applied (PRAGMA user_version), so updating Mochi adds new tables/columns
    without ever losing your data. NEVER edit an old migration - append a new one.
  * If the file is corrupted it's renamed to mochi.corrupt-<time>.db and a fresh
    database is created, instead of crashing the app.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from . import paths
from .logger import get_logger

log = get_logger("db")

MIGRATIONS: list[str] = [
    # 1 - v2: key/value state, timers, alarms, focus log, student mode
    """
    CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE timers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        label TEXT NOT NULL DEFAULT '',
        duration REAL NOT NULL,          -- seconds
        ends_at REAL,                    -- epoch seconds while running
        remaining REAL,                  -- seconds left while paused
        state TEXT NOT NULL DEFAULT 'running'   -- running | paused | done
    );
    CREATE TABLE alarms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        label TEXT NOT NULL DEFAULT '',
        hour INTEGER NOT NULL, minute INTEGER NOT NULL,
        days TEXT NOT NULL DEFAULT '',   -- e.g. "0,1,2,3,4" (Mon=0); empty = once
        action TEXT NOT NULL DEFAULT 'sound',   -- sound | music
        enabled INTEGER NOT NULL DEFAULT 1,
        last_fired TEXT                  -- "YYYY-MM-DD HH:MM" of last ring
    );
    CREATE TABLE focus_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,              -- pomodoro | focus
        started REAL NOT NULL, ended REAL NOT NULL,
        minutes REAL NOT NULL
    );
    CREATE INDEX focus_log_started ON focus_log(started);
    CREATE TABLE classes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subject TEXT NOT NULL, room TEXT NOT NULL DEFAULT '',
        day INTEGER NOT NULL,            -- Mon=0 .. Sun=6
        start TEXT NOT NULL, "end" TEXT NOT NULL   -- "HH:MM"
    );
    CREATE TABLE deadlines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'assignment',   -- assignment | viva | exam | other
        due REAL NOT NULL,               -- epoch seconds
        priority INTEGER NOT NULL DEFAULT 2,       -- 1 high .. 3 low
        done INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE reminders_sent (key TEXT PRIMARY KEY, sent REAL NOT NULL);
    """,
    # 2 - v3: clipboard history, downloads sorter undo log
    """
    CREATE TABLE clip_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,              -- text | image
        text TEXT, image TEXT, thumb TEXT,
        hash TEXT NOT NULL,
        created REAL NOT NULL,
        pinned INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX clip_hash ON clip_items(hash);
    CREATE TABLE download_moves (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        src TEXT NOT NULL, dst TEXT NOT NULL,
        at REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0
    );
    """,
    # 3 - v4: LAN devices, USB events
    """
    CREATE TABLE lan_devices (
        mac TEXT PRIMARY KEY,
        nickname TEXT NOT NULL DEFAULT '',
        ip TEXT, hostname TEXT, vendor TEXT,
        first_seen REAL NOT NULL, last_seen REAL NOT NULL,
        known INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE usb_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL, action TEXT NOT NULL,   -- added | removed
        drive TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT ''
    );
    """,
    # 4 - v5: AI chats, notes, to-dos
    """
    CREATE TABLE chats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL DEFAULT 'New chat',
        created REAL NOT NULL, updated REAL NOT NULL
    );
    CREATE TABLE chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        role TEXT NOT NULL,              -- user | assistant | tool
        content TEXT NOT NULL DEFAULT '',
        tool_calls TEXT,                 -- JSON (assistant asked for tools)
        tool_name TEXT,                  -- for role=tool
        chips TEXT,                      -- JSON list of action chips shown in the UI
        created REAL NOT NULL
    );
    CREATE INDEX chat_messages_chat ON chat_messages(chat_id);
    CREATE TABLE notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
        pinned INTEGER NOT NULL DEFAULT 0,
        created REAL NOT NULL, updated REAL NOT NULL
    );
    CREATE TABLE todos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL, due REAL,
        done INTEGER NOT NULL DEFAULT 0,
        created REAL NOT NULL
    );
    """,
    # 5 - where a class/deadline came from, ready for a school sync (what you type yourself is 'manual')
    """
    ALTER TABLE classes ADD COLUMN source TEXT NOT NULL DEFAULT 'manual';
    ALTER TABLE classes ADD COLUMN external_id TEXT;
    ALTER TABLE deadlines ADD COLUMN source TEXT NOT NULL DEFAULT 'manual';
    ALTER TABLE deadlines ADD COLUMN external_id TEXT;
    CREATE INDEX deadlines_ext ON deadlines(source, external_id);
    """,
]


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else paths.data_dir() / "mochi.db"
        self._lock = threading.RLock()
        self.conn = self._open()

    # --------------------------------------------------------------- opening
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False, timeout=5, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=3000")
            return conn
        except Exception:
            conn.close()  # release the file so a damaged one can be moved aside
            raise

    def _open(self) -> sqlite3.Connection:
        # Only a file that is genuinely damaged is moved aside. A failing migration is
        # a bug in Mochi, not corruption: it is rolled back and raised, data untouched.
        conn = None
        try:
            conn = self._connect()
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("quick_check failed")
        except sqlite3.DatabaseError as e:
            log.error("Database problem (%s) - backing it up and starting fresh", e)
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
            stamp = int(time.time())
            for suffix in ("", "-wal", "-shm"):
                src = Path(str(self.path) + suffix)
                if src.exists():
                    try:
                        os.replace(src, self.path.with_name(f"mochi.corrupt-{stamp}.db{suffix}"))
                    except OSError:
                        log.exception("could not move %s", src)
            conn = self._connect()
        self._migrate(conn)
        return conn

    def _migrate(self, conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            log.info("Applying database migration %d", number)
            conn.execute("BEGIN")
            try:
                for stmt in _split_sql(script):
                    conn.execute(stmt)
                conn.execute(f"PRAGMA user_version = {number}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    @property
    def version(self) -> int:
        with self._lock:
            return self.conn.execute("PRAGMA user_version").fetchone()[0]

    # ---------------------------------------------------------------- access
    def execute(self, sql: str, params: tuple | dict = ()) -> int:
        """Run a write; returns lastrowid (for INSERT) or rowcount."""
        with self._lock:
            cur = self.conn.execute(sql, params)
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    # key/value store for small JSON state blobs (stopwatch, pomodoro, sleep timer...)
    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM kv WHERE key = ?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def kv_set(self, key: str, value: Any) -> None:
        if value is None:
            self.execute("DELETE FROM kv WHERE key = ?", (key,))
        else:
            self.execute("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, json.dumps(value)))

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except Exception:
                pass


def _split_sql(script: str) -> list[str]:
    """Split a migration script into statements. Comments are removed FIRST, so a ';'
    inside a comment can't split a statement. (Our scripts never put ';' or '--' in strings.)"""
    no_comments = "\n".join(line.split("--", 1)[0] for line in script.splitlines())
    return [stmt.strip() for stmt in no_comments.split(";") if stmt.strip()]
