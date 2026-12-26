"""
safety.py - Mochi's "never crash silently" toolkit.

  install_global_hooks()  -> logs ANY unhandled exception (main thread, other threads).
  asyncio_exception_handler -> plug into an asyncio loop for the same effect.
  ModuleStatus            -> remembers which module is healthy / broken so the UI
                             can show a small error state in just that card.
  guarded(...)            -> decorator: run a function, log + swallow any error.
"""

from __future__ import annotations

import functools
import sys
import threading
import traceback
from typing import Any, Callable

from .logger import get_logger

log = get_logger("safety")


# --------------------------------------------------------------------------- #
# Global hooks
# --------------------------------------------------------------------------- #
def install_global_hooks() -> None:
    def excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.critical("Unhandled exception:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))

    def thread_excepthook(args: threading.ExceptHookArgs):
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        log.error(
            "Unhandled exception in thread %s:\n%s",
            name,
            "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
        )

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook


def asyncio_exception_handler(loop, context: dict) -> None:
    """Use with loop.set_exception_handler(asyncio_exception_handler)."""
    exc = context.get("exception")
    msg = context.get("message", "")
    if exc:
        log.error("asyncio error: %s\n%s", msg, "".join(traceback.format_exception(exc)))
    else:
        log.error("asyncio error: %s", msg)


# --------------------------------------------------------------------------- #
# Per-module health, shown in the UI
# --------------------------------------------------------------------------- #
class ModuleStatus:
    """Thread-safe {module_name: {"ok": bool, "error": str|None}} registry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._status: dict[str, dict[str, Any]] = {}
        self._listeners: list[Callable[[dict], None]] = []

    def on_change(self, fn: Callable[[dict], None]) -> None:
        self._listeners.append(fn)

    def set_ok(self, name: str) -> None:
        self._set(name, True, None)

    def set_error(self, name: str, error: str) -> None:
        self._set(name, False, error)

    def _set(self, name: str, ok: bool, error: str | None) -> None:
        with self._lock:
            new = {"ok": ok, "error": error}
            if self._status.get(name) == new:
                return
            self._status[name] = new
            snapshot = dict(self._status)
        for fn in self._listeners:
            try:
                fn(snapshot)
            except Exception:  # a listener must never break the caller
                log.exception("ModuleStatus listener failed")

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._status)


def guarded(name: str, status: ModuleStatus | None = None, default: Any = None):
    """
    Decorator for "fire and forget" functions: errors are logged (and reported
    to `status` under `name`) instead of propagating.

        @guarded("weather", status)
        def refresh(): ...
    """

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as e:  # noqa: BLE001 - that's the whole point
                log.exception("[%s] %s failed", name, fn.__name__)
                if status is not None:
                    status.set_error(name, f"{type(e).__name__}: {e}")
                return default

        return wrapper

    return deco


def start_thread(name: str, target: Callable, *args, status: ModuleStatus | None = None) -> threading.Thread:
    """Start a daemon thread whose crash is logged and reported instead of lost."""

    def runner():
        try:
            target(*args)
        except Exception as e:  # noqa: BLE001
            log.exception("Thread %s crashed", name)
            if status is not None:
                status.set_error(name, f"{type(e).__name__}: {e}")

    t = threading.Thread(target=runner, name=name, daemon=True)
    t.start()
    return t
