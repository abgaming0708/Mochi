"""v2: database, module manager, timers, alarms, sleep timer, pomodoro, focus blocking, student mode, stats."""

import sqlite3
import time
from datetime import date, datetime, timedelta

import pytest

from backend import hosts_helper
from backend.db import MIGRATIONS, Database
from backend.focus import FocusModule
from backend.modules import FeatureModule, ModuleDisabled
from backend.notify import build_toast_xml
from backend.pomodoro import PomodoroModule, stats, streak
from backend.student import StudentModule, due_reminders, next_class, urgency
from backend.timers import TimersModule, alarm_due, next_alarm_time, parse_days
from tests.conftest import wait_for


# ------------------------------------------------------------------ database
def test_db_migrates_and_reopens(tmp_path):
    db = Database(tmp_path / "m.db")
    assert db.version == len(MIGRATIONS)
    db.kv_set("x", {"a": 1})
    db.close()
    db2 = Database(tmp_path / "m.db")
    assert db2.kv_get("x") == {"a": 1} and db2.version == len(MIGRATIONS)
    db2.close()


def test_db_corruption_is_backed_up(tmp_path):
    f = tmp_path / "m.db"
    f.write_bytes(b"this is definitely not sqlite" * 100)
    db = Database(f)
    assert db.version == len(MIGRATIONS)
    assert list(tmp_path.glob("mochi.corrupt-*.db"))
    db.close()


def test_db_failed_migration_rolls_back_and_keeps_data(tmp_path, monkeypatch):
    from backend import db as dbmod
    f = tmp_path / "m.db"
    db = Database(f)
    db.kv_set("precious", "data")
    db.close()
    monkeypatch.setattr(dbmod, "MIGRATIONS", MIGRATIONS + ["CREATE TABLE ok_table(x); THIS IS NOT SQL"])
    with pytest.raises(sqlite3.DatabaseError):
        dbmod.Database(f)
    assert not list(tmp_path.glob("mochi.corrupt-*"))         # a buggy migration is NOT "corruption"
    monkeypatch.setattr(dbmod, "MIGRATIONS", MIGRATIONS)
    db = Database(f)
    assert db.version == len(MIGRATIONS) and db.kv_get("precious") == "data"
    assert not db.query("SELECT name FROM sqlite_master WHERE name='ok_table'")   # rolled back
    db.close()


# ------------------------------------------------------------ module manager
class Hello(FeatureModule):
    name, title = "hello", "Hello"
    started = stopped = 0

    def on_start(self):
        Hello.started += 1

    def on_stop(self):
        Hello.stopped += 1

    @property
    def actions(self):
        return {"wave": lambda who="you": f"hi {who}"}


def test_module_manager_whitelist_and_toggle(fake_app):
    fake_app.modules.register(Hello(fake_app))
    fake_app.modules.start_enabled()
    assert fake_app.modules.call("hello", "wave", {"who": "Mochi"}) == "hi Mochi"
    with pytest.raises(PermissionError):
        fake_app.modules.call("hello", "__init__", {})
    with pytest.raises(PermissionError):
        fake_app.modules.call("hello", "on_stop", {})
    fake_app.modules.set_enabled("hello", False)
    assert Hello.stopped == 1 and fake_app.settings.get("modules.hello") is False
    with pytest.raises(ModuleDisabled):
        fake_app.modules.call("hello", "wave")
    assert fake_app.emitted("mod:hello") == {"enabled": False}


def test_toast_xml_is_escaped():
    xml = build_toast_xml('<b>"hi"</b> & co', "a < b")
    assert "<b>" not in xml and "&lt;b&gt;" in xml and "&amp; co" in xml


# -------------------------------------------------------------------- timers
def _timers(fake_app):
    m = TimersModule(fake_app)
    fake_app.modules.register(m)
    m.start()
    return m


def test_timer_fires_and_is_persisted(fake_app):
    m = _timers(fake_app)
    m.start_timer(1, "tea")
    m.start_timer(60, "long")
    assert len(m.snapshot()["timers"]) == 2
    assert wait_for(lambda: fake_app.notifier.toasts, timeout=4)
    assert "tea" in fake_app.notifier.toasts[0][1]
    assert [t["label"] for t in m.snapshot()["timers"]] == ["long"]  # still saved in the DB


