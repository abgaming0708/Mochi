"""
farewell.py - what the installer and the uninstaller ask Mochi.exe to do.

    Mochi.exe --quit        close the running Mochi, so its files can be replaced
    Mochi.exe --uninstall   close it, unblock every site, take back its entries in Windows
    Mochi.exe --forget-me   delete everything Mochi knows: settings, notes, history, saved keys

Each returns 0 when it's done. --uninstall returns SITES_BLOCKED if focus mode still blocks sites
and you said No to Windows' admin question. The uninstaller must stop then: without Mochi
nobody would ever unblock them.
"""

from __future__ import annotations

import os
import shutil
import sys
import time

import psutil

from . import credstore, hosts_helper, notify, paths, startup, winutil

FLAGS = {"--quit", "--uninstall", "--forget-me"}
OK, STILL_RUNNING, SITES_BLOCKED, FILES_IN_USE = 0, 1, 2, 3


def _running() -> bool:
    return winutil.is_held(winutil.MUTEX_NAME) or winutil.is_held(winutil.APP_MUTEX_NAME)


def _others() -> list[psutil.Process]:
    """Other processes of this very Mochi.exe (never when run from source: that would be any Python)."""
    if not paths.is_frozen():
        return []
    mine = os.path.normcase(sys.executable)
    return [p for p in psutil.process_iter(["exe"])
            if p.pid != os.getpid() and p.info["exe"] and os.path.normcase(p.info["exe"]) == mine]


def _wait(busy, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while busy():
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


def quit_running(seconds: float = 12) -> bool:
    """Ask Mochi to close like its Quit button does; only if it doesn't answer, end it."""
    if _running():
        winutil.signal_existing_instance(winutil.QUIT_EVENT_NAME)
    if _wait(lambda: _running() or _others(), seconds):
        return True
    for p in _others():
        try:
            p.kill()
        except psutil.Error:
            pass
    return _wait(lambda: _running() or _others(), 5)


def take_back(run_elevated=hosts_helper.run_elevated, read_hosts=hosts_helper.read_hosts) -> int:
    """Undo what Mochi changed in Windows. Blocked sites first: if that fails, nothing else is touched."""
    if hosts_helper.has_block(read_hosts()) and run_elevated("clear") != "ok":
        return SITES_BLOCKED
    if startup.read_entry() == startup.expected_command():      # another copy's entry isn't ours to remove
        startup.disable()
    notify.unregister_aumid()
    return OK


def forget() -> int:
    for name in credstore.names():
        credstore.delete(name)
    folder = paths.data_dir()

    def gone() -> bool:
        shutil.rmtree(folder, ignore_errors=True)
        return not folder.exists()

    # the browser part needs a moment to let go of its files after Mochi has closed
    return OK if _wait(lambda: not gone(), 10) else FILES_IN_USE


def main(argv: list[str]) -> int:
    closed = quit_running()
    if "--forget-me" in argv:
        return forget()
    if "--uninstall" in argv:
        return take_back()
    return OK if closed else STILL_RUNNING
