// vinyl.js - a spinning record that speeds up and slows down like a real turntable.
//
// The rotation is a Web Animation (runs on the GPU compositor, ~0% CPU).
// We never restart it from 0°: to "pause" we smoothly bring playbackRate down
// to 0 and then pause() - so the record stops exactly where it is. To resume
// we play() and bring the rate back up to 1 (= one turn every 3 seconds).

class Vinyl {
  // fps: the big Music-page record spins at full frame rate; the small Home disc
  // uses stepped frames, which look the same at that size and cost much less.
  // clocked: the page turns the disc itself with advance(). A running Web Animation wakes the
  // browser 60x a second even when it has few steps; a tiny always-visible disc needs far less.
  constructor(root, { period = 3000, fps = 0, clocked = false, artSize = 320 } = {}) {
    this.root = root;
    this.clocked = clocked;
    this.period = period;
    this.spin = root.querySelector(".spin");
    // The album art is drawn into a <canvas> (replacing the <img> placeholder), see setArt().
    const img = root.querySelector(".label img");
    this.canvas = document.createElement("canvas");
    this.canvas.width = this.canvas.height = this.artSize = artSize;
    // Small covers are drawn by the CPU: as GPU pictures, every new song kept ~3 MB of graphics memory.
    this.ctx = this.canvas.getContext("2d", { willReadFrequently: artSize < 320 });
    this.canvas.className = "art";
    img.replaceWith(this.canvas);
    this.anim = this.spin.animate(
      [{ transform: "rotate(0deg)" }, { transform: "rotate(360deg)" }],
      { duration: period, iterations: Infinity, easing: fps ? `steps(${Math.round(period / 1000 * fps)})` : "linear" }
    );
    if (clocked) {                 // no Web Animation at all: advance() turns the disc
      this.anim.cancel();
      this.anim = { pause() {}, play() {} };
    }
    this.anim.pause();
    this.rate = 0;        // current speed (0..1)
    this.target = 0;      // where the speed is heading
    this.enabled = true;  // false while the view is hidden
    this.raf = 0;
    this.artUrl = null;
    this.swapping = null;
  }

  // Turn by `ms` of playing time, at the current speed (so it still spins up and winds down).
  advance(ms) {
    if (!this.enabled || this.rate === 0) return;
    this.angle = ((this.angle || 0) + ms * this.rate * 360 / this.period) % 360;
    this.spin.style.transform = `rotate(${this.angle.toFixed(1)}deg)`;   // only moves a ready-made GPU layer
  }

  setPlaying(playing) {
    this.target = playing ? 1 : 0;
    this._kick();
  }

  // Called when the page/window is hidden or shown: hidden = zero work.
  setEnabled(on) {
    this.enabled = on;
    if (!on) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
      this.anim.pause();
    } else {
      if (this.rate > 0 && !this.clocked) {
        this.anim.playbackRate = Math.max(0.001, this.rate);
        try { this.anim.play(); } catch (_) {}
      }
      this._kick();
    }
  }

  _kick() {
    if (!this.enabled || this.raf || this.rate === this.target) {
      if (this.enabled && this.rate === 0 && this.target === 0) this.anim.pause();
      return;
    }
    this.last = performance.now();
    this.raf = requestAnimationFrame(t => this._step(t));
  }

  // One frame of the speed ramp (exponential ease towards the target).
  _step(now) {
    const dt = Math.min(0.1, (now - this.last) / 1000);
    this.last = now;
    const tau = this.target > this.rate ? 0.25 : 0.32;  // spin-up is a bit quicker than spin-down
    this.rate += (this.target - this.rate) * (1 - Math.exp(-dt / tau));
    if (Math.abs(this.target - this.rate) < 0.01) this.rate = this.target;

    if (this.clocked) {            // only the speed changes here; advance() does the turning
      this.raf = this.rate === this.target ? 0 : requestAnimationFrame(t => this._step(t));
      return;
    }
    if (this.rate === 0) {
      this.anim.pause();           // holds the current angle - no snapping back
      this.raf = 0;
      return;
    }
    // Set the (always positive) speed BEFORE play(): playing an infinite animation at
    // rate 0 / -0 throws "cannot play reversed animation". Changing the rate keeps the angle.
    this.anim.playbackRate = Math.max(0.001, this.rate);
    if (this.anim.playState !== "running") {
      try { this.anim.play(); } catch (_) { /* never let the record break the page */ }
    }

    if (this.rate === this.target) { this.raf = 0; return; }
    this.raf = requestAnimationFrame(t => this._step(t));
  }

  // Album art on the centre label.
  // Memory hygiene: covers are decoded with createImageBitmap, drawn into the SAME
  // canvas, and the bitmap is close()d straight away. Nothing is loaded through a URL,
  // so Chromium never builds up an image cache, no matter how many songs you play.
  async setArt(url) {
    if (url === this.artUrl) return;
    this.artUrl = url;
    const token = (this.artToken = (this.artToken || 0) + 1);
    this.root.classList.toggle("has-art", !!url);
    this.canvas.classList.remove("loaded");
    const ctx = this.ctx, size = this.artSize;
    if (!url) {
      ctx.clearRect(0, 0, size, size);
      return;
    }
    let bitmap = null;
    try {
      bitmap = await createImageBitmap(await (await fetch(url)).blob());
      if (token !== this.artToken) return;       // a newer cover arrived meanwhile
      // "cover" fit: crop the middle square (YouTube thumbnails are 16:9)
      const side = Math.min(bitmap.width, bitmap.height);
      ctx.clearRect(0, 0, size, size);
      ctx.drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2, side, side, 0, 0, size, size);
      this.canvas.classList.add("loaded");
    } catch (_) {
      /* a broken image just leaves the cute face showing */
    } finally {
      if (bitmap) bitmap.close();                 // free the decoded pixels right now
    }
  }

  // Track change: old disc slides out to the left, new one springs in from the right.
  // (Animations stand still in a minimised window, so never wait for one longer than it should take.)
  async slideSwap(apply) {
    if (!this.enabled) { apply(); return; }
    const done = (anim, ms) => Promise.race([anim.finished, new Promise(ok => setTimeout(ok, ms))]);
    if (this.swapping) { this.pendingApply = apply; return; }  // rapid skips: only the latest wins
    this.swapping = true;
    try {
      const out = this.root.animate(
        [{ transform: "none", opacity: 1 }, { transform: "translateX(-55%) scale(0.88)", opacity: 0 }],
        { duration: 260, easing: "cubic-bezier(0.55, 0, 0.75, 0.2)", fill: "forwards" }
      );
      await done(out, 400);
      apply();
      const inn = this.root.animate(
        [{ transform: "translateX(55%) scale(0.88)", opacity: 0 }, { transform: "none", opacity: 1 }],
        { duration: 620, easing: "cubic-bezier(0.34, 1.45, 0.64, 1)" }
      );
      out.cancel();
      await done(inn, 900);
    } catch (_) {
      apply();
    } finally {
      this.swapping = null;
      if (this.pendingApply) {
        const next = this.pendingApply;
        this.pendingApply = null;
        next();
      }
    }
  }
}
