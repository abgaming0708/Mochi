from datetime import date, datetime

import pytest
import requests

from backend import prayer, weather
from backend.net import CachedFetcher, NetworkError, fetch_json


class FakeResp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_fetch_json_retries_with_exponential_backoff():
    calls, sleeps = [], []

    def get(url, **kw):
        calls.append(kw["timeout"])
        if len(calls) < 3:
            raise requests.ConnectionError("down")
        return FakeResp({"ok": 1})

    assert fetch_json("http://x", get=get, sleep=sleeps.append) == {"ok": 1}
    assert calls == [5, 5, 5]          # every attempt has the 5 s timeout
    assert sleeps == [1.0, 2.0]        # 1 s, then 2 s


def test_fetch_json_gives_up():
    sleeps = []

    def get(url, **kw):
        raise requests.Timeout("slow")

    with pytest.raises(NetworkError):
        fetch_json("http://x", get=get, sleep=sleeps.append, retries=3)
    assert sleeps == [1.0, 2.0]


def test_cached_fetcher_falls_back_to_cache(tmp_path):
    online = {"up": True}

    def fetch(url, params=None):
        if not online["up"]:
            raise NetworkError("offline")
        return {"temp": 20}

    f = CachedFetcher(tmp_path, fetch=fetch)
    data, info = f.get("k", "http://x")
    assert data == {"temp": 20} and info["offline"] is False

    online["up"] = False
    data, info = f.get("k", "http://x")
    assert data == {"temp": 20} and info["offline"] is True


def test_cached_fetcher_without_cache_raises(tmp_path):
    def fetch(url, params=None):
        raise NetworkError("offline")

    with pytest.raises(NetworkError):
        CachedFetcher(tmp_path, fetch=fetch).get("nothing", "http://x")


def _offline_fetcher(tmp_path):
    def fetch(url, params=None):
        raise NetworkError("offline")

    return CachedFetcher(tmp_path, fetch=fetch)


def test_weather_network_failure_gives_friendly_error(tmp_path):
    out = weather.fetch((1.0, 2.0), "Berlin", fetcher=_offline_fetcher(tmp_path))
    assert "error" in out and out["offline"] is True


def test_weather_parse():
    data = {"current": {"temperature_2m": 21.6, "apparent_temperature": 20.1, "weather_code": 0, "is_day": 0,
                        "relative_humidity_2m": 40, "wind_speed_10m": 3.0},
            "daily": {"temperature_2m_max": [25.2], "temperature_2m_min": [12.4]}}
    out = weather.parse(data, "Berlin")
    assert out["temp"] == 22 and out["icon"] == "moon" and out["high"] == 25


def test_prayer_parse_and_next():
    data = {"data": {"timings": {"Fajr": "05:42 (PKT)", "Sunrise": "07:05", "Dhuhr": "12:12",
                                 "Asr": "15:21", "Maghrib": "17:20", "Isha": "18:44"}}}
    sched = prayer.parse_day(data, date(2026, 12, 21))
    assert sched[0] == {"name": "Fajr", "time": "05:42", "date": "2026-12-21"}
    assert prayer.next_prayer(sched, datetime(2026, 12, 21, 6, 0))["name"] == "Dhuhr"  # skips Sunrise
    assert prayer.next_prayer(sched, datetime(2026, 12, 21, 19, 0)) is None


def test_prayer_offline_without_cache(tmp_path):
    out = prayer.fetch({"method": 1, "school": 1}, (52.52, 13.41), fetcher=_offline_fetcher(tmp_path))
    assert "error" in out


def test_prayer_uses_cache_when_offline(tmp_path):
    payload = {"data": {"timings": {p: "05:00" for p in prayer.PRAYERS}}}
    up = {"v": True}

    def fetch(url, params=None):
        if not up["v"]:
            raise NetworkError("offline")
        return payload

    f = CachedFetcher(tmp_path, fetch=fetch)
    day = date(2026, 12, 21)
    assert prayer.fetch({}, (52.52, 13.41), today=day, fetcher=f)["offline"] is False
    up["v"] = False
    out = prayer.fetch({}, (52.52, 13.41), today=day, fetcher=f)
    assert out["offline"] is True and len(out["schedule"]) == 12
