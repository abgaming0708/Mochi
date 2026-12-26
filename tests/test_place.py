"""Where you are (place.py), what Mochi calls you (person.py), and that neither leaks."""
import json
from types import SimpleNamespace

import pytest

from backend import net, person, place, prayer, weather
from backend.net import CachedFetcher, NetworkError, fetch_json
from backend.place import Place, clean_spot, distance_km, search_city
from backend.settings import Settings

BERLIN = {"name": "Berlin", "admin1": "State of Berlin", "country": "Germany", "latitude": 52.52437, "longitude": 13.41053, "feature_code": "PPLC"}


class FakeBridge:
    def __init__(self):
        self.last = {}

    def emit(self, event, payload):
        self.last[event] = payload


@pytest.fixture
def p(tmp_path):
    calls = []
    found = [{"name": "Berlin", "detail": "Germany", "spot": (52.52, 13.41)}]
    out = Place(Settings(tmp_path / "settings.json"), FakeBridge(), lambda: calls.append(1), search=lambda text: found)
    out.calls = calls
    return out


# ---------------------------------------------------------------- the place
def test_a_new_mochi_knows_no_place(p):
    assert p.mode == "ask" and p.spot() is None and p.state()["known"] is False


def test_windows_answer_is_rounded_and_kept(p):
    p.use_windows()
    assert p.spot() is None                       # nothing to show before the real answer
    p.found(24.713552, 46.675297)
    assert p.spot() == (24.71, 46.68)
    assert Settings(p.settings.path).get("location.latitude") == 24.71
    assert p.bridge.last["place"] == {"mode": "auto", "name": "", "known": True, "problem": False, "ready": False}


def test_an_answer_nobody_asked_for_is_ignored(p):
    p.found(24.7, 46.7)
    assert p.mode == "ask" and p.spot() is None


def test_small_moves_are_ignored_and_travelling_is_noticed(p):
    p.use_windows()
    p.found(52.52, 13.41)
    before = len(p.calls)
    p.found(52.53, 13.42)
    assert p.spot() == (52.52, 13.41) and len(p.calls) == before
    p.found(48.14, 11.58)
    assert p.spot() == (48.14, 11.58) and len(p.calls) == before + 1


def test_no_answer_keeps_the_last_known_place(p):
    p.use_windows()
    assert p.failed()["problem"] is True and p.spot() is None
    p.found(52.52, 13.41)
    state = p.failed()
    assert state["known"] is True and p.spot() == (52.52, 13.41)


def test_choosing_a_city_and_going_back_to_windows(p):
    assert p.search("berl") == [{"id": 0, "name": "Berlin", "detail": "Germany"}]
    state = p.pick(0)
    assert state["mode"] == "city" and state["name"] == "Berlin" and p.spot() == (52.52, 13.41)
    p.found(24.7, 46.7)                           # a late answer from Windows doesn't overrule you
    assert p.spot() == (52.52, 13.41)
    p.use_windows()
    assert p.spot() is None and p.name == ""      # the city's times go away at once


@pytest.mark.parametrize("index", [-1, 1, 99])
def test_picking_something_that_was_not_offered(p, index):
    p.search("berl")
    with pytest.raises(ValueError):
        p.pick(index)
    assert p.mode == "ask"


@pytest.mark.parametrize("lat, lon", [(None, None), ("x", 1), (91, 0), (0, 181), (0, 0), (float("nan"), 1), (float("inf"), 1), ([], {})])
def test_impossible_positions(lat, lon):
    assert clean_spot(lat, lon) is None


def test_broken_settings_file_does_not_crash(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"location": {"mode": "moon", "latitude": "far", "longitude": None}}), encoding="utf-8")
    broken = Place(Settings(f), FakeBridge(), lambda: None)
    assert broken.mode == "ask" and broken.spot() is None


def test_distance():
    assert 500 < distance_km((52.52, 13.41), (48.14, 11.58)) < 510
    assert distance_km((10, 20), (10, 20)) == 0


# ---------------------------------------------------------------- the city search
def test_city_search_keeps_towns_and_drops_doubles():
    airport = {**BERLIN, "name": "Berlin Airport", "feature_code": "AIRP"}
    rows = [BERLIN, dict(BERLIN), airport, {"name": "Nowhere"}, {**BERLIN, "admin1": "Ohio", "country": "United States", "latitude": 40.56}]
    asked = []
    out = search_city("  berlin ", fetch=lambda url, params: (asked.append(params), {"results": rows})[1])
    assert [(r["name"], r["detail"]) for r in out] == [("Berlin", "State of Berlin, Germany"), ("Berlin", "Ohio, United States")]
    assert out[0]["spot"] == (52.52, 13.41) and asked[0]["name"] == "berlin"


