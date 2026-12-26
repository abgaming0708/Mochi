"""
modules.py - the plug-in system for Mochi's v2+ features.

Every feature (timers, pomodoro, clipboard, network monitor, AI...) is a
FeatureModule subclass living in its own file. The ModuleManager:

  * starts the enabled ones (each inside its own try/except - crash isolation),
  * stops a module when you switch it off in Settings → Modules, so a disabled
    module has no threads and uses zero CPU,
  * dispatches calls from JavaScript - but ONLY to methods the module lists in
    `actions`. Anything else is refused, so the web page can't call arbitrary Python.

Writing a new module:
    class Hello(FeatureModule):
        name, title = "hello", "Hello"
        def on_start(self): ...            # start threads here
        def on_stop(self): ...             # stop them here
        def snapshot(self): return {...}   # what the UI shows
        @property
        def actions(self): return {"wave": self.wave}
"""

from __future__ import annotations

import threading
import time
import traceback
from typing import TYPE_CHECKING, Any, Callable

from .logger import get_logger

if TYPE_CHECKING:  # avoid a circular import at runtime
    from .app import MochiApp

log = get_logger("modules")


class ModuleDisabled(Exception):
    pass


class FeatureModule:
    name: str = "base"
    title: str = "Base"
    default_enabled: bool = True
    description: str = ""

    def __init__(self, app: "MochiApp") -> None:
        self.app = app
        self.running = False
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

    # ---------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self.running:
            return
        self._stop_event = threading.Event()
        self.on_start()
        self.running = True
        self.push()

    def stop(self) -> None:
        if not self.running:
            return
        self._stop_event.set()
        try:
            self.on_stop()
        finally:
            self.running = False
            self._join_threads()
            self.push()

    def _join_threads(self, budget: float = 2.0) -> None:
        """Give this module's threads a moment to finish (they all watch `stopping`)."""
        deadline = time.monotonic() + budget
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(timeout=max(0.0, deadline - time.monotonic()))
        self._threads = [t for t in self._threads if t.is_alive()]

    def on_start(self) -> None: ...
    def on_stop(self) -> None: ...

    @property
    def stopping(self) -> threading.Event:
        """Threads wait on this: `while not self.stopping.wait(timeout): ...`"""
        return self._stop_event

    def spawn(self, target: Callable, name: str | None = None) -> threading.Thread:
        """Start a daemon thread whose crash is logged and shown on this module's card."""
        def runner():
            try:
                target()
            except Exception as e:
                if self._stop_event.is_set():
                    log.debug("module %s thread ended during shutdown: %s", self.name, e)
                    return
                log.error("module %s thread crashed:\n%s", self.name, traceback.format_exc())
                self.app.status.set_error(self.name, f"{type(e).__name__}: {e}")

        t = threading.Thread(target=runner, name=name or f"mod-{self.name}", daemon=True)
        t.start()
        self._threads = [x for x in self._threads if x.is_alive()] + [t]
        return t

    # ----------------------------------------------------------- UI glue
    def snapshot(self) -> dict[str, Any]:
        return {}

    def push(self) -> None:
        """Send this module's current state to the windows."""
        try:
            data = self.snapshot() if self.running else {}
        except Exception:
            log.exception("snapshot of %s failed", self.name)
            data = {}
        self.app.bridge.emit(f"mod:{self.name}", {"enabled": self.running, **data})

    @property
    def actions(self) -> dict[str, Callable[..., Any]]:
        return {}

    @property
    def offline_actions(self) -> dict[str, Callable[..., Any]]:
        """Read-only actions that are allowed even while the module is switched off (e.g. a preview)."""
        return {}

    # helpers
    @property
    def db(self):
        return self.app.db

    def notify(self, title: str, body: str, **kw) -> None:
        self.app.notifier.toast(title, body, **kw)


class ModuleManager:
    def __init__(self, app: "MochiApp") -> None:
        self.app = app
        self.modules: dict[str, FeatureModule] = {}

    def register(self, module: FeatureModule) -> None:
        self.modules[module.name] = module

    def get(self, name: str) -> FeatureModule | None:
        return self.modules.get(name)

    def is_enabled(self, name: str) -> bool:
        m = self.modules.get(name)
        configured = self.app.settings.get(f"modules.{name}")
        return bool(m.default_enabled if configured is None else configured)

    def start_enabled(self) -> None:
        for name, m in self.modules.items():
            if self.is_enabled(name):
                self._start(m)
            else:
                m.push()  # let the UI know it's off

    def _start(self, m: FeatureModule) -> None:
        try:
            m.start()
            self.app.status.set_ok(m.name)
        except Exception as e:
            log.exception("module %s failed to start", m.name)
            self.app.status.set_error(m.name, f"{type(e).__name__}: {e}")

    def set_enabled(self, name: str, enabled: bool) -> None:
        m = self.modules.get(name)
        if not m:
            raise KeyError(name)
        self.app.settings.update({"modules": {name: bool(enabled)}})
        if enabled:
            self._start(m)
        else:
            try:
                m.stop()
            except Exception:
                log.exception("module %s failed to stop", name)
        self.app.bridge.emit("module_list", self.listing())

    def listing(self) -> list[dict[str, Any]]:
        return [{"name": n, "title": m.title, "description": m.description, "enabled": m.running}
                for n, m in self.modules.items()]

    def call(self, name: str, action: str, args: dict | None = None) -> Any:
        m = self.modules.get(name)
        if m is None:
            raise KeyError(f"unknown module {name!r}")
        if not m.running:
            fn = m.offline_actions.get(action)
            if fn is None:
                raise ModuleDisabled(f"{m.title} is turned off in Settings → Modules")
            return fn(**(args or {}))
        fn = m.actions.get(action)
        if fn is None:
            raise PermissionError(f"{name}.{action} is not an allowed action")
        return fn(**(args or {}))

    def stop_all(self) -> None:
        for m in self.modules.values():
            try:
                m.stop()
            except Exception:
                log.debug("stop %s failed", m.name, exc_info=True)

    def push_all(self) -> None:
        for m in self.modules.values():
            m.push()
