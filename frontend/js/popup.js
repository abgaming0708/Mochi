// popup.js - the floating popup: Launcher (Alt+Space) · Clipboard (Ctrl+Alt+V) · Ask (Ctrl+Alt+A, v5).
// Fully keyboard driven: type, ↑/↓ to move, Enter to run, Esc to close.

const Popup = {
  mode: "launcher",
  results: [],
  selected: 0,
  entries: [],
  clip: { items: [] },

  init() {
    icons.render();
    this.input = $("#popup-input");
    this.list = $("#popup-results");
    this.hint = $("#popup-hint");
    Mochi.on("mod:launcher", d => { this.entries = (d && d.entries) || []; if (this.mode === "launcher") this.search(); });
    Mochi.on("mod:clipboard", d => { this.clip = d && d.enabled ? d : { items: [] }; if (this.mode === "clipboard") this.search(); });
    this.input.addEventListener("input", () => this.search());
    this.input.addEventListener("keydown", e => this.onKey(e));
    // Clicking anywhere else (window loses focus) closes the popup.
    window.addEventListener("blur", () => setTimeout(() => { if (!document.hasFocus()) this.close(); }, 120));
    Mascot.init();
    Mochi.start("popup");
  },

  open(mode) {
    this.mode = mode;
    document.body.dataset.mode = mode;
    this.input.value = "";
    this.input.placeholder = { launcher: "Search apps, files, or type a command…", clipboard: "Search your clipboard…",
      ask: "Ask Mochi anything…" }[mode];
    $("#popup-mode-icon").innerHTML = icons.svg({ launcher: "search", clipboard: "clipboard-list", ask: "sparkles" }[mode], 20);
    this.search();
    if (typeof Ask !== "undefined") Ask.onOpen(mode);
    setTimeout(() => this.input.focus(), 30);
  },

  close() {
    Mochi.call("popup_hide");
  },

  onKey(e) {
    if (e.key === "Escape") { e.preventDefault(); this.close(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); this.move(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); this.move(-1); }
    else if (e.key === "Enter") { e.preventDefault(); this.run(this.results[this.selected], e); }
  },

  move(d) {
    if (!this.results.length) return;
    this.selected = (this.selected + d + this.results.length) % this.results.length;
    this.paint();
  },

  // ------------------------------------------------------------ searching
  search() {
    const q = this.input.value.trim();
    if (this.mode === "launcher") this.results = this.launcherResults(q);
    else if (this.mode === "clipboard") this.results = this.clipResults(q);
    else this.results = typeof Ask !== "undefined" ? Ask.results(q) : [];
    this.selected = 0;
    this.paint();
  },

  launcherResults(q) {
    const out = [];
    if (!q) {
      out.push(...this.entries.filter(e => e.kind === "recent").slice(0, 6).map(e => this.entryResult(e)));
      this.hint.textContent = "Try: chrome · timer 10 · pomodoro · 5 km to mi · 12*7";
      return out;
    }
    const conv = Calc.convert(q);
    if (conv) out.push({ icon: "calculator", title: conv.text, sub: "Enter to copy", run: () => this.copy(Calc.fmt(conv.value)) });
    const val = conv ? null : Calc.evaluate(q);
    if (val !== null && val !== undefined) out.push({ icon: "calculator", title: `= ${Calc.fmt(val)}`, sub: "Enter to copy the result", run: () => this.copy(String(val)) });
    out.push(...Commands.match(q));
    const scored = [];
    for (const e of this.entries) {
      const s = fuzzyScore(q, e.name);
      if (s > 0) scored.push([s + { app: 12, store: 10, recent: 0 }[e.kind], e]);
    }
    scored.sort((a, b) => b[0] - a[0]);
    out.push(...scored.slice(0, 8).map(([, e]) => this.entryResult(e)));
    this.hint.textContent = out.length ? "↑ ↓ to choose · Enter to open · Esc to close" : "No matches — try another word";
    return out.slice(0, 9);
  },

  entryResult(e) {
    return { icon: { app: "rocket", store: "sparkles", recent: "clock" }[e.kind], title: e.name,
             sub: { app: "App", store: "App", recent: "Recent file" }[e.kind],
             run: () => Mochi.mod("launcher", "open", { id: e.id }).then(ok => ok && this.close()) };
  },

  clipResults(q) {
    const ql = q.toLowerCase();
    const items = this.clip.items.filter(i => !ql || (i.text || "").toLowerCase().includes(ql)).slice(0, 30);
    this.hint.textContent = items.length ? "Enter pastes into the app you were using · Shift+Enter just copies" : (this.clip.paused ? "Clipboard history is paused" : "Nothing here yet");
    return items.map(i => ({ clip: i, icon: i.pinned ? "pin" : (i.kind === "image" ? "camera" : "clipboard"),
      title: i.kind === "image" ? "Image" : i.text.replace(/\s+/g, " ").slice(0, 120), sub: UI.relative(i.created),
      run: e => Mochi.mod("clipboard", "copy", { id: i.id, paste: !(e && e.shiftKey) }).then(ok => ok && e && e.shiftKey && this.close()) }));
  },

  async copy(text) {
    const r = await Mochi.call("copy_text", text);
    UI.snack(r && r.ok !== false ? "Copied!" : text);
  },

  run(r, e) {
    if (!r) return;
    Promise.resolve(r.run(e)).catch(err => UI.snack(String(err)));
  },

  paint() {
    this.list.replaceChildren(...this.results.map((r, idx) => {
      const row = h("div.result" + (idx === this.selected ? ".sel" : ""), {
        onmousemove: () => { if (this.selected !== idx) { this.selected = idx; this.paint(); } },
        onclick: e => this.run(r, e),
      }, h("span.r-icon", { icon: r.icon, iconSize: 18 }),
        r.clip && r.clip.kind === "image" ? h("img.clip-thumb.small", { src: r.clip.thumb, alt: "" }) : null,
        h("div.r-main", {}, h("div.r-title", {}, r.title), r.sub ? h("div.r-sub", {}, r.sub) : null),
        r.chip ? h("span.chip", {}, r.chip) : null);
      return row;
    }));
    const sel = this.list.children[this.selected];
    if (sel) sel.scrollIntoView({ block: "nearest" });
  },
};

