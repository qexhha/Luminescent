"use strict";
/* Mouvement et effets de RaceTrace.
   Règle : rien ne tourne si la page est cachée, hors de l'écran, ou pendant que tu roules. */
const FX = {
  on: true, driving: false, kicks: new Set(),
  set(on) { this.on = on; document.documentElement.classList.toggle("calm", !on); this.wake(); },
  drive(d) { if (d === this.driving) return; this.driving = d; this.wake(); },
  wake() { for (const k of [...this.kicks]) k(); }
};
const easeOut = x => 1 - Math.pow(1 - x, 3), easeIO = x => x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2, easeLin = x => x;
const clamp = (x, a, b) => Math.min(b, Math.max(a, x)), lerp = (a, b, k) => a + (b - a) * k, sstep = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const rgba = (c, a) => { const n = parseInt(c.slice(1), 16); return `rgba(${n >> 16},${n >> 8 & 255},${n & 255},${a})`; };

/* une animation courte, jouée une fois */
function tween(ms, f, done, ease = easeOut) {
  if (!FX.on || ms <= 0) { f(1); if (done) done(); return { stop() { }, live: false }; }
  const o = { live: true, stop() { this.live = false; cancelAnimationFrame(id); } }; let id = 0; const t0 = performance.now(); f(0);
  const step = now => { if (!o.live) return; const x = clamp((now - t0) / ms, 0, 1); f(ease(x)); if (x < 1) id = requestAnimationFrame(step); else { o.live = false; if (done) done(); } };
  id = requestAnimationFrame(step); return o;
}
/* une boucle d'ambiance : active seulement si l'élément se voit ; manual = lancée par toi, donc jamais coupée en piste */
function loop(el, f, o = {}) {
  let id = 0, last = 0, t = 0, vis = false, seen = false, run = true;
  const ok = () => vis && run && (o.manual && o.manual() || FX.on && !FX.driving);
  const step = now => { id = 0; if (!el.isConnected) return end(); if (!ok()) return; const dt = Math.min(.05, (now - last) / 1000); last = now; t += dt; f(t, dt); id = requestAnimationFrame(step); };
  const kick = () => { if (!el.isConnected) { if (seen) end(); return; } seen = true; if (!id && ok()) { last = performance.now(); id = requestAnimationFrame(step); } };
  const io = new IntersectionObserver(e => { vis = e[e.length - 1].isIntersecting; kick(); }); io.observe(el);
  const end = () => { io.disconnect(); FX.kicks.delete(kick); cancelAnimationFrame(id); };
  FX.kicks.add(kick); return { kick, end, get running() { return !!id; }, set run(v) { run = v; if (v) kick(); } };
}
/* chiffres qui défilent comme un compteur */
function roll(txt) {
  if (!FX.on) return h("span", { class: "num" }, txt);
  const el = h("span", { class: "roll num", role: "text", "aria-label": txt }); let i = 0;
  for (const c of String(txt)) el.append(/\d/.test(c) ? h("i", { "aria-hidden": "true" }, h("u", { style: `--d:${c};--i:${i++}` }, "0123456789".split("").map(d => h("s", null, d)))) : h("i", { class: "k", "aria-hidden": "true" }, c));
  return el;
}
/* lumière qui suit la souris sur les panneaux */
addEventListener("pointermove", e => { const c = e.target.closest && e.target.closest(".card,.stat,.spot"); if (!c) return; const r = c.getBoundingClientRect(); c.style.setProperty("--mx", (e.clientX - r.left | 0) + "px"); c.style.setProperty("--my", (e.clientY - r.top | 0) + "px"); }, { passive: true });
const sv = (tag, at, ...k) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const q in at) if (at[q] != null) e.setAttribute(q, at[q]); for (const c of k.flat(9)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(c)); return e; };
/* un tour de piste lumineux, pendant le chargement et sur la page vide */
function lapLoader(w = 220) {
  const d = "M58 96C30 96 18 78 24 58 30 36 52 30 74 34c20 4 26 18 44 16 20-2 22-26 46-30 26-4 44 14 42 36-2 20-20 26-38 24-16-2-26 4-34 12-8 6-20 4-30 4z";
  return h("div", { class: "loader", style: `width:${w}px` }, sv("svg", { viewBox: "0 0 230 116", "aria-hidden": "true" }, sv("path", { d, class: "r" }), sv("path", { d, class: "l", pathLength: 100 }), sv("path", { d, class: "l b", pathLength: 100 })));
}

