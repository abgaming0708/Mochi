"""
gemini.py - optional: Google's Gemini as a helper for harder requests.

OFF until you switch it on in Settings and paste your own key. What goes to Google:
  * the TEXT of what you say to Mochi, and of typed requests that Mochi can't handle
    itself, plus the last few requests Gemini answered (so "and make it louder" makes sense),
  * the list of actions Mochi offers, and what those actions reported back.
What never goes there: your voice, your key anywhere but in Google's own header, your name,
older chats with the local AI, anything that looks like a password or card number, and - unless
you allow it - your timetable, deadlines and to-dos.

The key is kept in Windows Credential Manager ("Mochi/Gemini"). It's never shown again,
logged, or written to a file.

This file only knows how to talk to Google. Which actions Gemini may use, and asking you
before important ones, is decided in ai.py.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any

import requests

from . import credstore

BASE = "https://generativelanguage.googleapis.com/v1beta/models"     # fixed on purpose: no setting for another address
# A test profile (MOCHI_HOME) must never touch your real key.
CRED_TARGET = "Mochi/Gemini" + ("-test" if os.environ.get("MOCHI_HOME") else "")
MODELS = {"gemini-helium": "Smart (Gemini Helium)", "gemini-3.5-flash-lite": "Fast (Gemini 3.5 Flash-Lite)"}
DEFAULT_MODEL = "gemini-helium"
TIMEOUT = (5, 40)            # seconds to connect, to answer
SPOKEN_TIMEOUT = (4, 14)     # you're waiting for a voice: try the other model sooner
KEEP = 6                     # remembered requests per chat
FORGET_AFTER = 30 * 60       # ...and for how long


class GeminiError(Exception):
    """The message is a full sentence for the user. `other_model`: worth asking the other Gemini model?"""

    def __init__(self, message: str, other_model: bool = False) -> None:
        super().__init__(message)
        self.other_model = other_model


def clean_key(key: Any) -> str:
    key = str(key or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._\-]{20,300}", key):
        raise ValueError("That doesn't look like a Gemini key. Copy the whole key from Google AI Studio.")
    return key


_SECRET = re.compile(
    r"\b(?:pass ?(?:word|code|phrase)|pin(?: code| number)?|cvv|otp|(?:security|verification|login) code|(?:api|secret) key)\b"
    r"[^.?!]{0,30}?(?:\bis\b|\bare\b|[:=])\s*\S"
    r"|(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)", re.I)          # card, bank account and ID card numbers


def looks_secret(text: str) -> bool:
    """A safety net, not a promise: it catches the obvious "my password is ..." and long numbers."""
    return bool(_SECRET.search(text))


def without_paths(text: str) -> str:
    """Error messages can hold file paths, and those hold your Windows user name."""
    return re.sub(r"[A-Za-z]:[\\/][^'\"\n]*", "(a file)", text)


def explain(status: int, data: Any) -> str:
    """Google's error -> something useful. Never repeats Google's text, it could quote the request."""
    error = data.get("error") if isinstance(data, dict) else None
    detail = str((error or {}).get("message", "")) if isinstance(error, dict) else ""
    if status == 429:
        return "Gemini's free limit is used up for now."
    if status == 401 or "api key" in detail.lower():
        return "Google didn't accept the Gemini key. A new key can need a minute before it works."
    if status == 403:
        return "Google refused this Gemini key. Google AI Studio shows what your project still needs."
    if "location" in detail.lower():
        return "Gemini isn't available where you are."
    if status == 404:
        return "This Gemini model isn't available any more. Pick the other one in Settings."
    if status >= 500:
        return "Gemini is overloaded right now."
    return f"Gemini couldn't handle that request (error {status})."


def declarations(specs: list[dict]) -> list[dict]:
    """Mochi's tool list (Ollama's format) -> Gemini's format."""
    out = []
    for s in specs:
        f = dict(s["function"])
        if not f["parameters"]["properties"]:
            f.pop("parameters")              # "no parameters" is said by leaving it out
        out.append(f)
    return out


