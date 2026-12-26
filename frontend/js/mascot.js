// mascot.js - Mochi the mochi! A round little blob drawn in SVG and animated with CSS.
//
// Put <div class="mascot-slot" data-size="80"></div> anywhere and call Mascot.mountAll().
// Every mascot on the page shares one mood, worked out from the app's state:
//
//   cheer   - a timer / pomodoro / focus session just finished (a few seconds)
//   tired   - battery low and not charging
//   yawn    - it's between 1 and 5 AM (with a gentle "go sleep" bubble)
//   focus   - a pomodoro focus block is running (tiny glasses!)
//   dance   - music is playing (bobs along)
//   sleep   - paused / nothing playing (z z z)
//
// Click it for a random reaction. Settings → "Show mascot" hides it everywhere.

const MASCOT_SVG = `
<svg viewBox="0 0 120 112" class="mascot-svg" aria-hidden="true">
  <defs><linearGradient id="m-jelly" x1="0" y1="0" x2="0" y2="1"><stop class="m-top" offset="0"/><stop class="m-low" offset="1"/></linearGradient>
    <radialGradient id="m-blush"><stop offset="0" stop-color="#ff7fa6" stop-opacity="0.8"/><stop offset="1" stop-color="#ff7fa6" stop-opacity="0"/></radialGradient></defs>
  <ellipse class="m-shadow" cx="60" cy="106" rx="34" ry="5"/>
  <g class="m-body-g">
    <path class="m-body" d="M10 72 C10 32 34 14 60 14 C86 14 110 32 110 72 C110 94 90 102 60 102 C30 102 10 94 10 72Z"/>
    <path class="m-sprout" d="M60 15 C57 3 46 0 36 3 C40 12 50 16 60 15 C70 16 80 12 84 3 C74 0 63 3 60 15Z"/>
    <ellipse class="m-shine" cx="40" cy="34" rx="11" ry="5.5" transform="rotate(-18 40 34)"/>
    <g class="m-eyes m-open">
      <ellipse cx="44" cy="61" rx="5" ry="6"/><ellipse cx="76" cy="61" rx="5" ry="6"/>
      <circle class="m-glint" cx="45.8" cy="58.6" r="1.8"/><circle class="m-glint" cx="77.8" cy="58.6" r="1.8"/>
    </g>
    <g class="m-eyes m-closed"><path d="M38 62 q6 5 12 0"/><path d="M70 62 q6 5 12 0"/></g>
    <g class="m-eyes m-happy"><path d="M38 63 q6 -7 12 0"/><path d="M70 63 q6 -7 12 0"/></g>
    <ellipse class="m-cheek" cx="31" cy="73" rx="11" ry="7.5"/><ellipse class="m-cheek" cx="89" cy="73" rx="11" ry="7.5"/>
    <path class="m-mouth m-smile" d="M54 72 q6 6 12 0"/>
    <ellipse class="m-mouth m-yawn" cx="60" cy="76" rx="4.5" ry="6.5"/>
    <path class="m-mouth m-open-mouth" d="M53 71 q7 11 14 0 z"/>
    <g class="m-glasses"><circle cx="44" cy="61" r="10.5"/><circle cx="76" cy="61" r="10.5"/><path d="M54.5 60 h11"/></g>
    <path class="m-sweat" d="M97 42 q5 8 0 11 q-5 -3 0 -11z"/>
  </g>
  <g class="m-zzz"><text x="90" y="30">z</text><text x="100" y="18">z</text><text x="108" y="8">z</text></g>
  <g class="m-hearts"><text x="6" y="34">♥</text><text x="100" y="30">♥</text><text x="54" y="10">✦</text></g>
  <g class="m-notes"><text x="2" y="44">♪</text><text x="104" y="46">♫</text></g>
</svg>`;

const Mascot = {
  state: { playing: false, focus: false, batteryLow: false, cheerUntil: 0 },
  mood: "sleep",
  enabled: true,
  bedtime: true,

  init() {
    Mochi.on("media", s => { this.state.playing = s && s.status === "playing"; this.update(); });
    Mochi.on("mod:pomodoro", p => { this.state.focus = !!(p && p.enabled && p.phase === "focus" && p.ends_at); this.update(); });
    Mochi.on("mod:battery", b => {
      const r = b && b.enabled ? b.reading : null;
      this.state.batteryLow = !!(r && !r.plugged && r.percent <= b.low);
      this.update();
    });
    Mochi.on("celebrate", () => this.cheer());
    Mochi.on("settings", s => {
      if (!s) return;
      this.enabled = s.show_mascot !== false;
      this.bedtime = s.mascot_bedtime !== false;
      document.documentElement.classList.toggle("no-mascot", !this.enabled);
      this.update();
    });
    setInterval(() => Mochi.active && this.update(), 60_000);   // re-check the time of day
    this.mountAll();
  },

  // Replace every empty .mascot-slot in `root` with a mascot.
  mountAll(root = document) {
    for (const slot of root.querySelectorAll(".mascot-slot:not(.mounted)")) {
      slot.classList.add("mounted");
      const size = Number(slot.dataset.size) || 80;
      const el = h("div.mascot", { style: { width: `${size}px`, height: `${size * 112 / 120}px` }, title: "Mochi",
        onclick: e => { e.stopPropagation(); this.react(el); } });
      el.innerHTML = MASCOT_SVG;
      el.append(h("div.mascot-bubble"));
      slot.replaceChildren(el);
    }
    this.update();
  },

  cheer() {
    this.state.cheerUntil = Date.now() + 4200;
    this.update();
    setTimeout(() => this.update(), 4300);
  },

  computeMood() {
    const s = this.state, hour = new Date().getHours();
    if (Date.now() < s.cheerUntil) return "cheer";
    if (s.batteryLow) return "tired";
    if (this.bedtime && hour >= 1 && hour < 5) return "yawn";
    if (s.focus) return "focus";
    if (s.playing) return "dance";
    return "sleep";
  },

  update() {
    this.mood = this.computeMood();
    Mochi.emit("mood", this.mood);                  // the 3D Mochi of the main window (jelly.js) listens
    const bubble = { yawn: "It's late… go sleep? 🌙", tired: "Battery's low… plug me in? 🔌", cheer: "Yay! You did it! 🎉" }[this.mood] || "";
    if (typeof Jelly !== "undefined" && Jelly.bubble) Jelly.bubble.textContent = bubble;
    for (const el of document.querySelectorAll(".mascot")) {
      el.dataset.mood = this.mood;
      const b = el.querySelector(".mascot-bubble");
      if (b && !el.classList.contains("tiny")) b.textContent = bubble;
    }
  },

  react(el) {
    const reactions = ["spin", "wiggle", "love", "wink", "boing"];
    const r = reactions[Math.floor(Math.random() * reactions.length)];
    el.dataset.react = "";
    void el.offsetWidth;            // restart the animation even for the same reaction
    el.dataset.react = r;
    clearTimeout(el._reactTimer);
    el._reactTimer = setTimeout(() => { el.dataset.react = ""; }, 1300);
  },
};