/* ---------- la voiture vue de dessus (nez vers +x, en mètres) ---------- */
function drawCar(g, o) {
  const c = o.color, a = o.alpha ?? 1; g.save(); g.globalAlpha *= a; g.lineJoin = "round";
  if (o.lights) { const q = g.createRadialGradient(2.2, 0, .2, 2.2, 0, 15); q.addColorStop(0, "rgba(255,244,222,.42)"); q.addColorStop(.35, "rgba(255,240,215,.13)"); q.addColorStop(1, "rgba(255,240,215,0)"); g.save(); g.globalCompositeOperation = "lighter"; g.fillStyle = q; for (const s of [-1, 1]) { g.beginPath(); g.moveTo(2.15, s * .62); g.lineTo(17, s * .62 - 3.1); g.lineTo(17, s * .62 + 3.1); g.closePath(); g.fill(); } g.restore(); }
  for (const [x, y, st] of [[1.38, .88, o.steer || 0], [1.38, -.88, o.steer || 0], [-1.38, .9, 0], [-1.38, -.9, 0]]) { g.save(); g.translate(x, y); g.rotate(st); g.fillStyle = "#07070c"; g.strokeStyle = rgba(c, .5); g.lineWidth = .05; rr(g, -.36, -.17, .72, .34, .09); g.fill(); g.stroke(); g.restore(); }
  const body = () => { g.beginPath(); g.moveTo(2.3, 0); g.bezierCurveTo(2.3, .55, 2.16, .86, 1.8, .93); g.lineTo(.95, .97); g.bezierCurveTo(.5, .86, .2, .84, -.4, .88); g.lineTo(-1, .99); g.lineTo(-1.95, .98); g.bezierCurveTo(-2.2, .9, -2.24, .5, -2.24, 0); g.bezierCurveTo(-2.24, -.5, -2.2, -.9, -1.95, -.98); g.lineTo(-1, -.99); g.lineTo(-.4, -.88); g.bezierCurveTo(.2, -.84, .5, -.86, .95, -.97); g.lineTo(1.8, -.93); g.bezierCurveTo(2.16, -.86, 2.3, -.55, 2.3, 0); g.closePath(); };
  body(); const f = g.createLinearGradient(-2.2, 0, 2.3, 0); f.addColorStop(0, rgba(c, o.ghost ? .1 : .55)); f.addColorStop(1, rgba(c, o.ghost ? .22 : .95)); g.fillStyle = f; g.fill(); g.strokeStyle = o.ghost ? rgba(c, .8) : "rgba(255,255,255,.55)"; g.lineWidth = .06; g.stroke();
  if (!o.ghost) { g.fillStyle = "rgba(10,9,18,.86)"; g.beginPath(); g.moveTo(.72, 0); g.bezierCurveTo(.72, .44, .52, .62, .3, .64); g.lineTo(-.86, .56); g.bezierCurveTo(-1.02, .4, -1.02, -.4, -.86, -.56); g.lineTo(.3, -.64); g.bezierCurveTo(.52, -.62, .72, -.44, .72, 0); g.fill(); g.fillStyle = rgba(c, .75); rr(g, -.62, -.42, .78, .84, .16); g.fill(); g.strokeStyle = "rgba(10,9,18,.5)"; g.lineWidth = .05; g.beginPath(); g.moveTo(1, .55); g.lineTo(2, .42); g.moveTo(1, -.55); g.lineTo(2, -.42); g.stroke(); }
  g.fillStyle = o.ghost ? rgba(c, .5) : "#0b0a14"; g.strokeStyle = rgba(c, .9); g.lineWidth = .05; rr(g, -2.42, -.98, .3, 1.96, .06); g.fill(); g.stroke();
  if (!o.ghost) { g.fillStyle = "#fff6e0"; for (const s of [-1, 1]) { rr(g, 1.9, s * .66 - .13, .22, .26, .08); g.fill(); } const b = o.brake || 0; g.fillStyle = `rgba(255,${60 - 20 * b | 0},${70 - 20 * b | 0},${.35 + .65 * b})`; for (const s of [-1, 1]) { rr(g, -2.16, s * .68 - .2, .1, .4, .04); g.fill(); } if (b > .05) { g.globalCompositeOperation = "lighter"; for (const s of [-1, 1]) { const q = g.createRadialGradient(-2.2, s * .68, 0, -2.2, s * .68, 1.5); q.addColorStop(0, `rgba(255,50,60,${.55 * b})`); q.addColorStop(1, "rgba(255,50,60,0)"); g.fillStyle = q; g.fillRect(-3.8, s * .68 - 1.5, 3, 3); } } }
  g.restore();
}
function rr(g, x, y, w, hh, r) { g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + hh, r); g.arcTo(x + w, y + hh, x, y + hh, r); g.arcTo(x, y + hh, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); }
/* valeur d'un canal à l'abscisse s */
function chan(T, k, s) { const a = T && T.c[k]; if (!a) return null; const q = clamp(s / T.ds, 0, a.length - 1), i = Math.floor(q), x = a[i], y = a[Math.min(a.length - 1, i + 1)]; return x == null ? y : y == null ? x : x + (y - x) * (q - i); }
function course(T, s) { const a = s - 3, b = s + 3; return Math.atan2(chan(T, "y", b) - chan(T, "y", a), chan(T, "x", b) - chan(T, "x", a)); }

