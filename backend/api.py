"""
api.py - the methods JavaScript can call:  await pywebview.api.play_pause()

pywebview runs each call on a worker thread, so nothing here blocks the UI.
Every method is wrapped so a Python error becomes {"ok": false} in JS instead
of an exception that breaks the page.

Attributes starting with "_" are NOT exposed to JavaScript (pywebview skips them),
which is why the app reference is `self._app`.

Future versions add their features here (e.g. start_timer, pomodoro, ollama_ask)
and in a backend module of their own; the UI pages already exist as placeholders.
"""

from __future__ import annotations

import functools
import os

from . import paths
from .logger import get_logger

log = get_logger("api")


def _safe(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            # SECURITY: only Mochi's own pages may use the API (see MochiApp.pages_trusted)
            if not self._app.pages_trusted():
                log.error("SECURITY: refused api.%s - a Mochi window is not showing a Mochi page", fn.__name__)
                return {"ok": False, "error": "refused"}
            result = fn(self, *args, **kwargs)
            return {"ok": True} if result is None else result
        except Exception as e:
            log.exception("api.%s failed", fn.__name__)
            return {"ok": False, "error": str(e)}

    return wrapper


class Api:
    def __init__(self, app) -> None:
        self._app = app

    # ---------------------------------------------------------------- state
    @_safe
    def page_ready(self, name: str):
        """Called by each page once its JS is loaded. Returns everything it needs."""
        self._app.bridge.mark_ready(name)
        if name == "island":
            self._app.island.page_started()
        return self.get_snapshot(name)

    @_safe
    def get_snapshot(self, name: str | None = None):
        """Events this window hasn't seen yet (all of them right after page_ready)."""
        snap = self._app.bridge.snapshot(name)
        snap["settings"] = self._app.public_settings()
        snap["modules"] = self._app.status.snapshot()
        return snap

    @_safe
    def set_page_active(self, name: str, active: bool):
        self._app.bridge.set_active(name, bool(active))

    # ---------------------------------------------------------------- media
    @_safe
    def play_pause(self):
        self._app.media_action("play_pause")

    @_safe
    def play_source(self, source: str):
        """The Spotify / YouTube buttons: open it if needed, and play."""
        self._app.player.start(str(source))

    @_safe
    def next(self):
        self._app.media_action("next")

    @_safe
    def previous(self):
        self._app.media_action("previous")

    @_safe
    def seek(self, seconds: float):
        self._app.media_action("seek", float(seconds))

    @_safe
    def set_rhythm(self, on: bool):
        """The Music page wants (or no longer wants) the glow that follows the sound."""
        self._app.rhythm.set(bool(on) and bool(self._app.settings.get("rhythm")))

    @_safe
    def set_volume(self, value: float):
        return {"ok": self._app.set_volume(float(value))}

    # ------------------------------------------------------ feature modules
    @_safe
    def module_call(self, module: str, action: str, args: dict | None = None):
        """The one door from JS into v2+ features. Only whitelisted actions are reachable."""
        result = self._app.modules.call(str(module), str(action), args if isinstance(args, dict) else {})
        return {"ok": True, "result": result}

    @_safe
    def set_module_enabled(self, module: str, enabled: bool):
        self._app.modules.set_enabled(str(module), bool(enabled))
        return {"ok": True, "modules": self._app.modules.listing()}

    @_safe
    def list_modules(self):
        return {"ok": True, "modules": self._app.modules.listing()}

    # ------------------------------------------------------------- settings
    @_safe
    def get_settings(self):
        return self._app.public_settings()

    @_safe
    def update_settings(self, patch: dict):
        return self._app.update_settings(patch or {})

    @_safe
    def open_logs(self):
        os.startfile(paths.logs_dir())  # noqa: S606 - opens Explorer on our own folder

    @_safe
    def refresh_home(self):
        self._app.request_data_refresh()

    # ------------------------------------------------- where you are (place.py)
    @_safe
    def place_use_windows(self):
        return self._app.place.use_windows()

    @_safe
    def place_found(self, latitude: float, longitude: float):
        return self._app.place.found(latitude, longitude)

    @_safe
    def place_failed(self):
        return self._app.place.failed()

    @_safe
    def place_search(self, text: str):
        return {"cities": self._app.place.search(text)}

    @_safe
    def place_pick(self, index: int):
        return self._app.place.pick(index)

    @_safe
    def place_windows_settings(self):
        os.startfile("ms-settings:privacy-location")  # noqa: S606 - a fixed page of Windows' own Settings

    # -------------------------------------------------------------- windows
    @_safe
    def minimize(self):
        self._app.minimize_main()

    @_safe
    def toggle_maximize(self):
        self._app.toggle_maximize()

    @_safe
    def toggle_fullscreen(self):
        self._app.toggle_fullscreen()

    @_safe
    def set_window_mode(self, mode: str):
        self._app.set_window_mode(mode)

    @_safe
    def close_to_tray(self):
        self._app.hide_main()

    @_safe
    def toggle_island(self):
        self._app.toggle_island()

    @_safe
    def island_event(self, name: str, data: dict | None = None):
        """Clicks, scrolling, dragging and the current shape, from the island's page."""
        self._app.island.page_event(str(name), data if isinstance(data, dict) else {})

    @_safe
    def show_main(self):
        self._app.show_main()

    @_safe
    def copy_text(self, text: str):
        """Copy plain text (launcher results, hashes...). Capped so a page bug can't fill RAM."""
        from . import winclip

        winclip.set_text(str(text)[:100_000])

    @_safe
    def open_url(self, url: str):
        """Open a link from an AI answer / note in the normal browser (http/https only)."""
        import webbrowser
        from urllib.parse import urlparse

        url = str(url)[:2000]
        if urlparse(url).scheme not in ("http", "https"):
            raise ValueError("Only web links can be opened")
        webbrowser.open(url)

    @_safe
    def open_page(self, page: str):
        """Show the main window on a given tab (used by launcher commands)."""
        if page not in ("home", "music", "focus", "tools", "cyber", "ai", "settings"):
            raise ValueError("unknown page")
        self._app.hide_popup()
        self._app.show_main()
        self._app.main_window.run_js(f"Nav.go('{page}')")

    @_safe
    def popup_open(self, mode: str):
        self._app.open_popup(str(mode))

    @_safe
    def popup_hide(self):
        self._app.hide_popup()

    @_safe
    def quit(self):
        self._app.quit()
