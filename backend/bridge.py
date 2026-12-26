"""
bridge.py - the one-way "push" channel from Python to the web UI.

Python never touches the DOM. Backend modules call
    bridge.emit("media", {...})
and every visible window receives it in JavaScript:
    window.mochiReceive("media", {...})

How a message travels (and why):
  * Preferred: WebView2's PostWebMessageAsString. It delivers plain data to a
    'message' listener in bridge.js. Unlike executing a script, it doesn't make
    the browser compile and keep a new script for every update - that matters
    for an app that runs for days (album art, live tables, AI streaming).
  * Fallback: window.run_js(...) if the native channel isn't available.

Rules that keep the UI smooth and memory flat:
  * Nothing here waits for the page, so background threads never block.
  * Hidden/minimised windows get NO pushes. When a window becomes visible its JS
    calls api.get_snapshot(name) and receives only the events that CHANGED while
    it was hidden (per-window versions), not everything again.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from .logger import get_logger

log = get_logger("bridge")


class Bridge:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[str, Any] = {}   # name -> pywebview Window
        self._ready: set[str] = set()        # windows whose page has loaded
        self._active: dict[str, bool] = {}   # windows currently visible
        self._last: dict[str, Any] = {}      # event -> last payload
        self._ver: dict[str, int] = {}       # event -> version of that payload
        self._seen: dict[str, dict[str, int]] = {}   # window -> event -> version it has
        self._counter = 0
        self._native_ok: dict[str, bool] = {}
        self.listeners: list = []            # Python code that also wants every event (the island)

    # -------------------------------------------------------------- windows
    def attach(self, name: str, window: Any) -> None:
        with self._lock:
            self._windows[name] = window
            self._ready.discard(name)        # a replaced window starts from scratch
            self._native_ok.pop(name, None)
            self._active.setdefault(name, True)
            self._seen.setdefault(name, {})

    def mark_ready(self, name: str) -> None:
        """A page (re)loaded: it has nothing yet."""
        with self._lock:
            self._ready.add(name)
            self._seen[name] = {}

    def set_active(self, name: str, active: bool) -> None:
        with self._lock:
            self._active[name] = active
        # Tell the page so it can pause/resume its animations and timers.
        self._send(name, "visibility", {"active": active})

    def is_active(self, name: str) -> bool:
        with self._lock:
            return self._active.get(name, False)

    def is_ready(self, name: str) -> bool:
        with self._lock:
            return name in self._ready

    def close(self) -> None:
        """Mochi is quitting: stop delivering. A call into a closing window would never return."""
        with self._lock:
            self._ready.clear()
            self._windows.clear()

    # --------------------------------------------------------------- events
    def emit(self, event: str, payload: Any) -> None:
        with self._lock:
            self._counter += 1
            self._last[event] = payload
            self._ver[event] = self._counter
            targets = [n for n in self._windows if n in self._ready and self._active.get(n)]
            for n in targets:
                self._seen.setdefault(n, {})[event] = self._counter
        for name in targets:
            self._send(name, event, payload)
        for listen in self.listeners:
            try:
                listen(event, payload)
            except Exception:
                log.exception("event listener failed for %s", event)

    def send(self, name: str, event: str, payload: Any) -> None:
        """A message for one window only. Not remembered, so never replayed."""
        self._send(name, event, payload)

    def snapshot(self, name: str | None = None) -> dict[str, Any]:
        """Everything (name=None), or only what window `name` hasn't received yet."""
        with self._lock:
            if name is None or name not in self._windows:
                return dict(self._last)
            seen = self._seen.setdefault(name, {})
            out = {e: p for e, p in self._last.items() if seen.get(e) != self._ver[e]}
            for e in out:
                seen[e] = self._ver[e]
            return out

    # ------------------------------------------------------------- delivery
    def _send(self, name: str, event: str, payload: Any) -> None:
        with self._lock:
            window = self._windows.get(name)
            ready = name in self._ready
        if window is None or not ready:
            return
        if self._native_ok.get(name, True) and self._post(name, window, json.dumps([event, payload])):
            return
        try:
            script = f"window.mochiReceive && window.mochiReceive({json.dumps(event)}, {json.dumps(payload)})"
            window.run_js(script)
        except Exception:  # window closing, webview not ready, ... never fatal
            log.debug("run_js to %s failed for %s", name, event, exc_info=True)

    def _post(self, name: str, window: Any, text: str) -> bool:
        """WebView2 PostWebMessageAsString on the UI thread (non-blocking)."""
        try:
            from System import Action  # pythonnet, available with pywebview on Windows

            wv = window.native.browser.webview

            def deliver():
                try:
                    wv.CoreWebView2.PostWebMessageAsString(text)
                except Exception:
                    log.debug("PostWebMessage to %s failed", name, exc_info=True)

            wv.BeginInvoke(Action(deliver))
            return True
        except Exception:
            if self._native_ok.get(name, True):
                log.info("Native message channel unavailable for %s; using run_js", name)
            self._native_ok[name] = False
            return False