/* ---------- ralenti d'une faute, vu de dessus ---------- */
class SlowMo {
  constructor(host, m, A, B, e, color) {
    Object.assign(this, { m, A, B, e, color }); this.c = h("canvas", { role: "img", "aria-label": "Ralenti de la faute, vu de dessus : " + e.text }); this.bt = h("button", { class: "btn slow-bt", "aria-label": "Mettre le ralenti en pause", onclick: () => this.toggle() }, "❚❚");
    this.box = h("div", { class: "slowmo" }, this.c, this.bt); host.append(this.box);
    this.s0 = Math.max(4, e.s - Math.max(28, e.v / 3.6 * .75)); this.s1 = Math.min(A.c.x.length * A.ds - 6, e.s + Math.max(38, Math.min(150, (e.dur || .6) * e.v / 3.6 + 22)));
    this.t0 = chan(A, "t", this.s0); this.t1 = Math.min(chan(A, "t", this.s1), this.t0 + 9); this.b0 = B && B.c.t ? chan(B, "t", this.s0) : null; this.k = .34; this.up = course(A, e.s) - Math.PI / 2; this.puff = []; this.t = this.t0; this.hold = 0; this.play = true; this.cam = null;
    this.ro = new ResizeObserver(() => this.draw(0)); this.ro.observe(this.box);
    if (!FX.on) { this.play = false; this.t = chan(A, "t", Math.min(this.s1, e.s + Math.min(14, (e.dur || .5) * e.v / 7.2))); this.label(); }
    this.lp = loop(this.box, (t, dt) => this.tick(dt), { manual: () => this.play && this.asked });
  }
  label() { this.bt.textContent = this.play ? "❚❚" : "▶"; this.bt.setAttribute("aria-label", this.play ? "Mettre le ralenti en pause" : "Lancer le ralenti"); }
  toggle() { this.play = !this.play; this.asked = this.play; this.label(); this.lp.kick(); }
  tick(dt) { if (!this.play) return; if (this.hold > 0) { this.hold -= dt; if (this.hold <= 0) { this.t = this.t0; this.puff = []; this.cam = null; } } else { this.t += dt * this.k; if (this.t >= this.t1) { this.t = this.t1; this.hold = .9; } } this.draw(dt); }
  pose(T, s) { const th = course(T, s), b = (chan(T, "beta", s) || 0) * Math.PI / 180; return { x: chan(T, "x", s), y: chan(T, "y", s), th, hd: th - b }; }
  draw(dt) {
    const W = this.box.clientWidth, H = Math.round(clamp(W * .56, 230, 340)); if (W < 60) return; const g = fitCanvas(this.c, W, H), A = this.A, m = this.m, n = m.x.length, s = atTime(A, this.t), p = this.pose(A, s), sc = clamp(W / 36, 10, 18), up = this.up;
    if (!this.cam) this.cam = { x: p.x, y: p.y }; const q = dt ? 1 - Math.exp(-dt * 9) : 1; this.cam.x += (p.x - this.cam.x) * q; this.cam.y += (p.y - this.cam.y) * q;
    g.save(); g.translate(W * .5, H * .62); g.scale(sc, -sc); g.rotate(-up); g.translate(-this.cam.x, -this.cam.y);
    // piste
    const i0 = Math.floor((s - 60) / m.ds), i1 = Math.ceil((s + 60) / m.ds), ix = i => ((i % n) + n) % n; g.beginPath(); for (let i = i0; i <= i1; i++) { const k = ix(i); i === i0 ? g.moveTo(m.lx[k], m.ly[k]) : g.lineTo(m.lx[k], m.ly[k]); } for (let i = i1; i >= i0; i--) { const k = ix(i); g.lineTo(m.rx[k], m.ry[k]); } g.closePath(); g.fillStyle = "#171624"; g.fill();
    g.lineWidth = .1; g.strokeStyle = "rgba(255,255,255,.045)"; for (let i = i0; i <= i1; i++) if (ix(i) % 5 === 0) { const k = ix(i); g.beginPath(); g.moveTo(m.lx[k], m.ly[k]); g.lineTo(m.rx[k], m.ry[k]); g.stroke(); }
    for (const [X, Y] of [[m.lx, m.ly], [m.rx, m.ry]]) for (let i = i0; i < i1; i++) { const k = ix(i), j = ix(i + 1); g.strokeStyle = Math.floor(k * m.ds / 4) % 2 ? "rgba(224,218,245,.5)" : "rgba(165,120,240,.6)"; g.lineWidth = .36; g.beginPath(); g.moveTo(X[k], Y[k]); g.lineTo(X[j], Y[j]); g.stroke(); }
    // ligne de référence
    if (this.B) { g.strokeStyle = rgba(COL.ref, .45); g.lineWidth = .16; g.setLineDash([1.2, 1]); g.beginPath(); let on = false; for (let z = s - 70; z < s + 70; z += 2) { const x = chan(this.B, "x", z), y = chan(this.B, "y", z); if (x == null || z < 0) continue; on ? g.lineTo(x, y) : g.moveTo(x, y); on = true; } g.stroke(); g.setLineDash([]); }
    // traces de pneus
    const bad = z => { const t = Math.abs(chan(A, "tail", z) || 0), l = -(chan(A, "lock", z) || 0), w = chan(A, "spin", z) || 0, u = this.e.kind === "us" ? (chan(A, "us", z) || 0) / 40 : 0; return [Math.max(sstep(2, 7, t), sstep(10, 35, w)), Math.max(sstep(12, 40, l), sstep(.4, 1.6, u))]; };
    let last = null; g.lineCap = "round"; for (let z = this.s0; z <= s; z += .9) { const [r, f] = bad(z), P = this.pose(A, z), C = Math.cos(P.hd), Z = Math.sin(P.hd), w = (x, y) => [P.x + C * x - Z * y, P.y + Z * x + C * y], now = [w(-1.38, .9), w(-1.38, -.9), w(1.38, .88), w(1.38, -.88)]; if (last) for (let i = 0; i < 4; i++) { const v = i < 2 ? r : f; if (v < .05) continue; g.strokeStyle = rgba(this.color, .62 * v); g.lineWidth = .3; g.beginPath(); g.moveTo(...last[i]); g.lineTo(...now[i]); g.stroke(); } last = now; }
    // fantôme
    if (this.b0 != null) { const sb = atTime(this.B, this.b0 + this.t - this.t0), P = this.pose(this.B, sb); if (P.x != null) { g.save(); g.translate(P.x, P.y); g.rotate(P.hd); drawCar(g, { color: COL.ref, ghost: true, steer: (chan(this.B, "str", sb) || 0) / 14 * Math.PI / 180 }); g.restore(); } }
    // fumée
    const [r, f] = bad(s), C = Math.cos(p.hd), Z = Math.sin(p.hd); if (dt && Math.max(r, f) > .25 && this.hold <= 0) for (const y of [.9, -.9]) if (Math.random() < .75) { const x = r >= f ? -1.5 : 1.3; this.puff.push({ x: p.x + C * x - Z * y, y: p.y + Z * x + C * y, a: 0, v: Math.max(r, f), vx: (Math.random() - .5) * 1.6, vy: (Math.random() - .5) * 1.6 }); } this.puff = this.puff.filter(u => (u.a += dt * .8) < 1).slice(-70);
    for (const u of this.puff) { u.x += u.vx * dt; u.y += u.vy * dt; const R = .5 + 2.4 * u.a, G = g.createRadialGradient(u.x, u.y, 0, u.x, u.y, R); G.addColorStop(0, `rgba(214,206,236,${.24 * u.v * (1 - u.a)})`); G.addColorStop(1, "rgba(214,206,236,0)"); g.fillStyle = G; g.beginPath(); g.arc(u.x, u.y, R, 0, 7); g.fill(); }
    // angle entre la route et le nez
    const dev = ((p.hd - p.th + Math.PI * 3) % (Math.PI * 2)) - Math.PI; if (Math.abs(dev) > .035) { g.strokeStyle = rgba("#f4ecff", .55); g.lineWidth = .1; g.setLineDash([.5, .4]); g.beginPath(); g.moveTo(p.x, p.y); g.lineTo(p.x + Math.cos(p.th) * 7, p.y + Math.sin(p.th) * 7); g.stroke(); g.setLineDash([]); g.fillStyle = rgba(this.color, .28); g.beginPath(); g.moveTo(p.x, p.y); g.arc(p.x, p.y, 5.6, p.th, p.hd, dev < 0); g.closePath(); g.fill(); }
    g.save(); g.translate(p.x, p.y); g.rotate(p.hd); drawCar(g, { color: COL.you, steer: (chan(A, "str", s) || 0) / 14 * Math.PI / 180, brake: (chan(A, "brk", s) || 0) / 100, lights: true }); g.restore(); g.restore();
    // bord fondu
    const v = g.createRadialGradient(W / 2, H * .55, H * .35, W / 2, H * .55, Math.max(W, H) * .62); v.addColorStop(0, "rgba(13,12,21,0)"); v.addColorStop(1, "rgba(13,12,21,.96)"); g.fillStyle = v; g.fillRect(0, 0, W, H);
    // lecture
    g.font = '600 24px "Space Grotesk","Bahnschrift","Segoe UI",sans-serif'; g.textAlign = "left"; g.fillStyle = COL.ink; g.fillText(nf(chan(A, "v", s)) , 16, 34); const wd = g.measureText(nf(chan(A, "v", s))).width; g.font = '500 12px "Segoe UI",system-ui,sans-serif'; g.fillStyle = COL.mute; g.fillText("km/h", 21 + wd, 34);
    const big = Math.round(Math.abs(dev) * 180 / Math.PI); g.textAlign = "right"; g.font = '600 24px "Space Grotesk","Bahnschrift","Segoe UI",sans-serif'; g.fillStyle = big >= 3 ? this.color : COL.mute; g.fillText(big + "°", W - 16, 34); g.font = '500 12px "Segoe UI",system-ui,sans-serif'; g.fillStyle = COL.mute; g.fillText("de travers", W - 16, 51);
    const pb = (x, k, col, t) => { const z = clamp((chan(A, k, s) || 0) / 100, 0, 1); g.fillStyle = "rgba(255,255,255,.08)"; rr(g, x, H - 72, 9, 46, 4.5); g.fill(); if (z > .02) { g.fillStyle = col; rr(g, x, H - 26 - Math.max(9, 46 * z), 9, Math.max(9, 46 * z), 4.5); g.fill(); } g.fillStyle = COL.mute; g.textAlign = "center"; g.fillText(t, x + 4.5, H - 11); }; pb(20, "brk", "#f0627e", "frein"); pb(54, "thr", "#5be49b", "gaz");
    const x0 = 86, x1 = W - 60, u = clamp((this.t - this.t0) / Math.max(.01, this.t1 - this.t0), 0, 1), ue = clamp((chan(A, "t", this.e.s) - this.t0) / Math.max(.01, this.t1 - this.t0), 0, 1); g.lineCap = "round"; g.lineWidth = 3; g.strokeStyle = "rgba(255,255,255,.1)"; g.beginPath(); g.moveTo(x0, H - 20); g.lineTo(x1, H - 20); g.stroke(); g.strokeStyle = COL.you; g.beginPath(); g.moveTo(x0, H - 20); g.lineTo(lerp(x0, x1, u), H - 20); g.stroke(); g.fillStyle = this.color; g.beginPath(); g.arc(lerp(x0, x1, ue), H - 20, 4, 0, 7); g.fill();
  }
}

