"""What the installer asks of Mochi: close, clean up behind yourself, forget everything.
Uses the test profile's own locks and names, so a real Mochi on this PC is never touched."""

import os
import threading
from types import SimpleNamespace

import pytest

from backend import credstore, farewell, hosts_helper, paths, voice, winutil
from tests.conftest import wait_for


@pytest.fixture
def windows(monkeypatch):
    """The registry parts, faked: which of them were taken back?"""
    seen = SimpleNamespace(entry="mine", removed=[])
    monkeypatch.setattr(farewell.startup, "expected_command", lambda: "mine")
    monkeypatch.setattr(farewell.startup, "read_entry", lambda: seen.entry)
    monkeypatch.setattr(farewell.startup, "disable", lambda: seen.removed.append("startup"))
    monkeypatch.setattr(farewell.notify, "unregister_aumid", lambda: seen.removed.append("toasts"))
    return seen


# ---------------------------------------------------------------------- closing
def test_quit_asks_the_running_mochi_and_waits_for_it():
    app = winutil.SingleInstance(winutil.APP_MUTEX_NAME)
    assert app.acquire() and winutil.is_held(winutil.APP_MUTEX_NAME)
    listener = winutil.ShowEventListener(app.release, winutil.QUIT_EVENT_NAME)      # what app.py does with quit()
    listener.start()
    try:
        assert farewell.main(["Mochi.exe", "--quit"]) == farewell.OK
        assert not winutil.is_held(winutil.APP_MUTEX_NAME)
    finally:
        listener.stop()
        app.release()


def test_quit_without_a_running_mochi_is_quick_and_fine():
    assert farewell.quit_running(seconds=0.5)


def test_quit_says_so_when_mochi_does_not_answer(monkeypatch):
    monkeypatch.setattr(farewell, "_wait", lambda busy, seconds: not busy())
    app = winutil.SingleInstance()
    assert app.acquire()
    try:
        assert farewell.main(["Mochi.exe", "--quit"]) == farewell.STILL_RUNNING
    finally:
        app.release()


def test_only_mochi_exe_itself_is_ever_ended(monkeypatch):
    assert farewell._others() == []                     # from source, "the same program" would be any Python
    mine, other = SimpleNamespace(pid=1, info={"exe": r"C:\M\MOCHI.exe"}), SimpleNamespace(pid=2, info={"exe": r"C:\X\Mochi.exe"})
    me, hidden = SimpleNamespace(pid=os.getpid(), info={"exe": r"C:\M\Mochi.exe"}), SimpleNamespace(pid=3, info={"exe": None})
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(farewell.sys, "executable", r"C:\M\Mochi.exe")
    monkeypatch.setattr(farewell.psutil, "process_iter", lambda attrs: [mine, other, me, hidden])
    assert farewell._others() == [mine]


def test_the_flags_never_start_the_app(monkeypatch):
    import mochi

    asked = []
    monkeypatch.setattr(farewell, "main", lambda argv: asked.append(argv[0]) or 0)
    monkeypatch.setattr("backend.logger.setup_logging", lambda **kw: pytest.fail("the app was started"))
    for flag in sorted(farewell.FLAGS):
        assert mochi.main([flag]) == 0
    assert asked == sorted(farewell.FLAGS)


# ---------------------------------------------------------------------- uninstalling
BLOCKED = "127.0.0.1 localhost\r\n" + hosts_helper.build_block(["youtube.com"])


def test_uninstall_unblocks_sites_first(windows):
    asked = []
    assert farewell.take_back(lambda op: asked.append(op) or "ok", lambda: BLOCKED) == farewell.OK
    assert asked == ["clear"] and windows.removed == ["startup", "toasts"]


@pytest.mark.parametrize("answer", ["declined", "failed"])
def test_uninstall_stops_when_sites_stay_blocked(windows, answer):
    assert farewell.take_back(lambda op: answer, lambda: BLOCKED) == farewell.SITES_BLOCKED
    assert windows.removed == []                        # Mochi stays whole, so it can still unblock them


def test_uninstall_asks_for_nothing_when_nothing_is_blocked(windows):
    assert farewell.take_back(lambda op: pytest.fail("no admin question needed"), lambda: "127.0.0.1 localhost") == farewell.OK


def test_uninstall_leaves_another_copys_startup_entry(windows):
    windows.entry = r'"D:\Other\Mochi.exe" --startup'
    farewell.take_back(lambda op: "ok", lambda: "")
    assert windows.removed == ["toasts"]


# ---------------------------------------------------------------------- forgetting
def test_forget_me_removes_the_data_and_only_this_profiles_keys(monkeypatch):
    (paths.cache_dir() / "x.json").write_text("{}")
    paths.settings_file().write_text("{}")
    gone = []
    monkeypatch.setattr(credstore, "names", lambda: ["Mochi/Something-test"])
    monkeypatch.setattr(credstore, "delete", gone.append)
    folder = paths.data_dir()
    assert farewell.main(["Mochi.exe", "--forget-me"]) == farewell.OK
    assert gone == ["Mochi/Something-test"] and not folder.exists()


def test_saved_names_never_include_the_real_profile():
    credstore.save("Mochi/Farewell-test", "not a secret")
    try:
        found = credstore.names()
        assert "Mochi/Farewell-test" in found and all(n.endswith("-test") for n in found)
    finally:
        credstore.delete("Mochi/Farewell-test")
    assert "Mochi/Farewell-test" not in credstore.names()


# ---------------------------------------------------------------------- the speech model
def test_the_speech_model_beside_the_program_wins(monkeypatch, tmp_path):
    inside = paths.resource("speech-model")
    assert paths.speech_model() == inside               # from source
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(tmp_path / "Mochi.exe"))
    monkeypatch.setattr(paths.sys, "_MEIPASS", str(tmp_path / "_internal"), raising=False)
    assert paths.speech_model() == tmp_path / "_internal" / "speech-model"      # not downloaded: look inside the app
    (tmp_path / "speech-model").mkdir()
    (tmp_path / "speech-model" / "model.bin").write_bytes(b"x")
    assert paths.speech_model() == tmp_path / "speech-model" and voice.Transcriber().available


def test_without_the_model_mochi_says_how_to_get_it(monkeypatch):
    said = []
    me = SimpleNamespace(transcriber=SimpleNamespace(available=False), _answer=lambda text, cancel, speak: said.append(text))
    monkeypatch.setattr(voice.log, "exception", lambda *a: pytest.fail("it crashed"))
    try:
        voice.VoiceModule._session(me, False, threading.Event())
    except AttributeError:
        pass                                            # the clean-up at the end needs the real app
    assert "Mochi Setup" in said[0]
