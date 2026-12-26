"""
net.py - small, robust HTTP helpers shared by weather.py and prayer.py.

  fetch_json()     one GET with a 5 s timeout and exponential-backoff retries.
  CachedFetcher    fetch_json() + a JSON file cache, so when the internet is
                   down we can still show the last good data ("offline" mode).
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

import requests

from . import paths
from .logger import get_logger

log = get_logger("net")

TIMEOUT = 5  # seconds - every request MUST have a timeout or it can hang forever
USER_AGENT = "Mochi-desktop/1.0"


class NetworkError(Exception):
    """Raised when all retries failed."""


class NotFound(Exception):
    """The server answered 404: retrying won't help, so we fail immediately."""


def _readable(error: Exception) -> str:
    """The error without what was asked: after the "?" stands where you are, or which song you play."""
    return re.sub(r"\?[^\s'\")>]*", "?...", str(error))


def fetch_json(
    url: str,
    params: dict | None = None,
    *,
    timeout: float = TIMEOUT,
    retries: int = 3,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    get: Callable[..., Any] = requests.get,
) -> Any:
    """
    GET url and parse JSON. Tries `retries` times, waiting 1s, 2s, 4s... between
    attempts. `sleep` and `get` are parameters so tests can replace them.
    """
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            resp = get(url, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT})
            if getattr(resp, "status_code", 200) == 404:
                raise NotFound(url)
            resp.raise_for_status()
            return resp.json()
        except NotFound:
            raise
        except Exception as e:  # ConnectionError, Timeout, HTTPError, bad JSON...
            last_error = e
            log.warning("GET %s failed (attempt %d/%d): %s", url, attempt + 1, retries, _readable(e))
            if attempt < retries - 1:
                sleep(backoff * (2 ** attempt))
    raise NetworkError(_readable(last_error))


class CachedFetcher:
    """
    Wraps fetch_json with an on-disk cache in %APPDATA%\\Mochi\\cache.

        data, info = fetcher.get("weather", url, params)
        info == {"offline": False, "fetched_at": 1734770000.0}
    If the network fails and a cached copy exists, that copy is returned with
    offline=True. If there's no cache either, NetworkError is raised.
    """

    def __init__(self, cache_dir: Path | None = None, fetch: Callable[..., Any] = fetch_json) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else paths.cache_dir()
        self.fetch = fetch

    def _file(self, key: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", key)
        return self.cache_dir / f"{safe}.json"

    def read_cache(self, key: str) -> tuple[Any, float] | None:
        try:
            blob = json.loads(self._file(key).read_text(encoding="utf-8"))
            return blob["data"], float(blob["fetched_at"])
        except Exception:
            return None

    def write_cache(self, key: str, data: Any) -> None:
        f = self._file(key)
        tmp = f.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"fetched_at": time.time(), "data": data}), encoding="utf-8")
            os.replace(tmp, f)
        except OSError:
            log.exception("Could not write cache %s", key)

    def get(self, key: str, url: str, params: dict | None = None) -> tuple[Any, dict]:
        try:
            data = self.fetch(url, params)
            self.write_cache(key, data)
            return data, {"offline": False, "fetched_at": time.time()}
        except Exception as e:
            cached = self.read_cache(key)
            if cached is None:
                raise NetworkError(f"offline and no cached data for {key}: {e}") from e
            data, fetched_at = cached
            log.info("Using cached %s from %s", key, time.ctime(fetched_at))
            return data, {"offline": True, "fetched_at": fetched_at}
