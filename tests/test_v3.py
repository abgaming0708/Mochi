"""v3: battery alerts, clipboard privacy/history, downloads sorter, launcher index, screenshots, sysmon."""

import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from backend import downloads as dl
from backend.battery import BatteryAlerts, BatteryModule
from backend.clipboard import MAX_ITEMS, ClipboardModule
from backend.launcher import LauncherModule, scan_shortcuts
from backend.modules import ModuleDisabled
from backend.screenshot import crop_box, unique_path
from backend.sysmon import Gpu, SystemMonitorModule, top_processes
from tests.conftest import wait_for


# -------------------------------------------------------------------- battery
def test_battery_alerts_fire_once_with_hysteresis():
    a = BatteryAlerts()
    assert a.check(25, False, 20, 90) is None
    assert a.check(20, False, 20, 90) == "low"
    assert a.check(19, False, 20, 90) is None          # not again
    assert a.check(30, True, 20, 90) is None           # plugged in: re-armed
    assert a.check(18, False, 20, 90) == "low"         # unplugged & low again: alerts again
    assert a.check(90, True, 20, 90) == "high"
    assert a.check(95, True, 20, 90) is None
    assert a.check(80, False, 20, 90) is None
    assert a.check(91, True, 20, 90) == "high"


def test_battery_module_desktop_without_battery(fake_app):
    m = BatteryModule(fake_app, read=lambda: None)
    assert m.sample() is None
    m2 = BatteryModule(fake_app, read=lambda: SimpleNamespace(percent=15, power_plugged=False, secsleft=1800))
    assert m2.sample()["percent"] == 15 and fake_app.notifier.toasts[0][0].startswith("🔋")
    with pytest.raises(ValueError):
        m2.set_thresholds(1, 99)


# ------------------------------------------------------------------ clipboard
class FakeClip:
    def __init__(self):
        self.seq, self.text, self.image, self.private = 1, None, None, False
        self.set_calls = []

    def copy(self, text=None, image=None, private=False):
        self.seq += 1
        self.text, self.image, self.private = text, image, private

    def sequence(self): return self.seq
    def is_private(self): return self.private
    def has_text(self): return self.text is not None
    def has_image(self): return self.image is not None
    def get_text(self): return self.text

    def set_text(self, text, private=False):
        self.set_calls.append(text)
        self.copy(text=text)
        return self.seq

    def set_image(self, img):
        self.copy(image=img)
        return self.seq


def _clip(fake_app, clip):
    m = ClipboardModule(fake_app, clip=clip, grab_image=lambda: clip.image)
    fake_app.modules.register(m)
    m.start()
    return m


def test_clipboard_records_text_and_images(fake_app):
    clip = FakeClip()
    m = _clip(fake_app, clip)
    clip.copy(text="hello world")
    assert wait_for(lambda: len(m.snapshot()["items"]) == 1)
    clip.copy(image=Image.new("RGB", (40, 30), (255, 0, 0)))
    assert wait_for(lambda: len(m.snapshot()["items"]) == 2)
    top = m.snapshot()["items"][0]
    assert top["kind"] == "image" and top["thumb"].startswith("data:image/jpeg")
    clip.copy(text="hello world")                           # duplicate -> moves to top, no new row
    assert wait_for(lambda: m.snapshot()["items"][0]["text"] == "hello world")
    assert len(m.snapshot()["items"]) == 2


def test_clipboard_never_stores_private_content(fake_app):
    clip = FakeClip()
    m = _clip(fake_app, clip)
    clip.copy(text="hunter2-password", private=True)        # password manager copy
    time.sleep(0.8)
    assert m.snapshot()["items"] == []
    m.set_paused(True)
    clip.copy(text="while paused")
    time.sleep(0.8)
    assert m.snapshot()["items"] == []


def test_clipboard_pin_prune_clear(fake_app):
    clip = FakeClip()
    m = _clip(fake_app, clip)
    m.stop()   # drive capture_current by hand
    for i in range(MAX_ITEMS + 5):
        clip.copy(text=f"item {i}")
        m.capture_current()
    items = m.snapshot() if m.running else None
    rows = fake_app.db.query("SELECT * FROM clip_items")
    assert len(rows) == MAX_ITEMS
    keep = rows[0]["id"]
    m.pin(keep, True)
    assert m.clear() == MAX_ITEMS - 1
    assert [r["id"] for r in fake_app.db.query("SELECT id FROM clip_items")] == [keep]


def test_clipboard_copy_back_is_not_recorded_twice(fake_app):
    clip = FakeClip()
    m = _clip(fake_app, clip)
    clip.copy(text="abc")
    assert wait_for(lambda: len(m.snapshot()["items"]) == 1)
    m.copy_item(m.snapshot()["items"][0]["id"])
    time.sleep(0.8)
    assert len(fake_app.db.query("SELECT * FROM clip_items")) == 1 and clip.set_calls == ["abc"]


# ------------------------------------------------------------------ downloads
def test_category_and_unique_names(tmp_path):
    assert dl.category_for("photo.JPG") == "Images"
    assert dl.category_for("setup.exe") == "Installers"
    assert dl.category_for("weird.xyz") == "Other"
    (tmp_path / "a.pdf").write_text("x")
    assert dl.unique_destination(tmp_path, "a.pdf").name == "a (1).pdf"
    assert dl.unique_destination(tmp_path, "b.pdf").name == "b.pdf"


