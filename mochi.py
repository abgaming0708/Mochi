"""
mochi.py - entry point.

    python mochi.py                 normal launch (watchdog + app)
    python mochi.py --no-watchdog   run the app directly in this process (debugging)
    python mochi.py --check-voice   test the speech parts (no recording); the result is in logs/voice-check.log
    python mochi.py --startup       what Windows runs at login: quiet + delayed network
    Mochi.exe --quit / --uninstall / --forget-me    what the installer uses (backend/farewell.py)
Internal flags: --child (the app, started by the watchdog), --quiet (start in island/tray).
"""

from __future__ import annotations

import sys


def main(argv: list[str]) -> int:
    # The admin helper for focus mode runs first and alone: no logging setup,
    # no mutex, no windows. It validates its arguments, edits hosts, exits.
    if "--hosts-helper" in argv:
        from backend import hosts_helper

        return hosts_helper.main(argv)

    if "--quit" in argv or "--uninstall" in argv or "--forget-me" in argv:
        from backend import farewell

        return farewell.main(argv)

    from backend import winutil
    from backend.logger import get_logger, setup_logging
    from backend.safety import install_global_hooks

    is_child = "--child" in argv
    no_watchdog = "--no-watchdog" in argv
    startup_launch = "--startup" in argv
    quiet = "--quiet" in argv

    if "--check-voice" in argv:
        from backend import voice

        setup_logging(filename="voice-check.log")
        rest = argv[argv.index("--check-voice") + 1:]
        return int(any("FAILED" in line for line in voice.self_check(rest[0] if rest else None)))

    setup_logging(filename="mochi.log" if (is_child or no_watchdog) else "watchdog.log")
    install_global_hooks()
    log = get_logger("main")

    def run_app() -> int:
        # The app has a lock of its own: if only the watchdog was closed (Task Manager, sleep),
        # the app is still there, and a second one would mean two islands on top of each other.
        app_lock = winutil.SingleInstance(winutil.APP_MUTEX_NAME)
        if not app_lock.acquire():
            log.info("Mochi's window is already running - asking it to show itself")
            winutil.signal_existing_instance()
            return 0
        from backend.app import MochiApp

        log.info("=== Mochi starting (startup=%s quiet=%s) ===", startup_launch, quiet)
        try:
            return MochiApp(startup_launch=startup_launch, quiet=quiet).run()
        finally:
            app_lock.release()

    if is_child:
        return run_app()

    # Watchdog or direct mode: we are the "real" instance, so take the mutex.
    instance = winutil.SingleInstance()
    if not instance.acquire():
        log.info("Mochi is already running - asking it to show itself")
        winutil.signal_existing_instance()
        return 0

    try:
        if no_watchdog:
            return run_app()

        from backend.watchdog import run_watchdog

        first = [a for a in ("--startup", "--quiet") if a in argv]
        return run_watchdog(first)
    finally:
        instance.release()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
