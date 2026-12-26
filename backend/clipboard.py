"""
clipboard.py - clipboard history (last 50 text/image items, pins, search).

PRIVACY FIRST
  * Content that password managers mark as private (ExcludeClipboardContent-
    FromMonitorProcessing, CanIncludeInClipboardHistory = 0, Clipboard Viewer
    Ignore) is NEVER read or stored.
  * Google API keys (for Settings > Gemini) are never stored either.
  * A pause switch stops recording completely.
  * Everything stays on this PC (mochi.db + %APPDATA%\\Mochi\\clipboard for images).

Watching costs almost nothing: twice a second we compare one number
(GetClipboardSequenceNumber); the clipboard is only opened when it changed.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import time
from pathlib import Path

from PIL import Image, ImageGrab

from . import paths, winclip
from .logger import get_logger
from .modules import FeatureModule

log = get_logger("clipboard")

MAX_ITEMS = 50
MAX_TEXT = 100_000
POLL = 0.5
API_KEY = re.compile(r"(?:AIza[\w-]{30,}|AQ\.[\w-]{20,})")        # what Google's keys look like


def thumb_data_url(img: Image.Image, size: int = 120) -> str:
    t = img.convert("RGB")
    t.thumbnail((size, size))
    buf = io.BytesIO()
    t.save(buf, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


class ClipboardModule(FeatureModule):
    name = "clipboard"
    title = "Clipboard history"
    description = "Ctrl+Alt+V: your last 50 copies (never passwords)"

    def __init__(self, app, clip=winclip, grab_image=ImageGrab.grabclipboard) -> None:
        super().__init__(app)
        self.clip = clip
        self.grab_image = grab_image
        self._own_seq = None
        self._last_seq = None

    def images_dir(self) -> Path:
        d = paths.data_dir() / "clipboard"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def on_start(self) -> None:
        self._last_seq = self.clip.sequence()   # don't record what was copied before Mochi started
        self.spawn(self._loop, "clipboard")

    @property
    def paused(self) -> bool:
        return bool(self.app.settings.get("clipboard_paused"))

    @property
    def actions(self):
        return {"copy": self.copy_item, "pin": self.pin, "delete": self.delete, "clear": self.clear,
                "set_paused": self.set_paused}

    # ------------------------------------------------------------- watching
    def _loop(self) -> None:
        while not self.stopping.wait(POLL):
            try:
                seq = self.clip.sequence()
                if seq == self._last_seq:
                    continue
                self._last_seq = seq
                if seq == self._own_seq or self.paused:
                    continue
                self.capture_current()
            except OSError:
                pass   # clipboard busy - try next time
            except Exception:
                log.exception("clipboard capture failed")

    def capture_current(self) -> bool:
        """Read the clipboard once and store it. Returns True if something was saved."""
        if self.clip.is_private():
            log.info("Skipped private clipboard content (password manager)")
            return False
        if self.clip.has_text():
            text = self.clip.get_text()
            if not text or not text.strip():
                return False
            if API_KEY.search(text):
                log.info("Skipped an API key")
                return False
            text = text[:MAX_TEXT]
            return self._store("text", hashlib.sha1(text.encode("utf-8", "replace"), usedforsecurity=False).hexdigest(), text=text)
        if self.clip.has_image():
            img = self.grab_image()
            if not isinstance(img, Image.Image):
                return False
            digest = hashlib.sha1(img.tobytes(), usedforsecurity=False).hexdigest()
            file = self.images_dir() / f"{digest}.png"
            if not file.exists():
                img.save(file)
            return self._store("image", digest, image=str(file), thumb=thumb_data_url(img))
        return False

    def _store(self, kind: str, digest: str, text: str | None = None, image: str | None = None,
               thumb: str | None = None) -> bool:
        existing = self.db.one("SELECT id FROM clip_items WHERE hash=?", (digest,))
        if existing:   # copied again: move it to the top
            self.db.execute("UPDATE clip_items SET created=? WHERE id=?", (time.time(), existing["id"]))
        else:
            self.db.execute("INSERT INTO clip_items(kind, text, image, thumb, hash, created) VALUES(?,?,?,?,?,?)",
                            (kind, text, image, thumb, digest, time.time()))
        self._prune()
        self.push()
        return True

    def _prune(self) -> None:
        old = self.db.query("SELECT id, image FROM clip_items WHERE pinned=0 ORDER BY created DESC LIMIT -1 OFFSET ?",
                            (MAX_ITEMS,))
        for row in old:
            self._delete_row(row)

    def _delete_row(self, row: dict) -> None:
        self.db.execute("DELETE FROM clip_items WHERE id=?", (row["id"],))
        img = row.get("image")
        if img and not self.db.one("SELECT 1 FROM clip_items WHERE image=?", (img,)):
            try:
                p = Path(img)
                if p.parent == self.images_dir():   # only ever delete our own files
                    os.remove(p)
            except OSError:
                pass

    # -------------------------------------------------------------- actions
    def copy_item(self, id: int, paste: bool = False) -> None:
        row = self.db.one("SELECT * FROM clip_items WHERE id=?", (int(id),))
        if not row:
            raise ValueError("That item is gone")
        if row["kind"] == "text":
            self._own_seq = self.clip.set_text(row["text"])
        else:
            with Image.open(row["image"]) as img:
                self._own_seq = self.clip.set_image(img)
        self.db.execute("UPDATE clip_items SET created=? WHERE id=?", (time.time(), row["id"]))
        self.push()
        if paste:
            self.app.paste_into_previous_window()

    def pin(self, id: int, pinned: bool = True) -> None:
        self.db.execute("UPDATE clip_items SET pinned=? WHERE id=?", (1 if pinned else 0, int(id)))
        self.push()

    def delete(self, id: int) -> None:
        row = self.db.one("SELECT id, image FROM clip_items WHERE id=?", (int(id),))
        if row:
            self._delete_row(row)
        self.push()

    def forget_text(self, secret: str) -> None:
        """Remove every item that contains this (a Gemini key you just saved)."""
        for row in self.db.query("SELECT id, image FROM clip_items WHERE instr(text, ?) > 0", (secret,)):
            self._delete_row(row)
        self.push()

    def clear(self) -> int:
        """Delete everything that isn't pinned."""
        rows = self.db.query("SELECT id, image FROM clip_items WHERE pinned=0")
        for row in rows:
            self._delete_row(row)
        self.push()
        return len(rows)

    def set_paused(self, paused: bool) -> None:
        self.app.settings.update({"clipboard_paused": bool(paused)})
        self._last_seq = self.clip.sequence()
        self.push()

    def snapshot(self) -> dict:
        items = self.db.query("SELECT id, kind, substr(text, 1, 600) AS text, thumb, created, pinned "
                              "FROM clip_items ORDER BY pinned DESC, created DESC")
        return {"paused": self.paused, "items": [{**i, "pinned": bool(i["pinned"]), "created": i["created"] * 1000}
                                                 for i in items]}
