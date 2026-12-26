"""Sleep/wake, watchdog policy, hotkeys, volume, bridge, startup, colours, safety."""

import io
import threading
from types import SimpleNamespace

import pytest
from PIL import Image

from backend import colors, startup
from backend.bridge import Bridge
from backend.hotkeys import HotkeyService, parse_combo
from backend.power import WakeWatcher, detected_wake
from backend.safety import ModuleStatus, guarded, start_thread
from backend.volume import VolumeService, process_names_for
from backend.watchdog import CrashTracker
from tests.conftest import wait_for


# ------------------------------------------------------------------ sleep/wake
def test_detected_wake():
    assert not detected_wake(100, 105, interval=5)
    assert not detected_wake(100, 120, interval=5)      # a little lag is fine
    assert detected_wake(100, 100 + 3600, interval=5)   # an hour asleep


def test_wake_watcher_refreshes_once_per_wake():
    t = {"now": 1000.0}
    woke = []
    w = WakeWatcher(woke.append, interval=5, clock=lambda: t["now"])
    last = t["now"]
    t["now"] += 5
    last = w.tick(last)
    assert woke == []
    t["now"] += 7200  # laptop slept for 2 hours
    last = w.tick(last)
    assert len(woke) == 1 and woke[0] == pytest.approx(7200)
    t["now"] += 5
    w.tick(last)
    assert len(woke) == 1


def test_wake_handler_error_is_contained():
    t = {"now": 0.0}

    def boom(_gap):
        raise RuntimeError("refresh failed")

    w = WakeWatcher(boom, interval=5, clock=lambda: t["now"])
    t["now"] = 10_000
    w.tick(0)  # must not raise


# -------------------------------------------------------------------- watchdog
def test_crash_tracker_backoff_and_give_up():
    t = {"now": 0.0}
    tr = CrashTracker(clock=lambda: t["now"])
    delays = []
    for _ in range(4):
        tr.record_crash()
        delays.append(tr.next_delay())
        t["now"] += 10
    assert delays == [1, 5, 30, 30]
    assert not tr.should_give_up()
    tr.record_crash()
    assert tr.should_give_up()  # 5 crashes within 2 minutes


def test_crash_tracker_forgets_old_crashes():
    t = {"now": 0.0}
    tr = CrashTracker(clock=lambda: t["now"])
    for _ in range(4):
        tr.record_crash()
        t["now"] += 40  # spread over > 2 minutes
    tr.record_crash()
    assert not tr.should_give_up()


# --------------------------------------------------------------------- hotkeys
def test_parse_combo():
    assert parse_combo("ctrl+alt+space") == (0x3, 0x20)
    assert parse_combo("ctrl+alt+m") == (0x3, ord("M"))
    assert parse_combo("ctrl+alt+right") == (0x3, 0x27)
    with pytest.raises(ValueError):
        parse_combo("ctrl+alt")


class FakeKeyboard:
    def __init__(self, fail=()):
        self.fail, self.added, self.removed = set(fail), {}, []

    def add_hotkey(self, combo, fn, suppress=False):
        if combo in self.fail:
            raise ValueError("cannot hook")
        self.added[combo] = fn
        return combo

    def remove_hotkey(self, handle):
        self.removed.append(handle)


def test_hotkey_conflict_is_a_warning_not_a_crash():
    kb = FakeKeyboard(fail={"ctrl+alt+left"})
    svc = HotkeyService(keyboard_module=kb, probe=lambda combo: combo == "ctrl+alt+m")
    hits = []
    warnings = svc.start(
        {"play_pause": "ctrl+alt+space", "toggle_island": "ctrl+alt+m", "previous": "ctrl+alt+left"},
        {"play_pause": lambda: hits.append("pp"), "toggle_island": lambda: None, "previous": lambda: None},
    )
    assert set(warnings) == {"toggle_island", "previous"}
    assert "already used" in warnings["toggle_island"]
    kb.added["ctrl+alt+space"]()
    assert hits == ["pp"]


def test_hotkey_action_errors_are_swallowed():
    kb = FakeKeyboard()
    svc = HotkeyService(keyboard_module=kb, probe=lambda c: False)

    def boom():
        raise RuntimeError("x")

    svc.start({"next": "ctrl+alt+right"}, {"next": boom})
    kb.added["ctrl+alt+right"]()  # must not raise
    svc.stop()
    assert kb.removed == ["ctrl+alt+right"]