def test_timer_pause_resume_cancel_and_validation(fake_app):
    m = _timers(fake_app)
    tid = m.start_timer(100)["id"]
    m.pause_timer(tid)
    t = m.snapshot()["timers"][0]
    assert t["state"] == "paused" and 99 <= t["remaining"] <= 100
    m.resume_timer(tid)
    assert m.snapshot()["timers"][0]["state"] == "running"
    m.cancel_timer(tid)
    assert m.snapshot()["timers"] == []
    with pytest.raises(ValueError):
        m.start_timer(0)
    with pytest.raises(ValueError):
        m.start_timer(10 ** 7)


def test_stopwatch_laps(fake_app):
    m = _timers(fake_app)
    m.sw_start()
    time.sleep(0.05)
    m.sw_lap()
    m.sw_pause()
    sw = m.snapshot()["stopwatch"]
    assert not sw["running"] and sw["elapsed"] >= 0.05 and len(sw["laps"]) == 1
    m.sw_reset()
    assert m.snapshot()["stopwatch"]["laps"] == []


def test_alarm_logic():
    a = {"hour": 7, "minute": 30, "days": "0,2,4"}
    monday = datetime(2026, 12, 21, 8, 0)
    assert alarm_due(a, monday) == datetime(2026, 12, 21, 7, 30)
    assert alarm_due(a, monday.replace(hour=7)) is None          # not yet
    assert alarm_due(a, monday + timedelta(days=1)) is None      # Tuesday isn't a repeat day
    assert next_alarm_time(a, monday) == datetime(2026, 12, 23, 7, 30)
    assert parse_days("4,0,0") == [0, 4]
    with pytest.raises(ValueError):
        parse_days([7])


def test_alarm_rings_once_with_music(fake_app):
    m = _timers(fake_app)
    now = datetime.now()
    fake_app.media.state.update(status="paused", app_id="Spotify.exe")
    m.add_alarm(now.hour, now.minute, "wake up", action="music")
    assert wait_for(lambda: fake_app.notifier.toasts)
    assert fake_app.actions == ["play_pause"]  # resumed the music instead of beeping
    m.kick()
    time.sleep(0.2)
    assert len(fake_app.notifier.toasts) == 1  # one-off alarm: rang once, then disabled
    assert m.snapshot()["alarms"][0]["enabled"] is False


def test_sleep_timer_fades_pauses_and_restores(fake_app, monkeypatch):
    from backend import timers as tmod
    monkeypatch.setattr(tmod, "SLEEP_FADE", 1.0)
    m = _timers(fake_app)
    fake_app.media.state.update(status="playing", app_id="Spotify.exe")
    fake_app.volume.levels["Spotify.exe"] = 0.8
    m.db.kv_set("sleep", {"ends_at": time.time() + 1.2, "mode": "time", "fade": None})
    m.kick()
    assert wait_for(lambda: 0 < fake_app.volume.levels["Spotify.exe"] < 0.8, timeout=3)  # fading
    assert wait_for(lambda: "play_pause" in fake_app.actions, timeout=4)                 # paused
    assert wait_for(lambda: fake_app.volume.levels["Spotify.exe"] == 0.8, timeout=4)     # restored
    assert m.snapshot()["sleep"] is None


def test_sleep_end_of_song_needs_music(fake_app):
    m = _timers(fake_app)
    with pytest.raises(ValueError):
        m.start_sleep(end_of_song=True)
    fake_app.media.state.update(status="playing", duration=200, position=150, sampled_at=time.time() * 1000)
    assert 45 <= m.start_sleep(end_of_song=True)["seconds"] <= 51


# ------------------------------------------------------------------ pomodoro
def test_pomodoro_cycle_dims_and_restores(fake_app):
    m = PomodoroModule(fake_app)
    fake_app.modules.register(m)
    m.start()
    fake_app.settings.update({"pomodoro": {"focus": 1, "short": 1, "long": 2, "every": 2}})
    fake_app.media.state.update(status="playing", app_id="Spotify.exe")
    fake_app.volume.levels["Spotify.exe"] = 1.0
    m.start_run()
    assert m.snapshot()["phase"] == "focus"
    st = m._state()
    st["ends_at"], st["phase_started"] = time.time() - 0.1, time.time() - 61   # pretend focus finished
    m._save(st)
    assert wait_for(lambda: m.snapshot()["phase"] == "short")
    assert fake_app.volume.levels["Spotify.exe"] == pytest.approx(0.3)            # break: music at 30%
    assert m.db.one("SELECT COUNT(*) n FROM focus_log")["n"] == 1
    m.skip()                                                                       # back to focus
    assert m.snapshot()["phase"] == "focus" and fake_app.volume.levels["Spotify.exe"] == 1.0
    m.stop_run()
    assert m.snapshot()["phase"] == "idle"