def test_partial_downloads_are_detected(tmp_path):
    (tmp_path / "movie.mp4.crdownload").write_text("x")
    assert dl.is_partial(tmp_path / "movie.mp4")
    assert dl.is_partial(tmp_path / "file.part")
    assert not dl.is_partial(tmp_path / "done.pdf")


def test_downloads_sorter_moves_finished_files_and_undo(fake_app, tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    (folder / "Images").mkdir()
    (folder / "Images" / "cat.png").write_bytes(b"old")          # existing file with the same name
    m = dl.DownloadsModule(fake_app, folder=folder, stable_seconds=0.3)
    fake_app.modules.register(m)
    m.start()
    (folder / "song.mp3.crdownload").write_bytes(b"x" * 10)       # still downloading: must stay
    (folder / "cat.png").write_bytes(b"new")
    assert wait_for(lambda: (folder / "Images" / "cat (1).png").exists(), timeout=6)
    assert (folder / "Images" / "cat.png").read_bytes() == b"old"   # never overwritten
    time.sleep(1)
    assert (folder / "song.mp3.crdownload").exists()
    (folder / "song.mp3.crdownload").rename(folder / "song.mp3")    # browser finished
    assert wait_for(lambda: (folder / "Music" / "song.mp3").exists(), timeout=6)
    assert m.undo()["restored"] == "song.mp3"
    assert (folder / "song.mp3").exists()
    m.stop()


def test_downloads_preview_works_while_off(fake_app, tmp_path):
    folder = tmp_path / "D"
    folder.mkdir()
    (folder / "notes.docx").write_text("x")
    m = dl.DownloadsModule(fake_app, folder=folder)
    fake_app.modules.register(m)
    assert fake_app.modules.call("downloads", "preview") == [{"name": "notes.docx", "category": "Documents"}]
    with pytest.raises(ModuleDisabled):
        fake_app.modules.call("downloads", "sort_now")
    assert (folder / "notes.docx").exists()


# ------------------------------------------------------------------- launcher
def test_launcher_scans_and_opens_only_by_id(fake_app, tmp_path, monkeypatch):
    sm = tmp_path / "Start Menu"
    (sm / "Tools").mkdir(parents=True)
    (sm / "Chrome.lnk").write_text("x")
    (sm / "Tools" / "Uninstall Foo.lnk").write_text("x")
    (sm / "readme.txt").write_text("x")
    entries = scan_shortcuts([sm])
    assert [e["name"] for e in entries] == ["Chrome"]

    m = LauncherModule(fake_app)
    m.entries = [{"id": 0, "name": "Chrome", "kind": "app", "target": str(sm / "Chrome.lnk")}]
    opened = []
    monkeypatch.setattr("backend.launcher.os.startfile", lambda p: opened.append(p), raising=False)
    m.open(0)
    assert opened == [str(sm / "Chrome.lnk")]
    with pytest.raises(ValueError):
        m.open(99)
    assert "target" not in m.snapshot()["entries"][0]       # paths never go to the page


# ----------------------------------------------------------------- screenshot
def test_crop_box_clamps_and_rejects_tiny():
    assert crop_box({"x": -10, "y": 5, "w": 50, "h": 40}, (100, 100)) == (0, 5, 40, 45)
    assert crop_box({"x": 90, "y": 90, "w": 50, "h": 50}, (100, 100)) == (90, 90, 100, 100)
    assert crop_box({"x": 10, "y": 10, "w": 2, "h": 2}, (100, 100)) is None


def test_unique_screenshot_names(tmp_path):
    (tmp_path / "Shot.png").write_text("x")
    assert unique_path(tmp_path, "Shot", ".png").name == "Shot (1).png"


# --------------------------------------------------------------------- sysmon
def test_top_processes_and_cache_cleanup():
    cache = {999999: object()}      # a "process" that no longer exists
    top = top_processes(cache)
    assert len(top["cpu"]) <= 5 and len(top["mem"]) <= 5 and top["mem"][0]["mem"] > 0
    assert 999999 not in cache


def test_gpu_missing_is_graceful(monkeypatch):
    import builtins
    real_import = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError("no nvml"))
                        if n == "pynvml" else real_import(n, *a, **k))
    g = Gpu()
    assert g.available is False and g.read() is None


def test_sysmon_samples_only_while_watched(fake_app, monkeypatch):
    from backend import sysmon
    monkeypatch.setattr(sysmon, "LEASE", 0.6)
    monkeypatch.setattr(sysmon, "INTERVAL", 0.1)
    monkeypatch.setattr(sysmon, "read_cpu_temp", lambda: None)
    m = SystemMonitorModule(fake_app)
    fake_app.modules.register(m)
    m.start()
    assert not m._sampling
    m.watch()
    assert wait_for(lambda: "cpu" in m.latest)
    assert wait_for(lambda: not m._sampling, timeout=3)      # lease expired -> thread stopped
    assert m.snapshot()["cpu_temp_available"] is False
