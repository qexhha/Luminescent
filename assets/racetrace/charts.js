"use strict";
/* Courbes et cartes de RaceTrace : canvas 2D, sans bibliothèque. */
const CSSV = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const COL = { you: "#a578f0", ref: "#1fa893", loss: "#e06a3a", gain: "#3b8fe8", mid: "#5a5770", line: "#242334", line2: "#35334a", ink: "#eceaf5", ink2: "#b9b4d0", mute: "#928dac", card: "#100f19", road: "#1b1a28", edge: "#4b4864" };
const MONO = '500 11px "JetBrains Mono","Cascadia Mono",Consolas,monospace', DISP = '600 12px "Space Grotesk","Bahnschrift","Segoe UI",sans-serif';

function h(tag, at, ...kids) {
  const e = document.createElement(tag);
  for (const k in at || {}) {
    const v = at[k];
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v;
    else if (k in e && typeof v !== "string") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat(9)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
const nf = (x, d = 0) => x == null || !isFinite(x) ? "—" : x.toFixed(d).replace(".", ",").replace(/^-/, "−");
const sf = (x, d = 2) => { if (x == null || !isFinite(x)) return "—"; const t = Math.abs(x).toFixed(d); return (+t === 0 ? "±" : x > 0 ? "+" : "−") + t.replace(".", ","); };
function lt(t, d = 3) { if (t == null || !isFinite(t)) return "—"; const m = Math.floor(t / 60 + 1e-9); return m + ":" + (t - 60 * m).toFixed(d).padStart(d ? 3 + d : 2, "0"); }

function fitCanvas(c, w, hgt) {
  const r = window.devicePixelRatio || 1;
  if (c.width !== Math.round(w * r) || c.height !== Math.round(hgt * r)) { c.width = Math.round(w * r); c.height = Math.round(hgt * r); }
  c.style.height = hgt + "px";
  const g = c.getContext("2d"); g.setTransform(r, 0, 0, r, 0, 0); g.clearRect(0, 0, w, hgt); return g;
}
function niceTicks(lo, hi, n) {
  const sp = (hi - lo) || 1, e = Math.pow(10, Math.floor(Math.log10(sp / n))), f = sp / n / e, st = (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * e, out = [];
  for (let v = Math.ceil(lo / st) * st; v <= hi + st * 1e-6; v += st) out.push(Math.abs(v) < st * 1e-6 ? 0 : v);
  return out;
}

/* ---------- pile de courbes synchronisées ----------
   rows : [{key,label,unit,h,dec,a,b,zero,lo,hi,area,step,fmt}] ; a = ton tour, b = référence */
class Stack {
  constructor(host, o) {
    this.o = o; this.host = host; this.s0 = 0; this.s1 = o.L; this.cur = null;
    this.el = h("div", { class: "stack", tabindex: "0", role: "img", "aria-label": "Courbes du tour. Glisse pour zoomer, double clic pour tout revoir, flèches pour avancer." });
    this.rows = o.rows.map(r => {
      const va = h("span", { class: "v num" }, h("i", { style: "background:" + (r.ca || COL.you) }), h("span")), vb = r.b ? h("span", { class: "v num" }, h("i", { style: "background:" + COL.ref }), h("span")) : null;
      const c = h("canvas"); const el = h("div", { class: "crow" }, h("div", { class: "ch" }, h("b", null, r.label), va, vb), h("div", null, c));
      this.el.append(el); return { ...r, c, el, va: va.lastChild, vb: vb && vb.lastChild };
    });
    this.over = h("canvas", { class: "over" }); this.el.append(this.over); host.append(this.el);
    if (o.anim && FX.on) { this.el.classList.add("wipe"); this.rows.forEach((r, i) => r.c.style.setProperty("--i", i)); this.el.append(h("div", { class: "scan" }, h("i"))); setTimeout(() => this.el.classList.remove("wipe"), 1700); }
    this.ro = new ResizeObserver(() => this.draw()); this.ro.observe(this.el);
    const at = e => { const r = this.over.getBoundingClientRect(); return this.s0 + (this.s1 - this.s0) * Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)); };
    let drag = null;
    this.el.addEventListener("pointerdown", e => { if (e.button) return; const r = this.over.getBoundingClientRect(); if (e.clientX < r.left) return; drag = { s: at(e), x: e.clientX }; if (e.pointerType === "mouse") this.el.setPointerCapture(e.pointerId); });
    this.el.addEventListener("pointermove", e => { const s = at(e); this.sel = drag && Math.abs(e.clientX - drag.x) > 6 && e.pointerType === "mouse" ? [Math.min(s, drag.s), Math.max(s, drag.s)] : null; this.setCursor(s, true); });
    const up = e => { if (this.sel && this.sel[1] - this.sel[0] > 12) this.setRange(this.sel[0], this.sel[1], true, 420); drag = null; this.sel = null; this.drawOver(); };
    this.el.addEventListener("pointerup", up); this.el.addEventListener("pointercancel", () => { drag = null; this.sel = null; });
    this.el.addEventListener("pointerleave", () => { if (!drag && this.o.leave) this.o.leave(); });
    this.el.addEventListener("dblclick", () => this.setRange(0, this.o.L, true, 420));
    this.el.addEventListener("wheel", e => { if (!e.ctrlKey && !e.shiftKey) return; e.preventDefault(); const s = at(e), d = (e.deltaY || e.deltaX);
      if (e.shiftKey) { const w = this.s1 - this.s0, m = Math.sign(d) * w * .15; this.setRange(Math.max(0, Math.min(this.o.L - w, this.s0 + m)), Math.max(w, Math.min(this.o.L, this.s1 + m)), true); return; }
      const k = d > 0 ? 1.25 : .8; this.setRange(Math.max(0, s - (s - this.s0) * k), Math.min(this.o.L, s + (this.s1 - s) * k), true); }, { passive: false });
    this.el.addEventListener("keydown", e => { const w = this.s1 - this.s0, st = e.shiftKey ? w / 20 : w / 250; if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); this.setCursor(Math.min(this.s1, Math.max(this.s0, (this.cur ?? this.s0) + (e.key === "ArrowRight" ? st : -st))), true); } else if (e.key === "Escape") this.setRange(0, this.o.L, true); });
  }
  setRange(a, b, tell, ms = 0) {
    if (b - a < 15) return; if (this.tw) this.tw.stop(); const x = this.s0, y = this.s1; this.to = [a, b];
    this.tw = tween(ms, k => { this.s0 = lerp(x, a, k); this.s1 = lerp(y, b, k); this.draw(); }, () => { this.s0 = a; this.s1 = b; }, easeIO); if (tell && this.o.range) this.o.range(a, b);
  }
  setCursor(s, tell) { this.cur = s; this.drawOver(); this.readout(); if (tell && this.o.cursor) this.o.cursor(s); }
  val(a, s) { if (!a || s == null) return null; const q = s / this.o.ds, i = Math.floor(q); if (i < 0 || i >= a.length) return a[Math.min(a.length - 1, Math.max(0, i))]; const x = a[i], y = a[Math.min(a.length - 1, i + 1)]; return x == null || y == null ? x : x + (y - x) * (q - i); }
  readout() {
    for (const r of this.rows) {
      const f = r.fmt || (v => nf(v, r.dec || 0) + (r.unit ? " " + r.unit : "")), st = r.step ? s => { const i = Math.min(r.a.length - 1, Math.max(0, Math.round(s / this.o.ds))); return i; } : null;
      r.va.textContent = this.cur == null ? (this.o.names || ["toi", "réf."])[0] : f(r.step ? r.a[st(this.cur)] : this.val(r.a, this.cur));
      if (r.vb) r.vb.textContent = this.cur == null ? (this.o.names || ["toi", "réf."])[1] : f(r.step ? r.b[st(this.cur)] : this.val(r.b, this.cur));
    }
  }
  draw() {
    const W = this.over.parentNode.clientWidth - 112; if (W < 40) return; this.W = W; let top = 0;
    const i0 = Math.max(0, Math.floor(this.s0 / this.o.ds)), i1 = Math.ceil(this.s1 / this.o.ds);
    for (const r of this.rows) {
      const H = r.h || 92, g = fitCanvas(r.c, W, H), pt = r.first ? 20 : 6, pb = r.last ? 18 : 6; let lo = r.lo, hi = r.hi;
      if (lo == null || hi == null) { let a = Infinity, b = -Infinity; for (const arr of [r.a, r.b]) if (arr) for (let i = i0; i <= i1 && i < arr.length; i++) { const v = arr[i]; if (v != null) { if (v < a) a = v; if (v > b) b = v; } } if (!isFinite(a)) { a = 0; b = 1; } if (r.zero) { a = Math.min(a, 0); b = Math.max(b, 0); } const m = Math.max((b - a) * .06, r.minspan ? Math.max(0, (r.minspan - (b - a)) / 2) : 1e-6); lo = lo ?? a - m; hi = hi ?? b + m; }
      const X = s => (s - this.s0) / (this.s1 - this.s0) * W, Y = v => pt + (hi - v) / (hi - lo) * (H - pt - pb);
      r.X = X; r.Y = Y;
      // bandes de virages
      for (const c of this.o.corners || []) { const a = X(c.s0), b = X(c.s1); if (b < 0 || a > W) continue; g.fillStyle = "rgba(195,160,245,.05)"; g.fillRect(a, 0, Math.max(1, b - a), H); if (r.first) { g.fillStyle = COL.ink2; g.font = DISP; g.textAlign = "center"; const wd = g.measureText(c.label).width; if (b - a > 2 && (b - a > wd - 6 || this.s1 - this.s0 < this.o.L * .6 || wd < 30)) { const x = Math.min(W - wd / 2, Math.max(wd / 2, (a + b) / 2)); if (!(this._lx && x - wd / 2 < this._lx)) { g.fillText(c.label, x, 13); this._lx = x + wd / 2 + 5; } } } }
      this._lx = 0;
      for (const m of this.o.marks || []) { const x = X(m.s); if (x < 0 || x > W) continue; g.strokeStyle = "rgba(195,160,245,.45)"; g.lineWidth = 1; g.setLineDash([3, 4]); g.beginPath(); g.moveTo(x, r.first ? 18 : 0); g.lineTo(x, H); g.stroke(); g.setLineDash([]); if (r.last) { g.fillStyle = COL.mute; g.font = MONO; const wd = g.measureText(m.t).width + 8, right = x + wd < W && m === this.o.marks[this.o.marks.length - 1]; const a = right ? x : x - wd; if (a >= (this._mx || 0)) { g.textAlign = right ? "left" : "right"; g.fillText(m.t, x + (right ? 4 : -4), H - 5); this._mx = a + wd; } } }
      this._mx = 0;
      const ticks = [];
      // échelle
      g.font = MONO; g.textAlign = "right"; g.lineWidth = 1;
      for (const v of niceTicks(lo, hi, Math.max(2, Math.round(H / 42)))) { const y = Math.round(Y(v)) + .5; if (y < pt - 1 || y > H - pb + 1) continue; g.strokeStyle = v === 0 && r.zero ? COL.line2 : COL.line; g.beginPath(); g.moveTo(0, y); g.lineTo(W, y); g.stroke(); g.fillStyle = COL.mute; if (y > pt + 6) ticks.push([nf(v, r.tick || 0), y - 3]); }
      const path = (arr) => { g.beginPath(); let on = false, px = -1e9; const ski = (i1 - i0) / W > 3 ? Math.floor((i1 - i0) / W / 1.5) || 1 : 1; for (let i = Math.max(0, i0 - 1); i <= i1 + 1 && i < arr.length; i += ski) { const v = arr[i]; if (v == null) { on = false; continue; } const x = X(i * this.o.ds), y = Y(Math.min(hi, Math.max(lo, v))); if (!on) { g.moveTo(x, y); on = true; } else { if (r.step) g.lineTo(x, this._py); g.lineTo(x, y); } this._py = y; px = x; } };
      g.save(); g.beginPath(); g.rect(0, pt - 4, W, H - pt - pb + 8); g.clip(); g.lineJoin = "round";
      if (r.delta) { const y0 = Y(0); for (const sgn of [1, -1]) { g.fillStyle = sgn > 0 ? "rgba(224,106,58,.26)" : "rgba(59,143,232,.26)"; g.beginPath(); let st = false; for (let i = i0; i <= i1 && i < r.a.length; i++) { const v = r.a[i]; if (v == null) continue; const x = X(i * this.o.ds), y = Y(sgn > 0 ? Math.max(0, v) : Math.min(0, v)); if (!st) { g.moveTo(x, y0); st = true; } g.lineTo(x, y); } g.lineTo(X(Math.min(i1, r.a.length - 1) * this.o.ds), y0); g.fill(); } g.strokeStyle = COL.ink; g.lineWidth = 1.6; path(r.a); g.stroke(); }
      else {
        const ca = r.ca || COL.you, z0 = Y(clamp(0, lo, hi)), ski = Math.max(1, Math.floor((i1 - i0) / W / 1.5)), lim = Math.min(i1 + 1, r.a.length - 1);
        if (r.key === "v" && r.b) for (const sg of [1, -1]) { g.fillStyle = rgba(sg > 0 ? COL.loss : COL.gain, .3); g.beginPath(); for (let i = i0; i <= lim; i += ski) if (r.a[i] != null && r.b[i] != null) g.lineTo(X(i * this.o.ds), Y(r.b[i])); for (let i = lim; i >= i0; i -= ski) if (r.a[i] != null && r.b[i] != null) g.lineTo(X(i * this.o.ds), Y(sg > 0 ? Math.min(r.a[i], r.b[i]) : Math.max(r.a[i], r.b[i]))); g.fill(); }
        if (r.fill) { const q = g.createLinearGradient(0, pt, 0, H - pb); q.addColorStop(0, rgba(ca, .3)); q.addColorStop(1, rgba(ca, .015)); g.fillStyle = q; g.beginPath(); let st = null, x = 0; for (let i = Math.max(0, i0 - 1); i <= lim; i += ski) { const v = r.a[i]; if (v == null) continue; x = X(i * this.o.ds); if (st == null) { g.moveTo(x, H - pb); st = x; } g.lineTo(x, Y(clamp(v, lo, hi))); } g.lineTo(x, H - pb); g.fill(); }
        if (r.b) { g.strokeStyle = COL.ref; g.lineWidth = 1.7; path(r.b); g.stroke(); } g.strokeStyle = rgba(ca, .17); g.lineWidth = 7; path(r.a); g.stroke(); g.strokeStyle = ca; g.lineWidth = 2; g.stroke();
      }
      g.restore();
      g.font = MONO; g.textAlign = "right"; g.lineWidth = 3.5; g.strokeStyle = COL.card; for (const [t, y] of ticks) { g.strokeText(t, W - 3, y); g.fillStyle = COL.mute; g.fillText(t, W - 3, y); }
      if (r.last) { g.fillStyle = COL.mute; g.textAlign = "center"; if (!(this.o.marks || []).length) for (const v of niceTicks(this.s0, this.s1, Math.max(3, W / 110))) { const x = X(v); if (x > 18 && x < W - 40) g.fillText(v >= 1000 ? nf(v / 1000, 1) + " km" : nf(v) + " m", x, H - 5); } }
      r.top = top; top += H + 1;
    }
    this.H = top; this.drawOver(); this.readout();
  }
  drawOver() {
    if (!this.W) return; const H = this.el.clientHeight, g = fitCanvas(this.over, this.W, H); this.over.style.width = this.W + "px";
    const X = s => (s - this.s0) / (this.s1 - this.s0) * this.W;
    if (this.sel) { g.fillStyle = "rgba(195,160,245,.16)"; g.fillRect(X(this.sel[0]), 0, X(this.sel[1]) - X(this.sel[0]), H); }
    if (this.cur != null && this.cur >= this.s0 && this.cur <= this.s1) { const x = Math.round(X(this.cur)) + .5; const q = g.createLinearGradient(x - 26, 0, x + 26, 0); q.addColorStop(0, "rgba(195,160,245,0)"); q.addColorStop(.5, "rgba(195,160,245,.13)"); q.addColorStop(1, "rgba(195,160,245,0)"); g.fillStyle = q; g.fillRect(x - 26, 0, 52, H); g.strokeStyle = "rgba(236,234,245,.7)"; g.lineWidth = 1; g.beginPath(); g.moveTo(x, 0); g.lineTo(x, H); g.stroke(); for (const r of this.rows) for (const [arr, c] of [[r.b, COL.ref], [r.a, r.delta ? COL.ink : r.ca || COL.you]]) { const v = this.val(arr, this.cur); if (v == null || !r.Y) continue; const y = r.el.offsetTop + r.Y(v); g.fillStyle = rgba(c, .28); g.beginPath(); g.arc(x, y, 9, 0, 7); g.fill(); g.fillStyle = COL.card; g.beginPath(); g.arc(x, y, 5, 0, 7); g.fill(); g.fillStyle = c; g.beginPath(); g.arc(x, y, 3.4, 0, 7); g.fill(); } }
  }
}

