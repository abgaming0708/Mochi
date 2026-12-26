"""
hashes.py - file hash checker: MD5, SHA-1 and SHA-256 in ONE pass over the file.

  * Reads 1 MB at a time on a worker thread, so a 10 GB ISO never freezes
    anything; progress is pushed to the UI a few times a second.
  * A new file cancels the one in progress.
  * The file path comes from Windows' file dialog or a drag-and-drop (pywebview
    gives Python the real path). The page itself never sends a path.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

from .logger import get_logger
from .modules import FeatureModule

log = get_logger("hashes")

CHUNK = 1024 * 1024


def hash_file(path: Path, on_progress=None, cancel: threading.Event | None = None) -> dict[str, str] | None:
    # MD5/SHA-1 are computed to COMPARE with published checksums, not to secure anything
    algos = {"md5": hashlib.md5(usedforsecurity=False), "sha1": hashlib.sha1(usedforsecurity=False), "sha256": hashlib.sha256()}
    total = max(1, os.path.getsize(path))
    done, last = 0, 0.0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            if cancel is not None and cancel.is_set():
                return None
            for h in algos.values():
                h.update(chunk)
            done += len(chunk)
            if on_progress and time.time() - last > 0.2:
                last = time.time()
                on_progress(done / total)
    return {name: h.hexdigest() for name, h in algos.items()}


def matches(expected: str, hashes: dict[str, str]) -> str | None:
    """Which algorithm matches the pasted hash (spaces/case ignored), or None."""
    e = "".join(expected.split()).lower()
    for name, value in hashes.items():
        if e == value:
            return name
    return None


class HashesModule(FeatureModule):
    name = "hashes"
    title = "File hash checker"
    description = "MD5 / SHA-1 / SHA-256 of any file, with a match check"

    def on_start(self) -> None:
        self.job: dict | None = None
        self._cancel = threading.Event()
        self.drop_armed = False   # True while the Hash view is on screen

    def on_stop(self) -> None:
        self._cancel.set()

    @property
    def actions(self):
        return {"pick": self.pick, "cancel": self.cancel, "check": self.check, "arm": self.arm}

    def arm(self, on: bool) -> None:
        """The page says whether the drop zone is visible; drops elsewhere are ignored."""
        self.drop_armed = bool(on)

    def on_drop(self, path: str | None) -> None:
        if self.drop_armed and path:
            self.hash_path(path)

    def pick(self) -> None:
        """Open Windows' file dialog (on the main window) and hash the chosen file."""
        import webview

        result = self.app.main_window.create_file_dialog(webview.FileDialog.OPEN)
        if result:
            self.hash_path(result[0])

    def hash_path(self, path: str) -> None:
        p = Path(path)
        if not p.is_file():
            raise ValueError("That isn't a file")
        self._cancel.set()
        self._cancel = threading.Event()
        cancel = self._cancel
        self.job = {"name": p.name, "size": p.stat().st_size, "progress": 0.0, "hashes": None, "error": None,
                    "started": time.time() * 1000}
        self.push()

        def work():
            try:
                def progress(f):
                    if self.job and not cancel.is_set():
                        self.job["progress"] = round(f, 3)
                        self.push()
                hashes = hash_file(p, progress, cancel)
                if hashes is not None and not cancel.is_set():
                    self.job.update(progress=1.0, hashes=hashes, seconds=round(time.time() - self.job["started"] / 1000, 2))
            except OSError as e:
                self.job["error"] = f"Couldn't read the file: {e.strerror or e}"
            self.push()

        self.spawn(work, "hash")

    def cancel(self) -> None:
        self._cancel.set()
        self.job = None
        self.push()

    def check(self, expected: str) -> dict:
        if not self.job or not self.job.get("hashes"):
            raise ValueError("Hash a file first")
        algo = matches(expected, self.job["hashes"])
        return {"match": algo is not None, "algorithm": algo}

    def snapshot(self) -> dict:
        return {"job": self.job}