# ---------------------------------------------------------------------- volume
def test_process_names_for():
    assert process_names_for("Spotify.exe") == {"spotify.exe"}
    assert process_names_for("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == {"spotify.exe"}
    assert process_names_for("Chrome") == {"chrome.exe"}
    assert process_names_for("vlc.exe") == {"vlc.exe"}
    assert process_names_for("") == set()


class FakeAudioSession:
    def __init__(self, name, vol=0.5, dead=False):
        self.vol, self.dead = vol, dead
        self.Process = SimpleNamespace(name=self._name(name))
        self.SimpleAudioVolume = SimpleNamespace(GetMasterVolume=lambda: self.vol, SetMasterVolume=self._set)

    def _name(self, name):
        def get():
            if self.dead:
                raise ProcessLookupError()
            return name
        return get

    def _set(self, v, _ctx):
        self.vol = v


def test_volume_sets_all_matching_sessions():
    sessions = [FakeAudioSession("chrome.exe"), FakeAudioSession("chrome.exe"), FakeAudioSession("Spotify.exe", 0.9),
                FakeAudioSession("gone.exe", dead=True)]
    v = VolumeService(sessions_provider=lambda: sessions, use_com=False)
    assert v.get("Spotify.exe") == 0.9
    assert v.set("Chrome", 1.7) is True             # clamped to 1.0
    assert [s.vol for s in sessions[:2]] == [1.0, 1.0]
    assert v.get("NoSuchApp") is None
    v.shutdown()


def test_volume_errors_return_safely():
    def boom():
        raise OSError("audio service restarting")

    v = VolumeService(sessions_provider=boom, use_com=False)
    assert v.get("Spotify.exe") is None and v.set("Spotify.exe", 0.5) is False
    v.shutdown()


# ---------------------------------------------------------------------- bridge
class FakeWindow:
    def __init__(self, fail=False):
        self.scripts, self.fail = [], fail

    def run_js(self, script):
        if self.fail:
            raise RuntimeError("webview gone")
        self.scripts.append(script)


def test_bridge_only_pushes_to_visible_ready_windows():
    b = Bridge()
    main, pill = FakeWindow(), FakeWindow()
    b.attach("main", main)
    b.attach("pill", pill)
    b.mark_ready("main")
    b.mark_ready("pill")
    b.set_active("pill", False)
    pill.scripts.clear()
    b.emit("media", {"title": "x"})
    assert len(main.scripts) == 1 and pill.scripts == []
    assert b.snapshot()["media"] == {"title": "x"}


def test_bridge_survives_dead_window():
    b = Bridge()
    b.attach("main", FakeWindow(fail=True))
    b.mark_ready("main")
    b.emit("media", {})  # must not raise


# --------------------------------------------------------------------- startup
def test_startup_command_never_uses_console_python(monkeypatch):
    cmd = startup.expected_command()
    assert "--startup" in cmd
    assert "python.exe" not in cmd.lower().replace("pythonw.exe", "")


def test_startup_ensure_repairs_and_removes(monkeypatch):
    reg = {"value": '"C:\\old\\place\\Mochi.exe" --startup'}
    monkeypatch.setattr(startup, "read_entry", lambda: reg["value"])
    monkeypatch.setattr(startup, "enable", lambda: reg.update(value=startup.expected_command()))
    monkeypatch.setattr(startup, "disable", lambda: reg.update(value=None))
    assert startup.ensure(True) is True               # stale path repaired
    assert reg["value"] == startup.expected_command()
    assert startup.ensure(True) is False              # already correct
    assert startup.ensure(False) is True and reg["value"] is None


# ---------------------------------------------------------------------- colors
def test_dominant_color_and_pastel():
    buf = io.BytesIO()
    img = Image.new("RGB", (50, 50), (20, 40, 200))
    img.save(buf, format="PNG")
    r, g, b = colors.dominant_color(buf.getvalue())
    assert b > r and b > g
    pr, pg, pb = colors.pastelize((20, 40, 200))
    assert min(pr, pg, pb) > 70  # lifted out of the dark range: soft, readable
    assert colors.dominant_color(b"not an image") == colors.DEFAULT_ACCENT
    assert colors.art_to_data_url(b"garbage") is None


# ---------------------------------------------------------------------- safety
def test_guarded_reports_errors():
    status = ModuleStatus()

    @guarded("weather", status, default="fallback")
    def broken():
        raise ValueError("nope")

    assert broken() == "fallback"
    assert status.snapshot()["weather"]["ok"] is False


def test_start_thread_crash_is_contained():
    status = ModuleStatus()
    done = threading.Event()

    def boom():
        done.set()
        raise RuntimeError("thread died")

    start_thread("worker", boom, status=status).join(2)
    assert done.is_set() and status.snapshot()["worker"]["ok"] is False


# ------------------------------------------------------------------ only one Mochi
def test_a_second_app_never_starts(monkeypatch):
    """The watchdog can disappear while the app lives on. A new start must show that one, because
    a second app means two islands on top of each other."""
    import mochi
    from backend import app, winutil

    started = []
    monkeypatch.setattr(app, "MochiApp", lambda **kw: started.append(kw) or SimpleNamespace(run=lambda: 0))
    monkeypatch.setattr(mochi, "__name__", "mochi")
    monkeypatch.setattr("backend.logger.setup_logging", lambda **kw: None)
    monkeypatch.setattr("backend.safety.install_global_hooks", lambda: None)

    running = winutil.SingleInstance(winutil.APP_MUTEX_NAME)      # the app whose watchdog is gone
    assert running.acquire()
    shown = []
    listener = winutil.ShowEventListener(lambda: shown.append(1))
    listener.start()
    try:
        assert mochi.main(["--child"]) == 0 and not started
        assert wait_for(lambda: shown)
    finally:
        listener.stop()
        running.release()
    assert mochi.main(["--child"]) == 0 and len(started) == 1     # it's gone: now it may start


def test_test_profiles_leave_the_real_mochi_alone(monkeypatch):
    from backend import winutil

    monkeypatch.setenv("MOCHI_HOME", "C:/somewhere/else")
    assert winutil.own_name("Local\\Mochi.App") != "Local\\Mochi.App"
    monkeypatch.delenv("MOCHI_HOME")
    assert winutil.own_name("Local\\Mochi.App") == "Local\\Mochi.App"
