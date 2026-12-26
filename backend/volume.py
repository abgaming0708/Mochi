"""
volume.py - per-app volume with pycaw (Windows Core Audio).

The media session tells us an AppUserModelID like "Spotify.exe" or "Chrome";
Core Audio lists audio sessions per *process*. process_names_for() maps one to
the other. A browser can have several audio sessions (one per tab/process),
so we change all of them together.

COM objects must be used on a thread that called CoInitialize, so all pycaw
work happens on ONE dedicated worker thread.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .logger import get_logger

log = get_logger("volume")

KNOWN = {
    "spotify": {"spotify.exe"},
    "chrome": {"chrome.exe"},
    "msedge": {"msedge.exe"},
    "edge": {"msedge.exe"},
    "firefox": {"firefox.exe"},
    "brave": {"brave.exe"},
    "opera": {"opera.exe"},
    "vivaldi": {"vivaldi.exe"},
}


def process_names_for(app_id: str) -> set[str]:
    low = (app_id or "").lower()
    if not low:
        return set()
    for key, names in KNOWN.items():
        if key in low:
            return set(names)
    tail = low.split("!")[-1].split("\\")[-1]
    return {tail if tail.endswith(".exe") else tail + ".exe"}


def _com_init() -> None:
    import comtypes

    comtypes.CoInitialize()


def _default_sessions() -> list[Any]:
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetAllSessions()


class VolumeService:
    def __init__(self, sessions_provider: Callable[[], list[Any]] = _default_sessions, use_com: bool = True):
        self._sessions = sessions_provider
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="volume",
                                        initializer=_com_init if use_com else None)

    def _matching(self, app_id: str) -> list[Any]:
        wanted = process_names_for(app_id)
        out = []
        for s in self._sessions():
            proc = getattr(s, "Process", None)
            try:
                if proc is not None and proc.name().lower() in wanted:
                    out.append(s)
            except Exception:  # process exited between listing and reading
                continue
        return out

    def _get(self, app_id: str) -> float | None:
        sessions = self._matching(app_id)
        if not sessions:
            return None
        return float(sessions[0].SimpleAudioVolume.GetMasterVolume())

    def _set(self, app_id: str, value: float) -> bool:
        value = min(1.0, max(0.0, float(value)))
        sessions = self._matching(app_id)
        for s in sessions:
            s.SimpleAudioVolume.SetMasterVolume(value, None)
        return bool(sessions)

    # Public API: safe to call from any thread, never raises, short timeouts.
    def get(self, app_id: str) -> float | None:
        try:
            return self._pool.submit(self._get, app_id).result(timeout=2)
        except Exception:
            log.debug("volume get failed", exc_info=True)
            return None

    def set(self, app_id: str, value: float) -> bool:
        try:
            return self._pool.submit(self._set, app_id, value).result(timeout=2)
        except Exception:
            log.debug("volume set failed", exc_info=True)
            return False

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
