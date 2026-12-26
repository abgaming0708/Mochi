"""Shared pytest fixtures and fakes. Nothing here touches the real %APPDATA%,
the registry, the network or Windows media sessions."""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own empty Mochi data folder."""
    monkeypatch.setenv("MOCHI_HOME", str(tmp_path / "MochiHome"))
    return tmp_path / "MochiHome"


def wait_for(predicate, timeout: float = 3.0, interval: float = 0.02) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(interval)
    return False


# --------------------------------------------------------------------------- #
# Fake winrt media objects (shape-compatible with what media.py uses)
# --------------------------------------------------------------------------- #
class _Events:
    """Implements add_<event>/remove_<event> and lets tests fire events."""

    def __init__(self):
        self._handlers: dict[str, dict[int, object]] = {}
        self._next = 0

    def __getattr__(self, name):
        if name.startswith("add_"):
            event = name[4:]

            def add(handler):
                self._next += 1
                self._handlers.setdefault(event, {})[self._next] = handler
                return self._next

            return add
        if name.startswith("remove_"):
            event = name[7:]
            return lambda token: self._handlers.get(event, {}).pop(token, None)
        raise AttributeError(name)

    def fire(self, event):
        for h in list(self._handlers.get(event, {}).values()):
            h(self, None)

    def handler_count(self, event):
        return len(self._handlers.get(event, {}))


class FakeSession(_Events):
    def __init__(self, app_id="Spotify.exe", title="Song A", artist="Artist", status=4, thumbnail=None):
        super().__init__()
        self.source_app_user_model_id = app_id
        self.title, self.artist, self.status, self.thumbnail = title, artist, status, thumbnail
        self.broken = False
        self.commands: list[str] = []

    async def try_get_media_properties_async(self):
        if self.broken:
            raise OSError("RPC server unavailable")
        return SimpleNamespace(title=self.title, artist=self.artist, album_title="", thumbnail=self.thumbnail)

    def get_playback_info(self):
        if self.broken:
            raise OSError("RPC server unavailable")
        return SimpleNamespace(playback_status=self.status)

    def get_timeline_properties(self):
        return SimpleNamespace(position=timedelta(seconds=10), start_time=timedelta(0),
                               end_time=timedelta(seconds=200),
                               last_updated_time=datetime.now(timezone.utc))

    async def try_toggle_play_pause_async(self):
        self.commands.append("toggle")
        self.status = 5 if self.status == 4 else 4
        self.fire("playback_info_changed")
        return True

    async def try_play_async(self):
        self.commands.append("play")
        self.status = 4
        self.fire("playback_info_changed")
        return True

    async def try_pause_async(self):
        self.commands.append("pause")
        self.status = 5
        self.fire("playback_info_changed")
        return True

    async def try_skip_next_async(self):
        self.commands.append("next")
        self.title = self.title + "+"
        self.fire("media_properties_changed")
        return True

    async def try_skip_previous_async(self):
        self.commands.append("previous")
        return True

    async def try_change_playback_position_async(self, ticks):
        self.commands.append(f"seek:{ticks}")
        return True


class FakeManager(_Events):
    def __init__(self, sessions=None):
        super().__init__()
        self.sessions = list(sessions or [])
        self.current = self.sessions[0] if self.sessions else None
        self.broken = False

    def get_current_session(self):
        if self.broken:
            raise OSError("manager is dead")
        return self.current

    def get_sessions(self):
        if self.broken:
            raise OSError("manager is dead")
        return list(self.sessions)

    def switch_to(self, session):
        if session is not None and session not in self.sessions:
            self.sessions.append(session)
        self.current = session
        self.fire("current_session_changed")

    def close(self, session):
        self.sessions.remove(session)
        if self.current is session:
            self.current = self.sessions[0] if self.sessions else None
        self.fire("sessions_changed")
        self.fire("current_session_changed")


def make_factory(*managers):
    """Async factory returning the given managers in order (last one repeats)."""
    calls = {"n": 0}

    async def factory():
        i = min(calls["n"], len(managers) - 1)
        calls["n"] += 1
        await asyncio.sleep(0)
        return managers[i]

    factory.calls = calls
    return factory


# --------------------------------------------------------------------------- #
# A lightweight stand-in for MochiApp, for testing feature modules
# --------------------------------------------------------------------------- #
class FakeNotifier:
    def __init__(self):
        self.toasts, self.chimes = [], 0

    def toast(self, title, body, **kw):
        self.toasts.append((title, body, kw))

    def chime(self, repeat=1):
        self.chimes += repeat


class FakeVolume:
    def __init__(self):
        self.levels = {}

    def get(self, app_id):
        return self.levels.get(app_id)

    def set(self, app_id, value):
        self.levels[app_id] = max(0.0, min(1.0, value))
        return True


class FakeMedia:
    def __init__(self):
        self.state = {"status": "idle", "app_id": "", "position": 0, "duration": 0, "sampled_at": 0}

    def current_app_id(self):
        return self.state.get("app_id", "")


class FakeApp:
    """Has the attributes FeatureModules use: settings, db, bridge, notifier, status, media, volume, modules."""

    def __init__(self, tmp_path):
        from backend.bridge import Bridge
        from backend.db import Database
        from backend.modules import ModuleManager
        from backend.safety import ModuleStatus
        from backend.settings import Settings

        self.settings = Settings(tmp_path / "settings.json")
        self.db = Database(tmp_path / "mochi.db")
        self.bridge = Bridge()
        self.notifier = FakeNotifier()
        self.status = ModuleStatus()
        self.media = FakeMedia()
        self.volume = FakeVolume()
        self.modules = ModuleManager(self)
        self.actions = []

    def media_action(self, action, *args):
        self.actions.append(action)
        if action == "play_pause":
            self.media.state["status"] = "paused" if self.media.state["status"] == "playing" else "playing"

    def emitted(self, event):
        return self.bridge.snapshot().get(event)


@pytest.fixture
def fake_app(tmp_path):
    app = FakeApp(tmp_path)
    yield app
    app.modules.stop_all()
    app.db.close()
