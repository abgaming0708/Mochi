// music.js - the Music page and the Home "now playing" card.
//
// Python sends two events:
//   "art"   {id, url, accent}            -> album art + dominant colour (only when it changes)
//   "media" {status, title, artist, position, duration, art_id, source, ...}
// The seek bar is interpolated locally between updates, so Python doesn't need to poll.

const Music = {
  state: null,
  trackKey: null,
  arts: new Map(),         // art_id -> {url, accent}; only the last few are kept
  dragging: false,
  page: "home",
  tickTimer: 0,

  init() {
    this.root = $("#music");
    this.trackBox = $(".track");
    this.vinyl = new Vinyl($("#main-vinyl"));
    this.miniVinyl = new Vinyl($("#mini-vinyl"), { fps: 30 });
    this.seek = $("#seek");
    this.volume = $("#volume");

    $("#btn-play").onclick = () => Mochi.call("play_pause");
    $("#btn-next").onclick = () => Mochi.call("next");
    $("#btn-prev").onclick = () => Mochi.call("previous");
    $("#mini-play").onclick = () => Mochi.call("play_pause");
    for (const b of $$("#sources button")) b.onclick = () => Mochi.call("play_source", b.dataset.source);
    Mochi.on("player", p => this.onPlayer(p));

    // Seek: show the time while dragging, send to Windows on release.
    this.seek.addEventListener("input", () => {
      this.dragging = true;
      setRangeFill(this.seek);
      $("#time-pos").textContent = fmtTime(this.seek.value);
    });
    this.seek.addEventListener("change", () => {
      this.dragging = false;
      Mochi.call("seek", Number(this.seek.value));
      if (this.state) movedTo(this.state, Number(this.seek.value));
    });

    // Volume: throttled so dragging doesn't flood Python.
    let volTimer = 0;
    this.volume.addEventListener("input", () => {
      setRangeFill(this.volume);
      this.updateVolumeIcon(Number(this.volume.value));
      if (volTimer) return;
      volTimer = setTimeout(() => {
        volTimer = 0;
        Mochi.call("set_volume", Number(this.volume.value) / 100);
      }, 60);
    });

    Mochi.on("art", a => this.onArt(a));
    Mochi.on("media", s => this.onMedia(s));
    Mochi.on("volume", v => this.onVolume(v));
    Mochi.on("active", () => this.updateEnabled());
    Mochi.on("page", p => { this.page = p; this.updateEnabled(); });
  },

  // Only animate what you can actually see.
  updateEnabled() {
    this.vinyl.setEnabled(Mochi.active && this.page === "music" && !Stage.on);
    this.miniVinyl.setEnabled(Mochi.active && this.page === "home");
    Rhythm.update();
    const ticking = Mochi.active && this.page === "music" && this.state && this.state.status === "playing";
    if (ticking && !this.tickTimer) this.tickTimer = setInterval(() => this.tick(), 200);
    if (!ticking && this.tickTimer) { clearInterval(this.tickTimer); this.tickTimer = 0; }
    this.tick();
  },

  onArt(art) {
    this.arts.set(art.id, art);
    while (this.arts.size > 4) this.arts.delete(this.arts.keys().next().value); // no leaks
    if (this.state && this.state.art_id === art.id) this.applyArt();
  },

  applyArt() {
    const art = this.state && this.state.status !== "idle" ? this.arts.get(this.state.art_id) : null;
    const url = art ? art.url : null;
    this.vinyl.setArt(url);
    this.miniVinyl.setArt(url);
    Mochi.setAccent(art ? art.accent : null);
    Ambient.setArt(url);
  },

  onMedia(s) {
    const prevKey = this.trackKey;
    const key = s.status === "idle" ? "idle" : `${s.app_id}|${s.title}|${s.artist}`;
    this.state = s;
    this.trackKey = key;

    const playing = s.status === "playing";
    for (const el of [this.root, $("#mini-player")]) {
      el.classList.toggle("idle", s.status === "idle");
      el.classList.toggle("playing", playing);
    }
    const icon = playing ? "pause" : "play";
    $("#btn-play").innerHTML = icons.svg(icon, 28);
    $("#mini-play").innerHTML = icons.svg(icon, 20);

    if (prevKey !== null && key !== prevKey && !Mochi.catchingUp) {
      // Track changed: slide the disc, fade the text.
      this.trackBox.classList.add("swap");
      this.vinyl.slideSwap(() => { this.renderTrack(); this.trackBox.classList.remove("swap"); });
      if (this.page !== "music") this.renderTrack();
    } else {
      this.renderTrack();
    }

    this.vinyl.setPlaying(playing);
    this.miniVinyl.setPlaying(playing);
    this.updateEnabled();
  },

  // Python is opening Spotify / YouTube for us ("opening"), is done ("idle") or gave up ("error").
  onPlayer(p) {
    this.player = p;
    for (const b of $$("#sources button")) b.classList.toggle("busy", p.phase === "opening" && b.dataset.source === p.source);
    this.renderTrack();
  },

  renderTrack() {
    const s = this.state;
    if (!s) return;
    const idle = s.status === "idle";
    const note = idle && this.player && this.player.phase !== "idle" ? this.player.message : "";
    setText($("#track-title"), idle ? "Nothing playing" : (s.title || "Unknown title"));
    setText($("#track-artist"), idle ? note || "Press play and I'll open it for you ♪" : (s.artist || s.album || ""));
    setText($("#mini-title"), idle ? "Nothing playing" : (s.title || "Unknown title"));
    setText($("#mini-artist"), idle ? note || "Press play to start some music" : (s.artist || ""));
    const badge = $("#source-badge");
    badge.dataset.kind = s.source.kind;
    setText(badge, s.source.name || "");

    this.seek.disabled = idle || !s.duration;
    this.seek.max = Math.max(1, s.duration || 1);
    setText($("#time-dur"), fmtTime(s.duration));
    this.applyArt();
    this.tick();
  },

  tick() {
    const s = this.state;
    if (!s || this.dragging) return;
    const pos = songPos(s);
    this.seek.value = pos;
    setRangeFill(this.seek);
    setText($("#time-pos"), fmtTime(pos));
    if (typeof Lyrics !== "undefined") Lyrics.update(pos);  // keep the lyric line in sync
  },

  onVolume(v) {
    const has = v && typeof v.value === "number";
    this.volume.disabled = !has;
    if (has) {
      this.volume.value = Math.round(v.value * 100);
      this.updateVolumeIcon(Number(this.volume.value));
    }
    setRangeFill(this.volume);
  },

  updateVolumeIcon(value) {
    $("#vol-icon").innerHTML = icons.svg(value === 0 ? "volume-x" : "volume-2", 18);
  },
};
