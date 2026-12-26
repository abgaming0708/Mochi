"""
hosts_helper.py - the ONLY part of Mochi that runs as administrator.

Focus mode blocks sites by adding lines like "0.0.0.0 youtube.com" to the
Windows hosts file, which only an admin may edit. So Mochi starts a copy of
itself with `--hosts-helper ...` through a UAC prompt ("runas"), and that copy
does exactly one of two things, then exits:

    --hosts-helper apply youtube.com,instagram.com   (write the Mochi block)
    --hosts-helper clear                              (remove the Mochi block)

Safety rules:
  * Arguments are validated strictly: only plain domain names, at most 100.
    Nothing else (paths, IPs, comments, newlines) can ever be written.
  * Mochi's lines live between two marker comments; anything outside them is
    never touched, and `clear` removes only what's between them.
  * The original hosts file is backed up once (hosts.mochi-backup, next to it,
    in the admin-only folder) before Mochi first changes it.
  * Writes are atomic (temp file + rename), so a power cut can't leave a
    half-written hosts file.
  * Leftover blocks are cleaned on every Mochi start if no focus session is
    active (see focus.py), so a crash or restart can't leave sites blocked.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

BEGIN = "# >>> MOCHI FOCUS BLOCK - added by Mochi, removed automatically >>>"
END = "# <<< MOCHI FOCUS BLOCK <<<"
MAX_DOMAINS = 100
_DOMAIN = re.compile(r"^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+$")

EXIT_OK, EXIT_BAD_ARGS, EXIT_NOT_ADMIN, EXIT_IO = 0, 2, 3, 4
ERROR_CANCELLED = 1223


def hosts_path() -> Path:
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "etc" / "hosts"


def normalize_domain(raw: str) -> str:
    """'https://www.YouTube.com/watch' -> 'youtube.com'. Raises ValueError if it isn't a domain."""
    d = raw.strip().lower()
    d = re.sub(r"^[a-z]+://", "", d).split("/")[0].split(":")[0]
    if d.startswith("www."):
        d = d[4:]
    if not _DOMAIN.match(d) or d in ("localhost",):
        raise ValueError(f"not a valid domain: {raw!r}")
    return d


def validate_domains(domains: list[str]) -> list[str]:
    out = []
    for raw in domains:
        d = normalize_domain(raw)
        if d not in out:
            out.append(d)
    if not out or len(out) > MAX_DOMAINS:
        raise ValueError(f"need 1..{MAX_DOMAINS} domains")
    return out


def strip_block(text: str) -> str:
    """Remove every Mochi block (and only that)."""
    pattern = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\r?\n?", re.S)
    text = pattern.sub("", text)
    return text


def has_block(text: str) -> bool:
    return BEGIN in text


def build_block(domains: list[str]) -> str:
    lines = [BEGIN]
    for d in validate_domains(domains):
        for host in (d, f"www.{d}", f"m.{d}"):
            lines.append(f"0.0.0.0 {host}")
            lines.append(f":: {host}")
    lines.append(END)
    return "\r\n".join(lines) + "\r\n"


def read_hosts(path: Path | None = None) -> str:
    path = path or hosts_path()
    try:
        return path.read_bytes().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        return ""


def write_hosts(text: str, path: Path | None = None) -> None:
    path = path or hosts_path()
    backup = path.with_name("hosts.mochi-backup")
    if path.exists() and not backup.exists():
        shutil.copy2(path, backup)
    tmp = path.with_name("hosts.mochi-tmp")
    tmp.write_bytes(text.encode("utf-8", errors="surrogateescape"))
    os.replace(tmp, path)


def apply(domains: list[str], path: Path | None = None) -> None:
    text = strip_block(read_hosts(path))
    if text and not text.endswith(("\n", "\r")):
        text += "\r\n"
    write_hosts(text + build_block(domains), path)


def clear(path: Path | None = None) -> bool:
    text = read_hosts(path)
    if not has_block(text):
        return False
    write_hosts(strip_block(text), path)
    return True


def flush_dns() -> None:
    ipconfig = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "ipconfig.exe"
    try:
        subprocess.run([str(ipconfig), "/flushdns"], capture_output=True, timeout=15,
                       creationflags=0x08000000)
    except Exception:
        pass


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def main(argv: list[str]) -> int:
    """Entry point of the elevated helper process."""
    try:
        args = argv[argv.index("--hosts-helper") + 1:]
        op = args[0] if args else ""
        if op == "apply" and len(args) == 2:
            domains = validate_domains(args[1].split(","))
        elif op == "clear" and len(args) == 1:
            domains = []
        else:
            return EXIT_BAD_ARGS
    except (ValueError, IndexError):
        return EXIT_BAD_ARGS
    if not is_admin():
        return EXIT_NOT_ADMIN
    try:
        apply(domains) if op == "apply" else clear()
        flush_dns()
        return EXIT_OK
    except OSError:
        return EXIT_IO


# --------------------------------------------------------------------------- #
# Non-admin side: launch the helper through UAC and wait for it
# --------------------------------------------------------------------------- #
class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


def helper_command() -> tuple[str, list[str]]:
    """(executable, leading args) for starting the helper - Mochi.exe itself when packaged."""
    if getattr(sys, "frozen", False):
        return sys.executable, []
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    script = Path(__file__).resolve().parent.parent / "mochi.py"
    return str(pyw if pyw.exists() else exe), [str(script)]


def run_elevated(op: str, domains: list[str] | None = None, timeout_ms: int = 120_000) -> str:
    """
    Run the helper as admin. Returns "ok", "declined" (UAC 'No'), "failed".
    Blocks until the user answers the UAC prompt - call it from a worker thread.
    """
    params_list = ["--hosts-helper", op]
    if op == "apply":
        params_list.append(",".join(validate_domains(domains or [])))
    elif op != "clear":
        raise ValueError(op)
    exe, lead = helper_command()
    params = subprocess.list2cmdline(lead + params_list)

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040 | 0x00000400  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = params
    info.nShow = 0  # SW_HIDE
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        return "declined" if ctypes.get_last_error() == ERROR_CANCELLED else "failed"
    k32 = ctypes.windll.kernel32
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.WaitForSingleObject(info.hProcess, timeout_ms)
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k32.CloseHandle(info.hProcess)
    return "ok" if code.value == EXIT_OK else "failed"
