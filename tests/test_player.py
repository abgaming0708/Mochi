"""player.py: the play button opens Spotify / YouTube Music by itself. Nothing real is opened here."""

import time

import pytest

from backend.media import MediaService
from backend.player import SUPERMIX, Player, clean_player, clean_youtube_url, web_app_command
from backend.settings import Settings
from tests.conftest import FakeManager, FakeSession, make_factory

APP_ID = "abcdefghijklmnopabcdefghijklmnop"


def wait_for(check, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


class FakeMedia:
    """play_source() answers from a script; the last answer repeats."""

    def __init__(self, *answers, status="idle"):
        self.answers = list(answers)
        self.state = {"status": status}
        self.toggles, self.asked = 0, []

    def play_pause(self):
        self.toggles += 1

    def pause_all(self):
        self.paused_all = True

    def play_source(self, kind, press=True):
        self.asked.append(kind)
        self.pressed = press
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class FakeLauncher:
    def __init__(self, spotify=True, new_window_minimised=False):
        self.spotify = spotify
        self.opened, self.minimised, self.restored, self.closed = [], [], [], []
        self.current = {1: False}                  # a window that was there before
        self._new = new_window_minimised

    def installed(self, source):
        return source != "spotify" or self.spotify

    def open(self, source, url):
        self.opened.append((source, url))
        self.current[2] = self._new

    def windows(self, source):
        return dict(self.current)

    def restore(self, hwnd):
        self.restored.append(hwnd)
        self.current[hwnd] = False

    def close(self, hwnd):
        self.closed.append(hwnd)
        del self.current[hwnd]

    def minimize(self, hwnd):
        self.minimised.append(hwnd)


@pytest.fixture
def make(tmp_path):
    def build(media, launcher=None, timeout=3.0, retry_after=9.0, **cfg):
        settings = Settings(tmp_path / "settings.json")
        settings.update({"player": cfg})
        p = Player(settings, lambda: media, events.append, lambda t, b: toasts.append(b),
                   launcher or FakeLauncher(), timeout=timeout, retry_after=retry_after, poll=0.01, tidy_delay=0.01, tidy_watch=0.1)
        p.events, p.toasts = events, toasts
        return p

    events, toasts = [], []
    return build


def finished(p):
    return wait_for(lambda: p.events and p.events[-1]["phase"] != "opening")


# ------------------------------------------------------------------ play button
def test_play_is_a_normal_toggle_when_something_is_open(make):
    for status in ("playing", "paused"):
        media = FakeMedia("playing", status=status)
        p = make(media)
        p.play_pause()
        assert media.toggles == 1 and p.launcher.opened == []


def test_play_opens_spotify_and_presses_play(make):
    p = make(FakeMedia("none", "none", "waiting", "playing"))
    p.play_pause()
    assert finished(p)
    assert p.launcher.opened == [("spotify", SUPERMIX)]
    assert [e["phase"] for e in p.events] == ["opening", "idle"]
    assert p.events[0]["message"] == "Opening Spotify…" and p.toasts == []


def test_default_can_be_youtube_with_your_own_link(make):
    link = "https://music.youtube.com/playlist?list=PL123"
    p = make(FakeMedia("none", "playing"), default="youtube", youtube_url=link)
    p.play_pause()
    assert finished(p) and p.launcher.opened == [("youtube", link)]


def test_without_spotify_the_play_button_uses_youtube(make):
    p = make(FakeMedia("none", "playing"), FakeLauncher(spotify=False))
    p.play_pause()
    assert finished(p) and p.launcher.opened[0][0] == "youtube"


def test_spotify_button_without_spotify_says_so(make):
    p = make(FakeMedia("none"), FakeLauncher(spotify=False))
    p.start("spotify")
    assert finished(p)
    assert p.events[-1]["phase"] == "error" and "isn't installed" in p.toasts[0] and p.launcher.opened == []


def test_already_open_is_not_opened_again_or_minimised(make):
    p = make(FakeMedia("waiting", "playing"))
    p.start("spotify")
    assert finished(p) and p.launcher.opened == [] and p.launcher.minimised == []


def test_double_click_opens_only_once(make):
    p = make(FakeMedia(*["none"] * 20, "playing"))
    for _ in range(5):
        p.start("spotify")
    assert finished(p) and len(p.launcher.opened) == 1


def test_switching_while_opening_drops_the_first(make):
    p = make(FakeMedia("none"))
    p.start("spotify")
    assert wait_for(lambda: p.launcher.opened)
    p.media().answers = ["none", "playing"]
    p.start("youtube")
    assert finished(p)
    time.sleep(0.05)
    assert [e["source"] for e in p.events if e["phase"] != "opening"] == ["youtube"]


def test_gives_up_with_a_friendly_message_and_can_retry(make):
    p = make(FakeMedia("waiting"), timeout=0.05)
    p.start("youtube")
    assert finished(p)
    assert p.events[-1]["phase"] == "error" and "didn't start" in p.toasts[0]
    p.media().answers = ["playing"]
    p.start("youtube")
    assert wait_for(lambda: p.events[-1]["phase"] == "idle")


def test_a_crash_while_opening_is_reported_not_raised(make):
    launcher = FakeLauncher()
    launcher.open = lambda *_: (_ for _ in ()).throw(OSError("blocked"))
    p = make(FakeMedia("none"), launcher)
    p.start("spotify")
    assert finished(p) and p.toasts == ["Spotify couldn't be opened"]


def test_unknown_source_is_refused(make):
    with pytest.raises(ValueError):
        make(FakeMedia("none")).start("calc.exe")


# ------------------------------------------------------------------ its window
def test_a_stuck_youtube_page_is_opened_once_more(make):
    p = make(FakeMedia("none"), timeout=0.4, retry_after=0.05)
    p.start("youtube")
    assert finished(p) and p.events[-1]["phase"] == "error"
    assert len(p.launcher.opened) == 2 and p.launcher.closed == [2]      # one retry, and never window 1


def test_spotify_is_not_closed_when_slow(make):
    p = make(FakeMedia("none"), timeout=0.2, retry_after=0.05)
    p.start("spotify")
    assert finished(p) and p.launcher.closed == [] and len(p.launcher.opened) == 1


def test_only_the_new_window_is_minimised(make):
    p = make(FakeMedia("none", "playing"))
    p.start("spotify")
    assert finished(p) and wait_for(lambda: p.launcher.minimised == [2])
    p.launcher.current[2] = False                      # you bring it back...
    time.sleep(0.15)
    assert p.launcher.minimised == [2]                 # ...and it stays


def test_a_window_that_appears_after_the_music_is_minimised_too(make):
    launcher = FakeLauncher()
    launcher.open = lambda *a: launcher.opened.append(a)
    p = make(FakeMedia("none", "playing"), launcher)
    p.start("spotify")
    assert finished(p) and launcher.minimised == []
    launcher.current[7] = False
    assert wait_for(lambda: launcher.minimised == [7])


def test_other_browser_windows_never_count(monkeypatch):
    from backend import player, winutil
    monkeypatch.setattr(winutil, "windows_of", lambda exes: {5: "WhatsApp - Brave", 6: "YouTube Music"})
    monkeypatch.setattr(winutil, "is_minimized", lambda h: False)
    assert player.Launcher().windows("youtube") == {6: False}


def test_tidy_can_be_switched_off(make):
    p = make(FakeMedia("none", "playing"), tidy=False)
    p.start("spotify")
    assert finished(p)
    time.sleep(0.15)
    assert p.launcher.minimised == []


def test_minimised_youtube_window_is_restored_so_it_can_start(make):
    p = make(FakeMedia("none", "none", "none", "playing"), FakeLauncher(new_window_minimised=True))
    p.start("youtube")
    assert finished(p) and p.launcher.restored == [2]


# ------------------------------------------------------------------ links and shortcuts
@pytest.mark.parametrize("bad", ["http://music.youtube.com/x", "https://evil.com/?music.youtube.com", "file:///C:/x.exe",
                                 "https://music.youtube.com.evil.com/", "https://user@evil.com/", "calc.exe",
                                 'https://music.youtube.com/" --load-extension=C:/x', "https://youtube.com:99/x"])
def test_only_youtube_links_are_accepted(bad):
    with pytest.raises(ValueError):
        clean_youtube_url(bad)


def test_player_settings_are_cleaned():
    assert clean_youtube_url("  https://youtu.be/abc ") == "https://youtu.be/abc"
    assert clean_player({"default": "vlc", "tidy": 0, "youtube_url": "", "x": 1}) == {"tidy": False, "youtube_url": ""}


def test_web_app_command():
    exe = r"C:\Program Files\Brave\chrome_proxy.exe"
    args = f'--profile-directory="Profile 1" --app-id={APP_ID}'
    assert web_app_command(exe, args, SUPERMIX) == [
        exe, "--profile-directory=Profile 1", f"--app-id={APP_ID}", f"--app-launch-url-for-shortcuts-menu-item={SUPERMIX}"]
    assert web_app_command(r"C:\Windows\cmd.exe", args, SUPERMIX) is None
    assert web_app_command(exe, "--profile-directory=Default", SUPERMIX) is None


# ------------------------------------------------------------------ media.play_source
def test_play_source_plays_one_and_pauses_the_other():
    spotify, brave = FakeSession("Spotify.exe", status=5), FakeSession("Brave._crx_x", status=4)
    svc = MediaService(lambda s: None, lambda a: None, manager_factory=make_factory(FakeManager([brave, spotify])), heartbeat=0.05)
    svc.start()
    try:
        assert wait_for(lambda: svc.state["status"] == "playing")
        assert svc.play_source("spotify") == "waiting"
        assert brave.status == 4                          # not paused before Spotify really plays
        assert svc.play_source("spotify") == "playing"
        assert (spotify.status, brave.status) == (4, 5)
        assert wait_for(lambda: svc.state["app_id"] == "Spotify.exe")
        assert svc.play_source("other") == "none"
    finally:
        svc.stop()


def test_play_source_before_the_media_loop_runs():
    svc = MediaService(lambda s: None, lambda a: None, manager_factory=make_factory(FakeManager()))
    assert svc.play_source("spotify") == "none"


# ------------------------------------------------------------------ a specific song
PAGE = ('{"promotedVideoRenderer":{"videoId":"ADADADADADA"}},{"videoRenderer":{"videoId":"ZYGyuaEU2aA","thumbnail":{},'
        '"title":{"runs":[{"text":"Rehna Tu \\"Lyrical\\" \\u0026 more"}]}}},{"videoRenderer":{"videoId":"BBBBBBBBBBB"}}')


def test_first_result_is_read_and_adverts_are_skipped():
    from backend.player import first_video
    assert first_video(PAGE) == ("ZYGyuaEU2aA", 'Rehna Tu "Lyrical" & more')
    assert first_video("<html>nothing</html>") is None


def test_a_song_is_opened_even_if_youtube_is_already_open(make):
    media = FakeMedia("waiting", "playing", status="playing")
    p = make(media)
    p.find = lambda q: ("ZYGyuaEU2aA", "Rehna Tu")
    assert p.play_song("  rehna   tu ") == "Rehna Tu"
    assert finished(p)
    assert p.launcher.opened == [("youtube", "https://music.youtube.com/watch?v=ZYGyuaEU2aA")]
    assert media.paused_all and media.pressed is False      # the old song must not come back


def test_a_new_song_replaces_the_one_still_opening(make):
    p = make(FakeMedia("waiting"), timeout=0.5)
    p.find = lambda q: (q * 11, q)
    p.play_song("a"), p.play_song("b")
    assert wait_for(lambda: len(p.launcher.opened) == 2 or p.launcher.opened[-1][1].endswith("b" * 11))
    assert finished(p) and p.launcher.opened[-1][1].endswith("b" * 11)


def test_song_problems_are_explained(make):
    import requests
    p = make(FakeMedia("none"))
    p.find = lambda q: None
    with pytest.raises(ValueError, match="couldn't find"):
        p.play_song("zzz")
    def offline(q): raise requests.ConnectionError()
    p.find = offline
    with pytest.raises(ValueError, match="can't reach YouTube"):
        p.play_song("zzz")
    assert not p.launcher.opened


@pytest.mark.parametrize("in_app", [True, False])
def test_only_our_own_last_song_window_is_closed(make, in_app):
    class Windows(FakeLauncher):
        def open(self, source, url):
            self.opened.append((source, url))
            self.current[10 + len(self.opened)] = False
            self.in_app = in_app
    p = make(FakeMedia("playing"), Windows())
    p.find = lambda q: ("A" * 11, "Song | Film | Singer")
    for _ in range(2):
        p.events.clear()
        assert p.play_song("x") == "Song"
        assert finished(p)
        time.sleep(0.2)
    assert p.launcher.closed == ([11] if in_app else [])      # never window 1, never a browser window
