// island.js - draws the Dynamic Island.
//
// Python decides WHICH state to show (backend/island.py) and sends it as an "island" message.
// This file morphs the black shape there with springs and swaps the content.
//
//   1. the old content blurs out quickly
//   2. the shape springs to its new size (width, height and corner radius together)
//   3. at 60% of the way, the new content fades in: blurred -> sharp, 0.9 -> 1

//                       width, height, corner radius
const SHAPES = {
  idle:              [120, 32, 16],
  peek:              [230, 36, 18],
  music:             [220, 36, 18],
  activity:          [150, 36, 18],
  volume:            [220, 36, 18],
  expanded:          [380, 170, 38],
  activity_expanded: [300, 84, 32],
  alert:             [330, 58, 29],
  menu:              [210, 166, 26],
  listening:         [260, 40, 20],
  thinking:          [330, 44, 22],
  answer:            [380, 104, 34],
};
const BESIDE_MUSIC = { listening: 34, thinking: 34, answer: 0 };   // px wider while the little record shares the island
const TOP = 10, BUBBLE = 36, GAP = 9;      // px
const HIDDEN_BUBBLE = -BUBBLE / 2 - 2;     // the bubble's centre when it's inside the island

const Island = {
  view: { state: "idle", faded: false, bubble: false },
  key: "idle",
  arts: new Map(),
  media: { status: "idle", source: { kind: "none", name: "" } },

  init() {
    icons.render();
    this.stage = $("#stage");
    this.skin = $("#skin");
    this.views = Object.fromEntries($$(".view").map(v => [v.dataset.view, v]));
    this.discs = {
      music: new Vinyl($("#disc-small"), { clocked: true, artSize: 80 }),
      expanded: new Vinyl($("#disc-big"), { clocked: true, artSize: 80 }),
      alert: new Vinyl($("#disc-alert"), { clocked: true, artSize: 80 }),
      voice: new Vinyl($("#disc-voice"), { clocked: true, artSize: 80 }),
    };
    this.bars = { music: $$('[data-view="music"] .wave i'), expanded: $$('[data-view="expanded"] .wave i') };
    const [w, h, r] = SHAPES.idle;
    this.s = {
      w: [new Spring(w), 0.1], h: [new Spring(h), 0.1], r: [new Spring(r), 0.1],
      bubble: [new Spring(HIDDEN_BUBBLE), 0.05],     // bubble centre, measured from the island's right edge
      press: [new Spring(1), 0.0005],
    };
    this.springs = new SpringSet(this.s, () => this.draw(), () => this.rest());
    this.views.idle.classList.add("on");
    this.draw();
    this.bindMouse();
    this.bindControls();

    Mochi.on("island", v => this.apply(v));
    Mochi.on("ping", () => Mochi.call("island_event", "pong"));
    Mochi.on("art", a => {
      this.arts.set(a.id, a);
      while (this.arts.size > 4) this.arts.delete(this.arts.keys().next().value);
      if (this.media.art_id === a.id) this.applyArt();
    });
    Mochi.on("media", m => this.onMedia(m));
    Mochi.on("volume", v => this.onVolume(v));
    Mochi.on("voice_level", v => this.onLevel(v));
    Mochi.on("active", on => { if (!on) this.springs.finish(); this.updateMotion(); });
    Mochi.start("island").then(() => this.reportBounds());
  },

  // ================================================================ state -> shape
  // The first use of every blur and filter makes the graphics card compile it, which dropped
  // frames the first time the island opened. So: rehearse once, practically invisible.
  async rehearse() {
    const wait = ms => new Promise(done => setTimeout(done, ms));
    this.rehearsing = true;
    this.stage.style.transition = "none";
    this.stage.style.opacity = 0.01;                    // not 0: then nothing would be drawn at all
    this.stage.classList.add("moving");
    for (const name of ["expanded", "alert", "music"]) {
      this.views[name].classList.add("on");
      this.s.w[0].target = SHAPES[name][0];
      this.s.h[0].target = SHAPES[name][1];
      $("#blobs").classList.toggle("goo", name === "music");
      this.springs.kick();
      await wait(180);
      this.views[name].classList.remove("on");
    }
    this.springs.finish();
    this.rehearsing = false;
    this.key = "";                                      // draw the real state from scratch
    this.apply(this.latest);
    this.springs.finish();
    this.stage.style.opacity = "";
    await wait(50);
    this.stage.style.transition = "";
  },

  apply(view) {
    this.latest = view;
    if (this.rehearsing) return;
    if (!this.rehearsed && Mochi.active && view.animations !== false) {
      this.rehearsed = true;
      return this.rehearse();
    }
    const old = this.view;
    this.view = view;
    this.animate = view.animations !== false;
    document.body.classList.toggle("no-motion", !this.animate);
    this.stage.classList.toggle("faded", view.faded);
    this.fillContent(view);
    this.shareWithMusic(view, old);

    const key = view.state === "alert" ? `alert-${view.alert.id}` : `${view.state}${this.tuned ? "+music" : ""}`;
    if (key !== this.key) this.morph(key, view, old);
    if (!!view.bubble !== !!old.bubble) this.split(view.bubble);
    this.updateMotion();
  },

  // You talk to Mochi while a song is on (or paused): both live in ONE island. The little record
  // keeps its spot, its angle and its spin; the island only grows around it.
  shareWithMusic(view, old) {
    const talking = view.state in BESIDE_MUSIC, aura = $("#aura");
    this.tuned = talking && this.media.status !== "idle";
    if (this.tuned && old && !(old.state in BESIDE_MUSIC)) {
      const from = this.discs[old.state] || this.discs.music, disc = this.discs.voice;
      disc.angle = from.angle || 0;
      disc.rate = this.playing ? 1 : 0;
      disc.spin.style.transform = `rotate(${disc.angle}deg)`;
    }
    this.stage.classList.toggle("tuned", this.tuned);
    this.stage.dataset.state = view.state;
    aura.className = `aura ${talking ? view.state : ""}`;
    if (view.state !== "listening") aura.style.setProperty("--level", 0);
  },

  disc() { return this.discs[this.view.state in BESIDE_MUSIC ? (this.tuned ? "voice" : "") : this.view.state]; },

  morph(key, view) {
    const { w, h, r } = this.shape();
    let [tw, th, tr] = SHAPES[view.state];
    if (this.tuned) tw += BESIDE_MUSIC[view.state];
    const growing = tw * th > w.target * h.target;
    const speed = view.speed === "fast" ? 1.8 : 1;
    // Growing overshoots a little; shrinking lands almost without a bounce.
    const [stiffness, ratio] = growing ? [260, 0.7] : [300, 0.95];
    const start = [w.value, h.value];
    for (const [spring, target] of [[w, tw], [h, th], [r, tr]]) {
      spring.tune(stiffness * speed, ratio);
      spring.target = target;
    }
    if (view.state === "alert") {                            // an extra little push
      w.velocity += view.alert.kind === "track" ? 500 : 250;
      if (view.alert.kind !== "track") h.velocity += 260;
    }

    this.key = key;
    this.progress = () => {
      const dw = tw - start[0], dh = th - start[1];
      return Math.abs(dw) >= Math.abs(dh)
        ? (Math.abs(dw) < 1 ? 1 : (w.value - start[0]) / dw)
        : (h.value - start[1]) / dh;
    };
    for (const v of Object.values(this.views)) v.classList.remove("on");
    this.incoming = this.views[view.state];
    this.reportBounds(true);
    this.go();
  },

  split(on) {
    const speed = this.view.speed === "fast" ? 1.8 : 1;
    const b = this.s.bubble[0];
    b.tune((on ? 150 : 210) * speed, on ? 0.72 : 1);
    b.target = on ? GAP + BUBBLE / 2 : HIDDEN_BUBBLE;
    $("#blobs").classList.add("goo");                        // only while the drops are moving
    this.reportBounds(true);
    this.go();
  },

  shape() {
    return { w: this.s.w[0], h: this.s.h[0], r: this.s.r[0] };
  },

  go() {
    this.stage.classList.add("moving");
    if (this.animate === false || !Mochi.active) this.springs.finish(); else this.springs.kick();
  },

  draw() {
    const { w, h, r } = this.shape();
    const width = Math.max(20, w.value), height = Math.max(20, h.value);
    const radius = Math.min(r.value, height / 2);
    for (const el of [$("#blob"), this.skin, $("#aura")]) {
      el.style.width = `${width}px`;
      el.style.height = `${height}px`;
      el.style.borderRadius = `${radius}px`;
      el.style.transform = `translateX(${-width / 2}px)`;
    }
    const b = this.s.bubble[0].value;
    const out = Math.max(0, Math.min(1, (b - HIDDEN_BUBBLE) / (GAP + BUBBLE - HIDDEN_BUBBLE - BUBBLE / 2)));
    const place = `translate(${width / 2 + b - BUBBLE / 2}px, ${(SHAPES.music[1] - BUBBLE) / 2}px) scale(${0.6 + 0.4 * out})`;
    $("#bubble-blob").style.transform = $("#bubble").style.transform = place;
    $("#bubble-blob").style.visibility = $("#bubble").style.visibility = out > 0.01 ? "visible" : "hidden";
    $("#bubble").style.opacity = Math.max(0, (out - 0.6) / 0.4);
    this.stage.style.transform = `scale(${this.s.press[0].value})`;

    if (this.incoming && this.progress() >= 0.6) {
      this.incoming.classList.add("on");
      this.incoming = null;
    }
  },

  rest() {
    if (this.incoming) { this.incoming.classList.add("on"); this.incoming = null; }
    $("#blobs").classList.remove("goo");
    clearTimeout(this.calm);
    this.calm = setTimeout(() => this.springs.raf || this.stage.classList.remove("moving"), 350);  // after the last fade
    this.reportBounds();
  },

  // Tell Python where the island is, so clicks everywhere else go to the app underneath.
  // While it moves, that's the old and the new shape together.
  reportBounds(moving = false) {
    const { w, h } = this.shape();
    const mid = innerWidth / 2;
    const width = moving ? Math.max(w.value, w.target) : w.target;
    const height = moving ? Math.max(h.value, h.target) : h.target;
    const rects = [[mid - width / 2, TOP, width, height]];
    if (this.view.bubble) rects.push([mid + w.target / 2 + GAP, TOP, BUBBLE, BUBBLE]);
    const text = JSON.stringify(rects);
    if (text === this.sentBounds) return;
    this.sentBounds = text;
    Mochi.call("island_event", "bounds", { rects });
  },

  // ================================================================ content
  fillContent(view) {
    if (view.alert) {
      const a = view.alert, track = a.kind === "track";
      this.views.alert.classList.toggle("track", track);
      this.views.alert.classList.toggle("sticky", a.sticky);
      $("#alert-title").textContent = a.title;
      $("#alert-body").textContent = a.body;
      this.setIcon($("#alert-icon"), a.icon, 20);
    }
    if (typeof view.volume === "number") {
      $("#vol-num").textContent = Math.round(view.volume * 100);
      $("#vol-fill").style.transform = `scaleX(${view.volume})`;
      this.setIcon($("#vol-glyph"), view.volume ? "volume-2" : "volume-x", 16);
    }
    if (view.voice) {
      const v = view.voice;
      this.setText($("#heard"), v.text || "One moment…");
      if (view.state === "answer") this.setText($("#said"), v.text);
      $("#yesno").hidden = v.phase !== "confirm";
      if (v.phase === "listening") this.levels = null;
    }
    if (view.state === "peek") {
      $("#peek-clock").textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    }
    const act = view.activity;
    if (act) {
      this.ring($("#bubble-icon"), act, 30, 14);
      for (const el of $$('[data-act="icon"]')) this.ring(el, act, el.classList.contains("big") ? 48 : 26, el.classList.contains("big") ? 22 : 13);
      for (const el of $$('[data-act="label"]')) el.textContent = act.label;
      this.stage.dataset.act = act.kind;
    }
    // No bubble (switched off, or expanded): the countdown is shown next to the waveform.
    $("#music-chip").hidden = !act || view.bubble;
    $("#big-chip").hidden = !act;
    this.tick();
  },

  // Your voice, 20 times a second while the microphone is on: the newest loudness enters in the
  // middle and travels outwards.
  onLevel(level) {
    const bars = this.levelBars ||= $$("#levels i"), mid = (bars.length - 1) / 2;
    $("#aura").style.setProperty("--level", Math.min(1, level).toFixed(2));      // the light answers your voice
    this.levels = [level, ...(this.levels || [])].slice(0, mid + 1);
    bars.forEach((bar, i) => {
      const v = this.levels[Math.abs(i - mid)] || 0;
      bar.style.transform = `scaleY(${Math.max(0.14, v * (1 - Math.abs(i - mid) * 0.08)).toFixed(2)})`;
    });
  },

  setIcon(el, name, size) {
    if (el.dataset.name === name) return;
    el.dataset.name = name;
    el.innerHTML = icons.svg(name, size);
  },

  // The activity's icon, inside a progress ring when we know how long it is in total.
  ring(el, act, size, iconSize) {
    const id = `${act.icon}|${act.total ? 1 : 0}|${size}`;
    if (el.dataset.name !== id) {
      el.dataset.name = id;
      const r = size / 2 - 2, c = 2 * Math.PI * r;
      el.innerHTML = icons.svg(act.icon, iconSize) + (act.total
        ? `<svg class="ring" viewBox="0 0 ${size} ${size}" width="${size}" height="${size}"><circle cx="${size / 2}" cy="${size / 2}" r="${r}"/>` +
          `<circle class="bar" cx="${size / 2}" cy="${size / 2}" r="${r}" pathLength="1" stroke-dasharray="1" stroke-dashoffset="0"/></svg>` : "");
    }
  },

  // Seconds left (or gone, for the stopwatch).
  seconds(act) {
    const now = Date.now();
    if (act.kind === "stopwatch") return Math.floor(act.elapsed + (act.started ? (now - act.started) / 1000 : 0));
    return Math.max(0, Math.ceil(act.ends_at ? (act.ends_at - now) / 1000 : act.remaining || 0));
  },

  // Once a second while a countdown or the seek bar is visible.
  tick() {
    const act = this.view.activity;
    if (act) {
      const sec = this.seconds(act), text = fmtTime(sec);
      const compact = act.kind === "pomodoro" ? `${Math.ceil(sec / 60)}m` : text;
      for (const el of $$('[data-act="time"]')) this.setText(el, el.classList.contains("huge") ? text : compact);
      this.setText($("#music-chip"), compact);
      this.setText($("#big-chip"), `${act.label} ${text}`);
      if (act.total) for (const bar of $$(".ring .bar")) bar.style.strokeDashoffset = 1 - Math.min(1, sec / act.total);
      $("#bubble").title = `${act.label} ${text}`;
    }
    if (this.view.state === "expanded" && !this.seeking) {
      const pos = songPos(this.media);
      $("#seek").value = pos;
      setRangeFill($("#seek"));
      this.setText($("#pos"), fmtTime(pos));
    }
  },

  setText(el, text) {
    if (el.textContent !== text) el.textContent = text;
  },

  onMedia(m) {
    this.media = m;
    this.playing = m.status === "playing";
    this.setText($("#title"), m.title || "Unknown title");
    this.setText($("#artist"), m.artist || m.album || "");
    this.setText($("#source"), m.source.name || "");
    $("#source").hidden = !m.source.name;
    $("#seek").disabled = !m.duration;
    $("#seek").max = Math.max(1, m.duration || 1);
    this.setText($("#dur"), fmtTime(m.duration));
    this.setIcon($("#play"), this.playing ? "pause" : "play", 22);
    this.applyArt();
    if (this.view.state in BESIDE_MUSIC && !this.rehearsing && this.tuned !== (m.status !== "idle")) this.apply(this.view);     // a song began or ended while you talk
    this.updateMotion();
    this.tick();
  },

  applyArt() {
    const art = this.media.status === "idle" ? null : this.arts.get(this.media.art_id);
    for (const disc of Object.values(this.discs)) disc.setArt(art ? art.url : null);
    Mochi.setAccent(art ? art.accent : null);
  },

  onVolume(v) {
    const has = v && typeof v.value === "number", input = $("#volume");
    input.disabled = !has;
    if (has && !this.volumeDragging) input.value = Math.round(v.value * 100);
    setRangeFill(input);
    this.setIcon($("#vol-icon"), has && v.value === 0 ? "volume-x" : "volume-2", 15);
  },

  // One clock moves the disc and the waveform together. The small island gets 10 pictures a
  // second (at 24 px you can't tell), the expanded one 30. No music on screen = no clock.
  beat(on, fps) {
    if (this.beatFps === (on ? fps : 0)) return;
    this.beatFps = on ? fps : 0;
    clearInterval(this.beatTimer);
    if (!on) return;
    let last = performance.now();
    this.beatTimer = setInterval(() => {
      const now = performance.now(), disc = this.disc();
      if (disc) disc.advance(now - last);
      last = now;
      const bars = this.bars[this.view.state];
      if (bars && this.playing) {
        // three sine waves of different speed per bar: looks like sound, never repeats visibly
        bars.forEach((bar, i) => {
          const t = now / 1000, v = Math.sin(t * 7.1 + i * 1.9) + Math.sin(t * 4.3 + i * 2.7) + Math.sin(t * 11.3 + i);
          bar.style.transform = `scaleY(${(0.6 + v * 0.14).toFixed(2)})`;
        });
      }
    }, 1000 / fps);
  },

  // Only what's on screen may move: discs, waveform and the 1-second timer.
  updateMotion() {
    const state = this.view.state, shown = this.disc();
    document.body.classList.toggle("playing", !!this.playing);
    for (const disc of Object.values(this.discs)) {
      disc.setPlaying(this.playing);
      disc.setEnabled(Mochi.active && this.animate !== false && disc === shown);
    }
    clearTimeout(this.windDown);
    const spinning = Mochi.active && this.animate !== false && !!shown;
    if (this.playing || !spinning) this.beat(spinning, state === "expanded" ? 30 : 10);
    else this.windDown = setTimeout(() => this.beat(false), 1800);   // let the record come to a stop first
    const ticking = Mochi.active && !this.view.faded && (this.view.activity || (state === "expanded" && this.playing));
    if (ticking && !this.timer) this.timer = setInterval(() => this.tick(), 1000);
    if (!ticking && this.timer) { clearInterval(this.timer); this.timer = 0; }
  },

  // ================================================================ mouse
  bindMouse() {
    const press = (down) => {
      this.s.press[0].tune(700, down ? 1 : 0.45);
      this.s.press[0].target = down ? 0.96 : 1;
      this.go();
    };
    let from = null, dragged = false;
    const isControl = e => e.target.closest("button, input, label");

    addEventListener("pointerdown", e => {
      if (e.button !== 0 || isControl(e)) return;
      from = e.screenX;
      dragged = false;
      press(true);
    });
    addEventListener("pointermove", e => {
      const compact = !["expanded", "activity_expanded", "menu", "alert", "listening", "thinking", "answer"].includes(this.view.state);
      if (from === null || dragged || !compact || Math.abs(e.screenX - from) < 6) return;
      dragged = true;                                  // from here on Python moves the window
      Mochi.call("island_event", "drag");
    });
    const release = () => { if (from !== null) { from = null; press(false); } };
    addEventListener("pointerup", release);
    addEventListener("pointercancel", release);
    document.addEventListener("mouseleave", release);

    addEventListener("click", e => {
      if (isControl(e) || dragged) return;
      const target = this.view.voice ? "voice" : this.view.state === "alert" ? "alert" : e.target.closest("#bubble") ? "bubble" : "main";
      Mochi.call("island_event", "click", { target });
    });
    addEventListener("contextmenu", e => { e.preventDefault(); Mochi.call("island_event", "menu"); });

    // Wheel = volume. Collected for 40 ms, so a fast wheel doesn't flood Python.
    let steps = 0, timer = 0;
    addEventListener("wheel", e => {
      e.preventDefault();
      steps -= e.deltaY / 100;
      timer ||= setTimeout(() => {
        Mochi.call("island_event", "scroll", { steps });
        steps = timer = 0;
      }, 40);
    }, { passive: false });
  },

  bindControls() {
    for (const [id, icon, method] of [["#prev", "skip-back", "previous"], ["#play", "play", "play_pause"], ["#next", "skip-forward", "next"]]) {
      this.setIcon($(id), icon, id === "#play" ? 22 : 18);
      $(id).onclick = () => Mochi.call(method);
    }
    this.setIcon($("#peek-play i"), "play", 13);
    $("#peek-play").onclick = () => Mochi.call("play_pause");
    Mochi.on("player", p => {                          // "Opening Spotify…" while Python starts it
      const busy = p.phase === "opening";
      $("#peek-play").hidden = busy;
      $("#peek-note").hidden = !busy;
      this.setText($("#peek-note"), busy ? p.message : "");
    });
    for (const [id, approved] of [["#say-yes", true], ["#say-no", false]])
      $(id).onclick = () => this.view.voice && Mochi.call("module_call", "ai", "confirm", { id: this.view.voice.id, approved });
    $("#open-music").onclick = () => Mochi.call("island_event", "click", { target: "art" });
    for (const b of $$("[data-item]")) b.onclick = () => Mochi.call("island_event", "choose", { item: b.dataset.item });

    const seek = $("#seek"), volume = $("#volume");
    seek.addEventListener("input", () => {
      this.seeking = true;
      setRangeFill(seek);
      this.setText($("#pos"), fmtTime(seek.value));
    });
    seek.addEventListener("change", () => {
      this.seeking = false;
      movedTo(this.media, Number(seek.value));
      Mochi.call("seek", Number(seek.value));
    });
    let timer = 0;
    volume.addEventListener("input", () => {
      this.volumeDragging = true;
      setRangeFill(volume);
      timer ||= setTimeout(() => { timer = 0; Mochi.call("set_volume", Number(volume.value) / 100); }, 60);
    });
    volume.addEventListener("change", () => { this.volumeDragging = false; });
  },
};

document.addEventListener("DOMContentLoaded", () => Island.init());
