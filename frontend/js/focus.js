// focus.js - the Focus tab: Timers · Pomodoro · Focus mode · Student · Stats.
//
// State comes from Python as "mod:timers", "mod:pomodoro", "mod:focus", "mod:student".
// Countdowns are computed here from `ends_at` (epoch ms) once a second, only
// while the Focus page is on screen.

const Focus = {
  page: "home",
  sub: "timers",
  data: { timers: null, pomodoro: null, focus: null, student: null },

  init() {
    const root = $("#page-focus");
    root.classList.add("feature-page");
    this.tabs = UI.tabs(root, [
      { name: "timers", label: "Timers", icon: "hourglass", note: "Count down, or count up" },
      { name: "pomodoro", label: "Pomodoro", icon: "target", note: "The moon fills as you focus" },
      { name: "block", label: "Focus mode", icon: "ban", note: "Lock the noisy sites away" },
      { name: "student", label: "Student", icon: "graduation-cap", note: "Classes and deadlines" },
      { name: "stats", label: "Stats", icon: "flame", note: "Every quiet hour counts" },
    ], name => { this.sub = name; this.render(); this.ticker && this.ticker.update(); });

    for (const m of ["timers", "pomodoro", "focus", "student"]) {
      Mochi.on(`mod:${m}`, d => { this.data[m] = d; this.render(m); });
    }
    Mochi.on("page", p => { this.page = p; if (p === "focus") this.render(); });
    this.ticker = UI.ticker(() => this.tick(), () => this.page === "focus");
  },

  disabled(panel, title) {
    panel.replaceChildren(h("div.card.glass", {}, h("div.empty", {}, `${title} is turned off. Turn it on in Settings → Modules.`)));
  },

  render(only) {
    const p = this.tabs.panels;
    if (!only || only === "timers") this.renderTimers(p.timers);
    if (!only || only === "pomodoro") { this.renderPomodoro(p.pomodoro); this.renderStats(p.stats); }
    if (!only || only === "focus") this.renderBlock(p.block);
    if (!only || only === "student") Student.render(p.student, this.data.student);
    this.tick();
  },

  // =========================================================== timers panel
  renderTimers(panel) {
    const d = this.data.timers;
    if (!d || !d.enabled) return this.disabled(panel, "Timers & alarms");
    const mod = (a, args) => Mochi.mod("timers", a, args);

    // --- countdown timers
    const label = h("input.field.grow", { placeholder: "Label (optional)", maxlength: 60 });
    const custom = h("input.field.num", { type: "number", min: 1, max: 1440, placeholder: "min" });
    const start = sec => sec > 0 && mod("start_timer", { seconds: sec, label: label.value }).then(() => { label.value = ""; });
    const timers = h("div.card.glass", {},
      h("h3", { icon: "hourglass" }, "Timers"),
      h("div.row-inline", {}, ...[5, 10, 25, 45].map(m => h("button.btn", { onclick: () => start(m * 60) }, `${m} min`))),
      h("div.row-inline", {}, custom, label,
        h("button.btn.primary", { icon: "play", onclick: () => start(Number(custom.value) * 60) }, "Start")),
      h("div.list", {}, d.timers.length ? d.timers.map(t => this.timerRow(t)) : UI.empty("No timers running — pick a preset ✨")),
    );

    // --- stopwatch
    const sw = d.stopwatch;
    const stopwatch = h("div.card.glass", {},
      h("h3", { icon: "clock" }, "Stopwatch"),
      h("div.big-clock#sw-time", {}, "0:00.0"),
      h("div.row-inline", {},
        sw.running ? h("button.btn.primary", { icon: "pause", onclick: () => mod("sw_pause") }, "Pause")
                   : h("button.btn.primary", { icon: "play", onclick: () => mod("sw_start") }, sw.elapsed ? "Resume" : "Start"),
        h("button.btn", { icon: "flag", onclick: () => mod("sw_lap"), disabled: !sw.running }, "Lap"),
        h("button.btn.ghost", { icon: "rotate-ccw", onclick: () => mod("sw_reset") }, "Reset")),
      h("div.laps", {}, sw.laps.slice().reverse().map((t, i) =>
        h("div.lap", {}, h("span", {}, `Lap ${sw.laps.length - i}`), h("b", {}, fmtLap(t))))),
    );

    // --- sleep timer
    const sleep = h("div.card.glass", {},
      h("h3", { icon: "moon" }, "Sleep timer"),
      d.sleep
        ? h("div.item", {}, h("span.sleep-moon", { icon: "moon", iconSize: 22 }),
            h("div.main", {}, h("div.big#sleep-left", {}, "--:--"),
              h("div.sub", {}, d.sleep.fading ? "Fading the music out… 🌙" : (d.sleep.mode === "song" ? "Pausing after this song" : "Music fades out over the last 2 minutes"))),
            h("button.btn.ghost", { onclick: () => mod("cancel_sleep") }, "Cancel"))
        : h("div.row-inline", {}, ...[15, 30, 45, 60].map(m => h("button.btn", { onclick: () => mod("start_sleep", { minutes: m }) }, `${m} min`)),
            h("button.btn", { icon: "music", onclick: () => mod("start_sleep", { end_of_song: true }) }, "End of song")),
    );

    // --- alarms
    const time = h("input.field", { type: "time", value: "07:00" });
    const alabel = h("input.field.grow", { placeholder: "Label", maxlength: 60 });
    const action = h("select.field", {}, h("option", { value: "sound" }, "🔔 Chime"), h("option", { value: "music" }, "🎵 Play my music"));
    const days = new Set();
    const dayBtns = DAY_NAMES.map((n, i) => h("button.chip", { onclick: e => { days.has(i) ? days.delete(i) : days.add(i); e.currentTarget.classList.toggle("on"); } }, n[0] + n[1]));
    const alarms = h("div.card.glass", {},
      h("h3", { icon: "alarm-clock" }, "Alarms"),
      h("div.row-inline", {}, time, alabel, action),
      h("div.row-inline", {}, h("div.chips", {}, dayBtns),
        h("button.btn.primary", { icon: "plus", onclick: () => {
          const [hh, mm] = time.value.split(":").map(Number);
          mod("add_alarm", { hour: hh, minute: mm, label: alabel.value, days: [...days], action: action.value });
        } }, "Add")),
      h("div.muted-note", {}, "No days picked = rings once. “Play my music” resumes whatever you last paused."),
      h("div.list", {}, d.alarms.length ? d.alarms.map(a => h("div.item", {},
        h("div.main", {}, h("div.big", {}, `${String(a.hour).padStart(2, "0")}:${String(a.minute).padStart(2, "0")}`),
          h("div.sub", {}, [a.label || "Alarm", a.days.length ? a.days.map(x => DAY_NAMES[x]).join(" ") : "once",
            a.action === "music" ? "🎵" : "🔔"].join(" · "))),
        h("input.switch", { type: "checkbox", checked: a.enabled, onchange: e => mod("toggle_alarm", { id: a.id, enabled: e.target.checked }) }),
        h("button.btn-icon", { icon: "trash-2", title: "Delete", onclick: () => mod("delete_alarm", { id: a.id }) }))) : UI.empty("No alarms yet")),
    );

    panel.replaceChildren(h("div.grid2", {}, h("div.stack", {}, timers, sleep), h("div.stack", {}, stopwatch, alarms)));
  },

  timerRow(t) {
    const mod = (a, args) => Mochi.mod("timers", a, args);
    const ring = UI.ring(44, 5);
    ring.dataset.timer = t.id;
    return h("div.item", { dataset: { timer: t.id } }, ring,
      h("div.main", {}, h("div.big", { dataset: { left: t.id } }, "--:--"), h("div.sub", {}, t.label || `${Math.round(t.duration / 60)} min timer`)),
      t.state === "running" ? h("button.btn-icon", { icon: "pause", onclick: () => mod("pause_timer", { id: t.id }) })
                            : h("button.btn-icon", { icon: "play", onclick: () => mod("resume_timer", { id: t.id }) }),
      h("button.btn-icon", { icon: "x", onclick: () => mod("cancel_timer", { id: t.id }) }));
  },

  // ========================================================= pomodoro panel
  renderPomodoro(panel) {
    const d = this.data.pomodoro;
    if (!d || !d.enabled) return this.disabled(panel, "Pomodoro");
    const mod = (a, args) => Mochi.mod("pomodoro", a, args);
    const phaseName = { idle: "Ready when you are", focus: "Focus", short: "Short break", long: "Long break" }[d.phase];
    const every = d.config.every;
    const dots = h("div.pomo-dots", {}, Array.from({ length: every }, (_, i) => h("span" + (i < d.round % every || (d.round && d.round % every === 0 && d.phase !== "focus") ? ".on" : ""))));
    const paused = d.phase !== "idle" && !d.ends_at;
    const controls = d.phase === "idle"
      ? [h("button.btn.primary", { icon: "play", onclick: () => mod("start") }, "Start focusing")]
      : [paused ? h("button.btn.primary", { icon: "play", onclick: () => mod("resume") }, "Resume")
                : h("button.btn.primary", { icon: "pause", onclick: () => mod("pause") }, "Pause"),
         h("button.btn", { icon: "skip-forward", onclick: () => mod("skip") }, "Skip"),
         h("button.btn.ghost", { icon: "circle-stop", onclick: () => mod("stop") }, "Stop")];

    const cfgField = (key, label) => h("label.cfg", {}, label,
      h("input.field.num", { type: "number", min: 1, max: 240, value: d.config[key],
        onchange: e => mod("set_config", { [key]: Number(e.target.value) }) }));
    const settings = h("div.card.glass.pomo-settings", { dataset: { perch: "0.84" } },
      h("div.row-inline", {}, cfgField("focus", "Focus"), cfgField("short", "Break"), cfgField("long", "Long break"),
        h("label.cfg", {}, "Rounds", h("input.field.num", { type: "number", min: 1, max: 12, value: d.config.every, title: "A long break after this many rounds",
          onchange: e => mod("set_config", { every: Number(e.target.value) }) }))),
      h("label.row-inline", {}, h("input.switch", { type: "checkbox", checked: d.config.block_sites,
        onchange: e => mod("set_config", { block_sites: e.target.checked }) }), "Block distracting sites while it runs"),
      h("div.muted-note", {}, "Minutes. On breaks your music drops to 30% and comes back when focus starts."));

    // The moon itself is drawn in the sky by world.js, exactly where .pomo-moon is.
    panel.replaceChildren(h("div.pomo", {}, h("div.pomo-moon", { dataset: { moon: "1" } }),
      h("div.pomo-main", {}, h("div.pomo-phase", {}, phaseName), h("div.pomo-time#pomo-time", {}, fmtTime(d.config.focus * 60)), dots,
        h("div.row-inline", {}, controls), settings)));
    this.tick();
  },

  // ======================================================= focus mode panel
  renderBlock(panel) {
    const d = this.data.focus;
    if (!d || !d.enabled) return this.disabled(panel, "Focus mode");
    const mod = (a, args) => Mochi.mod("focus", a, args);
    const minutes = h("input.field.num", { type: "number", min: 1, max: 480, value: 50 });
    const block = h("input.switch", { type: "checkbox", checked: true });
    const s = d.session;
    const session = h("div.card.glass", {},
      h("h3", { icon: "target" }, "Focus session"),
      s ? h("div.item", {}, h("span", { icon: s.blocking ? "shield-check" : "target", iconSize: 22 }),
            h("div.main", {}, h("div.big#focus-left", {}, s.ends_at ? "--:--" : "with pomodoro"),
              h("div.sub", {}, s.blocking ? `Blocking ${d.sites.length} sites` : "Not blocking sites")),
            h("button.btn.ghost", { icon: "circle-stop", onclick: () => mod("stop") }, "End"))
        : h("div", {},
            h("div.row-inline", {}, minutes, "minutes", h("button.btn.primary", { icon: "play",
              onclick: () => mod("start", { minutes: Number(minutes.value), block: block.checked }) }, "Start focus")),
            h("label.row-inline", {}, block, "Block the sites below (Windows will ask for permission)")),
      h("div.note-box" + (d.message.includes("declined") || d.message.includes("Couldn't") ? ".warn" : ""), {}, d.message),
      !s && d.blocked_now ? h("button.btn.danger", { icon: "shield-alert", onclick: () => mod("cleanup") }, "Unblock now") : null);

    const sites = h("textarea.field", { rows: 7, spellcheck: false }, d.sites.join("\n"));
    const list = h("div.card.glass", {},
      h("h3", { icon: "ban" }, "Sites to block"),
      sites,
      h("div.row-inline", {}, h("button.btn", { icon: "check", onclick: async () => {
        const r = await mod("set_sites", { sites: sites.value.split(/\s+/).filter(Boolean) });
        if (r) UI.snack(`Saved ${r.length} sites`);
      } }, "Save list")),
      h("div.muted-note", {}, "One site per line. Mochi adds them to your hosts file between clear markers and always removes them when the session ends — even after a crash or restart."));
    panel.replaceChildren(h("div.grid2", {}, session, list));
  },

  // ============================================================ stats panel
  renderStats(panel) {
    const d = this.data.pomodoro;
    if (!d || !d.enabled) return this.disabled(panel, "Pomodoro & stats");
    const s = d.stats;
    const max = Math.max(60, ...s.days.map(x => x.minutes));
    // Columns = weeks (Mon..Sun top to bottom), like GitHub.
    const first = new Date(s.days[0].date + "T00:00");
    const pad = (first.getDay() + 6) % 7;
    const cells = [...Array(pad).fill(null), ...s.days];
    const grid = h("div.heatmap", {}, cells.map(c => c
      ? h("span", { title: `${c.date}: ${Math.round(c.minutes)} min`,
          style: { "--lvl": c.minutes ? (0.25 + 0.75 * c.minutes / max).toFixed(2) : 0 } })
      : h("span.blank")));
    const hours = m => (m / 60).toFixed(1);
    panel.replaceChildren(h("div.stack", {},
      h("div.grid3", {},
        h("div.card.glass.stat", {}, h("div.v", {}, `${s.streak} 🔥`), h("div.k", {}, "day streak")),
        h("div.card.glass.stat", {}, h("div.v", {}, `${hours(s.week_minutes)} h`), h("div.k", {}, "this week")),
        h("div.card.glass.stat", {}, h("div.v", {}, `${hours(s.today_minutes)} h`), h("div.k", {}, "today"))),
      h("div.card.glass", {}, h("h3", { icon: "calendar-days" }, "Focus hours — last 20 weeks"), grid,
        h("div.muted-note", {}, "Every finished pomodoro and focus session counts."))));
  },

  // ================================================== 1-second countdowns
  tick() {
    const now = Date.now();
    const t = this.data.timers;
    if (t && t.enabled) {
      for (const x of t.timers) {
        const left = x.state === "running" ? (x.ends_at - now) / 1000 : x.remaining;
        const el = document.querySelector(`[data-left="${x.id}"]`);
        setText(el, UI.clock(left));
        const ring = document.querySelector(`.ring[data-timer="${x.id}"]`);
        if (ring) UI.setRing(ring, 1 - left / x.duration);
      }
      const sw = t.stopwatch;
      setText($("#sw-time"), fmtLap(sw.elapsed + (sw.running ? (now - sw.started) / 1000 : 0)));
      if (t.sleep) setText($("#sleep-left"), UI.clock((t.sleep.ends_at - now) / 1000));
    }
    const p = this.data.pomodoro;
    if (p && p.enabled && $("#pomo-time")) {
      const left = p.phase === "idle" ? p.config.focus * 60 : (p.ends_at ? (p.ends_at - now) / 1000 : p.remaining);
      setText($("#pomo-time"), UI.clock(left));
      const full = p.phase === "idle" ? 1 : Math.max(0.02, 1 - left / p.total);        // idle: a full moon
      if (Math.abs(full - World.moonFill) > 0.002) { World.moonFill = full; World.wake(); }
    }
    const f = this.data.focus;
    if (f && f.session && f.session.ends_at) setText($("#focus-left"), UI.clock((f.session.ends_at - now) / 1000));
    if (this.sub === "student") Student.tick();
  },
};

function fmtLap(sec) {
  const tenths = Math.floor((sec % 1) * 10);
  return `${fmtTime(Math.floor(sec))}.${tenths}`;
}
