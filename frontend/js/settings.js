// settings.js - the Settings page. Every change is sent to Python, which saves
// settings.json atomically and echoes the new settings back as a "settings" event.

const SettingsPage = {
  init() {
    Mochi.on("settings", s => this.render(s));
    Mochi.on("modules", m => this.renderModules(m));
    Mochi.on("hotkey_warnings", w => this.renderWarnings(w));

    $("#set-name").addEventListener("change", e => this.save({ user_name: e.target.value.trim() }));
    $("#set-startup").addEventListener("change", e => this.save({ launch_at_startup: e.target.checked }));
    $("#set-dnd").addEventListener("change", e => this.save({ dnd: e.target.checked }));
    $("#set-mascot").addEventListener("change", e => this.save({ show_mascot: e.target.checked }));
    $("#set-bedtime").addEventListener("change", e => this.save({ mascot_bedtime: e.target.checked }));
    $("#set-lanscan").addEventListener("change", e => this.save({ lan_auto_scan: e.target.checked }));
    $("#set-lyrics").addEventListener("change", e => this.save({ lyrics_online: e.target.checked }));
    $("#set-rhythm").addEventListener("change", e => this.save({ rhythm: e.target.checked }));
    Mochi.on("module_list", list => this.renderToggles(list));
    for (const group of ["#set-theme", "#set-startup-mode"]) {
      $(group).addEventListener("click", e => {
        const btn = e.target.closest("button");
        if (!btn) return;
        const key = group === "#set-theme" ? "theme" : "startup_mode";
        if (key === "theme") Mochi.setTheme(btn.dataset.value);  // instant feedback
        this.save({ [key]: btn.dataset.value });
      });
    }
    $("#set-place").addEventListener("click", () => Welcome.show("place"));
    Mochi.on("place", p => p && setText($("#place-hint"), p.mode === "city" ? `${p.name} · for prayer times and weather`
      : p.mode === "ask" ? "Not set yet · for prayer times and weather"
      : p.known ? "Found by Windows · for prayer times and weather" : p.problem ? "Windows couldn't find you" : "Looking…"));
    this.initPlayer();
    this.initVoice();
    this.initGemini();
    this.initIsland();
    $("#btn-logs").onclick = () => Mochi.call("open_logs");
    $("#btn-quit").onclick = () => Mochi.call("quit");
  },

  // ---- Settings > Music
  initPlayer() {
    $("#player-default").onclick = e => e.target.dataset.value && this.save({ player: { default: e.target.dataset.value } });
    $("#player-tidy").onchange = e => this.save({ player: { tidy: e.target.checked } });
    $("#player-url").onchange = async e => {
      const r = await Mochi.call("update_settings", { player: { youtube_url: e.target.value } });
      if (r && r.ok === false) UI.snack(r.error);
    };
  },

  renderPlayer(s) {
    const cfg = s.player || {}, url = $("#player-url");
    for (const b of $$("#player-default button")) b.classList.toggle("on", b.dataset.value === cfg.default);
    $("#player-tidy").checked = cfg.tidy !== false;
    if (document.activeElement !== url) url.value = cfg.youtube_url || "";
  },

  // ---- Settings > Talk to Mochi
  initVoice() {
    const call = async action => {
      const r = await Mochi.call("module_call", "voice", action, {});
      if (r && r.ok === false) UI.snack(r.error);
    };
    $("#voice-try").onclick = () => call("talk");
    $("#voice-test").onclick = () => call("test_voice");
    $("#voice-speak").onchange = e => this.save({ voice: { speak: e.target.checked } });
    $("#voice-name").onchange = e => this.save({ voice: { voice: e.target.value } });
    Mochi.on("mod:voice", m => { this.voices = (m && m.voices) || []; this.renderVoice(this.settings || {}); });
  },

  renderVoice(s) {
    const cfg = s.voice || {}, select = $("#voice-name");
    $("#voice-speak").checked = cfg.speak !== false;
    select.replaceChildren(h("option", { value: "" }, "Windows default"), ...(this.voices || []).map(v => h("option", { value: v }, v)));
    select.value = cfg.voice || "";
    this.showKeys($("#talk-hotkey"), (s.hotkeys_used || {}).talk || (s.hotkeys || {}).talk || "");
  },

  // ---- Settings > Gemini (backend/ai.py; the key only ever travels from this page to Python)
  initGemini() {
    const mod = (action, args) => Mochi.mod("ai", action, args), field = $("#gemini-key"), buttons = [$("#gemini-save"), $("#gemini-paste")];
    const save = async (action, args) => {
      field.value = "";                                  // never leave it lying around in the page
      for (const b of buttons) b.disabled = true;
      if (await mod(action, args) && await mod("set_gemini", { enabled: true })) UI.snack("Gemini is on ✨");
      for (const b of buttons) b.disabled = false;
    };
    const saveKey = () => field.value.trim() ? save("save_gemini_key", { key: field.value }) : field.focus();
    buttons[0].onclick = saveKey;
    buttons[1].onclick = () => save("paste_gemini_key", {});   // Mochi's window has no right-click menu to paste with
    field.onkeydown = e => e.key === "Enter" && saveKey();
    $("#gemini-get").onclick = () => Mochi.call("open_url", "https://aistudio.google.com/apikey");
    $("#gemini-forget").onclick = async () => (await UI.confirm("Remove the Gemini key from this PC?")) && mod("forget_gemini_key");
    const set = async patch => { await mod("set_gemini", patch); this.renderGemini(); };
    $("#gemini-on").onchange = e => set({ enabled: e.target.checked });
    $("#gemini-private").onchange = e => set({ private: e.target.checked });
    $("#gemini-model").onchange = e => set({ model: e.target.value });
    Mochi.on("mod:ai", m => { this.ai = m; this.renderGemini(); });
    this.renderGemini();
  },

  renderGemini() {
    const running = !!(this.ai && this.ai.enabled), g = (running && this.ai.gemini) || {}, select = $("#gemini-model");
    $("#gemini-on").checked = !!g.enabled;
    $("#gemini-on").disabled = !g.has_key;
    $("#gemini-private").checked = !!g.private;
    $("#gemini-private").disabled = select.disabled = !g.has_key;
    $("#gemini-key-row").hidden = !!g.has_key;
    $("#gemini-saved-row").hidden = !g.has_key;
    $("#gemini-save").disabled = $("#gemini-paste").disabled = $("#gemini-key").disabled = !running;
    $("#gemini-state").textContent = !running ? "Turn on the AI assistant under Modules first"
      : g.enabled ? "On · handles everything you say. If it can't answer, this PC takes over"
      : g.has_key ? "Off · nothing is sent to Google" : "Off · add your key below to turn it on";
    $("#talk-privacy").textContent = g.enabled ? "Gemini is on: the text of what you say goes to Google." : "The text stays here too.";
    select.replaceChildren(...Object.entries(g.models || {}).map(([id, name]) => h("option", { value: id }, name)));
    select.value = g.model || "";
  },

  showKeys(el, combo) {
    el.replaceChildren(...combo.split("+").flatMap((k, i) => [i ? "+" : "", h("kbd", {}, k ? k[0].toUpperCase() + k.slice(1) : "")]));
  },

  // ---- Settings > Island
  ISLAND_ALERTS: { track: "Song changed", timer: "Timers, alarms, pomodoro", battery: "Battery & charger",
    usb: "USB drives", student: "Classes & deadlines", network: "New Wi-Fi devices" },

  initIsland() {
    const set = patch => this.save({ island: patch });
    for (const box of $$("[data-island]")) box.onchange = () => set({ [box.dataset.island]: box.checked });
    $("#island-monitor").onchange = e => set({ monitor: e.target.value });
    $("#island-speed").onclick = e => e.target.dataset.value && set({ speed: e.target.dataset.value });
    $("#island-reset").onclick = () => set({ offset: 0 });
    $("#island-alerts").append(...Object.entries(this.ISLAND_ALERTS).map(([kind, label]) => h("label.module-toggle", {},
      h("input.switch", { type: "checkbox", dataset: { alert: kind }, onchange: e => set({ alerts: { [kind]: e.target.checked } }) }),
      h("span", {}, label))));
  },

  renderIsland(s) {
    const cfg = s.island || {};
    for (const box of $$("[data-island]")) box.checked = cfg[box.dataset.island] !== false;
    for (const box of $$("[data-alert]")) box.checked = (cfg.alerts || {})[box.dataset.alert] !== false;
    for (const b of $$("#island-speed button")) b.classList.toggle("on", b.dataset.value === (cfg.speed || "normal"));
    const select = $("#island-monitor");
    select.replaceChildren(...(s.monitors || []).map(m => h("option", { value: m.id }, m.name)));
    select.value = cfg.monitor;
    if (select.selectedIndex < 0) select.value = "primary";     // that monitor isn't plugged in right now
    const combo = (s.hotkeys_used || {}).toggle_island || (s.hotkeys || {}).toggle_island || "";
    this.showKeys($("#island-hotkey"), combo);
  },

  async save(patch) {
    const result = await Mochi.call("update_settings", patch);
    if (result && result.ok !== false) Mochi.emit("settings", result);
  },

  render(s) {
    if (!s) return;
    const name = $("#set-name");
    if (document.activeElement !== name) name.value = s.user_name || "";
    $("#set-startup").checked = !!s.launch_at_startup;
    $("#set-dnd").checked = !!s.dnd;
    $("#set-mascot").checked = s.show_mascot !== false;
    $("#set-bedtime").checked = s.mascot_bedtime !== false;
    $("#set-lanscan").checked = s.lan_auto_scan !== false;
    $("#set-lyrics").checked = s.lyrics_online !== false;
    $("#set-rhythm").checked = s.rhythm !== false;
    $("#startup-hint").textContent = s.launch_at_startup
      ? (s.startup_registered ? "On · starts quietly after you sign in" : "On · will register on next launch")
      : "Off";
    for (const b of $$("#set-theme button")) b.classList.toggle("on", b.dataset.value === s.theme);
    for (const b of $$("#set-startup-mode button")) b.classList.toggle("on", b.dataset.value === s.startup_mode);
    $("#logs-path").textContent = s.logs_path || "";
    this.settings = s;
    this.renderPlayer(s);
    this.renderVoice(s);
    this.renderIsland(s);
    this.renderWarnings(s.hotkey_warnings);
  },

  renderWarnings(w) {
    const entries = Object.entries(w || {});
    $("#hotkey-warnings").innerHTML = entries
      .map(([name, msg]) => `<div class="warn">⚠ ${esc(name.replace("_", " "))}: ${esc(msg)}</div>`).join("");
  },

  // On/off switches for every feature module (Python sends the list as "module_list").
  renderToggles(list) {
    $("#module-toggles").replaceChildren(...(list || []).map(m => h("label.module-toggle", { title: m.description },
      h("input.switch", { type: "checkbox", checked: m.enabled, onchange: async e => {
        const box = e.target;
        box.disabled = true;
        const r = await Mochi.call("set_module_enabled", m.name, box.checked);
        box.disabled = false;
        if (!r || r.ok === false) { box.checked = !box.checked; UI.snack((r && r.error) || "Couldn't change that"); }
      } }),
      h("span", {}, m.title))));
  },

  renderModules(m) {
    $("#module-list").innerHTML = Object.entries(m || {})
      .map(([name, st]) => `<span class="mod ${st.ok ? "" : "bad"}" title="${esc(st.error || "OK")}">${esc(name)}</span>`)
      .join("");
  },
};
