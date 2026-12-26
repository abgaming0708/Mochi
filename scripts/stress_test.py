"""
stress_test.py - hammer Mochi and check it neither errors nor leaks memory.

    python scripts/stress_test.py              # REAL windows + FAKE media sessions (won't touch your music)
    python scripts/stress_test.py --live       # REAL windows + YOUR real media player (it will skip songs!)
    python scripts/stress_test.py -n 500       # more iterations (default 200)

Each iteration: play/pause, next track (new album art every time), previous,
toggle the island off and on, and expand/collapse it.

PASS = no ERROR lines logged, and memory stays roughly flat
(unique memory of the Python process + its WebView2 child processes, measured after a
50-iteration warm-up while WebView2 fills its caches).
Uses a temporary data folder and never touches the "Launch at startup" registry entry.
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["MOCHI_HOME"] = tempfile.mkdtemp(prefix="mochi-stress-")

import psutil  # noqa: E402
from PIL import Image  # noqa: E402

from backend import app as app_module  # noqa: E402
from backend import startup  # noqa: E402
from backend.logger import setup_logging  # noqa: E402
from backend.media import MediaService  # noqa: E402
from backend.safety import install_global_hooks  # noqa: E402
from backend.volume import VolumeService  # noqa: E402
from tests.conftest import FakeManager, FakeSession, make_factory  # noqa: E402

PY_GROWTH_LIMIT_MB = 30
TOTAL_GROWTH_LIMIT_MB = 60


class ErrorCounter(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.records: list[str] = []

    def emit(self, record):
        self.records.append(self.format(record))


def _uss(proc: psutil.Process) -> int:
    """Unique memory of a process (USS): what would be freed if it exited.
    Better than RSS for leak hunting because shared DLLs aren't counted twice."""
    try:
        return proc.memory_full_info().uss
    except psutil.Error:
        return proc.memory_info().rss


def rss_mb() -> tuple[float, float]:
    """(this python process, python + all WebView2 child processes) in MB."""
    me = psutil.Process()
    own = _uss(me)
    total = own
    for child in me.children(recursive=True):
        try:
            total += _uss(child)
        except psutil.Error:
            pass
    return own / 2**20, total / 2**20


def random_cover() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), tuple(random.randint(0, 255) for _ in range(3))).save(buf, format="JPEG")
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", "--iterations", type=int, default=200)
    ap.add_argument("--live", action="store_true", help="use your real media player")
    args = ap.parse_args()

    setup_logging(level=logging.INFO, filename="stress.log")
    install_global_hooks()
    counter = ErrorCounter()
    counter.setFormatter(logging.Formatter("%(name)s: %(message)s"))
    logging.getLogger("mochi").addHandler(counter)

    startup.ensure = lambda wanted: False  # never write the Run key during a test
    app = app_module.MochiApp(quiet=False)

    if not args.live:
        session = FakeSession("Spotify.exe", "Stress Song", thumbnail=object())

        async def thumbs(_ref):
            return random_cover()

        def fake_media():
            app.volume = VolumeService(sessions_provider=lambda: [], use_com=False)
            app.media = MediaService(app._on_media_state, app._on_art, status=app.status,
                                     manager_factory=make_factory(FakeManager([session])),
                                     thumbnail_reader=thumbs)
            app.media.start()

        app._start_media = fake_media

    result = {"code": 1}

    def driver():
        try:
            deadline = time.time() + 30
            while time.time() < deadline and not ({"main", "island"} <= app.bridge._ready):
                time.sleep(0.2)
            time.sleep(2)
            api = app.api
            print(f"Running {args.iterations} iterations ({'LIVE media' if args.live else 'fake media'})…")
            samples = []
            warmup = min(100, args.iterations // 4)   # WebView2 fills its caches during the first ~75 rounds
            for i in range(args.iterations):
                api.play_pause()
                api.next()
                if i % 3 == 0:
                    api.previous()
                api.toggle_island()        # off
                time.sleep(0.03)
                api.toggle_island()        # on
                api.island_event("click", {"target": "main"})  # expand
                api.island_event("click", {"target": "art"})   # closes it, opens the Music page
                time.sleep(0.03)
                if i % 25 == 0 or i == args.iterations - 1:
                    samples.append((i, *rss_mb()))
                    print(f"  iter {i:4d}: python {samples[-1][1]:6.1f} MB, total {samples[-1][2]:7.1f} MB, "
                          f"errors {len(counter.records)}")
            time.sleep(2)
            samples.append((args.iterations, *rss_mb()))
            # Memory swings up and down as the browser collects garbage, so compare AVERAGES:
            # the first quarter after warm-up vs. the last quarter. A leak shows as a clear rise.
            post = [s for s in samples if s[0] >= warmup] or samples
            q = max(1, len(post) // 4)
            avg = lambda rows, k: sum(r[k] for r in rows) / len(rows)
            py_growth = avg(post[-q:], 1) - avg(post[:q], 1)
            total_growth = avg(post[-q:], 2) - avg(post[:q], 2)

            print("\n===== Stress test report =====")
            print(f"iterations        : {args.iterations}")
            print(f"media refreshes   : {app.media.refresh_count if app.media else 0}")
            print(f"errors logged     : {len(counter.records)}")
            for line in counter.records[:10]:
                print("   ", line.splitlines()[0])
            print(f"python growth     : {py_growth:+.1f} MB (avg of last quarter vs first quarter after warm-up; limit {PY_GROWTH_LIMIT_MB})")
            print(f"total growth      : {total_growth:+.1f} MB (same, Python + WebView2; limit {TOTAL_GROWTH_LIMIT_MB})")
            ok = not counter.records and py_growth < PY_GROWTH_LIMIT_MB and total_growth < TOTAL_GROWTH_LIMIT_MB
            print("RESULT            :", "PASS ✅" if ok else "FAIL ❌")
            result["code"] = 0 if ok else 1
        except Exception:
            logging.getLogger("mochi.stress").exception("driver crashed")
        finally:
            app.quit()

    original = app._after_gui_started

    def after_start():
        original()
        threading.Thread(target=driver, name="stress-driver", daemon=True).start()

    app._after_gui_started = after_start
    app.run()
    return result["code"]


if __name__ == "__main__":
    sys.exit(main())
