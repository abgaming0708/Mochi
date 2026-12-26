"""MediaService against fake winrt objects: no media, switching, closing, recovery."""

import io
import time
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from backend import media
from backend.media import MediaService, classify_source, live_position, pick_session, status_name
from backend.safety import ModuleStatus
from tests.conftest import FakeManager, FakeSession, make_factory, wait_for


# ----------------------------------------------------------------- pure helpers
@pytest.mark.parametrize("app_id,kind", [
    ("Spotify.exe", "spotify"),
    ("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", "spotify"),
    ("Chrome", "youtube"),
    ("MSEdge", "youtube"),
    ("308046B0AF4A39CB", "other"),
    ("vlc.exe", "other"),
    ("", "none"),
])
def test_classify_source(app_id, kind):
    assert classify_source(app_id)["kind"] == kind


def test_classify_names():
    assert classify_source("vlc.exe")["name"] == "vlc"
    assert classify_source("Chrome")["name"] == "YouTube · Chrome"


def test_pick_session_prefers_playing():
    a, b = FakeSession(status=5), FakeSession(app_id="Chrome", status=4)
    status = lambda s: s.status
    assert pick_session(a, [a, b], status) is b
    assert pick_session(a, [a], status) is a
    assert pick_session(None, [], status) is None
    assert pick_session(None, [a], status) is a


def test_pick_session_survives_broken_session():
    bad, good = FakeSession(), FakeSession(app_id="Chrome", status=4)
    bad.broken = True
    assert pick_session(bad, [bad, good], lambda s: s.get_playback_info().playback_status) is good


def test_live_position():
    now = datetime(2026, 1, 1, 12, 0, 10, tzinfo=timezone.utc)
    lu = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    assert live_position(5, 100, lu, True, now) == 15
    assert live_position(5, 100, lu, False, now) == 5
    assert live_position(95, 100, lu, True, now) == 100                       # clamped to duration
    assert live_position(5, 100, datetime(1601, 1, 1, tzinfo=timezone.utc), True, now) == 5  # bogus stamp


def test_status_name():
    assert status_name(4) == "playing"
    assert status_name(5) == "paused"
    assert status_name(2, "playing") == "playing"  # "changing" keeps previous


# --------------------------------------------------------------------- service
def _png_bytes(color=(255, 0, 0)):
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(buf, format="PNG")
    return buf.getvalue()


class Recorder:
    def __init__(self):
        self.states, self.arts = [], []

    @property
    def last(self):
        return self.states[-1] if self.states else None


def _service(*managers, thumb=None):
    rec = Recorder()

    async def read_thumb(_ref):
        return thumb

    svc = MediaService(rec.states.append, rec.arts.append, status=ModuleStatus(),
                       manager_factory=make_factory(*managers), thumbnail_reader=read_thumb, heartbeat=0.05)
    return svc, rec


def test_no_media_session_gives_idle():
    svc, rec = _service(FakeManager([]))
    svc.start()
    try:
        assert wait_for(lambda: rec.last is not None)
        assert rec.last["status"] == "idle"
    finally:
        svc.stop()


def test_playing_session_and_art():
    s = FakeSession(title="Hello", thumbnail=object())
    svc, rec = _service(FakeManager([s]), thumb=_png_bytes((200, 30, 30)))
    svc.start()
    try:
        assert wait_for(lambda: rec.last and rec.last["title"] == "Hello")
        st = rec.last
        assert st["status"] == "playing" and st["source"]["kind"] == "spotify"
        assert st["duration"] == 200 and st["position"] >= 10
        assert wait_for(lambda: rec.arts)
        art = rec.arts[-1]
        assert art["url"].startswith("data:image/jpeg;base64,") and art["id"] == st["art_id"]
        r, g, b = art["accent"]
        assert r > g and r > b  # reddish accent from a red cover
    finally:
        svc.stop()


def test_session_switching_and_closing():
    spotify = FakeSession("Spotify.exe", "Song", status=5)
    mgr = FakeManager([spotify])
    svc, rec = _service(mgr)
    svc.start()
    try:
        assert wait_for(lambda: rec.last and rec.last["app_id"] == "Spotify.exe")
        chrome = FakeSession("Chrome", "Video", status=4)
        mgr.switch_to(chrome)
        assert wait_for(lambda: rec.last["app_id"] == "Chrome" and rec.last["title"] == "Video")
        assert rec.last["source"]["kind"] == "youtube"
        # old session's handlers were removed, new one is subscribed
        assert spotify.handler_count("media_properties_changed") == 0
        assert chrome.handler_count("media_properties_changed") == 1

        mgr.close(chrome)  # Chrome closed -> back to (paused) Spotify
        assert wait_for(lambda: rec.last["app_id"] == "Spotify.exe")
        mgr.close(spotify)  # everything closed -> idle
        assert wait_for(lambda: rec.last["status"] == "idle")
    finally:
        svc.stop()


