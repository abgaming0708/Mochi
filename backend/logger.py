"""
logger.py - rotating log files in %APPDATA%\\Mochi\\logs.

Every module gets its own named logger:  log = get_logger("media")
Lines look like:  2026-12-21 14:03:11,402 [INFO] mochi.media: Session changed -> Spotify
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from . import paths

_configured = False
FORMAT = "%(asctime)s [%(levelname)s] %(name)s (%(threadName)s): %(message)s"


def setup_logging(level: int = logging.INFO, filename: str = "mochi.log") -> None:
    """Call once at startup. Safe to call again (does nothing the second time)."""
    global _configured
    if _configured:
        return
    root = logging.getLogger("mochi")
    root.setLevel(level)

    try:
        # 1 MB per file, keep 4 old ones -> 5 files max (mochi.log + .1 ... .4).
        fh = RotatingFileHandler(
            paths.logs_dir() / filename, maxBytes=1_000_000, backupCount=4, encoding="utf-8"
        )
        fh.setFormatter(logging.Formatter(FORMAT))
        root.addHandler(fh)
    except OSError:
        pass  # Logging must never be the reason the app fails to start.

    # In dev (python.exe) also print to the console. pythonw has no console (stderr is None).
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter(FORMAT))
        root.addHandler(sh)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"mochi.{name}")
