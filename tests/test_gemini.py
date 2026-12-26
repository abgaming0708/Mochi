"""Gemini as an optional helper. Google is a fake server here: nothing leaves this PC."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest
import requests

from backend import gemini
from backend.ai import AIModule
from backend.gemini import CRED_TARGET, GeminiClient, GeminiError, looks_secret
from backend.notes import NotesModule
from backend.student import StudentModule
from backend.timers import TimersModule
from backend.voice import VoiceModule
from tests.conftest import wait_for

KEY = "AQ.test-key-0123456789-abcdefgh"


class Store(dict):
    def save(self, k, v): self[k] = v
    def load(self, k): return self.get(k)
    def delete(self, k): self.pop(k, None)


def call(name, sig=None, id=None, **args):
    part = {"functionCall": {"name": name, "args": args, **({"id": id} if id else {})}}
    return {**part, **({"thoughtSignature": sig} if sig else {})}


def say(text):
    return {"text": text}


class Google:
    """Replays answers and remembers every request."""

    def __init__(self):
        self.steps, self.requests, self.status, self.error = [], [], 200, None

    def request(self, method, url, headers=None, json=None, timeout=None, allow_redirects=True):
        self.requests.append(SimpleNamespace(method=method, url=url, headers=headers, body=json, timeout=timeout, redirects=allow_redirects))
        if self.error:
            raise self.error
        if self.status != 200:
            data = {"error": {"message": f"secret detail {KEY}"}}
        elif method == "GET":
            data = {"models": []}
        else:
            step = self.steps.pop(0)
            if isinstance(step, Exception):
                raise step
            data = {"candidates": [{"content": {"role": "model", "parts": step}}]}
        return SimpleNamespace(status_code=self.status, json=lambda: data)

    @property
    def sent(self):
        """Everything Google saw, as one text."""
        return json.dumps([r.body for r in self.requests if r.body], ensure_ascii=False)


class Local:
    """Ollama."""
    down = False

    def __init__(self): self.asked = []

    def tags(self):
        if self.down:
            raise requests.ConnectionError()
        return [{"name": "qwen3:4b", "capabilities": ["tools"]}]

    def chat_stream(self, model, messages, tools, think, cancel):
        self.asked.append(messages)
        yield {"message": {"content": "local answer"}}


@pytest.fixture
def g(fake_app):
    google, store, local = Google(), Store({CRED_TARGET: KEY}), Local()
    ai = AIModule(fake_app, client=local, gemini_client=GeminiClient(store, google))
    voice = VoiceModule(fake_app, SimpleNamespace(), SimpleNamespace(available=True, unload=lambda *a, **k: None),
                        SimpleNamespace(voices=lambda: [], speak=lambda *a: None), key_down=lambda: False)
    for m in (NotesModule(fake_app), TimersModule(fake_app), StudentModule(fake_app), ai, voice):
        fake_app.modules.register(m)
    for name in ("notes", "timers", "student", "ai", "voice"):
        fake_app.modules.get(name).start()
    assert wait_for(lambda: ai.status["running"])
    ai.set_gemini(enabled=True)

    def ask(text, *steps, spoken=False, chat=None):
        google.steps = list(steps)
        chat = ai.send(chat, text, spoken=spoken)["chat_id"]
        assert wait_for(lambda: not ai._busy.locked())
        last = ai.get_chat(chat)["messages"][-1]
        return SimpleNamespace(chat=chat, text=last["content"], chips=last["chips"])

    def speak(text, *steps):
        import threading
        google.steps = list(steps)
        return voice._respond(text, threading.Event())
    return SimpleNamespace(app=fake_app, ai=ai, google=google, store=store, local=local, ask=ask, speak=speak, voice=voice)


# ------------------------------------------------------------------ off / on
def test_off_until_you_turn_it_on(g):
    g.ai.set_gemini(enabled=False)
    assert g.ask("Why is the sky blue?").text == "local answer"
    g.speak("pause the music")
    assert not g.google.requests


def test_needs_a_key(g):
    g.store.clear()
    assert not g.ai.gemini_on
    with pytest.raises(ValueError, match="key first"):
        g.ai.set_gemini(enabled=True)


def test_stays_on_after_problems(g):
    g.google.status = 429
    g.ask("Why is the sky blue?")
    g.google.status = 200
    assert g.ai.gemini_on and g.ask("And now?", [say("Because.")]).text == "Because."


# ------------------------------------------------------------------ the key
def test_key_is_checked_then_kept_and_never_shown(g, caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    g.app.bridge.listeners.append(lambda e, p: seen.append((e, p)))
    g.store.clear()
    assert g.ai.save_gemini_key(f"  {KEY}\n")             # the page needs a non-empty answer
    assert g.ai.set_gemini(enabled=True)["enabled"]
    assert g.store[CRED_TARGET] == KEY
    g.ask("hello there friend", [say("Hi")])
    for r in g.google.requests:
        assert r.url.startswith("https://generativelanguage.googleapis.com/v1beta/models")
        assert KEY not in r.url and KEY not in json.dumps(r.body or {}) and r.headers["x-goog-api-key"] == KEY
        assert r.redirects is False
    for place in (g.ai.snapshot(), g.app.settings.all(), seen, caplog.text,
                  g.app.db.query("SELECT * FROM chat_messages")):
        assert place and KEY not in repr(place)


def test_refused_key_is_not_kept(g):
    g.store.clear()
    g.google.status = 401
    with pytest.raises(ValueError, match="didn't accept") as e:
        g.ai.save_gemini_key(KEY)
    assert not g.store and KEY not in str(e.value)
    for bad in ("", "short", "has spaces in the middle of it all", "x" * 400):
        with pytest.raises(ValueError):
            g.ai.save_gemini_key(bad)


class Clip:
    def __init__(self, text): self.text, self.cleared = text, False
    def sequence(self): return 4
    def get_text(self): return self.text
    def is_private(self): return False
    def has_text(self): return True
    def clear_if(self, seq): self.cleared = seq == 4


def test_paste_button_leaves_no_copy_behind(g):
    from backend.clipboard import ClipboardModule
    g.store.clear()
    odd = "other-shape-key-0123456789-abc"               # not recognised, so history keeps it until it's saved
    history = ClipboardModule(g.app, clip=Clip(odd), grab_image=lambda: None)
    g.app.modules.register(history)
    assert history.capture_current()
    history.clip.text = f"my key {KEY}"
    assert not history.capture_current()                  # a Google key is never recorded
    g.ai.clip = Clip(f" {odd} ")
    assert g.ai.paste_gemini_key() and g.store[CRED_TARGET] == odd and g.ai.clip.cleared
    assert history.snapshot()["items"] == []


@pytest.mark.parametrize("copied, words", [(None, "Nothing is copied"), ("", "Nothing is copied"), ("hello there, not a key", "doesn't look like")])
def test_pasting_something_else(g, copied, words):
    g.store.clear()
    g.ai.clip = Clip(copied)
    with pytest.raises(ValueError, match=words):
        g.ai.paste_gemini_key()
    assert not g.store and not g.google.requests and not g.ai.clip.cleared


def test_removing_the_key_turns_it_off(g):
    g.ai.forget_gemini_key()
    assert not g.store and not g.ai.gemini_on and g.app.settings.get("gemini")["enabled"] is False


def test_test_profiles_never_touch_the_real_key():
    import subprocess, sys, os
    out = subprocess.run([sys.executable, "-c", "from backend.gemini import CRED_TARGET as c; print(c)"],
                         env={**os.environ, "MOCHI_HOME": "x"}, capture_output=True, text=True).stdout.strip()
    assert out == "Mochi/Gemini-test"


# ------------------------------------------------------------------ what you say
def test_everything_you_say_goes_to_gemini(g):
    assert g.speak("Set a 25 minute timer for tea", [call("start_timer", "sig", "c1", minutes=25, label="Tea")], [say("Tea timer is on.")]) == "Tea timer is on."
    assert g.app.modules.get("timers").snapshot()["timers"][0]["duration"] == 1500
    assert "Set a 25 minute timer for tea" in g.google.sent
    assert g.google.requests[0].timeout == gemini.SPOKEN_TIMEOUT


@pytest.mark.parametrize("text", ["What's my next class?", "What are my deadlines?", "Show my to-do list", "Never mind"])
def test_private_questions_you_say_stay_here(g, text):
    assert g.speak(text) or text == "Never mind"
    assert not g.google.requests


@pytest.mark.parametrize("problem", [requests.ConnectionError(), requests.Timeout(), 429, 401, 500])
def test_commands_you_say_work_without_gemini(g, problem):
    if isinstance(problem, int):
        g.google.status = problem
    else:
        g.google.error = problem
    assert "25 minutes" in g.speak("Set a 25 minute timer")
    assert len(g.app.modules.get("timers").snapshot()["timers"]) == 1
    assert g.speak("Why is the sky blue?") == "local answer"
    g.local.down = True
    g.ai.refresh_status()
    assert "Ollama isn't running" in g.speak("Why is the sky blue?")


def test_typed_everyday_commands_stay_here(g):
    assert "10 minutes" in g.ask("10 minute timer").text
    assert not g.google.requests


# ------------------------------------------------------------------ tools
def test_several_things_at_once_and_signatures_go_back_unchanged(g):
    g.app.media.state["status"] = "playing"
    first = [call("pause_music", "SIG-A", "1"), call("start_pomodoro", None, "2")]
    r = g.ask("Pause, start a pomodoro and add a to-do to read", first, [call("add_todo", "SIG-B", "3", text="Read")], [say("All done!")])
    assert r.text == "All done!" and r.chips[0] == "☁️ Gemini" and len(r.chips) == 4
    assert g.app.actions == ["play_pause"]
    assert [t["text"] for t in g.app.modules.get("notes").snapshot()["todos"]] == ["Read"]
    last = g.google.requests[-1].body["contents"]
    assert last[1]["parts"] == first and last[3]["parts"][0]["thoughtSignature"] == "SIG-B"
    assert [p["functionResponse"]["id"] for p in last[2]["parts"]] == ["1", "2"]


def test_yes_or_no_before_important_changes(g):
    done = []
    g.ai.tools.tools["set_dark_mode"].run = lambda dark: done.append(dark)
    g.app.bridge.listeners.append(lambda e, p: e == "ai:confirm" and "question" in p and g.ai.answer_confirm(p["id"], False))
    r = g.ask("go dark", [call("set_dark_mode", "s", dark=True)], [say("Okay, I left it.")])
    assert not done and "Skipped" in r.chips[1] and "said no" in g.google.sent


def test_unknown_tools_and_strange_arguments_are_harmless(g):
    r = g.ask("do odd things", [call("format_disk", "s"), call("start_timer", None, minutes="x", evil=1)], [say("I can't.")])
    assert r.text == "I can't." and not g.app.modules.get("timers").snapshot()["timers"]


def test_never_more_than_five_rounds(g):
    g.ask("loop please", *[[call("get_time_left", "s")] for _ in range(9)])
    assert len(g.google.requests) == 5


def test_stops_after_acting_never_does_it_twice(g):
    r = g.ask("start something long", [call("start_timer", "s", minutes=5)], requests.ConnectionError())
    assert "That's done" in r.text and not g.local.asked
    assert len(g.app.modules.get("timers").snapshot()["timers"]) == 1


def test_open_app_only_opens_installed_apps(g):
    opened = []
    entries = [{"id": "a", "name": "Notepad", "kind": "app", "target": "x"}, {"id": "b", "name": "taxes.pdf", "kind": "recent", "target": "y"}]
    g.app.modules.modules["launcher"] = SimpleNamespace(running=True, entries=entries, open=opened.append)
    run = g.ai.tools.tools["open_app"].run
    assert run("notepad") == "opened Notepad"
    for bad in ("taxes.pdf", r"C:\Windows\System32\cmd.exe", "powershell -c calc", ""):
        with pytest.raises(ValueError):
            run(bad)
    del g.app.modules.modules["launcher"]
    assert opened == ["a"]


def test_search_only_opens_known_sites(g, monkeypatch):
    urls = []
    monkeypatch.setattr("webbrowser.open", urls.append)
    run = g.ai.tools.tools["web_search"].run
    run("cats & dogs"), run("lofi", "youtube"), run("x", "http://evil.example/?")
    assert urls == ["https://www.google.com/search?q=cats+%26+dogs", "https://www.youtube.com/results?search_query=lofi",
                    "https://www.google.com/search?q=x"]


# ------------------------------------------------------------------ privacy
def private_things(g):
    g.app.modules.get("notes").add_todo("Secret surprise party")
    return g.ai


def test_your_lists_are_shown_but_not_sent(g):
    private_things(g)
    r = g.ask("anything left on my plate today?", [call("list_todos", "s")])
    assert "Secret surprise party" in r.text and "🔒 Kept on this PC" in r.chips
    g.ask("thanks, and a joke?", [say("Knock knock")], chat=r.chat)
    assert "Secret surprise party" not in g.google.sent


def test_sharing_is_your_choice_and_ends_when_you_say_so(g):
    private_things(g)
    g.ai.set_gemini(private=True)
    r = g.ask("anything left on my plate today?", [call("list_todos", "s")], [say("A party.")])
    assert "Secret surprise party" in g.google.sent
    g.ai.set_gemini(private=False)
    g.google.requests.clear()
    g.ask("and now?", [say("Hm.")], chat=r.chat)
    assert "Secret surprise party" not in g.google.sent


def test_old_local_chats_and_your_name_are_not_sent(g):
    g.app.settings.update({"user_name": "Robin"})
    g.ai.set_gemini(enabled=False)
    chat = g.ask("my cat is called Biscuit").chat
    g.ai.set_gemini(enabled=True)
    g.ask("tell me a joke", [say("No.")], chat=chat)
    assert "Biscuit" not in g.google.sent and "Robin" not in g.google.sent


def test_your_windows_name_is_not_sent_either(g, monkeypatch):
    monkeypatch.setattr("backend.person.windows_name", lambda: "Robin")
    g.app.settings.update({"user_name": ""})
    assert "Robin" in g.ai.system_prompt()          # the local AI on this PC may know it
    g.ask("tell me a joke", [say("No.")])
    assert "Robin" not in g.google.sent


@pytest.mark.parametrize("text", ["remember that my wifi password is hunter2", "my PIN: 4821", "the card is 4111 1111 1111 1111",
                                  "my otp is 991822", "save this 42101-1234567-1 as my id"])
def test_passwords_and_card_numbers_are_held_back(g, text):
    assert looks_secret(text)
    g.speak(text), g.ask(text)
    assert not g.google.requests


@pytest.mark.parametrize("text", ["set a 25 minute timer", "remind me to change my password tomorrow", "pin this note",
                                  "call me at 5 on 24 December 2026", "what is a password manager"])
def test_normal_sentences_are_not_held_back(text):
    assert not looks_secret(text)


def test_error_messages_hide_file_paths(g):
    def boom(): raise RuntimeError(r"can't open C:\Users\robin\x.db")
    g.ai.tools.tools["get_system_stats"].run = boom
    g.ask("how is my computer", [call("get_system_stats", "s")], [say("Hm.")])
    assert "robin" not in g.google.sent and "(a file)" in g.google.sent


def test_google_errors_are_explained_without_quoting_them(g):
    for status, words in ((429, "limit"), (401, "key"), (403, "refused"), (404, "model"), (503, "overloaded"), (302, "302")):
        g.google.status = status
        with pytest.raises(GeminiError, match=words) as e:
            g.ai.gemini.ask(gemini.DEFAULT_MODEL, "s", [], [])
        assert KEY not in str(e.value)


def test_declarations_match_googles_format(g):
    for d in gemini.declarations(g.ai.tools.specs()):
        assert set(d) <= {"name", "description", "parameters"}
        if "parameters" in d:
            assert d["parameters"]["properties"]


# ------------------------------------------------------------------ slow or full
def test_a_slow_model_is_followed_by_the_other_one(g):
    assert g.speak("Why is the sky blue?", requests.Timeout(), [say("Scattering.")]) == "Scattering."
    first, second = g.google.requests
    assert "gemini-helium" in first.url and "flash-lite" in second.url and not g.local.asked
    assert first.body["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "minimal"


def test_no_second_try_when_offline(g):
    g.google.error = requests.ConnectionError()
    g.speak("Why is the sky blue?")
    assert len(g.google.requests) == 1


def test_the_real_reason_is_shown_and_the_failing_pc_ai_is_left_alone(g):
    def crash(*a):
        g.local.asked.append(1)
        raise RuntimeError("llama-server process has terminated: CUDA error")
        yield
    g.local.chat_stream = crash
    for _ in range(2):
        answer = g.speak("Why is the sky blue?", requests.Timeout(), requests.Timeout())
        assert "took too long" in answer and "backup AI on this PC" in answer and "Close some apps" not in answer
    assert len(g.local.asked) == 1


def test_a_song_you_ask_for_is_played(g):
    played = []
    g.app.player = SimpleNamespace(play_song=lambda q: played.append(q) or "Rehna Tu (Lyrical)")
    r = g.speak("search youtube for rehna tu and play it", [call("play_song", "s", query="Rehna Tu")], [say("Here it comes!")])
    assert r == "Here it comes!" and played == ["Rehna Tu"] and "Rehna Tu (Lyrical)" in g.google.sent
    g.google.error = requests.ConnectionError()
    assert g.speak("Search YouTube for Rehna Tu and play it.") == "Playing Rehna Tu (Lyrical)." and played[-1] == "rehna tu"