def test_city_search_without_result_or_text():
    assert search_city("zzqqxx", fetch=lambda url, params: {"generationtime_ms": 0.5}) == []
    assert search_city("b", fetch=lambda *a: pytest.fail("one letter is no city")) == []


# ---------------------------------------------------------------- what is asked, and what is written down
def test_prayer_and_weather_ask_for_the_place(tmp_path):
    asked = []

    def fetch(url, params=None):
        asked.append((url, params))
        return {"data": {"timings": {n: "05:00" for n in prayer.PRAYERS}}} if "aladhan" in url else {"current": {"temperature_2m": 9}}

    f = CachedFetcher(tmp_path, fetch=fetch)
    assert len(prayer.fetch({"method": "auto", "school": 1}, (52.52, 13.41), fetcher=f)["schedule"]) == 12
    assert asked[0][1] == {"latitude": 52.52, "longitude": 13.41, "school": 1}      # no method: the nearest authority
    prayer.fetch({"method": 3, "school": 0}, (52.52, 13.41), fetcher=f)
    assert asked[-1][1]["method"] == 3 and asked[-1][1]["school"] == 0
    assert weather.fetch((52.52, 13.41), "Berlin", fetcher=f)["place"] == "Berlin"
    assert not any("52.5" in x.name or "52_5" in x.name for x in tmp_path.iterdir())      # not even in the file names


def test_another_places_saved_times_are_never_shown(tmp_path):
    up = {"v": True}

    def fetch(url, params=None):
        if not up["v"]:
            raise NetworkError("offline")
        return {"data": {"timings": {n: "05:00" for n in prayer.PRAYERS}}} if "aladhan" in url else {"current": {"temperature_2m": 9}}

    f = CachedFetcher(tmp_path, fetch=fetch)
    prayer.fetch({}, (52.52, 13.41), fetcher=f)
    weather.fetch((52.52, 13.41), fetcher=f)
    up["v"] = False
    assert "schedule" in prayer.fetch({}, (52.52, 13.41), fetcher=f)
    assert "error" in prayer.fetch({}, (24.71, 46.68), fetcher=f) and "error" in weather.fetch((24.71, 46.68), fetcher=f)


def test_the_log_never_says_where_you_are(monkeypatch, tmp_path):
    lines = []
    fake = SimpleNamespace(**{k: (lambda msg, *a, **kw: lines.append(msg % a if a else msg)) for k in ("info", "warning", "exception", "debug", "error")})
    for module in (net, prayer, weather, place):
        monkeypatch.setattr(module, "log", fake)

    def get(url, params=None, **kw):
        raise OSError(f"Max retries exceeded with url: /v1/x?latitude={params.get('latitude')}&name={params.get('name')} (Caused by timeout)")

    f = CachedFetcher(tmp_path, fetch=lambda url, params=None: fetch_json(url, params, get=get, sleep=lambda s: None))
    prayer.fetch({}, (52.52, 13.41), fetcher=f)
    weather.fetch((52.52, 13.41), "Berlin", fetcher=f)
    with pytest.raises(NetworkError) as e:
        search_city("Berlin", fetch=f.fetch)
    text = "\n".join([*lines, str(e.value)])
    assert "Max retries" in text and "52.5" not in text and "13.4" not in text and "Berlin" not in text


# ---------------------------------------------------------------- your name
@pytest.mark.parametrize("full, first", [
    ("Robin Miller", "Robin"), ("robin.miller42", "Robin"), ("Miller, Robin", "Robin"), ("ROBIN", "Robin"), ("Dr. Robin Miller", "Robin"),
    ("José García", "José"), ("محمد علی", "محمد"), ("MacKenzie Fox", "MacKenzie"), ("O'Brien", "O'Brien"), ("robin@example.com", "Robin"),
    ("DESKTOP-7\\user", ""), ("PC-42", ""), ("Admin", ""), ("Student Account", ""), ("", ""), (None, ""), ("x", "")])
def test_first_name(full, first):
    assert person.first_name(full) == first


def test_everybody_is_called_by_their_own_name(monkeypatch, tmp_path):
    s = Settings(tmp_path / "settings.json")
    monkeypatch.setattr(person, "windows_name", lambda: "Robin")
    assert person.call_me(s) == "Robin"           # just installed
    s.update({"user_name": "  Zoe \n"})
    assert person.call_me(s) == "Zoe"             # you said so
    s.update({"user_name": ""})
    monkeypatch.setattr(person, "windows_name", lambda: "")
    assert person.call_me(s) == "friend"


def test_windows_name_never_crashes(monkeypatch):
    monkeypatch.setattr(person, "_full_name", lambda: (_ for _ in ()).throw(OSError("no")))
    monkeypatch.setenv("USERNAME", "robin")
    person.windows_name.cache_clear()
    try:
        assert person.windows_name() == "Robin"
    finally:
        person.windows_name.cache_clear()
