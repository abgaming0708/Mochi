"""Lyrics: title cleaning, LRC parsing, LRCLIB lookup with fakes, cache, offline, stale requests."""

import threading
import time

import pytest

from backend.lyrics import (LyricsFetcher, LyricsService, best_match, clean_artist, clean_title,
                            parse_lrc, query_candidates)
from backend.net import NetworkError, NotFound
from tests.conftest import wait_for

LRC = "[ar:Someone]\n[00:01.50] First line\n[00:04.00]Second line\n[00:04.00][01:10.25] Chorus\n[00:09.10]"


@pytest.mark.parametrize("raw,clean", [
    ("Blinding Lights (Official Video)", "Blinding Lights"),
    ("Song [Lyrics]", "Song"),
    ("Song (feat. Someone)", "Song"),
    ("Song ft. Someone", "Song"),
    ("Song | Some Channel", "Song"),
    ("Song (4K Remaster)", "Song"),
    ("Plain Title", "Plain Title"),
])
def test_clean_title(raw, clean):
    assert clean_title(raw) == clean


def test_clean_artist():
    assert clean_artist("Daft Punk - Topic") == "Daft Punk"
    assert clean_artist("TheWeekndVEVO") == "TheWeeknd"


def test_query_candidates_youtube_style_first():
    c = query_candidates("The Weeknd - Blinding Lights (Official Video)", "TheWeekndVEVO")
    assert c[0] == ("Blinding Lights", "The Weeknd")
    assert query_candidates("", "x") == []


def test_parse_lrc():
    lines = parse_lrc(LRC)
    assert [l["t"] for l in lines] == [1.5, 4.0, 4.0, 9.1, 70.25]
    assert lines[0]["text"] == "First line"
    assert lines[-1]["text"] == "Chorus"     # one line, two timestamps
    assert lines[3]["text"] == ""            # empty line = instrumental gap


def test_best_match_prefers_synced_then_duration():
    results = [
        {"plainLyrics": "a", "duration": 200},
        {"syncedLyrics": "[00:01.00]x", "duration": 263},
        {"syncedLyrics": "[00:01.00]y", "duration": 201},
    ]
    assert best_match(results, 200)["syncedLyrics"].endswith("y")
    assert best_match([], 200) is None


class FakeApi:
    def __init__(self, get=None, search=None, offline=False):
        self.get, self.search, self.offline, self.calls = get, search or [], offline, []

    def __call__(self, url, params):
        self.calls.append((url.rsplit("/", 1)[-1], dict(params)))
        if self.offline:
            raise NetworkError("offline")
        if url.endswith("/get"):
            if self.get is None:
                raise NotFound(url)
            return self.get
        return self.search


def test_lookup_exact_hit_and_cache(tmp_path):
    api = FakeApi(get={"syncedLyrics": LRC, "plainLyrics": "x"})
    f = LyricsFetcher(api, tmp_path)
    r = f.lookup("Song", "Artist", duration=200.4)
    assert r["status"] == "synced" and len(r["lines"]) == 5
    assert api.calls[0][1]["duration"] == 200
    n = len(api.calls)
    assert f.lookup("Song", "Artist", duration=200)["status"] == "synced"
    assert len(api.calls) == n  # served from the disk cache


def test_lookup_falls_back_to_search(tmp_path):
    api = FakeApi(get=None, search=[{"plainLyrics": "la la", "duration": 100}])
    r = LyricsFetcher(api, tmp_path).lookup("Song", "Artist", duration=100)
    assert r["status"] == "plain" and r["plain"] == "la la"
    assert [c[0] for c in api.calls] == ["get", "search"]


def test_lookup_instrumental_and_not_found(tmp_path):
    assert LyricsFetcher(FakeApi(get={"instrumental": True}), tmp_path).lookup("A", "B")["status"] == "instrumental"
    api = FakeApi(get=None, search=[])
    f = LyricsFetcher(api, tmp_path / "x")
    assert f.lookup("Nope", "Nobody")["status"] == "none"
    n = len(api.calls)
    f.lookup("Nope", "Nobody")
    assert len(api.calls) == n  # "not found" is cached too


def test_offline_is_not_cached(tmp_path):
    api = FakeApi(offline=True)
    f = LyricsFetcher(api, tmp_path)
    with pytest.raises(NetworkError):
        f.lookup("Song", "Artist")
    api.offline, api.get = False, {"plainLyrics": "back online"}
    assert f.lookup("Song", "Artist")["status"] == "plain"


def test_service_reports_offline(tmp_path):
    results = []
    svc = LyricsService(results.append, LyricsFetcher(FakeApi(offline=True), tmp_path))
    svc.request("k", "Song", "Artist")
    assert wait_for(lambda: results)
    assert results[0] == {"key": "k", "source": "LRCLIB", "status": "offline", "lines": [], "plain": ""}
    svc.stop()


def test_service_drops_stale_requests(tmp_path):
    gate = threading.Event()
    results = []

    class SlowFetcher:
        def lookup(self, title, artist, album, duration):
            if title == "first":
                gate.wait(2)
            return {"status": "plain", "lines": [], "plain": title}

    svc = LyricsService(results.append, SlowFetcher())
    svc.request("1", "first", "a")
    time.sleep(0.1)
    svc.request("2", "second", "a")   # user skipped while "first" was loading
    gate.set()
    assert wait_for(lambda: any(r["key"] == "2" for r in results))
    assert all(r["key"] != "1" for r in results)
    svc.stop()
