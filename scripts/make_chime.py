"""Synthesises Mochi's gentle two-note chime -> assets/chime.wav (run once).
Pure Python: sine waves with a soft attack and a long exponential fade."""

import math
import struct
import wave
from pathlib import Path

RATE = 44100
OUT = Path(__file__).resolve().parent.parent / "assets" / "chime.wav"


def note(freq: float, length: float, volume: float = 0.35) -> list[float]:
    samples = []
    for i in range(int(RATE * length)):
        t = i / RATE
        env = min(1.0, t / 0.015) * math.exp(-t * 4.2)          # quick soft attack, bell-like fade
        tone = math.sin(2 * math.pi * freq * t) + 0.25 * math.sin(2 * math.pi * freq * 2 * t)
        samples.append(volume * env * tone / 1.25)
    return samples


a = note(880.0, 0.9)            # A5
b = note(1318.5, 1.2)           # E6, starts 0.18 s later
mix = [0.0] * (int(RATE * 0.18) + len(b))
for i, v in enumerate(a):
    mix[i] += v
for i, v in enumerate(b):
    mix[i + int(RATE * 0.18)] += v

with wave.open(str(OUT), "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(RATE)
    w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, v)) * 32767)) for v in mix))
print("wrote", OUT)
