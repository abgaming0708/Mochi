// world.js - the living world behind the whole app (the picture itself is in world-shader.js).
//
//   * the sky follows the REAL day: sunrise and sunset come with the prayer times
//   * the weather is your real weather (clouds, rain, snow, mist)
//   * every page is a place in one long landscape; changing page moves the camera there
//   * the glass panels are drawn by the same shader, so they really bend what's behind them
//
// It only draws while something changes (camera, colours, a panel moving, music, rain).
// Without a graphics card the old plain background stays: body.world is simply never set.

const PLACES = ["home", "music", "focus", "tools", "cyber", "ai", "settings"];

const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

// sky: top, middle, horizon | hills: far ... near | the light of the sun or moon
const SKIES = {
  dark: {
    night: ["#060818", "#1b1a4b", "#54408c", "#352c6e", "#262057", "#191642", "#0f0e2c", "#c9c4ff"],
    dawn:  ["#1b2058", "#7d4c92", "#f3a789", "#7d5490", "#573d78", "#372a5b", "#20193f", "#ffc79a"],
    day:   ["#123f86", "#2b6fbd", "#93c8ec", "#4a8fae", "#2f7284", "#1f5665", "#143e49", "#fff0c2"],
    dusk:  ["#1a1b52", "#83407f", "#ff9a6a", "#7c4080", "#562f69", "#372250", "#1f1536", "#ffb27a"],
  },
  light: {
    night: ["#b9b8ec", "#d9cdf4", "#f6dcee", "#b4aae0", "#a196d3", "#8d82c4", "#7a70b2", "#fff3dc"],
    dawn:  ["#c5d0ff", "#ffd3df", "#ffe6c6", "#e9b9c9", "#d6a1bf", "#bf8bb2", "#a679a3", "#ffd9a8"],
    day:   ["#9fd2ff", "#c9e8ff", "#f1fbff", "#b2e0d6", "#8fd0b9", "#6fbd9f", "#55a588", "#fff0b8"],
    dusk:  ["#c5b2f3", "#ffc3cf", "#ffdcae", "#dfa6c4", "#c48db9", "#a878ab", "#8e6799", "#ffcb9a"],
  },
};
// each place has a little colour of its own
const AIR = [null, null, "#1fa7a0", "#c8588f", "#3a6cff", "#a06bff", "#7f8fb8"];

