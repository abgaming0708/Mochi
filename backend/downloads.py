"""
downloads.py - keeps the Downloads folder tidy (OFF by default).

When a NEW file lands in Downloads, it's moved into a subfolder:
Images, Videos, Music, Documents, Archives, Installers, Code or Other.

Rules that keep your files safe:
  * Only files directly in Downloads are touched (never subfolders).
  * A file is moved only when the download is finished: no .crdownload /
    .part / .tmp twin exists, its size hasn't changed for a few seconds, and
    it isn't locked by another program.
  * Nothing is ever overwritten: "report.pdf" becomes "report (1).pdf".
  * Every move is logged, and the last 20 can be undone.
  * Before you switch it on, `preview` shows what would move.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from . import paths
from .logger import get_logger
from .modules import FeatureModule

log = get_logger("downloads")

CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic", ".ico", ".tif", ".tiff", ".avif"},
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".flv", ".m4v"},
    "Music": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".rtf", ".odt", ".ods",
                  ".odp", ".csv", ".md", ".epub"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".tgz", ".iso"},
    "Installers": {".exe", ".msi", ".msix", ".appx", ".msixbundle", ".appxbundle"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs",
             ".ipynb", ".sql", ".sh", ".ps1", ".xml", ".yml", ".yaml", ".kt", ".php", ".rb"},
}
PARTIAL = {".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload", ".!ut"}
STABLE_SECONDS = 3.0
UNDO_LIMIT = 20


def category_for(name: str) -> str:
    ext = Path(name).suffix.lower()
    for cat, exts in CATEGORIES.items():
        if ext in exts:
            return cat
    return "Other"


def unique_destination(folder: Path, name: str) -> Path:
    dest = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 1
    while dest.exists():
        dest = folder / f"{stem} ({n}){suffix}"
        n += 1
    return dest


def is_partial(path: Path) -> bool:
    if path.suffix.lower() in PARTIAL or path.name.startswith(("~$", ".")):
        return True
    return any(path.with_name(path.name + ext).exists() for ext in PARTIAL)


def is_locked(path: Path) -> bool:
    """A file another program is still writing can't be renamed onto itself."""
    try:
        os.rename(path, path)
        return False
    except OSError:
        return True


class DownloadsModule(FeatureModule):
    name = "downloads"
    title = "Downloads sorter"
    description = "Sorts new downloads into folders (off until you turn it on)"
    default_enabled = False

    def __init__(self, app, folder: Path | None = None, stable_seconds: float = STABLE_SECONDS) -> None:
        super().__init__(app)
        self._folder = folder
        self.stable_seconds = stable_seconds
        self._pending: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()
        self._observer = None
        self._wake = threading.Event()

    @property
    def folder(self) -> Path:
        return self._folder or paths.downloads_dir()

    def on_start(self) -> None:
        from watchdog.events import FileSystemEventHandler
        from watchdog.observers import Observer

        module = self

        class Handler(FileSystemEventHandler):
            def on_created(self, event):
                if not event.is_directory:
                    module.consider(event.src_path)

            def on_moved(self, event):   # browsers rename "x.crdownload" -> "x.pdf" when done
                if not event.is_directory:
                    module.consider(event.dest_path)

            def on_modified(self, event):
                if not event.is_directory:
                    module.consider(event.src_path)

        self._observer = Observer()
        self._observer.schedule(Handler(), str(self.folder), recursive=False)
        self._observer.start()
        self.spawn(self._loop, "downloads")
        log.info("Watching %s", self.folder)

    def on_stop(self) -> None:
        self._wake.set()
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=3)
            self._observer = None

    @property
    def actions(self):
        return {"preview": self.preview, "sort_now": self.sort_now, "undo": self.undo}

    @property
    def offline_actions(self):
        return {"preview": self.preview}   # look-only, so it works before you switch sorting on

    # ------------------------------------------------------------ deciding
    def consider(self, path: str) -> None:
        """A file appeared or changed: (re)start its "has it settled?" clock."""
        p = Path(path)
        if p.parent != self.folder:
            return
        with self._lock:
            size, _ = self._pending.get(str(p), (-1, 0.0))
            self._pending[str(p)] = (size, time.time())
        self._wake.set()

    def _loop(self) -> None:
        # _pending: path -> (last seen size, when it last changed)
        while not self.stopping.is_set():
            self._wake.wait(timeout=1.0 if self._pending else 3600)
            self._wake.clear()
            with self._lock:
                items = list(self._pending.items())
            for path, (last_size, changed) in items:
                p = Path(path)
                if not p.is_file():
                    self._forget(path)
                    continue
                if is_partial(p):
                    continue                                   # browser still downloading
                size, now = p.stat().st_size, time.time()
                if size != last_size:
                    with self._lock:
                        self._pending[path] = (size, now)      # still growing
                    continue
                if now - changed < self.stable_seconds or is_locked(p):
                    continue                                   # not settled yet / in use
                try:
                    self.move(p)
                except Exception:
                    log.exception("Could not sort %s", p.name)
                self._forget(path)

    def _forget(self, path: str) -> None:
        with self._lock:
            self._pending.pop(path, None)

    # -------------------------------------------------------------- moving
    def move(self, p: Path) -> Path:
        folder = self.folder / category_for(p.name)
        folder.mkdir(exist_ok=True)
        dest = unique_destination(folder, p.name)
        os.rename(p, dest)   # same drive: atomic, never overwrites (dest doesn't exist)
        self.db.execute("INSERT INTO download_moves(src, dst, at) VALUES(?,?,?)", (str(p), str(dest), time.time()))
        log.info("Sorted %s -> %s", p.name, dest.parent.name)
        self.push()
        return dest

    def preview(self) -> list[dict]:
        out = []
        for p in sorted(self.folder.iterdir()) if self.folder.exists() else []:
            if p.is_file() and not is_partial(p):
                out.append({"name": p.name, "category": category_for(p.name)})
        return out[:500]

    def sort_now(self) -> int:
        """Sort what's already in Downloads (only when you click the button)."""
        n = 0
        for item in self.preview():
            p = self.folder / item["name"]
            if p.exists() and not is_locked(p):
                self.move(p)
                n += 1
        return n

    def undo(self, id: int | None = None) -> dict:
        row = (self.db.one("SELECT * FROM download_moves WHERE id=? AND undone=0", (int(id),)) if id is not None
               else self.db.one("SELECT * FROM download_moves WHERE undone=0 ORDER BY id DESC"))
        if not row:
            raise ValueError("Nothing to undo")
        recent = [r["id"] for r in self.db.query("SELECT id FROM download_moves ORDER BY id DESC LIMIT ?", (UNDO_LIMIT,))]
        if row["id"] not in recent:
            raise ValueError("Only the last 20 moves can be undone")
        dst, src = Path(row["dst"]), Path(row["src"])
        if not dst.exists():
            raise ValueError(f"{dst.name} isn't in {dst.parent.name} any more")
        back = unique_destination(src.parent, src.name)
        os.rename(dst, back)
        self.db.execute("UPDATE download_moves SET undone=1 WHERE id=?", (row["id"],))
        self.push()
        return {"restored": back.name}

    def snapshot(self) -> dict:
        moves = self.db.query("SELECT * FROM download_moves ORDER BY id DESC LIMIT ?", (UNDO_LIMIT,))
        return {"folder": str(self.folder),
                "moves": [{"id": m["id"], "name": Path(m["dst"]).name, "category": Path(m["dst"]).parent.name,
                           "at": m["at"] * 1000, "undone": bool(m["undone"])} for m in moves]}
