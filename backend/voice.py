"""
voice.py - Talk to Mochi: tap Ctrl+Alt+T and speak, or hold it while you speak.

    the key  ─► Recorder ─► Transcriber ─► voice_intents.parse ─► do it ───┐
                (microphone)  (Whisper)     └ not a command? ─► local AI ──┴► Speaker + island

Privacy: the microphone is open ONLY after you press the key or click "Talk": while you hold the key,
or after a tap until you stop speaking (at most 20 seconds; 5 if you say nothing). Audio stays in memory, is turned into text on this PC and is
thrown away; it's never saved or sent. Questions for the AI go to Ollama on this PC (or, only if you
switched it on, as text to Gemini) and are kept in the "Quick ask" chat like typed ones.

The speech model needs a few hundred MB of memory, so it's loaded when you first press the key
(while you're still talking) and dropped again after a few quiet minutes.
"""

from __future__ import annotations

import gc
import os
import re
import threading
import time
from array import array
from datetime import datetime
from typing import Any, Callable

from . import paths, voice_intents
from .logger import get_logger
from .modules import FeatureModule

log = get_logger("voice")

RATE = 16000                 # what Whisper wants
MAX_SECONDS = 20.0
TAP = 0.8                    # let go sooner than this = a tap: Mochi keeps listening until you stop speaking
MIN_SECONDS = 0.35           # shorter than this can't be a word
SILENCE_END = 1.3            # after a tap or click: stop after this much silence
NO_SPEECH_END = 5.0          # ...or if nothing was said at all
SPEECH_LEVEL = 0.12          # 0..1 as shown on the island, above the noise of the room
UNLOAD_AFTER = 180.0
DUCK_TO = 0.25               # music goes down to this much while you or Mochi speak
AI_TIMEOUT = 90.0
KEY_REPEAT = 0.6             # key events closer together than this are the same press
# Tells Whisper which words to expect.
PROMPT = "Mochi, play some music. Pause. Next song. Set a 25 minute timer. Start a pomodoro. What's my next class? Any deadlines?"


def plain(text: str) -> str:
    """Markdown and emoji out, so it can be read aloud."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`#>|~]+", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u27BF\u2B00-\u2BFF\uFE0F\u200D]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def has_speech(samples) -> bool:
    """Is there a voice in here? Whisper invents words for silence, so it never gets to hear any.
    A voice goes up and down; an empty room or a fan is one even level."""
    import numpy as np

    frame = RATE // 50                                        # 20 ms
    n = len(samples) // frame
    if n < 10:
        return False
    loud = np.sqrt((samples[:n * frame].reshape(n, frame) ** 2).mean(axis=1))
    quiet, high = np.percentile(loud, 10), np.percentile(loud, 90)
    return bool(high > 0.002 and high > 1.8 * quiet)


def say_time(when: datetime) -> str:
    return when.strftime("%I:%M %p").lstrip("0")


def say_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    parts = [(seconds // 3600, "hour"), (seconds % 3600 // 60, "minute"), (seconds % 60, "second")]
    if seconds >= 600:
        parts = parts[:2]                    # nobody needs the seconds of a long timer
    words = [f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in parts if n]
    return " and ".join(words) or "0 seconds"


# --------------------------------------------------------------------------- #
# The three devices (tests replace them with fakes)
# --------------------------------------------------------------------------- #
class Recorder:
    """Microphone -> 16 kHz mono, in memory."""

    def __init__(self) -> None:
        self._stream = None
        self._chunks: list[bytes] = []
        self.level = 0.0

    def start(self) -> None:
        import sounddevice as sd

        self._chunks, self.level = [], 0.0
        self._stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 20, callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, data, _frames, _time, _status) -> None:
        raw = bytes(data)
        self._chunks.append(raw)
        samples = array("h", raw)
        loud = (sum(s * s for s in samples[::4]) / max(1, len(samples) // 4)) ** 0.5 / 32768
        self.level = min(1.0, (loud * 12) ** 0.6)        # a normal voice lands around 0.5

    def stop(self) -> bytes:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        self.level = 0.0
        audio, self._chunks = b"".join(self._chunks), []
        return audio


class Transcriber:
    """Whisper on the CPU (the graphics card's memory is for the AI)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model = None
        self._used = 0.0

    @staticmethod
    def folder():
        return paths.speech_model()

    @property
    def available(self) -> bool:
        return (self.folder() / "model.bin").is_file()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        with self._lock:
            self._used = time.monotonic()
            if self._model is None:
                from faster_whisper import WhisperModel

                t = time.monotonic()
                self._model = WhisperModel(str(self.folder()), device="cpu", compute_type="int8", cpu_threads=min(6, os.cpu_count() or 4),
                                           local_files_only=True)
                log.info("Speech model loaded in %.1f s", time.monotonic() - t)

    def text(self, audio: bytes) -> str:
        import numpy as np

        self.load()
        with self._lock:
            samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768
            if not has_speech(samples):
                return ""
            segments, _info = self._model.transcribe(samples, language="en", beam_size=2, initial_prompt=PROMPT,
                                                     condition_on_previous_text=False, without_timestamps=True)
            heard = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.8)
            self._used = time.monotonic()
            return heard.strip()

    def unload(self, only_if_idle: bool = False) -> None:
        with self._lock:
            if self._model is not None and not (only_if_idle and time.monotonic() - self._used < UNLOAD_AFTER):
                self._model = None
                gc.collect()
                log.info("Speech model unloaded")


