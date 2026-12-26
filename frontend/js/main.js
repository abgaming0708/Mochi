// main.js - boots the main window: navigation, window buttons, coming-soon pages.

const Nav = {
  init() {
    this.indicator = $(".nav-indicator");
    for (const btn of $$(".nav-btn")) btn.onclick = () => this.go(btn.dataset.page);
    window.addEventListener("resize", () => this.moveIndicator());
  },

  go(page) {
    const pages = $$(".nav-btn").map(b => b.dataset.page);
    const down = pages.indexOf(page) >= pages.indexOf(document.body.dataset.page);
    if (document.body.dataset.page !== page) this.enter($(`#page-${page}`), down);
    document.body.dataset.page = page;              // the background lights follow this
    for (const btn of $$(".nav-btn")) btn.classList.toggle("active", btn.dataset.page === page);
    for (const sec of $$(".page")) sec.classList.toggle("active", sec.id === `page-${page}`);
    this.moveIndicator();
    Mochi.emit("page", page);
  },

  // Cards rise in one after another, from the side you're travelling towards.
  enter(sec, down) {
    sec.style.setProperty("--dir", down ? 1 : -1);
    $$(".page-title, .glass, .subtabs, .turntable, .quick-tile", sec).filter(el => el.offsetParent).forEach((el, i) => el.style.setProperty("--i", Math.min(i, 8)));
    sec.classList.add("entering");
    clearTimeout(sec.enterTimer);
    sec.enterTimer = setTimeout(() => sec.classList.remove("entering"), 1050);
  },

  moveIndicator() {
    const active = $(".nav-btn.active");
    if (active) this.indicator.style.transform = `translateY(${active.offsetTop}px)`;
  },
};

function buildComingSoon() {   // (all tabs are built now; kept for future placeholder pages)
  for (const sec of $$(".page.soon")) {
    sec.innerHTML = `
      <div class="soon-card glass">
        <div class="blob"><span class="cheek l"></span><span class="cheek r"></span></div>
        <h2>${sec.dataset.soon}</h2>
        <span class="ver">coming in ${sec.dataset.version}</span>
        <p class="muted">${sec.dataset.text}</p>
      </div>`;
  }
}

// Maximise / fullscreen. Python resizes the native window; we just update the buttons.
const WindowMode = {
  mode: "normal",

  init() {
    $("#btn-max").onclick = () => Mochi.call("toggle_maximize");
    $("#btn-full").onclick = () => Mochi.call("toggle_fullscreen");
    // Double-click the top bar = maximise / restore, like any Windows app.
    $(".topbar").addEventListener("dblclick", e => {
      if (!e.target.closest("button")) Mochi.call("toggle_maximize");
    });
    document.addEventListener("keydown", e => {
      if (e.key === "F11") { e.preventDefault(); Mochi.call("toggle_fullscreen"); }
      else if (e.key === "Escape" && this.mode === "fullscreen") Mochi.call("set_window_mode", "normal");
    });
    Mochi.on("window_mode", m => this.apply(m.mode));
  },

  apply(mode) {
    this.mode = mode;
    document.body.classList.toggle("mode-maximized", mode === "maximized");
    document.body.classList.toggle("mode-fullscreen", mode === "fullscreen");
    $("#btn-max").innerHTML = icons.svg(mode === "maximized" ? "copy" : "square", 14);
    $("#btn-max").title = mode === "maximized" ? "Restore" : "Maximise (double-click the top bar)";
    $("#btn-full").innerHTML = icons.svg(mode === "fullscreen" ? "shrink" : "expand", 15);
    $("#btn-full").title = mode === "fullscreen" ? "Exit fullscreen (Esc)" : "Fullscreen (F11)";
    // A maximised/fullscreen window shouldn't be draggable around.
    for (const el of $$(".brand, .drag-fill")) el.classList.toggle("pywebview-drag-region", mode === "normal");
  },
};

document.addEventListener("DOMContentLoaded", () => {
  buildComingSoon();
  icons.render();
  World.init();
  Sky.init();
  Ambient.init();
  Rhythm.init();
  Music.init();
  Place.init();
  Home.init();
  SettingsPage.init();
  Lyrics.init();
  Student.init();
  Focus.init();
  Tools.init();
  Cyber.init();
  AI.init();
  Jelly.init();
  Mascot.init();
  Stage.init();
  Welcome.init();
  Nav.init();
  WindowMode.init();

  $("#btn-island").onclick = () => Mochi.call("toggle_island");
  $("#btn-min").onclick = () => Mochi.call("minimize");
  $("#btn-close").onclick = () => Mochi.call("close_to_tray");

  Nav.go("home");
  Mochi.start("main");
});
