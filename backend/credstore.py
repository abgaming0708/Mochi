"""
credstore.py - keep small secrets (like your Gemini key) in Windows
Credential Manager instead of a file.

Windows encrypts these with your account login (DPAPI), so another user on the
PC can't read them, and they never end up in settings.json, mochi.db or the logs.
You can see/delete them yourself: Control Panel → Credential Manager → Windows
Credentials → "Mochi/...".
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
_adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
_adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
_adv.CredFree.argtypes = [ctypes.c_void_p]
_adv.CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(CREDENTIALW)))]


def save(target: str, secret: str, user: str = "Mochi") -> None:
    blob = secret.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = CREDENTIALW(Type=CRED_TYPE_GENERIC, TargetName=target, CredentialBlobSize=len(blob),
                       CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
                       Persist=CRED_PERSIST_LOCAL_MACHINE, UserName=user)
    if not _adv.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(ctypes.get_last_error(), "CredWrite failed")


def load(target: str) -> str | None:
    p = ctypes.POINTER(CREDENTIALW)()
    if not _adv.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
        return None
    try:
        c = p.contents
        return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le")
    finally:
        _adv.CredFree(p)


def delete(target: str) -> None:
    if not _adv.CredDeleteW(target, CRED_TYPE_GENERIC, 0) and ctypes.get_last_error() != ERROR_NOT_FOUND:
        raise OSError(ctypes.get_last_error(), "CredDelete failed")


def names() -> list[str]:
    """Everything this Mochi has saved here (a test profile only sees its own "-test" entries)."""
    count, found = wintypes.DWORD(), ctypes.POINTER(ctypes.POINTER(CREDENTIALW))()
    if not _adv.CredEnumerateW("Mochi/*", 0, ctypes.byref(count), ctypes.byref(found)):
        return []
    try:
        every = [found[i].contents.TargetName for i in range(count.value)]
    finally:
        _adv.CredFree(found)
    return [n for n in every if n.endswith("-test") == bool(os.environ.get("MOCHI_HOME"))]
