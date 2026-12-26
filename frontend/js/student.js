// student.js - timetable + deadlines (Focus → Student) and the Home "Next class" card.

const Student = {
  data: null,

  init() {
    Mochi.on("mod:student", d => { this.data = d; this.renderHome(); });
    Mochi.on("mod:notes", d => { this.notes = d; this.renderHome(); });
    // the Home card's "in 20 min" text refreshes with the Home clock tick
    Mochi.on("home_tick", () => this.renderHome());
  },

  render(panel, d) {
    this.data = d;
    if (!d || !d.enabled) {
      panel.replaceChildren(h("div.card.glass", {}, h("div.empty", {}, "Student mode is turned off. Turn it on in Settings → Modules.")));
      return;
    }
    const mod = (a, args) => Mochi.mod("student", a, args);

    // ---- timetable
    const subject = h("input.field.grow", { placeholder: "Subject", maxlength: 80 });
    const room = h("input.field", { placeholder: "Room", maxlength: 40, style: { width: "90px" } });
    const day = h("select.field", {}, DAY_NAMES.map((n, i) => h("option", { value: i }, n)));
    day.value = String((new Date().getDay() + 6) % 7);
    const start = h("input.field", { type: "time", value: "09:00" });
    const end = h("input.field", { type: "time", value: "10:00" });
    const byDay = DAY_NAMES.map((n, i) => ({ n, i, classes: d.classes.filter(c => c.day === i) })).filter(x => x.classes.length);
    const timetable = h("div.card.glass", {},
      h("h3", { icon: "calendar-days" }, "Weekly timetable"),
      h("div.row-inline", {}, subject, room),
      h("div.row-inline", {}, day, start, "–", end,
        h("button.btn.primary", { icon: "plus", onclick: () => mod("add_class", { subject: subject.value, room: room.value,
          day: Number(day.value), start: start.value, end: end.value }).then(r => { if (r) subject.value = ""; }) }, "Add class")),
      byDay.length ? byDay.map(g => h("div.day-group", {}, h("div.day-name", {}, g.n),
        h("div.list", {}, g.classes.map(c => h("div.item", {},
          h("div.main", {}, h("div.title", {}, c.subject), h("div.sub", {}, `${c.start}–${c.end}${c.room ? " · room " + c.room : ""}`)),
          h("button.btn-icon", { icon: "trash-2", title: "Delete", onclick: () => mod("delete_class", { id: c.id }) }))))))
        : UI.empty("Add your classes and I'll remind you 10 minutes before each one 📚"));

    // ---- deadlines
    const title = h("input.field.grow", { placeholder: "Assignment / viva", maxlength: 80 });
    const dsub = h("input.field", { placeholder: "Subject", maxlength: 60, style: { width: "110px" } });
    const kind = h("select.field", {}, ["assignment", "viva", "exam", "quiz", "other"].map(k => h("option", { value: k }, k)));
    const due = h("input.field", { type: "datetime-local" });
    const tomorrow = new Date(Date.now() + 86400000);
    tomorrow.setHours(23, 59, 0, 0);
    due.value = new Date(tomorrow - tomorrow.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const prio = h("select.field", {}, h("option", { value: 1 }, "🔴 High"), h("option", { value: 2, selected: true }, "🟡 Normal"), h("option", { value: 3 }, "🟢 Low"));
    const deadlines = h("div.card.glass", {},
      h("h3", { icon: "list-todo" }, "Deadlines"),
      h("div.row-inline", {}, title, dsub),
      h("div.row-inline", {}, kind, due, prio,
        h("button.btn.primary", { icon: "plus", onclick: () => {
          if (!due.value) return UI.snack("Pick a due date");
          mod("add_deadline", { title: title.value, subject: dsub.value, kind: kind.value,
            due: new Date(due.value).getTime(), priority: Number(prio.value) }).then(r => { if (r) title.value = ""; });
        } }, "Add")),
      h("div.list", {}, d.deadlines.length ? d.deadlines.map(x => h(`div.item.urg-${x.done ? "later" : x.urgency}${x.done ? ".done" : ""}`, {},
        h("input", { type: "checkbox", checked: x.done, title: "Done", onchange: e => mod("set_done", { id: x.id, done: e.target.checked }) }),
        h("div.main", {}, h("div.title", {}, `${x.priority === 1 ? "❗ " : ""}${x.title}`),
          h("div.sub", {}, [x.kind, x.subject, new Date(x.due).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })].filter(Boolean).join(" · "))),
        h("div.countdown-chip", { dataset: { due: x.due } }, ""),
        h("button.btn-icon", { icon: "trash-2", title: "Delete", onclick: () => mod("delete_deadline", { id: x.id }) })))
        : UI.empty("No deadlines — enjoy it while it lasts 🌸")),
      h("div.muted-note", {}, "Reminders 1 day and 2 hours before each one."));

    panel.replaceChildren(h("div.grid2", {}, timetable, deadlines));
    this.tick();
  },

  tick() {
    for (const el of document.querySelectorAll(".countdown-chip[data-due]")) {
      el.textContent = UI.relative(Number(el.dataset.due));
    }
  },

  // ---- Home: "Next: Physics in 20 min" + the 3 most urgent deadlines
  renderHome() {
    const box = $("#home-student");
    if (!box) return;
    const d = this.data && this.data.enabled ? this.data : { next_class: null, deadlines: [], enabled: false };
    const todos = this.notes && this.notes.enabled ? this.notes.todos.filter(t => !t.done).slice(0, 3) : [];
    if (!d.enabled && !todos.length) { box.hidden = true; return; }
    box.hidden = false;
    const nc = d.next_class;
    let classLine = "No classes coming up 🌿";
    if (nc) {
      classLine = nc.ongoing ? `Now: ${nc.subject}${nc.room ? " · " + nc.room : ""} (until ${new Date(nc.ends_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })})`
                             : `Next: ${nc.subject} ${UI.relative(nc.starts_at)}${nc.room ? " · " + nc.room : ""}`;
    }
    const open = d.deadlines.filter(x => !x.done).slice(0, 3);
    box.replaceChildren(...[
      h("div.card-title", { icon: "graduation-cap" }, "Today"),
      d.enabled ? h("div.next-class", {}, classLine) : null,
      h("div.list.compact", {}, open.length ? open.map(x => h(`div.item.urg-${x.urgency}`, {},
        h("div.main", {}, h("div.title", {}, x.title), h("div.sub", {}, x.subject || x.kind)),
        h("div.sub", {}, UI.relative(x.due)))) : (d.enabled ? h("div.sub.muted", {}, "No deadlines 🎉") : null)),
      todos.length ? h("div.list.compact", {}, todos.map(t => h("div.item", {},
        h("input", { type: "checkbox", onchange: () => Mochi.mod("notes", "set_todo_done", { id: t.id, done: true }) }),
        h("div.main", {}, h("div.title", {}, t.text)), t.due ? h("div.sub", {}, UI.relative(t.due)) : null))) : null,
    ].filter(Boolean));   // replaceChildren would print "null" for empty slots
  },
};
