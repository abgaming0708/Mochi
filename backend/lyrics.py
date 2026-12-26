"""
lyrics.py - song lyrics from LRCLIB (https://lrclib.net): free, no API key.

LRCLIB often has *synced* lyrics in LRC format:
    [00:12.34] I've been tryna call
which lets the Music page highlight the current line as the song plays.

Flow for each new track:
  1. Clean up the title/artist (YouTube titles are messy: "Artist - Song (Official Video)").
  2. Try an exact lookup  GET /api/get?track_name=..&artist_name=..&duration=..
  3. If that's a 404, search GET /api/search and pick the best match
     (synced lyrics first, then the closest duration).
  4. Cache the answer on disk (cache/lyrics/), including "not found",
     so a song you replay never needs the network again.

LyricsService runs lookups on ONE background thread. If you skip songs
quickly, only the newest request is processed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import paths
from .logger import get_logger
from .net import NetworkError, NotFound, fetch_json

log = get_logger("lyrics")

API = "https://lrclib.net/api"
NOT_FOUND_TTL = 3 * 24 * 3600  # re-check "no lyrics" songs after 3 days

# "(Official Video)", "[Lyrics]", "(Audio)", "(4K Remaster)" ...
_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*\b(official|video|audio|lyrics?|visuali[sz]er|mv|m/v|hd|hq|4k|remaster(ed)?|"
    r"explicit|clean|live|color coded|performance)\b[^\)\]]*[\)\]]",
    re.I,
)
_FEAT = re.compile(r"\s*[\(\[]?\s*\b(feat\.?|ft\.?|featuring)\s+[^\)\]]*[\)\]]?", re.I)
_LRC_TIME = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")


# --------------------------------------------------------------------------- #
# Pure helpers (unit-tested)
# --------------------------------------------------------------------------- #
def clean_title(title: str) -> str:
    t = _NOISE.sub("", title or "")
    t = _FEAT.sub("", t)
    t = t.split(" | ")[0]               # "Song | Some Channel"
    return re.sub(r"\s{2,}", " ", t).strip(" -–")


def clean_artist(artist: str) -> str:
    a = re.sub(r"\s*-\s*Topic$", "", artist or "", flags=re.I)  # YouTube auto channels
    a = re.sub(r"(VEVO|Official)$", "", a, flags=re.I)
    return a.strip()


def query_candidates(title: str, artist: str) -> list[tuple[str, str]]:
    """Possible (track, artist) pairs to look up, best guess first."""
    t, a = clean_title(title), clean_artist(artist)
    out: list[tuple[str, str]] = []
    for sep in (" - ", " – ", " — "):
        if sep in t:  # YouTube style "Artist - Song"
            left, right = t.split(sep, 1)
            out.append((clean_title(right), left.strip()))
            break
    out.append((t, a))
    seen, unique = set(), []
    for track, art in out:
        k = (track.lower(), art.lower())
        if track and k not in seen:
            seen.add(k)
            unique.append((track, art))
    return unique


def parse_lrc(text: str) -> list[dict[str, Any]]:
    """'[01:02.50] hello' -> [{"t": 62.5, "text": "hello"}], sorted by time."""
    lines = []
    for raw in (text or "").splitlines():
        stamps = list(_LRC_TIME.finditer(raw))
        if not stamps:
            continue
        words = _LRC_TIME.sub("", raw).strip()
        for m in stamps:
            seconds = int(m.group(1)) * 60 + float(m.group(2).replace(":", "."))
            lines.append({"t": round(seconds, 2), "text": words})
    lines.sort(key=lambda x: x["t"])
    return lines


def to_result(item: dict[str, Any]) -> dict[str, Any]:
    """LRCLIB record -> what the UI needs."""
    if item.get("instrumental"):
        return {"status": "instrumental", "lines": [], "plain": ""}
    synced = parse_lrc(item.get("syncedLyrics") or "")
    if synced:
        return {"status": "synced", "lines": synced, "plain": item.get("plainLyrics") or ""}
    plain = (item.get("plainLyrics") or "").strip()
    if plain:
        return {"status": "plain", "lines": [], "plain": plain}
    return {"status": "none", "lines": [], "plain": ""}


def best_match(results: list[dict[str, Any]], duration: float) -> dict[str, Any] | None:
    """Prefer synced lyrics, then the closest duration (if we know it)."""
    usable = [r for r in results if r.get("syncedLyrics") or r.get("plainLyrics") or r.get("instrumental")]
    if not usable:
        return None

    def score(r):
        dur_gap = abs(float(r.get("duration") or 0) - duration) if duration else 0
        if duration and dur_gap > 20:     # almost certainly a different version
            dur_gap += 1000
        return (0 if r.get("syncedLyrics") else 1, dur_gap)

    return min(usable, key=score)


# --------------------------------------------------------------------------- #
# Fetcher with disk cache
# --------------------------------------------------------------------------- #
class LyricsFetcher:
    def __init__(self, get_json: Callable[..., Any] | None = None, cache_dir: Path | None = None) -> None:
        self.get_json = get_json or (lambda url, params: fetch_json(url, params, retries=2))
        self._cache_dir = cache_dir

    @property
    def cache_dir(self) -> Path:
        d = self._cache_dir or (paths.cache_dir() / "lyrics")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _cache_file(self, title: str, artist: str) -> Path:
        h = hashlib.sha1(f"{title.lower()}|{artist.lower()}".encode(), usedforsecurity=False).hexdigest()[:20]
        return self.cache_dir / f"{h}.json"

    def _read_cache(self, f: Path) -> dict | None:
        try:
            blob = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return None
        if blob["result"]["status"] == "none" and time.time() - blob["saved"] > NOT_FOUND_TTL:
            return None
        return blob["result"]

    def _write_cache(self, f: Path, result: dict) -> None:
        tmp = f.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"saved": time.time(), "result": result}), encoding="utf-8")
            os.replace(tmp, f)
        except OSError:
            log.debug("lyrics cache write failed", exc_info=True)

    def lookup(self, title: str, artist: str, album: str = "", duration: float = 0) -> dict[str, Any]:
        """Returns {"status": synced|plain|instrumental|none, ...}. Raises NetworkError when offline."""
        f = self._cache_file(title, artist)
        cached = self._read_cache(f)
        if cached is not None:
            return cached

        result = {"status": "none", "lines": [], "plain": ""}
        for track, art in query_candidates(title, artist):
            params = {"track_name": track, "artist_name": art}
            if duration:
                params["duration"] = round(duration)
            try:
                result = to_result(self.get_json(f"{API}/get", params))
            except NotFound:
                search = {"track_name": track}
                if art:
                    search["artist_name"] = art
                hit = best_match(self.get_json(f"{API}/search", search) or [], duration)
                result = to_result(hit) if hit else result
            if result["status"] != "none":
                break

        self._write_cache(f, result)
        return result


# --------------------------------------------------------------------------- #
# Background service
# --------------------------------------------------------------------------- #
class LyricsService:
    """One worker thread; a new request replaces any request still waiting."""

    def __init__(self, on_result: Callable[[dict], None], fetcher: LyricsFetcher | None = None) -> None:
        self.on_result = on_result
        self.fetcher = fetcher or LyricsFetcher()
        self._cond = threading.Condition()
        self._pending: dict | None = None
        self._stop = False
        threading.Thread(target=self._run, name="lyrics", daemon=True).start()

    def request(self, key: str, title: str, artist: str, album: str = "", duration: float = 0) -> None:
        with self._cond:
            self._pending = {"key": key, "title": title, "artist": artist, "album": album, "duration": duration}
            self._cond.notify()

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify()

    def _run(self) -> None:
        while True:
            with self._cond:
                while self._pending is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                job, self._pending = self._pending, None
            try:
                result = self.fetcher.lookup(job["title"], job["artist"], job["album"], job["duration"])
            except NetworkError:
                result = {"status": "offline", "lines": [], "plain": ""}
            except Exception:
                log.exception("lyrics lookup failed")
                result = {"status": "none", "lines": [], "plain": ""}
            with self._cond:
                stale = self._pending is not None  # user already skipped to another song
            if not stale:
                try:
                    self.on_result({"key": job["key"], "source": "LRCLIB", **result})
                except Exception:
                    log.exception("lyrics callback failed")
