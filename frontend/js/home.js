// home.js - clock, greeting, weather and prayer times (with a live countdown).
// The clock ticks in JS (one timer, only while Home is visible); Python only
// sends new weather/prayer data occasionally.

const Home = {
  userName: "friend",
  schedule: [],
  timer: 0,
  page: "home",

  init() {
    Mochi.on("settings", s => { if (s) { this.userName = s.user_name || "friend"; this.tick(); } });
    Mochi.on("weather", w => this.renderWeather(w));
    Mochi.on("prayer", p => this.renderPrayer(p));
    Mochi.on("place", () => { if (this.waiting) this.renderWaiting(); });
    Mochi.on("active", () => this.updateTimer());
    Mochi.on("page", p => { this.page = p; this.updateTimer(); });
    Mochi.on("wake", () => this.tick());
    this.tick();
    this.updateTimer();
  },

  updateTimer() {
    const on = Mochi.active && this.page === "home";
    if (on && !this.timer) {
      this.tick();
      // align to the next full second so the clock flips exactly on time
      this.timer = setTimeout(() => {
        this.tick();
        this.timer = setInterval(() => this.tick(), 1000);
      }, 1000 - (Date.now() % 1000));
    } else if (!on && this.timer) {
      clearTimeout(this.timer);
      clearInterval(this.timer);
      this.timer = 0;
    }
  },

  greeting(hour) {
    if (hour >= 5 && hour < 12) return "Good morning";
    if (hour >= 12 && hour < 17) return "Good afternoon";
    if (hour >= 17 && hour < 21) return "Good evening";
    return "Good night";
  },

  tick() {
    const now = new Date();
    const hh = String(now.getHours() % 12 || 12);
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ampm = now.getHours() < 12 ? "am" : "pm";
    this.setClock(`${hh}:${mm}`, ampm);
    setText($("#date"), now.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" }));
    setText($("#greeting"), `${this.greeting(now.getHours())}, ${this.userName}`);
    if (now.getSeconds() % 20 === 0) Mochi.emit("home_tick", now);   // lets other Home cards refresh
    this.updateCountdown(now);
  },

  // Only a digit that changed is replaced, and it rolls in.
  setClock(text, ampm) {
    if (this.clockText === text + ampm) return;
    const old = this.clockText || "";
    this.clockText = text + ampm;
    const spans = [...text].map((c, i) => h("span", {}, c));
    $("#clock").replaceChildren(...spans, h("span.sec", {}, ampm));
    if (old.length !== this.clockText.length || !Mochi.active) return;
    spans.forEach((el, i) => {
      if (text[i] === old[i]) return;
      el.style.display = "inline-block";
      el.animate([{ transform: "translateY(35%)", opacity: 0 }, { transform: "none", opacity: 1 }],
        { duration: 500, easing: "cubic-bezier(0.22, 1, 0.36, 1)" });
    });
  },

  renderWeather(w) {
    const box = $("#weather"), ok = w && !w.error;
    box.classList.toggle("waiting", !!(w && w.waiting));
    box.onclick = w && w.waiting ? () => this.askPlace() : null;
    if (w && w.waiting) { box.dataset.tip = ""; this.waiting = true; this.renderWaiting(); return; }
    $("#weather-icon").innerHTML = icons.svg(ok ? w.icon : "wifi-off", 18);
    $("#weather-temp").textContent = ok ? `${w.temp}°` : "--°";
    $("#weather-label").textContent = ok ? w.label : (w && w.error) || "Weather unavailable";
    const more = [];                                  // the details wait in a tooltip
    if (ok) {
      more.push(w.place || "Where you are", `feels like ${w.feels_like}°`);
      if (w.high != null) more.push(`high ${w.high}°, low ${w.low}°`);
      if (w.humidity != null) more.push(`humidity ${w.humidity}%`);
      if (w.wind != null) more.push(`wind ${Math.round(w.wind)} km/h`);
      if (w.offline) more.push("offline: last known weather");
    }
    box.dataset.tip = more.join(" · ");
  },

  renderPrayer(p) {
    $(".prayer-card").classList.toggle("offline", !!(p && p.offline));
    this.waiting = !!(p && p.waiting);
    if (!p || p.error || p.waiting) {
      this.schedule = [];
      this.lastSig = this.skyMinute = null;
      if (this.waiting) { this.renderWaiting(); return; }
      setText($("#next-name"), "—");
      setText($("#countdown"), (p && p.error) || "Prayer times unavailable");
      $("#prayer-list").innerHTML = "";
      return;
    }
    this.schedule = p.schedule.map(x => ({ ...x, at: new Date(`${x.date}T${x.time}:00`) }));
    this.lastSig = this.skyMinute = null;     // new times: redraw
    this.updateCountdown(new Date());
  },

  // Nothing is shown before Mochi knows where you are: other people's prayer times would be wrong.
  renderWaiting() {
    const [text, button] = Place.waiting();
    $("#weather-icon").innerHTML = icons.svg("map-pin", 18);
    setText($("#weather-label"), button || text);
    setText($("#next-name"), "Prayer times");
    setText($("#countdown"), "");
    $("#prayer-list").replaceChildren(h("div.place-wait", {}, text, button && h("button.btn.primary", { onclick: () => this.askPlace() }, button)));
  },

  askPlace() { if (Place.waiting()[1]) Welcome.show("place"); },

  updateCountdown(now) {
    const minute = Math.floor(now / 60000), newMinute = minute !== this.skyMinute;
    this.skyMinute = minute;
    if (!this.schedule.length) { if (newMinute) Sky.paint(now, [], null); return; }
    const prayers = this.schedule.filter(p => p.name !== "Sunrise");
    let next = prayers.find(p => p.at > now);
    if (!next) {
      // Only today's data and Isha has passed: tomorrow's Fajr ≈ today's Fajr + 1 day.
      const fajr = prayers.find(p => p.name === "Fajr");
      if (fajr) next = { ...fajr, at: new Date(fajr.at.getTime() + 86400000) };
    }
    if (next) {
      const diff = Math.max(0, Math.floor((next.at - now) / 1000));
      const h = Math.floor(diff / 3600), m = Math.floor((diff % 3600) / 60), s = diff % 60;
      setText($("#next-name"), next.name);
      setText($("#countdown"), (h ? `in ${h}h ${m}m` : `in ${m}m ${String(s).padStart(2, "0")}s`));
    }
    // Today's list (render only when the set of past/next items changes)
    const todayIso = this.isoDate(now);
    const today = this.schedule.filter(p => p.date === todayIso);
    const list = today.length ? today : this.schedule.slice(0, 6);
    if (newMinute) Sky.paint(now, today, next);
    const sig = list.map(p => `${p.name}${p.at < now ? "p" : ""}${next && p.at - next.at === 0 ? "n" : ""}`).join();
    if (sig === this.lastSig) return;
    this.lastSig = sig;
    $("#prayer-list").innerHTML = list.map(p => {
      const cls = next && p.at - next.at === 0 ? "next" : (p.at < now ? "past" : "");
      return `<div class="prayer-item ${cls}">${p.name}<b>${this.to12h(p.time)}</b></div>`;
    }).join("");
  },

  isoDate(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  },

  to12h(t) {
    const [h, m] = t.split(":").map(Number);
    return `${h % 12 || 12}:${String(m).padStart(2, "0")}`;
  },
};
