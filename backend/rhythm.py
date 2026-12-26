"""
rhythm.py - makes the glow behind the record move with the music.

Windows can hand an app a copy of the sound the speakers are playing ("loopback").
Mochi measures how strong each pitch range is right now, sends those 32 numbers to
the Music page, and forgets the sound. It is never saved and never leaves the PC.
The microphone is not used.

It runs ONLY while the Music page is on screen and music is playing. The page asks for
it (api.set_rhythm), and the loop also ends by itself if the window gets hidden.
"""

from __future__ import annotations

import ctypes
import threading
import time

import numpy as np

from .logger import get_logger

log = get_logger("rhythm")

BANDS = 32
FPS = 30
WINDOW = 2048                 # sound samples looked at per picture (43 ms at 48 kHz)
SILENCE_DB = -75.0            # quieter than this counts as silence
RANGE_DB = 24.0               # a strength goes from 0 to 100 over this many dB


class Spectrum:
    """Turns sound samples into 32 strengths (0-100), low to high notes, at any volume."""

    def __init__(self, rate: int) -> None:
        self.window = np.hanning(WINDOW).astype(np.float32)
        self.buffer = np.zeros(WINDOW, dtype=np.float32)
        # The ranges are spaced like musical notes: from bass (45 Hz) up to 11 kHz.
        edges = np.geomspace(45, min(11000, rate / 2.2), BANDS + 1) * WINDOW / rate
        self.start = np.floor(edges[:-1]).astype(int)
        self.stop = np.maximum(np.ceil(edges[1:]).astype(int), self.start + 1)
        self.best = np.full(BANDS, SILENCE_DB)       # each range's loudest recent moment
        self.usual = None                            # ... and its average over the last second or so
        self.levels = np.zeros(BANDS)

    def feed(self, samples: np.ndarray) -> None:
        if len(samples):
            self.buffer = np.concatenate((self.buffer, samples))[-WINDOW:]

    def bars(self) -> list[int]:
        power = np.abs(np.fft.rfft(self.buffer * self.window)) / (WINDOW / 4)
        peaks = np.array([power[a:b].max() for a, b in zip(self.start, self.stop)])
        db = 20 * np.log10(peaks + 1e-9)
        top = float(db.max())
        if top < SILENCE_DB:
            target = np.zeros(BANDS)
        else:
            # Every range is judged against ITSELF: laptop speakers cut the bass by 30 dB or more, and
            # with one shared scale the drums would never show. Ranges 45 dB below the music stay flat.
            self.best = np.maximum(db, self.best - 4 / FPS)
            full = np.maximum(self.best, max(self.best.max() - 45, SILENCE_DB + 10))
            if self.usual is None:
                self.usual = db - 12
            strong = np.clip((db - (full - RANGE_DB)) / RANGE_DB, 0, 1)      # how loud it is
            sudden = np.clip((db - self.usual) / 12, 0, 1)                  # how much louder than usual = the beat
            self.usual += (db - self.usual) / FPS
            target = strong * (0.35 + 0.65 * sudden)
        # Jump up with the beat, fall back softly.
        self.levels = np.where(target > self.levels, self.levels + (target - self.levels) * 0.75, self.levels * 0.80 + target * 0.20)
        return [int(round(v * 100)) for v in self.levels]


