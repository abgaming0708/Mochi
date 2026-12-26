"""
island.py - the Dynamic Island: a floating black capsule at the top of the screen.

Two classes, on purpose:

  IslandModel       WHICH state shows (idle, music, alert...). Pure logic: no windows, no
                    threads, and the time is always passed in - so tests use a fake clock.
  IslandController  The window: transparent, click-through outside the capsule, hidden while
                    something is fullscreen, on the right monitor, restarted if it crashes.

How it fits together
  media / timers / pomodoro --bridge.emit--> controller --> model
  notifications ------------notifier.toast-> controller.offer --> model's alert queue
  cursor position (30x a second) ----------> model.hover
  model.view() ----"island" message--------> frontend/js/island.js draws and animates it

The native window has a FIXED size, big enough for the largest state. Only the shape inside
the page animates, because resizing a real window every frame looks janky.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

from . import winutil
from .logger import get_logger

log = get_logger("island")

TITLE = "Mochi Island"
WINDOW = (460, 236)            # logical px: the largest state + room for shadow and overshoot
HOVER_OPEN = 0.4               # seconds of hovering before it expands
LEAVE_CLOSE = 0.6              # seconds after the mouse leaves before it collapses
ALERT_TIME = 3.0
VOLUME_TIME = 1.2
IDLE_FADE = 5.0
MAX_ALERTS = 12
SNOOZE = 3600                  # "Hide for 1 hour"
SNAP = 28                      # dragged this close to the centre (logical px) = snap back
ALERT_KINDS = ("track", "timer", "battery", "usb", "student", "network")
DEFAULT_ICONS = {"track": "music", "timer": "timer", "battery": "battery", "usb": "usb",
                 "student": "graduation-cap", "network": "router"}


# --------------------------------------------------------------------------- #
# Which live activity matters most
# --------------------------------------------------------------------------- #
def pick_activity(timers: dict | None, pomodoro: dict | None) -> dict | None:
    """Sleep timer > pomodoro > the timer that ends first > stopwatch. Times are epoch ms;
    the page counts down by itself, so nothing has to be sent every second."""
    t = timers if timers and timers.get("enabled") else {}
    p = pomodoro if pomodoro and pomodoro.get("enabled") else {}

    def activity(kind, icon, label, **kw):
        return {"kind": kind, "icon": icon, "label": label, "ends_at": None, "remaining": None,
                "total": None, "started": None, "elapsed": 0, **kw}

    if t.get("sleep"):
        return activity("sleep", "moon", "Sleep timer", ends_at=t["sleep"]["ends_at"])
    if p.get("phase", "idle") != "idle":
        focus = p["phase"] == "focus"
        return activity("pomodoro", "target" if focus else "coffee", "Focus" if focus else "Break",
                        ends_at=p.get("ends_at"), remaining=p.get("remaining"), total=p.get("total"))
    running = [x for x in t.get("timers") or [] if x["state"] == "running" and x.get("ends_at")]
    if running:
        first = min(running, key=lambda x: x["ends_at"])
        return activity("timer", "hourglass", first["label"] or "Timer", ends_at=first["ends_at"],
                        total=first["duration"])
    sw = t.get("stopwatch") or {}
    if sw.get("running"):
        return activity("stopwatch", "timer", "Stopwatch", started=sw["started"], elapsed=sw["elapsed"])
    return None


# --------------------------------------------------------------------------- #
# The state machine
# --------------------------------------------------------------------------- #
class IslandModel:
    """Priority: menu > talking to Mochi > alert > expanded > volume > compact music / activity > idle.
    A normal alert waits while you're using the expanded island; an alarm doesn't."""

    def __init__(self) -> None:
        self.fade_idle = True
        self.show_bubble = True
        self.media: dict = {"status": "idle"}
        self.activity: dict | None = None
        self.alerts: list[dict] = []          # [0] is the one on screen
        self.open: str | None = None          # None | "music" | "activity" | "peek" | "menu"
        self.volume: float | None = None
        self.voice: dict | None = None        # {phase, text} while you talk to Mochi (voice.py)
        self.dragging = False
        self._timers: dict | None = None
        self._pomodoro: dict | None = None
        self._last_title = ""
        self._alert_id = 0
        self._inside = False
        self._hover_since: float | None = None
        self._left_at: float | None = None
        self._volume_until = 0.0
        self._idle_since: float | None = None
        self.faded = False

    # ------------------------------------------------------------- inputs
    @property
    def music(self) -> bool:
        return self.media.get("status", "idle") != "idle"

    def set_media(self, media: dict, now: float, announce: bool = True) -> None:
        title = media.get("title") or ""
        changed = bool(self.music and self._last_title and title and title != self._last_title)
        self.media = media
        if title:
            self._last_title = title
        if changed and self.music and announce and self.open != "music":
            self.push_alert("track", title, media.get("artist") or "", now)

    def set_timers(self, data: dict) -> None:
        self._timers = data
        self.activity = pick_activity(self._timers, self._pomodoro)

    def set_pomodoro(self, data: dict) -> None:
        self._pomodoro = data
        self.activity = pick_activity(self._timers, self._pomodoro)

    def push_alert(self, kind: str, title: str, body: str, now: float, icon: str | None = None,
                   sticky: bool = False) -> None:
        """Queue an alert. They are shown one at a time, in order."""
        if kind == "track":
            # Skipping quickly through songs: only the newest one matters, and a song title
            # is never worth queueing behind a real alert.
            if any(a["kind"] != "track" for a in self.alerts):
                return
            self.alerts.clear()
        elif any((a["title"], a["body"]) == (title, body) for a in self.alerts):
            return
        self._alert_id += 1
        self.alerts.append({"id": self._alert_id, "kind": kind, "title": title, "body": body,
                            "icon": icon or DEFAULT_ICONS.get(kind, "bell"), "sticky": sticky, "until": None})
        if sticky:   # an alarm goes in front of everything that isn't an alarm
            self.alerts.sort(key=lambda a: not a["sticky"])
            for a in self.alerts[1:]:
                a["until"] = None
        del self.alerts[MAX_ALERTS:]

    def hover(self, inside: bool, now: float) -> None:
        if inside == self._inside:
            return
        self._inside = inside
        self._hover_since = now if inside else None
        self._left_at = None if inside else now

    def show_volume(self, value: float, now: float) -> None:
        self.volume = value
        self._volume_until = now + VOLUME_TIME
        if self._inside:
            self._hover_since = now           # scrolling isn't "hovering to expand"

    def click(self, target: str, now: float) -> str | None:
        """Returns a command for the controller ("open_music"...), or None."""
        if target == "alert":
            if self.alerts:
                self.alerts.pop(0)
            self._hover_since = now if self._inside else None
        elif target == "art":
            self.open = None
            return "open_music"
        elif target == "bubble" and self.activity:
            self.open = "activity"
        elif target == "main":
            if self.open == "activity":
                self.open = None
                return "open_focus"
            if self.open == "peek":
                self.open = None
                return "open_main"
            if self.open is None:
                self.open = self._context()
        return None

    def toggle_menu(self) -> None:
        self.open = None if self.open == "menu" else "menu"

    def close(self) -> None:
        self.open = None
        self._hover_since = None              # don't reopen under a cursor that never moved

    # --------------------------------------------------------------- time
    def _context(self) -> str:
        return "music" if self.music else "activity" if self.activity else "peek"

    def _alert_showing(self) -> bool:
        return bool(self.alerts) and self.open != "menu" and not self.voice and (self.open is None or self.alerts[0]["sticky"])

    def tick(self, now: float) -> None:
        """Move time forward: expire alerts, open/close on hover, fade when idle."""
        # What was open may no longer exist (music stopped, timer finished).
        if self.open == "music" and not self.music or self.open == "activity" and not self.activity:
            self.open = self._context() if self._inside else None

        if self._alert_showing():
            a = self.alerts[0]
            if a["until"] is None:            # its 3 seconds start when it's actually visible
                a["until"] = float("inf") if a["sticky"] else now + ALERT_TIME
            if now >= a["until"]:
                self.alerts.pop(0)
                if self._inside:
                    self._hover_since = now
                return self.tick(now)
        elif self.open is None and not self.voice and not self.dragging and self._hover_since is not None \
                and now - self._hover_since >= HOVER_OPEN:
            self.open = self._context()
        if self.open and self._left_at is not None and now - self._left_at >= LEAVE_CLOSE:
            self.open = None
        if self.volume is not None and now >= self._volume_until:
            self.volume = None

        idle = self.state() == "idle"
        if not idle or self.dragging:
            self._idle_since, self.faded = None, False
        elif self._idle_since is None:
            self._idle_since = now
        elif not self.fade_idle:
            self.faded = False
        elif now - self._idle_since >= IDLE_FADE and not self._inside:
            self.faded = True

    # ------------------------------------------------------------- output
    def state(self) -> str:
        if self.open == "menu":
            return "menu"
        if self.voice:
            return {"listening": "listening", "thinking": "thinking"}.get(self.voice["phase"], "answer")
        if self._alert_showing():
            return "alert"
        if self.open:
            return {"music": "expanded", "activity": "activity_expanded", "peek": "peek"}[self.open]
        if self.volume is not None:
            return "volume"
        if self.music:
            return "music"
        return "activity" if self.activity else "idle"

    def view(self) -> dict[str, Any]:
        """Everything the page needs to draw. (Song, art and times come from the normal events.)"""
        state = self.state()
        alert = {k: v for k, v in self.alerts[0].items() if k != "until"} if state == "alert" else None
        split = self.show_bubble and self.music and self.activity and state in ("music", "volume")
        return {"state": state, "alert": alert, "activity": self.activity, "bubble": bool(split),
                "volume": self.volume, "voice": self.voice, "faded": self.faded}


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def clean_settings(patch: Any) -> dict:
    """Keep only known island settings with sensible values (the page can't store anything else)."""
    patch = patch if isinstance(patch, dict) else {}
    out: dict[str, Any] = {k: bool(patch[k]) for k in ("enabled", "fade_idle", "bubble") if k in patch}
    if patch.get("speed") in ("normal", "fast"):
        out["speed"] = patch["speed"]
    if isinstance(patch.get("monitor"), str):
        out["monitor"] = patch["monitor"][:64]
    if isinstance(patch.get("offset"), (int, float)):
        out["offset"] = float(patch["offset"])
    if isinstance(patch.get("alerts"), dict):
        out["alerts"] = {k: bool(v) for k, v in patch["alerts"].items() if k in ALERT_KINDS}
    return out


def plain_title(title: str) -> str:
    """"🔌 USB plugged in" -> "USB plugged in": toasts use an emoji, the island has a real icon."""
    return re.sub(r"^[^\w'\"(]+", "", title) or title


# --------------------------------------------------------------------------- #
# The window
# --------------------------------------------------------------------------- #
class IslandController:
    PING_EVERY, PONG_TIMEOUT = 10.0, 35.0

    def __init__(self, app) -> None:
        self.app = app
        self.model = IslandModel()
        self.window = None
        self.visible = False                  # really on screen right now
        self.suppressed = False               # "Tray only" at startup: hidden until you ask for it
        self.snoozed_until = 0.0
        self._lock = threading.RLock()        # guards the model
        self._kick = threading.Event()        # wakes the loop straight away
        self._stop = threading.Event()
        self._hwnd = 0
        self._page_ready = False
        self._closing = False
        self._bounds: list[tuple[float, float, float, float]] = []   # the shapes, in page px
        self._interactive: bool | None = None
        self._sent: dict | None = None
        self._fullscreen_hwnd = 0
        self._animations = True
        self._drag: dict | None = None
        self._last_pong = 0.0
        self._last_ping = 0.0
        self._last_restart = -60.0
        self._restarts = 0
        app.bridge.listeners.append(self._on_event)

    # ---------------------------------------------------------- lifecycle
    def config(self) -> dict:
        return self.app.settings.get("island") or {}

    def create_window(self):
        """Made hidden; it becomes transparent once its page has loaded."""
        import webview

        from . import paths

        self._page_ready, self._hwnd = False, 0
        w = webview.create_window(
            TITLE, url=(paths.resource("frontend") / "island.html").as_uri(), js_api=self.app.api,
            width=WINDOW[0], height=WINDOW[1], frameless=True, easy_drag=False, resizable=False,
            on_top=True, focus=False, hidden=True, background_color="#000000",
        )
        w.events.loaded += lambda: self.app._guard("island", self._on_loaded, w)
        w.events.closing += lambda: self.app._quitting or self._closing   # Alt+F4 can't close it
        self.window = w
        self.app.bridge.attach("island", w)
        self.app.bridge.set_active("island", False)
        return w

    def start(self) -> None:
        self._stop.clear()
        threading.Thread(target=self._run, name="island", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._kick.set()

    def _on_loaded(self, window) -> None:
        from System import Action
        from System.Drawing import Color

        form = window.native

        def prepare():
            form.BackColor = Color.Black
            form.browser.webview.DefaultBackgroundColor = Color.Transparent
            # pywebview switches Mica back on whenever the Windows theme changes; not for this window.
            form.update_title_bar_theme = lambda: None
            if not getattr(form, "mochi_watched", False):
                form.mochi_watched = True
                form.browser.webview.CoreWebView2.ProcessFailed += self._on_process_failed

        form.Invoke(Action(prepare))
        self._hwnd = form.Handle.ToInt32()
        winutil.make_glass(self._hwnd)
        self._interactive = None
        self._sent = None
        self._last_pong = time.monotonic()
        self._page_ready = True
        self._kick.set()
        log.info("Island window ready")

    def page_started(self) -> None:
        """The page (re)loaded and knows nothing yet: send it the state again."""
        self._sent = None
        self._last_pong = time.monotonic()
        self._kick.set()

    # ------------------------------------------------------------- inputs
    def _on_event(self, event: str, payload: Any) -> None:
        """Everything the other modules send to the windows passes by here too."""
        now = time.monotonic()
        with self._lock:
            if event == "media":
                self.model.set_media(payload, now, announce=self.visible and self._wants("track"))
            elif event == "mod:timers":
                self.model.set_timers(payload)
            elif event == "mod:pomodoro":
                self.model.set_pomodoro(payload)
            elif event == "voice":
                self.model.voice = payload if payload.get("phase") != "idle" else None
                if self.model.open == "menu":
                    self.model.open = None
            elif event == "settings":
                self._fullscreen_hwnd = 0
            else:
                return
        self._kick.set()

    def _wants(self, kind: str | None) -> bool:
        return bool(kind and (self.config().get("alerts") or {}).get(kind, True))

    def offer(self, kind: str | None, title: str, body: str, icon: str | None = None, sticky: bool = False) -> bool:
        """The notifier asks: can you show this? False = the caller shows a normal toast instead."""
        if not self.visible or not self._page_ready or not self._wants(kind):
            return False
        with self._lock:
            self.model.push_alert(kind, plain_title(title), body, time.monotonic(), icon, sticky)
        self._kick.set()
        return True

    def page_event(self, name: str, data: dict) -> None:
        """Called by island.js through api.island_event."""
        now = time.monotonic()
        command = None
        if name == "scroll":
            return self._scroll(float(data.get("steps", 0)))
        with self._lock:
            if name == "bounds":
                self._bounds = [tuple(float(v) for v in r[:4]) for r in data.get("rects", [])[:4]]
            elif name == "pong":
                self._last_pong = now
                self._restarts = 0
            elif name == "click" and data.get("target") == "voice":
                command = "stop_talking"
            elif name == "click":
                command = self.model.click(str(data.get("target")), now)
            elif name == "menu":
                self.model.toggle_menu()
            elif name == "drag":
                self._begin_drag()
            elif name == "choose":
                self.model.close()
                command = str(data.get("item"))
            else:
                raise ValueError(f"unknown island event {name!r}")
        self._kick.set()
        if command:
            self._command(command)

    def _command(self, command: str) -> None:
        if command == "snooze":
            self.snoozed_until = time.time() + SNOOZE
            log.info("Island hidden for an hour")
            self._kick.set()
        elif command in ("talk", "stop_talking"):
            self.app.modules.call("voice", "talk" if command == "talk" else "cancel")
        elif command in ("open_main", "open_music", "open_focus", "open_settings"):
            self.app.show_main()
            page = {"open_music": "music", "open_focus": "focus", "open_settings": "settings"}.get(command)
            if page:
                self.app.main_window.run_js(f"Nav.go('{page}')")
            if command == "open_settings":
                self.app.main_window.run_js("document.querySelector('#island-settings').scrollIntoView()")
        else:
            raise ValueError(f"unknown island command {command!r}")

    def _scroll(self, steps: float) -> None:
        """Mouse wheel = the playing app's volume, 4% per notch."""
        app = self.app
        app_id = app.media.current_app_id() if app.media and app.volume else None
        current = app.volume.get(app_id) if app_id else None
        if current is None:
            return
        value = min(1.0, max(0.0, current + max(-5.0, min(5.0, steps)) * 0.04))
        app.volume.set(app_id, value)
        app.bridge.emit("volume", {"app_id": app_id, "value": value})
        with self._lock:
            self.model.show_volume(value, time.monotonic())
        self._kick.set()

    # -------------------------------------------------------- show / hide
    @property
    def wanted(self) -> bool:
        """You want it on screen (it may still be hidden because something is fullscreen)."""
        return bool(self.config().get("enabled", True)) and not self.suppressed and time.time() >= self.snoozed_until

    def toggle(self) -> None:
        turn_on = not self.wanted
        self.suppressed, self.snoozed_until = False, 0.0
        self.app.update_settings({"island": {"enabled": turn_on}})
        self._kick.set()

    def on_wake_from_sleep(self) -> None:
        self._last_pong = time.monotonic()
        if self._hwnd:
            winutil.make_glass(self._hwnd)
            winutil.set_topmost(self._hwnd)
        self._kick.set()

    def _set_visible(self, on: bool) -> None:
        if on:
            self._place()
            winutil.set_topmost(self._hwnd)
            self._interactive = None
            self._last_pong = time.monotonic()
        self.app.bridge.set_active("island", on)
        winutil.show_no_activate(self._hwnd, on)
        self.visible = on
        self._sent = None
        if not on:
            with self._lock:
                self.model.hover(False, time.monotonic())
                self.model.close()
        if self.app.tray:
            self.app.tray.refresh()

    # ---------------------------------------------------------- placement
    def monitor(self) -> dict:
        monitors = winutil.list_monitors()
        wanted = self.config().get("monitor", "primary")
        return next((m for m in monitors if m["id"] == wanted),
                    next((m for m in monitors if m["primary"]), monitors[0]))

    def _limit(self, offset: float, mon: dict, scale: float) -> float:
        """Never let the expanded island leave the screen."""
        room = max(0.0, (mon["rect"][2] - mon["rect"][0]) / scale / 2 - WINDOW[0] / 2)
        return max(-room, min(room, offset))

    def _place(self, offset: float | None = None) -> None:
        mon, scale = self.monitor(), winutil.scale_for(self._hwnd)
        offset = self._limit(float(self.config().get("offset") or 0) if offset is None else offset, mon, scale)
        w, h = round(WINDOW[0] * scale), round(WINDOW[1] * scale)
        l, _, r, _ = mon["rect"]
        x, y = round((l + r) / 2 + offset * scale - w / 2), mon["work"][1]
        if winutil.get_rect(self._hwnd) != (x, y, x + w, y + h):
            winutil.move(self._hwnd, x, y, w, h)

    def _begin_drag(self) -> None:
        self._drag = {"x": winutil.cursor_pos()[0], "from": float(self.config().get("offset") or 0)}
        self.model.dragging = True

    def _drag_step(self) -> None:
        scale = winutil.scale_for(self._hwnd)
        offset = self._limit(self._drag["from"] + (winutil.cursor_pos()[0] - self._drag["x"]) / scale,
                             self.monitor(), scale)
        if winutil.left_button_down():
            self._place(offset)
            return
        self._drag = None
        final = 0.0 if abs(offset) < SNAP else round(offset, 1)
        x, v = offset, 0.0                    # glide to the final spot with a small spring
        for _ in range(40):
            if abs(x - final) < 0.5 and abs(v) < 5:
                break
            v += (-420 * (x - final) - 32 * v) * 0.016
            x += v * 0.016
            self._place(x)
            time.sleep(0.016)
        self.app.settings.update({"island": {"offset": final}})
        self._place()
        with self._lock:
            self.model.dragging = False
            self.model.close()

    # --------------------------------------------------------------- loop
    def _run(self) -> None:
        """Crash isolation: if the loop fails, log it and start it again; the app never notices."""
        while not self._stop.is_set():
            try:
                self._loop()
            except Exception as e:
                log.exception("Island loop crashed - restarting it")
                self.app.status.set_error("island", f"{type(e).__name__}: {e}")
                self._stop.wait(2)

    def _loop(self) -> None:
        slow = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if self._page_ready and now >= slow:
                slow = now + 0.5
                self._housekeeping(now)
            if self.visible and self._page_ready:
                if self._drag:
                    self._drag_step()
                self._track_cursor(now)
                self._send_view(now)
                # 30x a second while you can see it, 60x while dragging, 10x while faded out
                wait = 1 / 60 if self._drag else 0.1 if self.model.faded else 1 / 30
            else:
                wait = 0.5
            self._kick.wait(wait)
            self._kick.clear()

    def _track_cursor(self, now: float) -> None:
        """Clicks belong to the island only while the cursor is on one of its shapes."""
        x, y = winutil.cursor_pos()
        l, t, _, _ = winutil.get_rect(self._hwnd)
        s = winutil.scale_for(self._hwnd)
        px, py = (x - l) / s, (y - t) / s
        inside = any(bx <= px <= bx + bw and by <= py <= by + bh for bx, by, bw, bh in self._bounds)
        if not inside and self._interactive and winutil.left_button_down():
            inside = True                     # still holding the seek bar: don't let go of it
        with self._lock:
            self.model.hover(inside, now)
            faded = self.model.faded
        interactive = inside and not faded    # an invisible island must not swallow clicks
        if interactive != self._interactive:
            winutil.set_click_through(self._hwnd, not interactive)
            self._interactive = interactive

    def _send_view(self, now: float) -> None:
        cfg = self.config()
        with self._lock:
            self.model.fade_idle = bool(cfg.get("fade_idle", True))
            self.model.show_bubble = bool(cfg.get("bubble", True))
            self.model.tick(now)
            view = self.model.view()
        view["speed"], view["animations"] = cfg.get("speed", "normal"), self._animations
        if view != self._sent and self.app.bridge.is_ready("island"):   # a loading page can't listen yet
            self._sent = view
            self.app.bridge.send("island", "island", view)

    def _housekeeping(self, now: float) -> None:
        """Twice a second: fullscreen apps, monitors, window styles, is the page alive?"""
        if not winutil.is_window(self._hwnd):
            return self._restart("the window is gone", recreate=True)
        self._animations = winutil.animations_enabled()
        self._fullscreen_hwnd = winutil.fullscreen_on(self.monitor()["rect"], self._fullscreen_hwnd, self._hwnd)
        show = self.wanted and not self._fullscreen_hwnd
        if show != self.visible:
            log.info("Island %s%s", "shown" if show else "hidden",
                     " (fullscreen app)" if self.wanted and not show else "")
            self._set_visible(show)
        if not self.visible:
            return
        if not self._drag:
            self._place()
        if winutil.fix_overlay_styles(self._hwnd, click_through=not self._interactive):
            log.info("Island window styles were changed by something else; restored")
        if now - self._last_ping >= self.PING_EVERY:
            self._last_ping = now
            self.app.bridge.send("island", "ping", {})
        if now - self._last_pong > self.PONG_TIMEOUT:
            self._restart("the page stopped answering")

    # ------------------------------------------------------------ restart
    def _on_process_failed(self, sender, args) -> None:
        kind = str(args.ProcessFailedKind)
        log.error("Island browser process problem: %s", kind)
        if "RenderProcessExited" in kind or "Unresponsive" in kind:
            # not from inside the event handler (WebView2 docs): use another thread
            threading.Thread(target=lambda: self.app._guard("island", self._restart, kind), daemon=True).start()

    def _restart(self, why: str, recreate: bool = False) -> None:
        """First reload the page; if that didn't help, make a brand new window."""
        now = time.monotonic()
        if self._stop.is_set() or now - self._last_restart < 10:
            return
        self._last_restart = self._last_pong = now
        self._restarts += 1
        recreate = recreate or self._restarts > 1
        log.warning("Restarting the island (%s): %s", why, "new window" if recreate else "reload")
        old = self.window
        self.visible = False
        if not recreate:
            from System import Action

            wv = old.native.browser.webview
            self._page_ready = False
            wv.BeginInvoke(Action(lambda: wv.CoreWebView2.Reload()))
            threading.Timer(12, lambda: self._page_ready or self._restart("the reload did not finish", True)).start()
            return
        self._closing = True
        try:
            old.destroy()
        except Exception:
            log.debug("old island window was already gone", exc_info=True)
        self._closing = False
        self.create_window()
