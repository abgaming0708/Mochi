// bridge.js - talks to Python.
//
//   Python -> JS : backend calls window.mochiReceive(event, payload)  (see backend/bridge.py)
//   JS -> Python : await Mochi.call("play_pause")                      (see backend/api.py)
//
// Other scripts subscribe with Mochi.on("media", state => ...).

const DEFAULT_ACCENT = [244, 166, 205];

// Keep the last few JavaScript errors (shown in logs by the test scripts; handy for debugging).
window.__mochiErrors = [];
window.addEventListener("error", e => { window.__mochiErrors = [...window.__mochiErrors, `${e.message} @${e.lineno}`].slice(-20); });
window.addEventListener("unhandledrejection", e => { window.__mochiErrors = [...window.__mochiErrors, String(e.reason)].slice(-20); });

const Mochi = {
  handlers: {},
  backendActive: true,   // false while Python says the window is hidden
  active: true,          // backendActive && the page is actually visible

  on(event, fn) {
    (this.handlers[event] ||= []).push(fn);
  },

  emit(event, payload) {
    for (const fn of this.handlers[event] || []) {
      try { fn(payload); } catch (err) { console.error(`[mochi] ${event} handler failed`, err); }
    }
  },

  // Resolves once pywebview has injected window.pywebview.api
  apiReady: new Promise(resolve => {
    if (window.pywebview && window.pywebview.api) resolve(window.pywebview.api);
    else window.addEventListener("pywebviewready", () => resolve(window.pywebview.api), { once: true });
  }),

  async call(method, ...args) {
    try {
      const api = await this.apiReady;
      return await api[method](...args);
    } catch (err) {
      console.error(`[mochi] api.${method} failed`, err);
      return { ok: false, error: String(err) };
    }
  },

  // Replay every remembered event (used on load and when the window reappears).
  apply(snapshot) {
    if (!snapshot || snapshot.ok === false) return;
    // art before media, so the label is ready when the track renders
    const order = ["settings", "modules", "window_mode", "art", "media", "lyrics", "volume", "place", "weather", "prayer",
      "hotkey_warnings"];
    for (const key of order) if (key in snapshot) this.emit(key, snapshot[key]);
    // feature modules ("mod:timers", ...) and anything else, after the basics
    for (const key of Object.keys(snapshot)) if (!order.includes(key) && key !== "ok") this.emit(key, snapshot[key]);
  },

  async start(pageName) {
    this.pageName = pageName;
    this.apply(await this.call("page_ready", pageName));
  },

  async resync() {
    // only what changed while this window was hidden
    const changes = await this.call("get_snapshot", this.pageName);
    this.catchingUp = true;          // show it straight away, without "next song" animations
    try { this.apply(changes); } finally { this.catchingUp = false; }
  },

  _updateActive() {
    const next = this.backendActive && !document.hidden;
    if (next === this.active) return;
    this.active = next;
    document.body.classList.toggle("paused", !next);   // freezes all CSS animations
    this.emit("active", next);
    if (next) this.resync();
  },

  // ----- accent colour: one CSS variable drives the whole UI -----
  setAccent(rgb) {
    const [r, g, b] = rgb && rgb.length === 3 ? rgb : DEFAULT_ACCENT;
    document.documentElement.style.setProperty("--accent-raw", `rgb(${r}, ${g}, ${b})`);
  },

  setTheme(theme) {
    document.documentElement.dataset.theme = theme === "light" ? "light" : "dark";
  },
};

// Python pushes updates as WebView2 messages: ["event", payload] (see backend/bridge.py).
if (window.chrome && window.chrome.webview) {
  window.chrome.webview.addEventListener("message", e => {
    let msg;
    try { msg = JSON.parse(e.data); } catch (_) { return; }
    if (Array.isArray(msg) && typeof msg[0] === "string") window.mochiReceive(msg[0], msg[1]);
  });
}

// Python pushes everything through this single function.
window.mochiReceive = (event, payload) => {
  if (event === "visibility") {
    Mochi.backendActive = !!payload.active;
    Mochi._updateActive();
    return;
  }
  Mochi.emit(event, payload);
};

document.addEventListener("visibilitychange", () => Mochi._updateActive());
// A file dropped on any Mochi window must never navigate the page away (a dropped .html
// file would otherwise REPLACE Mochi's page). File drops go to Python (hash checker) instead.
// Show focus rings only for people moving around with the Tab key.
addEventListener("keydown", e => { if (e.key === "Tab") document.body.classList.add("keys"); }, true);
addEventListener("pointerdown", () => document.body.classList.remove("keys"), true);
addEventListener("dragover", e => e.preventDefault());
// SECURITY: Mochi's windows must never navigate to another page - a web page loaded in a
// Mochi window would inherit window.pywebview.api. Links (from AI answers, notes...) are
// opened in your normal browser through Mochi.call("open_url"), never inside Mochi.
document.addEventListener("click", e => {
  const a = e.target && e.target.closest && e.target.closest("a[href]");
  if (a && a.getAttribute("href") !== "#") e.preventDefault();
}, true);
document.addEventListener("submit", e => e.preventDefault(), true);
window.open = () => null;
addEventListener("drop", e => e.preventDefault());
Mochi.on("settings", s => s && Mochi.setTheme(s.theme));

// Tiny helpers shared by the page scripts
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

// Write a text only when it really changed: writing the same words again still makes the browser
// lay out and paint them again, and the clocks and countdowns come by every second.
function setText(el, text) {
  if (el && el.textContent !== String(text)) el.textContent = text;
}

function fmtTime(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const ss = String(s).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

// Where the song is right now (seconds). `sampled_at` is when Python looked at the player: an update
// can be old by the time a page gets it (Mochi was minimised), so its age counts too.
function songPos(s) {
  let pos = s.position || 0;
  if (s.status === "playing" && s.sampled_at) pos += Math.max(0, Date.now() - s.sampled_at) / 1000;
  return s.duration ? Math.min(pos, s.duration) : pos;
}

// You moved the song: carry on from there without waiting for the player to confirm it.
function movedTo(s, seconds) {
  s.position = seconds;
  s.sampled_at = Date.now();
}

// Escape text before putting it into innerHTML (song titles can contain < & ").
function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function setRangeFill(input) {
  const max = Number(input.max) || 1;
  input.style.setProperty("--fill", `${(Number(input.value) / max) * 100}%`);
}

// Show/hide the little error ribbon on a card when a backend module fails.
Mochi.on("modules", modules => {
  for (const card of $$("[data-module]")) {
    const m = modules && modules[card.dataset.module];
    const bad = m && m.ok === false;
    card.classList.toggle("has-error", !!bad);
    const span = $(".module-error span", card);
    if (span) span.textContent = bad ? m.error : "";
  }
});
