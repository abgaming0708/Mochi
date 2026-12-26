// jelly.js - Mochi's behaviour: one little creature who lives in the whole main window.
//
//   * he stands on the page you're on (every page has a perch) and hops along when you change page
//   * he follows the mouse with his eyes; poke him, stroke him, or grab him and pull: he's jelly
//   * he dances to the real beat with headphones on, puts on glasses while you focus, and falls asleep
//     when nobody is there
//
// His look comes from jelly-shader.js, his mood from mascot.js. Every movement is a real spring.
// Nothing is drawn while he's asleep and still. Without a graphics chip he's the flat SVG Mochi instead.

const Jelly = {
  VIEW: 3.2,                          // his canvas is 3.2 units wide; he is about 1.84
  UP: 0.84,                           // from his feet to the middle of the canvas
  RIM: 0.055,                         // his round front hangs over an edge by this much of his size
  mood: "sleep", page: "home", scale: 1,
  hop: null, grab: null, perch: null,
  host: null,                         // the card with his first questions, while it's open (welcome.js)
  stage: null,                        // the Stage while he's performing there (stage.js)
  air: 0, airSpeed: 0, side: 1, beatAt: 0, heard: 0, bassSlow: 0, stroke: 0, happyUntil: 0, talkUntil: 0, nextBlink: 0, nextPuff: 0,
  raf: 0, timer: 0, until: 0, touched: 0, last: 0, clock: 0, frames: 0,

  init() {
    const S = (value, stiffness, ratio) => new Spring(value).tune(stiffness, ratio);
    this.s = {
      x: S(0, 260, 0.9), y: S(0, 260, 0.9), size: S(110, 90, 0.9),
      turn: S(0, 70, 0.75), tilt: S(0, 120, 0.42), lean: S(0, 130, 0.22), squash: S(1, 260, 0.26), sway: S(0, 90, 0.16),
      lookX: S(0, 140, 0.9), lookY: S(0, 140, 0.9), open: S(1, 900, 1), mouth: S(0, 300, 0.8),
      happy: S(0, 400, 1), sleepy: S(1, 60, 1), blush: S(0, 60, 1), glasses: S(0, 160, 0.6), phones: S(0, 160, 0.55), glow: S(0, 200, 0.8),
      pullX: S(0, 420, 0.8), pullY: S(0, 420, 0.8),
    };
    this.calm = matchMedia("(prefers-reduced-motion: reduce)");
    this.canvas = h("canvas", { "aria-hidden": "true" });
    this.hit = h("div.jelly-hit");
    this.bubble = h("div.mascot-bubble");
    this.box = h("div#jelly", {}, this.canvas, this.hit, this.bubble);
    document.body.append(this.box);
    if (!this.build()) this.useFlat();
    this.canvas.addEventListener("webglcontextlost", e => { e.preventDefault(); this.useFlat(); });

    this.hit.addEventListener("pointerdown", e => this.onGrab(e));
    this.hit.addEventListener("pointermove", e => this.onStroke(e));
    addEventListener("pointermove", e => this.onMouse(e), { passive: true });
    addEventListener("pointerup", () => this.onRelease());
    addEventListener("pointercancel", () => this.onRelease());
    addEventListener("resize", () => this.settle());

    Mochi.on("page", p => { this.page = p; this.settle(); });
    Mochi.on("tab", () => this.jump(24));
    Mochi.on("layout", () => this.settle());          // a panel moved, came or went (world.js)
    Mochi.on("active", on => on ? this.wake(500) : this.stop());
    Mochi.on("mood", m => this.setMood(m));
    Mochi.on("rhythm", l => this.hear(l));
    Mochi.on("media", s => {
      const key = s && s.status !== "idle" ? `${s.title}|${s.artist}` : null;
      if (key && this.song && key !== this.song && !Mochi.catchingUp && this.page === "music") this.jump(120);   // the record changes under his feet
      if (key !== this.song || s.status !== this.status) this.wake(400);
      this.song = key;
      this.status = s && s.status;
    });
    Mochi.on("ai:stream", () => { this.talkUntil = performance.now() + 450; this.wake(500); });
    Mochi.on("settings", s => { if (s) { this.box.hidden = s.show_mascot === false; if (this.box.hidden) this.stop(); else this.settle(); } });
  },

  build() {
    if (!World.on) return false;
    const gl = this.canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false, depth: false, powerPreference: "low-power" });
    if (!gl) return false;
    this.gl = gl;
    this.look = glProgram(gl, JELLY_SHADER);
    return !!this.look;
  },

  // No 3D here: the same creature, drawn flat
  useFlat() {
    this.gl = null;
    this.canvas.remove();
    this.flat = h("div.mascot.jelly-flat");
    this.flat.innerHTML = MASCOT_SVG;
    this.box.prepend(this.flat);
    Mascot.update();
  },

  // ------------------------------------------------------------ where he stands
  // The page's own perch, or the panels under its title.
  findPerch() {
    if (this.stage) return { el: this.stage.root, at: 0, size: 0, key: "stage" };
    if (this.host) return { el: this.host, at: 0.5, size: 128, key: "welcome" };
    const page = $(`#page-${this.page}`), visible = el => el.offsetParent !== null;
    const own = $$("[data-perch]", page).find(visible);
    if (own) return { el: own, at: Number(own.dataset.perch), size: Number(own.dataset.size) || 0, key: `${this.page} ${own.dataset.perch}` };
    const head = $(".page-head", page);
    return head ? { el: head, at: null, size: 0, key: `${this.page} head` } : null;
  },

  spot(p) {
    if (this.stage) return this.stage.spot();
    const r = p.el.getBoundingClientRect(), H = innerHeight;
    if (p.at !== null) {
      const size = p.size || (this.page === "music" ? Math.max(84, Math.min(136, H * 0.155)) : Math.max(100, Math.min(176, H * 0.19)));
      return { x: r.left + r.width * p.at, y: r.top + 1 - size * this.RIM, size };
    }
    // under the title, in the middle of a panel's edge: never above the gap between two panels
    const want = r.left + r.width * 0.56, size = Math.max(84, Math.min(136, r.height * 0.98));
    let x = want, best = 1e9;
    for (const el of $$(".subpanel.on .glass, .subpanel.on .quick-tile", p.el.parentElement)) {
      const q = el.getBoundingClientRect(), a = q.left + size * 0.4, b = q.right - size * 0.4;
      if (q.top > r.bottom + 60 || b < a) continue;
      const c = Math.max(a, Math.min(b, want));
      if (Math.abs(c - want) < best) { best = Math.abs(c - want); x = c; }
    }
    return { x, y: r.bottom + 13 - size * this.RIM, size };
  },

  // Look again where he should be; hop there if it's a different place.
  settle() {
    const p = this.findPerch();
    if (!p || this.box.hidden) return;
    const moved = !this.perch || p.key !== this.perch.key, to = this.spot(p), s = this.s;
    this.perch = p;
    s.size.target = to.size;
    const far = Math.hypot(to.x - s.x.value, to.y - s.y.value);
    if (!this.placed || !Mochi.active || this.calm.matches) {
      this.placed = true;
      for (const [k, v] of [["x", to.x], ["y", to.y], ["size", to.size]]) { s[k].target = v; s[k].snap(); }
    } else if ((moved || far > 90) && !this.hop && far > 12) {
      this.leap(to);
    }
    this.wake(300);
  },

  // Crouch, jump in an arc, land. `to` is only the first guess: he lands where the perch is by then.
  leap(to, high) {
    const s = this.s, dist = Math.hypot(to.x - s.x.value, to.y - s.y.value);
    this.hop = { t: 0, wait: 0.12, time: 0.40 + Math.min(0.32, dist / 2400), x: s.x.value, y: s.y.value, high: high || 50 + dist * 0.16, dir: Math.sign(to.x - s.x.value) };
    s.squash.target = 0.70;
    this.wake(900);
  },

  jump(high = 60) { if (!this.hop && this.perch) this.leap(this.spot(this.perch), high); },

  land() {
    const s = this.s, speed = (s.x.target - this.hop.x) / this.hop.time;
    s.squash.value = 0.86; s.squash.velocity = -7.5;
    s.lean.velocity += speed / 260;
    s.sway.velocity += speed / 90;
    this.hop = null;
    const el = this.perch.at === null ? null : this.perch.el;              // what he lands on gives way a little
    if (el && el.classList.contains("glass")) {
      el.animate([{ transform: "none" }, { transform: "translateY(7px)" }, { transform: "translateY(-2px)" }, { transform: "none" }], { duration: 520, easing: "ease-out" });
      World.wake(600);
    }
  },

  // ------------------------------------------------------------ you and him
  onMouse(e) {
    if (this.mouse && e.clientX === this.mouse[0] && e.clientY === this.mouse[1]) return;
    this.touched = performance.now();
    this.mouse = [e.clientX, e.clientY];
    if (this.box.hidden) return;
    if (this.grab) {
      const u = this.unit(), dx = (e.clientX - this.grab.x) / u, dy = (this.grab.y - e.clientY) / u, len = Math.hypot(dx, dy);
      const k = len ? 1.0 * (1 - Math.exp(-len / 1.1)) / len : 0;          // the further, the harder it gets
      this.grab.far = Math.max(this.grab.far, len);
      this.s.pullX.target = dx * k;
      this.s.pullY.target = Math.max(-0.35, dy * k);
    }
    this.wake(120);
  },

  onGrab(e) {
    if (e.button) return;
    e.preventDefault();
    e.stopPropagation();
    const u = this.unit(), s = this.s;
    this.grab = { x: e.clientX, y: e.clientY, at: performance.now(), far: 0,
      spot: [Math.max(-0.8, Math.min(0.8, (e.clientX - s.x.value) / u)), Math.max(0.15, Math.min(1.05, (s.y.value - e.clientY) / u)), 0.35] };
    s.pullX.tune(420, 0.8); s.pullY.tune(420, 0.8);
    this.box.classList.add("held");
    this.wake(400);
  },

  onRelease() {
    const g = this.grab, s = this.s;
    if (!g) return;
    this.grab = null;
    this.lastSpot = g.spot;
    this.box.classList.remove("held");
    s.pullX.tune(230, 0.13); s.pullY.tune(230, 0.13);                      // lets go: back with a long wobble
    s.squash.velocity -= Math.max(0, s.pullY.value) * 7;
    s.lean.velocity -= s.pullX.value * 5;
    s.pullX.target = s.pullY.target = 0;
    if (g.far < 0.08 && performance.now() - g.at < 350) this.poke();
    else if (g.far > 0.5) { this.happyUntil = performance.now() + 1300; this.puff("✦", 3); }
    this.wake(1500);
  },

  // Stroking: moving the mouse back and forth over him
  onStroke(e) {
    if (this.grab || e.buttons) return;
    const now = performance.now();
    this.stroke = (now - (this.strokedAt || 0) > 500 ? 0 : this.stroke) + Math.abs(e.movementX) + Math.abs(e.movementY);
    this.strokedAt = now;
    this.s.lean.velocity += e.movementX * 0.012;
    if (this.stroke > 260) { this.stroke = 0; this.happyUntil = now + 2200; this.s.blush.target = 1; this.puff("♥", 2); this.s.squash.velocity -= 1.5; }
  },

  poke() {
    const s = this.s, what = ["spin", "jump", "love", "boing"][Math.floor(Math.random() * 4)];
    s.squash.velocity -= 8;
    this.happyUntil = performance.now() + (what === "boing" ? 500 : 1500);
    if (what === "spin") { s.turn.target += Math.PI * 2; this.jump(34); }
    if (what === "jump") this.jump(70);
    if (what === "love") this.puff("♥", 4);
  },

  // Little signs that float up from him: hearts, notes, z z z
  puff(sign, count = 1) {
    if (!Mochi.active || this.calm.matches) return;
    const size = this.s.size.value;
    for (let i = 0; i < count; i++) {
      const el = h("span.jelly-puff", {}, sign), x = (Math.random() - 0.5) * size * 0.9, up = size * (0.45 + Math.random() * 0.35);
      el.style.fontSize = `${size * (0.15 + Math.random() * 0.07)}px`;
      this.box.append(el);
      el.animate([
        { transform: `translate(${x * 0.6}px, ${-size * 0.62}px) scale(0.3)`, opacity: 0 },
        { transform: `translate(${x}px, ${-size * 0.62 - up * 0.5}px) scale(1.1)`, opacity: 1, offset: 0.35 },
        { transform: `translate(${x * 1.25}px, ${-size * 0.62 - up}px) scale(0.9)`, opacity: 0 },
      ], { duration: 1500 + Math.random() * 500, delay: i * 110, easing: "ease-out", fill: "backwards" }).finished.finally(() => el.remove()).catch(() => {});
    }
  },

  // ------------------------------------------------------------ music
  hear(levels) {
    const bass = (levels[0] + levels[1] + levels[2] + levels[3] + levels[4]) / 500, now = performance.now();
    this.heard = now;
    this.s.glow.target = bass;
    if (bass - this.bassSlow > 0.10 && now - this.beatAt > 230) this.beat(Math.min(1, 0.45 + (bass - this.bassSlow) * 2));
    this.bassSlow += (bass - this.bassSlow) * 0.18;
    this.wake(80);
  },

  beat(power) {
    this.beatAt = performance.now();
    this.side = -this.side;
    if (this.stage) this.stage.beat(this.side);
    this.s.squash.velocity -= 3.2 * power;
    this.s.tilt.target = this.side * 0.11 * power;
    this.s.lean.target = this.side * 0.16 * power;
    if (this.air <= 0.001) this.airSpeed = 1.5 * power;
  },

  setMood(mood) {
    if (mood === this.mood) return;
    this.mood = mood;
    if (mood === "cheer") this.jump(80);
    this.wake(1500);
  },

  // ------------------------------------------------------------ what he wants to look like right now
  pose(now) {
    if (this.mood === "dance" && now - this.heard > 700 && now - this.beatAt > 520) this.beat(0.55);   // can't hear it on this page: he hums along
    const s = this.s, mood = this.mood, awake = now - this.touched < 25000, idle = mood === "sleep";
    const to = { phones: 0, glasses: 0, sleepy: 0, happy: 0, open: 1, mouth: 0, tilt: 0, lean: 0, squash: 1, glow: 0, blush: 0 };
    const breath = Math.sin(this.clock * 2.1);
    to.squash = 1 + breath * 0.018;
    if (idle && !awake) { to.sleepy = 1; to.squash = 0.93 + Math.sin(this.clock * 1.5) * 0.028; }
    if (mood === "dance") {
      to.phones = 1; to.glow = s.glow.target; to.tilt = s.tilt.target; to.lean = s.lean.target;
      to.happy = Math.sin(this.clock * 0.55) > 0.1 && now - this.touched > 1500 ? 1 : 0;
    }
    if (mood === "focus") to.glasses = 1;
    if (mood === "yawn") { const y = this.clock % 8; to.open = 0.42; if (y < 1.7) { to.mouth = Math.sin(y / 1.7 * Math.PI); to.open = 0.1; to.squash += to.mouth * 0.09; } }
    if (mood === "tired") { to.open = 0.45; to.squash = 0.90 + breath * 0.02; }
    if (mood === "cheer") { to.happy = 1; to.blush = 1; to.mouth = 0.7; if (!this.hop && this.air <= 0) this.jump(70); }
    if (now < this.happyUntil) { to.happy = 1; to.blush = 1; to.sleepy = 0; }
    if (now < this.talkUntil) { to.mouth = 0.35 + 0.35 * Math.sin(this.clock * 19) * Math.sin(this.clock * 7.3); to.sleepy = 0; }
    if (this.grab) { to.happy = 0; to.sleepy = 0; to.mouth = Math.min(0.85, Math.hypot(s.pullX.value, s.pullY.value) * 1.1); }
    if (this.hop) { to.happy = Math.max(to.happy, 0); to.sleepy = 0; to.mouth = Math.max(to.mouth, 0.35); }

    // eyes: at the mouse while it's moving, otherwise he looks around a little
    let lx = Math.sin(this.clock * 0.43) * 0.35, ly = Math.sin(this.clock * 0.31) * 0.2;
    if (this.mouse && now - this.touched < 4000) {
      const u = this.unit(), dx = this.mouse[0] - s.x.value, dy = s.y.value - u * 0.55 - this.mouse[1], d = Math.hypot(dx, dy) || 1, k = Math.min(1, d / 160) / d;
      lx = dx * k; ly = dy * k;
    } else if (mood === "focus") { lx = Math.sin(this.clock * 0.6) * 0.5; ly = -0.7; }         // reading along
    if (to.sleepy) lx = ly = 0;
    s.lookX.target = lx; s.lookY.target = ly;
    const spins = Math.round(s.turn.target / (Math.PI * 2)) * Math.PI * 2;
    s.turn.target = spins + lx * 0.42;
    if (Math.abs(spins) > 1 && Math.abs(s.turn.value - s.turn.target) < 0.2) { s.turn.value -= spins; s.turn.target -= spins; }

    if (!to.sleepy && !to.happy && to.open > 0.3) {                         // blink
      if (now > this.nextBlink) this.nextBlink = now + 1800 + Math.random() * 3800;
      else if (this.nextBlink - now < 120) to.open = 0;
    }
    if (this.hop) { delete to.squash; delete to.tilt; }
    for (const k in to) s[k].target = to[k];
    if (now > this.nextPuff) {
      if (mood === "dance") this.puff(Math.random() < 0.5 ? "♪" : "♫");
      if (to.sleepy) this.puff("z");
      this.nextPuff = now + 1700 + Math.random() * 1500;
    }
  },

  // ------------------------------------------------------------ the loop
  wake(ms = 0) {
    if (!this.placed || this.box.hidden || !Mochi.active) return;
    this.until = Math.max(this.until, performance.now() + ms);
    if (this.raf) return;
    clearTimeout(this.timer);
    this.timer = 0;
    this.last ||= performance.now();
    this.raf = requestAnimationFrame(t => this.frame(t));
  },

  stop() {
    cancelAnimationFrame(this.raf);
    clearTimeout(this.timer);
    this.raf = this.timer = this.last = 0;
    this.onRelease();
  },

  // Pictures a second: fast while you play with him, calm otherwise, none when he's asleep and alone.
  fps(now) {
    if (this.stage) return this.stage.fps(now);
    if (this.hop || this.grab || now < this.until) return 60;
    if (this.calm.matches) return 0;
    const alone = now - this.touched;
    if (this.mood === "dance") return this.page === "music" || alone < 60000 ? 30 : 0;
    if (this.mood !== "sleep") return alone < 60000 ? 20 : 0;
    return alone < 25000 ? 20 : alone < 60000 ? 10 : 0;
  },

  frame(now) {
    const dt = Math.min(0.05, Math.max(0.001, (now - this.last) / 1000)), s = this.s;
    this.last = now;
    this.raf = 0;
    this.clock += dt;
    this.pose(now);

    if (!this.stage && (!this.perch.el.isConnected || !this.perch.el.offsetParent)) this.settle();     // his place is gone: find the next one
    const to = this.spot(this.perch);
    if (this.hop) {
      const j = this.hop;
      j.t += dt;
      s.x.target = to.x; s.y.target = to.y;
      if (j.t >= j.wait) {
        const p = Math.min(1, (j.t - j.wait) / j.time), arc = 4 * p * (1 - p);
        s.x.value = j.x + (to.x - j.x) * p;
        s.y.value = j.y + (to.y - j.y) * p - arc * j.high;
        s.squash.target = 1.05 + 0.22 * Math.abs(1 - 2 * p);
        s.tilt.target = -j.dir * 0.30 * (1 - 2 * p);
        this.up = arc;
        if (p >= 1) { this.up = 0; this.land(); }
      }
    } else {
      s.x.target = to.x; s.y.target = to.y;
      s.x.step(dt); s.y.step(dt);
    }
    s.size.target = to.size;
    this.airSpeed -= 11 * dt;                                               // little dance hops, in his own units
    this.air = Math.max(0, this.air + this.airSpeed * dt);
    s.sway.target = -s.lean.value * 0.8 - s.tilt.value * 0.5;
    let moving = false;
    for (const k in s) {
      if (k === "x" || k === "y") continue;
      s[k].step(dt);
      if (!s[k].settled(k === "size" ? 0.1 : 0.004)) moving = true;
    }
    s.squash.value = Math.max(0.55, Math.min(1.5, s.squash.value));
    this.draw();
    this.frames++;
    let fps = this.fps(now);
    if (fps < 60 && !this.stage && moving && this.mood !== "dance" && now - this.touched < 2500) fps = 60;
    cancelAnimationFrame(this.raf);                                         // never two loops at once
    this.raf = 0;
    if (!fps || !Mochi.active) { this.last = 0; return; }
    if (fps === 60) this.raf = requestAnimationFrame(t => this.frame(t));
    else this.timer = setTimeout(() => { this.timer = 0; this.raf = requestAnimationFrame(t => this.frame(t)); }, 1000 / fps - 6);
  },

  unit() { return this.s.size.value / 1.84; },                             // CSS px per unit

  draw() {
    const s = this.s, u = this.unit(), size = s.size.value, lift = this.air * u;
    this.box.style.transform = `translate3d(${s.x.value.toFixed(1)}px, ${(s.y.value - lift).toFixed(1)}px, 0)`;
    this.box.style.setProperty("--size", `${size.toFixed(1)}px`);
    if (this.stage) { this.stage.draw(); return; }
    if (!this.gl) {
      const q = s.squash.value;
      this.flat.style.transform = `rotate(${(s.tilt.value * 57).toFixed(1)}deg) scale(${(1 / Math.sqrt(q)).toFixed(3)}, ${q.toFixed(3)})`;
      return;
    }
    const css = this.VIEW * u, px = Math.min(400, Math.max(160, Math.round(css * Math.min(1.25, devicePixelRatio || 1) / 32) * 32));
    if (this.canvas.width !== px) this.canvas.width = this.canvas.height = px;
    if (this.css !== css) {
      this.css = css;
      Object.assign(this.canvas.style, { width: `${css}px`, height: `${css}px`, left: `${-css / 2}px`, top: `${-css / 2 - this.UP * u}px` });
    }
    const { gl } = this, up = Math.min(1, (this.up || 0) + this.air * 2.5);
    gl.viewport(0, 0, px, px);
    gl.useProgram(this.look.program);
    this.uniforms(gl, this.look.u, this.VIEW / px);
    gl.uniform2f(this.look.u.uRes, px, px);
    gl.uniform2f(this.look.u.uShadow, 0.50 * (1 - up), 1.02 - up * 0.3 + (1 - s.squash.value) * 0.6);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  },

  // Everything the shader needs to know about him (the Stage uses this too)
  uniforms(gl, u, pixel) {
    const s = this.s, v = k => s[k].value, spot = this.grab ? this.grab.spot : this.lastSpot || [0, 0.9, 0.35];
    gl.uniform3f(u.uPull, v("pullX"), v("pullY"), 0);
    gl.uniform3f(u.uGrab, ...spot);
    gl.uniform4f(u.uPose, v("turn"), -v("tilt"), v("lean"), v("squash"));
    gl.uniform4f(u.uFace, v("lookX"), v("lookY"), Math.max(0, v("open")), Math.max(0, v("mouth")));
    gl.uniform4f(u.uMood, v("happy"), v("sleepy"), v("blush"), Math.max(0, v("glasses")));
    gl.uniform4f(u.uExtra, Math.max(0, v("phones")), v("sway"), Math.max(0, v("glow")), pixel);
    const c = this.colours();
    for (const k in c) gl.uniform3f(u[k], ...c[k]);
  },

  // The world's light falls on him: sun or moon, sky from above, hills from below
  colours() {
    if (this.stage) return this.stage.colours();
    const now = performance.now();
    if (!this.accent || now - this.accentAt > 400) {                        // the accent glides when the song changes
      this.accent = World.parse(getComputedStyle(document.documentElement).getPropertyValue("--accent-raw") || "#f4a6cd");
      this.accentAt = now;
    }
    const white = [1, 1, 1], sky = World.sky, L = World.lightTheme, s = this.s;
    const dx = World.sun[0] * innerHeight - s.x.value, dy = s.y.value - (1 - World.sun[1]) * innerHeight, d = Math.hypot(dx, dy) || 1;
    return {
      uTint: mix(this.accent, white, 0.35), uAccent: this.accent,
      uKey: [dx / d * 0.9, Math.max(0.35, dy / d) + 0.35, 0.75],
      uKeyCol: mix(sky.slice(21, 24), white, 0.45).map(x => x * (L ? 0.98 : 0.92)),
      uSkyCol: mix(sky.slice(3, 6), white, L ? 0.35 : 0.30).map(x => x * (L ? 0.80 : 0.95)),
      uGroundCol: mix(sky.slice(15, 18), white, L ? 0.10 : 0.12),
    };
  },
};