/* ---------- carte ---------- */
class TrackMap {
  /* m : {x,y,lx,ly,rx,ry,ds,L} ; o.lines : [{x,y,color,w}] ; o.heat : valeurs par point ; o.pins ; o.anim : se dessine ; o.from : vue de départ */
  constructor(host, m, o = {}) {
    this.m = m; this.o = o; this.dots = []; const ex = a => Math.max(...a) - Math.min(...a); this.aspect = ex(m.y) / Math.max(1, ex(m.x)); this.c = h("canvas", { role: "img", "aria-label": o.alt || "Carte du circuit" }); this.buf = document.createElement("canvas"); this.box = h("div", { class: "mapbox" }, this.c); host.append(this.box); this.p = 1; this.lp = 1;
    if (o.tools !== false) this.box.append(this.tools = h("div", { class: "mtools off" }, h("button", { class: "btn", title: "Revoir tout le circuit", onclick: () => { this.fit(); o.reset && o.reset(); } }, "Tout voir")));
    if (o.key) this.box.append(h("div", { class: "mkey" }, o.key.map(k => h("span", null, h("i", { style: "background:" + k[0] }), k[1]))));
    const on = (o.pins || []).find(q => q.on); if (on) this.box.append(this.ring = h("div", { class: "ring", style: "--c:" + on.color })), this.on = on;
    this.view = null; this.range = null; this.ro = new ResizeObserver(() => { this.view = null; this.draw(); }); this.ro.observe(this.box);
    if (o.anim && FX.on) { this.p = 0; tween(1150, x => { this.p = x; this.draw(); }, null, easeIO); }
    let d = null; const pos = e => { const r = this.c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    this.c.addEventListener("pointerdown", e => { if (this.tw) this.tw.stop(); d = { p: pos(e), v: { ...this.view }, mv: false }; this.c.setPointerCapture(e.pointerId); });
    this.c.addEventListener("pointermove", e => { const p = pos(e); if (d) { const dx = p[0] - d.p[0], dy = p[1] - d.p[1]; if (Math.hypot(dx, dy) > 4) d.mv = true; if (d.mv) { this.view.cx = d.v.cx - dx / this.view.k; this.view.cy = d.v.cy + dy / this.view.k; this.moved = true; this.draw(); } return; } const n = this.near(p); if (this.o.hover) this.o.hover(n, e); this.c.style.cursor = n && (n.pin || this.o.pick) ? "pointer" : "grab"; });
    this.c.addEventListener("pointerup", e => { const p = pos(e); if (d && !d.mv) { const n = this.near(p); if (n && n.pin && this.o.pickPin) this.o.pickPin(n.pin); else if (n && this.o.pick) this.o.pick(n.s); } d = null; });
    this.c.addEventListener("pointerleave", e => { if (this.o.hover) this.o.hover(null, e); });
    this.c.addEventListener("wheel", e => { if (!(e.ctrlKey || this.o.wheel)) return; e.preventDefault(); const p = pos(e), k = e.deltaY > 0 ? .82 : 1.22, a = this.un(p); this.view.k *= k; const b = this.un(p); this.view.cx += a[0] - b[0]; this.view.cy += a[1] - b[1]; this.moved = true; this.draw(); }, { passive: false });
  }
  H() { return this.o.height ? this.o.height(this.box.clientWidth) : Math.min(560, Math.max(240, (this.box.clientWidth - 68) * this.aspect + 76)); }
  fit(s0, s1, ms = 720) {
    const from = this.view || this.o.from; this.o.from = null; this.range = s0 == null ? null : [s0, s1]; this.moved = false; if (this.tw) this.tw.stop(); if (this.box.clientWidth < 30) { this.view = null; return; }
    const to = this.target(); if (!from || !FX.on) { this.view = to; return this.draw(); }
    // on recule un peu entre deux endroits éloignés, comme une caméra
    const far = Math.hypot(to.cx - from.cx, to.cy - from.cy) * Math.min(to.k, from.k) / Math.max(1, this.box.clientWidth), dip = clamp(far * .55, 0, 1.1); this.tw = tween(ms, x => { this.view = { cx: lerp(from.cx, to.cx, x), cy: lerp(from.cy, to.cy, x), k: Math.exp(lerp(Math.log(from.k), Math.log(to.k), x) - Math.sin(Math.PI * x) * dip) }; this.draw(); }, null, easeIO);
  }
  target() {
    const m = this.m, W = this.box.clientWidth, H = this.H(), pad = this.range ? 30 : 34, padx = this.range && (this.o.ticks || []).length ? 78 : pad; let a = 1e9, b = -1e9, c = 1e9, d = -1e9; const n = m.x.length, i0 = this.range ? Math.floor(this.range[0] / m.ds) : 0, i1 = this.range ? Math.ceil(this.range[1] / m.ds) : n - 1;
    for (let q = i0; q <= i1; q++) { const i = ((q % n) + n) % n; for (const [x, y] of [[m.lx[i], m.ly[i]], [m.rx[i], m.ry[i]]]) { if (x < a) a = x; if (x > b) b = x; if (y < c) c = y; if (y > d) d = y; } }
    return { cx: (a + b) / 2, cy: (c + d) / 2, k: Math.min((W - 2 * padx) / Math.max(b - a, 5), (H - 2 * pad) / Math.max(d - c, 5)) };
  }
  px(x, y) { const v = this.view; return [this.W / 2 + (x - v.cx) * v.k, this.Hh / 2 - (y - v.cy) * v.k]; }
  un(p) { const v = this.view; return [v.cx + (p[0] - this.W / 2) / v.k, v.cy - (p[1] - this.Hh / 2) / v.k]; }
  near(p) {
    if (!this.view) return null;
    for (const q of this.o.pins || []) { const i = Math.round(q.s / this.m.ds) % this.m.x.length, a = this.px(this.m.x[i], this.m.y[i]); if (Math.hypot(a[0] - p[0], a[1] - p[1]) < 13) return { pin: q, s: q.s }; }
    let b = 1e9, bi = -1; for (let i = 0; i < this.m.x.length; i += 2) { const a = this.px(this.m.x[i], this.m.y[i]), d = (a[0] - p[0]) ** 2 + (a[1] - p[1]) ** 2; if (d < b) { b = d; bi = i; } } return b < 900 ? { s: bi * this.m.ds } : null;
  }
  /* d : [{x,y,color,T,s}] ; avec T et s, le point laisse une traînée de lumière */
  setDots(d) { this.dots = d; this.paint(); }
  drawLines(ms = 900) { if (!FX.on) return; tween(ms, x => { this.lp = x; this.draw(); }, null, easeIO); }
  draw() {
    const W = this.box.clientWidth; if (W < 30) return; const H = this.H(); this.W = W; this.Hh = H; if (!this.view) { this.view = this.target(); if (this.o.from) { const to = this.range; this.view = this.o.from; this.o.from = null; if (to) return this.fit(...to); return this.fit(); } }
    const g = fitCanvas(this.buf, W, H), m = this.m, n = m.x.length, o = this.o, P = this.p, lim = P >= 1 ? n : Math.floor(n * P);
    g.lineJoin = g.lineCap = "round"; const loop = (X, Y, e = lim) => { for (let i = 0; i <= e; i++) { const p = this.px(X[i % n], Y[i % n]); i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]); } };
    const wide = this.view.k * 8;
    if (wide > 9) { g.beginPath(); loop(m.lx, m.ly); for (let i = lim; i >= 0; i--) { const p = this.px(m.rx[i % n], m.ry[i % n]); g.lineTo(p[0], p[1]); } g.closePath(); g.fillStyle = COL.road; g.fill(); g.strokeStyle = COL.edge; g.lineWidth = 1.2; g.beginPath(); loop(m.lx, m.ly); loop(m.rx, m.ry); g.stroke(); }
    else { g.beginPath(); loop(m.x, m.y); g.strokeStyle = "rgba(165,120,240,.07)"; g.lineWidth = 20; g.stroke(); g.strokeStyle = "#2b2a3c"; g.lineWidth = o.heat ? 9 : 7; g.stroke(); }
    if (o.heat) { g.lineCap = "butt"; const hw = wide > 9 ? Math.min(7, wide * .5) : 5; for (const [w, al] of [[hw * 3, .16], [hw, 1]]) { g.lineWidth = w; g.globalAlpha = al; for (let i = 0; i < lim; i++) { const c = o.heat[i]; if (!c || al < 1 && c === COL.mid) continue; let j = i + 1; while (j < lim && o.heat[j] === c) j++; g.strokeStyle = c; g.beginPath(); for (let q = i; q <= j; q++) { const p = this.px(m.x[q % n], m.y[q % n]); q === i ? g.moveTo(...p) : g.lineTo(...p); } g.stroke(); i = j - 1; } } g.globalAlpha = 1; g.lineCap = "round"; }
    for (const l of o.lines || []) { if (!l.x) continue; const a = this.range ? Math.max(0, Math.floor(this.range[0] / m.ds) - 30) : 0, b = this.range ? Math.min(l.x.length, Math.ceil(this.range[1] / m.ds) + 30) : l.x.length, e = a + (b - a) * this.lp; for (const [w, al] of [[(l.w || 2) * 3.6, .16], [l.w || 2, 1]]) { g.strokeStyle = l.color; g.globalAlpha = al; g.lineWidth = w; g.beginPath(); let on = false; for (let i = this.lp < 1 ? a : 0; i < (this.lp < 1 ? e : l.x.length); i++) { if (l.x[i] == null) { on = false; continue; } const p = this.px(l.x[i], l.y[i]); on ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]); on = true; } g.stroke(); } g.globalAlpha = 1; }
    // départ
    { const a = this.px(m.lx[0], m.ly[0]), b = this.px(m.rx[0], m.ry[0]), dx = b[0] - a[0], dy = b[1] - a[1], q = Math.max(1, 12 / (Math.hypot(dx, dy) || 1)), cx = (a[0] + b[0]) / 2, cy = (a[1] + b[1]) / 2; g.strokeStyle = COL.ink; g.lineWidth = 2.4; g.beginPath(); g.moveTo(cx - dx / 2 * q, cy - dy / 2 * q); g.lineTo(cx + dx / 2 * q, cy + dy / 2 * q); g.stroke(); }
    // points de phase
    for (const k of o.ticks || []) { const i = Math.round(k.s / m.ds) % n, a = this.px(m.lx[i], m.ly[i]), b = this.px(m.rx[i], m.ry[i]); g.strokeStyle = "rgba(195,160,245,.75)"; g.setLineDash([3, 3]); g.lineWidth = 1.2; g.beginPath(); g.moveTo(...a); g.lineTo(...b); g.stroke(); g.setLineDash([]); g.font = MONO; g.fillStyle = COL.ink2; const px = Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, side = k.side || 1, e = side > 0 ? a : b, q = side > 0 ? b : a, ux = (e[0] - q[0]) / px, uy = (e[1] - q[1]) / px, wd = g.measureText(k.t).width; g.textAlign = "center"; g.fillText(k.t, Math.min(W - wd / 2 - 3, Math.max(wd / 2 + 3, e[0] + ux * (10 + wd / 2))), Math.min(H - 4, Math.max(11, e[1] + uy * 14 + 4))); }
    // noms des virages, côté extérieur
    g.font = DISP; g.textAlign = "center"; g.textBaseline = "middle"; const used = [];
    for (const c of o.corners || []) { const al = P >= 1 ? 1 : sstep(0, .08, P - c.ap / m.L * .96); if (al <= 0) continue; g.globalAlpha = al; const i = Math.round(c.ap / m.ds) % n, out = c.dir > 0 ? [m.rx[i], m.ry[i]] : [m.lx[i], m.ly[i]], p = this.px(out[0], out[1]), q = this.px(m.x[i], m.y[i]); let dx = p[0] - q[0], dy = p[1] - q[1]; const l = Math.hypot(dx, dy) || 1; dx /= l; dy /= l; const wd = g.measureText(c.label).width; let x = p[0] + dx * (11 + wd / 2 * Math.abs(dx)), y = p[1] + dy * 13; const hit = used.some(u => Math.abs(u[0] - x) < (u[2] + wd) / 2 + 3 && Math.abs(u[1] - y) < 14); if (hit) { x = q[0] - dx * (16 + wd / 2 * Math.abs(dx)); y = q[1] - dy * 16; } if (used.some(u => Math.abs(u[0] - x) < (u[2] + wd) / 2 && Math.abs(u[1] - y) < 12)) continue; used.push([x, y, wd]); g.fillStyle = c.hot ? "#f0956d" : COL.ink2; g.fillText(c.label, x, y); }
    g.globalAlpha = 1; g.textBaseline = "alphabetic";
    for (const q of o.pins || []) { const i = Math.round(q.s / m.ds) % n, p = this.px(m.x[i], m.y[i]), z = P >= 1 ? 1 : sstep(0, .07, P - q.s / m.L * .95); if (z <= 0) continue; const r = (q.on ? 7 : 4.6) * z; g.fillStyle = rgba(q.color, .22); g.beginPath(); g.arc(p[0], p[1], r * 2.1, 0, 7); g.fill(); g.fillStyle = COL.card; g.beginPath(); g.arc(p[0], p[1], r + 2, 0, 7); g.fill(); g.fillStyle = q.color; g.beginPath(); g.arc(p[0], p[1], r, 0, 7); g.fill(); if (q.on) { g.strokeStyle = COL.ink; g.lineWidth = 1.5; g.stroke(); } }
    if (this.ring) { const i = Math.round(this.on.s / m.ds) % n, p = this.px(m.x[i], m.y[i]); this.ring.style.transform = `translate(${p[0].toFixed(1)}px,${p[1].toFixed(1)}px)`; }
    if (this.tools) this.tools.classList.toggle("off", !this.range && !this.moved); this.paint();
  }
  paint() {
    if (!this.W) return; const g = fitCanvas(this.c, this.W, this.Hh); g.drawImage(this.buf, 0, 0, this.W, this.Hh);
    for (const d of this.dots) { if (d.x == null) continue; const p = this.px(d.x, d.y);
      if (d.T && d.s != null) { const len = clamp(170 / this.view.k, 35, 520), N = 34; g.save(); g.globalCompositeOperation = "lighter"; g.lineCap = "round"; let a = null; for (let i = 0; i <= N; i++) { const s = d.s - len * (1 - i / N); if (s < 0) { a = null; continue; } const q = this.px(chan(d.T, "x", s), chan(d.T, "y", s)); if (a) { const k = i / N; g.strokeStyle = rgba(d.color, .34 * k * k); g.lineWidth = 2 + 5 * k; g.beginPath(); g.moveTo(...a); g.lineTo(...q); g.stroke(); } a = q; } g.restore(); }
      if (d.T && d.s != null && this.view.k > 2.4) { const z = Math.max(this.view.k, 6.5), gh = d.color === COL.ref; g.save(); g.translate(...p); g.scale(z, -z); g.rotate(course(d.T, d.s) - (chan(d.T, "beta", d.s) || 0) * Math.PI / 180); drawCar(g, { color: d.color, ghost: gh, lights: !gh, steer: (chan(d.T, "str", d.s) || 0) / 14 * Math.PI / 180, brake: (chan(d.T, "brk", d.s) || 0) / 100 }); g.restore(); continue; }
      const q = g.createRadialGradient(p[0], p[1], 0, p[0], p[1], 20); q.addColorStop(0, rgba(d.color, .55)); q.addColorStop(1, rgba(d.color, 0)); g.fillStyle = q; g.beginPath(); g.arc(p[0], p[1], 20, 0, 7); g.fill(); g.fillStyle = COL.card; g.beginPath(); g.arc(p[0], p[1], 7.5, 0, 7); g.fill(); g.fillStyle = d.color; g.beginPath(); g.arc(p[0], p[1], 5.2, 0, 7); g.fill(); g.fillStyle = "rgba(255,255,255,.85)"; g.beginPath(); g.arc(p[0], p[1], 1.9, 0, 7); g.fill(); }
  }
}

