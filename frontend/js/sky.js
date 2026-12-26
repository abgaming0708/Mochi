// sky.js - today's arc over the Home page: where the sun (or moon) is now, with the prayers on its way.
//
// By day the arc runs from sunrise to sunset, by night from sunset to sunrise, so the light really
// passes each prayer at the right minute. Redrawn once a minute; world.js paints the sun itself.

const Sky = {
  init() { addEventListener("resize", () => this.args && this.paint(...this.args)); },

  // The half of the day we're in: {from, to, stops: [{name, time, at}]}. No prayer times: 6:00 to 18:00.
  half(now, today) {
    const DAY = 86400000, get = name => today.find(p => p.name === name);
    const at = (name, hour) => +(get(name) ? get(name).at : new Date(now.getFullYear(), now.getMonth(), now.getDate(), hour));
    const up = at("Sunrise", 6), down = at("Maghrib", 18), t = +now;
    const pick = list => list.filter(([name]) => get(name)).map(([name, shift]) => ({ name, time: get(name).time, at: +get(name).at + shift * DAY }));
    if (t >= up && t < down) return { from: up, to: down, stops: pick([["Sunrise", 0], ["Dhuhr", 0], ["Asr", 0], ["Maghrib", 0]]) };
    const late = t >= down ? 0 : -1;                    // after midnight the night began yesterday
    return { from: down + late * DAY, to: up + (late + 1) * DAY, stops: pick([["Maghrib", late], ["Isha", late], ["Fajr", late + 1], ["Sunrise", late + 1]]) };
  },

  paint(now, today, next) {
    this.args = [now, today, next];
    const get = name => today.find(p => p.name === name);
    World.setDay(get("Sunrise") && get("Maghrib") ? { sunrise: get("Sunrise").at, maghrib: get("Maghrib").at } : null, now);
    const d = this.half(now, today), T = t => (t - d.from) / (d.to - d.from), t = T(+now);
    const line = (a, b) => {
      const pts = [];
      for (let i = 0; i <= 60; i++) pts.push(World.path(a + (b - a) * i / 60).map(v => v.toFixed(1)).join(" "));
      return "M" + pts.join("L");
    };
    const arc = $("#arc");
    arc.setAttribute("viewBox", `0 0 ${innerWidth} ${innerHeight}`);
    arc.innerHTML = `<path class="way" d="${line(-0.04, 1.04)}"/><path class="gone" d="${line(-0.04, Math.min(1.04, t))}"/>`;
    $("#stops").replaceChildren(...d.stops.map(p => {
      const [x, y] = World.path(T(p.at)), cls = next && p.at === +next.at ? ".next" : p.at < now ? ".past" : "";
      return h("div.stop" + cls, { style: { left: `${x}px`, top: `${y}px` } }, h("i"), h("span", {}, p.name, h("b", {}, Home.to12h(p.time))));
    }));
  },
};
