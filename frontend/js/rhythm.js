// rhythm.js - the glow that pours out from behind the record, in the album cover's own colours.
// Python (backend/rhythm.py) sends the strength of 32 pitch ranges while music plays and this page
// is open. Bass swells the whole glow, the other notes push waves out of it, and the colours slowly
// travel around the record. Paused, it sinks to a faint still halo and nothing is drawn any more.
//
// It's drawn small (240 px) and stretched: soft light needs no detail, so this costs very little.

const Rhythm = {
  SIZE: 240,               // the drawing is twice as wide as the record, so the record's edge is at SIZE / 4
  levels: new Array(32).fill(0),
  colours: null,           // ["hsl(...)", ...] from the cover; null = the accent colour
  turn: 0,                 // how far the colours have travelled (radians)
  wanted: true,            // Settings > Move with the music
  running: false,

  init() {
    this.canvas = $("#rhythm");
    this.canvas.width = this.canvas.height = this.SIZE;
    this.ctx = this.canvas.getContext("2d");
    this.calm = matchMedia("(prefers-reduced-motion: reduce)");
    Mochi.on("rhythm", now => {
      if (!this.running) return;
      this.levels = this.levels.map((v, i) => v + (now[i] - v) * 0.6);     // glide, don't flicker
      if (!Stage.on) this.draw();
    });
    Mochi.on("settings", s => { if (s) { this.wanted = s.rhythm !== false; this.update(); this.draw(); } });
  },

  // Called by music.js whenever the page, the window or the song's state changes.
  update() {
    const on = this.wanted && !this.calm.matches && Mochi.active && Music.page === "music"
      && !!Music.state && Music.state.status === "playing";
    if (on === this.running) return;
    this.running = on;
    Mochi.call("set_rhythm", on);
    if (!on) this.settle();
  },

  // Music stopped: the light sinks back behind the record.
  settle() {
    if (this.running) return;
    this.levels = this.levels.map(v => !Mochi.active || v < 1 ? 0 : v * 0.9);
    this.draw();
    if (this.levels.some(v => v > 0)) requestAnimationFrame(() => this.settle());
  },

  // Called by ambient.js with the decoded cover (or null). Finds up to 4 clearly different colours.
  setCover(bitmap) {
    this.colours = bitmap ? this.pick(bitmap) : null;
    World.setPalette(this.colours);          // the whole world takes the cover's colours
    this.draw();
  },

  pick(bitmap) {
    const n = 32, c = document.createElement("canvas");
    c.width = c.height = n;
    const ctx = c.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(bitmap, 0, 0, n, n);
    const px = ctx.getImageData(0, 0, n, n).data;
    const bins = Array.from({ length: 24 }, () => ({ w: 0, x: 0, y: 0, s: 0, l: 0 }));    // 24 hue steps of 15 degrees
    for (let i = 0; i < px.length; i += 4) {
      const [h, s, l] = this.hsl(px[i], px[i + 1], px[i + 2]);
      const w = s * (1 - Math.abs(2 * l - 1));             // vivid pixels count, greys hardly do
      if (w < 0.06) continue;
      const b = bins[Math.floor(h / 15) % 24], a = h * Math.PI / 180;
      b.w += w; b.x += Math.cos(a) * w; b.y += Math.sin(a) * w; b.s += s * w; b.l += l * w;
    }
    const found = [], total = bins.reduce((t, b) => t + b.w, 0);
    for (const b of bins.sort((p, q) => q.w - p.w)) {
      if (found.length === 4 || b.w < total * 0.04 || b.w < 4) break;
      const h = (Math.atan2(b.y, b.x) * 180 / Math.PI + 360) % 360;
      if (found.some(f => Math.abs((f.h - h + 540) % 360 - 180) < 28)) continue;
      found.push({ h, s: Math.max(0.6, Math.min(0.95, b.s / b.w)), l: Math.max(0.52, Math.min(0.66, b.l / b.w)) });
    }
    if (!found.length) return null;                        // a black and white cover: use the accent
    if (found.length === 1) {                              // one colour: add its two close neighbours for depth
      const f = found[0];
      found.push({ ...f, h: (f.h + 24) % 360, l: f.l + 0.08 }, { ...f, h: (f.h + 336) % 360, l: f.l - 0.06 });
    }
    return found.map(f => `hsl(${f.h.toFixed(0)} ${(f.s * 100).toFixed(0)}% ${(f.l * 100).toFixed(0)}%)`);
  },

  hsl(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const max = Math.max(r, g, b), min = Math.min(r, g, b), d = max - min, l = (max + min) / 2;
    if (!d) return [0, 0, l];
    const h = max === r ? (g - b) / d + 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return [h * 60 % 360, d / (1 - Math.abs(2 * l - 1)), l];
  },

  draw() {
    if (!this.canvas || !this.canvas.clientWidth) return;
    const { ctx, SIZE, levels } = this, c = SIZE / 2, edge = SIZE / 4;
    const bass = (levels[0] + levels[1] + levels[2] + levels[3] + levels[4]) / 500;
    const all = levels.reduce((t, v) => t + v, 0) / 3200;
    if (this.running) this.turn += 0.006 + bass * 0.03;                     // each beat nudges the colours on

    const colours = this.colours || [getComputedStyle(this.canvas).color];
    const paint = ctx.createConicGradient(this.turn, c, c);
    colours.forEach((col, i) => paint.addColorStop(i / colours.length, col));
    paint.addColorStop(1, colours[0]);                                      // back to the first: no seam

    // Notes 6..31 as three soft waves around the record; neighbours blend, so there are no spikes.
    const wave = a => {
      const p = ((a * 1.5 / Math.PI) % 2 + 2) % 2, x = 6 + (p < 1 ? p : 2 - p) * 25, i = Math.floor(x), f = x - i;
      const at = k => levels[Math.min(31, k)];
      return ((at(i - 1) + at(i)) * (1 - f) + (at(i + 1) + at(i + 2)) * f + at(i) + at(i + 1)) / 400;
    };
    const blob = (reach, blur, alpha) => {
      ctx.beginPath();
      for (let i = 0; i < 72; i++) {
        const a = i / 72 * Math.PI * 2;
        const r = edge + reach * (0.10 + bass * 0.65 + wave(a - this.turn * 0.6) * 0.60);
        ctx.lineTo(c + Math.cos(a) * r, c + Math.sin(a) * r);
      }
      ctx.closePath();
      ctx.filter = `blur(${blur}px)`;
      ctx.globalAlpha = alpha;
      ctx.fill();
    };
    ctx.clearRect(0, 0, SIZE, SIZE);
    ctx.fillStyle = paint;
    blob(SIZE * 0.17, 14, 0.35 + Math.max(all, bass) * 0.55);       // wide, far light
    blob(SIZE * 0.075, 6, 0.45 + bass * 0.50);      // bright light close to the edge
    ctx.filter = "none";
    ctx.globalAlpha = 1;
  },
};
