"""
ai.py - Mochi's AI assistant, powered by Ollama on THIS computer
(and, only if you switch it on, by Google's Gemini: see "Gemini" below).

Privacy & safety
  * Talks to Ollama at 127.0.0.1:11434. There is no setting for another host.
    With Gemini off (the default) nothing you type can go to a cloud service.
  * The model can only use the tools listed in AiTools below. Each tool is a
    small Python function with checked arguments; the model can't run
    commands, open files or reach anything else.
  * Tools that delete data or change system settings (`confirm=True`) pause
    and ask you first. No answer within 2 minutes = "no".

Flow of one message
  1. Your message + recent history + the tool list go to /api/chat (streaming).
  2. Text is streamed to the UI as it arrives.
  3. If the model asks for tools, Mochi runs them (asking you first when
     needed), shows a chip for each, sends the results back and lets the
     model finish its answer. At most 5 rounds, so it can't loop forever.

Gemini (optional, gemini.py)
  1. What you SAY goes to Gemini as text (voice.py), with the same tools and the same Yes / No
     questions. Only questions about your classes, deadlines and to-dos are answered right here.
  2. What you TYPE is done right here if it's an everyday command ("pause", "10 minute timer");
     the rest goes to Gemini.
  3. Timetable, deadlines and to-dos: Gemini may ask Mochi to SHOW them, but Mochi answers
     that part itself and Gemini only hears "shown" (unless you allow sharing in Settings).
  4. If Gemini can't be reached or the free limit is used up, this PC takes over: everyday
     commands first, then the local AI. The same goes for text that looks like a password.
"""

from __future__ import annotations

import json
import re
import os
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

import requests

from . import gemini, winclip
from .logger import get_logger
from .modules import FeatureModule
from .person import call_me

log = get_logger("ai")

OLLAMA = "http://127.0.0.1:11434"
MAX_TOOL_ROUNDS = 5
HISTORY = 20
CONFIRM_TIMEOUT = 120
RECOMMENDED = [
    {"name": "qwen3:4b", "size": "2.5 GB", "why": "Best all-rounder for a graphics card with 6 GB, good at using Mochi's tools"},
    {"name": "llama3.2:3b", "size": "2.0 GB", "why": "Very fast and light, decent tool use"},
    {"name": "qwen3:8b", "size": "5.2 GB", "why": "Smarter, just fits in 6 GB of graphics memory (slower)"},
]


class OllamaError(Exception):
    pass


class OllamaClient:
    """Minimal client for the local Ollama REST API (only what Mochi needs)."""

    def __init__(self, base: str = OLLAMA, session: Any = None) -> None:
        self.base = base
        self.http = session or requests.Session()

    def tags(self) -> list[dict]:
        r = self.http.get(f"{self.base}/api/tags", timeout=2.5)
        r.raise_for_status()
        return r.json().get("models", [])

    def chat_stream(self, model: str, messages: list[dict], tools: list[dict] | None,
                    think: bool | None, cancel: threading.Event) -> Iterator[dict]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
        if tools:
            payload["tools"] = tools
        if think is not None:
            payload["think"] = think
        with self.http.post(f"{self.base}/api/chat", json=payload, stream=True, timeout=(5, 180)) as r:
            if r.status_code >= 400:
                try:
                    detail = r.json().get("error", r.text)
                except Exception:
                    detail = r.text
                raise OllamaError(detail[:300])
            for line in r.iter_lines():
                if cancel.is_set():
                    return
                if not line:
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise OllamaError(chunk["error"])
                yield chunk

    def pull(self, name: str, on_progress: Callable[[dict], None], cancel: threading.Event) -> None:
        with self.http.post(f"{self.base}/api/pull", json={"model": name, "stream": True}, stream=True,
                            timeout=(5, 600)) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if cancel.is_set():
                    return
                if line:
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise OllamaError(chunk["error"])
                    on_progress(chunk)


# --------------------------------------------------------------------------- #
# Tools the model may use
# --------------------------------------------------------------------------- #
class Tool:
    def __init__(self, name: str, description: str, params: dict, run: Callable[..., Any],
                 chip: Callable[[dict], str], confirm: Callable[[dict], str] | None = None) -> None:
        self.name, self.description, self.params, self.run, self.chip, self.confirm = name, description, params, run, chip, confirm

    def spec(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object",
                           "properties": {k: {kk: vv for kk, vv in v.items() if kk != "optional"} for k, v in self.params.items()},
                           "required": [k for k, v in self.params.items() if not v.get("optional")]}}}


def _ok(_result: Any, message: str) -> str:
    """Run-then-report: tool lambdas call an action, then tell the model what happened."""
    return message


def _p(type_: str, desc: str, optional: bool = False, **extra) -> dict:
    d = {"type": type_, "description": desc, **extra}
    if optional:
        d["optional"] = True
    return d


