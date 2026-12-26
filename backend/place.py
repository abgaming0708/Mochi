"""
place.py - where are you? Prayer times and the weather depend on it, so Mochi shows
neither before it knows.

settings.json -> "location" -> "mode":
  "ask"    nobody has answered yet (a new Mochi): the window asks once
  "auto"   Windows finds you. Mochi's own page asks for it (frontend/js/place.js), because
           WebView2 already knows how to talk to Windows' location service
  "city"   you typed a city; Open-Meteo's free city search gives its position once

PRIVACY: the position is rounded to about 1 km before it is kept. It's only used to ask
Aladhan (prayer times) and Open-Meteo (weather), and it never goes into the log.
"""

from __future__ import annotations

import hashlib
import math
import threading
from typing import Any, Callable

from .logger import get_logger
from .net import fetch_json

log = get_logger("place")

SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"
MODES = ("ask", "auto", "city")
SAME_PLACE_KM = 3.0      # closer than this = you haven't moved (Wi-Fi positions jump around a little)


def clean_spot(latitude: Any, longitude: Any) -> tuple[float, float] | None:
    """(52.52, 13.41) rounded to ~1 km, or None if that's no place on Earth."""
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or abs(lat) > 90 or abs(lon) > 180:
        return None
    if lat == 0 and lon == 0:          # "null island": what broken location services answer
        return None
    return round(lat, 2), round(lon, 2)


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Straight line over the ground (haversine formula)."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    x = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * math.asin(min(1.0, math.sqrt(x)))


def tag(spot: tuple[float, float]) -> str:
    """A short name for a place, for cache files: the position itself can't be read from it at a glance."""
    return hashlib.sha256(f"{spot[0]:.2f},{spot[1]:.2f}".encode()).hexdigest()[:10]


def search_city(text: str, fetch: Callable[..., Any] = fetch_json) -> list[dict[str, Any]]:
    """[{"name": "Berlin", "detail": "State of Berlin, Germany", "spot": (52.52, 13.41)}, ...]"""
    text = " ".join(str(text or "").split())[:80]
    if len(text) < 2:
        return []
    data = fetch(SEARCH_URL, {"name": text, "count": 10, "language": "en", "format": "json"})
    rows = [r for r in (data or {}).get("results") or [] if clean_spot(r.get("latitude"), r.get("longitude"))]
    towns = [r for r in rows if str(r.get("feature_code", "")).startswith("PPL")]     # not airports, lakes...
    out: list[dict[str, Any]] = []
    for r in towns or rows:
        name = str(r.get("name", ""))[:60]
        detail = ", ".join(dict.fromkeys(str(x) for x in (r.get("admin1"), r.get("country")) if x and x != name))
        if not any((o["name"], o["detail"]) == (name, detail) for o in out):
            out.append({"name": name, "detail": detail[:80], "spot": clean_spot(r["latitude"], r["longitude"])})
    return out[:4]


class Place:
    """Keeps the answer to "where are you?" and tells the page about it (the "place" event)."""

    def __init__(self, settings, bridge, changed: Callable[[], None], search: Callable[[str], list] = search_city) -> None:
        self.settings, self.bridge = settings, bridge
        self.changed = changed             # called when prayer times and weather must be fetched again
        self.search_city = search
        self.ready = False                 # True once the window may ask Windows (app.py)
        self.problem = False               # Windows couldn't, or wasn't allowed to, tell us
        self._results: list[dict[str, Any]] = []
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ reading
    @property
    def mode(self) -> str:
        mode = self.settings.get("location.mode")
        return mode if mode in MODES else "ask"

    @property
    def name(self) -> str:
        return str(self.settings.get("location.name") or "")

    def spot(self) -> tuple[float, float] | None:
        """The position to use, or None while Mochi doesn't know (then nothing is fetched or shown)."""
        if self.mode == "ask":
            return None
        return clean_spot(self.settings.get("location.latitude"), self.settings.get("location.longitude"))

    def state(self) -> dict[str, Any]:
        """For the page. The position itself isn't in it: the page doesn't need it."""
        return {"mode": self.mode, "name": self.name, "known": self.spot() is not None,
                "problem": self.problem, "ready": self.ready}

    def emit(self) -> dict[str, Any]:
        state = self.state()
        self.bridge.emit("place", state)
        return state

    # ------------------------------------------------------------------ answers
    def use_windows(self) -> dict[str, Any]:
        """You said: yes, find me."""
        with self._lock:
            self.problem = False
            if self.mode != "auto":        # a typed city is no longer true; wait for the real answer
                self._save("auto", "", None)
        return self.emit()

    def found(self, latitude: Any, longitude: Any) -> dict[str, Any]:
        """The page heard back from Windows."""
        with self._lock:
            if self.mode != "auto":        # a late answer, after you picked a city
                return self.state()
            new, old = clean_spot(latitude, longitude), self.spot()
            if new is None:
                return self.failed()
            self.problem = False
            if old is None or distance_km(old, new) > SAME_PLACE_KM:
                log.info("Found the place%s", "" if old is None else " again: it changed")
                self._save("auto", "", new)
        return self.emit()

    def failed(self) -> dict[str, Any]:
        """Windows has no answer. The last known place stays in use if there is one."""
        if self.mode == "auto":
            log.info("Windows could not tell where we are (location may be switched off)")
            self.problem = True
        return self.emit()

    def search(self, text: str) -> list[dict[str, Any]]:
        found = self.search_city(text)
        with self._lock:
            self._results = found
        return [{"id": i, "name": r["name"], "detail": r["detail"]} for i, r in enumerate(found)]

    def pick(self, index: int) -> dict[str, Any]:
        """One of the cities search() just found."""
        with self._lock:
            if not 0 <= int(index) < len(self._results):
                raise ValueError("Please search for your city again")
            r = self._results[int(index)]
            self.problem = False
            self._save("city", r["name"], r["spot"])
        return self.emit()

    def _save(self, mode: str, name: str, spot: tuple[float, float] | None) -> None:
        lat, lon = spot or (None, None)
        self.settings.update({"location": {"mode": mode, "name": name, "latitude": lat, "longitude": lon}})
        self.changed()