class Speaker:
    """Windows' own voice."""

    ASYNC, PURGE = 1, 2

    @staticmethod
    def voices() -> list[str]:
        import winreg

        names = []
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Speech\Voices\Tokens") as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    names.append(winreg.QueryValue(root, winreg.EnumKey(root, i)))
        except OSError:
            log.debug("No Windows voices found", exc_info=True)
        return names

    def speak(self, text: str, voice: str, cancel: threading.Event) -> None:
        """Blocks until it's said, or `cancel` is set."""
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        try:
            sapi = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
            tokens = sapi.GetVoices()
            for i in range(tokens.Count):
                if tokens.Item(i).GetDescription() == voice:
                    sapi.Voice = tokens.Item(i)
            sapi.Rate = 1
            sapi.Speak(text, self.ASYNC)
            while not sapi.WaitUntilDone(80):
                if cancel.is_set():
                    sapi.Speak("", self.ASYNC | self.PURGE)
                    break
            sapi = tokens = None
        finally:
            comtypes.CoUninitialize()


# --------------------------------------------------------------------------- #
# The module
# --------------------------------------------------------------------------- #
class VoiceModule(FeatureModule):
    name = "voice"
    title = "Talk to Mochi"
    description = "Tap Ctrl+Alt+T and speak, or hold it while you speak. The microphone is off the rest of the time"

    def __init__(self, app, recorder=None, transcriber=None, speaker=None, key_down: Callable[[], bool] | None = None) -> None:
        super().__init__(app)
        self.recorder = recorder or Recorder()
        self.transcriber = transcriber or Transcriber()
        self.speaker = speaker or Speaker()
        self._key_down = key_down or self._hotkey_held
        self._busy = threading.Lock()
        self._cancel = threading.Event()
        self._enough = threading.Event()      # pressed again after a tap: "I'm done talking"
        self._hands_free = False
        self._phase = "idle"
        self._last_hold = float("-inf")
        self._question: str | None = None     # id of the AI's open Yes/No question
        self._ai_chat: int | None = None
        self._ai_done = threading.Event()
        self._listening_to_events = False

    def on_start(self) -> None:
        if not self._listening_to_events:
            self._listening_to_events = True
            self.app.bridge.listeners.append(self._on_event)
        self._cancel = threading.Event()

    def on_stop(self) -> None:
        self.cancel()
        threading.Thread(target=self.transcriber.unload, name="voice-unload", daemon=True).start()

    @property
    def actions(self):
        return {"talk": self.talk, "cancel": self.cancel, "test_voice": self.test_voice}

    def snapshot(self) -> dict:
        return {"available": self.transcriber.available, "voices": self.speaker.voices()}

    def _cfg(self) -> dict:
        return self.app.settings.get("voice") or {}

    # ------------------------------------------------------------ triggers
    def hold(self) -> None:
        """The hotkey went down. This runs inside Windows' keyboard hook, so it must return at once."""
        now, before = time.monotonic(), self._last_hold
        self._last_hold = now
        if now - before > KEY_REPEAT:            # a held key repeats; only the first press counts
            threading.Thread(target=self._begin, args=(True,), name="voice-key", daemon=True).start()

    def talk(self) -> None:
        """Clicked "Talk": listen until you stop speaking."""
        self._begin(hold=False)

    def _hotkey_held(self) -> bool:
        import keyboard

        hotkeys = self.app.hotkeys
        combo = (hotkeys.used if hotkeys else {}).get("talk") or ""
        return bool(combo) and keyboard.is_pressed(combo.split("+")[-1])

    def _begin(self, hold: bool) -> None:
        if not self.running:
            return
        if not self._busy.acquire(blocking=False):
            if self._phase in ("answer", "confirm"):     # interrupt Mochi: just start talking
                self.cancel()
                if not self._busy.acquire(timeout=1.5):
                    return
            else:
                if self._hands_free:
                    self._enough.set()
                return
        self._cancel = threading.Event()
        try:
            self.spawn(lambda: self._session(hold, self._cancel), "voice")
        except Exception:
            self._busy.release()
            raise

    def cancel(self) -> None:
        self._cancel.set()
        self._ai_done.set()
        self._refuse()

    def _refuse(self) -> None:
        """An open AI question gets a "no" when you walk away from it."""
        question, self._question = self._question, None
        if question:
            self.app.modules.get("ai").answer_confirm(question, False)

    def test_voice(self) -> None:
        self.spawn(lambda: self.speaker.speak("Hi! I'm Mochi. This is how I sound.", self._cfg().get("voice", ""), threading.Event()), "voice-test")

    # ------------------------------------------------------------- session
    def _show(self, phase: str, text: str = "", **extra: Any) -> None:
        self._phase = phase
        self.app.bridge.emit("voice", {"phase": phase, "text": text, **extra})

    def _session(self, hold: bool, cancel: threading.Event) -> None:
        try:
            if not self.transcriber.available:
                return self._answer("My ears aren't installed yet. Run Mochi Setup again and tick Talk to Mochi.", cancel, speak=False)
            restore = self._duck()
            try:
                audio = self._listen(hold, cancel)
            finally:
                restore()
            if cancel.is_set():
                return None
            if len(audio) < MIN_SECONDS * RATE * 2:             # never just disappear
                return self._answer("I didn't hear anything. Tap the keys once, then speak.", cancel, speak=False)
            self._show("thinking")
            heard = self.transcriber.text(audio)
            del audio
            if cancel.is_set():
                return None
            if not re.search(r"\w", heard):
                return self._answer("I didn't catch that.", cancel, speak=False)
            self._show("thinking", heard)
            reply = self._respond(heard, cancel)
            if reply and not cancel.is_set():
                self._answer(reply, cancel)
        except Exception as e:
            log.exception("Voice session failed")
            self._answer(self._friendly(e), cancel, speak=False)
        finally:
            self._show("idle")
            self._busy.release()
            self._unload_later()

    @staticmethod
    def _friendly(e: Exception) -> str:
        if type(e).__name__ == "PortAudioError":
            return "I can't use the microphone. Check that one is connected and that Windows lets apps use it."
        return "Something went wrong. The details are in the log."

    def _listen(self, hold: bool, cancel: threading.Event) -> bytes:
        self._enough.clear()
        self._hands_free = not hold
        self.recorder.start()
        try:
            self._show("listening")
            threading.Thread(target=self._preload, name="voice-load", daemon=True).start()   # meanwhile
            started = quiet_since = time.monotonic()
            spoke, room = False, 1.0
            while not cancel.wait(0.05):
                now, level = time.monotonic(), self.recorder.level
                self.app.bridge.send("island", "voice_level", round(level, 2))
                if now - started > MAX_SECONDS:
                    break
                if hold:
                    if self._key_down():
                        continue
                    if now - started > TAP:
                        break
                    hold, self._hands_free, quiet_since = False, True, now      # a tap: keep listening
                if self._enough.is_set():
                    break
                if level:
                    room = min(room, level)                   # the quietest moment = fan, street, ...
                if level > SPEECH_LEVEL + (room if room < 0.5 else 0):
                    spoke, quiet_since = True, now
                elif now - quiet_since > (SILENCE_END if spoke else NO_SPEECH_END):
                    break
        finally:
            by_tap, self._hands_free = self._hands_free, False
            audio = self.recorder.stop()
        log.info("Listened for %.1f s (%s)", len(audio) / RATE / 2, "until silence" if by_tap else "key held")
        return audio

    def _preload(self) -> None:
        try:
            self.transcriber.load()
        except Exception:
            log.exception("Speech model failed to load")       # text() tries again and reports it

    def _unload_later(self) -> None:
        def wait():
            if not self.stopping.wait(UNLOAD_AFTER + 5):
                self.transcriber.unload(only_if_idle=True)
        if self.transcriber.loaded:
            self.spawn(wait, "voice-unload")

    def _duck(self) -> Callable[[], None]:
        """Music down so the microphone hears you. Returns "put it back"."""
        app = self.app
        app_id = app.media.current_app_id() if app.media and app.volume and app.media.state.get("status") == "playing" else None
        before = app.volume.get(app_id) if app_id else None
        if not before:
            return lambda: None
        app.volume.set(app_id, before * DUCK_TO)

        def restore() -> None:
            now = app.volume.get(app_id)
            if now is not None and abs(now - before * DUCK_TO) < 0.02:      # unless you changed it meanwhile
                app.volume.set(app_id, before)
        return restore

    def _answer(self, text: str, cancel: threading.Event, speak: bool = True) -> None:
        self._show("answer", text)
        started = time.monotonic()
        spoken = plain(text)
        if speak and spoken and self._cfg().get("speak", True):
            restore = self._duck()
            try:
                self.speaker.speak(spoken, self._cfg().get("voice", ""), cancel)
            except Exception:
                log.exception("Speaking failed")               # the text is on the island anyway
            finally:
                restore()
        reading = min(9.0, 1.8 + len(text) / 22)                # enough time to read it
        cancel.wait(max(1.0, reading - (time.monotonic() - started)))

    # ------------------------------------------------------------- answers
    def _respond(self, heard: str, cancel: threading.Event) -> str:
        ai, intent = self.app.modules.get("ai"), voice_intents.parse(heard)
        # Gemini on = it handles what you say. ai.py comes back to command() if Gemini can't answer.
        if intent and ai and ai.running and ai.gemini_on and intent[0] not in STAYS_HERE:
            intent = None
        return self.do(intent[0], **intent[1]) if intent else self._ask_ai(heard, cancel)

    def command(self, text: str) -> str | None:
        """Do an everyday command and say what happened. None = it isn't one (ai.py uses this too)."""
        intent = voice_intents.parse(text)
        return self.do(intent[0], **intent[1]) if intent else None

    def do(self, name: str, **args) -> str:
        log.info("Voice command: %s", name)                    # never the sentence itself
        try:
            return getattr(self, f"_do_{name}")(**args)
        except Exception as e:
            log.warning("Voice command %s failed: %s", name, e)
            return f"I couldn't do that. {e}"

    def _call(self, module: str, action: str, **args) -> Any:
        return self.app.modules.call(module, action, args)

    def _running(self, module: str):
        m = self.app.modules.get(module)
        if not m or not m.running:
            raise RuntimeError(f"{m.title if m else module} is switched off in Settings.")
        return m

    def _music(self) -> dict:
        return self.app.media.state if self.app.media else {}

    def _do_play(self, source: str | None = None) -> str:
        if source:
            self.app.player.start(source)
            return f"Playing {'Spotify' if source == 'spotify' else 'YouTube Music'}."
        if self._music().get("status") == "playing":           # "play" must never pause
            return "It's already playing."
        self.app.media_action("play_pause")
        return "Playing."

    def _do_song_request(self, query: str) -> str:
        return f"Playing {self.app.player.play_song(query)}."

    def _do_pause(self) -> str:
        if self._music().get("status") != "playing":
            return "Nothing is playing."
        self.app.media_action("play_pause")
        return "Paused."

    def _do_next(self) -> str:
        self.app.media_action("next")
        return "Next song."

    def _do_previous(self) -> str:
        self.app.media_action("previous")
        return "Previous song."

    def _do_volume(self, level: int | None = None, change: int = 0) -> str:
        app = self.app
        app_id = app.media.current_app_id() if app.media and app.volume else None
        current = app.volume.get(app_id) if app_id else None
        if current is None:
            return "Nothing is playing, so there's no volume to change."
        value = level / 100 if level is not None else current + change / 100
        value = max(0.0, min(1.0, value))
        app.volume.set(app_id, value)
        app.bridge.emit("volume", {"app_id": app_id, "value": value})
        return "Muted." if value == 0 else f"Volume {round(value * 100)} percent."

    def _do_song(self) -> str:
        m = self._music()
        if m.get("status", "idle") == "idle" or not m.get("title"):
            return "Nothing is playing."
        return f"This is {m['title']}" + (f" by {m['artist']}." if m.get("artist") else ".")

    def _do_timer(self, seconds: int, label: str = "") -> str:
        self._call("timers", "start_timer", seconds=seconds, label=label)
        return f"{label + ' timer' if label else 'Timer'} set for {say_duration(seconds)}."

    def _timers(self) -> list[dict]:
        return self._running("timers").snapshot().get("timers", [])

    def _do_cancel_timers(self) -> str:
        timers = self._timers()
        for t in timers:
            self._call("timers", "cancel_timer", id=t["id"])
        return "There's no timer running." if not timers else "Timer cancelled." if len(timers) == 1 else f"{len(timers)} timers cancelled."

    def _do_timer_left(self) -> str:
        left = [(t["ends_at"] / 1000 - time.time() if t.get("ends_at") else t.get("remaining") or 0, t.get("label") or "") for t in self._timers()]
        if not left:
            return "There's no timer running."
        seconds, label = min(left)
        return f"{say_duration(max(0, seconds))} left" + (f" for {label}." if label else ".")

    def _do_pomodoro(self, on: bool) -> str:
        self._call("pomodoro", "start" if on else "stop")
        return "Pomodoro started. You've got this!" if on else "Pomodoro stopped."

    def _do_sleep(self, minutes: float | None = None, end_of_song: bool = False) -> str:
        self._call("timers", "start_sleep", minutes=minutes, end_of_song=end_of_song)
        return "I'll stop the music after this song." if end_of_song else f"I'll fade the music out in {say_duration(minutes * 60)}."

    def _do_next_class(self) -> str:
        c = self._running("student").get_next_class()
        if not c:
            return "You have no classes coming up this week."
        start = datetime.fromtimestamp(c["starts_at"] / 1000)
        room = f" in {c['room']}" if c.get("room") else ""
        if c.get("ongoing"):
            return f"You're in {c['subject']} right now{room}."
        days = (start.date() - datetime.now().date()).days
        day = {0: "today", 1: "tomorrow"}.get(days, f"on {start:%A}")
        return f"{c['subject']}, {day} at {say_time(start)}{room}."

    def _do_deadlines(self) -> str:
        items = [d for d in self._running("student").snapshot()["deadlines"] if not d["done"]][:3]
        if not items:
            return "Nothing is due. Enjoy!"
        said = [f"{d['title']}, {datetime.fromtimestamp(d['due'] / 1000):%A %d %B}" for d in items]
        return "Next up: " + "; ".join(said) + "."

    def _do_todos(self) -> str:
        items = self._running("notes").open_todos()
        if not items:
            return "Your to-do list is empty."
        more = f", and {len(items) - 4} more" if len(items) > 4 else ""
        return f"You have {len(items)} to-do{'' if len(items) == 1 else 's'}: " + "; ".join(t["text"] for t in items[:4]) + more + "."

    def _do_todo(self, text: str) -> str:
        self._call("notes", "add_todo", text=text)
        return f"Added to your to-dos: {text}."

    def _do_note(self, text: str) -> str:
        self._call("notes", "add_note", title=text[:40], body=text)
        return "Noted."

    def _do_time(self) -> str:
        return f"It's {say_time(datetime.now())}."

    def _do_date(self) -> str:
        now = datetime.now()
        return f"It's {now:%A}, {now.day} {now:%B}."

    def _do_open(self, page: str) -> str:
        self.app.show_main()
        self.app.main_window.run_js(f"Nav.go('{page}')")
        return ""

    def _do_nothing(self) -> str:
        return ""

    # ------------------------------------------------------------- local AI
    def _ask_ai(self, heard: str, cancel: threading.Event) -> str:
        ai = self.app.modules.get("ai")
        if not ai or not ai.running:
            return "I only know simple commands while the AI assistant is switched off."
        self._ai_done.clear()
        if cancel.is_set():
            return ""
        chat = ai.quick_chat()["id"]
        self._ai_chat = chat
        try:
            ai.send(chat, heard, spoken=True)
            if not self._ai_done.wait(AI_TIMEOUT):
                self._refuse()
                ai.cancel()
                return "That took too long. Please try again."
            if cancel.is_set():
                ai.cancel()
                return ""
            answers = [m["content"] for m in ai.get_chat(chat)["messages"] if m["role"] == "assistant" and m["content"]]
            return plain(answers[-1])[:600] if answers else "Done."
        except ValueError as e:                                  # Ollama not running, no model...
            return str(e)
        finally:
            self._ai_chat = None

    def _on_event(self, event: str, payload: Any) -> None:
        if self._ai_chat is None or not isinstance(payload, dict) or payload.get("chat_id") != self._ai_chat:
            return
        if event == "ai:done":
            self._ai_done.set()
        elif event == "ai:confirm":                              # the AI may not do this without your yes
            self._question = payload["id"]
            self._show("confirm", payload["question"], id=payload["id"])
            if not self.app.island.visible:                      # no island to click on: ask in the popup
                threading.Thread(target=self.app.open_popup, args=("ask",), daemon=True).start()
        elif event == "ai:stream" and self._phase == "confirm":
            self._show("thinking")


# Never sent to Gemini: your own lists, and "never mind".
STAYS_HERE = {"next_class", "deadlines", "todos", "nothing"}


def self_check(wav: str | None = None) -> list[str]:
    """`Mochi.exe --check-voice [file.wav]`: is everything for voice in place? Never records anything."""
    out = []

    def step(name: str, fn: Callable[[], Any]) -> None:
        try:
            out.append(f"{name}: OK {fn() or ''}".rstrip())
        except Exception as e:
            out.append(f"{name}: FAILED {type(e).__name__}: {e}")

    def microphone() -> str:
        import sounddevice as sd

        sd.check_input_settings(samplerate=RATE, channels=1, dtype="int16")      # asks, doesn't open it
        return sd.query_devices(kind="input")["name"]

    def recognise() -> str:
        import wave

        with wave.open(wav) as w:                                                # 16 kHz, 16 bit, mono
            return repr(ears.text(w.readframes(w.getnframes())))

    ears = Transcriber()
    step("microphone", microphone)
    step("speech model", ears.load)
    if wav:
        step("recognised", recognise)
    step("voices", lambda: ", ".join(Speaker.voices()))
    for line in out:
        log.info("Voice check: %s", line)
    return out
