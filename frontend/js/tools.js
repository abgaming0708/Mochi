// tools.js - the Tools tab: Quick controls · Monitor · Clipboard · Screenshots · Downloads · Launcher
// plus the battery badge in the sidebar.

const Tools = {
  page: "home",
  sub: "quick",
  data: {},

  init() {
    const root = $("#page-tools");
    root.classList.add("feature-page");
    this.tabs = UI.tabs(root, [
      { name: "quick", label: "Quick", note: "Switches within reach", icon: "sun-medium" },
      { name: "monitor", label: "Monitor", note: "How your PC is doing", icon: "cpu" },
      { name: "clip", label: "Clipboard", note: "Everything you copied", icon: "clipboard-list" },
      { name: "shots", label: "Screenshots", note: "Catch what's on screen", icon: "camera" },
      { name: "downloads", label: "Downloads", note: "A place for every file", icon: "folder-input" },
      { name: "launch", label: "Launcher", note: "Your apps, one click away", icon: "rocket" },
    ], name => { this.sub = name; this.onShow(); });

    for (const m of ["quick", "battery", "screenshot", "clipboard", "launcher", "downloads", "sysmon"]) {
      Mochi.on(`mod:${m}`, d => { this.data[m] = d; this.render(m); });
    }
    Mochi.on("mod:battery", d => this.renderBattery(d));
    Mochi.on("page", p => { this.page = p; this.onShow(); });
    Mochi.on("active", () => this.onShow());
    // System monitor samples only while this view is visible: renew the lease every 5 s.
    setInterval(() => this.visible("monitor") && Mochi.mod("sysmon", "watch"), 5000);
  },

  visible(sub) {
    return Mochi.active && this.page === "tools" && this.sub === sub;
  },

  onShow() {
    if (this.page !== "tools") return;
    if (this.sub === "quick" && this.data.quick && this.data.quick.enabled) Mochi.mod("quick", "refresh");
    if (this.visible("monitor") && this.data.sysmon && this.data.sysmon.enabled) Mochi.mod("sysmon", "watch");
    this.render();
  },

  off(panel, title) {
    panel.replaceChildren(h("div.card.glass", {}, h("div.empty", {}, `${title} is turned off. Turn it on in Settings → Modules.`)));
  },

  render(only) {
    const p = this.tabs.panels, map = { quick: "quick", sysmon: "monitor", clipboard: "clip", screenshot: "shots", downloads: "downloads", launcher: "launch" };
    if (only && map[only] && map[only] !== this.sub) return;   // only redraw what's on screen
    if (this.page !== "tools" && only) return;
    ({ quick: () => this.renderQuick(p.quick), monitor: () => this.renderMonitor(p.monitor), clip: () => this.renderClip(p.clip),
       shots: () => this.renderShots(p.shots), downloads: () => this.renderDownloads(p.downloads), launch: () => this.renderLaunch(p.launch) })[this.sub]();
  },

  // ============================================================ quick
  renderQuick(panel) {
    const d = this.data.quick;
    if (!d || !d.enabled) return this.off(panel, "Quick controls");
    const mod = (a, args) => Mochi.mod("quick", a, args);
    const slider = (value, onchange) => {
      const r = h("input", { type: "range", min: 0, max: 100, value: value ?? 0, disabled: value === null || value === undefined });
      setRangeFill(r);
      let t = 0;
      r.addEventListener("input", () => { setRangeFill(r); clearTimeout(t); t = setTimeout(() => onchange(Number(r.value)), 120); });
      return r;
    };
    const tile = (icon, label, on, available, onclick) => h("button.quick-tile" + (on ? ".on" : "") + (available ? "" : ".na"),
      { onclick: available ? onclick : null, title: available ? "" : "Not available on this PC" }, h("span", { icon, iconSize: 22 }), h("b", {}, label),
      h("small", {}, available ? (on ? "On" : "Off") : "n/a"));
    const radios = d.radios || {};
    panel.replaceChildren(h("div.stack", {},
      h("div.quick-tiles", {},
        tile(radios.wifi ? "wifi" : "wifi-off", "Wi-Fi", radios.wifi, "wifi" in radios, () => mod("set_radio", { kind: "wifi", on: !radios.wifi })),
        tile(radios.bluetooth ? "bluetooth" : "bluetooth-off", "Bluetooth", radios.bluetooth, "bluetooth" in radios, () => mod("set_radio", { kind: "bluetooth", on: !radios.bluetooth })),
        tile("contrast", "Dark mode", d.dark, d.dark !== null && d.dark !== undefined, () => mod("set_dark", { dark: !d.dark })),
        tile(d.dnd ? "bell-off" : "bell", "Do not disturb", d.dnd, true, () => mod("set_dnd", { on: !d.dnd })),
        tile(d.mute ? "volume-x" : "volume-2", "Mute", d.mute, d.mute !== null && d.mute !== undefined, () => mod("set_mute", { mute: !d.mute }))),
      h("div.card.glass", {},
        h("div.slider-row", {}, h("span", { icon: "sun-medium", iconSize: 20 }), h("b", {}, "Brightness"),
          slider(d.brightness, v => mod("set_brightness", { value: v })), h("span.muted", {}, d.brightness === null ? "n/a" : "")),
        h("div.slider-row", {}, h("span", { icon: "volume-2", iconSize: 20 }), h("b", {}, "System volume"),
          slider(d.volume, v => mod("set_volume", { value: v })), h("span", {}))),
      h("div.muted-note", {}, "Dark mode switches Windows itself (apps and taskbar). Do-not-disturb only silences Mochi.")));
  },

  // ============================================================ monitor
  renderMonitor(panel) {
    const d = this.data.sysmon;
    if (!d || !d.enabled) return this.off(panel, "System monitor");
    if (d.cpu === undefined) {
      panel.replaceChildren(h("div.card.glass", {}, h("div.empty", {}, "Measuring… 📈")));
      return;
    }
    const spark = (vals, cls) => {
      const w = 220, hgt = 46, n = Math.max(2, vals.length);
      const pts = vals.map((v, i) => `${(i / (n - 1)) * w},${hgt - (v / 100) * hgt}`).join(" ");
      const el = h("div.spark" + (cls ? "." + cls : ""));
      el.innerHTML = `<svg viewBox="0 0 ${w} ${hgt}" preserveAspectRatio="none"><polyline points="0,${hgt} ${pts} ${w},${hgt}" class="fill"/><polyline points="${pts}" class="line"/></svg>`;
      return el;
    };
    const g = d.gpu;
    const temp = d.cpu_temp_available ? `${d.cpu_temp ?? "…"}°C` : "unavailable";
    const procRows = list => h("div.proc-list", {}, (list || []).map(p => h("div.proc", {}, h("span", {}, p.name), h("small", {}, `pid ${p.pid}`),
      h("b", {}, list === d.top.cpu ? `${p.cpu}%` : `${p.mem} MB`))));
    panel.replaceChildren(h("div.stack", {},
      h("div.grid3", {},
        h("div.card.glass.stat", {}, h("div.k", {}, "CPU"), h("div.v", {}, `${Math.round(d.cpu)}%`), spark(d.cpu_hist),
          h("div.muted-note", {}, `Temperature: ${temp}`)),
        h("div.card.glass.stat", {}, h("div.k", {}, "Memory"), h("div.v", {}, `${Math.round(d.ram)}%`), spark(d.ram_hist, "b"),
          h("div.muted-note", {}, `${d.ram_used} / ${d.ram_total} GB`)),
        h("div.card.glass.stat", {}, h("div.k", {}, g ? g.name.replace("NVIDIA GeForce ", "") : "GPU"),
          h("div.v", {}, g ? `${g.util}%` : "—"), spark(d.gpu_hist, "c"),
          h("div.muted-note", {}, g ? `${g.temp}°C · VRAM ${(g.vram_used / 1024).toFixed(1)} / ${(g.vram_total / 1024).toFixed(1)} GB` : "No NVIDIA GPU detected"))),
      d.top ? h("div.grid2", {},
        h("div.card.glass", {}, h("h3", { icon: "cpu" }, "Top CPU"), procRows(d.top.cpu)),
        h("div.card.glass", {}, h("h3", { icon: "memory-stick" }, "Top memory"), procRows(d.top.mem))) : null,
      h("div.muted-note", {}, "Mochi only measures while this view is open.")));
  },

  // ========================================================== clipboard
  renderClip(panel) {
    const d = this.data.clipboard;
    if (!d || !d.enabled) return this.off(panel, "Clipboard history");
    const mod = (a, args) => Mochi.mod("clipboard", a, args);
    const search = h("input.field.grow", { placeholder: "Search your clipboard…", value: this.clipQuery || "" });
    const list = h("div.list");
    const draw = () => {
      const q = search.value.toLowerCase();
      this.clipQuery = search.value;
      const items = d.items.filter(i => !q || (i.text || "").toLowerCase().includes(q) || (q === "image" && i.kind === "image"));
      list.replaceChildren(...(items.length ? items.map(i => clipItem(i, mod)) : [UI.empty(d.items.length ? "Nothing matches" : "Copy something and it shows up here ✂️")]));
    };
    search.addEventListener("input", draw);
    draw();
    panel.replaceChildren(h("div.card.glass", {},
      h("div.row-inline", {}, search,
        h("label.row-inline.tight", {}, h("input.switch", { type: "checkbox", checked: d.paused, onchange: e => mod("set_paused", { paused: e.target.checked }) }), "Pause"),
        h("button.btn.danger", { icon: "trash-2", onclick: async () => { if (await UI.confirm("Delete every clipboard item that isn't pinned?")) mod("clear"); } }, "Clear all")),
      h("div.muted-note", {}, "Ctrl+Alt+V opens this anywhere. Passwords from password managers are never saved, and everything stays on this PC."),
      list));
  },

  // ========================================================= screenshots
  renderShots(panel) {
    const d = this.data.screenshot;
    if (!d || !d.enabled) return this.off(panel, "Screenshots");
    const mod = (a, args) => Mochi.mod("screenshot", a, args);
    panel.replaceChildren(h("div.grid2", {},
      h("div.card.glass", {}, h("h3", { icon: "camera" }, "Take a screenshot"),
        h("p.muted", {}, "Press Ctrl+Alt+S anywhere. Drag to pick a region, or press Enter for the full screen (Esc cancels)."),
        h("div.row-inline", {},
          h("button.btn.primary", { icon: "camera", onclick: () => { Mochi.call("minimize"); setTimeout(() => mod("capture"), 450); } }, "Capture now"),
          h("button.btn", { icon: "folder-open", onclick: () => mod("open_folder") }, "Open folder"))),
      h("div.card.glass", {}, h("h3", { icon: "check" }, "Last screenshot"),
        d.last ? h("div", {}, h("div.title", {}, d.last.path.split("\\").pop()), h("div.muted-note", {}, `${d.last.size[0]}×${d.last.size[1]} · ${UI.relative(d.last.at)} · saved in ${d.folder}`))
               : UI.empty("None yet"))));
  },

  // =========================================================== downloads
  async renderDownloads(panel) {
    const d = this.data.downloads;
    if (!d || !d.enabled) {
      // Off by default: show a preview of what would happen before turning it on.
      panel.replaceChildren(h("div.card.glass", {}, h("h3", { icon: "folder-input" }, "Downloads sorter is off"),
        h("p.muted", {}, "When on, new files in your Downloads folder are moved into Images, Videos, Music, Documents, Archives, Installers, Code or Other. Nothing is ever overwritten, and you can undo the last 20 moves."),
        h("button.btn.primary", { icon: "eye", onclick: () => this.showPreview(panel) }, "Preview what it would do")));
      return;
    }
    const mod = (a, args) => Mochi.mod("downloads", a, args);
    panel.replaceChildren(h("div.grid2", {},
      h("div.card.glass", {}, h("h3", { icon: "folder-input" }, "Sorting new downloads"),
        h("p.muted", {}, `Watching ${d.folder}. Files are moved once the download has finished.`),
        h("div.row-inline", {}, h("button.btn", { icon: "eye", onclick: () => this.showPreview(panel, true) }, "Sort existing files…"))),
      h("div.card.glass", {}, h("h3", { icon: "undo-2" }, "Recent moves"),
        h("div.list", {}, d.moves.length ? d.moves.map(m => h("div.item" + (m.undone ? ".done" : ""), {},
          h("div.main", {}, h("div.title", {}, m.name), h("div.sub", {}, `→ ${m.category} · ${UI.relative(m.at)}`)),
          m.undone ? h("small.muted", {}, "undone") : h("button.btn-icon", { icon: "undo-2", title: "Undo", onclick: () => mod("undo", { id: m.id }) })))
          : UI.empty("Nothing moved yet")))));
  },

  async showPreview(panel, enabled = false) {
    // "preview" is a look-only action, allowed even while the sorter is switched off.
    const items = await Mochi.mod("downloads", "preview");
    if (!items) return;
    const counts = {};
    for (const i of items) counts[i.category] = (counts[i.category] || 0) + 1;
    panel.replaceChildren(h("div.card.glass", {}, h("h3", { icon: "eye" }, `Preview — ${items.length} files in Downloads`),
      h("div.chips", {}, Object.entries(counts).map(([c, n]) => h("span.chip", {}, `${c}: ${n}`))),
      h("div.list.preview-list", {}, items.slice(0, 80).map(i => h("div.item", {}, h("div.main", {}, h("div.title", {}, i.name)), h("span.chip", {}, i.category)))),
      h("div.row-inline", {},
        enabled ? h("button.btn.primary", { icon: "check", onclick: async () => { const n = await Mochi.mod("downloads", "sort_now"); if (n !== null) UI.snack(`Sorted ${n} files`); this.render(); } }, "Sort these now")
                : h("button.btn.primary", { icon: "check", onclick: async () => { await Mochi.call("set_module_enabled", "downloads", true); UI.snack("Downloads sorter is on — new files will be sorted"); } }, "Turn on for new downloads"),
        h("button.btn.ghost", { onclick: () => this.render() }, "Back")),
      h("div.muted-note", {}, enabled ? "This moves the files listed above." : "Turning it on only sorts NEW downloads. Existing files stay where they are unless you choose “Sort existing files”.")));
  },

  // ============================================================ launcher
  renderLaunch(panel) {
    const d = this.data.launcher;
    if (!d || !d.enabled) return this.off(panel, "Launcher");
    const counts = { app: 0, store: 0, recent: 0 };
    for (const e of d.entries) counts[e.kind]++;
    panel.replaceChildren(h("div.grid2", {},
      h("div.card.glass", {}, h("h3", { icon: "rocket" }, "Launcher"),
        h("p.muted", {}, "Press Alt+Space anywhere, start typing, Enter to open. Arrow keys to move, Esc to close."),
        h("div.chips", {}, h("span.chip", {}, `${counts.app} apps`), h("span.chip", {}, `${counts.store} Store apps`), h("span.chip", {}, `${counts.recent} recent files`)),
        h("div.row-inline", { style: { marginTop: "10px" } },
          h("button.btn.primary", { icon: "search", onclick: () => Mochi.call("popup_open", "launcher") }, "Open launcher"),
          h("button.btn", { icon: "refresh-cw", onclick: () => Mochi.mod("launcher", "reindex").then(n => n && UI.snack(`Indexed ${n} items`)) }, "Re-index"))),
      h("div.card.glass", {}, h("h3", { icon: "sparkles" }, "Things you can type"),
        h("div.tips", {}, ["chrome", "timer 10", "pomodoro", "sleep 30", "next song / pause", "focus 45", "12*(3+4)^2", "5 km to mi", "100 f to c", "2.5 kg in lb"].map(t => h("code", {}, t))))));
  },

  // ============================================================ battery
  renderBattery(d) {
    const el = $("#battery-badge");
    if (!el) return;
    const r = d && d.enabled ? d.reading : null;
    el.hidden = !r;
    if (!r) return;
    const icon = r.plugged ? "battery-charging" : (r.percent <= d.low ? "battery-low" : "battery");
    el.className = "battery-badge" + (r.percent <= d.low && !r.plugged ? " low" : "");
    el.title = `${r.percent}%${r.plugged ? " · charging" : ""}${r.secs_left ? ` · about ${Math.round(r.secs_left / 60)} min left` : ""}`;
    el.innerHTML = icons.svg(icon, 18) + `<span>${r.percent}%</span>`;
  },
};

// One clipboard row (shared with the popup).
function clipItem(i, mod, onPick) {
  const body = i.kind === "image" ? h("img.clip-thumb", { src: i.thumb, alt: "image" }) : h("div.clip-text", {}, i.text);
  return h("div.item.clip" + (i.pinned ? ".pinned" : ""), { dataset: { id: i.id } },
    h("div.main", { onclick: () => (onPick ? onPick(i) : mod("copy", { id: i.id }).then(r => r && UI.snack("Copied!"))) }, body,
      h("div.sub", {}, UI.relative(i.created))),
    h("button.btn-icon", { icon: i.pinned ? "pin-off" : "pin", title: i.pinned ? "Unpin" : "Pin (never deleted)", onclick: () => mod("pin", { id: i.id, pinned: !i.pinned }) }),
    h("button.btn-icon", { icon: "trash-2", title: "Delete", onclick: () => mod("delete", { id: i.id }) }));
}