/* ---------- petit graphique à points et lignes (chronos, progression) ---------- */
class Plot {
  /* o : {series:[{name,color,pts:[[x,y,info]],line,dash}], h, fmt, xfmt, ylo, yhi, invert, guides:[{y,t}]} */
  constructor(host, o) { this.o = o; this.c = h("canvas", { role: "img", "aria-label": o.alt || "" }); this.box = h("div", { class: "mapbox" }, this.c); host.append(this.box); this.c.style.cursor = "default"; this.p = 1; this.ro = new ResizeObserver(() => this.draw()); this.ro.observe(this.box); if (o.anim && FX.on) tween(1000, x => { this.p = x; this.draw(); }, null, easeIO);
    this.c.addEventListener("pointermove", e => { const r = this.c.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top; let b = 24 * 24, hit = null; for (const s of o.series) for (const p of s.pts) { const d = (p.px - x) ** 2 + (p.py - y) ** 2; if (d < b) { b = d; hit = [s, p]; } } this.hit = hit; this.c.style.cursor = hit && o.pick ? "pointer" : "default"; this.draw(); hit ? tip(e, o.tip ? o.tip(hit[1], hit[0]) : [(o.fmt || nf)(hit[1][1]), hit[0].name]) : tip(null); });
    this.c.addEventListener("pointerleave", () => { this.hit = null; tip(null); this.draw(); }); this.c.addEventListener("click", () => { if (this.hit && o.pick) { tip(null); o.pick(this.hit[1]); } }); }
  draw() {
    const o = this.o, W = this.box.clientWidth, H = o.h || 190; if (W < 60) return; const g = fitCanvas(this.c, W, H), L = 62, R = 14, T = 12, B = 24; const all = o.series.flatMap(s => s.pts), xs = all.map(p => p[0]), ys = all.map(p => p[1]).concat((o.guides || []).map(q => q.y)); if (!all.length) return;
    let x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = o.ylo ?? Math.min(...ys), y1 = o.yhi ?? Math.max(...ys); const m = (y1 - y0) * .1 || .5; if (o.ylo == null) y0 -= m; if (o.yhi == null) y1 += m; if (x1 === x0) { x0 -= 1; x1 += 1; }
    const X = v => L + (v - x0) / (x1 - x0) * (W - L - R - 12) + 6, Y = v => T + (y1 - v) / (y1 - y0) * (H - T - B); g.font = MONO; g.lineWidth = 1;
    for (const v of niceTicks(y0, y1, 4)) { const y = Math.round(Y(v)) + .5; if (y < T - 2 || y > H - B + 2) continue; g.strokeStyle = COL.line; g.beginPath(); g.moveTo(L, y); g.lineTo(W - R, y); g.stroke(); g.fillStyle = COL.mute; g.textAlign = "right"; g.fillText((o.yt || o.fmt || nf)(v), L - 8, y + 4); }
    for (const q of o.guides || []) { const y = Math.round(Y(q.y)) + .5; g.strokeStyle = COL.ink2; g.setLineDash([4, 4]); g.beginPath(); g.moveTo(L, y); g.lineTo(W - R, y); g.stroke(); g.setLineDash([]); g.fillStyle = COL.ink2; g.textAlign = "right"; g.fillText(q.t, W - R, y - 5); }
    g.fillStyle = COL.mute; g.textAlign = "center"; let last = -99; for (const p of o.series[0].pts) { const x = X(p[0]), t = (o.xfmt || nf)(p[0], p), w = g.measureText(t).width; if (x - w / 2 > last + 10) { g.fillText(t, Math.min(W - w / 2, x), H - 7); last = x + w / 2; } }
    const xe = L + (W - L) * this.p;
    for (const s of o.series) { for (const p of s.pts) { p.px = X(p[0]); p.py = Y(Math.min(y1, Math.max(y0, p[1]))); } g.save(); g.beginPath(); g.rect(0, 0, this.p < 1 ? xe : W, H); g.clip(); g.lineJoin = "round"; const path = () => { g.beginPath(); s.pts.forEach((p, i) => i ? g.lineTo(p.px, p.py) : g.moveTo(p.px, p.py)); };
      if (s.line !== false && s.pts.length > 1) { if (s === o.series[0]) { const q = g.createLinearGradient(0, T, 0, H - B); q.addColorStop(0, rgba(s.color, .26)); q.addColorStop(1, rgba(s.color, 0)); path(); g.lineTo(s.pts[s.pts.length - 1].px, H - B); g.lineTo(s.pts[0].px, H - B); g.closePath(); g.fillStyle = q; g.fill(); } path(); g.strokeStyle = rgba(s.color, .17); g.lineWidth = 8; g.stroke(); g.strokeStyle = s.color; g.lineWidth = 2; g.stroke(); } g.restore();
      for (const p of s.pts) { const on = this.hit && this.hit[1] === p, z = this.p >= 1 ? 1 : sstep(-4, 46, xe - p.px); if (z <= 0) continue; const k = z * (1 + .5 * Math.sin(Math.PI * z) * (this.p < 1 ? 1 : 0)); if (on) { g.fillStyle = rgba(p.color || s.color, .25); g.beginPath(); g.arc(p.px, p.py, 13, 0, 7); g.fill(); } g.fillStyle = COL.card; g.beginPath(); g.arc(p.px, p.py, (on ? 8 : 6) * k, 0, 7); g.fill(); g.fillStyle = p.color || s.color; g.beginPath(); g.arc(p.px, p.py, (on ? 5.6 : 4) * k, 0, 7); g.fill(); if (p.hollow) { g.fillStyle = COL.card; g.beginPath(); g.arc(p.px, p.py, 2 * k, 0, 7); g.fill(); } } }
  }
}

