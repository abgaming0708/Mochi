"""v5: notes & to-dos, AI assistant (fake Ollama): streaming, tool calls, confirmation, offline handling."""

import json
import threading
import time

import pytest
import requests

from backend.ai import AIModule, AiTools, OllamaClient, OLLAMA, RECOMMENDED
from backend.notes import NotesModule, parse_due
from backend.timers import TimersModule
from tests.conftest import wait_for


# ---------------------------------------------------------------- notes
def test_notes_and_todos(fake_app):
    m = NotesModule(fake_app)
    fake_app.modules.register(m)
    m.start()
    nid = m.add_note("Shopping", "- milk\n- **mochi**")["id"]
    m.update_note(nid, "Shopping list", "- milk")
    m.pin_note(nid)
    t1 = m.add_todo("Call mum", due="2026-12-24T18:00")["id"]
    m.add_todo("Water plants")
    with pytest.raises(ValueError):
        m.add_todo("   ")
    m.set_todo_done(t1)
    snap = m.snapshot()
    assert snap["notes"][0]["title"] == "Shopping list" and snap["notes"][0]["pinned"]
    assert [t["text"] for t in m.open_todos()] == ["Water plants"]
    m.delete_note(nid)
    assert m.snapshot()["notes"] == []


def test_parse_due():
    assert parse_due(None) is None and parse_due("") is None
    assert parse_due(1_700_000_000_000) == 1_700_000_000
    assert parse_due("2026-12-24T18:00") > 0


# ------------------------------------------------------------ fake Ollama
class FakeOllama:
    """Replays a script of streamed chunks per /api/chat call."""

    def __init__(self, scripts, models=None):
        self.scripts = list(scripts)
        self.requests = []
        self.models = models if models is not None else [{"name": "qwen3:4b", "capabilities": ["completion", "tools"]}]
        self.down = False

    def tags(self):
        if self.down:
            raise requests.ConnectionError("refused")
        return self.models

    def chat_stream(self, model, messages, tools, think, cancel):
        self.requests.append({"model": model, "messages": messages, "tools": tools, "think": think})
        for chunk in self.scripts.pop(0):
            if cancel.is_set():
                return
            yield {"message": chunk}

    def pull(self, name, on_progress, cancel):
        on_progress({"status": "pulling", "completed": 50, "total": 100})


def _ai(fake_app, client):
    for mod in (NotesModule(fake_app), TimersModule(fake_app)):
        fake_app.modules.register(mod)
        mod.start()
    m = AIModule(fake_app, client=client)
    fake_app.modules.register(m)
    m.start()
    assert wait_for(lambda: m.status["running"])
    return m


def test_ai_streams_plain_answer_and_saves_history(fake_app):
    client = FakeOllama([[{"content": "Hello "}, {"content": "friend! 🍡"}]])
    m = _ai(fake_app, client)
    chat = m.send(None, "hi mochi")["chat_id"]
    assert wait_for(lambda: not m._busy.locked() and fake_app.emitted("ai:done"))
    msgs = m.get_chat(chat)["messages"]
    assert [x["role"] for x in msgs] == ["user", "assistant"] and msgs[1]["content"] == "Hello friend! 🍡"
    req = client.requests[0]
    assert req["messages"][0]["role"] == "system" and req["tools"] and req["model"] == "qwen3:4b"
    assert m.snapshot()["chats"][0]["title"] == "hi mochi"