NO_MEMORY = "The backup AI on this PC needs more free memory than there is, so please try again in a moment."


def friendly_error(detail: str) -> str:
    """Ollama's crash reports are for developers. By far the most common cause is a full memory."""
    if re.search(r"unable to allocate|out of memory|more system memory|failed to load model|CUDA error|process has terminated", detail, re.I):
        return "There isn't enough free memory for this AI model right now. Close some apps, or choose a smaller model in the AI tab."
    return f"Something went wrong: {detail}"


# Added to the system prompt when the question was spoken (voice.py reads the answer aloud).
SPOKEN = (" The user is TALKING to you and your answer is read aloud: answer in one or two short, natural sentences. "
          "No markdown, lists or emoji. Their words come from speech recognition, so expect small mishearings.")


# Tools that read your private lists -> the voice command that says the same thing locally.
PRIVATE_TOOLS = {"get_next_class": "next_class", "list_deadlines": "deadlines", "list_todos": "todos"}
SEARCH = {"google": "https://www.google.com/search?q=", "youtube": "https://www.youtube.com/results?search_query=",
          "youtube_music": "https://music.youtube.com/search?q="}


class AiTools:
    """Every action the assistant can take. Nothing else is reachable."""

    def __init__(self, app) -> None:
        self.app = app
        self.tools = {t.name: t for t in self._build()}

    def _mod(self, name: str, action: str, **args):
        return self.app.modules.call(name, action, args)

    def _build(self) -> list[Tool]:
        app = self.app
        return [
            Tool("media_control", "Play/pause, skip to the next song or go back to the previous song.",
                 {"action": _p("string", "play_pause, next or previous", enum=["play_pause", "next", "previous"])},
                 lambda action: app.media_action({"play_pause": "play_pause", "next": "next", "previous": "previous"}[action]) or "done",
                 lambda a: {"play_pause": "⏯ Play/pause", "next": "⏭ Next song", "previous": "⏮ Previous song"}.get(a.get("action"), "🎵 Music")),
            Tool("play_song", "Find a song, artist or video on YouTube and play it. Use this whenever the user names what to play, "
                 "also for 'search YouTube for ... and play it'. It can't pick songs on Spotify.",
                 {"query": _p("string", "song and artist, e.g. Shape of You Ed Sheeran")},
                 lambda query: self._say("song_request", query=query), lambda a: f"▶ {a.get('query')}"),
            Tool("play_music", "Start or resume music when no song or artist is named. Use this for 'play', never media_control.",
                 {"source": _p("string", "only if the user names one", optional=True, enum=["spotify", "youtube"])},
                 self._play, lambda a: "▶ Play" + (f" {a['source'].title()}" if a.get("source") else "")),
            Tool("pause_music", "Pause the music. Use this for 'pause' or 'stop the music', never media_control.", {},
                 self._pause, lambda a: "⏸ Pause"),
            Tool("open_app", "Open an app that's installed on this PC, by its name.",
                 {"name": _p("string", "app name, e.g. Notepad")}, self._open_app, lambda a: f"🚀 Open {a.get('name')}"),
            Tool("web_search", "Open search results in the user's browser. It only shows results: to play a song use play_song.",
                 {"query": _p("string", "what to search for"), "where": _p("string", "which site", optional=True, enum=list(SEARCH))},
                 self._search, lambda a: f"🔎 {a.get('query')}"),
            Tool("set_alarm", "Set a one-time alarm for a clock time. For 'in 20 minutes' use start_timer instead.",
                 {"hour": _p("integer", "0-23"), "minute": _p("integer", "0-59"), "label": _p("string", "what it's for", optional=True)},
                 lambda hour, minute, label="": _ok(self._mod("timers", "add_alarm", hour=hour, minute=minute, label=label),
                                                    f"alarm set for {int(hour):02}:{int(minute):02}"),
                 lambda a: f"⏰ Alarm {a.get('hour')}:{str(a.get('minute')).zfill(2)}"),
            Tool("change_volume", "Make the music louder or quieter than it is now.",
                 {"change": _p("integer", "percent to add, e.g. 15 or -15")},
                 lambda change: self._say("volume", change=int(change)), lambda a: f"🔊 {a.get('change')}%"),
            Tool("cancel_timers", "Cancel all running timers.", {}, lambda: self._say("cancel_timers"), lambda a: "⏱ Timers cancelled"),
            Tool("get_time_left", "How long the running timer still has.", {}, lambda: self._say("timer_left"), lambda a: "⏱ Time left"),
            Tool("stop_pomodoro", "Stop the pomodoro session.", {}, lambda: self._say("pomodoro", on=False), lambda a: "🍅 Pomodoro stopped"),
            Tool("open_mochi_page", "Open Mochi's own window on a page.",
                 {"page": _p("string", "which page", enum=["home", "music", "focus", "tools", "cyber", "ai", "settings"])},
                 lambda page: self._say("open", page=page), lambda a: f"🍡 Open {a.get('page')}"),
            Tool("get_current_song", "What's playing right now (title, artist, app).", {},
                 lambda: {k: (app.media.state if app.media else {}).get(k) for k in ("status", "title", "artist", "source")},
                 lambda a: "🎵 Checked the song"),
            Tool("set_music_volume", "Set the volume of the app that's playing music, 0-100.",
                 {"level": _p("integer", "volume 0-100")},
                 lambda level: _ok(app.set_volume(max(0, min(100, int(level))) / 100), f"volume {int(level)}%"),
                 lambda a: f"🔊 Volume {a.get('level')}%"),
            Tool("start_timer", "Start a countdown timer.",
                 {"minutes": _p("number", "length in minutes"), "label": _p("string", "what it's for", optional=True)},
                 lambda minutes, label="": _ok(self._mod("timers", "start_timer", seconds=float(minutes) * 60, label=label), f"timer started for {minutes} min"),
                 lambda a: f"⏱ {a.get('minutes')} min timer"),
            Tool("start_pomodoro", "Start a pomodoro focus session.", {},
                 lambda: _ok(self._mod("pomodoro", "start"), "pomodoro started"), lambda a: "🍅 Pomodoro started"),
            Tool("start_sleep_timer", "Fade out and pause the music after some minutes, or at the end of the current song.",
                 {"minutes": _p("number", "minutes until pause", optional=True),
                  "end_of_song": _p("boolean", "pause when this song ends", optional=True)},
                 lambda minutes=None, end_of_song=False: _ok(self._mod("timers", "start_sleep", minutes=minutes, end_of_song=bool(end_of_song)), "sleep timer set"),
                 lambda a: "🌙 Sleep timer" + (" (end of song)" if a.get("end_of_song") else f" {a.get('minutes')} min")),
            Tool("add_deadline", "Add an assignment/viva/exam deadline.",
                 {"title": _p("string", "what is due"), "due": _p("string", "due date-time in ISO format, e.g. 2026-12-24T23:59"),
                  "subject": _p("string", "subject", optional=True),
                  "kind": _p("string", "assignment, viva, exam, quiz or other", optional=True),
                  "priority": _p("integer", "1 high, 2 normal, 3 low", optional=True)},
                 lambda title, due, subject="", kind="assignment", priority=2: _ok(self._mod(
                     "student", "add_deadline", title=title, due=due, subject=subject, kind=kind, priority=priority), "deadline added"),
                 lambda a: f"📌 Deadline: {a.get('title')}"),
            Tool("list_deadlines", "List upcoming deadlines.", {},
                 lambda: [{"title": d["title"], "subject": d["subject"], "due": datetime.fromtimestamp(d["due"] / 1000).isoformat(timespec="minutes")}
                          for d in (app.modules.get("student").snapshot()["deadlines"] if app.modules.get("student").running else []) if not d["done"]][:10],
                 lambda a: "📋 Read deadlines"),
            Tool("get_next_class", "The next (or current) class from the timetable.", {},
                 lambda: self._next_class(), lambda a: "📚 Checked your timetable"),
            Tool("add_note", "Save a note (markdown).",
                 {"title": _p("string", "short title"), "body": _p("string", "the note text")},
                 lambda title, body: _ok(self._mod("notes", "add_note", title=title, body=body), "note saved"),
                 lambda a: f"📝 Note: {a.get('title')}"),
            Tool("add_todo", "Add a to-do item, optionally with a due date-time (ISO).",
                 {"text": _p("string", "the task"), "due": _p("string", "ISO date-time", optional=True)},
                 lambda text, due=None: _ok(self._mod("notes", "add_todo", text=text, due=due), "to-do added"),
                 lambda a: f"✅ To-do: {a.get('text')}"),
            Tool("list_todos", "List open to-dos with their ids.", {},
                 lambda: app.modules.get("notes").open_todos() if app.modules.get("notes").running else [],
                 lambda a: "📋 Read to-dos"),
            Tool("delete_todo", "Delete a to-do by id (asks the user first).",
                 {"id": _p("integer", "to-do id from list_todos")},
                 lambda id: _ok(self._mod("notes", "delete_todo", id=int(id)), "deleted"),
                 lambda a: f"🗑 Deleted to-do #{a.get('id')}",
                 confirm=lambda a: f"Delete to-do #{a.get('id')}?"),
            Tool("get_system_stats", "CPU, RAM, GPU and battery right now.", {},
                 lambda: self._mod("sysmon", "stats"), lambda a: "📈 Read system stats"),
            Tool("set_dark_mode", "Switch Windows to dark or light mode (asks the user first).",
                 {"dark": _p("boolean", "true = dark mode, false = light mode")},
                 lambda dark: _ok(self._mod("quick", "set_dark", dark=bool(dark)), "done"),
                 lambda a: "🌗 " + ("Dark mode" if a.get("dark") else "Light mode"),
                 confirm=lambda a: f"Switch Windows to {'dark' if a.get('dark') else 'light'} mode?"),
            Tool("set_brightness", "Set screen brightness 0-100 (asks the user first).",
                 {"level": _p("integer", "brightness 0-100")},
                 lambda level: self._mod("quick", "set_brightness", value=int(level)) or "done",
                 lambda a: f"🔆 Brightness {a.get('level')}%",
                 confirm=lambda a: f"Set screen brightness to {a.get('level')}%?"),
            Tool("start_focus_session", "Start a focus session that blocks distracting sites (asks the user first; Windows will also ask for admin).",
                 {"minutes": _p("number", "length in minutes")},
                 lambda minutes: _ok(self._mod("focus", "start", minutes=float(minutes)), "focus session started"),
                 lambda a: f"🎯 Focus {a.get('minutes')} min",
                 confirm=lambda a: f"Start a {a.get('minutes')}-minute focus session and block distracting sites?"),
        ]

    def _say(self, command: str, **args) -> str:
        """The same command you can speak; it answers with what happened."""
        return self.app.modules.get("voice").do(command, **args)

    def _play(self, source: str | None = None) -> str:
        if source:
            self.app.player.start(source)
        elif self.app.media and self.app.media.state.get("status") == "playing":
            return "already playing"
        else:
            self.app.media_action("play_pause")
        return "starting"

    def _pause(self) -> str:
        if not self.app.media or self.app.media.state.get("status") != "playing":
            return "nothing is playing"
        self.app.media_action("play_pause")
        return "paused"

    def _open_app(self, name: str) -> str:
        """Only things in your Start menu. Never files, never a path or a command."""
        launcher, want = self.app.modules.get("launcher"), str(name).strip().lower()
        if not want or not launcher or not launcher.running:
            raise ValueError("The launcher is switched off in Settings" if want else "Which app?")
        apps = [e for e in launcher.entries if e["kind"] in ("app", "store")]
        for fits in (lambda n: n == want, lambda n: n.startswith(want), lambda n: want in n):
            found = sorted((e for e in apps if fits(e["name"].lower())), key=lambda e: len(e["name"]))
            if found:
                launcher.open(found[0]["id"])
                return f"opened {found[0]['name']}"
        raise ValueError("There's no app with that name on this PC")

    @staticmethod
    def _search(query: str, where: str = "google") -> str:
        import webbrowser
        from urllib.parse import quote_plus

        webbrowser.open(SEARCH[where if where in SEARCH else "google"] + quote_plus(str(query)[:300]))
        return "results are open in the browser"

    def _next_class(self):
        m = self.app.modules.get("student")
        nc = m.get_next_class() if m and m.running else None
        if not nc:
            return "No classes in the timetable this week."
        start = datetime.fromtimestamp(nc["starts_at"] / 1000)
        return {"subject": nc["subject"], "room": nc["room"], "starts": start.strftime("%a %H:%M"), "ongoing": nc["ongoing"]}

    def specs(self) -> list[dict]:
        return [t.spec() for t in self.tools.values()]


