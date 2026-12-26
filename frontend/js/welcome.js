// welcome.js - Mochi's first two questions: what's your name, and where are you?
//
// Shown by itself once on a new Mochi. The same card opens again from Home and Settings to change the place.

const Welcome = {
  open: false, step: "", asked: false, name: "", busy: 0,

  init() {
    this.root = h("div#welcome", { role: "dialog", "aria-modal": "true", "aria-labelledby": "welcome-title", hidden: true,
      onclick: e => { if (e.target === this.root && !this.first) this.close(); } });
    this.card = h("div.welcome-card");
    this.root.append(this.card);
    document.body.append(this.root);
    Mochi.on("settings", s => { if (s) { this.welcomed = !!s.welcomed; this.nameKnown = s.name_known !== false; this.name = s.user_name || ""; this.begin(); } });
    Mochi.on("place", () => { this.placeKnown = true; this.begin(); if (this.open) this.onPlace(); });
    addEventListener("keydown", e => {
      if (!this.open) return;
      if (e.key === "Escape") { e.stopImmediatePropagation(); e.preventDefault(); this.later(); }
    }, true);
  },

  // Only once, and only what is still unanswered. "Not now" is an answer too: Home keeps a button for it.
  begin() {
    if (this.asked || this.nameKnown === undefined || !this.placeKnown) return;
    this.asked = true;
    if (!this.welcomed && (!this.nameKnown || Place.mode === "ask")) this.show(this.nameKnown ? "place" : "name", true);
  },

  show(step, first = false) {
    this.first = first;
    this.open = true;
    this.root.hidden = false;
    this.behind(true);
    document.body.classList.add("welcoming");
    Jelly.host = this.card;                 // Mochi asks in person: he sits on the card
    this.go(step);
  },

  close() {
    if (!this.open) return;
    this.open = this.waitingForPlace = false;
    this.busy++;                            // answers still on their way no longer matter
    this.root.hidden = true;
    this.behind(false);
    if (this.first) SettingsPage.save({ welcomed: true });
    document.body.classList.remove("welcoming");
    Jelly.host = null;
    Jelly.settle();
  },

  // Everything behind the card waits, except the window's own buttons.
  behind(waits) { for (const el of $$(".app > :not(.topbar)")) el.inert = waits; },

  later() { if (this.step === "name") this.saveName(); else this.close(); },

  go(step) {
    this.step = step;
    this.busy++;
    const parts = { name: () => this.nameStep(), place: () => this.placeStep(), city: () => this.cityStep() }[step]();
    this.card.replaceChildren(...parts.filter(Boolean));
    this.card.animate([{ opacity: 0.3, transform: "translateY(10px)" }, { opacity: 1, transform: "none" }], { duration: 380, easing: "cubic-bezier(0.22, 1, 0.36, 1)" });
    const focus = $("input, .btn.primary", this.card);
    if (focus) { focus.focus(); if (focus.select) focus.select(); }
    requestAnimationFrame(() => Jelly.settle());
  },

  head(title, text) {
    return [h("h2#welcome-title", {}, title), h("p", {}, text)];
  },

  // ---------------------------------------------------------------- your name
  nameStep() {
    const input = h("input.field", { type: "text", maxlength: "24", value: this.name === "friend" ? "" : this.name, placeholder: "Your name",
      "aria-label": "Your name", autocomplete: "off", spellcheck: "false", onkeydown: e => { if (e.key === "Enter") this.saveName(); } });
    this.input = input;
    return [...this.head("Hi, I'm Mochi!", "What should I call you?"),
      h("div.welcome-row", {}, input, h("button.btn.primary", { onclick: () => this.saveName() }, "That's me"))];
  },

  saveName() {
    const name = this.input.value.trim();
    if (name) SettingsPage.save({ user_name: name });
    this.nameKnown = true;
    if (Place.mode === "ask") this.go("place"); else this.close();
    Jelly.jump(40);
  },

  // --------------------------------------------------------------- your place
  placeStep() {
    if (Place.mode === "auto" && !Place.known && !Place.problem) this.waitingForPlace = true;
    if (this.waitingForPlace && !Place.problem) return [...this.head("Finding where you are…", "This takes a few seconds."), h("div.welcome-dots", {}, h("i"), h("i"), h("i"))];
    const failed = Place.mode === "auto" && Place.problem;
    return [
      ...(failed
        ? this.head("I couldn't find you", "Location may be switched off in Windows. Turn it on, or tell me your city.")
        : this.head("Where are you?", "Prayer times and weather depend on it.")),
      h("div.welcome-row.center", {},
        h("button.btn.primary", { icon: "map-pin", onclick: () => this.useWindows() }, failed ? "Try again" : "Use my location"),
        failed ? h("button.btn", { onclick: () => Mochi.call("place_windows_settings") }, "Windows settings") : null,
        h("button.btn", { onclick: () => this.go("city") }, "Type a city")),
      failed ? null : h("small", {}, "Only a rough position (about 1 km) goes to the prayer and weather services."),
      h("button.welcome-later", { onclick: () => this.close() }, this.first ? "Not now" : "Close"),
    ];
  },

  async useWindows() {
    this.waitingForPlace = true;
    Place.problem = Place.known = false;    // only a fresh answer counts
    this.go("place");
    await Place.useWindows();
  },

  onPlace() {
    if (this.step !== "place" || !this.waitingForPlace) return;
    if (Place.problem) { this.waitingForPlace = false; this.go("place"); }
    else if (Place.known && !Place.looking) this.done();
  },

  done() {
    this.waitingForPlace = false;
    this.close();
    Mochi.emit("celebrate");
  },

  // ---------------------------------------------------------------- your city
  cityStep() {
    this.list = h("div.welcome-cities", { role: "listbox", "aria-label": "Cities" });
    const input = h("input.field", { type: "text", maxlength: "80", placeholder: "For example Berlin", "aria-label": "City", autocomplete: "off", spellcheck: "false",
      oninput: () => { clearTimeout(this.typing); this.typing = setTimeout(() => this.search(input.value), 450); },
      onkeydown: e => { if (e.key === "Enter") { clearTimeout(this.typing); this.search(input.value, true); } } });
    return [...this.head("Which city?", "Pick yours from the list."), h("div.welcome-row", {}, input), this.list,
      h("button.welcome-later", { onclick: () => this.go("place") }, "Back")];
  },

  // `take`: Enter was pressed, so a single match is the answer
  async search(text, take = false) {
    text = text.trim();
    const turn = ++this.busy;
    if (text.length < 2) { this.list.replaceChildren(); return; }
    const res = await Mochi.call("place_search", text);
    if (turn !== this.busy || this.step !== "city") return;         // you typed on, or left
    const cities = (res && res.cities) || [];
    if (take && cities.length === 1) return this.pick(cities[0]);
    const say = t => h("div.empty", {}, t);
    this.list.replaceChildren(...(cities.length ? cities.map(c => h("button", { role: "option", onclick: () => this.pick(c) }, h("b", {}, c.name), h("span", {}, c.detail)))
      : [say(res && res.ok === false ? "I can't search without the internet." : `I don't know a city called “${text}”.`)]));
    Jelly.settle();
  },

  async pick(city) {
    const p = await Place.pick(city.id);
    if (p && p.ok !== false) this.done(); else UI.snack((p && p.error) || "That didn't work. Please try again.");
  },
};