def test_pomodoro_config_validation(fake_app):
    m = PomodoroModule(fake_app)
    with pytest.raises(ValueError):
        m.set_config(focus=0)
    assert m.set_config(focus=50, every=99)["every"] == 12


def test_stats_heatmap_and_streak():
    today = date(2026, 12, 21)
    def at(d, h=10):
        return datetime(d.year, d.month, d.day, h).timestamp()
    rows = [{"started": at(today), "minutes": 25}, {"started": at(today - timedelta(days=1)), "minutes": 50},
            {"started": at(today - timedelta(days=2)), "minutes": 25}, {"started": at(today - timedelta(days=4)), "minutes": 25}]
    s = stats(rows, today)
    assert s["streak"] == 3 and s["today_minutes"] == 25
    assert s["week_minutes"] == 25   # 2026-12-21 is a Monday
    assert len(s["days"]) == 140
    assert streak({(today - timedelta(days=1)).isoformat(): 30}, today) == 1  # today empty still counts yesterday


# ------------------------------------------------------------- focus blocking
@pytest.mark.parametrize("raw,clean", [("YouTube.com", "youtube.com"), ("https://www.x.com/home", "x.com"),
                                       ("sub.example.co.uk", "sub.example.co.uk")])
def test_domain_normalize(raw, clean):
    assert hosts_helper.normalize_domain(raw) == clean


@pytest.mark.parametrize("bad", ["", "localhost", "1.2.3.4 evil.com", "evil.com\n127.0.0.1 bank.com",
                                 "a b.com", "../hosts", "-bad.com", "x"])
def test_domain_rejects_injection(bad):
    with pytest.raises(ValueError):
        hosts_helper.normalize_domain(bad)


def test_hosts_apply_and_clear_keep_user_lines(tmp_path):
    h = tmp_path / "hosts"
    original = b"# my hosts\r\n127.0.0.1 mydev.test\r\n"
    h.write_bytes(original)
    hosts_helper.apply(["youtube.com", "x.com"], h)
    text = h.read_bytes().decode()
    assert "0.0.0.0 www.youtube.com" in text and "127.0.0.1 mydev.test" in text
    assert (tmp_path / "hosts.mochi-backup").read_bytes() == original
    hosts_helper.apply(["tiktok.com"], h)                  # re-apply replaces, never duplicates
    assert h.read_bytes().decode().count(hosts_helper.BEGIN) == 1
    assert hosts_helper.clear(h) is True
    assert h.read_bytes() == original                      # byte-for-byte the user's file again
    assert hosts_helper.clear(h) is False


def test_helper_main_refuses_bad_args(monkeypatch):
    monkeypatch.setattr(hosts_helper, "is_admin", lambda: True)
    monkeypatch.setattr(hosts_helper, "apply", lambda d: pytest.fail("must not write"))
    assert hosts_helper.main(["--hosts-helper", "apply", "evil.com\n1.1.1.1 bank.com"]) == hosts_helper.EXIT_BAD_ARGS
    assert hosts_helper.main(["--hosts-helper", "delete", "C:/Windows"]) == hosts_helper.EXIT_BAD_ARGS
    assert hosts_helper.main(["--hosts-helper"]) == hosts_helper.EXIT_BAD_ARGS


class FakeHosts:
    def __init__(self, result="ok"):
        self.text, self.result, self.calls = "", result, []

    def run(self, op, domains=None):
        self.calls.append(op)
        if self.result == "ok":
            self.text = hosts_helper.build_block(domains) if op == "apply" else ""
        return self.result

    def read(self):
        return self.text


def _focus(fake_app, hosts):
    m = FocusModule(fake_app, run_elevated=hosts.run, read_hosts=hosts.read)
    fake_app.modules.register(m)
    m.start()
    return m


