"""
person.py - what Mochi calls you.

The name you typed (settings.json -> "user_name"). Until you typed one, the first name of
your Windows account, so everybody who installs Mochi is greeted as themselves. If that isn't
a real name either ("user", "PC-42"...), you're simply a friend.
"""

from __future__ import annotations

import ctypes
import functools
import os
import re
from ctypes import wintypes
from typing import Any

from .logger import get_logger

log = get_logger("person")

NAME_DISPLAY = 3         # EXTENDED_NAME_FORMAT.NameDisplay: the full name, as on the sign-in screen
MAX_NAME = 24
NOT_NAMES = {"user", "users", "admin", "administrator", "owner", "guest", "default", "defaultuser", "defaultaccount", "pc", "home",
             "laptop", "desktop", "computer", "windows", "win", "microsoft", "test", "tester", "student", "work", "office",
             "my", "the", "local", "account", "public", "system", "dell", "hp", "lenovo", "asus", "acer", "msi", "vm", "runneradmin"}

TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir"}


def clean_name(text: Any) -> str:
    """What you typed, as one tidy line."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())[:MAX_NAME].strip()


def first_name(full: str) -> str:
    """'robin.miller42' -> 'Robin', 'Miller, Robin' -> 'Robin', 'DESKTOP-7\\user' -> ''"""
    text = " ".join(str(full or "").split()).rpartition("\\")[2].partition("@")[0]
    last, _, first = text.partition(",")                       # some companies write "Miller, Robin"
    for word in re.split(r"[\s._\-]+", first.strip() or last):
        word = word.strip("0123456789'’")
        letters = all(c.isalpha() or c in "'’" or not c.isascii() for c in word)
        if len(word) < 2 or not letters or word.casefold() in NOT_NAMES | TITLES:
            continue
        return (word[0].upper() + word[1:].lower() if word.islower() or word.isupper() else word)[:MAX_NAME]
    return ""


def _full_name() -> str:
    secur32 = ctypes.WinDLL("secur32", use_last_error=True)
    secur32.GetUserNameExW.argtypes = [ctypes.c_int, wintypes.LPWSTR, ctypes.POINTER(wintypes.ULONG)]
    secur32.GetUserNameExW.restype = wintypes.BOOLEAN
    size = wintypes.ULONG(256)
    buf = ctypes.create_unicode_buffer(size.value)
    return buf.value if secur32.GetUserNameExW(NAME_DISPLAY, buf, ctypes.byref(size)) else ""


@functools.lru_cache(maxsize=1)
def windows_name() -> str:
    """Your first name according to Windows, or ''."""
    try:
        full = _full_name()
    except Exception:
        log.debug("GetUserNameEx failed", exc_info=True)
        full = ""
    return first_name(full) or first_name(os.environ.get("USERNAME", ""))


def call_me(settings) -> str:
    return clean_name(settings.get("user_name")) or windows_name() or "friend"
