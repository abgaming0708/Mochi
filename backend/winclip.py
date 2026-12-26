"""
winclip.py - the Windows clipboard, via ctypes (no extra dependency).

  sequence()             cheap change counter (GetClipboardSequenceNumber)
  is_private()           True if the current content must NOT be recorded:
                         password managers mark it with
                         "ExcludeClipboardContentFromMonitorProcessing", or
                         "CanIncludeInClipboardHistory" = 0, or "Clipboard Viewer Ignore".
  get_text()/set_text()  Unicode text (set_text(private=True) marks it private too,
                         so neither Mochi nor Windows clipboard history keeps it)
  set_image(PIL.Image)   as CF_DIB
  clear_if(seq)          clear only if nothing new was copied since `seq`
"""

from __future__ import annotations

import ctypes
import io
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT, CF_DIB = 13, 8
GMEM_MOVEABLE = 0x0002

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t

_PRIVATE_FORMATS = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")
_HISTORY_FORMAT = "CanIncludeInClipboardHistory"
_CLOUD_FORMAT = "CanUploadToCloudClipboard"


def _fmt(name: str) -> int:
    return user32.RegisterClipboardFormatW(name)


class _Open:
    """with _Open(): ...  - opens the clipboard, retrying briefly if another app holds it."""

    def __enter__(self):
        for _ in range(10):
            if user32.OpenClipboard(None):
                return self
            time.sleep(0.03)
        raise OSError("clipboard is busy")

    def __exit__(self, *exc):
        user32.CloseClipboard()


def sequence() -> int:
    return int(user32.GetClipboardSequenceNumber())


def _read_dword(fmt: int) -> int | None:
    h = user32.GetClipboardData(fmt)
    if not h:
        return None
    p = kernel32.GlobalLock(h)
    try:
        return ctypes.c_uint32.from_address(p).value if p else None
    finally:
        kernel32.GlobalUnlock(h)


def is_private() -> bool:
    try:
        if any(user32.IsClipboardFormatAvailable(_fmt(n)) for n in _PRIVATE_FORMATS):
            return True
        hist = _fmt(_HISTORY_FORMAT)
        if user32.IsClipboardFormatAvailable(hist):
            with _Open():
                return _read_dword(hist) == 0
    except OSError:
        return True  # can't tell -> err on the side of privacy
    return False


def has_text() -> bool:
    return bool(user32.IsClipboardFormatAvailable(CF_UNICODETEXT))


def has_image() -> bool:
    return bool(user32.IsClipboardFormatAvailable(CF_DIB))


def get_text() -> str | None:
    if not has_text():
        return None
    with _Open():
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else None
        finally:
            kernel32.GlobalUnlock(h)


def _put(fmt: int, data: bytes) -> None:
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    if not user32.SetClipboardData(fmt, h):
        raise OSError("SetClipboardData failed")


def _mark_private() -> None:
    zero = (0).to_bytes(4, "little")
    _put(_fmt("ExcludeClipboardContentFromMonitorProcessing"), zero)
    _put(_fmt(_HISTORY_FORMAT), zero)
    _put(_fmt(_CLOUD_FORMAT), zero)


def set_text(text: str, private: bool = False) -> int:
    """Copy text. Returns the new clipboard sequence number."""
    with _Open():
        user32.EmptyClipboard()
        _put(CF_UNICODETEXT, (text + "\0").encode("utf-16-le"))
        if private:
            _mark_private()
    return sequence()


def set_image(image) -> int:
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "BMP")
    dib = buf.getvalue()[14:]  # a DIB is a BMP without its 14-byte file header
    with _Open():
        user32.EmptyClipboard()
        _put(CF_DIB, dib)
    return sequence()


def clear_if(seq: int) -> bool:
    """Empty the clipboard only if it still holds what we put there (sequence unchanged)."""
    if sequence() != seq:
        return False
    with _Open():
        user32.EmptyClipboard()
    return True