def test_ai_tool_call_runs_action_and_shows_chip(fake_app):
    client = FakeOllama([
        [{"content": "", "tool_calls": [{"function": {"name": "start_timer", "arguments": {"minutes": 10, "label": "tea"}}}]}],
        [{"content": "Started a 10 minute tea timer ☕"}],
    ])
    m = _ai(fake_app, client)
    chat = m.send(None, "set a 10 min tea timer")["chat_id"]
    assert wait_for(lambda: not m._busy.locked() and len(client.requests) == 2)
    timers = fake_app.modules.get("timers").snapshot()["timers"]
    assert len(timers) == 1 and timers[0]["duration"] == 600 and timers[0]["label"] == "tea"
    last = m.get_chat(chat)["messages"][-1]
    assert last["chips"] == ["⏱ 10 min timer"]
    tool_msg = client.requests[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and "timer started" in tool_msg["content"]


def test_ai_unknown_tool_and_bad_args_are_safe(fake_app):
    client = FakeOllama([
        [{"tool_calls": [{"function": {"name": "run_shell", "arguments": {"cmd": "del C:\\"}}},
                         {"function": {"name": "start_timer", "arguments": {"minutes": "abc", "evil": 1}}}]}],
        [{"content": "Sorry!"}],
    ])
    m = _ai(fake_app, client)
    chat = m.send(None, "do bad things")["chat_id"]
    assert wait_for(lambda: not m._busy.locked() and len(client.requests) == 2)
    chips = m.get_chat(chat)["messages"][-1]["chips"]
    assert chips[0].startswith("❓") and "failed" in chips[1]
    assert fake_app.modules.get("timers").snapshot()["timers"] == []


def test_ai_destructive_tool_asks_first(fake_app):
    client = FakeOllama([
        [{"tool_calls": [{"function": {"name": "delete_todo", "arguments": {"id": 1}}}]}],
        [{"content": "Okay, I left it."}],
        [{"tool_calls": [{"function": {"name": "delete_todo", "arguments": {"id": 1}}}]}],
        [{"content": "Deleted!"}],
    ])
    m = _ai(fake_app, client)
    notes = fake_app.modules.get("notes")
    notes.add_todo("keep me")
    chat = m.send(None, "delete my todo")["chat_id"]
    assert wait_for(lambda: m._confirms)                    # waiting for the user
    rid = next(iter(m._confirms))
    assert fake_app.emitted("ai:confirm")["question"] == "Delete to-do #1?"
    m.answer_confirm(rid, False)
    assert wait_for(lambda: not m._busy.locked())
    assert len(notes.open_todos()) == 1                       # declined -> nothing deleted
    m.send(chat, "ok really delete it")
    assert wait_for(lambda: m._confirms)
    m.answer_confirm(next(iter(m._confirms)), True)
    assert wait_for(lambda: not m._busy.locked() and not notes.open_todos())


def test_ai_offline_and_no_model(fake_app):
    client = FakeOllama([], models=[])
    client.down = True
    m = AIModule(fake_app, client=client)
    fake_app.modules.register(m)
    m.start()
    assert wait_for(lambda: m.status.get("running") is False)
    with pytest.raises(ValueError, match="Ollama isn't running"):
        m.send(None, "hi")
    client.down = False
    m.refresh_status()
    with pytest.raises(ValueError, match="No model"):
        m.send(None, "hi")


def test_ai_pull_only_recommended(fake_app):
    m = AIModule(fake_app, client=FakeOllama([]))
    fake_app.modules.register(m)
    m.start()
    with pytest.raises(ValueError):
        m.pull("some-random/model-from-the-internet")
    m.pull(RECOMMENDED[0]["name"])
    assert wait_for(lambda: m.pull_state and m.pull_state["done"])


def test_ollama_client_is_localhost_only():
    assert OLLAMA.startswith("http://127.0.0.1:")
    assert OllamaClient().base == OLLAMA


def test_tool_specs_are_valid_json_schema():
    class A:
        pass
    specs = AiTools(A()).specs()
    for s in specs:
        params = s["function"]["parameters"]
        assert params["type"] == "object"
        for prop in params["properties"].values():
            assert "optional" not in prop and prop["type"] in ("string", "number", "integer", "boolean")
        assert set(params["required"]) <= set(params["properties"])
    names = {s["function"]["name"] for s in specs}
    assert {"media_control", "start_timer", "start_pomodoro", "start_sleep_timer", "add_deadline", "add_note",
            "get_next_class", "get_system_stats", "set_music_volume"} <= names
