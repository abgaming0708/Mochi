// spring.js - real spring physics for the island.
//
// A Spring is a weight on a spring: every step, the force pulls it towards the target and
// friction slows it down. Give it a new target halfway and it keeps its speed, so
// interrupted animations stay smooth (a CSS transition can't do that).
//
//   damping ratio: 1 = arrives without overshoot, below 1 = overshoots a little and settles.

class Spring {
  constructor(value) {
    this.value = this.target = value;
    this.velocity = 0;
    this.stiffness = 300;
    this.damping = 30;
  }

  // mass is 1, so friction = 2 * ratio * sqrt(stiffness)
  tune(stiffness, ratio) {
    this.stiffness = stiffness;
    this.damping = 2 * ratio * Math.sqrt(stiffness);
    return this;
  }

  step(dt) {
    // Small fixed steps: the result is the same at 60 Hz and 144 Hz, and never explodes.
    for (let left = dt; left > 0; left -= 1 / 240) {
      const h = Math.min(left, 1 / 240);
      this.velocity += (this.stiffness * (this.target - this.value) - this.damping * this.velocity) * h;
      this.value += this.velocity * h;
    }
  }

  settled(precision) {
    return Math.abs(this.target - this.value) < precision && Math.abs(this.velocity) < precision * 20;
  }

  snap() {
    this.value = this.target;
    this.velocity = 0;
  }
}

// Runs a set of springs on ONE requestAnimationFrame loop, and stops it as soon as they all
// rest: an island that isn't moving costs nothing.
class SpringSet {
  constructor(springs, draw, onRest) {
    this.springs = springs;          // {name: [Spring, precision]}
    this.draw = draw;
    this.onRest = onRest;
    this.raf = 0;
    this.frames = 0;                 // for the tests: how many frames were drawn
  }

  kick() {
    if (this.raf) return;
    this.last = performance.now();
    this.raf = requestAnimationFrame(t => this._frame(t));
  }

  _frame(now) {
    const dt = Math.min(0.05, Math.max(0, (now - this.last) / 1000));   // after a hiccup: don't jump
    this.last = now;
    this.frames++;
    let moving = false;
    for (const [spring, precision] of Object.values(this.springs)) {
      spring.step(dt);
      if (spring.settled(precision)) spring.snap(); else moving = true;
    }
    this.draw();
    if (moving) {
      this.raf = requestAnimationFrame(t => this._frame(t));
    } else {
      this.raf = 0;
      this.onRest();
    }
  }

  // Jump to the end (window hidden, or animations switched off in Windows).
  finish() {
    cancelAnimationFrame(this.raf);
    this.raf = 0;
    for (const [spring] of Object.values(this.springs)) spring.snap();
    this.draw();
    this.onRest();
  }
}
