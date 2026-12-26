"""
prayer.py - daily prayer times from the Aladhan API (free, no key).

They belong to the place Mochi found (place.py). Method & school come from settings.json ->
"prayer" (see settings.DEFAULTS); with the method "auto" Aladhan takes the authority nearest to you.
We fetch today AND tomorrow so that after Isha the countdown can point at
tomorrow's Fajr. The countdown itself ticks in JavaScript (no Python polling).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from .logger import get_logger
from .net import CachedFetcher
from .place import tag

log = get_logger("prayer")

URL = "https://api.aladhan.com/v1/timings/{day}"
PRAYERS = ["Fajr", "Sunrise", "Dhuhr", "Asr", "Maghrib", "Isha"]


def clean_time(value: str) -> str:
    """'05:31 (PKT)' -> '05:31'"""
    m = re.search(r"(\d{1,2}):(\d{2})", value or "")
    if not m:
        raise ValueError(f"bad time {value!r}")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def parse_day(data: dict[str, Any], day: date) -> list[dict[str, str]]:
    timings = data["data"]["timings"]
    return [{"name": p, "time": clean_time(timings[p]), "date": day.isoformat()} for p in PRAYERS]


def next_prayer(schedule: list[dict[str, str]], now: datetime) -> dict[str, str] | None:
    """First prayer (not Sunrise) strictly after `now`. Used by tests; JS mirrors it."""
    for p in schedule:
        if p["name"] == "Sunrise":
            continue
        at = datetime.fromisoformat(f"{p['date']}T{p['time']}")
        if at > now:
            return p
    return None


def fetch(cfg: dict[str, Any], spot: tuple[float, float], today: date | None = None,
          fetcher: CachedFetcher | None = None) -> dict[str, Any]:
    fetcher = fetcher or CachedFetcher()
    today = today or date.today()
    method, school = cfg.get("method", "auto"), 1 if cfg.get("school", 1) else 0
    params: dict[str, Any] = {"latitude": spot[0], "longitude": spot[1], "school": school}
    if isinstance(method, int) and not isinstance(method, bool):
        params["method"] = method
    schedule: list[dict[str, str]] = []
    offline = False
    try:
        for day in (today, today + timedelta(days=1)):
            key = f"prayer-{tag(spot)}-{params.get('method', 'auto')}-{school}-{day.isoformat()}"
            data, info = fetcher.get(key, URL.format(day=day.strftime("%d-%m-%Y")), params)
            schedule += parse_day(data, day)
            offline = offline or info["offline"]
    except Exception as e:
        if not schedule:
            log.warning("prayer times unavailable: %s", e)
            return {"error": "Prayer times need the internet once — will retry soon.", "offline": True}
        # Today worked, tomorrow didn't: still fine.
    return {"schedule": schedule, "offline": offline}