class Loopback:
    """The default speakers' sound as mono samples. Use and close it on ONE thread (COM)."""

    def __init__(self) -> None:
        import comtypes
        from comtypes import COMMETHOD, GUID, IUnknown
        from ctypes import HRESULT, POINTER, c_ubyte, c_uint32, c_uint64
        from pycaw.api.audioclient import IAudioClient
        from pycaw.pycaw import AudioUtilities

        class IAudioCaptureClient(IUnknown):
            _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
            _methods_ = (
                COMMETHOD([], HRESULT, "GetBuffer", (["out"], POINTER(POINTER(c_ubyte)), "data"), (["out"], POINTER(c_uint32), "frames"),
                          (["out"], POINTER(c_uint32), "flags"), (["out"], POINTER(c_uint64), "position"), (["out"], POINTER(c_uint64), "time")),
                COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "frames")),
                COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "frames")),
            )

        self._enumerator = AudioUtilities.GetDeviceEnumerator()
        device = self._enumerator.GetDefaultAudioEndpoint(0, 1)          # speakers, multimedia
        self.device_id = device.GetId()
        self._client = device.Activate(IAudioClient._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioClient)
        fmt = self._client.GetMixFormat()
        try:
            self.rate, self.channels, self.bits = fmt.contents.nSamplesPerSec, fmt.contents.nChannels, fmt.contents.wBitsPerSample
            if self.bits not in (16, 32):
                raise OSError(f"unsupported sound format: {self.bits} bit")
            # shared mode, LOOPBACK, 200 ms buffer
            self._client.Initialize(0, 0x00020000, 2_000_000, 0, fmt, None)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(ctypes.cast(fmt, ctypes.c_void_p))
        self._capture = self._client.GetService(IAudioCaptureClient._iid_).QueryInterface(IAudioCaptureClient)
        self._client.Start()

    def read(self) -> np.ndarray:
        """Everything that played since the last call (empty when nothing did)."""
        parts = []
        while self._capture.GetNextPacketSize():
            data, frames, flags, _, _ = self._capture.GetBuffer()
            try:
                if flags & 2:                                            # Windows says "this is silence"
                    parts.append(np.zeros(frames, dtype=np.float32))
                else:
                    raw = ctypes.string_at(data, frames * self.channels * self.bits // 8)
                    x = np.frombuffer(raw, np.float32) if self.bits == 32 else np.frombuffer(raw, np.int16) / np.float32(32768)
                    parts.append(x.reshape(-1, self.channels).mean(axis=1, dtype=np.float32))
            finally:
                self._capture.ReleaseBuffer(frames)
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)

    def still_default(self) -> bool:
        return self._enumerator.GetDefaultAudioEndpoint(0, 1).GetId() == self.device_id

    def close(self) -> None:
        try:
            self._client.Stop()
        except Exception:
            log.debug("stopping the loopback failed", exc_info=True)
        self._capture = self._client = self._enumerator = None           # released on the thread that made them


class Rhythm:
    def __init__(self, send, visible, source=Loopback) -> None:
        self._send = send            # send(list of 32 strengths) -> to the Music page
        self._visible = visible      # visible() -> is the main window on screen?
        self._source = source
        self._lock = threading.Lock()
        self._stop: threading.Event | None = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._stop is not None

    def set(self, on: bool) -> None:
        with self._lock:
            if on and self._stop is None:
                self._stop = threading.Event()
                threading.Thread(target=self._run, args=(self._stop,), name="rhythm", daemon=True).start()
            elif not on and self._stop is not None:
                self._stop.set()
                self._stop = None

    def _run(self, stop: threading.Event) -> None:
        import comtypes

        comtypes.CoInitialize()
        failures = 0
        try:
            while not stop.is_set() and self._visible():
                source = None
                try:
                    source = self._source()
                    self._listen(source, stop)
                    failures = 0
                except Exception as e:           # headphones unplugged, no speakers...: try again, then give up
                    failures += 1
                    log.info("can't follow the sound (%s: %s)", type(e).__name__, e)
                    if failures >= 5:
                        return
                    stop.wait(1.5)
                finally:
                    if source is not None:
                        source.close()
                        source = None
        finally:
            with self._lock:
                if self._stop is stop:           # ended by itself: allow a fresh start
                    self._stop = None
            comtypes.CoUninitialize()

    def _listen(self, source, stop: threading.Event) -> None:
        """Send strengths until stopped, hidden, or the default speakers change."""
        spectrum, last, checked = Spectrum(source.rate), None, time.monotonic()
        while not stop.wait(1 / FPS):
            samples = source.read()
            # Loopback delivers nothing at all during silence: feed zeros so the glow calms down.
            spectrum.feed(samples if len(samples) else np.zeros(source.rate // FPS, dtype=np.float32))
            bars = spectrum.bars()
            if bars != last:                     # silence = no messages
                self._send(bars)
                last = bars
            if time.monotonic() - checked > 2:
                checked = time.monotonic()
                if not self._visible() or not source.still_default():
                    return
