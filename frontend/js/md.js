// md.js - a tiny, SAFE markdown renderer for AI answers and notes.
//
// Safety: every piece of text is HTML-escaped FIRST, then we add our own tags.
// Raw HTML in the markdown is shown as text, images are never loaded (so an
// answer can't make Mochi fetch anything from the internet), and links only
// work for http(s) - they open in your normal browser via Python, never inside Mochi.

const Md = {
  render(src) {
    const lines = String(src || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (/^```/.test(line)) {                       // fenced code block
        const code = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]);
        i++;
        out.push(`<pre><code>${esc(code.join("\n"))}</code></pre>`);
        continue;
      }
      const head = /^(#{1,4})\s+(.*)$/.exec(line);
      if (head) { out.push(`<h${head[1].length + 2}>${this.inline(head[2])}</h${head[1].length + 2}>`); i++; continue; }
      if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {     // list (bullets or numbers)
        const ordered = /^\s*\d/.test(line);
        const items = [];
        while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, "").replace(/^\[( |x)\]\s*/i, m => (m.toLowerCase().includes("x") ? "☑ " : "☐ ")));
          i++;
        }
        const tag = ordered ? "ol" : "ul";
        out.push(`<${tag}>${items.map(t => `<li>${this.inline(t)}</li>`).join("")}</${tag}>`);
        continue;
      }
      if (/^>\s?/.test(line)) { out.push(`<blockquote>${this.inline(line.replace(/^>\s?/, ""))}</blockquote>`); i++; continue; }
      if (/^\s*(---|\*\*\*)\s*$/.test(line)) { out.push("<hr>"); i++; continue; }
      if (!line.trim()) { i++; continue; }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^(```|#{1,4}\s|\s*([-*+]|\d+[.)])\s|>)/.test(lines[i])) para.push(lines[i++]);
      out.push(`<p>${para.map(p => this.inline(p)).join("<br>")}</p>`);
    }
    return out.join("");
  },

  inline(text) {
    let s = esc(text);
    const codes = [];
    s = s.replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    s = s.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/__([^_]+)__/g, "<b>$1</b>");
    s = s.replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>");
    s = s.replace(/~~([^~]+)~~/g, "<s>$1</s>");
    // links: [text](https://...) - the url is already escaped; only http(s) becomes clickable
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="#" data-url="$2" title="$2">$1</a>');
    s = s.replace(/\u0000(\d+)\u0000/g, (_, n) => `<code>${codes[n]}</code>`);
    return s;
  },

  // Put rendered markdown into an element and make links open in the real browser.
  into(el, src) {
    el.innerHTML = this.render(src);
    for (const a of el.querySelectorAll("a[data-url]")) {
      a.addEventListener("click", e => { e.preventDefault(); Mochi.call("open_url", a.dataset.url); });
    }
    return el;
  },
};
