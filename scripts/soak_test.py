"""
soak_test.py - leave Mochi running for a while with EVERY module on, and check
that CPU stays low and memory stays flat.

    python scripts/soak_test.py              # 30 minutes (3 phases x 10 min)
    python scripts/soak_test.py --minutes 9  # quicker (3 x 3 min)

Phases:
  1. main window visible on Home (clock + spinning mini disc), music "playing"
  2. only the island visible
  3. everything hidden (tray only) - this is the "idle" number
A fake song changes every 45 s (new album art each time). Uses a temporary
profile; the Downloads sorter watches a temporary folder (your real Downloads
folder is never touched) and nothing is written to the registry.
"""

from __future__ import annotations

import argparse
import io
import os
import random
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["MOCHI_HOME"] = tempfile.mkdtemp(prefix="mochi-soak-")

import psutil  # noqa: E402
from PIL import Image  # noqa: E402

from backend import app as app_module  # noqa: E402
from backend import paths, startup  # noqa: E402
from backend.logger import setup_logging  # noqa: E402
from backend.media import MediaService  # noqa: E402
from backend.volume import VolumeService  # noqa: E402
from tests.conftest import FakeManager, FakeSession, make_factory  # noqa: E402

SONGS = [("Blinding Lights", "The Weeknd"), ("Shape of You", "Ed Sheeran"), ("Levitating", "Dua Lipa"),
         ("Yellow", "Coldplay"), ("Perfect", "Ed Sheeran"), ("Believer", "Imagine Dragons")]


def tree() -> list[psutil.Process]:
    me = psutil.Process()
    return [me] + me.children(recursive=True)


def measure(seconds: float) -> tuple[float, float]:
    """(CPU % of the whole machine used by Mochi + WebView2 over `seconds`, unique memory MB)."""
    procs = tree()
    for p in procs:
        try:
            p.cpu_percent(None)
        except psutil.Error:
            pass
    time.sleep(seconds)
    cpu = mem = 0.0
    for p in procs:
        try:
            cpu += p.cpu_percent(None)
            mem += p.memory_full_info().uss
        except psutil.Error:
            pass
    return cpu / (psutil.cpu_count() or 1), mem / 2**20


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=30)
    args = ap.parse_args()
    phase_s = args.minutes * 60 / 3

    setup_logging(filename="soak.log")
    startup.ensure = lambda wanted: False
    downloads = Path(tempfile.mkdtemp(prefix="mochi-soak-dl-"))
    paths.downloads_dir = lambda: downloads

    app = app_module.MochiApp()
    app.settings.update({"modules": {"downloads": True}})   # every module ON
    session = FakeSession("Spotify.exe", *SONGS[0], thumbnail=object())

    async def thumbs(_ref):
        buf = io.BytesIO()
        Image.new("RGB", (300, 300), tuple(random.randint(0, 255) for _ in range(3))).save(buf, "JPEG")
        return buf.getvalue()

    def fake_media():
        app.volume = VolumeService(sessions_provider=lambda: [], use_com=False)
        app.media = MediaService(app._on_media_state, app._on_art, status=app.status,
                                 manager_factory=make_factory(FakeManager([session])), thumbnail_reader=thumbs)
        app.media.start()

    app._start_media = fake_media
    report: dict[str, list] = {"visible": [], "island": [], "hidden": []}
    result = {"code": 1}

    def songs():
        i = 0
        while not app._quitting:
            time.sleep(45)
            i += 1
            session.title, session.artist = SONGS[i % len(SONGS)]
            session.fire("media_properties_changed")

    def driver():
        try:
            while not {"main", "island"} <= app.bridge._ready:
                time.sleep(0.5)
            time.sleep(20)   # let startup work (indexing, first fetches) finish
            print(f"Modules running: {sum(m.running for m in app.modules.modules.values())}/{len(app.modules.modules)}")
            threading.Thread(target=songs, daemon=True).start()
            for phase in ("visible", "island", "hidden"):
                if phase == "island":
                    app.hide_main()
                elif phase == "hidden":
                    app.toggle_island()
                end = time.time() + phase_s
                while time.time() < end:
                    cpu, mem = measure(min(60, max(5, end - time.time())))
                    report[phase].append((cpu, mem))
                    print(f"  [{phase:7}] CPU {cpu:5.2f}%  memory {mem:7.1f} MB", flush=True)
            print("\n===== Soak test report =====")
            ok = True
            for phase, rows in report.items():
                cpus, mems = [r[0] for r in rows], [r[1] for r in rows]
                print(f"{phase:8}: avg CPU {statistics.mean(cpus):.2f}% (max {max(cpus):.2f}%), "
                      f"memory {mems[0]:.0f} -> {mems[-1]:.0f} MB")
            idle = statistics.mean(r[0] for r in report["hidden"])
            all_mem = [r[1] for rows in report.values() for r in rows]
            q = max(1, len(all_mem) // 4)
            drift = statistics.mean(all_mem[-q:]) - statistics.mean(all_mem[:q])
            print(f"idle CPU (hidden): {idle:.2f}%  (target < 1%)")
            print(f"memory drift     : {drift:+.1f} MB first vs last quarter (hidden windows use less)")
            ok = idle < 1.0
            errors = [l for l in (paths.logs_dir() / "soak.log").read_text(encoding="utf-8", errors="replace").splitlines()
                      if "[ERROR]" in l or "[CRITICAL]" in l]
            print(f"errors logged    : {len(errors)}")
            for e in errors[:5]:
                print("   ", e[:200])
            ok = ok and not errors
            print("RESULT           :", "PASS ✅" if ok else "FAIL ❌")
            result["code"] = 0 if ok else 1
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            app.quit()

    original = app._after_gui_started

    def after_start():
        original()
        threading.Thread(target=driver, name="soak-driver", daemon=True).start()

    app._after_gui_started = after_start
    app.run()
    return result["code"]


if __name__ == "__main__":
    sys.exit(main())
