// stage.js - the Stage: a whole-window concert. Mochi dances on your spinning record, the lights take the
// album cover's colours, the lyrics light up word by word, and a small crowd of mochis jumps along.
//
// Open: the Stage button or a double-click on the record. Leave: Esc.
// Mochi's own loop (jelly.js) drives it: Jelly.stage = Stage, and every picture of him is a picture of the
// Stage. So he can be poked, stroked and stretched here too, and when he rests, the Stage rests.
// Its shader takes the graphics driver a few seconds, so that starts quietly in the background once music
// plays on the Music page. Whoever never opens that page never pays for it.

const Stage = {
  VIEW: 4.7, EYE: 1.42, DOWN: 1.36,    // must match stage-shader.js. DOWN = looking straight at the record, as the page shows it
  on: false, spin: 0, speed: 0, wipe: 1, side: 1, beats: 0, clock: 0, last: 0, frames: 0,
  bands: new Array(16).fill(0), jumps: [0, 0], pal: null, line: null,

  init() {
    const button = $("#btn-stage");
    if (!Jelly.gl) return;                                      // no graphics chip: no Stage, and no button for it
    button.hidden = false;
    button.onclick = () => this.open();
    $("#disc-slot").addEventListener("dblclick", () => this.open());
    const S = (value, stiffness, ratio) => new Spring(value).tune(stiffness, ratio);
    this.cam = { turn: S(0, 5, 1), tip: S(0.27, 7, 1), far: S(9.2, 7, 1) };
    this.show = S(0, 9, 1);
    this.beams = [0.42, 0.14, -0.14, -0.42].map(a => S(a, 26, 0.75));

    Mochi.on("page", p => { if (p === "music") return this.prepare(); clearTimeout(this.again); this.leave(true); });
    Mochi.on("media", () => { if (this.on) { this.setArt(); this.song(); } else this.prepare(); });
    Mochi.on("art", () => { if (this.on) this.setArt(); });
    Mochi.on("lyrics", () => { if (this.on) this.words(); });
    Mochi.on("active", on => { if (on && this.on) this.words(); });
    Mochi.on("rhythm", now => { if (this.on) this.bands = this.bands.map((v, i) => v + ((now[i * 2] + now[i * 2 + 1]) / 200 - v) * 0.5); });
    addEventListener("keydown", e => this.onKey(e), true);
    addEventListener("pointermove", () => this.on && this.stir(), { passive: true });
  },

  build() {
    const tool = (icon, tip, act, size = 18) => { const b = h("button.icon-btn", { title: tip, onclick: act }); b.innerHTML = icons.svg(icon, size); return b; };
    this.canvas = h("canvas", { "aria-hidden": "true" });
    this.now = h("div.stage-line", { dir: "auto" });
    this.next = h("div.stage-next", { dir: "auto" });
    this.title = h("div.stage-title", { dir: "auto" });
    this.play = tool("play", "Play / pause (Space)", () => Mochi.call("play_pause"), 24);
    this.play.classList.add("big");
    this.seek = h("input", { type: "range", min: 0, max: 1, step: 0.1, value: 0, "aria-label": "Position in the song",
      oninput: () => { this.dragging = true; setRangeFill(this.seek); },
      onchange: () => { this.dragging = false; this.jumpTo(Number(this.seek.value)); } });
    this.root = h("div#stage", {}, this.canvas,
      h("div.stage-lyrics", {}, this.now, this.next),
      h("div.stage-bar", {}, this.title, this.seek,
        h("div.stage-tools", {}, tool("skip-back", "Previous", () => Mochi.call("previous")), this.play, tool("skip-forward", "Next", () => Mochi.call("next"))),
        h("div.stage-tools.end", {}, tool("expand", "Fullscreen (F11)", () => Mochi.call("toggle_fullscreen"), 17), tool("x", "Leave the Stage (Esc)", () => this.leave(), 19))));
    document.body.append(this.root);

    const gl = this.gl = this.canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false, powerPreference: "low-power" });
    this.canvas.addEventListener("webglcontextlost", e => { e.preventDefault(); this.leave(true); this.look = this.building = null; $("#btn-stage").hidden = true; });
    if (!gl) return false;
    const sharp = gl.getExtension("EXT_texture_filter_anisotropic");       // keeps the cover crisp although it lies flat
    this.art = [null, null].map(() => {
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      for (const way of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, way, gl.CLAMP_TO_EDGE);
      if (sharp) gl.texParameteri(gl.TEXTURE_2D, sharp.TEXTURE_MAX_ANISOTROPY_EXT, 8);
      gl.generateMipmap(gl.TEXTURE_2D);
      return { tex, has: false };
    });
    this.building = glStart(gl, STAGE_SHADER);                 // last, so that nothing here has to wait for it
    return true;
  },

  // ------------------------------------------------------------ in and out
  // Is everything there? Starts building if nobody did yet. true / false, or null: this PC can't do it
  ready() {
    if (this.look) return true;
    if (this.building === undefined && !this.build()) this.building = null;
    if (!this.building) return null;
    if (!glReady(this.gl, this.building)) return false;
    this.look = glFinish(this.gl, this.building);
    if (!this.look) { this.building = null; return null; }
    this.gl.viewport(0, 0, 1, 1);                              // the driver does its last work at the first picture: do that now, unseen
    this.gl.useProgram(this.look.program);
    this.gl.drawArrays(this.gl.TRIANGLES, 0, 3);
    return true;
  },

  // Get ready before you ask for it
  prepare() {
    if (this.preparing || this.look || !Mochi.active || Music.page !== "music" || !Music.state || Music.state.status !== "playing") return;
    this.preparing = setTimeout(() => {
      this.preparing = 0;
      if (Music.page === "music" && Mochi.active && this.ready() === false) this.prepare();          // started, or not done yet: look again
    }, 1500);
  },

  open() {
    if (this.on || !Mochi.active || Music.page !== "music") return;
    const button = $("#btn-stage"), ready = this.ready();
    button.classList.toggle("busy", ready === false);
    if (ready === null) { button.hidden = true; return; }
    if (!ready) { clearTimeout(this.again); this.again = setTimeout(() => this.open(), 120); return; }       // the lights are still being hung
    this.on = true;
    clearTimeout(this.closing);
    document.body.classList.add("on-stage");
    this.hole = this.record();
    World.away = true;
    World.stop();
    Music.updateEnabled();
    this.url = undefined;
    this.setArt();
    this.song();
    this.last = 0;

    const { turn, tip, far } = this.cam;                       // from the page's view of the record down into the hall
    turn.value = 0; tip.value = this.DOWN; far.value = 11.5; far.target = 9.2; tip.target = 0.27;
    if (Jelly.calm.matches) { tip.snap(); far.snap(); }
    this.reveal(true);
    this.closing = setTimeout(() => this.on && document.body.classList.add("stage-full"), Jelly.calm.matches ? 0 : 1000);     // the page under it can rest now
    Jelly.stage = this;
    Jelly.placed = false;                                      // no hop across the page: he is simply there
    Jelly.hop = null;
    Jelly.settle();
    setTimeout(() => this.on && Jelly.jump(innerHeight * 0.16), 420);
    this.stir();
    this.timer = setInterval(() => this.words(), 250);          // also right when nothing moves (reduced motion)
  },

  leave(now = false) {
    if (!this.on) return;
    this.on = false;
    clearInterval(this.timer);
    clearTimeout(this.hush);
    clearTimeout(this.closing);
    document.body.classList.remove("stage-full");
    this.cam.tip.target = this.DOWN;
    const done = () => {
      if (this.on) return;
      document.body.classList.remove("on-stage", "stage-awake");
      Jelly.stage = null;
      Jelly.placed = false;
      Jelly.settle();
      this.canvas.width = this.canvas.height = 1;               // give the memory back
    };
    World.away = false;
    World.wake(700);
    Music.updateEnabled();
    Rhythm.draw();
    if (now || Jelly.calm.matches || !Mochi.active) return done();
    this.hole = this.record();
    this.reveal(false);
    this.closing = setTimeout(done, 430);
  },

  record() { const r = $("#disc-slot").getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, r.width / 2]; },

  // The Stage opens out of the record, and closes back into it
  reveal(open) {
    if (Jelly.calm.matches) return;
    const [x, y, r] = this.hole, all = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y)) + 4;
    const from = `circle(${open ? r : all}px at ${x}px ${y}px)`, to = `circle(${open ? all : r}px at ${x}px ${y}px)`;
    this.root.animate([{ clipPath: from, opacity: open ? 0.4 : 1 }, { opacity: 1, offset: open ? 0.25 : 0.7 }, { clipPath: to, opacity: open ? 1 : 0 }],
      { duration: open ? 950 : 440, easing: open ? "cubic-bezier(.6,0,.2,1)" : "cubic-bezier(.4,0,.7,1)", fill: open ? "none" : "forwards" });
    if (open) for (const a of this.root.getAnimations()) if (a.playState === "finished") a.cancel();
  },

  onKey(e) {
    if (!this.on || e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.key === "Escape") this.leave();
    else if (e.key === " " && e.target.tagName !== "BUTTON") Mochi.call("play_pause");
    else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && e.target !== this.seek && Music.state)
      this.jumpTo(songPos(Music.state) + (e.key === "ArrowLeft" ? -10 : 10));
    else return;
    e.preventDefault();
    e.stopImmediatePropagation();                               // Esc only leaves the Stage, not fullscreen too
  },

  jumpTo(seconds) {
    const s = Music.state;
    if (!s || !s.duration) return;
    const t = Math.max(0, Math.min(s.duration - 1, seconds));
    Mochi.call("seek", t);
    movedTo(s, t);
    this.words();
  },

  // The buttons show while the mouse moves, then leave you alone with the music
  stir() {
    if (!document.body.classList.contains("stage-awake")) { this.second = null; document.body.classList.add("stage-awake"); }
    clearTimeout(this.hush);
    this.hush = setTimeout(() => {
      if (this.root.querySelector(".stage-bar:hover")) return this.stir();
      document.body.classList.remove("stage-awake");
    }, 2600);
  },

  // ------------------------------------------------------------ the song
  song() {
    const s = Music.state, idle = !s || s.status === "idle";
    this.title.replaceChildren(h("b", {}, idle ? "Nothing playing" : s.title || "Unknown title"), h("span", {}, idle ? "" : s.artist || ""));
    this.play.innerHTML = icons.svg(!idle && s.status === "playing" ? "pause" : "play", 24);
    this.seek.disabled = idle || !s.duration;
    this.seek.max = Math.max(1, (s && s.duration) || 1);
    this.words();
    Jelly.wake(600);
  },

  async setArt() {
    const s = Music.state, art = s && s.status !== "idle" ? Music.arts.get(s.art_id) : null, url = art ? art.url : null;
    if (url === this.url) return;
    const first = this.url === undefined;
    this.url = url;
    let bmp = null;
    if (url) {
      try {
        const full = await createImageBitmap(await (await fetch(url)).blob()), side = Math.min(full.width, full.height);
        bmp = await createImageBitmap(full, (full.width - side) / 2, (full.height - side) / 2, side, side, { resizeWidth: 512, resizeHeight: 512, resizeQuality: "high" });
        full.close();
      } catch (_) { bmp = null; }                               // no picture: a plain label in the cover's colours
    }
    if (url !== this.url || !this.look) { if (bmp) bmp.close(); return; }   // the next song was faster
    const { gl } = this;
    this.art.reverse();                                         // [0] = this song, [1] = the one before
    this.art[0].has = !!bmp;
    if (bmp) {
      gl.bindTexture(gl.TEXTURE_2D, this.art[0].tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bmp);
      gl.generateMipmap(gl.TEXTURE_2D);
      bmp.close();
    }
    this.wipe = first || Mochi.catchingUp ? 1 : 0;
    Jelly.wake(1200);
  },

  // Which line is being sung, and how far along it is. Lyrics only tell us when a line starts, so the
  // words are spread over it by their length: close enough that it feels sung.
  words() {
    const s = Music.state, idle = !s || s.status === "idle", lines = !idle && Lyrics.status === "synced" && Lyrics.renderedData ? Lyrics.renderedData.lines : null;
    const pos = s ? songPos(s) : 0;
    const second = Math.floor(pos * 2);                         // the slider: twice a second, and only while you can see it
    if (!this.dragging && second !== this.second && document.body.classList.contains("stage-awake")) { this.second = second; this.seek.value = pos; setRangeFill(this.seek); }
    if (!lines) {
      return this.say(`${idle}|${s && s.title}`, idle ? "Put a song on ♪" : s.title || "♪", idle ? "Mochi is waiting backstage" : s.artist || "", null);
    }
    const at = pos + LYRIC_LEAD;
    let i = -1;
    while (i + 1 < lines.length && lines[i + 1].t <= at) i++;
    const line = lines[i], after = lines[i + 1], key = `${Lyrics.renderedData.key}|${i}`;
    if (key !== this.line) {
      const text = line ? line.text : s.title, next = after && after.text;
      this.say(key, text || "♪", next || (line ? "" : s.artist || ""), line && line.text ? line.t : null, after ? after.t : s.duration || 1e9);
    }
    if (this.times) this.parts.forEach((el, n) => { const on = at >= this.times[n]; if (on !== el.lit) { el.lit = on; el.classList.toggle("lit", on); } });
  },

  // Put a line up. from/to = when it's sung (seconds); null = all of it is lit
  say(key, text, next, from, to) {
    if (key === this.line) return;
    this.line = key;
    const old = this.now;
    this.now = h("div.stage-line", { dir: "auto" });
    this.now.classList.toggle("long", text.length > 46);
    this.parts = text.split(/\s+/).filter(Boolean).map((word, i) => {
      const el = h("span", {}, word);
      el.style.setProperty("--i", i);
      return el;
    });
    this.now.append(...this.parts.flatMap((el, i) => i ? [" ", el] : [el]));
    old.replaceWith(this.now);
    if (Mochi.active && !Jelly.calm.matches && old.textContent) {        // the old line floats away
      old.classList.add("gone");
      this.root.querySelector(".stage-lyrics").append(old);
      old.animate([{ opacity: 0.8, transform: "none", filter: "blur(0)" }, { opacity: 0, transform: "translateY(-46px) scale(0.96)", filter: "blur(6px)" }], { duration: 480, easing: "ease-out" })
        .finished.catch(() => {}).finally(() => old.remove());
    }
    this.next.textContent = next;
    this.times = null;
    if (from === null) { for (const el of this.parts) el.classList.add("lit"); return; }
    const weights = this.parts.map(el => el.textContent.length + 1.6), sum = weights.reduce((a, b) => a + b, 0);
    const length = Math.max(0.3, Math.min((to - from) * 0.86, sum * 0.105));            // singers rarely stretch a line forever
    let t = from;
    this.times = weights.map(w => { const at = t; t += w / sum * length; return at; });
  },

  // ------------------------------------------------------------ the show
  beat(side) {
    this.jumps[side > 0 ? 0 : 1] = this.clock;                 // half of the crowd jumps on every beat
    if (++this.beats % 4 === 0) {                              // the lights take a new position every bar
      const n = this.beats / 4, wide = 0.16 + 0.24 * (n % 3) / 2;
      this.beams.forEach((b, i) => { const home = [1, 0.35, -0.35, -1][i]; b.target = home * wide * (n % 2 ? 1 : 1.5) + (n % 4 === 3 ? 0.22 * (i % 2 ? 1 : -1) : 0); });
    }
  },

  fps(now) {
    if (this.cam.tip.settled(0.004) && this.show.settled(0.01) && this.wipe >= 1 && !Jelly.grab && !Jelly.hop && now > Jelly.until) {
      if (Jelly.calm.matches) return 0;
      if (Jelly.mood !== "dance") return now - Jelly.touched < 25000 ? 20 : 0;
      return 30;
    }
    return 60;
  },

  // Where his feet are on the screen, seen by the camera
  spot() {
    const tip = this.cam.tip.value, far = this.cam.far.value, H = innerHeight;
    const k = far / (far + this.EYE * Math.sin(tip)) * H / this.VIEW;
    return { x: innerWidth / 2, y: H / 2 + this.EYE * Math.cos(tip) * k, size: 1.84 * k };
  },

  colours() {
    const white = [1, 1, 1], p = this.pal, dim = 0.45 + 0.55 * this.show.value;
    return {
      uTint: mix(p[0], white, 0.35), uAccent: p[0],
      uKey: [0.35, 0.95, 0.85],
      uKeyCol: mix(p[1], white, 0.78).map(x => x * dim),
      uSkyCol: mix(p[2], white, 0.35).map(x => x * 0.85 * dim),
      uGroundCol: mix(p[0], white, 0.25).map(x => x * 0.60 * dim),
    };
  },

  step(dt) {
    const s = Music.state, playing = !!s && s.status === "playing", idle = !s || s.status === "idle", c = this.cam;
    this.clock += dt;
    this.show.target = playing ? 1 : idle ? 0.10 : 0.34;
    this.show.step(dt);
    for (const b of this.beams) b.step(dt);
    const look = Jelly.mouse && performance.now() - Jelly.touched < 5000 ? [Jelly.mouse[0] / innerWidth - 0.5, Jelly.mouse[1] / innerHeight - 0.5] : [0, 0];
    if (this.on) { c.turn.target = Math.sin(this.clock * 0.16) * 0.16 - look[0] * 0.30; c.tip.target = 0.27 + Math.sin(this.clock * 0.11) * 0.025 + look[1] * 0.10; }
    for (const k in c) c[k].step(dt);
    this.speed += ((playing ? 3.49 : 0) - this.speed) * (1 - Math.exp(-dt * 1.6));          // 33 turns a minute, with some weight to it
    this.spin = (this.spin + this.speed * dt) % (Math.PI * 2);
    this.wipe = Math.min(1, this.wipe + dt / 0.9);
    if (!playing) this.bands = this.bands.map(v => v * Math.exp(-dt * 4));
    const goal = World.palTarget || [Jelly.accent || [0.96, 0.65, 0.80], [0.60, 0.45, 0.95], [0.40, 0.70, 0.95]];
    this.pal = this.pal ? this.pal.map((v, i) => mix(v, goal[i], 1 - Math.exp(-dt * 3))) : goal;
  },

  draw() {
    const now = performance.now(), dt = this.last ? Math.min(0.05, (now - this.last) / 1000) : 0.016;
    this.last = now;
    this.step(dt);
    if (this.on) this.words();
    const { gl } = this, { program, u } = this.look, W = innerWidth, H = innerHeight, s = Jelly.s;
    const px = Math.min(devicePixelRatio || 1, Math.sqrt(1.05e6 / (W * H))), w = Math.round(W * px), hh = Math.round(H * px);    // at most a million pixels, then stretched
    if (this.canvas.width !== w || this.canvas.height !== hh) { this.canvas.width = w; this.canvas.height = hh; }
    gl.viewport(0, 0, w, hh);
    gl.useProgram(program);
    this.pal ||= [[1, 0.6, 0.8], [0.6, 0.5, 1], [0.4, 0.7, 1]];
    Jelly.uniforms(gl, u, this.VIEW / hh);
    const jump = t => { const p = (this.clock - t) / 0.34; return p > 0 && p < 1 && this.clock > 0.4 ? Math.sin(p * Math.PI) : 0; };
    const lift = Jelly.air + Math.max(0, (this.spot().y - s.y.value) / Jelly.unit());
    const one = { uTime: this.clock % 5000, uBass: Math.min(1, Math.max(0, s.glow.value)), uShow: this.show.value, uSpin: this.spin, uLift: lift, uWipe: this.wipe,
      uNewArt: this.art[0].has ? 1 : 0, uOldArt: this.art[1].has ? 1 : 0 };
    for (const name in one) gl.uniform1f(u[name], one[name]);
    gl.uniform2f(u.uRes, w, hh);
    gl.uniform2f(u.uHop, jump(this.jumps[0]), jump(this.jumps[1]));
    gl.uniform3f(u.uEye, this.cam.turn.value, this.cam.tip.value, this.cam.far.value - 0.35 * one.uBass);
    gl.uniform4f(u.uBeam, ...this.beams.map(b => b.value));
    gl.uniform1fv(u.uBand, this.bands);
    gl.uniform3fv(u.uPal, this.pal.flat());
    this.art.forEach((a, i) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, a.tex); gl.uniform1i(i ? u.uOld : u.uNew, i); });
    gl.activeTexture(gl.TEXTURE0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    this.frames++;
  },
};
