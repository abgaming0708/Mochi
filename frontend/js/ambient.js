// ambient.js - the main window's atmosphere: album-art background, light under the mouse,
// theme reveal and tooltips. Nothing here runs unless you move the mouse or something changes.

const Ambient = {
  init() {
    this.box = $(".ambient");
    this.canvas = $(".ambient canvas");
    this.calm = matchMedia("(prefers-reduced-motion: reduce)");
    this.initLight();
    this.initTips();
    this.initThemeReveal();
  },

  // Album art as a soft wash. It is blurred ONCE into a tiny canvas that the browser stretches,
  // so there is no live blur for the GPU to repeat.
  async setArt(url) {
    if (url === this.url) return;
    this.url = url;
    const token = (this.token = (this.token || 0) + 1);
    if (!url) { this.box.classList.remove("art"); Rhythm.setCover(null); return; }
    let bmp = null;
    try {
      bmp = await createImageBitmap(await (await fetch(url)).blob());
      if (token !== this.token) return;                  // a newer song arrived meanwhile
      Rhythm.setCover(bmp);
      const c = this.canvas, ctx = c.getContext("2d");
      ctx.filter = "blur(16px) saturate(1.5)";
      ctx.drawImage(bmp, -30, -50, c.width + 60, c.height + 100);
      this.box.classList.add("art");
    } catch (_) {
      this.box.classList.remove("art");                  // no wash is fine, the glows remain
    } finally {
      if (bmp) bmp.close();
    }
  },

  // The card under the mouse gets a soft light at the pointer (at most once per frame).
  initLight() {
    let last = null, card = null, raf = 0;
    const draw = () => {
      raf = 0;
      const next = last.target.closest ? last.target.closest(".card.glass, .track.glass, .lyrics.glass") : null;
      if (card && card !== next) card.classList.remove("lit");
      card = next;
      if (!card) return;
      const r = card.getBoundingClientRect();
      card.style.setProperty("--mx", `${Math.round(last.clientX - r.left)}px`);
      card.style.setProperty("--my", `${Math.round(last.clientY - r.top)}px`);
      card.classList.add("lit");
    };
    document.addEventListener("pointermove", e => { last = e; raf ||= requestAnimationFrame(draw); }, { passive: true });
    document.documentElement.addEventListener("pointerleave", () => { if (card) card.classList.remove("lit"); card = null; });
  },

  // Our own tooltips. The text moves from title="" to data-tip, so Windows doesn't show its white box too.
  initTips() {
    const tip = document.body.appendChild(h("div#tip"));
    let timer = 0, owner = null;
    const hide = () => { clearTimeout(timer); owner = null; tip.classList.remove("show"); };
    const adopt = e => {
      const el = e.target.closest && e.target.closest("[title], [data-tip]");
      if (el && el.title) {
        el.dataset.tip = el.title;
        if (!el.textContent.trim()) el.setAttribute("aria-label", el.title);   // icon buttons keep a spoken name
        el.removeAttribute("title");
      }
      return el;
    };
    document.addEventListener("focusin", adopt);
    if (document.activeElement) adopt({ target: document.activeElement });
    document.addEventListener("pointerover", e => {
      const el = adopt(e);
      if (el === owner) return;
      hide();
      if (!el || !el.dataset.tip) return;
      owner = el;
      timer = setTimeout(() => {
        if (!el.isConnected) return;
        tip.textContent = el.dataset.tip;
        const r = el.getBoundingClientRect(), w = tip.offsetWidth, t = tip.offsetHeight;
        const side = el.closest(".sidebar");              // the dock's tips open to the right
        let x = side ? r.right + 10 : r.left + r.width / 2 - w / 2;
        let y = side ? r.top + r.height / 2 - t / 2 : r.bottom + 8;
        if (y + t > innerHeight - 6) y = r.top - t - 8;
        x = Math.max(6, Math.min(innerWidth - w - 6, x));
        tip.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
        tip.classList.add("show");
      }, 450);
    });
    document.addEventListener("pointerdown", hide, true);
    document.addEventListener("wheel", hide, { passive: true });
    document.documentElement.addEventListener("pointerleave", hide);
    Mochi.on("page", hide);
  },

  // Dark <-> light: the new theme grows from the last click. First load and hidden windows switch instantly.
  initThemeReveal() {
    addEventListener("pointerdown", e => {
      document.documentElement.style.setProperty("--rx", `${e.clientX}px`);
      document.documentElement.style.setProperty("--ry", `${e.clientY}px`);
    }, { passive: true });
    const plain = Mochi.setTheme;
    let current = null;               // settings arrive often; only a real change is animated
    Mochi.setTheme = theme => {
      const first = current === null;
      if (theme === current) return;
      current = theme;
      const instant = first || !Mochi.active || this.calm.matches || !document.startViewTransition;
      if (instant) return plain(theme);
      const vt = document.startViewTransition(() => plain(theme));
      vt.ready.catch(() => {});       // skipped (e.g. window just got hidden): the theme still changes
      vt.finished.catch(() => {});
    };
  },
};
