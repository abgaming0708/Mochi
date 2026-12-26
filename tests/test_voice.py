"""Talk to Mochi. The microphone, Whisper, the voice and the AI are all replaced by fakes."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend import voice
from backend.modules import FeatureModule
from backend.voice import VoiceModule, plain, say_duration
from backend.voice_intents import parse

from conftest import wait_for


# ------------------------------------------------------------- understanding
@pytest.mark.parametrize("said, want", [
    ("Play some music.", ("play", {})),
    ("Hey Mochi, play music please!", ("play", {})),
    ("Open Spatifi.", ("play", {"source": "spotify"})),
    ("Play music on YouTube", ("play", {"source": "youtube"})),
    ("Stop the music.", ("pause", {})),
    ("Next song, please.", ("next", {})),
    ("Volume 40%.", ("volume", {"level": 40})),
    ("Set the volume to twenty five percent", ("volume", {"level": 25})),
    ("Turn it down.", ("volume", {"change": -15})),
    ("Mute", ("volume", {"level": 0})),
    ("Set a 25 minute timer.", ("timer", {"seconds": 1500, "label": ""})),
    ("Set a 25-minute timer.", ("timer", {"seconds": 1500, "label": ""})),
    ("set a timer for ten minutes for tea", ("timer", {"seconds": 600, "label": "Tea"})),
    ("Timer for an hour and a half", ("timer", {"seconds": 5400, "label": ""})),
    ("Set a timer for 1 hour and 20 minutes", ("timer", {"seconds": 4800, "label": ""})),
    ("Remind me in five minutes to check the oven.", ("timer", {"seconds": 300, "label": "Check the oven"})),
    ("Sleep timer for half an hour", ("sleep", {"minutes": 30.0})),
    ("What's my next class?", ("next_class", {})),
    ("Do I have any deadlines?", ("deadlines", {})),
    ("Add buy milk to my to-do list.", ("todo", {"text": "Buy milk"})),
    ("Remind me to call Ali", ("todo", {"text": "Call ali"})),
    ("Take a note, the exam is in room 5", ("note", {"text": "The exam is in room 5"})),
    ("What time is it?", ("time", {})),
    ("Open settings", ("open", {"page": "settings"})),
    ("Cancel the timer", ("cancel_timers", {})),
    ("Start a pomodoro", ("pomodoro", {"on": True})),
])
def test_everyday_commands(said, want):
    assert parse(said) == want


@pytest.mark.parametrize("said", [
    "", "...", "Why is the sky blue?", "How do I play chess?", "Explain the next song by Adele", "What is a timer interrupt?",
    "Stop words in natural language processing", "Volume of a sphere", "Remind me to call Ali tomorrow at 5",
    "Set a timer for 300 hours", "Open the pod bay doors", "Delete my to-do list",
])
def test_everything_else_goes_to_the_ai(said):
    assert parse(said) is None


def test_text_for_the_voice():
    assert plain("**Hi** 👋 see [docs](http://x.y) `code`") == "Hi see docs code"
    assert say_duration(1500) == "25 minutes" and say_duration(61) == "1 minute and 1 second"
    assert say_duration(3600) == "1 hour" and say_duration(0) == "0 seconds"


# ------------------------------------------------------------------- session
class Mic:
    def __init__(self):
        self.open, self.level, self.opened, self.seconds, self.error = False, 0.0, 0, 1.0, None

    def start(self):
        if self.error:
            raise self.error
        self.open, self.opened = True, self.opened + 1

    def stop(self):
        self.open = False
        return b"\x01\x00" * int(voice.RATE * self.seconds)


class Ears:
    available, loaded = True, False

    def __init__(self):
        self.heard, self.calls, self.unloaded = "", 0, 0

    def load(self): ...

    def text(self, audio):
        self.calls += 1
        return self.heard

    def unload(self, only_if_idle=False):
        self.unloaded += 1


class Mouth:
    def __init__(self):
        self.said, self.hang = [], False

    def voices(self):
        return ["Zira"]

    def speak(self, text, voice, cancel):
        self.said.append(text)
        if self.hang:
            cancel.wait(5)


class Ai(FeatureModule):
    name, title = "ai", "AI"
    reply, question, silent = "Because of **scattering**.", None, False
    gemini_on = False

    def on_start(self):
        self.asked, self.answers, self.cancelled = [], [], 0

    def quick_chat(self):
        return {"id": 7}

    def send(self, chat, text, spoken=False):
        self.asked.append((text, spoken))
        if self.question:
            self.app.bridge.emit("ai:confirm", {"id": "q1", "chat_id": 7, "question": self.question})
        elif not self.silent:
            self.app.bridge.emit("ai:done", {"chat_id": 7})

    def answer_confirm(self, id, approved):
        self.answers.append((id, approved))
        self.app.bridge.emit("ai:done", {"chat_id": 7})

    def cancel(self):
        self.cancelled += 1

    def get_chat(self, chat):
        return {"messages": [{"role": "user", "content": "?"}, {"role": "assistant", "content": self.reply}]}


@pytest.fixture
def talk(fake_app, monkeypatch):
    from backend.notes import NotesModule
    from backend.timers import TimersModule

    monkeypatch.setattr(voice, "TAP", 0.0)          # letting go ends it; taps have their own tests
    fake_app.island = SimpleNamespace(visible=True)
    fake_app.popups = []
    fake_app.open_popup = fake_app.popups.append
    held = threading.Event()
    v = VoiceModule(fake_app, Mic(), Ears(), Mouth(), key_down=held.is_set)
    phases = []
    fake_app.bridge.listeners.append(lambda e, p: phases.append((p["phase"], p["text"])) if e == "voice" else None)
    for m in (TimersModule(fake_app), NotesModule(fake_app), Ai(fake_app), v):
        fake_app.modules.register(m)
        m.start()

    real_answer = VoiceModule._answer

    def quick(self, text, cancel, speak=True):       # don't stay on screen for seconds in tests
        if not self.speaker.hang:
            threading.Timer(0.05, cancel.set).start()
        real_answer(self, text, cancel, speak)
    monkeypatch.setattr(VoiceModule, "_answer", quick)

    def say(text, hold=0.15):
        v.transcriber.heard = text
        held.set()
        v._last_hold = float("-inf")
        v.hold()
        assert wait_for(lambda: v.recorder.open)
        time.sleep(hold)
        held.clear()
        assert wait_for(lambda: not v._busy.locked() and not v.recorder.open)
        return v.speaker.said[-1] if v.speaker.said else None
    return SimpleNamespace(app=fake_app, v=v, say=say, held=held, phases=phases, ai=fake_app.modules.get("ai"))


def test_hold_speak_release(talk):
    assert talk.say("Set a 25 minute timer for tea") == "Tea timer set for 25 minutes."
    assert [p for p, _ in talk.phases] == ["listening", "thinking", "thinking", "answer", "idle"]
    timer = talk.app.modules.get("timers").snapshot()["timers"][0]
    assert (timer["label"], timer["duration"]) == ("Tea", 1500)


def test_microphone_is_closed_unless_you_hold_the_key(talk):
    assert not talk.v.recorder.open and talk.v.recorder.opened == 0
    talk.say("what time is it")
    assert not talk.v.recorder.open and talk.v.recorder.opened == 1


def test_too_short_is_explained_not_silent(talk):
    talk.v.recorder.seconds = 0.1
    talk.say("play music")
    assert talk.v.transcriber.calls == 0 and not talk.app.actions
    assert any(p == "answer" and "didn't hear" in t for p, t in talk.phases)


@pytest.fixture
def tap(talk, monkeypatch):
    monkeypatch.setattr(voice, "TAP", 0.8)
    monkeypatch.setattr(voice, "SILENCE_END", 0.25)
    monkeypatch.setattr(voice, "NO_SPEECH_END", 0.6)
    talk.v.transcriber.heard = "what time is it"

    def press():
        talk.held.set()
        talk.v._last_hold = float("-inf")
        talk.v.hold()
        assert wait_for(lambda: talk.v.recorder.open)
        time.sleep(0.08)
        talk.held.clear()
    talk.press = press
    return talk


def test_tap_then_speak(tap):
    tap.press()
    time.sleep(0.3)
    assert tap.v.recorder.open                         # let go, still listening
    tap.v.recorder.level = 0.6
    time.sleep(0.5)
    assert tap.v.recorder.open                         # still talking
    tap.v.recorder.level = 0.02
    assert wait_for(lambda: tap.v.speaker.said) and not tap.v.recorder.open


def test_tap_works_next_to_a_fan(tap):
    tap.v.recorder.level = 0.25                        # louder than "speech" in a quiet room
    tap.press()
    time.sleep(0.15)
    tap.v.recorder.level = 0.7
    time.sleep(0.2)
    tap.v.recorder.level = 0.26
    assert wait_for(lambda: not tap.v.recorder.open, 1.0)


def test_tap_and_say_nothing_closes_the_microphone(tap):
    tap.press()
    assert wait_for(lambda: not tap.v.recorder.open, 1.5)


def test_second_tap_means_done(tap):
    tap.press()
    time.sleep(0.1)
    tap.v.recorder.level = 0.6
    time.sleep(0.1)
    tap.v._last_hold = float("-inf")
    tap.v.hold()
    assert wait_for(lambda: not tap.v.recorder.open, 0.4)
    assert wait_for(lambda: tap.v.speaker.said)


def test_holding_still_ends_when_you_let_go(tap):
    tap.held.set()
    tap.v._last_hold = float("-inf")
    tap.v.hold()
    assert wait_for(lambda: tap.v.recorder.open)
    tap.v.recorder.level = 0.6
    time.sleep(1.0)
    assert tap.v.recorder.open
    tap.held.clear()
    assert wait_for(lambda: not tap.v.recorder.open, 0.4)


def test_key_repeat_is_one_press(talk):
    talk.held.set()
    for _ in range(20):
        talk.v.hold()
        time.sleep(0.01)
    assert talk.v.recorder.opened == 1
    talk.held.clear()
    assert wait_for(lambda: not talk.v._busy.locked())


def test_the_hotkey_never_blocks_the_keyboard(talk):
    talk.v._busy.acquire()
    talk.v._phase = "answer"                         # the slow path: wait for the old answer to stop
    t = time.perf_counter()
    talk.v.hold()
    assert time.perf_counter() - t < 0.05
    talk.v._busy.release()
    assert wait_for(lambda: talk.v.recorder.opened == 1)


def test_play_never_pauses(talk):
    talk.app.media.state["status"] = "playing"
    assert talk.say("play music") == "It's already playing."
    assert talk.say("pause") == "Paused."
    assert talk.say("pause") == "Nothing is playing."
    assert talk.app.actions == ["play_pause"]


def test_questions_go_to_the_local_ai(talk):
    assert talk.say("Why is the sky blue?") == "Because of scattering."
    assert talk.ai.asked == [("Why is the sky blue?", True)]


def test_ai_must_ask_before_changing_things(talk):
    talk.ai.question = "Delete to-do #3?"
    talk.v.transcriber.heard = "delete the third to-do"
    talk.v.talk()
    assert wait_for(lambda: talk.v._phase == "listening")
    talk.v.recorder.level = 0.9
    time.sleep(0.12)
    talk.v.recorder.level = 0.0                      # clicked "Talk": silence ends it
    assert wait_for(lambda: talk.v._phase == "confirm", 4)
    assert talk.app.emitted("voice")["id"] == "q1"
    talk.v.cancel()                                  # walked away = no
    assert wait_for(lambda: not talk.v._busy.locked())
    assert talk.ai.answers == [("q1", False)]


def test_question_opens_the_popup_when_there_is_no_island(talk):
    talk.app.island.visible, talk.ai.question = False, "Really?"
    talk.held.clear()
    talk.v.transcriber.heard = "do something odd"
    talk.v._begin(hold=True)
    assert wait_for(lambda: talk.app.popups == ["ask"])
    talk.v.cancel()
    assert wait_for(lambda: not talk.v._busy.locked())


def test_ai_switched_off(talk):
    talk.ai.stop()
    assert "switched off" in talk.say("Why is the sky blue?")


def test_nothing_heard(talk):
    talk.say("")
    assert ("answer", "I didn't catch that.") in talk.phases and not talk.v.speaker.said


def test_no_microphone(talk):
    talk.v.recorder.error = type("PortAudioError", (Exception,), {})("boom")
    talk.v._begin(hold=True)
    assert wait_for(lambda: any(p == "answer" and "microphone" in t for p, t in talk.phases))
    assert wait_for(lambda: not talk.v._busy.locked())


def test_answers_can_be_silent(talk):
    talk.app.settings.update({"voice": {"speak": False}})
    talk.say("what time is it")
    assert not talk.v.speaker.said and any(t.startswith("It's ") for _, t in talk.phases)


def test_pressing_the_key_interrupts_mochi(talk):
    talk.v.speaker.hang = True
    talk.v.transcriber.heard = "what time is it"
    talk.v._begin(hold=True)
    assert wait_for(lambda: talk.v._phase == "answer" and talk.v.speaker.said)
    talk.held.set()
    talk.v.hold()
    assert wait_for(lambda: talk.v.recorder.opened == 2)
    talk.v.speaker.hang = False
    talk.held.clear()
    assert wait_for(lambda: not talk.v._busy.locked())


def test_music_is_lowered_and_put_back(talk):
    app = talk.app
    levels = {"spotify": 0.8}
    app.media.state["status"] = "playing"
    app.media.current_app_id = lambda: "spotify"
    app.volume = SimpleNamespace(get=levels.get, set=levels.__setitem__)
    restore = talk.v._duck()
    assert levels["spotify"] == pytest.approx(0.2)
    restore()
    assert levels["spotify"] == 0.8
    restore = talk.v._duck()
    levels["spotify"] = 0.5                          # you moved the slider meanwhile: yours wins
    restore()
    assert levels["spotify"] == 0.5


def test_switched_off_means_off(talk):
    talk.v.stop()
    talk.v._begin(hold=True)
    assert talk.v.recorder.opened == 0
    assert wait_for(lambda: talk.v.transcriber.unloaded == 1)      # and the memory is given back


def test_next_class_sentence(talk, monkeypatch):
    start = datetime.now().replace(hour=9, minute=30) + timedelta(days=1)
    c = {"subject": "Networks", "room": "Lab 2", "starts_at": start.timestamp() * 1000, "ongoing": False}
    monkeypatch.setattr(talk.v, "_running", lambda name: SimpleNamespace(get_next_class=lambda: c))
    assert talk.v._do_next_class() == "Networks, tomorrow at 9:30 AM in Lab 2."


def test_silence_is_not_speech():
    np = pytest.importorskip("numpy")
    rng = np.random.default_rng(1)
    fan = (rng.random(32000) - 0.5).astype("float32") * 0.03
    assert not voice.has_speech(np.zeros(32000, "float32")) and not voice.has_speech(fan)
    speech = fan * 0.1
    speech[8000:20000] += np.sin(np.arange(12000) / 9).astype("float32") * 0.05
    assert voice.has_speech(speech)




def test_quitting_stops_messages_to_the_pages():
    from backend.bridge import Bridge
    b, sent = Bridge(), []
    b.attach("island", SimpleNamespace(run_js=sent.append))
    b.mark_ready("island")
    b.send("island", "x", 1)
    b.close()
    b.send("island", "x", 2)
    assert len(sent) == 1


def test_ollama_crash_is_explained():
    from backend.ai import friendly_error
    crash = "llama-server process has terminated: exit status 0xc0000409: GGML_ASSERT(sched->context_buffer != NULL) failed"
    assert "smaller model" in friendly_error(crash)
    assert friendly_error("bad name") == "Something went wrong: bad name"