def test_commands_and_events():
    s = FakeSession(status=4)
    svc, rec = _service(FakeManager([s]))
    svc.start()
    try:
        assert wait_for(lambda: rec.last and rec.last["status"] == "playing")
        svc.play_pause()
        assert wait_for(lambda: rec.last["status"] == "paused")
        svc.next()
        assert wait_for(lambda: rec.last["title"].endswith("+"))
        svc.seek(12.5)
        assert wait_for(lambda: "seek:125000000" in s.commands)
    finally:
        svc.stop()


def test_broken_manager_is_recreated():
    first = FakeManager([FakeSession(title="Before")])
    second = FakeManager([FakeSession(title="After")])
    factory = make_factory(first, second)
    rec = Recorder()
    svc = MediaService(rec.states.append, rec.arts.append, manager_factory=factory, heartbeat=0.05)
    svc.start()
    try:
        assert wait_for(lambda: rec.last and rec.last["title"] == "Before")
        first.broken = True  # e.g. explorer.exe restarted
        assert wait_for(lambda: rec.last and rec.last["title"] == "After")
        assert factory.calls["n"] >= 2
    finally:
        svc.stop()


def test_recreate_after_wake():
    factory = make_factory(FakeManager([FakeSession()]))
    rec = Recorder()
    svc = MediaService(rec.states.append, rec.arts.append, manager_factory=factory, heartbeat=0.05)
    svc.start()
    try:
        assert wait_for(lambda: rec.last is not None)
        before = factory.calls["n"]
        svc.recreate()
        assert wait_for(lambda: factory.calls["n"] > before)
    finally:
        svc.stop()


def test_factory_failure_does_not_crash():
    calls = {"n": 0}

    async def failing():
        calls["n"] += 1
        raise OSError("GSMTC unavailable")

    rec = Recorder()
    status = ModuleStatus()
    svc = MediaService(rec.states.append, rec.arts.append, status=status, manager_factory=failing, heartbeat=0.05)
    svc.start()
    try:
        assert wait_for(lambda: calls["n"] >= 3)        # keeps retrying
        assert status.snapshot()["media"]["ok"] is False  # UI shows an error state
        assert svc._thread.is_alive()
    finally:
        svc.stop()


def test_commands_before_start_are_ignored():
    svc, _ = _service(FakeManager([]))
    svc.play_pause()  # loop not running yet: must not raise
    svc.seek(5)


# ------------------------------------------------------------ late and stale updates
def test_late_cover_replaces_the_previous_songs_picture(monkeypatch):
    """Players publish the title first; Windows still hands out the old picture for a moment."""
    monkeypatch.setattr(media, "ART_RECHECKS", (0.3,))
    pictures = [_png_bytes((200, 30, 30))]
    s, rec = FakeSession(title="One", thumbnail=object()), Recorder()

    async def read_thumb(_ref):
        return pictures[0]

    svc = MediaService(rec.states.append, rec.arts.append, manager_factory=make_factory(FakeManager([s])),
                       thumbnail_reader=read_thumb, heartbeat=0.05)
    svc.start()
    try:
        assert wait_for(lambda: rec.last and rec.last["title"] == "One")
        old = rec.last["art_id"]
        s.title = "Two"
        s.fire("media_properties_changed")
        assert wait_for(lambda: rec.last["title"] == "Two") and rec.last["art_id"] == old
        pictures[0] = _png_bytes((30, 30, 200))          # no event for this one: Mochi looks again by itself
        assert wait_for(lambda: rec.last["art_id"] != old)
        assert rec.arts[-1]["id"] == rec.last["art_id"] and rec.arts[-1]["accent"][2] > rec.arts[-1]["accent"][0]
        assert len(rec.arts) == 2                        # the same picture is never sent twice
    finally:
        svc.stop()


def test_song_without_a_picture_loses_the_old_one():
    s = FakeSession(title="One", thumbnail=object())
    svc, rec = _service(FakeManager([s]), thumb=_png_bytes())
    svc.start()
    try:
        assert wait_for(lambda: rec.arts and rec.arts[-1]["url"])
        s.title, s.thumbnail = "Two", None
        s.fire("media_properties_changed")
        assert wait_for(lambda: rec.last["title"] == "Two" and rec.arts[-1]["url"] is None)
        assert rec.arts[-1]["id"] == rec.last["art_id"]
    finally:
        svc.stop()


def test_nonsense_report_time_does_not_send_the_song_back():
    """Some browsers say "position 10 s, reported in the year 1601". Looking again later must not
    start from 10 s again."""
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    s = FakeSession("Chrome", "Video")
    s.get_timeline_properties = lambda: SimpleNamespace(
        position=timedelta(seconds=10), start_time=timedelta(0), end_time=timedelta(seconds=200),
        last_updated_time=datetime(1601, 1, 1, tzinfo=timezone.utc))
    svc, rec = _service(FakeManager([s]))
    svc.start()
    try:
        assert wait_for(lambda: rec.last and rec.last["title"] == "Video")
        first = len(rec.states)
        time.sleep(0.6)
        svc.refresh()                                    # what Mochi does when its window comes back
        assert wait_for(lambda: len(rec.states) > first)
        assert 10.5 < rec.last["position"] < 13
        assert abs(rec.last["sampled_at"] / 1000 - time.time()) < 2
    finally:
        svc.stop()