/* ---------- tableau de bord pendant la relecture ---------- */
class Hud {
  constructor(host, A, B, rmax) { this.A = A; this.B = B; this.rmax = rmax || Math.max(...(A.c.rpm || [0])) || 0; this.c = h("canvas", { role: "img", "aria-label": "Vitesse, pédales et volant des deux tours à cet endroit" }); this.box = h("div", { class: "hud" }, this.c); host.append(this.box); this.sa = 0; this.sb = 0; new ResizeObserver(() => this.draw()).observe(this.box); }
  set(sa, sb) { this.sa = sa; this.sb = sb ?? sa; this.draw(); }
  draw() {
    const W = this.box.clientWidth, H = 168; if (W < 80) return; const g = fitCanvas(this.c, W, H), A = this.A, B = this.B, DF = s => `600 ${s}px "Space Grotesk","Bahnschrift","Segoe UI",sans-serif`, BF = '500 12px "Segoe UI Variable Text","Segoe UI",system-ui,sans-serif';
    // diodes de régime
    const rp = chan(A, "rpm", this.sa), N = 15; if (rp && this.rmax) { const q = clamp((rp / this.rmax - .55) / .43, 0, 1) * N, gw = Math.min(16, (W - 20) / N), x0 = W / 2 - gw * N / 2; for (let i = 0; i < N; i++) { const on = clamp(q - i, 0, 1), col = i < 6 ? "#5be49b" : i < 11 ? "#f0627e" : "#8f7bff"; g.fillStyle = on > .1 ? col : "rgba(255,255,255,.07)"; if (on > .1) { g.save(); g.globalAlpha = .3; g.beginPath(); g.arc(x0 + gw * (i + .5), 11, 7.5, 0, 7); g.fill(); g.restore(); } g.beginPath(); g.arc(x0 + gw * (i + .5), 11, 3.6, 0, 7); g.fill(); } }
    const side = (T, s, cx, col, dir) => { if (!T) return; const v = chan(T, "v", s); g.textAlign = dir > 0 ? "left" : "right"; const x = dir > 0 ? 4 : W - 4; g.fillStyle = COL.ink; g.font = DF(34); g.fillText(nf(v), x, 66); g.fillStyle = COL.mute; g.font = BF; g.fillText("km/h", x, 83); g.fillStyle = col; rr(g, dir > 0 ? x : x - 26, 30, 26, 3, 1.5); g.fill();
      const ge = T.c.gear && T.c.gear[clamp(Math.round(s / T.ds), 0, T.c.gear.length - 1)]; if (ge != null) { g.fillStyle = COL.ink2; g.font = DF(15); g.fillText(ge > 0 ? (ge === 1 ? "1re" : ge + "e") : ge < 0 ? "R" : "N", x, 106); }
      for (const [k, c, o] of [["brk", "#f0627e", 0], ["thr", "#5be49b", 15]]) { const z = chan(T, k, s); if (z == null) continue; const bx = dir > 0 ? 82 + o : W - 82 - 15 + (15 - o) - 9 + 9 - 9, hh = 78, f = clamp(z / 100, 0, 1); g.fillStyle = "rgba(255,255,255,.07)"; rr(g, bx, 34, 9, hh, 4.5); g.fill(); if (f > .02) { g.fillStyle = c; rr(g, bx, 34 + hh - Math.max(9, hh * f), 9, Math.max(9, hh * f), 4.5); g.fill(); } } };
    side(A, this.sa, 0, COL.you, 1); side(B, this.sb, 0, COL.ref, -1);
    const wheel = (T, s, col, al, R) => { const a = chan(T, "str", s); if (a == null) return; g.save(); g.translate(W / 2, 78); g.rotate(-a * Math.PI / 180); g.globalAlpha = al; g.strokeStyle = col; g.lineCap = g.lineJoin = "round"; g.lineWidth = 6; g.beginPath(); g.moveTo(-R * .62, -R * .72); g.lineTo(R * .62, -R * .72); g.bezierCurveTo(R * 1.12, -R * .72, R * 1.12, R * .55, R * .6, R * .72); g.moveTo(-R * .62, -R * .72); g.bezierCurveTo(-R * 1.12, -R * .72, -R * 1.12, R * .55, -R * .6, R * .72); g.stroke(); g.lineWidth = 3; g.beginPath(); g.moveTo(-R * .9, 0); g.lineTo(-R * .42, 0); g.moveTo(R * .9, 0); g.lineTo(R * .42, 0); g.stroke(); if (al === 1) { g.fillStyle = "#16142a"; rr(g, -R * .46, -R * .36, R * .92, R * .72, 6); g.fill(); g.strokeStyle = rgba(col, .6); g.lineWidth = 1.4; g.stroke(); g.fillStyle = col; rr(g, -2, -R * .36 - 1, 4, 7, 2); g.fill(); } g.restore(); };
    const R = clamp(W * .095, 26, 38); wheel(B, this.sb, COL.ref, .45, R); wheel(A, this.sa, COL.you, 1, R);
    // écart : une barre qui penche du côté de celui qui est devant
    const ta = chan(A, "t", this.sa), tb = B && chan(B, "t", this.sa); if (ta != null && tb != null) { const d = ta - tb, mx = Math.max(.5, Math.abs((A.time || 0) - (B.time || 0)) * 1.15), L = W - 8, x = W / 2, w = clamp(Math.abs(d) / mx, 0, 1) * L / 2, col = d > 0 ? COL.loss : COL.gain; g.fillStyle = "rgba(255,255,255,.07)"; rr(g, 4, 131, L, 7, 3.5); g.fill(); if (w > 1) { const G = g.createLinearGradient(x, 0, d > 0 ? x + w : x - w, 0); G.addColorStop(0, rgba(col, .15)); G.addColorStop(1, col); g.fillStyle = G; g.fillRect(d > 0 ? x : x - w, 131, w, 7); g.fillStyle = col; g.beginPath(); g.arc(d > 0 ? x + w : x - w, 134.5, 5, 0, 7); g.fill(); } g.fillStyle = COL.line2; g.fillRect(x - .5, 127, 1, 15); g.textAlign = "center"; g.font = DF(15); g.fillStyle = Math.abs(d) < .005 ? COL.ink2 : d > 0 ? "#f0956d" : "#7db7f5"; g.fillText(sf(d, 2) + " s", clamp(d > 0 ? x + w : x - w, 34, W - 34), 161); }
  }
}

