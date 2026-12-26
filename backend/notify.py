"""
notify.py - Windows toast notifications + a gentle chime.

Toasts from a desktop (non-Store) app need an "AppUserModelID" that Windows
knows about. We register "Mochi.Desktop" under HKCU\\Software\\Classes\\AppUserModelId
with Mochi's name and icon (no admin needed), then send toasts with WinRT's
ToastNotificationManager. If anything about that fails, we fall back to the tray
balloon, and if that fails too, we only log - a notification can never crash Mochi.

Do-not-disturb (settings "dnd") silences toasts and chimes. Alarms still ring
(you set them on purpose), but quietly skip the toast.
"""

from __future__ import annotations

import ctypes
import threading
import winreg
from typing import Callable
from xml.sax.saxutils import escape

from . import paths
from .logger import get_logger

log = get_logger("notify")

AUMID = "Mochi.Desktop"
SND_ASYNC, SND_NODEFAULT, SND_FILENAME = 0x0001, 0x0002, 0x00020000


def register_aumid() -> None:
    """Tell Windows who 'Mochi.Desktop' is (shown as the toast's app name + icon)."""
    icon = paths.resource("assets", "mochi.png")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Mochi")
        winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon))
        winreg.SetValueEx(key, "IconBackgroundColor", 0, winreg.REG_SZ, "FFFFC4DD")
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(AUMID)
    except Exception:
        pass


def unregister_aumid() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}")
    except FileNotFoundError:
        pass


def build_toast_xml(title: str, body: str, image: str | None = None) -> str:
    """Toast XML. All text is escaped; images must be local files we created."""
    logo = paths.resource("assets", "mochi.png").as_uri()
    hero = f'<image placement="hero" src="{escape(image, {chr(34): "&quot;"})}"/>' if image else ""
    return (
        '<toast><visual><binding template="ToastGeneric">'
        f"<text>{escape(title)}</text><text>{escape(body)}</text>"
        f'<image placement="appLogoOverride" hint-crop="circle" src="{logo}"/>{hero}'
        '</binding></visual><audio silent="true"/></toast>'
    )


class Notifier:
    def __init__(self, is_dnd: Callable[[], bool] = lambda: False,
                 fallback: Callable[[str, str], None] | None = None) -> None:
        self.is_dnd = is_dnd
        self.fallback = fallback
        self.island: Callable[..., bool] | None = None   # IslandController.offer, set by the app
        self._notifier = None
        self._lock = threading.Lock()
        self.sent: list[tuple[str, str]] = []  # last few, handy for tests/debugging

    def _toast_notifier(self):
        if self._notifier is None:
            from winrt.windows.ui.notifications import ToastNotificationManager

            register_aumid()
            self._notifier = ToastNotificationManager.create_toast_notifier_with_id(AUMID)
        return self._notifier

    def toast(self, title: str, body: str, *, image: str | None = None, sound: bool = True,
              force: bool = False, kind: str | None = None, icon: str | None = None, sticky: bool = False,
              island_only: bool = False) -> None:
        """Show a toast (+ chime). Never raises. `force` ignores do-not-disturb (alarms).

        With a `kind` ("timer", "usb"...) the Dynamic Island may show it instead of a toast;
        `sticky` keeps it there until clicked. `island_only` = not worth a toast."""
        dnd = self.is_dnd() and not force
        self.sent = (self.sent + [(title, body)])[-20:]
        if sound and not (self.is_dnd() and not force):
            self.chime()
        if dnd:
            log.info("DND: suppressed toast %r", title)
            return
        try:
            if kind and self.island and self.island(kind, title, body, icon, sticky):
                return
        except Exception:
            log.exception("The island couldn't show %r; using a toast", title)
        if island_only:
            return
        threading.Thread(target=self._show, args=(title, body, image), name="toast", daemon=True).start()

    def _show(self, title: str, body: str, image: str | None) -> None:
        try:
            from winrt.windows.data.xml.dom import XmlDocument
            from winrt.windows.ui.notifications import ToastNotification

            doc = XmlDocument()
            doc.load_xml(build_toast_xml(title, body, image))
            with self._lock:
                self._toast_notifier().show(ToastNotification(doc))
        except Exception:
            log.warning("Toast failed; using tray balloon", exc_info=True)
            if self.fallback:
                try:
                    self.fallback(title, body)
                except Exception:
                    log.debug("fallback notify failed", exc_info=True)

    def chime(self, repeat: int = 1) -> None:
        """Soft two-note chime (assets/chime.wav), played without blocking."""
        def play():
            try:
                import winsound

                wav = str(paths.resource("assets", "chime.wav"))
                for i in range(repeat):
                    winsound.PlaySound(wav, SND_FILENAME | SND_NODEFAULT)
            except Exception:
                log.debug("chime failed", exc_info=True)

        threading.Thread(target=play, name="chime", daemon=True).start()
