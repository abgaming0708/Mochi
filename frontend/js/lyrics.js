// lyrics.js - the lyrics card on the Music page.
//
// Python sends "lyrics" {key, status, lines:[{t, text}], plain} once per track
// (status: loading | synced | plain | instrumental | none | offline | idle).
// For synced lyrics, Music.tick() calls Lyrics.update(position) ~5x a second;
// we highlight the current line and glide the list so it sits near the top third.

const LYRIC_LEAD = 0.25; // show a line a quarter-second early: feels in time with the singer

const Lyrics = {
  data: null,
  els: [],
  current: -2,
  status: "idle",
  collapsed: false,

  init() {
    this.root = $("#lyrics");
    this.view = $("#lyrics-view");
    this.list = $("#lyrics-lines");
    this.msg = $("#lyrics-msg");
    this.tag = $("#lyrics-tag");

    Mochi.on("lyrics", d => { this.data = d; this.render(); });
    Mochi.on("media", () => this.render());
    Mochi.on("settings", s => s && this.setCollapsed(s.show_lyrics === false, false));
    Mochi.on("page", () => requestAnimationFrame(() => this.center()));

    $("#btn-lyrics-toggle").onclick = () => this.setCollapsed(!this.collapsed, true);

    // Click a line to jump there in the song.
    this.list.addEventListener("click", e => {
      const line = e.target.closest(".lyric");
      if (!line || this.status !== "synced") return;
      const t = Number(line.dataset.t);
      Mochi.call("seek", t);
      if (Music.state) {
        movedTo(Music.state, t);
        Music.tick();
      }
    });

    // Re-centre after the window is maximised / restored (debounced).
    let resizeTimer = 0;
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => this.center(), 120);
    });
  },

  setCollapsed(collapsed, save) {
    this.collapsed = collapsed;
    this.root.classList.toggle("collapsed", collapsed);
    $("#btn-lyrics-toggle").title = collapsed ? "Show lyrics" : "Hide lyrics";
    if (save) Mochi.call("update_settings", { show_lyrics: !collapsed });
    if (!collapsed) requestAnimationFrame(() => this.center());
  },

  trackKey() {
    const s = Music.state;
    return s && s.status !== "idle" && s.title ? `${s.title}|${s.artist || ""}` : "";
  },

  render() {
    const key = this.trackKey();
    const d = this.data && this.data.key === key ? this.data : null;
    const status = !key ? "idle" : (d ? d.status : "loading");
    if (status === this.status && d === this.renderedData) return;   // nothing changed
    this.status = status;
    this.renderedData = d;

    this.root.dataset.status = status;
    this.tag.textContent = { synced: "synced", plain: "not synced" }[status] || "";
    this.msg.textContent = {
      idle: "Lyrics will appear here when music plays ♪",
      loading: "Finding the lyrics…",
      none: "No lyrics found for this one 🎶",
      instrumental: "Instrumental — just vibes ♪",
      offline: "Lyrics need the internet. I'll try again soon.",
      off: "Online lyrics are switched off in Settings.",
    }[status] || "";

    // Rebuild the list (old nodes are dropped, so nothing piles up between songs).
    this.list.style.transform = "";
    this.list.textContent = "";
    this.els = [];
    this.current = -2;
    this.view.scrollTop = 0;

    if (status === "synced") {
      const frag = document.createDocumentFragment();
      d.lines.forEach((line, i) => {
        const el = document.createElement("div");
        el.className = "lyric" + (line.text ? "" : " gap");
        el.dataset.t = line.t;
        el.dataset.i = i;
        el.textContent = line.text || "♪ ♪ ♪";
        frag.appendChild(el);
        this.els.push(el);
      });
      this.list.appendChild(frag);
      Music.tick();       // highlight the right line straight away
      this.center();
    } else if (status === "plain") {
      const el = document.createElement("div");
      el.className = "plain";
      el.textContent = d.plain;
      this.list.appendChild(el);
    }
  },

  // Called by Music.tick() with the live song position (seconds).
  update(pos) {
    if (this.status !== "synced" || !this.renderedData) return;
    const lines = this.renderedData.lines;
    // binary search: last line whose time has come
    let lo = 0, hi = lines.length - 1, idx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (lines[mid].t <= pos + LYRIC_LEAD) { idx = mid; lo = mid + 1; } else hi = mid - 1;
    }
    if (idx === this.current) return;
    const prev = this.current;
    this.current = idx;
    // only touch the lines whose state changed (cheap even for long songs)
    const from = Math.max(0, Math.min(prev, idx)), to = Math.max(prev, idx);
    for (let i = from; i <= to && i < this.els.length; i++) {
      this.els[i].classList.toggle("now", i === idx);
      this.els[i].classList.toggle("past", i < idx);
    }
    if (prev === -2 || Math.abs(idx - prev) > 1) {   // first paint or a seek: fix every line
      this.els.forEach((el, i) => { el.classList.toggle("now", i === idx); el.classList.toggle("past", i < idx); });
    }
    this.center();
  },

  // Glide the list so the current line sits about a third of the way down.
  center() {
    if (this.status !== "synced" || !this.els.length || this.collapsed) return;
    const el = this.els[Math.max(0, this.current)];
    const y = this.view.clientHeight * 0.36 - (el.offsetTop + el.offsetHeight / 2);
    this.list.style.transform = `translateY(${Math.round(y)}px)`;
  },
};
