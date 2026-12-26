// place.js - where are you? Prayer times and the weather wait for the answer (backend/place.py).
//
// Windows knows, and WebView2 can ask it (navigator.geolocation). Mochi only asks after you said
// yes, only while the window is open, and at most every few hours. Python rounds and keeps the answer.

const Place = {
  AGAIN: 3 * 3600e3,       // you may have travelled
  RETRY: 10 * 60e3,        // Windows had no answer
  mode: "ask", name: "", known: false, problem: false, ready: false,
  looking: false, next: 0,

  init() {
    Mochi.on("place", p => {
      if (!p) return;
      const wanted = p.mode === "auto" && this.mode !== "auto";
      Object.assign(this, p);
      if (wanted) this.next = 0;
      this.look();
    });
    Mochi.on("active", () => this.look());
    Mochi.on("home_tick", () => this.look());
    Mochi.on("wake", () => { this.next = 0; this.look(); });
  },

  // Ask Windows, if it's time to.
  look() {
    if (this.mode !== "auto" || !this.ready || !Mochi.active || this.looking || Date.now() < this.next) return;
    this.looking = true;
    const done = (wait, method, ...args) => {
      this.looking = false;
      this.next = Date.now() + wait;
      this.tell(Mochi.call(method, ...args));
    };
    navigator.geolocation.getCurrentPosition(
      p => done(this.AGAIN, "place_found", p.coords.latitude, p.coords.longitude),
      () => done(this.RETRY, "place_failed"),
      { timeout: 20000, maximumAge: 600000 });
  },

  async tell(answer) {
    const p = await answer;
    if (p && p.ok !== false) Mochi.emit("place", p);
    return p;
  },

  useWindows() {
    this.next = 0;
    return this.tell(Mochi.call("place_use_windows"));
  },

  pick(id) { return this.tell(Mochi.call("place_pick", id)); },

  // What the weather and prayer cards say while they wait: [text, button or null]
  waiting() {
    if (this.mode === "auto" && !this.problem) return ["Finding where you are…", null];
    if (this.mode === "auto") return ["Windows can't tell where you are", "Choose a city"];
    return ["They depend on where you are", "Set your place"];
  },
};
