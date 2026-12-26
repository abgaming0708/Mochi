"""
screenshot.py - Ctrl+Alt+S: grab the screen, then pick "full screen" or drag a region.

How it works (and why it's smooth):
  1. The hotkey takes a full screenshot of every monitor IMMEDIATELY (so menus
     and tooltips are captured exactly as they were).
  2. A borderless, always-on-top window covering all monitors shows that frozen
     image. Drag to select a region, Enter/double-click for full screen, Esc to cancel.
  3. The result is saved to Pictures\\Mochi, copied to the clipboard, and a toast
     shows a thumbnail.
"""

from __future__ import annotations

import ctypes
import threading
import time
from datetime import datetime
from pathlib import Path

from PIL import ImageGrab

from . import paths, winclip, winutil
from .logger import get_logger
from .modules import FeatureModule

log = get_logger("screenshot")

CAPTURE_TITLE = "Mochi Capture"


def virtual_screen() -> tuple[int, int, int, int]:
    """(left, top, width, height) of all monitors together, in physical pixels."""
    gsm = ctypes.windll.user32.GetSystemMetrics
    return gsm(76), gsm(77), gsm(78), gsm(79)


def unique_path(folder: Path, stem: str, ext: str) -> Path:
    p = folder / f"{stem}{ext}"
    n = 1
    while p.exists():
        p = folder / f"{stem} ({n}){ext}"
        n += 1
    return p


def crop_box(sel: dict, size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """Selection {x,y,w,h} in image pixels -> a clamped PIL crop box, or None if too small."""
    w, h = size
    x0 = max(0, min(w, int(sel["x"])))
    y0 = max(0, min(h, int(sel["y"])))
    x1 = max(0, min(w, int(sel["x"] + sel["w"])))
    y1 = max(0, min(h, int(sel["y"] + sel["h"])))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return x0, y0, x1, y1


class ScreenshotModule(FeatureModule):
    name = "screenshot"
    title = "Screenshots"
    description = "Ctrl+Alt+S: full screen or region, saved to Pictures\\Mochi"

    def on_start(self) -> None:
        self._lock = threading.Lock()
        self._image = None
        self._window = None
        self.last: dict | None = self.db.kv_get("last_screenshot")

    def on_stop(self) -> None:
        self.cancel()

    @property
    def actions(self):
        return {"capture": self.capture, "finish": self.finish, "cancel": self.cancel, "open_folder": self.open_folder}

    def folder(self) -> Path:
        d = paths.pictures_dir() / "Mochi"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ------------------------------------------------------------- capture
    def capture(self) -> None:
        """Hotkey / button: freeze the screen and open the selection overlay."""
        if not self._lock.acquire(blocking=False):
            return  # already capturing
        try:
            self._image = ImageGrab.grab(all_screens=True)
            frozen = paths.cache_dir() / "capture.png"
            self._image.save(frozen, compress_level=1)
            self._open_overlay(frozen)
        except Exception:
            self._lock.release()
            raise

    def _open_overlay(self, frozen: Path) -> None:
        import webview

        left, top, width, height = virtual_screen()
        url = paths.resource("frontend", "capture.html").as_uri() + f"?img={frozen.as_uri()}&t={int(time.time() * 1000)}"
        self._window = webview.create_window(CAPTURE_TITLE, url=url, js_api=self.app.api, frameless=True,
                                             easy_drag=False, on_top=True, resizable=False, hidden=True,
                                             width=800, height=600, background_color="#000000")

        def place():
            hwnd = winutil.find_hwnd(CAPTURE_TITLE)
            if hwnd:
                winutil.hide_from_taskbar(hwnd)
                winutil.move(hwnd, left, top, width, height)
            self._window.show()
            if hwnd:
                winutil.move(hwnd, left, top, width, height)
                winutil.bring_to_front(hwnd)

        self._window.events.loaded += place

    def finish(self, full: bool = False, x: float = 0, y: float = 0, w: float = 0, h: float = 0) -> dict:
        """Called by the overlay with the selection in IMAGE pixels."""
        image, self._image = self._image, None
        self._close_overlay()
        if image is None:
            raise ValueError("No capture in progress")
        if not full:
            box = crop_box({"x": x, "y": y, "w": w, "h": h}, image.size)
            if box is None:
                raise ValueError("That selection is too small")
            image = image.crop(box)
        out = unique_path(self.folder(), datetime.now().strftime("Screenshot %Y-%m-%d %H%M%S"), ".png")
        image.save(out)
        try:
            winclip.set_image(image)
            copied = True
        except Exception:
            log.warning("Copying screenshot to clipboard failed", exc_info=True)
            copied = False
        self.last = {"path": str(out), "at": time.time() * 1000, "size": list(image.size)}
        self.db.kv_set("last_screenshot", self.last)
        self.notify("📸 Screenshot saved", f"{out.name}{' · copied to clipboard' if copied else ''}",
                    image=out.as_uri(), sound=False)
        log.info("Screenshot saved: %s", out)
        self.push()
        return self.last

    def cancel(self) -> None:
        self._image = None
        self._close_overlay()

    def _close_overlay(self) -> None:
        try:
            (paths.cache_dir() / "capture.png").unlink(missing_ok=True)   # frozen screen copy: privacy
        except OSError:
            pass
        w, self._window = self._window, None
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass
        if self._lock.locked():
            self._lock.release()

    def open_folder(self) -> None:
        import os

        os.startfile(self.folder())  # noqa: S606 - our own folder

    def snapshot(self) -> dict:
        return {"folder": str(paths.pictures_dir() / "Mochi"), "last": self.last}
