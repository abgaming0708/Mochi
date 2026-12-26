// ask.js - quick-ask mode of the popup (Ctrl+Alt+A): one question, a streamed answer, done.
// Uses a single persistent "Quick ask" chat so the AI remembers a little context.

const Ask = {
  chatId: null,
  answer: null,
  confirm: null,

  init() {
    Mochi.on("mod:ai", d => { this.gemini = !!(d && d.gemini && d.gemini.enabled); });
    this.view = $("#ask-view");
    Mochi.on("ai:stream", s => { if (s.chat_id === this.chatId) { this.answer = { ...this.answer, ...s }; this.paint(); } });
    Mochi.on("ai:done", d => { if (d.chat_id === this.chatId && this.answer) { this.answer.done = true; this.paint(); } });
    Mochi.on("ai:confirm", c => { this.confirm = c.resolved ? null : c; this.paint(); });
  },

  async onOpen(mode) {
    if (mode !== "ask") return;
    if (this.chatId === null) {
      const r = await Mochi.mod("ai", "quick_chat");
      if (r) this.chatId = r.id;
    }
    this.paint();
  },

  // The popup calls this on Enter (via results()).
  results(q) {
    Popup.hint.textContent = "Enter to ask · Esc to close · answers come from " + (this.gemini ? "Gemini" : "your local Ollama");
    return q ? [{ icon: "sparkles", title: `Ask: ${q}`, run: () => this.ask(q) }] : [];
  },

  async ask(q) {
    this.answer = { text: "", chips: [], question: q };
    Popup.input.value = "";
    this.paint();
    const r = await Mochi.mod("ai", "send", { chat_id: this.chatId, text: q });
    if (!r) { this.answer = { text: "😿 I couldn't ask the AI right now — is the AI ready in the AI tab?", chips: [], question: q, done: true }; this.paint(); }
  },

  paint() {
    if (!this.view) return;
    const items = [];
    if (!this.answer) {
      items.push(h("div.ai-hello", {}, h("div.mascot-slot", { dataset: { size: "70" } }), h("b", {}, "Ask me anything ✨"),
        h("div.muted", {}, "“Pause the music” · “Set a 10 min timer” · “What's my next class?”")));
    } else {
      items.push(h("div.msg.user", {}, h("div.msg-body", {}, this.answer.question)));
      const body = h("div.msg-body");
      if (this.answer.text) Md.into(body, this.answer.text); else body.append(h("span.typing", {}, h("i"), h("i"), h("i")));
      const msg = h("div.msg.assistant", {}, body);
      if (this.answer.chips && this.answer.chips.length) msg.append(h("div.chips", {}, this.answer.chips.map(c => h("span.chip.action", {}, c))));
      items.push(msg);
    }
    if (this.confirm && this.confirm.chat_id === this.chatId) {
      const c = this.confirm;
      items.push(h("div.confirm-card", {}, h("b", {}, "🛡 "), c.question, h("div.row-inline", { style: { marginTop: "8px" } },
        h("button.btn.primary", { onclick: () => Mochi.mod("ai", "confirm", { id: c.id, approved: true }) }, "Yes"),
        h("button.btn.ghost", { onclick: () => Mochi.mod("ai", "confirm", { id: c.id, approved: false }) }, "No"))));
    }
    this.view.replaceChildren(...items);
    if (typeof Mascot !== "undefined") Mascot.mountAll(this.view);
    this.view.scrollTop = this.view.scrollHeight;
  },
};

document.addEventListener("DOMContentLoaded", () => Ask.init());
