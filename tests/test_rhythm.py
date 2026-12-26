"""The glow behind the record: does it follow the sound, and stop when it should?"""
import threading
import time

import numpy as np

from backend.rhythm import BANDS, WINDOW, Rhythm, Spectrum

RATE = 48000


def tone(hz, loud=0.3, n=WINDOW):
    return (np.sin(2 * np.pi * hz * np.arange(n) / RATE) * loud).astype(np.float32)


def heights(samples, rounds=6):
    s = Spectrum(RATE)
    for _ in range(rounds):
        s.feed(samples)
        out = s.bars()
    return out


def test_bass_and_treble_move_different_parts():
    bass, treble = heights(tone(60)), heights(tone(8000))
    assert len(bass) == BANDS and all(0 <= v <= 100 for v in bass + treble)
    assert np.argmax(bass) < 6 and np.argmax(treble) > 24
    assert bass[-1] == 0 and treble[0] == 0


def test_quiet_music_moves_as_much_as_loud_music():
    assert abs(max(heights(tone(300, 0.003))) - max(heights(tone(300, 0.5)))) <= 5


def test_silence_is_flat_and_a_beat_rises_fast_then_falls():
    s = Spectrum(RATE)
    assert s.bars() == [0] * BANDS
    s.feed(tone(100))
    hit = max(s.bars())
    assert hit > 60
    s.feed(np.zeros(WINDOW, dtype=np.float32))
    after = [max(s.bars()) for _ in range(25)]
    assert after[0] < hit and after == sorted(after, reverse=True) and after[-1] <= 2


def test_every_beat_of_a_drum_shows():
    """A kick every half second under a melody and hiss, played by speakers that cut the bass by 30 dB."""
    t = np.arange(RATE * 2) / RATE               # (the first kick is there from the start, so three can rise)
    beat = t % 0.5
    hiss = np.random.default_rng(1).standard_normal(len(t)) * 0.02
    song = (np.sin(2 * np.pi * 70 * t) * np.exp(-beat * 14) * 0.03 + 0.2 * np.sin(2 * np.pi * 440 * t) + hiss).astype(np.float32) * 0.1
    s, bass = Spectrum(RATE), []
    for i in range(0, len(song), RATE // 30):
        s.feed(song[i:i + RATE // 30])
        bass.append(max(s.bars()[:5]))
    rises = [i for i in range(1, len(bass)) if bass[i] - bass[i - 1] > 15 and bass[i - 1] < 70]
    beats = [i for n, i in enumerate(rises) if n == 0 or i - rises[n - 1] > 4]
    assert len(beats) == 3 and all(13 <= b - a <= 17 for a, b in zip(beats, beats[1:])), bass


class FakeSource:
    rate = RATE
    made = closed = 0
    fail = False

    def __init__(self):
        type(self).made += 1
        if self.fail:
            raise OSError("no speakers")

    def read(self):
        return tone(200, n=1600)

    def still_default(self):
        return True

    def close(self):
        type(self).closed += 1


def wait(check, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def fresh(**kw):
    return type("Source", (FakeSource,), {"made": 0, "closed": 0, **kw})


def test_starts_once_and_stops_when_asked():
    got, src = [], fresh()
    r = Rhythm(got.append, lambda: True, src)
    r.set(True)
    r.set(True)
    assert wait(lambda: got) and src.made == 1 and r.running
    r.set(False)
    assert wait(lambda: src.closed == 1) and not r.running
    count = len(got)
    time.sleep(0.15)
    assert len(got) == count                       # nothing is sent after stopping


def test_stops_by_itself_when_the_window_is_hidden():
    shown, src = threading.Event(), fresh()
    shown.set()
    r = Rhythm(lambda bars: None, shown.is_set, src)
    r.set(True)
    assert wait(lambda: src.made == 1)
    shown.clear()
    assert wait(lambda: src.closed == 1 and not r.running)


def test_no_speakers_is_not_a_crash():
    src = fresh(fail=True)
    r = Rhythm(lambda bars: None, lambda: True, src)
    r.set(True)
    assert wait(lambda: src.made >= 1)
    r.set(False)
    assert not r.running
