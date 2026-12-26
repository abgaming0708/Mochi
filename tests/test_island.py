"""The island: which state shows (with a fake clock), alerts vs toasts, settings, and the
window rules (fullscreen, monitors, click-through) with Windows itself faked."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from backend import island, winutil
from backend.bridge import Bridge
from backend.hotkeys import HotkeyService
from backend.island import IslandController, IslandModel, clean_settings, pick_activity, plain_title
from backend.notify import Notifier
from backend.settings import Settings, migrate

PLAYING = {"status": "playing", "title": "Yellow", "artist": "Coldplay"}
IDLE = {"status": "idle", "title": "", "artist": ""}


def timers(*running, sleep=None, stopwatch=None):
    return {"enabled": True, "sleep": sleep, "stopwatch": stopwatch or {"running": False},
            "timers": [{"state": "running", "label": label, "ends_at": ends, "duration": 60} for label, ends in running]}


NO_TIMERS = timers()
TEA = timers(("Tea", 5000))
POMODORO = {"enabled": True, "phase": "focus", "ends_at": 9000, "remaining": None, "total": 1500}


class Clock:
    """Drives a model through time: clock.run(0.5) = half a second in 30 Hz steps, like the real loop."""

    def __init__(self, model):
        self.m, self.now = model, 100.0

    def run(self, seconds):
        for _ in range(max(1, round(seconds * 30))):
            self.now += 1 / 30
            self.m.tick(self.now)
        return self.m.view()


@pytest.fixture
def m():
    return IslandModel()


@pytest.fixture
def clock(m):
    return Clock(m)


# ------------------------------------------------------------ which activity
def test_activity_priority():
    everything = timers(("Tea", 5000), ("Egg", 3000), sleep={"ends_at": 99}, stopwatch={"running": True, "started": 1, "elapsed": 0})
    assert pick_activity(everything, POMODORO)["kind"] == "sleep"
    everything["sleep"] = None
    assert pick_activity(everything, POMODORO)["kind"] == "pomodoro"
    assert pick_activity(everything, None)["label"] == "Egg"          # the one that ends first
    everything["timers"] = []
    assert pick_activity(everything, None)["kind"] == "stopwatch"
    assert pick_activity(NO_TIMERS, {"enabled": True, "phase": "idle"}) is None


def test_switched_off_modules_show_nothing():
    assert pick_activity({"enabled": False}, {"enabled": False}) is None
    assert pick_activity(None, None) is None


# --------------------------------------------------------------- compact states
def test_idle_music_activity_and_bubble(m, clock):
    assert clock.run(0.1)["state"] == "idle"
    m.set_timers(TEA)
    view = clock.run(0.1)
    assert (view["state"], view["bubble"]) == ("activity", False)     # alone: the main island shows it
    m.set_media(PLAYING, clock.now)
    view = clock.run(0.1)
    assert (view["state"], view["bubble"]) == ("music", True)         # together: the bubble splits off
    m.set_timers(NO_TIMERS)
    assert clock.run(0.1)["bubble"] is False                          # and merges back


def test_bubble_can_be_switched_off(m, clock):
    m.show_bubble = False
    m.set_media(PLAYING, clock.now)
    m.set_timers(TEA)
    view = clock.run(0.1)
    assert view["bubble"] is False and view["activity"]["label"] == "Tea"   # shown next to the waveform


def test_paused_music_still_shows(m, clock):
    m.set_media({**PLAYING, "status": "paused"}, clock.now)
    assert clock.run(0.1)["state"] == "music"


# --------------------------------------------------------------- hover and click
def test_hover_expands_after_400ms_and_collapses_600ms_after_leaving(m, clock):
    m.set_media(PLAYING, clock.now)
    clock.run(0.1)
    m.hover(True, clock.now)
    assert clock.run(0.3)["state"] == "music"
    assert clock.run(0.2)["state"] == "expanded"
    m.hover(False, clock.now)
    assert clock.run(0.5)["state"] == "expanded"
    m.hover(True, clock.now)                                          # came back in time: stays open
    assert clock.run(1)["state"] == "expanded"
    m.hover(False, clock.now)
    assert clock.run(0.7)["state"] == "music"


def test_brushing_past_does_not_expand(m, clock):
    m.set_media(PLAYING, clock.now)
    m.hover(True, clock.now)
    clock.run(0.2)
    m.hover(False, clock.now)
    assert clock.run(2)["state"] == "music"


def test_click_expands_at_once_and_album_art_opens_mochi(m, clock):
    m.set_media(PLAYING, clock.now)
    m.hover(True, clock.now)
    assert m.click("main", clock.now) is None and m.state() == "expanded"
    assert m.click("main", clock.now) is None and m.state() == "expanded"   # a stray click doesn't close it
    assert m.click("art", clock.now) == "open_music" and m.state() == "music"


def test_bubble_click_opens_the_activity(m, clock):
    m.set_media(PLAYING, clock.now)
    m.set_timers(TEA)
    m.hover(True, clock.now)
    m.click("bubble", clock.now)
    assert clock.run(0.1)["state"] == "activity_expanded"
    assert m.click("main", clock.now) == "open_focus"


def test_expanded_music_closes_when_the_player_quits(m, clock):
    m.set_media(PLAYING, clock.now)
    m.click("main", clock.now)
    m.set_media(IDLE, clock.now)
    assert clock.run(0.1)["state"] == "idle"


def test_dragging_does_not_expand(m, clock):
    m.set_media(PLAYING, clock.now)
    m.hover(True, clock.now)
    m.dragging = True
    assert clock.run(2)["state"] == "music"


def test_menu_opens_and_closes(m, clock):
    m.hover(True, clock.now)
    m.toggle_menu()
    assert clock.run(3)["state"] == "menu"                            # stays while the mouse is on it
    m.hover(False, clock.now)
    assert clock.run(0.7)["state"] == "idle"


# ------------------------------------------------------------------------ alerts
def test_track_change_shows_for_3s_then_goes_back(m, clock):
    m.set_media(PLAYING, clock.now)
    assert clock.run(0.1)["state"] == "music"                         # the first song is not a "change"
    m.set_media({**PLAYING, "title": "Fix You"}, clock.now)
    view = clock.run(0.1)
    assert (view["state"], view["alert"]["title"]) == ("alert", "Fix You")
    assert clock.run(2.7)["state"] == "alert"
    assert clock.run(0.4)["state"] == "music"


def test_pausing_is_not_a_track_change(m, clock):
    m.set_media(PLAYING, clock.now)
    m.set_media({**PLAYING, "status": "paused"}, clock.now)
    assert clock.run(0.1)["state"] == "music"


def test_skipping_quickly_shows_only_the_newest_song(m, clock):
    m.set_media(PLAYING, clock.now)
    for title in ("A", "B", "C"):
        m.set_media({**PLAYING, "title": title}, clock.now)
        clock.run(0.1)
    assert [a["title"] for a in m.alerts] == ["C"]


def test_alerts_queue_and_never_overlap(m, clock):
    m.push_alert("usb", "USB plugged in", "E:", clock.now)
    m.push_alert("battery", "Battery low", "20%", clock.now)
    m.push_alert("battery", "Battery low", "20%", clock.now)          # the same one twice = once
    seen = []
    for _ in range(8):
        view = clock.run(1)
        seen.append(view["alert"]["title"] if view["alert"] else view["state"])
    assert seen == ["USB plugged in"] * 2 + ["USB plugged in"] * (seen.count("USB plugged in") - 2) \
        + ["Battery low"] * seen.count("Battery low") + ["idle"] * seen.count("idle")
    assert seen.count("USB plugged in") in (2, 3) and seen.count("Battery low") in (2, 3, 4) and seen[-1] == "idle"


def test_alarm_stays_until_clicked_and_jumps_the_queue(m, clock):
    m.push_alert("usb", "USB", "", clock.now)
    clock.run(1)
    m.push_alert("timer", "Wake up", "07:30", clock.now, sticky=True)
    assert clock.run(600)["alert"]["title"] == "Wake up"
    m.click("alert", clock.now)
    assert clock.run(0.1)["alert"]["title"] == "USB"                  # the interrupted alert gets its turn
    assert clock.run(3.2)["state"] == "idle"


def test_normal_alert_waits_while_expanded_but_an_alarm_does_not(m, clock):
    m.set_media(PLAYING, clock.now)
    m.hover(True, clock.now)
    m.click("main", clock.now)
    m.push_alert("usb", "USB", "", clock.now)
    assert clock.run(5)["state"] == "expanded"
    m.push_alert("timer", "Alarm", "", clock.now, sticky=True)
    assert clock.run(0.1)["state"] == "alert"
    m.click("alert", clock.now)
    assert clock.run(0.1)["state"] == "expanded"
    m.hover(False, clock.now)
    assert clock.run(0.8)["alert"]["title"] == "USB"                  # its 3 seconds only start now
    assert clock.run(2)["state"] == "alert"


def test_queue_is_limited(m, clock):
    for i in range(50):
        m.push_alert("usb", f"USB {i}", "", clock.now)
    assert len(m.alerts) == island.MAX_ALERTS


# --------------------------------------------------------------- volume, idle fade
def test_volume_bar_shows_and_delays_expanding(m, clock):
    m.set_media(PLAYING, clock.now)
    m.hover(True, clock.now)
    for _ in range(5):
        m.show_volume(0.5, clock.now)
        assert clock.run(0.3)["state"] == "volume"
    m.hover(False, clock.now)
    assert clock.run(1.3)["state"] == "music"


def test_idle_fades_after_5s_and_comes_back(m, clock):
    clock.run(0.1)
    assert clock.run(4.5)["faded"] is False
    assert clock.run(1)["faded"] is True
    m.set_media(PLAYING, clock.now)
    assert clock.run(0.1)["faded"] is False


def test_hovering_a_faded_island_brings_it_back(m, clock):
    clock.run(6)
    m.hover(True, clock.now)
    assert clock.run(0.2)["faded"] is True                            # passing by isn't enough
    view = clock.run(0.4)
    assert (view["state"], view["faded"]) == ("peek", False)


def test_fade_can_be_switched_off(m, clock):
    m.fade_idle = False
    assert clock.run(20)["faded"] is False


# ------------------------------------------------------------- settings and hotkey
def test_clean_settings_ignores_junk():
    assert clean_settings({"enabled": 1, "speed": "warp", "alerts": {"usb": 0, "evil": 1}, "x": 2}) == \
        {"enabled": True, "alerts": {"usb": False}}
    assert clean_settings("nope") == {}


def test_old_pill_settings_carry_over(tmp_path):
    old = migrate({"startup_mode": "pill", "pill_visible": True, "hotkeys": {"toggle_pill": "ctrl+alt+p"}})
    assert old == {"startup_mode": "island", "hotkeys": {"toggle_island": "ctrl+alt+p"}}
    (tmp_path / "s.json").write_text('{"startup_mode": "tray", "hotkeys": {"next": "f9"}}')
    s = Settings(tmp_path / "s.json")
    assert s.get("startup_mode") == "tray" and s.get("hotkeys.toggle_island") == "ctrl+alt+m"
    assert s.get("island.alerts.track") is True


def test_plain_title():
    assert plain_title("🔌 USB plugged in") == "USB plugged in"
    assert plain_title("⏏️ USB removed") == "USB removed"
    assert plain_title("⏰") == "⏰"


def test_hotkey_fallback_when_the_first_choice_is_taken():
    added = {}
    kb = SimpleNamespace(add_hotkey=lambda c, f, suppress=False: added.setdefault(c, f), remove_hotkey=lambda h: None)
    svc = HotkeyService(keyboard_module=kb, probe=lambda c: c == "ctrl+alt+m")
    warnings = svc.start({"toggle_island": "ctrl+alt+m"}, {"toggle_island": lambda: None},
                         fallbacks={"toggle_island": "ctrl+alt+i"})
    assert list(added) == ["ctrl+alt+i"] and svc.used == {"toggle_island": "ctrl+alt+i"}
    assert "uses ctrl+alt+i" in warnings["toggle_island"]


# ------------------------------------------------------------------ the controller
class FakeApp:
    def __init__(self):
        self.bridge, self.settings, self.sent = Bridge(), Settings(), []
        self.bridge.send = lambda name, event, payload: self.sent.append((event, payload))
        self.status = SimpleNamespace(set_error=lambda *a: None)
        self.tray = self.media = self.volume = None
        self._quitting = False

    def update_settings(self, patch):
        self.settings.update(patch)


@pytest.fixture
def ctl(monkeypatch):
    """A controller that believes it has a window; every Windows call is faked."""
    c = IslandController(FakeApp())
    c._hwnd, c._page_ready, c.visible = 42, True, True
    c.styles, c.shown = [], []
    monkeypatch.setattr(winutil, "get_rect", lambda h: (100, 0, 675, 295))
    monkeypatch.setattr(winutil, "scale_for", lambda h: 1.25)
    monkeypatch.setattr(winutil, "left_button_down", lambda: False)
    monkeypatch.setattr(winutil, "set_click_through", lambda h, on: c.styles.append(on))
    monkeypatch.setattr(winutil, "show_no_activate", lambda h, on: c.shown.append(on))
    monkeypatch.setattr(winutil, "set_topmost", lambda h: None)
    monkeypatch.setattr(winutil, "is_window", lambda h: True)
    monkeypatch.setattr(winutil, "fix_overlay_styles", lambda h, click_through: False)
    monkeypatch.setattr(winutil, "move", lambda *a: None)
    monkeypatch.setattr(winutil, "fullscreen_on", lambda *a: 0)
    return c


def test_only_the_shape_takes_clicks(ctl, monkeypatch):
    ctl.page_event("bounds", {"rects": [[120, 10, 220, 36]]})
    at = lambda x, y: monkeypatch.setattr(winutil, "cursor_pos", lambda: (x, y))
    at(100 + 125 * 1.25, 20 * 1.25)                                   # on the capsule (125% scaling)
    ctl._track_cursor(1.0)
    at(100 + 60 * 1.25, 20 * 1.25)                                    # inside the window, beside the capsule
    ctl._track_cursor(1.1)
    ctl._track_cursor(1.2)                                            # nothing changed: no extra call
    assert ctl.styles == [False, True]


def test_faded_island_lets_clicks_through(ctl, monkeypatch):
    ctl.page_event("bounds", {"rects": [[120, 10, 220, 36]]})
    monkeypatch.setattr(winutil, "cursor_pos", lambda: (260, 25))
    ctl.model.faded = True
    ctl._track_cursor(1.0)
    assert ctl.styles == [True]


def test_fullscreen_hides_it_and_alerts_become_toasts(ctl, monkeypatch):
    assert ctl.offer("usb", "🔌 USB plugged in", "E:") is True
    assert ctl.model.alerts[0]["title"] == "USB plugged in"
    monkeypatch.setattr(winutil, "fullscreen_on", lambda *a: 77)
    ctl._housekeeping(time.monotonic())
    assert ctl.visible is False and ctl.shown == [False]
    assert ctl.offer("usb", "USB", "") is False
    monkeypatch.setattr(winutil, "fullscreen_on", lambda *a: 0)
    ctl._housekeeping(time.monotonic())
    assert ctl.visible is True and ctl.shown == [False, True]


def test_alert_kinds_can_be_sent_to_toasts(ctl):
    ctl.app.settings.update({"island": {"alerts": {"usb": False}}})
    assert ctl.offer("usb", "USB", "") is False
    assert ctl.offer("timer", "Done", "") is True
    assert ctl.offer(None, "Something else", "") is False


def test_events_from_the_modules_reach_the_model(ctl):
    ctl.app.bridge.emit("media", PLAYING)
    ctl.app.bridge.emit("mod:timers", TEA)
    ctl.app.bridge.emit("media", {**PLAYING, "title": "Fix You"})
    ctl.model.tick(time.monotonic())
    assert ctl.model.activity["label"] == "Tea" and ctl.model.view()["alert"]["title"] == "Fix You"


def test_snooze_and_toggle(ctl):
    ctl.page_event("choose", {"item": "snooze"})
    assert ctl.wanted is False
    ctl.toggle()
    assert ctl.wanted is True
    ctl.toggle()
    assert ctl.wanted is False and ctl.app.settings.get("island.enabled") is False


def test_unknown_page_events_are_refused(ctl):
    with pytest.raises(ValueError):
        ctl.page_event("choose", {"item": "format_disk"})
    with pytest.raises(ValueError):
        ctl.page_event("exec", {})


def test_unplugged_monitor_falls_back_to_the_main_one(ctl, monkeypatch):
    one = {"id": "A", "primary": True, "rect": (0, 0, 1920, 1080), "work": (0, 0, 1920, 1040)}
    two = {"id": "B", "primary": False, "rect": (1920, 0, 3840, 1080), "work": (1920, 0, 3840, 1040)}
    ctl.app.settings.update({"island": {"monitor": "B"}})
    monkeypatch.setattr(winutil, "list_monitors", lambda: [one, two])
    assert ctl.monitor()["id"] == "B"
    monkeypatch.setattr(winutil, "list_monitors", lambda: [one])
    assert ctl.monitor()["id"] == "A"
    assert ctl._limit(5000, one, 1.25) == 1920 / 1.25 / 2 - island.WINDOW[0] / 2


def test_silent_page_is_restarted(ctl, monkeypatch):
    calls = []
    monkeypatch.setattr(ctl, "_restart", lambda why, recreate=False: calls.append(recreate))
    now = time.monotonic()
    ctl._last_pong = now - 40
    ctl._housekeeping(now)
    monkeypatch.setattr(winutil, "is_window", lambda h: False)
    ctl._housekeeping(now)
    assert calls == [False, True]                                     # reload first; no window = a new one


def test_loop_survives_a_crash(ctl, monkeypatch):
    runs = []

    def loop():
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("boom")
        ctl._stop.set()

    monkeypatch.setattr(ctl, "_loop", loop)
    monkeypatch.setattr(ctl._stop, "wait", lambda t: None)
    ctl._run()
    assert len(runs) == 2


# ------------------------------------------------------------------- notifications
def test_notifier_uses_the_island_or_a_toast(monkeypatch):
    toasts, offered, answer = [], [], [True]
    n = Notifier()
    monkeypatch.setattr(n, "_show", lambda *a: toasts.append(a[0]))
    monkeypatch.setattr(n, "chime", lambda repeat=1: None)
    n.island = lambda *a: offered.append(a) or answer[0]
    settle = lambda: time.sleep(0.05)
    n.toast("USB", "E:", kind="usb")
    settle()
    assert offered == [("usb", "USB", "E:", None, False)] and toasts == []
    answer[0] = False                                                 # the island is hidden
    n.toast("USB", "E:", kind="usb")
    n.toast("Charger", "50%", kind="battery", island_only=True)
    n.toast("Screenshot", "saved")                                    # no kind: always a toast
    settle()
    assert sorted(toasts) == ["Screenshot", "USB"]
    n.is_dnd = lambda: True
    offered.clear()
    n.toast("USB", "E:", kind="usb")
    assert offered == []                                              # do not disturb covers the island too


def test_a_broken_island_still_gives_a_toast(monkeypatch):
    toasts = []
    n = Notifier()
    monkeypatch.setattr(n, "_show", lambda *a: toasts.append(a[0]))
    n.island = lambda *a: 1 / 0
    n.toast("Alarm", "07:30", kind="timer", sound=False)
    time.sleep(0.05)
    assert toasts == ["Alarm"]


# ---------------------------------------------------------------------- fullscreen
class FakeUser32:
    """windows = {hwnd: (rect, zoomed, has_title_bar, class name)}"""

    def __init__(self, windows, iconic=()):
        self.w, self.iconic = windows, iconic

    IsWindowVisible = lambda self, h: h.value in self.w
    IsIconic = lambda self, h: h.value in self.iconic
    IsZoomed = lambda self, h: self.w[h.value][1]
    GetWindowLongW = lambda self, h, i: winutil.WS_CAPTION if self.w[h.value][2] else 0

    def GetClassNameW(self, h, buf, n):
        buf.value = self.w[h.value][3]


def test_fullscreen_rules(monkeypatch):
    mon, second = (0, 0, 1920, 1080), (1920, 0, 3840, 1080)
    windows = {1: (mon, False, False, "Chrome"), 2: (mon, True, True, "Notepad"), 3: (mon, False, False, "WorkerW"),
               4: ((100, 100, 900, 700), False, True, "Notepad"), 5: ((2000, 100, 2900, 700), False, True, "Notepad")}
    fake = FakeUser32(windows)
    monkeypatch.setattr(winutil, "user32", fake)
    monkeypatch.setattr(winutil, "get_rect", lambda h: windows[h][0])
    front = lambda h: monkeypatch.setattr(winutil, "foreground_hwnd", lambda: h)
    front(1)
    assert winutil.fullscreen_on(mon, 0, 99) == 1                     # fullscreen video
    assert winutil.fullscreen_on(second, 0, 99) == 0                  # ...on the other monitor
    front(2)
    assert winutil.fullscreen_on(mon, 0, 99) == 0                     # just maximised
    front(3)
    assert winutil.fullscreen_on(mon, 0, 99) == 0                     # the desktop itself
    front(4)
    assert winutil.fullscreen_on(mon, 1, 99) == 0                     # switched to a normal window
    front(5)
    assert winutil.fullscreen_on(mon, 1, 99) == 1                     # working on monitor 2, video still on 1
    fake.iconic = (1,)
    assert winutil.fullscreen_on(mon, 1, 99) == 0                     # the video was minimised


def test_overlay_styles():
    on = winutil._overlay_style(winutil.WS_EX_APPWINDOW, click_through=True)
    assert on & winutil.WS_EX_TRANSPARENT and on & winutil.WS_EX_LAYERED and on & winutil.WS_EX_TOOLWINDOW
    assert on & winutil.WS_EX_NOACTIVATE and not on & winutil.WS_EX_APPWINDOW
    assert not winutil._overlay_style(on, click_through=False) & winutil.WS_EX_TRANSPARENT