def text_of(content: dict) -> str:
    return "".join(p.get("text", "") for p in content.get("parts", []) if not p.get("thought")).strip()


def calls_of(content: dict) -> list[dict]:
    return [p["functionCall"] for p in content.get("parts", []) if p.get("functionCall")]


def result_part(call: dict, response: dict) -> dict:
    part = {"name": call.get("name", ""), "response": response}
    if call.get("id"):
        part["id"] = call["id"]
    return {"functionResponse": part}


class GeminiClient:
    def __init__(self, store: Any = credstore, http: Any = None) -> None:
        self.store = store
        self.http = http or requests

    # ---------------------------------------------------------------- key
    @property
    def has_key(self) -> bool:
        return bool(self.store.load(CRED_TARGET))

    def save_key(self, key: str) -> None:
        """Try the key with Google first (this sends nothing of yours), then keep it."""
        key = clean_key(key)
        self._request("GET", f"{BASE}?pageSize=1", key)
        self.store.save(CRED_TARGET, key)

    def forget_key(self) -> None:
        self.store.delete(CRED_TARGET)

    # ---------------------------------------------------------------- talk
    def _request(self, method: str, url: str, key: str, body: dict | None = None, timeout: tuple = TIMEOUT) -> dict:
        try:
            # No redirects: the key must not follow one to another server.
            r = self.http.request(method, url, headers={"x-goog-api-key": key}, json=body, timeout=timeout, allow_redirects=False)
        except requests.Timeout:
            raise GeminiError("Gemini took too long to answer.", other_model=True) from None
        except requests.RequestException:
            raise GeminiError("I can't reach Gemini. Are you online?") from None
        try:
            data = r.json()
        except ValueError:
            data = None
        if r.status_code != 200:
            raise GeminiError(explain(r.status_code, data), other_model=r.status_code in (404, 429) or r.status_code >= 500)
        if not isinstance(data, dict):
            raise GeminiError("Gemini sent an answer I couldn't read.")
        return data

    def ask(self, model: str, system: str, contents: list[dict], tools: list[dict], spoken: bool = False) -> dict:
        """One step. Returns Gemini's content exactly as received: it holds "thought signatures"
        that Google wants back unchanged with the results of the actions."""
        key = self.store.load(CRED_TARGET)
        if not key:
            raise GeminiError("There's no Gemini key yet.")
        data = self._request("POST", f"{BASE}/{model}:generateContent", key, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "tools": [{"functionDeclarations": tools}],
            "generationConfig": {"thinkingConfig": {"thinkingLevel": "minimal" if spoken else "low"}},
        }, SPOKEN_TIMEOUT if spoken else TIMEOUT)
        candidates = data.get("candidates") or []
        content = candidates[0].get("content") if candidates else None
        if not content or not (text_of(content) or calls_of(content)):
            raise GeminiError("Gemini didn't want to answer that.")
        content.setdefault("role", "model")
        return content


class Memory:
    """The last few exchanges with Gemini, per chat. In memory only: gone when Mochi closes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chats: dict[int, tuple[float, list[list[dict]]]] = {}

    def recall(self, chat_id: int) -> list[dict]:
        with self._lock:
            when, turns = self._chats.get(chat_id, (0.0, []))
            if time.monotonic() - when > FORGET_AFTER:
                self._chats.pop(chat_id, None)
                return []
            return [content for turn in turns for content in turn]

    def remember(self, chat_id: int, turn: list[dict]) -> None:
        with self._lock:
            _when, turns = self._chats.get(chat_id, (0.0, []))
            self._chats[chat_id] = (time.monotonic(), (turns + [turn])[-KEEP:])

    def clear(self, chat_id: int | None = None) -> None:
        with self._lock:
            if chat_id is None:
                self._chats.clear()
            else:
                self._chats.pop(chat_id, None)