const World = {
  on: false,
  page: "home",
  cam: new Spring(0),
  look: [new Spring(0), new Spring(0)],
  light: 0, bass: 0, dust: 0,
  sun: [0.5, 0.8, 1],
  weather: { cloud: 0, rain: 0, snow: 0, mist: 0 },
  sky: null, target: null,             // colours now, and where they're going
  pal: [[1, 0.7, 0.8], [0.7, 0.6, 1], [0.6, 0.8, 1]], palTarget: null,
  moon: { x: 0, y: 0, r: 0.1, fill: 1, on: 0 }, moonFill: 1, lit: 0.4, litNow: 0.4,
  panels: new Map(),                   // element -> {rect, alpha, goal, ...}
  until: 0, raf: 0, timer: 0, last: 0, frames: 0,

  init() {
    this.canvas = $("#world");
    this.calm = matchMedia("(prefers-reduced-motion: reduce)");
    if (!this.build()) return;
    this.on = true;
    document.body.classList.add("world");
    this.canvas.addEventListener("webglcontextlost", e => {      // graphics driver restarted: plain look until it's back
      e.preventDefault(); this.on = false; document.body.classList.remove("world");
    });
    this.canvas.addEventListener("webglcontextrestored", () => {
      if (this.build()) { this.on = true; document.body.classList.add("world"); this.resize(); }
    });
    addEventListener("resize", () => this.resize());
    addEventListener("scroll", () => this.wake(250), { capture: true, passive: true });
    addEventListener("pointermove", e => {
      if (e.clientX === this.mx && e.clientY === this.my) return;    // the browser repeats the last spot when things move under it
      this.mx = e.clientX; this.my = e.clientY;
      this.touched = performance.now();                          // someone is looking: the world comes alive
      this.look[0].target = (e.clientX / innerWidth - 0.5) * 2;
      this.look[1].target = (e.clientY / innerHeight - 0.5) * 2;
      this.wake();
    }, { passive: true });
    new MutationObserver(() => { this.checking ||= requestAnimationFrame(() => { this.checking = 0; if (this.collect()) { this.wake(500); Mochi.emit("layout"); } }); })
      .observe($(".pages"), { subtree: true, childList: true, attributes: true, attributeFilter: ["class", "hidden"] });

    Mochi.on("page", p => this.go(p));
    Mochi.on("active", on => on ? this.wake(300) : this.stop());
    new MutationObserver(() => {                                 // the theme changed: repaint before the reveal takes its picture
      this.setTheme(document.documentElement.dataset.theme === "light");
      if (this.frames) this.draw(this.time);
    }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    this.setTheme(document.documentElement.dataset.theme === "light");
    Mochi.on("weather", w => this.setWeather(w));
    Mochi.on("media", s => {                                     // comes every few seconds: only a real change counts
      const on = !!s && s.status === "playing";
      if (on !== this.playing) { this.playing = on; this.wake(900); }
    });
    Mochi.on("rhythm", levels => {
      this.bass += ((levels[0] + levels[1] + levels[2] + levels[3] + levels[4]) / 500 - this.bass) * 0.5;
    });
    this.setDay(null);
    this.resize();
  },

  build() {
    const gl = this.canvas.getContext("webgl2", { alpha: false, antialias: false, depth: false, powerPreference: "low-power" });
    if (!gl) return false;
    // A computer without graphics acceleration would draw this with the processor: far too slow.
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    if (!this.force && info && /swiftshader|software|basic render/i.test(gl.getParameter(info.UNMASKED_RENDERER_WEBGL))) return false;
    this.gl = gl;
    this.scene = glProgram(gl, WORLD_SHADER);
    this.glass = glProgram(gl, GLASS_SHADER);
    this.picture = gl.createTexture();
    this.frameBuffer = gl.createFramebuffer();
    return !!(this.scene && this.glass);
  },

  // ------------------------------------------------------------ what to show
  go(page) {
    this.page = page;
    this.cam.tune(38, 0.92);
    this.cam.target = PLACES.indexOf(page);
    if (!Mochi.active || this.calm.matches || !this.frames) this.cam.snap();
    this.setColours();
    this.collect();
    this.wake(1300);
  },

  setTheme(light) {
    this.lightTheme = light;
    this.light = light ? 1 : 0;
    this.setColours(true);
    this.wake(400);
  },

  setWeather(w) {
    const text = w && !w.error ? `${w.icon || ""} ${w.label || ""}`.toLowerCase() : "";
    const rain = /rain|drizzle|lightning|shower|thunder/.test(text);
    this.weather = {
      cloud: rain || /overcast/.test(text) ? 1 : /cloud/.test(text) ? 0.8 : 0,
      rain: rain ? (/drizzle|light rain|slight/.test(text) ? 0.5 : 1) : 0,
      snow: /snow/.test(text) ? 1 : 0,
      mist: /fog|mist|haze/.test(text) ? 1 : 0,
    };
    this.wake(400);
  },

  setPalette(colours) {                 // the album cover's colours, or null
    const c = (colours || []).map(s => this.parse(s));
    this.palTarget = c.length ? [0, 1, 2].map(i => c[i % c.length]) : null;
    this.setColours();
    this.wake(900);
  },

  parse(css) {
    const ctx = this.probe ||= document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    ctx.fillStyle = css;
    ctx.fillRect(0, 0, 1, 1);
    return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3).map(v => v / 255);
  },

  // The sun's path over the window, in CSS px: a dome. t: 0 = sunrise, 1 = sunset (sky.js puts the prayers on it).
  path(t) {
    const W = innerWidth, H = innerHeight, base = H * 0.60, top = Math.max(88, H * 0.155);
    const reach = Math.min((W - 190) / 2 - 30, (base - top) * 1.75);         // never wider than a nice arch
    return [W / 2 + 33 - Math.cos(t * Math.PI) * reach, base - Math.sin(t * Math.PI) * (base - top)];
  },

  // day = {sunrise, maghrib} as Dates (from the prayer times); null = keep what we have, or 6:00 and 18:00
  setDay(day, now = new Date()) {
    if (day) this.day = day;
    const at = h => new Date(now.getFullYear(), now.getMonth(), now.getDate(), h);
    const up = +(this.day ? this.day.sunrise : at(6)), down = +(this.day ? this.day.maghrib : at(18));
    const DAY = 864e5, MIN = 6e4, t = +now;
    const isDay = t >= up && t < down;
    const p = isDay ? (t - up) / (down - up) : t < up ? (t - (down - DAY)) / (up - down + DAY) : (t - down) / (up + DAY - down);
    const [x, y] = this.path(Math.max(0.01, Math.min(0.99, p)));
    this.sun = [x / innerHeight, 1 - y / innerHeight, isDay ? 0 : 1];
    const keys = [[up - 80 * MIN, "night"], [up - 12 * MIN, "dawn"], [up + 55 * MIN, "day"], [down - 60 * MIN, "day"],
      [down + 4 * MIN, "dusk"], [down + 75 * MIN, "night"]];
    let a = keys[0], b = keys[0];
    for (let i = 0; i < keys.length; i++) if (t >= keys[i][0]) { a = keys[i]; b = keys[Math.min(i + 1, keys.length - 1)]; }
    const f = a === b ? 0 : (t - a[0]) / (b[0] - a[0]);
    this.phase = { a: a[1], b: b[1], f: f * f * (3 - 2 * f) };
    this.setColours();
    this.wake(300);
  },

  setColours(now = false) {
    if (!this.phase) return;
    const L = this.lightTheme, set = SKIES[L ? "light" : "dark"], { a, b, f } = this.phase;
    let c = set[a].map((h, k) => mix(rgb(h), rgb(set[b][k]), f));
    const air = AIR[PLACES.indexOf(this.page)];
    if (air) {
      c = c.map((v, k) => {
        if (k > 6) return v;
        const bright = (v[0] + v[1] + v[2]) / 3;                    // the place's colour, as bright as the sky was
        const tint = L ? mix(rgb(air), [1, 1, 1], 0.62) : rgb(air).map(x => x * (0.25 + bright * 1.1));
        return mix(v, tint, L ? 0.34 : 0.40);
      });
    }
    const pal = this.palTarget;
    if (pal) {                                                      // music: the sky takes the cover's colours
      const deep = (v, l) => L ? mix(v, [1, 1, 1], 0.86 - l * 0.45) : v.map(x => Math.pow(x, 1.5) * l * 1.3);
      const wash = [deep(pal[1], 0.16), deep(pal[0], 0.36), deep(pal[1], 0.86), deep(pal[0], 0.46), deep(pal[2], 0.30), deep(pal[1], 0.20), deep(pal[0], 0.11)];
      const k = this.page === "music" ? 0.86 : 0.14;
      c = c.map((v, n) => n < 7 ? mix(v, wash[n], k) : mix(v, mix(pal[1], [1, 1, 1], 0.55), k * 0.6));
    }
    this.target = c.flat();
    this.stars = ((a === "night" ? 1 - f : 0) + (b === "night" ? f : 0)) * (L ? 0.5 : 1);
    if (pal && this.page === "music") this.stars = Math.max(this.stars, L ? 0 : 0.8);        // a concert is at night
    if (now || !this.sky || !Mochi.active) this.sky = [...this.target];
  },

  // ------------------------------------------------------------ glass panels
  // Reads where every panel of this page is. Returns true if one moved, came or went.
  collect() {
    const t = performance.now(), page = $(`#page-${this.page}`), seen = new Set();
    let changed = false;
    const hole = $("[data-moon]", page), here = !!hole && hole.offsetParent !== null;       // a page can ask for the big moon
    if (here) {
      const r = hole.getBoundingClientRect(), H = innerHeight;
      Object.assign(this.moon, { x: (r.left + r.width / 2) / H, y: 1 - (r.top + r.height / 2) / H, r: Math.min(r.width, r.height) / 2 / H });
    }
    if (here !== !!this.moonHere) { this.moonHere = here; changed = true; }
    for (const el of [...page.querySelectorAll(".glass, .subtabs, .quick-tile"), $(".sidebar")]) {
      if (!el.offsetParent) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 8 || r.height < 8 || r.bottom < 0 || r.top > innerHeight) continue;
      seen.add(el);
      let p = this.panels.get(el);
      if (!p) {
        const style = getComputedStyle(el), wait = Number(style.getPropertyValue("--i")) || 0;
        p = { alpha: this.calm.matches ? 1 : 0, from: t + wait * 40, box: el.closest(".subpanel"), radius: parseFloat(style.borderTopLeftRadius) || 0 };
        this.panels.set(el, p);
        changed = true;
      }
      const b = p.box ? p.box.getBoundingClientRect() : null;      // its list may have scrolled it half away
      const now = [r.left, r.top, r.width, r.height, b ? b.top : -99, b ? b.bottom : 9999];
      if (!p.rect || now.some((v, i) => Math.abs(v - p.rect[i]) > 0.05)) { p.rect = now; changed = true; }
      p.goal = 1;
    }
    for (const [el, p] of this.panels) if (!seen.has(el) && p.goal) { p.goal = 0; changed = true; }
    return changed;
  },

  // ------------------------------------------------------------ drawing
  // Draw for `ms` milliseconds (0 = one picture)
  wake(ms = 0) {
    if (!this.on || !Mochi.active || this.away) return;          // away: the Stage covers everything
    this.until = Math.max(this.until, performance.now() + ms);
    if (this.raf) return;
    clearTimeout(this.timer);
    this.timer = 0;
    this.last = performance.now();
    this.raf = requestAnimationFrame(t => this.frame(t));
  },

  stop() {
    cancelAnimationFrame(this.raf);
    clearTimeout(this.timer);
    this.raf = this.timer = 0;
  },

  // Things that move by themselves (clouds, twinkling, rain, waves): pictures a second, 0 = none.
  // They only move while you use the mouse, plus a few seconds. Nobody there? Then nothing is drawn.
  ambient() {
    if (this.calm.matches) return 0;
    if (this.page === "music" && this.playing) return 15;         // the lights drift slowly: more would only cost power
    return performance.now() - (this.touched || 0) < 12000 ? 20 : 0;
  },

  resize() {
    if (!this.on) return;
    const W = innerWidth, H = innerHeight;
    this.px = Math.min(devicePixelRatio || 1, Math.sqrt(2.4e6 / (W * H)));        // the glass: sharp, at most 2.4 million pixels
    const k = Math.min(1, Math.sqrt(1.0e6 / (W * H * this.px * this.px)));       // the landscape: at most 1 million, then stretched
    this.canvas.width = Math.round(W * this.px);
    this.canvas.height = Math.round(H * this.px);
    this.small = [Math.round(this.canvas.width * k), Math.round(this.canvas.height * k)];
    const gl = this.gl;
    gl.bindTexture(gl.TEXTURE_2D, this.picture);                 // 10 bits per colour: no steps in the sky
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB10_A2, this.small[0], this.small[1], 0, gl.RGBA, gl.UNSIGNED_INT_2_10_10_10_REV, null);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.MIRRORED_REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.MIRRORED_REPEAT);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.frameBuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.picture, 0);
    this.setDay(null);
    this.wake(300);
  },

  frame(now) {
    const dt = Math.min(0.05, Math.max(0.001, (now - this.last) / 1000));
    this.last = now;
    this.raf = 0;
    this.time = (this.time || 0) + dt;                          // stands still while nothing is drawn, so clouds never jump
    let moving = now < this.until;
    const lights = !this.playing || !this.palTarget ? 0 : this.page === "music" ? 1 : this.page === "home" ? 0.35 : 0;
    this.dust += (lights - this.dust) * (1 - Math.exp(-dt * 2.5));
    if (Math.abs(lights - this.dust) > 0.01) moving = true; else this.dust = lights;
    if (!this.playing) this.bass *= Math.exp(-dt * 4);
    for (const s of [this.cam, ...this.look]) {
      if (s !== this.cam) s.tune(30, 1);
      s.step(dt);
      if (s.settled(0.0008)) s.snap(); else moving = true;
    }
    if (this.sky && this.target) {
      const k = 1 - Math.exp(-dt * 4);
      let far = 0;
      this.sky = this.sky.map((v, i) => { const d = this.target[i] - v; far = Math.max(far, Math.abs(d)); return v + d * k; });
      if (far > 0.003) moving = true;
    }
    for (const [box, key, goal, speed] of [[this.moon, "on", this.moonHere ? 1 : 0, 4], [this.moon, "fill", this.moonFill, 3], [this, "litNow", this.lit, 2]]) {
      box[key] += (goal - box[key]) * (1 - Math.exp(-dt * speed));
      if (Math.abs(goal - box[key]) > 0.004) moving = true; else box[key] = goal;
    }
    if (this.palTarget) this.pal = this.pal.map((c, i) => mix(c, this.palTarget[i], 1 - Math.exp(-dt * 3)));
    if (this.collect()) Mochi.emit("layout");
    for (const [el, p] of this.panels) {
      if (now < p.from && p.goal) { moving = true; continue; }
      p.alpha += (p.goal - p.alpha) * (1 - Math.exp(-dt * (p.goal ? 11 : 20)));
      if (Math.abs(p.goal - p.alpha) > 0.004) moving = true; else p.alpha = p.goal;
      if (!p.goal && !p.alpha) this.panels.delete(el);
    }
    this.draw(this.time);
    this.frames++;
    const fps = moving ? 60 : this.ambient();
    cancelAnimationFrame(this.raf);                             // never two loops at once
    this.raf = 0;
    if (!fps || !Mochi.active || this.away) return;
    if (fps === 60) this.raf = requestAnimationFrame(t => this.frame(t));
    else this.timer = setTimeout(() => {
      this.timer = 0;
      this.last = performance.now() - 1000 / fps;
      this.raf = requestAnimationFrame(t => this.frame(t));
    }, 1000 / fps - 6);
  },

  draw(t) {
    this.drawScene(t);
    this.drawGlass();
  },

  // 1. the landscape, into a picture (plus smaller, softer copies of it for the glass)
  drawScene(t) {
    const { gl } = this, { program, u } = this.scene, sky = this.sky;
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.frameBuffer);
    gl.viewport(0, 0, this.small[0], this.small[1]);
    gl.useProgram(program);
    gl.uniform2f(u.uRes, this.small[0], this.small[1]);
    gl.uniform2f(u.uLook, this.look[0].value, this.look[1].value);
    const one = { uTime: t % 10000, uCam: this.cam.value, uBass: this.bass, uDust: this.dust, uLight: this.light, uStars: this.stars,
      uCloud: this.weather.cloud, uRain: this.weather.rain, uSnow: this.weather.snow, uMist: this.weather.mist, uMoonOn: this.moon.on, uLit: this.litNow };
    for (const name in one) gl.uniform1f(u[name], one[name]);
    gl.uniform3fv(u.uSky, sky.slice(0, 9));
    gl.uniform3fv(u.uHill, sky.slice(9, 21));
    gl.uniform3fv(u.uSunCol, sky.slice(21, 24));
    gl.uniform3fv(u.uPal, this.pal.flat());
    gl.uniform3fv(u.uSun, this.sun);
    const lamps = [], hash = n => { const v = Math.sin(n * 91.345) * 47453.5453; return v - Math.floor(v); }, asp = innerWidth / innerHeight;
    for (let i = 0; i < 8; i++) {                                // each one rises, sways, and fades at both ends
      const p = (hash(i * 7.1 + 1) + t * (0.008 + 0.010 * hash(i + 1))) % 1, fade = Math.min(1, p / 0.15) * Math.min(1, (1 - p) / 0.3);
      lamps.push((hash(i * 3.3 + 2) + 0.03 * Math.sin(t * 0.4 + i)) * asp, -0.08 + p * 1.16, 0.008 + 0.022 * hash(i * 1.9 + 3), this.dust * (0.45 + this.bass) * fade);
    }
    gl.uniform4fv(u.uLamp, lamps);
    gl.uniform4f(u.uMoon, this.moon.x, this.moon.y, this.moon.r, this.moon.fill);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindTexture(gl.TEXTURE_2D, this.picture);
    gl.generateMipmap(gl.TEXTURE_2D);
  },

  // 2. that picture on the screen, with the glass panels over it
  drawGlass() {
    const { gl } = this, { program, u } = this.glass;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.useProgram(program);
    gl.bindTexture(gl.TEXTURE_2D, this.picture);
    gl.uniform1i(u.uWorld, 0);
    gl.uniform2f(u.uRes, this.canvas.width, this.canvas.height);
    gl.uniform1f(u.uPx, this.px);
    gl.uniform1f(u.uLight, this.light);
    gl.uniform3fv(u.uSunCol, this.sky.slice(21, 24));
    gl.uniform3fv(u.uSun, this.sun);
    gl.uniform4fv(u.uTint, this.lightTheme ? [1, 0.985, 1, 0.56] : [0.050, 0.042, 0.105, 0.56]);
    const list = [...this.panels.values()].filter(p => p.rect && p.alpha > 0.002).slice(0, 26);
    const rects = new Float32Array(26 * 4), meta = new Float32Array(26 * 4);
    list.forEach((p, i) => {
      const s = 0.965 + 0.035 * p.alpha, [x, y, w, h, top, bottom] = p.rect;       // a panel arrives a touch smaller
      rects.set([x + w * (1 - s) / 2, y + h * (1 - s) / 2, w * s, h * s], i * 4);
      meta.set([Math.min(p.radius, w / 2, h / 2), top, bottom, p.alpha], i * 4);
    });
    gl.uniform1i(u.uN, list.length);
    gl.uniform4fv(u.uRect, rects);
    gl.uniform4fv(u.uMeta, meta);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  },
};

