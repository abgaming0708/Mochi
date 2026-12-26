// ai.js - the AI tab: Chat (Ollama, streaming, tool chips, confirmations) · Notes · To-do.

const AI = {
  page: "home",
  sub: "chat",
  data: null,
  notes: null,
  chatId: null,
  messages: [],
  streaming: null,     // {chat_id, text, chips} while an answer is arriving
  confirm: null,

  init() {
    const root = $("#page-ai");
    root.classList.add("feature-page");
    this.tabs = UI.tabs(root, [
      { name: "chat", label: "Chat", icon: "message-circle" },
      { name: "notes", label: "Notes", note: "Write it down, let it go", icon: "notebook-pen" },
      { name: "todo", label: "To-do", note: "One thing at a time", icon: "list-checks" },
    ], name => { this.sub = name; this.render(); });
    Mochi.on("mod:ai", d => { this.data = d; if (!this.chatUI) this.render(); else this.renderSide(); });
    Mochi.on("mod:notes", d => { this.notes = d; if (this.sub !== "chat") this.render(); });
    Mochi.on("ai:stream", s => { if (s.chat_id === this.chatId) { this.streaming = s; this.paintMessages(); } });
    Mochi.on("ai:done", async d => { if (d.chat_id === this.chatId) { this.streaming = null; await this.loadChat(d.chat_id); } });
    Mochi.on("ai:confirm", c => { this.confirm = c.resolved ? null : c; this.paintMessages(); });
    Mochi.on("ai:pull", p => { if (this.data) { this.data.pull = p; this.renderSide(); } });
    Mochi.on("page", p => { this.page = p; if (p === "ai") { this.render(); this.data && this.data.enabled && Mochi.mod("ai", "status"); } });
  },

  off(panel, title) {
    panel.replaceChildren(h("div.card.glass", {}, h("div.empty", {}, `${title} is turned off. Turn it on in Settings → Modules.`)));
  },

  render() {
    if (this.page !== "ai") return;
    const p = this.tabs.panels;
    if (this.sub === "chat") this.renderChat(p.chat);
    if (this.sub === "notes") this.renderNotes(p.notes);
    if (this.sub === "todo") this.renderTodos(p.todo);
  },

  // =============================================================== chat
  renderChat(panel) {
    const d = this.data;
    if (!d || !d.enabled) { this.chatUI = null; return this.off(panel, "AI assistant"); }
    if (!this.chatUI) {
      this.side = h("div.ai-side");
      this.list = h("div.ai-messages");
      this.input = h("textarea.field.ai-input", { rows: 1, placeholder: "Ask Mochi… (e.g. “set a 25 min timer” or “what's my next class?”)",
        onkeydown: e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); this.send(); } },
        oninput: e => { e.target.style.height = "auto"; e.target.style.height = Math.min(140, e.target.scrollHeight) + "px"; } });
      this.sendBtn = h("button.btn.primary", { icon: "send", onclick: () => this.send() }, "Send");
      this.chatUI = h("div.ai-layout", {}, this.side,
        h("div.card.glass.ai-main", {}, this.list, h("div.ai-compose", {}, this.input, this.sendBtn)));
    }
    if (!panel.contains(this.chatUI)) panel.replaceChildren(this.chatUI);
    this.renderSide();
    this.paintMessages();
  },

  renderSide() {
    if (!this.side || !this.data) return;
    const d = this.data, st = d.status || {};
    const mod = (a, args) => Mochi.mod("ai", a, args);
    let statusBox;
    if (!st.running) {
      statusBox = h("div.ai-setup", {},
        h("b", {}, st.installed ? "Ollama is installed but not running" : "Set up your local AI (free, private)"),
        st.installed
          ? h("div", {}, h("p.muted", {}, "Start it and Mochi will connect automatically."),
              h("button.btn.primary", { icon: "play", onclick: () => mod("start_ollama") }, "Start Ollama"))
          : h("ol.setup-steps", {},
              h("li", {}, "Install Ollama from ollama.com (or run ", h("code", {}, "winget install Ollama.Ollama"), " in a terminal)."),
              h("li", {}, "Open it once — it runs quietly in the tray."),
              h("li", {}, "Come back here and pick a recommended model below.")),
        h("button.btn.ghost", { icon: "refresh-cw", onclick: () => mod("status") }, "Check again"));
    } else if (!st.models.length) {
      statusBox = h("div.ai-setup", {}, h("b", {}, "Ollama is running — now get a model"), h("p.muted", {}, "Pick one below to download it."));
    } else {
      const sel = h("select.field", { onchange: e => mod("set_model", { name: e.target.value }) },
        st.models.map(m => h("option", { value: m.name, selected: m.name === d.model }, `${m.name}${m.params ? " · " + m.params : ""}${m.tools ? "" : " (no tools)"}`)));
      statusBox = h("div", {}, h("div.ai-online", {}, h("span.dot.on"), "Local AI ready · offline"), sel);
    }
    const g = d.gemini || {};
    if (g.enabled) {
      statusBox = h("div", {}, h("div.ai-online", {}, h("span.dot.on"), "Gemini is on · uses the internet"),
        h("div.muted-note", {}, st.running && st.models.length ? "If Gemini can't answer, the AI on this PC does." : "If Gemini can't answer, only everyday commands work: the AI on this PC isn't ready."));
    }
    const pull = d.pull;
    const recs = h("details.ai-recs", { open: !(st.models && st.models.length) },
      h("summary", {}, "Recommended models for your 6 GB GPU"),
      d.recommended.map(r => h("div.rec", {}, h("div", {}, h("b", {}, r.name), h("small.muted", {}, ` ${r.size}`), h("div.muted-note", {}, r.why)),
        st.running ? h("button.btn", { icon: "download", disabled: !!(pull && !pull.done),
          onclick: () => mod("pull", { name: r.name }) }, "Get") : null)),
      pull ? h("div.muted-note", {}, `${pull.name}: ${pull.status}${pull.total ? ` · ${Math.round(100 * pull.completed / pull.total)}%` : ""}`) : null);
    const chats = h("div.chat-list", {},
      h("button.btn.primary.new-chat", { icon: "square-pen", onclick: () => { this.chatId = null; this.messages = []; this.paintMessages(); this.input && this.input.focus(); } }, "New chat"),
      d.chats.map(c => h("div.chat-row" + (c.id === this.chatId ? ".on" : ""), { onclick: () => this.loadChat(c.id) },
        h("span", {}, c.title), h("button.btn-icon", { icon: "trash-2", title: "Delete chat", onclick: async e => {
          e.stopPropagation();
          if (await UI.confirm(`Delete the chat “${c.title}”?`)) { await mod("delete_chat", { id: c.id }); if (this.chatId === c.id) { this.chatId = null; this.messages = []; this.paintMessages(); } }
        } }))));
    this.side.replaceChildren(h("div.card.glass", {}, statusBox, recs), h("div.card.glass.grow", {}, chats));
    if (this.sendBtn) this.sendBtn.disabled = !!d.busy;
  },

  async loadChat(id) {
    const r = await Mochi.mod("ai", "get_chat", { id });
    if (!r) return;
    this.chatId = id;
    this.messages = r.messages;
    this.renderSide();
    this.paintMessages();
  },

  async send() {
    const text = this.input.value.trim();
    if (!text) return;
    this.input.value = "";
    this.input.style.height = "auto";
    this.messages = [...this.messages, { role: "user", content: text, chips: [] }];
    this.streaming = { text: "", chips: [] };
    this.paintMessages();
    const r = await Mochi.mod("ai", "send", { chat_id: this.chatId, text });
    if (!r) { this.streaming = null; this.paintMessages(); return; }
    this.chatId = r.chat_id;
    this.streaming.chat_id = r.chat_id;
  },

  paintMessages() {
    if (!this.list) return;
    const bubble = (m, live) => {
      const el = h(`div.msg.${m.role}${live ? ".live" : ""}`);
      const body = h("div.msg-body");
      if (m.role === "assistant") Md.into(body, m.content || (live ? "" : "…")); else body.textContent = m.content;
      if (live && !m.content) body.replaceChildren(h("span.typing", {}, h("i"), h("i"), h("i")));
      el.append(body);
      if (m.chips && m.chips.length) el.append(h("div.chips", {}, m.chips.map(c => h("span.chip.action", {}, c))));
      return el;
    };
    const items = this.messages.map(m => bubble(m));
    if (this.streaming) items.push(bubble({ role: "assistant", content: this.streaming.text, chips: this.streaming.chips }, true));
    if (this.confirm && this.confirm.chat_id === this.chatId) {
      const c = this.confirm;
      items.push(h("div.confirm-card", {}, h("b", {}, "🛡 Mochi wants to: "), c.question,
        h("div.row-inline", { style: { marginTop: "8px" } },
          h("button.btn.primary", { icon: "check", onclick: () => Mochi.mod("ai", "confirm", { id: c.id, approved: true }) }, "Yes, do it"),
          h("button.btn.ghost", { onclick: () => Mochi.mod("ai", "confirm", { id: c.id, approved: false }) }, "No"))));
    }
    if (!items.length) {
      items.push(h("div.ai-hello", {}, h("i.perch", { dataset: { perch: "0.5", size: "116" } }),
        h("b", {}, "Hi! I'm Mochi's brain 🍡"),
        h("div.muted", {}, this.data && this.data.gemini && this.data.gemini.enabled
          ? "Gemini helps me, so what you type can go to Google. Try:" : "I run on your computer, so everything stays private. Try:"),
        h("div.tips", {}, ["Set a 25 min timer", "Pause the music", "What's my next class?", "Add a to-do: finish lab report by Friday 5pm", "How's my PC doing?"]
          .map(t => h("code", { onclick: () => { this.input.value = t; this.input.focus(); } }, t)))));
    }
    this.list.replaceChildren(...items);
    if (typeof Mascot !== "undefined") Mascot.mountAll(this.list);
    this.list.scrollTop = this.list.scrollHeight;
  },

  // ============================================================== notes
  renderNotes(panel) {
    const d = this.notes;
    if (!d || !d.enabled) return this.off(panel, "Notes & to-dos");
    const mod = (a, args) => Mochi.mod("notes", a, args);
    const current = d.notes.find(n => n.id === this.noteId) || null;
    const title = h("input.field", { placeholder: "Title", value: current ? current.title : "", maxlength: 120 });
    const body = h("textarea.field.note-body", { placeholder: "Write in markdown… **bold**, - lists, `code`" }, current ? current.body : "");
    const preview = h("div.md.note-preview");
    const showPreview = () => Md.into(preview, body.value);
    body.addEventListener("input", showPreview);
    showPreview();
    const save = async () => {
      if (current) await mod("update_note", { id: current.id, title: title.value, body: body.value });
      else { const r = await mod("add_note", { title: title.value, body: body.value }); if (r) this.noteId = r.id; }
      UI.snack("Saved 📝");
    };
    panel.replaceChildren(h("div.notes-layout", {},
      h("div.card.glass.notes-list", {},
        h("button.btn.primary", { icon: "plus", onclick: () => { this.noteId = null; this.renderNotes(panel); } }, "New note"),
        h("div.list", {}, d.notes.map(n => h("div.item" + (n.id === this.noteId ? ".sel" : ""), { onclick: () => { this.noteId = n.id; this.renderNotes(panel); } },
          h("div.main", {}, h("div.title", {}, `${n.pinned ? "📌 " : ""}${n.title || "Untitled"}`), h("div.sub", {}, UI.relative(n.updated))))))),
      h("div.card.glass.note-editor", {}, title, h("div.note-split", {}, body, preview),
        h("div.row-inline", {}, h("button.btn.primary", { icon: "check", onclick: save }, "Save"),
          current ? h("button.btn", { icon: current.pinned ? "pin-off" : "pin", onclick: () => mod("pin_note", { id: current.id, pinned: !current.pinned }) }, current.pinned ? "Unpin" : "Pin") : null,
          current ? h("button.btn.danger", { icon: "trash-2", onclick: async () => { if (await UI.confirm("Delete this note?")) { await mod("delete_note", { id: current.id }); this.noteId = null; } } }, "Delete") : null))));
  },

  // ============================================================== to-dos
  renderTodos(panel) {
    const d = this.notes;
    if (!d || !d.enabled) return this.off(panel, "Notes & to-dos");
    const mod = (a, args) => Mochi.mod("notes", a, args);
    const text = h("input.field.grow", { placeholder: "Add a to-do…", maxlength: 300, onkeydown: e => e.key === "Enter" && add() });
    const due = h("input.field", { type: "datetime-local" });
    const add = async () => {
      if (!text.value.trim()) return;
      const r = await mod("add_todo", { text: text.value, due: due.value ? new Date(due.value).getTime() : null });
      if (r) { text.value = ""; due.value = ""; }
    };
    panel.replaceChildren(h("div.card.glass", {},
      h("div.row-inline", {}, text, due, h("button.btn.primary", { icon: "plus", onclick: add }, "Add")),
      h("div.list", {}, d.todos.length ? d.todos.map(t => h("div.item" + (t.done ? ".done" : "") + (t.due && !t.done && t.due < Date.now() ? ".urg-overdue" : ""), {},
        h("input", { type: "checkbox", checked: t.done, onchange: e => mod("set_todo_done", { id: t.id, done: e.target.checked }) }),
        h("div.main", {}, h("div.title", {}, t.text), t.due ? h("div.sub", {}, `${new Date(t.due).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} · ${UI.relative(t.due)}`) : null),
        h("button.btn-icon", { icon: "trash-2", onclick: () => mod("delete_todo", { id: t.id }) }))) : UI.empty("Nothing to do — enjoy your day ✨"))));
  },
};
