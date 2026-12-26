// ui.js - small helpers shared by the v2+ tabs (Focus, Tools, Cyber, AI).
//
//   Mochi.mod("timers", "start_timer", {seconds: 300})  -> calls a module action, shows errors nicely
//   h("button.pill-btn", {onclick}, "Text")              -> tiny DOM builder (text is always safe)
//   UI.tabs(container, [...])                            -> segmented sub-navigation
//   UI.ticker(fn)                                        -> a 1-second tick that only runs while visible

// ---- calling feature modules -------------------------------------------------
Mochi.mod = async function (module, action, args = {}) {
  const res = await Mochi.call("module_call", module, action, args);
  if (!res || res.ok === false) {
    UI.snack((res && res.error) || "Something went wrong");
    return null;
  }
  return res.result === undefined ? true : res.result;
};

// ---- DOM builder: h("div.card.glass#id", {attrs}, children...) -------------------
// Strings become text nodes (never HTML), so user data can't inject markup.
function h(spec, attrs = {}, ...children) {
  const [, tag = "div", rest = ""] = spec.match(/^([a-z0-9-]*)(.*)$/i) || [];
  const el = document.createElement(tag || "div");
  for (const part of rest.match(/[.#][^.#]+/g) || []) {
    if (part[0] === ".") el.classList.add(part.slice(1));
    else el.id = part.slice(1);
  }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") {
      // CSS variables ("--lvl") need setProperty; normal ones can be assigned
      for (const [prop, val] of Object.entries(v)) {
        if (prop.startsWith("--")) el.style.setProperty(prop, val); else el.style[prop] = val;
      }
    }
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k === "icon") el.insertAdjacentHTML("afterbegin", icons.svg(v, attrs.iconSize || 16));
    else if (k === "iconSize") continue;
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const UI = {
  // Mochi's little in-app message bubble (errors, confirmations)
  snack(msg, ms = 3200) {
    let box = $("#snack");
    if (!box) {
      box = h("div#snack");
      document.body.append(box);
    }
    box.textContent = msg;
    box.classList.add("show");
    clearTimeout(this._snackTimer);
    this._snackTimer = setTimeout(() => box.classList.remove("show"), ms);
  },

  // The head of a page: a big title on the sky (the open tab's name) and slim icon tabs. Returns {show(name)}.
  tabs(container, tabs, onChange) {
    const bar = h("div.subtabs"), title = h("h1"), note = h("p");
    const panels = {};
    for (const t of tabs) {
      bar.append(h("button", { dataset: { tab: t.name }, icon: t.icon, iconSize: 18, title: t.label, onclick: () => show(t.name) }));
      panels[t.name] = h(`div.subpanel#panel-${t.name}`);
    }
    container.append(h("header.page-head", {}, h("div.page-title", {}, title, note), bar), ...Object.values(panels));
    function show(name, silent = false) {
      const tab = tabs.find(t => t.name === name);
      title.textContent = tab.label;
      note.textContent = tab.note || "";
      for (const b of bar.children) b.classList.toggle("on", b.dataset.tab === name);
      for (const [n, p] of Object.entries(panels)) p.classList.toggle("on", n === name);
      if (!silent && onChange) onChange(name);
      if (!silent) Mochi.emit("tab", name);
    }
    show(tabs[0].name, true);   // first tab, without the callback (the caller isn't set up yet)
    return { show, panels };
  },

  // A 1 s ticker that runs only while `isVisible()` and the window is active.
  ticker(fn, isVisible) {
    let timer = 0;
    const update = () => {
      const on = Mochi.active && isVisible();
      if (on && !timer) { fn(); timer = setInterval(fn, 1000); }
      if (!on && timer) { clearInterval(timer); timer = 0; }
    };
    Mochi.on("active", update);
    Mochi.on("page", () => setTimeout(update));
    return { update };
  },

  // "1:05:09" / "4:32"
  clock(sec) {
    return fmtTime(Math.max(0, Math.ceil(sec)));
  },

  // "in 2d 4h", "in 35 min", "3h ago"
  relative(ms) {
    const diff = ms - Date.now(), a = Math.abs(diff) / 1000;
    let s;
    if (a < 60) s = "under a minute";
    else if (a < 3600) s = `${Math.round(a / 60)} min`;
    else if (a < 86400) s = `${Math.floor(a / 3600)}h ${Math.floor((a % 3600) / 60)}m`;
    else s = `${Math.floor(a / 86400)}d ${Math.floor((a % 86400) / 3600)}h`;
    return diff >= 0 ? `in ${s}` : `${s} ago`;
  },

  // SVG progress ring (0..1). Returns the element; call UI.setRing(el, p) to update.
  ring(size = 220, stroke = 10) {
    const r = (size - stroke) / 2, c = 2 * Math.PI * r;
    const wrap = h("div.ring", { style: { width: `${size}px`, height: `${size}px` } });
    wrap.innerHTML = `<svg viewBox="0 0 ${size} ${size}"><circle class="track" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-width="${stroke}"/>` +
      `<circle class="bar" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-width="${stroke}" stroke-dasharray="${c}" stroke-dashoffset="${c}"/></svg>`;
    wrap.dataset.c = c;
    return wrap;
  },
  setRing(ring, p) {
    const c = Number(ring.dataset.c), offset = c * (1 - Math.max(0, Math.min(1, p)));
    // Every step glides for almost a second, so a step nobody can see would keep the page moving all the time.
    if (ring.offset !== undefined && Math.abs(offset - ring.offset) < 0.7 && p < 1) return;
    ring.offset = offset;
    ring.querySelector(".bar").style.strokeDashoffset = offset;
  },

  // Ask before doing something destructive.
  async confirm(message) {
    return window.confirm(message);
  },

  empty(text) {
    return h("div.empty", {}, text);
  },
};

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
