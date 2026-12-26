// calc.js - the launcher's calculator and unit converter.
//
// The calculator is a tiny recursive-descent parser. It NEVER uses eval(), so
// typing something like "alert(1)" can't run code - it just isn't maths.
//   grammar:  expr := term (('+'|'-') term)*
//             term := factor (('*'|'/'|'%') factor)*
//             factor := unary ('^' factor)?          (right-associative power)
//             unary := ('-'|'+') unary | call
//             call := name '(' expr ')' | name | number | '(' expr ')'

const Calc = {
  FUNCS: { sqrt: Math.sqrt, abs: Math.abs, sin: Math.sin, cos: Math.cos, tan: Math.tan, log: Math.log10,
           ln: Math.log, round: Math.round, floor: Math.floor, ceil: Math.ceil },
  CONSTS: { pi: Math.PI, e: Math.E },

  evaluate(input) {
    const src = input.replace(/×/g, "*").replace(/÷/g, "/").replace(/\s+/g, "").toLowerCase();
    if (!src || !/^[0-9a-z.+\-*/%^()]+$/.test(src) || !/[0-9]/.test(src) || !/[+\-*/%^(]/.test(src)) return null;
    let i = 0;
    const peek = () => src[i];
    const expect = c => { if (src[i] !== c) throw new Error("syntax"); i++; };
    const number = () => {
      const m = /^(\d+\.?\d*|\.\d+)/.exec(src.slice(i));
      if (!m) throw new Error("syntax");
      i += m[0].length;
      return parseFloat(m[0]);
    };
    const name = () => { const m = /^[a-z]+/.exec(src.slice(i)); if (!m) return null; i += m[0].length; return m[0]; };
    const primary = () => {
      if (peek() === "(") { i++; const v = expr(); expect(")"); return v; }
      const n = name();
      if (n !== null) {
        if (n in this.CONSTS) return this.CONSTS[n];
        if (n in this.FUNCS && peek() === "(") { i++; const v = expr(); expect(")"); return this.FUNCS[n](v); }
        throw new Error("unknown");
      }
      return number();
    };
    const unary = () => (peek() === "-" ? (i++, -unary()) : peek() === "+" ? (i++, unary()) : primary());
    const factor = () => { const b = unary(); if (peek() === "^") { i++; return Math.pow(b, factor()); } return b; };
    const term = () => {
      let v = factor();
      while ("*/%".includes(peek()) && peek()) {
        const op = src[i++], r = factor();
        v = op === "*" ? v * r : op === "/" ? v / r : v % r;
      }
      return v;
    };
    const expr = () => {
      let v = term();
      while (peek() === "+" || peek() === "-") { const op = src[i++]; v = op === "+" ? v + term() : v - term(); }
      return v;
    };
    try {
      const v = expr();
      if (i !== src.length || !Number.isFinite(v)) return null;
      return v;
    } catch (_) {
      return null;
    }
  },

  // ---------------------------------------------------------------- units
  // factor = how many base units one of these is
  UNITS: {
    length: { base: "m", m: 1, meter: 1, meters: 1, km: 1000, cm: 0.01, mm: 0.001, mi: 1609.344, mile: 1609.344,
              miles: 1609.344, ft: 0.3048, feet: 0.3048, foot: 0.3048, in: 0.0254, inch: 0.0254, inches: 0.0254, yd: 0.9144 },
    mass: { base: "kg", kg: 1, g: 0.001, mg: 1e-6, lb: 0.45359237, lbs: 0.45359237, pound: 0.45359237, pounds: 0.45359237,
            oz: 0.028349523125, t: 1000, tonne: 1000 },
    volume: { base: "l", l: 1, liter: 1, litre: 1, liters: 1, ml: 0.001, gal: 3.785411784, gallon: 3.785411784,
              cup: 0.2365882365, cups: 0.2365882365, floz: 0.0295735295625 },
    data: { base: "b", b: 1, kb: 1024, mb: 1024 ** 2, gb: 1024 ** 3, tb: 1024 ** 4 },
    time: { base: "s", s: 1, sec: 1, min: 60, mins: 60, h: 3600, hr: 3600, hours: 3600, day: 86400, days: 86400, week: 604800 },
    speed: { base: "ms", "m/s": 1, ms: 1, kmh: 1 / 3.6, "km/h": 1 / 3.6, kph: 1 / 3.6, mph: 0.44704, knot: 0.514444 },
  },
  TEMPS: { c: "C", celsius: "C", f: "F", fahrenheit: "F", k: "K", kelvin: "K" },

  convert(input) {
    const m = /^\s*(-?\d+(?:\.\d+)?)\s*([a-z/°]+)\s+(?:to|in|as)\s+([a-z/°]+)\s*$/i.exec(input);
    if (!m) return null;
    const value = parseFloat(m[1]);
    const from = m[2].toLowerCase().replace("°", ""), to = m[3].toLowerCase().replace("°", "");
    if (this.TEMPS[from] && this.TEMPS[to]) {
      const toC = { C: v => v, F: v => (v - 32) * 5 / 9, K: v => v - 273.15 }[this.TEMPS[from]](value);
      const out = { C: c => c, F: c => c * 9 / 5 + 32, K: c => c + 273.15 }[this.TEMPS[to]](toC);
      return { value: out, text: `${this.fmt(value)} °${this.TEMPS[from]} = ${this.fmt(out)} °${this.TEMPS[to]}` };
    }
    for (const table of Object.values(this.UNITS)) {
      if (from in table && to in table && from !== "base" && to !== "base") {
        const out = value * table[from] / table[to];
        return { value: out, text: `${this.fmt(value)} ${m[2]} = ${this.fmt(out)} ${m[3]}` };
      }
    }
    return null;
  },

  fmt(n) {
    if (Math.abs(n) >= 1e12 || (Math.abs(n) < 1e-6 && n !== 0)) return n.toExponential(4);
    return Number(n.toPrecision(10)).toLocaleString(undefined, { maximumFractionDigits: 6 });
  },
};

if (typeof module !== "undefined") module.exports = Calc;   // lets a quick Node test import it
