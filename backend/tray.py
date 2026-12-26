"""
tray.py - the system-tray icon (pystray). Runs on its own thread.

`actions` is a dict of plain callables supplied by app.py, so this file knows
nothing about windows or media - it only builds a menu.
"""

from __future__ import annotations

import threading
from typing import Callable

from PIL import Image

from . import paths
from .logger import get_logger

log = get_logger("tray")


def load_icon_image() -> Image.Image:
    try:
        return Image.open(paths.resource("assets", "mochi.png"))
    except Exception:
        return Image.new("RGBA", (64, 64), (244, 166, 205, 255))  # plain pink fallback


class Tray:
    def __init__(self, actions: dict[str, Callable[[], None]], is_island: Callable[[], bool]) -> None:
        self.actions = actions
        self.is_island = is_island
        self.icon = None

    def _call(self, name: str):
        def handler(icon=None, item=None):
            try:
                self.actions[name]()
            except Exception:
                log.exception("tray action %s failed", name)

        return handler

    def start(self) -> None:
        import pystray

        Item = pystray.MenuItem
        menu = pystray.Menu(
            Item("Open Mochi", self._call("show_main"), default=True),  # left-click/double-click
            Item("Dynamic Island", self._call("toggle_island"), checked=lambda _i: self.is_island()),
            pystray.Menu.SEPARATOR,
            Item("Play / Pause", self._call("play_pause")),
            Item("Next track", self._call("next")),
            Item("Previous track", self._call("previous")),
            pystray.Menu.SEPARATOR,
            Item("Quit Mochi", self._call("quit")),
        )
        self.icon = pystray.Icon("Mochi", load_icon_image(), "Mochi", menu)
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()

    def notify(self, title: str, message: str) -> None:
        try:
            if self.icon:
                self.icon.notify(message, title)
        except Exception:
            log.debug("notify failed", exc_info=True)

    def refresh(self) -> None:
        try:
            if self.icon:
                self.icon.update_menu()
        except Exception:
            pass

    def stop(self) -> None:
        try:
            if self.icon:
                self.icon.stop()
        except Exception:
            pass