// ---------------------------------------------------------------- tiny WebGL helpers (also used by jelly.js)
function glProgram(gl, fragment) {
  const program = glStart(gl, fragment);
  return glFinish(gl, program);
}

// The first half: hand the program to the graphics driver. Big ones take seconds; it works in the background
// until someone asks for the result, so ask glReady() first.
function glStart(gl, fragment) {
  // one big triangle that covers the whole canvas; the fragment shader does all the work
  const vertex = "#version 300 es\nvoid main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(p*2.0-1.0,0.0,1.0);}";
  const program = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    gl.attachShader(program, s);
  }
  gl.linkProgram(program);
  return program;
}

function glReady(gl, program) {
  const ext = gl.getExtension("KHR_parallel_shader_compile");
  return !ext || gl.getProgramParameter(program, ext.COMPLETION_STATUS_KHR);
}

function glFinish(gl, program) {
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    if (!gl.isContextLost()) for (const s of gl.getAttachedShaders(program)) if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) console.error("[mochi] shader:", gl.getShaderInfoLog(s));
    return null;
  }
  const u = {};                                                  // name -> where to put its value
  for (let i = 0; i < gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i++) {
    const name = gl.getActiveUniform(program, i).name;
    u[name.replace("[0]", "")] = gl.getUniformLocation(program, name);
  }
  return { program, u };
}