// Fuzzy match: every typed letter must appear in order. Bonuses for word starts,
// consecutive letters and prefix matches. 0 = no match.
function fuzzyScore(query, text) {
  const q = query.toLowerCase(), t = text.toLowerCase();
  if (t.startsWith(q)) return 100 - t.length * 0.1;
  if (t.includes(q)) return 70 - t.indexOf(q);
  let score = 0, ti = 0, streak = 0;
  for (const ch of q) {
    if (ch === " ") continue;
    const found = t.indexOf(ch, ti);
    if (found < 0) return 0;
    streak = found === ti ? streak + 1 : 0;
    score += 2 + streak * 2 + (found === 0 || " -_.".includes(t[found - 1]) ? 6 : 0);
    ti = found + 1;
  }
  return score - t.length * 0.05;
}

// Mochi commands the launcher understands.
const Commands = {
  list: [
    { re: /^timer\s+(\d+(?:\.\d+)?)\s*(s|sec|m|min|h)?$/i, title: m => `Start a ${m[1]}${m[2] || " min"} timer`, icon: "hourglass",
      run: m => Mochi.mod("timers", "start_timer", { seconds: Number(m[1]) * ({ s: 1, sec: 1, h: 3600 }[(m[2] || "m").toLowerCase()] || 60) }) },
    { re: /^(pomodoro|pomo)$/i, title: () => "Start a pomodoro", icon: "target", run: () => Mochi.mod("pomodoro", "start") },
    { re: /^sleep\s+(\d+)$/i, title: m => `Sleep timer: ${m[1]} min`, icon: "moon", run: m => Mochi.mod("timers", "start_sleep", { minutes: Number(m[1]) }) },
    { re: /^sleep\s+(song|end)/i, title: () => "Sleep after this song", icon: "moon", run: () => Mochi.mod("timers", "start_sleep", { end_of_song: true }) },
    { re: /^focus\s+(\d+)$/i, title: m => `Focus session: ${m[1]} min`, icon: "ban", run: m => Mochi.mod("focus", "start", { minutes: Number(m[1]) }) },
    { re: /^(next|skip)(\s+song)?$/i, title: () => "Next song", icon: "skip-forward", run: () => Mochi.call("next") },
    { re: /^(prev|previous|back)(\s+song)?$/i, title: () => "Previous song", icon: "skip-back", run: () => Mochi.call("previous") },
    { re: /^(pause|play|resume)(\s+music)?$/i, title: () => "Play / pause", icon: "play", run: () => Mochi.call("play_pause") },
    { re: /^stopwatch$/i, title: () => "Start the stopwatch", icon: "clock", run: () => Mochi.mod("timers", "sw_start") },
    { re: /^(screenshot|snip)$/i, title: () => "Take a screenshot", icon: "camera", run: () => { Mochi.call("popup_hide"); setTimeout(() => Mochi.mod("screenshot", "capture"), 300); } },
    { re: /^(clipboard|clips?)$/i, title: () => "Clipboard history", icon: "clipboard-list", run: () => Popup.open("clipboard") },
    { re: /^dark( mode)?$/i, title: () => "Windows dark mode", icon: "moon", run: () => Mochi.mod("quick", "set_dark", { dark: true }) },
    { re: /^light( mode)?$/i, title: () => "Windows light mode", icon: "sun", run: () => Mochi.mod("quick", "set_dark", { dark: false }) },
    { re: /^(home|music|focus|tools|cyber|ai|settings)$/i, title: m => `Open ${m[1]}`, icon: "house", run: m => Mochi.call("open_page", m[1].toLowerCase()) },
    { re: /^(?:ask|ai)\s+(.+)$/i, title: m => `Ask Mochi: “${m[1]}”`, icon: "sparkles", run: m => { Popup.open("ask"); Popup.input.value = m[1]; Popup.search(); } },
  ],
  match(q) {
    const out = [];
    for (const c of this.list) {
      const m = c.re.exec(q);
      if (m) out.push({ icon: c.icon, title: c.title(m), sub: "Mochi command", chip: "↵",
        run: () => Promise.resolve(c.run(m)).then(r => { if (r !== null && !/^(clipboard|clips?|ask|ai)/i.test(q)) Popup.close(); }) });
    }
    return out;
  },
};

document.addEventListener("DOMContentLoaded", () => Popup.init());
