// cyber.js - the Cyber tab: Connections · Devices · Passwords · Hashes · USB.

const Cyber = {
  page: "home",
  sub: "conn",
  data: {},
  filter: "",

  init() {
    const root = $("#page-cyber");
    root.classList.add("feature-page");
    this.tabs = UI.tabs(root, [
      { name: "conn", label: "Connections", note: "Every lit window is a connection", icon: "network" },
      { name: "lan", label: "Devices", note: "Who's on your Wi-Fi", icon: "router" },
      { name: "pw", label: "Passwords", note: "Strong ones, made here", icon: "key-round" },
      { name: "hash", label: "Hashes", note: "Is this file the real one?", icon: "hash" },
      { name: "usb", label: "USB", note: "What was plugged in", icon: "usb" },
    ], name => { this.sub = name; this.onShow(); });
    for (const m of ["netmon", "lan", "passwords", "hashes", "usb"]) {
      Mochi.on(`mod:${m}`, d => { this.data[m] = d; this.render(m); });
    }
    Mochi.on("page", p => { this.page = p; this.onShow(); });
    Mochi.on("active", () => this.onShow());
    setInterval(() => this.visible("conn") && Mochi.mod("netmon", "watch"), 5000);
  },

  visible(sub) { return Mochi.active && this.page === "cyber" && this.sub === sub; },

  onShow() {
    const hashArmed = this.visible("hash");
    if (this.data.hashes && this.data.hashes.enabled && hashArmed !== this.armed) {
      this.armed = hashArmed;
      Mochi.mod("hashes", "arm", { on: hashArmed });
    }
    if (this.page !== "cyber") return;
    if (this.visible("conn") && this.data.netmon && this.data.netmon.enabled) Mochi.mod("netmon", "watch");
    this.render();
  },

  off(panel, title) {
    panel.replaceChildren(h("div.card.glass", {}, h("div.empty", {}, `${title} is turned off. Turn it on in Settings → Modules.`)));
  },

  render(only) {
    const map = { netmon: "conn", lan: "lan", passwords: "pw", hashes: "hash", usb: "usb" };
    if (only && map[only] !== this.sub) return;
    if (this.page !== "cyber" && only) return;
    const p = this.tabs.panels;
    ({ conn: () => this.renderConn(p.conn), lan: () => this.renderLan(p.lan), pw: () => this.renderPw(p.pw),
       hash: () => this.renderHash(p.hash), usb: () => this.renderUsb(p.usb) })[this.sub]();
  },

  // ======================================================== connections
  renderConn(panel) {
    const d = this.data.netmon;
    if (!d || !d.enabled) return this.off(panel, "Connections monitor");
    if (!this.connUI) {
      // build once, then only refresh rows (keeps the filter box focused while typing)
      const filter = h("input.field.grow", { placeholder: "Filter by app, address or port…", oninput: e => { this.filter = e.target.value.toLowerCase(); this.fillConn(); } });
      const dns = h("input.switch", { type: "checkbox", checked: true, onchange: e => Mochi.mod("netmon", "set_dns", { on: e.target.checked }) });
      this.connBody = h("tbody");
      this.connCount = h("span.muted");
      this.connUI = h("div.card.glass", {},
        h("div.row-inline", {}, filter, h("label.row-inline.tight", {}, dns, "Look up server names"), this.connCount),
        h("div.table-wrap", {}, h("table.conn", {}, h("thead", {}, h("tr", {}, ...["App", "PID", "Remote", "Port", "State", "Local"].map(t => h("th", {}, t)))), this.connBody)),
        h("div.muted-note", {}, "New connections glow for a few seconds. Protected system processes show as “System (protected)”. Measured only while this view is open."));
    }
    if (!panel.contains(this.connUI)) panel.replaceChildren(this.connUI);
    this.fillConn();
  },

  fillConn() {
    const d = this.data.netmon;
    if (!d || !d.rows) return;
    World.lit = Math.max(0.06, Math.min(0.9, d.rows.length / 170));      // the city behind: one lit window per connection, roughly
    World.wake();
    const f = this.filter;
    const rows = d.rows.filter(r => !f || r.process.toLowerCase().includes(f) || r.remote_ip.includes(f) ||
      String(r.remote_port).includes(f) || (r.host || "").toLowerCase().includes(f));
    this.connCount.textContent = `${rows.length} connections`;
    this.connBody.replaceChildren(...rows.slice(0, 250).map(r => h("tr" + (d.now - r.first_seen < 6000 ? ".fresh" : ""), {},
      h("td.proc-name", {}, r.process), h("td", {}, r.pid),
      h("td", { title: r.remote_ip }, r.host || r.remote_ip), h("td", {}, r.remote_port),
      h("td", {}, h("span.state." + (r.state === "ESTABLISHED" ? "ok" : "other"), {}, r.state.toLowerCase().replace("_", " "))),
      h("td.muted", {}, r.local))));
  },

  // ============================================================ devices
  renderLan(panel) {
    const d = this.data.lan;
    if (!d || !d.enabled) return this.off(panel, "Wi-Fi devices");
    const mod = (a, args) => Mochi.mod("lan", a, args);
    const device = x => {
      const name = h("input.field.nick", { value: x.nickname, placeholder: x.hostname || x.vendor || "Name this device", maxlength: 40,
        onchange: e => mod("rename", { mac: x.mac, nickname: e.target.value }) });
      return h("div.item.device" + (x.online ? "" : ".offline") + (x.known ? "" : ".unknown"), {},
        h("span.dot" + (x.online ? ".on" : "")),
        h("div.main", {}, name, h("div.sub", {}, [x.ip, x.vendor, x.mac].filter(Boolean).join(" · "))),
        x.known ? null : h("button.btn", { icon: "check", onclick: () => mod("set_known", { mac: x.mac, known: true }) }, "It's mine"),
        h("button.btn-icon", { icon: "trash-2", title: "Forget", onclick: () => mod("forget", { mac: x.mac }) }));
    };
    panel.replaceChildren(h("div.card.glass", {},
      h("h3", { icon: "router" }, d.network ? `Your network ${d.network}` : "Your network", h("span.spacer"),
        h("button.btn.primary", { icon: d.scanning ? "radar" : "refresh-cw", disabled: d.scanning, onclick: async () => {
          // Only scan networks you own or may scan: ask the first time on each network.
          if (!d.trusted && !(await UI.confirm("Is this your own network (home Wi-Fi or your hotspot)?\n\nOnly scan networks you own or have permission to scan. Mochi will then also watch it for new devices."))) return;
          mod("scan", { confirm_own_network: true });
        } }, d.scanning ? "Scanning…" : "Scan now")),
      h("div.note-box", {}, d.message),
      h("div.list", {}, d.devices.length ? d.devices.map(device) : UI.empty("Press “Scan now” to see who's on your network")),
      d.trusted ? h("button.btn.ghost", { onclick: () => mod("untrust") }, "Stop watching this network") : null,
      h("div.muted-note", {}, `Only your own private network is scanned (one ping per address, no port scans). ${d.last_scan ? "Last scan " + UI.relative(d.last_scan) + "." : ""} New unknown devices trigger a notification.`)));
  },

  // ========================================================== passwords
  renderPw(panel) {
    const d = this.data.passwords;
    if (!d || !d.enabled) return this.off(panel, "Password generator");
    const s = this.pw ||= { mode: "password", length: 18, upper: true, lower: true, digits: true, symbols: true, avoid_ambiguous: true,
      words: 5, separator: "-", capitalize: true, add_number: true, result: null };
    const gen = async () => {
      const r = await Mochi.mod("passwords", "generate", s.mode === "password"
        ? { mode: "password", length: s.length, upper: s.upper, lower: s.lower, digits: s.digits, symbols: s.symbols, avoid_ambiguous: s.avoid_ambiguous }
        : { mode: "passphrase", words: s.words, separator: s.separator, capitalize: s.capitalize, add_number: s.add_number });
      if (r) { s.result = r; this.renderPw(panel); }
    };
    if (!s.result) { gen(); }
    const toggle = (key, label) => h("label.row-inline.tight", {}, h("input.switch", { type: "checkbox", checked: s[key], onchange: e => { s[key] = e.target.checked; gen(); } }), label);
    const meter = s.result ? { weak: 25, okay: 50, strong: 75, "very strong": 100 }[s.result.strength] : 0;
    const opts = s.mode === "password"
      ? h("div.stack", {},
          h("div.slider-row.pw", {}, h("b", {}, "Length"), (() => { const r = h("input", { type: "range", min: 8, max: 64, value: s.length,
            oninput: e => { s.length = Number(e.target.value); setRangeFill(e.target); lenOut.textContent = s.length; }, onchange: gen }); setRangeFill(r); return r; })(),
            (lenOut = h("b", {}, s.length))),
          h("div.row-inline", {}, toggle("upper", "A-Z"), toggle("lower", "a-z"), toggle("digits", "0-9"), toggle("symbols", "!@#"), toggle("avoid_ambiguous", "Avoid look-alikes (l 1 O 0)")))
      : h("div.stack", {},
          h("div.row-inline", {}, "Words", h("input.field.num", { type: "number", min: 3, max: 12, value: s.words, onchange: e => { s.words = Number(e.target.value); gen(); } }),
            "Separator", h("input.field.num", { value: s.separator, maxlength: 3, onchange: e => { s.separator = e.target.value; gen(); } })),
          h("div.row-inline", {}, toggle("capitalize", "Capitalise"), toggle("add_number", "Add a number")));
    var lenOut;
    panel.replaceChildren(h("div.card.glass.pw-card", {},
      h("div.segmented.inline", {}, ["password", "passphrase"].map(m => h("button" + (s.mode === m ? ".on" : ""), { onclick: () => { s.mode = m; s.result = null; this.renderPw(panel); } }, m === "password" ? "Password" : "Passphrase"))),
      h("div.pw-out", {}, s.result ? s.result.value : "…"),
      h("div.meter", {}, h("span", { style: { width: `${meter}%` }, dataset: { s: s.result ? s.result.strength : "" } })),
      h("div.muted-note", {}, s.result ? `${s.result.strength} · about ${s.result.bits} bits of randomness` : ""),
      h("div.row-inline", { style: { marginTop: "10px" } },
        h("button.btn.primary", { icon: "copy", onclick: async () => { if (s.result && await Mochi.mod("passwords", "copy", { value: s.result.value })) UI.snack("Copied — cleared from the clipboard in 30 s 🔒"); } }, "Copy"),
        h("button.btn", { icon: "refresh-cw", onclick: gen }, "New")),
      opts,
      h("div.muted-note", {}, "Made with Python's secrets module. Never saved, never shown in clipboard history.")));
  },

  // ============================================================= hashes
  renderHash(panel) {
    const d = this.data.hashes;
    if (!d || !d.enabled) return this.off(panel, "File hash checker");
    const job = d.job;
    const expected = h("input.field.grow", { placeholder: "Paste the expected hash to compare…", value: this.expected || "",
      oninput: e => { this.expected = e.target.value; showMatch(); } });
    const result = h("div.match");
    const showMatch = () => {
      const v = (this.expected || "").replace(/\s+/g, "").toLowerCase();
      if (!v || !job || !job.hashes) { result.replaceChildren(); return; }
      const algo = Object.entries(job.hashes).find(([, x]) => x === v);
      result.className = "match " + (algo ? "ok" : "bad");
      result.replaceChildren(algo ? `✅ Matches the ${algo[0].toUpperCase()}` : "❌ Doesn't match any of the hashes");
    };
    const rows = job && job.hashes ? Object.entries(job.hashes).map(([k, v]) => h("div.hash-row", {}, h("b", {}, k.toUpperCase()), h("code", {}, v),
      h("button.btn-icon", { icon: "copy", title: "Copy", onclick: () => Mochi.call("copy_text", v).then(() => UI.snack("Copied")) }))) : [];
    panel.replaceChildren(h("div.stack", {},
      h("div.dropzone.glass", { onclick: () => Mochi.mod("hashes", "pick") },
        h("span", { icon: "file-check", iconSize: 36 }), h("b", {}, "Drop a file here"), h("span.muted", {}, "or click to choose one")),
      job ? h("div.card.glass", {},
        h("h3", { icon: "hash" }, job.name, h("span.spacer"), h("span.muted", {}, `${(job.size / 2 ** 20).toFixed(1)} MB`)),
        job.error ? h("div.note-box.warn", {}, job.error)
          : job.hashes ? h("div", {}, rows, h("div.row-inline", { style: { marginTop: "10px" } }, expected), result)
          : h("div", {}, h("div.progress", {}, h("span", { style: { width: `${Math.round(job.progress * 100)}%` } })),
              h("div.row-inline", {}, h("span.muted", {}, `Hashing… ${Math.round(job.progress * 100)}%`), h("button.btn.ghost", { onclick: () => Mochi.mod("hashes", "cancel") }, "Cancel"))))
        : null));
    showMatch();
  },

  // ================================================================ usb
  renderUsb(panel) {
    const d = this.data.usb;
    if (!d || !d.enabled) return this.off(panel, "USB alerts");
    panel.replaceChildren(h("div.grid2", {},
      h("div.card.glass", {}, h("h3", { icon: "usb" }, "Drives now"),
        h("div.list", {}, d.drives.map(x => h("div.item", {}, h("b", {}, `${x.letter}:`), h("div.main", {}, h("div.title", {}, x.label || x.kind), h("div.sub", {}, x.kind)))))),
      h("div.card.glass", {}, h("h3", { icon: "list-checks" }, "USB log", h("span.spacer"),
        d.events.length ? h("button.btn.ghost", { onclick: () => Mochi.mod("usb", "clear_log") }, "Clear") : null),
        h("div.list", {}, d.events.length ? d.events.map(e => h("div.item", {},
          h("span", { icon: e.action === "added" ? "usb" : "arrow-down-to-line" }),
          h("div.main", {}, h("div.title", {}, `${e.action === "added" ? "Plugged in" : "Removed"}: ${e.label || e.kind} (${e.drive}:)`),
            h("div.sub", {}, new Date(e.at).toLocaleString())))) : UI.empty("No USB events yet — plug something in 🔌")))));
  },
};