# --------------------------------------------------------------------------- #
# The module
# --------------------------------------------------------------------------- #
class AIModule(FeatureModule):
    name = "ai"
    title = "AI assistant"
    description = "Answers questions and controls Mochi for you, on this PC (Gemini is optional)"

    def __init__(self, app, client: OllamaClient | None = None, gemini_client: gemini.GeminiClient | None = None) -> None:
        super().__init__(app)
        self.gemini = gemini_client or gemini.GeminiClient()
        self.memory = gemini.Memory()
        self._no_memory_until = 0.0
        self.clip = winclip
        self.client = client or OllamaClient()
        self.tools = AiTools(app)
        self.status: dict[str, Any] = {"running": False, "installed": False, "models": []}
        self._cancel = threading.Event()
        self._busy = threading.Lock()
        self._confirms: dict[str, dict] = {}
        self.pull_state: dict | None = None

    def on_start(self) -> None:
        self.spawn(self.refresh_status, "ai-status")

    def on_stop(self) -> None:
        self._cancel.set()
        for c in self._confirms.values():
            c["event"].set()

    @property
    def actions(self):
        return {"status": self.refresh_status, "set_model": self.set_model, "send": self.send, "cancel": self.cancel,
                "confirm": self.answer_confirm, "new_chat": self.new_chat, "get_chat": self.get_chat,
                "delete_chat": self.delete_chat, "start_ollama": self.start_ollama, "pull": self.pull,
                "quick_chat": self.quick_chat, "set_gemini": self.set_gemini, "save_gemini_key": self.save_gemini_key,
                "paste_gemini_key": self.paste_gemini_key,
                "forget_gemini_key": self.forget_gemini_key}

    def quick_chat(self) -> dict:
        """The one chat used by the Ctrl+Alt+A popup (created the first time)."""
        cid = self.db.kv_get("ai_quick_chat")
        if not cid or not self.db.one("SELECT 1 FROM chats WHERE id=?", (cid,)):
            cid = self.new_chat("Quick ask")["id"]
            self.db.kv_set("ai_quick_chat", cid)
        return {"id": cid}

    # ------------------------------------------------------------- status
    @staticmethod
    def ollama_exe() -> Path | None:
        p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
        return p if p.exists() else None

    def refresh_status(self) -> dict:
        try:
            models = self.client.tags()
            self.status = {"running": True, "installed": True, "models": [
                {"name": m["name"], "size": m.get("size", 0), "params": (m.get("details") or {}).get("parameter_size", ""),
                 "tools": "tools" in (m.get("capabilities") or ["tools"]), "thinking": "thinking" in (m.get("capabilities") or [])}
                for m in models]}
        except Exception:
            self.status = {"running": False, "installed": self.ollama_exe() is not None, "models": []}
        names = [m["name"] for m in self.status["models"]]
        if names and self.model() not in names:
            self.app.settings.update({"ai_model": names[0]})
        self.push()
        return self.status

    def model(self) -> str:
        return self.app.settings.get("ai_model") or ""

    def set_model(self, name: str) -> None:
        if name not in [m["name"] for m in self.status["models"]]:
            raise ValueError("That model isn't installed")
        self.app.settings.update({"ai_model": name})
        self.push()

    def start_ollama(self) -> None:
        exe = self.ollama_exe()
        if not exe:
            raise ValueError("Ollama isn't installed yet")
        os.startfile(exe)  # noqa: S606 - the user's own Ollama install
        threading.Timer(4, lambda: self.spawn(self.refresh_status)).start()

    def pull(self, name: str) -> None:
        """Download a recommended model (only names from the recommendation list)."""
        if name not in [r["name"] for r in RECOMMENDED]:
            raise ValueError("Only the recommended models can be downloaded from here")
        if self.pull_state and not self.pull_state.get("done"):
            raise ValueError("A download is already running")
        self.pull_state = {"name": name, "status": "starting", "completed": 0, "total": 0, "done": False}
        cancel = self._cancel

        def work():
            try:
                def progress(c):
                    self.pull_state.update(status=c.get("status", ""), completed=c.get("completed", self.pull_state["completed"]),
                                           total=c.get("total", self.pull_state["total"]))
                    self.app.bridge.emit("ai:pull", self.pull_state)
                self.client.pull(name, progress, cancel)
                self.pull_state.update(done=True, status="ready")
                self.refresh_status()
                self.notify("🤖 Model ready", f"{name} is installed. Say hi in the AI tab!")
            except Exception as e:
                self.pull_state.update(done=True, status=f"failed: {e}")
            self.app.bridge.emit("ai:pull", self.pull_state)

        self.spawn(work, "ai-pull")

    # -------------------------------------------------------------- chats
    def new_chat(self, title: str = "New chat") -> dict:
        now = time.time()
        cid = self.db.execute("INSERT INTO chats(title, created, updated) VALUES(?,?,?)", (str(title)[:60], now, now))
        self.push()
        return {"id": cid}

    def delete_chat(self, id: int) -> None:
        self.memory.clear(int(id))
        self.db.execute("DELETE FROM chat_messages WHERE chat_id=?", (int(id),))
        self.db.execute("DELETE FROM chats WHERE id=?", (int(id),))
        self.push()

    def get_chat(self, id: int) -> dict:
        rows = self.db.query("SELECT id, role, content, chips, created FROM chat_messages WHERE chat_id=? AND role != 'tool' "
                             "ORDER BY id", (int(id),))
        return {"id": int(id), "messages": [{**r, "chips": json.loads(r["chips"] or "[]"), "created": r["created"] * 1000}
                                           for r in rows if r["content"] or r["chips"]]}

    def _save(self, chat_id: int, role: str, content: str = "", tool_calls=None, tool_name=None, chips=None) -> None:
        self.db.execute("INSERT INTO chat_messages(chat_id, role, content, tool_calls, tool_name, chips, created) "
                        "VALUES(?,?,?,?,?,?,?)", (chat_id, role, content, json.dumps(tool_calls) if tool_calls else None,
                                                  tool_name, json.dumps(chips) if chips else None, time.time()))
        self.db.execute("UPDATE chats SET updated=? WHERE id=?", (time.time(), chat_id))

    def _history(self, chat_id: int) -> list[dict]:
        rows = self.db.query("SELECT * FROM (SELECT * FROM chat_messages WHERE chat_id=? ORDER BY id DESC LIMIT ?) ORDER BY id",
                             (chat_id, HISTORY))
        out = []
        for r in rows:
            m: dict[str, Any] = {"role": r["role"], "content": r["content"]}
            if r["tool_calls"]:
                m["tool_calls"] = json.loads(r["tool_calls"])
            if r["tool_name"]:
                m["tool_name"] = r["tool_name"]
            out.append(m)
        while out and out[0]["role"] == "tool":   # never start mid tool-exchange
            out.pop(0)
        return out

    def system_prompt(self) -> str:
        name = call_me(self.app.settings)
        return (f"You are Mochi, a cute, warm and concise desktop companion on {name}'s Windows PC. "
                f"It is {datetime.now():%A %d %B %Y, %H:%M}. Use the provided tools when {name} asks you to do "
                "something Mochi can do (music, timers, pomodoro, sleep timer, deadlines, notes, to-dos, classes, "
                "system stats, dark mode, brightness, focus sessions). Never claim you did something unless a tool "
                "result says so. Reply in short markdown. You run fully offline on this computer.")

    # ------------------------------------------------------------- Gemini
    def gemini_config(self) -> dict:
        cfg = self.app.settings.get("gemini") or {}
        model = cfg.get("model")
        return {"enabled": bool(cfg.get("enabled")) and self.gemini.has_key, "private": bool(cfg.get("private")),
                "model": model if model in gemini.MODELS else gemini.DEFAULT_MODEL}

    @property
    def gemini_on(self) -> bool:
        return self.gemini_config()["enabled"]

    def save_gemini_key(self, key: str) -> dict:
        """Checks the key with Google and keeps it. This doesn't switch Gemini on."""
        try:
            self.gemini.save_key(key)
        except gemini.GeminiError as e:
            raise ValueError(str(e)) from None
        clipboard = self.app.modules.get("clipboard")
        if clipboard:
            clipboard.forget_text(str(key).strip())
        log.info("Gemini key saved")
        self.push()
        return {"has_key": True}             # the page turns Gemini on after this

    def paste_gemini_key(self) -> dict:
        """The Paste button: take the key you copied, then empty the clipboard. The page never sees it."""
        seq, text = self.clip.sequence(), self.clip.get_text()
        if not (text or "").strip():
            raise ValueError("Nothing is copied. Copy the key in Google AI Studio first.")
        saved = self.save_gemini_key(text)
        self.clip.clear_if(seq)
        return saved

    def forget_gemini_key(self) -> None:
        self.gemini.forget_key()
        self.app.settings.update({"gemini": {"enabled": False, "private": False}})
        self.memory.clear()
        log.info("Gemini key removed")
        self.push()

    def set_gemini(self, enabled: bool | None = None, model: str | None = None, private: bool | None = None) -> dict:
        patch: dict[str, Any] = {}
        if enabled is not None:
            if enabled and not self.gemini.has_key:
                raise ValueError("Save your Gemini key first")
            patch["enabled"] = bool(enabled)
        if model is not None:
            if model not in gemini.MODELS:
                raise ValueError("Unknown Gemini model")
            patch["model"] = model
        if private is not None:
            patch["private"] = bool(private)
        self.app.settings.update({"gemini": patch})
        self.memory.clear()                  # e.g. sharing was switched off: forget what was shared
        self.push()
        return self.gemini_config()

    def _gemini_prompt(self, private: bool, spoken: bool) -> str:
        return (f"You are Mochi, a cute, warm and concise companion on the user's Windows PC. It is {datetime.now():%A %d %B %Y, %H:%M}. "
                "Use the functions to do what the user asks; do every part of a request with several parts. Never claim you did "
                "something unless a function result says so. If no function fits, say you can't do that yet."
                + ("" if private else " The user's classes, deadlines and to-dos are private: call the function and the PC shows them "
                                      "to the user. You won't see them, so don't guess or comment on what they say.")
                + (SPOKEN if spoken else " Answer in short markdown."))

    def _on_this_pc(self, text: str) -> str | None:
        """An everyday command needs no AI."""
        voice = self.app.modules.get("voice")
        return voice.command(text) if voice else None

    def _ask_gemini(self, chat_id: int, text: str, cancel: threading.Event, spoken: bool,
                    model: str | None = None) -> gemini.GeminiError | None:
        """None = answered. Otherwise the reason why not; then nothing has been done yet."""
        if gemini.looks_secret(text):
            return gemini.GeminiError("That looks like a password or a private number, so I didn't send it to Gemini.")
        cfg = self.gemini_config()
        tools = gemini.declarations([s for s in self.tools.specs() if cfg["private"] or s["function"]["name"] != "delete_todo"])
        turn: list[dict] = [{"role": "user", "parts": [{"text": text}]}]
        chips, said, acted = ["☁️ Gemini"], [], False
        show = lambda: self.app.bridge.emit("ai:stream", {"chat_id": chat_id, "text": "\n\n".join(said), "chips": chips})
        try:
            for _round in range(MAX_TOOL_ROUNDS):
                content = self.gemini.ask(model or cfg["model"], self._gemini_prompt(cfg["private"], spoken),
                                          self.memory.recall(chat_id) + turn, tools,
                                          spoken)
                if cancel.is_set():
                    break
                turn.append(content)
                if gemini.text_of(content):
                    said.append(gemini.text_of(content))
                calls, results, kept_here = gemini.calls_of(content), [], 0
                if not calls:
                    self.memory.remember(chat_id, turn)
                    break
                for call in calls:
                    if cancel.is_set():
                        break
                    acted, name = True, str(call.get("name", ""))
                    if name in PRIVATE_TOOLS and not cfg["private"]:
                        said.append(self.app.modules.get("voice").do(PRIVATE_TOOLS[name]))
                        result, chip = {"result": "Shown to the user on the PC. You can't see it."}, "🔒 Kept on this PC"
                        kept_here += 1
                    else:
                        result, chip = self._run_tool(chat_id, name, call.get("args") or {}, chips)
                        if "error" in result:
                            result = {"error": gemini.without_paths(str(result["error"]))}
                    chips.append(chip)
                    results.append(gemini.result_part(call, json.loads(json.dumps(result, default=str))))
                    show()
                if cancel.is_set() or kept_here == len(calls):       # you have your answer: no need to report back
                    break
                turn.append({"role": "user", "parts": results})
        except gemini.GeminiError as e:
            if not acted:
                return e
            said.append("That's done, but Gemini stopped answering." if not said else str(e))
        if said or chips[1:]:
            self._save(chat_id, "assistant", "\n\n".join(said) or "Done.", chips=chips)
        return None

    def _local_problem(self) -> str | None:
        """Why the AI on this PC can't answer (None = it can)."""
        if not self.status.get("running"):
            self.refresh_status()
            if not self.status.get("running"):
                return "Ollama isn't running. See the AI tab for how to start it."
        return None if self.model() else "No model installed yet. Pick one from the recommendations."

    # --------------------------------------------------------------- send
    def send(self, chat_id: int | None, text: str, spoken: bool = False) -> dict:
        text = str(text).strip()[:8000]
        if not text:
            raise ValueError("Type a message first")
        problem = None if self.gemini_config()["enabled"] else self._local_problem()
        if problem:
            raise ValueError(problem)
        if not self._busy.acquire(blocking=False):
            raise ValueError("Mochi is still answering the last message")
        if chat_id is None or not self.db.one("SELECT 1 FROM chats WHERE id=?", (int(chat_id),)):
            chat_id = self.new_chat(text[:40])["id"]
        elif self.db.one("SELECT title FROM chats WHERE id=?", (int(chat_id),))["title"] == "New chat":
            self.db.execute("UPDATE chats SET title=? WHERE id=?", (text[:40], int(chat_id)))
        chat_id = int(chat_id)
        self._save(chat_id, "user", text)
        self._cancel = threading.Event()
        self.spawn(lambda: self._converse(chat_id, text, self._cancel, bool(spoken)), "ai-chat")
        self.push()
        return {"chat_id": chat_id}

    def cancel(self) -> None:
        self._cancel.set()

    def _converse(self, chat_id: int, text: str, cancel: threading.Event, spoken: bool = False) -> None:
        """Who answers? With Gemini on: Gemini. This PC does typed everyday commands, and steps in
        when Gemini can't answer. With Gemini off: always the local AI."""
        reason = None
        try:
            chips = []
            if self.gemini_config()["enabled"]:
                here = lambda: self._save(chat_id, "assistant", reply or "Done.", chips=["💻 On this PC"])
                reply = None if spoken else self._on_this_pc(text)
                if reply is not None:
                    return here()
                reason = self._ask_gemini(chat_id, text, cancel, spoken)
                if reason is None or cancel.is_set():
                    return None
                reply = self._on_this_pc(text) if spoken else None
                if reply is not None:                    # e.g. "pause" still works without internet
                    log.info("Gemini didn't answer (%s); done on this PC", reason)
                    return here()
                if reason.other_model:
                    other = next(m for m in gemini.MODELS if m != self.gemini_config()["model"])
                    log.info("Gemini didn't answer (%s); trying %s", reason, other)
                    second = self._ask_gemini(chat_id, text, cancel, spoken, other)
                    if second is None or cancel.is_set():
                        return None
                log.info("Gemini didn't answer (%s); using the local AI", reason)
                problem = self._local_problem()
                if not problem and time.monotonic() < self._no_memory_until:
                    problem = NO_MEMORY          # it failed a moment ago: don't make you wait for that again
                if problem:
                    return self._save(chat_id, "assistant", f"😿 {reason} {problem}")
                chips.append(f"💻 On this PC: {reason}")
            self._ask_local(chat_id, cancel, spoken, chips)
        except Exception as e:
            log.exception("AI conversation failed")
            problem = friendly_error(str(e))
            if reason and "memory" in problem:
                self._no_memory_until = time.monotonic() + 1800
                problem = NO_MEMORY
            self._save(chat_id, "assistant", f"😿 {reason or ''} {problem}".replace("  ", " "))
        finally:
            self._busy.release()
            self.app.bridge.emit("ai:done", {"chat_id": chat_id})
            self.push()

    def _ask_local(self, chat_id: int, cancel: threading.Event, spoken: bool, chips: list[str]) -> None:
        full = ""
        try:
            model_info = next((m for m in self.status["models"] if m["name"] == self.model()), {})
            tools = self.tools.specs() if model_info.get("tools", True) else None
            think = False if model_info.get("thinking") else None
            for _round in range(MAX_TOOL_ROUNDS):
                messages = [{"role": "system", "content": self.system_prompt() + (SPOKEN if spoken else "")}] + self._history(chat_id)
                content, calls, last_emit = "", [], 0.0
                for chunk in self.client.chat_stream(self.model(), messages, tools, think, cancel):
                    msg = chunk.get("message") or {}
                    if msg.get("content"):
                        content += msg["content"]
                        if time.time() - last_emit > 0.06:
                            last_emit = time.time()
                            self.app.bridge.emit("ai:stream", {"chat_id": chat_id, "text": full + content, "chips": chips})
                    calls.extend(msg.get("tool_calls") or [])
                full += content
                self._save(chat_id, "assistant", content, tool_calls=calls or None)
                if cancel.is_set() or not calls:
                    break
                for call in calls:
                    fn = call.get("function") or {}
                    result, chip = self._run_tool(chat_id, fn.get("name", ""), fn.get("arguments") or {}, chips)
                    chips.append(chip)
                    self._save(chat_id, "tool", json.dumps(result, default=str)[:4000], tool_name=fn.get("name"))
                    self.app.bridge.emit("ai:stream", {"chat_id": chat_id, "text": full, "chips": chips})
            if chips:   # remember the chips on the final assistant message
                self.db.execute("UPDATE chat_messages SET chips=? WHERE id=(SELECT MAX(id) FROM chat_messages "
                                "WHERE chat_id=? AND role='assistant')", (json.dumps(chips), chat_id))
        except requests.ConnectionError:
            self._save(chat_id, "assistant", "😿 I can't reach Ollama. Is it running?")

    def _run_tool(self, chat_id: int, name: str, args: dict, chips: list[str]) -> tuple[Any, str]:
        tool = self.tools.tools.get(name)
        if tool is None:
            return {"error": f"unknown tool {name}"}, f"❓ Unknown action {name}"
        if not isinstance(args, dict):
            args = {}
        args = {k: v for k, v in args.items() if k in tool.params}   # drop anything unexpected
        try:
            chip = tool.chip(args)
        except Exception:
            chip = f"⚙️ {name}"
        if tool.confirm:
            if not self._ask(chat_id, name, args, tool.confirm(args), chips):
                return {"result": "The user said no. Do not try again."}, f"✋ Skipped: {chip}"
        try:
            result = tool.run(**args)
            log.info("AI tool %s ok", name)   # arguments (e.g. note text) are not logged
            return {"result": result}, chip
        except Exception as e:
            log.info("AI tool %s failed: %s", name, e)
            return {"error": str(e)}, f"⚠️ {chip} failed"

    def _ask(self, chat_id: int, tool: str, args: dict, question: str, chips: list[str]) -> bool:
        rid = uuid.uuid4().hex
        entry = {"event": threading.Event(), "answer": False}
        self._confirms[rid] = entry
        self.app.bridge.emit("ai:confirm", {"id": rid, "chat_id": chat_id, "tool": tool, "args": args, "question": question})
        entry["event"].wait(CONFIRM_TIMEOUT)
        self._confirms.pop(rid, None)
        self.app.bridge.emit("ai:confirm", {"id": rid, "resolved": True})
        return bool(entry["answer"])

    def answer_confirm(self, id: str, approved: bool) -> None:
        entry = self._confirms.get(str(id))
        if entry:
            entry["answer"] = bool(approved)
            entry["event"].set()

    def snapshot(self) -> dict:
        chats = self.db.query("SELECT id, title, updated FROM chats ORDER BY updated DESC LIMIT 50")
        return {"status": self.status, "model": self.model(), "recommended": RECOMMENDED, "pull": self.pull_state,
                "chats": [{**c, "updated": c["updated"] * 1000} for c in chats], "busy": self._busy.locked(),
                "gemini": {**self.gemini_config(), "has_key": self.gemini.has_key, "models": gemini.MODELS}}     # never the key itself
