"""
weather.py - current weather from Open-Meteo (free, no API key).

fetch() returns a small dict ready for the UI. Network problems fall back to the
cached copy (offline=True); with no cache at all you get {"error": "..."}.
"""

from __future__ import annotations

from typing import Any

from .logger import get_logger
from .net import CachedFetcher
from .place import tag

log = get_logger("weather")

URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather codes -> (label, lucide icon name)
WMO = {
    0: ("Clear sky", "sun"), 1: ("Mostly clear", "sun"), 2: ("Partly cloudy", "cloud-sun"),
    3: ("Overcast", "cloud"), 45: ("Fog", "cloud-fog"), 48: ("Rime fog", "cloud-fog"),
    51: ("Light drizzle", "cloud-drizzle"), 53: ("Drizzle", "cloud-drizzle"), 55: ("Heavy drizzle", "cloud-drizzle"),
    61: ("Light rain", "cloud-rain"), 63: ("Rain", "cloud-rain"), 65: ("Heavy rain", "cloud-rain"),
    71: ("Light snow", "cloud-snow"), 73: ("Snow", "cloud-snow"), 75: ("Heavy snow", "cloud-snow"),
    80: ("Showers", "cloud-rain"), 81: ("Showers", "cloud-rain"), 82: ("Violent showers", "cloud-rain"),
    95: ("Thunderstorm", "cloud-lightning"), 96: ("Thunderstorm", "cloud-lightning"), 99: ("Thunderstorm", "cloud-lightning"),
}


def parse(data: dict[str, Any], place: str) -> dict[str, Any]:
    cur = data["current"]
    daily = data.get("daily", {})
    code = int(cur.get("weather_code", 0))
    label, icon = WMO.get(code, ("Weather", "cloud"))
    if icon == "sun" and not cur.get("is_day", 1):
        icon = "moon"
    return {
        "place": place,
        "temp": round(cur["temperature_2m"]),
        "feels_like": round(cur.get("apparent_temperature", cur["temperature_2m"])),
        "humidity": cur.get("relative_humidity_2m"),
        "wind": cur.get("wind_speed_10m"),
        "label": label,
        "icon": icon,
        "high": round(daily["temperature_2m_max"][0]) if daily.get("temperature_2m_max") else None,
        "low": round(daily["temperature_2m_min"][0]) if daily.get("temperature_2m_min") else None,
    }


def fetch(spot: tuple[float, float], name: str = "", fetcher: CachedFetcher | None = None) -> dict[str, Any]:
    fetcher = fetcher or CachedFetcher()
    params = {
        "latitude": spot[0],
        "longitude": spot[1],
        "current": "temperature_2m,apparent_temperature,weather_code,is_day,relative_humidity_2m,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "auto",
        "forecast_days": 1,
    }
    try:
        data, info = fetcher.get(f"weather-{tag(spot)}", URL, params)
        out = parse(data, name)
        out.update(info)
        return out
    except Exception as e:
        log.warning("weather unavailable: %s", e)
        return {"error": "Weather is taking a nap — no internet yet.", "offline": True}