/* ---------- cercle d'adhérence : le nuage de tes tours, et ton meilleur tour qui se rejoue dedans ---------- */
class GG {
  constructor(host, d, anim) { this.d = d; this.p = anim ? 0 : 1; this.c = h("canvas", { role: "img", "aria-label": "Accélérations utilisées : freinage en haut, accélération en bas, virages sur les côtés" }); this.buf = document.createElement("canvas"); this.box = h("div", { class: "mapbox" }, this.c); host.append(this.box); this.c.style.cursor = "default"; new ResizeObserver(() => this.draw()).observe(this.box); if (anim) tween(1100, x => { this.p = x; this.draw(); }); }
  race(T) { if (!T || !T.c.ax || !T.c.t) return; this.T = T; this.t = 0; loop(this.box, (t, dt) => { if (this.p < 1) return; this.t += dt * 2; if (this.t > (T.time || 60)) this.t = 0; this.paint(); }); }
  draw() {
    const d = this.d, W = this.box.clientWidth, H = Math.min(400, Math.max(260, W * .8)); if (W < 60) return; const g = fitCanvas(this.buf, W, H); let m = 1; for (let i = 0; i < d.ax.length; i++) m = Math.max(m, Math.min(3.2, Math.hypot(d.ax[i], d.ay[i]))); const k = this.k = (Math.min(W, H) / 2 - 24) / m, cx = W / 2, cy = H / 2; this.W = W; this.H = H; g.font = MONO; g.textAlign = "center";
    { const q = g.createRadialGradient(cx, cy, 0, cx, cy, m * k); q.addColorStop(0, "rgba(165,120,240,.10)"); q.addColorStop(.7, "rgba(165,120,240,.03)"); q.addColorStop(1, "rgba(165,120,240,0)"); g.fillStyle = q; g.beginPath(); g.arc(cx, cy, m * k, 0, 7); g.fill(); }
    for (let r = .5; r <= m + .01; r += .5) { g.strokeStyle = COL.line; g.beginPath(); g.arc(cx, cy, r * k, 0, 7); g.stroke(); if (r % 1 === 0) { g.fillStyle = COL.mute; g.fillText(nf(r) + " g", cx + r * k * .71 + 12, cy - r * k * .71 - 4); } }
    g.strokeStyle = COL.line2; g.beginPath(); g.moveTo(cx - m * k, cy); g.lineTo(cx + m * k, cy); g.moveTo(cx, cy - m * k); g.lineTo(cx, cy + m * k); g.stroke(); g.save(); g.globalCompositeOperation = "lighter";
    for (let i = 0; i < d.ax.length; i++) { const v = Math.min(1, Math.max(0, (d.v[i] - 60) / 190)), z = clamp(this.p * 1.6 - (i * 7919 % 100) / 100 * .6, 0, 1); if (!z) continue; g.fillStyle = `rgba(${Math.round(104 + 110 * v)},${Math.round(70 + 120 * v)},${Math.round(170 + 80 * v)},${.27 * z})`; g.beginPath(); g.arc(cx - d.ay[i] * k * z, cy + d.ax[i] * k * z, 1.8, 0, 7); g.fill(); } g.restore();
    g.fillStyle = COL.ink2; g.fillText("frein", cx, 12); g.fillText("gaz", cx, H - 4); g.textAlign = "left"; g.fillText("gauche", 2, cy - 6); g.textAlign = "right"; g.fillText("droite", W - 2, cy - 6); this.paint();
  }
  paint() {
    if (!this.W) return; const g = fitCanvas(this.c, this.W, this.H), T = this.T; g.drawImage(this.buf, 0, 0, this.W, this.H); if (!T || this.p < 1) return; const P = t => { const s = atTime(T, Math.max(0, t)); return [this.W / 2 - chan(T, "ay", s) * this.k, this.H / 2 + chan(T, "ax", s) * this.k]; };
    g.lineCap = "round"; let a = null; for (let i = 0; i <= 40; i++) { const q = P(this.t - 1.5 * (1 - i / 40)), k = i / 40; if (a) { g.strokeStyle = `rgba(255,226,190,${.75 * k * k})`; g.lineWidth = 1 + 3 * k; g.beginPath(); g.moveTo(...a); g.lineTo(...q); g.stroke(); } a = q; } const q = g.createRadialGradient(a[0], a[1], 0, a[0], a[1], 18); q.addColorStop(0, "rgba(255,226,190,.6)"); q.addColorStop(1, "rgba(255,226,190,0)"); g.fillStyle = q; g.beginPath(); g.arc(a[0], a[1], 18, 0, 7); g.fill(); g.fillStyle = "#fff4e2"; g.beginPath(); g.arc(a[0], a[1], 4, 0, 7); g.fill();
  }
}
function tip(e, rows) { const t = document.getElementById("tip"); if (!e || !rows) { t.hidden = true; return; } t.replaceChildren(h("b", null, rows[0]), ...rows.slice(1).filter(Boolean).map(r => h("div", { class: "mute" }, r))); t.hidden = false; const w = t.offsetWidth, hh = t.offsetHeight; t.style.left = Math.min(innerWidth - w - 8, e.clientX + 14) + "px"; t.style.top = Math.max(6, Math.min(innerHeight - hh - 8, e.clientY - hh - 12)) + "px"; }
