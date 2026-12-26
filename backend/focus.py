"""
focus.py - Focus mode: a timed session that (optionally) blocks distracting sites.

Blocking edits the hosts file through the admin helper (hosts_helper.py), which
asks for permission with a UAC prompt only when blocking starts or ends. If you
say "No", the session simply runs without blocking and the card says so.

Crash/restart safety: the session lives in the database. Whenever this module
starts (every Mochi start), if no session is active but Mochi lines are still
in the hosts file (crash, restart, power cut), they are removed.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from . import hosts_helper
from .logger import get_logger
from .modules import FeatureModule

log = get_logger("focus")

DEFAULT_SITES = ["youtube.com", "instagram.com", "facebook.com", "tiktok.com", "x.com"]


class FocusModule(FeatureModule):
    name = "focus"
    title = "Focus mode"
    description = "Timed focus sessions that can block distracting sites"

    def __init__(self, app, run_elevated: Callable[..., str] = hosts_helper.run_elevated,
                 read_hosts: Callable[[], str] = hosts_helper.read_hosts) -> None:
        super().__init__(app)
        self._run_elevated = run_elevated
        self._read_hosts = read_hosts
        self._busy = threading.Lock()
        self._session_lock = threading.Lock()   # ending a session must happen exactly once
        self.message = ""

    def on_start(self) -> None:
        self._wake = threading.Event()
        self.spawn(self._startup_cleanup, "focus-cleanup")
        self.spawn(self._loop, "focus")

    def on_stop(self) -> None:
        self._wake.set()

    # ---------------------------------------------------------------- state
    def sites(self) -> list[str]:
        return self.app.settings.get("focus.sites") or list(DEFAULT_SITES)

    def session(self) -> dict | None:
        return self.db.kv_get("focus_session")

    @property
    def actions(self):
        return {"start": self.start_session, "stop": self.stop_session, "set_sites": self.set_sites,
                "cleanup": self.force_cleanup}

    def set_sites(self, sites: list[str]) -> list[str]:
        clean = hosts_helper.validate_domains(list(sites)) if sites else []
        self.app.settings.update({"focus": {"sites": clean}})
        self.push()
        return clean

    def blocked_now(self) -> bool:
        try:
            return hosts_helper.has_block(self._read_hosts())
        except Exception:
            return False

    # ------------------------------------------------------------- sessions
    def start_session(self, minutes: float | None = 50, block: bool = True, source: str = "manual") -> dict:
        if self.session():
            raise ValueError("A focus session is already running")
        if minutes is not None:
            minutes = float(minutes)
            if not 1 <= minutes <= 480:
                raise ValueError("Focus sessions can be 1-480 minutes")
        sess = {"started": time.time(), "ends_at": time.time() + minutes * 60 if minutes else None,
                "source": source, "blocking": False, "block_wanted": bool(block and self.sites())}
        self.db.kv_set("focus_session", sess)
        self.message = "Asking Windows for permission to block sites…" if sess["block_wanted"] else ""
        self._wake.set()
        self.push()
        if sess["block_wanted"]:
            self.spawn(lambda: self._apply_block(True), "focus-block")
        return sess

    def end_pomodoro_session(self) -> None:
        s = self.session()
        if s and s.get("source") == "pomodoro":
            self.stop_session()

    def stop_session(self) -> bool:
        with self._session_lock:          # the timer and startup cleanup may race here
            s = self.session()
            if not s:
                return False
            self.db.kv_set("focus_session", None)
        minutes = (time.time() - s["started"]) / 60
        if s.get("source") == "manual" and minutes >= 1:
            self.db.execute("INSERT INTO focus_log(kind, started, ended, minutes) VALUES('focus', ?, ?, ?)",
                            (s["started"], time.time(), round(minutes, 2)))
        self.message = ""
        self._wake.set()
        self.push()
        if s.get("blocking") or self.blocked_now():
            self.spawn(lambda: self._apply_block(False), "focus-unblock")
        log.info("Focus session ended after %.1f min", minutes)
        return True

    def force_cleanup(self) -> None:
        if not self.session():
            self.spawn(lambda: self._apply_block(False), "focus-unblock")

    def _apply_block(self, on: bool) -> None:
        with self._busy:
            result = self._run_elevated("apply", self.sites()) if on else self._run_elevated("clear")
            s = self.session()
            if on:
                if s:
                    s["blocking"] = result == "ok"
                    self.db.kv_set("focus_session", s)
                self.message = {
                    "ok": f"Blocking {len(self.sites())} sites until the session ends.",
                    "declined": "Running without site blocking (admin permission was declined).",
                }.get(result, "Couldn't block sites - focusing without blocking.")
                if result == "ok" and not s:   # session ended while UAC was open: undo
                    self._run_elevated("clear")
            else:
                self.message = "" if result == "ok" else \
                    "Sites may still be blocked - click 'Unblock now' to try again."
            log.info("Site blocking %s -> %s", "on" if on else "off", result)
            self.push()

    def _startup_cleanup(self) -> None:
        s = self.session()
        if s and s.get("ends_at") and s["ends_at"] < time.time():
            self.stop_session()   # ended while Mochi was closed
            return
        if not s and self.blocked_now():
            log.warning("Leftover Mochi block in hosts file with no session - removing it")
            self.message = "Removing leftover site blocks from last time…"
            self.push()
            self._apply_block(False)

    def _loop(self) -> None:
        while not self.stopping.is_set():
            s = self.session()
            wait = 3600.0
            if s and s.get("ends_at"):
                left = s["ends_at"] - time.time()
                if left <= 0:
                    if self.stop_session():
                        self.notify("🎯 Focus session complete", "Nice work! Sites are unblocked again.",
                                    kind="timer", icon="target")
                        self.app.bridge.emit("celebrate", {"reason": "focus"})
                    continue
                wait = left
            self._wake.wait(timeout=wait)
            self._wake.clear()

    def snapshot(self) -> dict:
        s = self.session()
        return {
            "sites": self.sites(),
            "session": {**s, "ends_at": s["ends_at"] * 1000 if s.get("ends_at") else None,
                        "started": s["started"] * 1000} if s else None,
            "message": self.message,
            "blocked_now": self.blocked_now(),
        }