/* ---------- profil de pilotage ---------- */
class Radar {
  constructor(host, axes, anim) { this.ax = axes; this.c = h("canvas", { role: "img", "aria-label": "Profil : " + axes.map(a => a.name + " " + a.score).join(", ") }); this.box = h("div", { class: "mapbox" }, this.c); host.append(this.box); this.c.style.cursor = "default"; this.p = anim ? 0 : 1; new ResizeObserver(() => this.draw()).observe(this.box); if (anim) tween(1100, x => { this.p = x; this.draw(); }); }
  draw() {
    const W = this.box.clientWidth, H = clamp(W * .78, 260, 400); if (W < 80) return; const g = fitCanvas(this.c, W, H), n = this.ax.length, R = Math.min(H / 2 - 34, W / 2 - 126), cx = W / 2, cy = H / 2, P = (i, r) => { const a = -Math.PI / 2 + i * 2 * Math.PI / n; return [cx + Math.cos(a) * r, cy + Math.sin(a) * r]; };
    for (const q of [25, 50, 75, 100]) { g.beginPath(); for (let i = 0; i <= n; i++) g.lineTo(...P(i % n, R * q / 100)); g.closePath(); if (q === 100) { const f = g.createRadialGradient(cx, cy, 0, cx, cy, R); f.addColorStop(0, "rgba(165,120,240,.02)"); f.addColorStop(1, "rgba(165,120,240,.08)"); g.fillStyle = f; g.fill(); } g.strokeStyle = q === 100 ? COL.line2 : COL.line; g.lineWidth = 1; g.stroke(); }
    const pt = this.ax.map((a, i) => P(i, R * a.score / 100 * clamp(this.p * 1.5 - i / n * .5, 0, 1))); const path = () => { g.beginPath(); pt.forEach(q => g.lineTo(...q)); g.closePath(); }; path(); const f = g.createRadialGradient(cx, cy, 0, cx, cy, R); f.addColorStop(0, "rgba(165,120,240,.05)"); f.addColorStop(1, "rgba(165,120,240,.5)"); g.fillStyle = f; g.fill(); g.lineJoin = "round"; for (const [w, a] of [[9, .1], [5, .2], [2, 1]]) { path(); g.lineWidth = w; g.strokeStyle = rgba(COL.you, a); g.stroke(); }
    g.font = '600 12.5px "Space Grotesk","Bahnschrift","Segoe UI",sans-serif'; this.ax.forEach((a, i) => { g.fillStyle = COL.card; g.beginPath(); g.arc(...pt[i], 5.5, 0, 7); g.fill(); g.fillStyle = "#d4b8f8"; g.beginPath(); g.arc(...pt[i], 3.6, 0, 7); g.fill(); const [x, y] = P(i, R + 15), c = Math.cos(-Math.PI / 2 + i * 2 * Math.PI / n); g.textAlign = Math.abs(c) < .2 ? "center" : c > 0 ? "left" : "right"; g.fillStyle = COL.ink2; g.fillText(a.name, x, y + (i === 0 ? -4 : 4) + (Math.abs(c) < .2 && i ? 8 : 0)); });
  }
}