def test_focus_session_blocks_and_unblocks(fake_app):
    hosts = FakeHosts()
    m = _focus(fake_app, hosts)
    m.start_session(30)
    assert wait_for(lambda: m.session() and m.session()["blocking"])
    m.stop_session()
    assert wait_for(lambda: hosts.calls == ["apply", "clear"] and hosts.text == "")
    assert m.db.one("SELECT COUNT(*) n FROM focus_log")["n"] == 0   # < 1 minute isn't logged


def test_focus_uac_declined_still_runs(fake_app):
    hosts = FakeHosts(result="declined")
    m = _focus(fake_app, hosts)
    m.start_session(30)
    assert wait_for(lambda: "declined" in m.message)
    assert m.session() and m.session()["blocking"] is False


def test_leftover_block_removed_on_start(fake_app):
    hosts = FakeHosts()
    hosts.text = hosts_helper.build_block(["youtube.com"])   # crash left this behind
    _focus(fake_app, hosts)
    assert wait_for(lambda: hosts.calls == ["clear"] and hosts.text == "")


def test_expired_session_cleaned_on_start(fake_app):
    hosts = FakeHosts()
    hosts.text = hosts_helper.build_block(["youtube.com"])
    fake_app.db.kv_set("focus_session", {"started": time.time() - 7200, "ends_at": time.time() - 3600,
                                         "source": "manual", "blocking": True})
    m = _focus(fake_app, hosts)
    assert wait_for(lambda: m.session() is None and hosts.text == "")
    assert fake_app.db.one("SELECT COUNT(*) n FROM focus_log")["n"] == 1


# -------------------------------------------------------------------- student
def test_next_class_and_reminders():
    classes = [{"id": 1, "subject": "Physics", "room": "B2", "day": 0, "start": "10:00", "end": "11:00"},
               {"id": 2, "subject": "Maths", "room": "", "day": 2, "start": "09:00", "end": "10:00"}]
    monday_950 = datetime(2026, 12, 21, 9, 50)
    nc = next_class(classes, monday_950)
    assert nc["subject"] == "Physics" and not nc["ongoing"]
    assert next_class(classes, monday_950.replace(hour=10, minute=30))["ongoing"]
    assert next_class(classes, monday_950.replace(hour=12))["subject"] == "Maths"
    due, _ = due_reminders(classes, [], monday_950)
    assert [k for k, *_ in due] == ["class:1:2026-12-21"]
    dl = [{"id": 5, "title": "Lab report", "subject": "Physics", "kind": "assignment", "done": 0,
           "due": datetime(2026, 12, 22, 9, 0).timestamp()}]
    due, _ = due_reminders([], dl, datetime(2026, 12, 21, 9, 30))
    assert [k for k, *_ in due] == ["dl:5:1d"]
    due, _ = due_reminders([], dl, datetime(2026, 12, 22, 7, 30))
    assert {k for k, *_ in due} == {"dl:5:1d", "dl:5:2h"}


def test_student_module_crud_and_reminders_once(fake_app):
    m = StudentModule(fake_app)
    fake_app.modules.register(m)
    m.start()
    with pytest.raises(ValueError):
        m.add_class("Physics", 0, "10:00", "09:00")
    with pytest.raises(ValueError):
        m.add_class("", 0, "10:00", "11:00")
    m.add_class("Physics", 0, "10:00", "11:00", "B2")
    soon = (time.time() + 3600) * 1000
    m.add_deadline("Viva prep", soon, "Chem", kind="viva", priority=1)
    snap = m.snapshot()
    assert len(snap["classes"]) == 1 and snap["deadlines"][0]["urgency"] == "urgent"
    assert wait_for(lambda: len(fake_app.notifier.toasts) == 2)   # 1-day and 2-hour reminders, both due now
    m._wake.set()
    time.sleep(0.3)
    assert len(fake_app.notifier.toasts) == 2                     # never twice


def test_urgency_levels():
    now = 1_000_000
    assert urgency(now - 1, now) == "overdue"
    assert urgency(now + 3600, now) == "urgent"
    assert urgency(now + 2 * 86400, now) == "soon"
    assert urgency(now + 9 * 86400, now) == "later"
