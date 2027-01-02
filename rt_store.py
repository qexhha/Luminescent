# -*- coding: utf-8 -*-
"""RaceTrace, partie 3 : les séances sur le disque, les pistes, les références, les imports.

Dossiers (dans %APPDATA%\\Luminescent\\racetrace) :
  sessions/<id>/   session.json, lap_001.npz…, rivals.json, report.json (cache)
  tracks/          une piste par circuit : ligne de base, bords, virages, noms choisis
Les fichiers du jeu (.duckdb, résultats .xml) sont seulement lus, jamais modifiés ni déplacés.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np

import rt_core as C
import rt_rec as R
import rt_setup as P

STORE = 3                             # version des fichiers de cache


def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(p: Path, data, indent=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent, default=_plain,
                              separators=None if indent else (",", ":")), "utf-8")
    os.replace(tmp, p)


def _plain(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (set, tuple)):
        return list(o)
    raise TypeError(type(o).__name__)


def clean_nan(o):
    """NaN et infinis interdits en JSON : remplacés par null."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: clean_nan(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean_nan(v) for v in o]
    if isinstance(o, np.generic):
        return clean_nan(o.item())
    return o


def car_key(meta: dict) -> str:
    """Même voiture d'une séance à l'autre, quelle que soit la livrée."""
    m = (meta.get("model") or "").strip()
    if not m:
        m = re.sub(r"\s*(#\d+.*|:\w+.*|\d{4}.*)$", "", meta.get("car", "")).strip()
    return f"{class_name(meta.get('cls', ''))}|{m.lower()}"


def class_name(c: str) -> str:
    u = (c or "").upper().replace("_", " ").strip()
    if "GT3" in u:
        return "LMGT3"
    if "HYPER" in u or u in ("HY", "LMH", "LMDH"):
        return "Hypercar"
    if "GTE" in u:
        return "LMGTE"
    for k in ("LMP2", "LMP3"):
        if k in u:
            return k
    return c or ""


def is_wet(cond: dict) -> bool:
    return bool((cond.get("wet") or 0) > 0.12)


class Store:
    def __init__(self, root: Path, assets: Path | None = None, log=None):
        self.root = Path(root)
        self.sess = self.root / "sessions"
        self.trk = self.root / "tracks"
        for d in (self.sess, self.trk):
            d.mkdir(parents=True, exist_ok=True)
        self.assets = Path(assets) if assets else None
        self.log = log or (lambda *a: None)
        self.lock = threading.RLock()
        self._mem = {}                       # séance préparée la plus récente (évite de tout relire)
        self._meta = {}                      # id -> (mtime, meta)
        self._tracks = {}
        self._keys = {}
        self.game_dir = None                 # dossier « Le Mans Ultimate »
        self._results = None

    def tkey(self, name: str, length: float) -> str:
        """Clé d'un circuit. Même nom et longueur à 1 % près : même piste (le fichier du jeu donne
        une longueur un peu plus courte que la mémoire partagée)."""
        length = float(length or 0)
        memo = (name, round(length, 1))
        k = self._keys.get(memo)
        if k:
            return k
        sl = R.slug(name)
        p = self.trk / "index.json"
        idx = _read_json(p, {}) or {}
        for key, (s, L) in idx.items():
            if s == sl and (not length or not L or abs(L - length) <= 0.01 * max(L, length)):
                self._keys[memo] = key
                return key
        key = f"{sl}-{int(round(length / 10.0))}" if length else sl
        idx[key] = [sl, length]
        _write_json(p, idx, indent=1)
        self._keys[memo] = key
        return key

    # --- réglages propres à RaceTrace ---
    def prefs(self) -> dict:
        return _read_json(self.root / "prefs.json", {}) or {}

    def set_pref(self, path: str, value):
        with self.lock:
            p = self.prefs()
            d = p
            *head, last = path.split("/")
            for k in head:
                d = d.setdefault(k, {})
            if value is None:
                d.pop(last, None)
            else:
                d[last] = value
            _write_json(self.root / "prefs.json", p, indent=1)

    # --- séances ---
    def meta(self, sid: str) -> dict | None:
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,90}", sid or ""):
            return None
        p = self.sess / sid / "session.json"
        try:
            mt = p.stat().st_mtime_ns
        except OSError:
            return None
        c = self._meta.get(sid)
        if c and c[0] == mt:
            return c[1]
        m = _read_json(p)
        if isinstance(m, dict) and isinstance(m.get("laps"), list):
            self._meta[sid] = (mt, m)
            return m
        return None

    def _path(self, sid: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,90}", sid or ""):
            raise KeyError(sid)
        d = self.sess / sid
        if not d.is_dir():
            raise KeyError(sid)
        return d

    def sessions(self) -> list:
        out = []
        for d in self.sess.iterdir():
            m = self.meta(d.name) if d.is_dir() else None
            if not m or not m["laps"]:
                continue
            good = [x for x in m["laps"] if x.get("time") and x.get("complete") and not x.get("pit")]
            val = [x for x in good if x.get("valid")]
            bst = min((x["time"] for x in (val or good)), default=None)
            out.append({"id": d.name, "when": m.get("when"), "created": m.get("created", 0), "track": m["track"],
                        "tkey": self.tkey(m["track"], m.get("length", 0)), "car": m.get("car"),
                        "model": m.get("model") or m.get("car"), "cls": class_name(m.get("cls", "")),
                        "ckey": car_key(m), "session": m.get("session"), "laps": len(m["laps"]), "good": len(good),
                        "valid": len(val), "best": bst, "source": m.get("source"), "online": m.get("online"),
                        "guest": m.get("guest") or "", "wet": is_wet((m["laps"][-1].get("cond") or {})), "done": m.get("done", True)})
        out.sort(key=lambda s: -s["created"])
        return out

    def delete(self, sid: str):
        with self.lock:
            d = self._path(sid)
            self._mem.pop(sid, None)
            self._meta.pop(sid, None)
            shutil.rmtree(d)

    def size(self) -> int:
        return sum(f.stat().st_size for f in self.root.rglob("*") if f.is_file())

    # --- piste ---
    def track(self, name: str, length: float):
        key = self.tkey(name, length)
        if key in self._tracks:
            return self._tracks[key]
        p = self.trk / (key + ".json")
        j = _read_json(p)
        if not j or j.get("store") != STORE or not (self.trk / (key + ".npz")).is_file():
            return None
        with np.load(self.trk / (key + ".npz")) as z:
            d = {k: z[k] for k in z.files}
        d["name"], d["L"] = j["name"], j["L"]
        t = C.Track.restore(d, j["corners"], {})
        t.key, t.rev, t.frame, t.sign, t.base = key, j["rev"], j["frame"], j.get("sign"), j.get("base")
        self._apply_names(t)
        self._tracks[key] = t
        return t

    def _apply_names(self, t):
        """Les noms choisis sont rangés par position sur la piste : ils survivent à un recalcul."""
        t.names = {}
        for s, nm in ((self.prefs().get("corners") or {}).get(t.key) or {}).items():
            k = min(t.corners, key=lambda c: abs(c["ap"] - float(s)), default=None)
            if k is not None and abs(k["ap"] - float(s)) < 45:
                t.names[str(k["n"])] = nm

    def rename_corner(self, sid: str, i: int, name: str):
        m = self.meta(sid)
        t = self.track(m["track"], m.get("length", 0)) if m else None
        if t is None or not 0 <= i < len(t.corners):
            raise KeyError("virage")
        ap = t.corners[i]["ap"]
        with self.lock:
            p = self.prefs()
            d = p.setdefault("corners", {}).setdefault(t.key, {})
            for k in [k for k in d if abs(float(k) - ap) < 45]:
                d.pop(k)
            name = re.sub(r"[\x00-\x1f<>]", "", name or "").strip()[:28]
            if name:
                d[f"{ap:.0f}"] = name
            _write_json(self.root / "prefs.json", p, indent=1)
            self._apply_names(t)
            self._drop_reports(t.key)

    def _drop_reports(self, tkey: str):
        for s in self.sessions():
            if s["tkey"] == tkey:
                for f in (self.sess / s["id"]).glob("report*.json"):
                    f.unlink(missing_ok=True)

    def _save_track(self, t):
        d = t.dump()
        np.savez_compressed(self.trk / (t.key + ".npz"), **{k: np.asarray(d[k], np.float32) if k in ("eL", "eR") else d[k]
                                                            for k in ("x", "y", "eL", "eR") if d[k] is not None})
        _write_json(self.trk / (t.key + ".json"), {
            "store": STORE, "name": t.name, "L": t.L, "rev": t.rev, "frame": t.frame, "sign": t.sign,
            "base": t.base, "corners": t.corners})
        self._tracks[t.key] = t

    def _ensure_track(self, meta: dict, laps: list, sid: str):
        """Piste existante, ou créée, ou refaite si ce tour-ci est nettement meilleur que sa base."""
        name, length = meta["track"], float(meta.get("length") or 0)
        frame = "gps" if meta.get("source") == "lmu" else "shm"
        t = self.track(name, length)
        cand = [lp for lp in laps if C.usable_base(lp, length)]
        better = False
        if t is not None and cand and t.base:
            b = min(cand, key=lambda lp: (not lp.meta.get("valid"), lp.meta["time"]))
            better = (b.meta.get("valid") or not t.base.get("valid")) and b.meta["time"] < t.base["time"] * 0.985
        if t is not None and t.frame == "gps" and frame == "shm" and cand:
            better = True                        # coordonnées exactes du jeu : préférées au GPS
        if t is None or (better and (frame == "shm" or t.frame == "gps")):
            n = C.build_track(name, length, laps)
            if n is None:
                return t
            b = min(cand, key=lambda lp: (not lp.meta.get("valid"), lp.meta["time"]))
            n.key = self.tkey(name, length)
            n.rev = (t.rev if t else 0) + 1
            n.frame, n.sign = frame, None
            n.base = {"sid": sid, "n": b.meta["n"], "time": b.meta["time"], "valid": bool(b.meta.get("valid"))}
            self._apply_names(n)
            t = n
            t.fresh = True
        return t

    @staticmethod
    def _align(laps, tr):
        """Fichier du jeu : les positions GPS sont recalées (rotation, translation) sur la piste connue."""
        src = [lp for lp in laps if C.usable_base(lp, tr.L)]
        if not src:
            return False
        grid = np.arange(0, tr.L, 20.0)
        P, Q = [], []
        for lp in src[:6]:
            h = lp.hint(tr.L)
            o = np.maximum.accumulate(h)
            P.append(np.c_[np.interp(grid, o, lp.f["x"]), np.interp(grid, o, lp.f["y"])])
            k = np.rint(grid / tr.ds).astype(int) % tr.N
            Q.append(np.c_[tr.x[k], tr.y[k]])
        P, Q = np.vstack(P), np.vstack(Q)
        shift = 0.0
        for _ in range(3):
            pc, qc = P.mean(0), Q.mean(0)
            U, S, Vt = np.linalg.svd((P - pc).T @ (Q - qc))
            M = (U @ Vt).T                       # rotation, ou symétrie si le repère est inversé
            sc = S.sum() / ((P - pc) ** 2).sum()
            fit = (P - pc) @ M.T * sc + qc
            err = np.hypot(*(fit - Q).T)
            ok = err < max(3.0, 2.5 * np.median(err))
            shift = float(np.median(err))
            P, Q = P[ok], Q[ok]
        if shift > 12:
            return False
        A, b = M * sc, qc - (M * sc) @ pc
        # affinage : chaque point est ramené sur la ligne de base, en ne comptant que l'écart latéral
        pts = np.vstack([np.c_[lp.f["x"], lp.f["y"]][:: max(1, len(lp.t) // 1500)] for lp in src[:6]])
        hnt = np.concatenate([np.maximum.accumulate(lp.hint(tr.L))[:: max(1, len(lp.t) // 1500)] for lp in src[:6]])
        for _ in range(8):
            xy = pts @ A.T + b
            st, n = tr.project(xy[:, 0], xy[:, 1], hnt)
            j = np.rint(st / tr.ds).astype(int) % tr.N
            nx, ny = -np.sin(tr.psi[j]), np.cos(tr.psi[j])
            cx, cy = xy[:, 0].mean(), xy[:, 1].mean()
            dx, dy = xy[:, 0] - cx, xy[:, 1] - cy
            J = np.c_[nx, ny, -dy * nx + dx * ny, dx * nx + dy * ny]      # translation, rotation, échelle
            w = 1 / np.maximum(1, np.abs(n) / 1.0)
            q = np.linalg.lstsq(J * w[:, None], -n * w, rcond=None)[0]
            co, si = math.cos(q[2]), math.sin(q[2])
            D = np.array([[co, -si], [si, co]]) * (1 + q[3])
            c0 = np.array([cx, cy])
            A, b = D @ A, D @ (b - c0) + c0 + q[:2]
            if np.hypot(q[0], q[1]) < 0.005 and abs(q[2]) < 1e-6:
                break
        for lp in laps:
            xy = np.c_[lp.f["x"], lp.f["y"]] @ A.T + b
            lp.f["x"], lp.f["y"] = xy[:, 0], xy[:, 1]
        return True

    # --- chargement et rapport ---
    def _load(self, sid: str):
        """Séance prête à analyser (gardée en mémoire tant qu'on la regarde)."""
        d = self._path(sid)
        m = self.meta(sid)
        if m is None:
            raise KeyError(sid)
        sig = (len(m["laps"]), m.get("done"))
        c = self._mem.get(sid)
        if c and c["sig"] == sig and c["rev"] == getattr(self._tracks.get(c["tr"].key if c["tr"] else ""), "rev", None):
            return c
        laps = []
        for q in m["laps"]:
            try:
                f, s, sc, _ = R.load_lap(d / q["file"])
                if len(f.get("t", ())) > 50:
                    laps.append(C.Lap(f, s, sc, q))
            except Exception as exc:
                self.log("RaceTrace : tour illisible %s/%s (%s)", sid, q.get("file"), exc)
        if not laps:
            raise ValueError("Cette séance ne contient aucun tour lisible.")
        car, sg = C.prepare(laps, m.get("wheel_deg", 0))
        tr = self._ensure_track(m, laps, sid)
        if tr is not None:
            if m.get("source") == "lmu" and tr.base and tr.base.get("sid") != sid:
                self._align(laps, tr)
            for lp in laps:
                C.place(lp, tr)
                C._mono(lp, tr)
            ok = [lp for lp in laps if lp.ok]
            if tr.sign is None and len(ok) >= 2:
                tr.sign = C.lateral_sign(ok, tr)
                tr.fresh = tr.sign is not None or getattr(tr, "fresh", False)
            if getattr(tr, "fresh", False) or tr.eL is None:
                C.learn_edges(tr, ok or laps, tr.sign)
                tr.fresh = False
                self._save_track(tr)
        c = {"sid": sid, "sig": sig, "laps": laps, "car": car, "tr": tr, "meta": m, "rev": getattr(tr, "rev", None), "at": time.time()}
        self._mem[sid] = c
        for k in sorted(self._mem, key=lambda k: self._mem[k]["at"])[:-2]:
            self._mem.pop(k)
        return c

    def forget(self):
        """Libère la mémoire (page fermée)."""
        with self.lock:
            self._mem.clear()

    def pb(self, meta: dict, any_car: bool = False) -> dict | None:
        """Ton meilleur tour enregistré sur cette piste, même voiture, même état de piste."""
        tk, ck = self.tkey(meta["track"], meta.get("length", 0)), car_key(meta)
        wet = is_wet((meta["laps"][-1].get("cond") or {})) if meta["laps"] else False
        best = None
        for s in self.sessions():
            if s["tkey"] != tk or (not any_car and s["ckey"] != ck) or s["guest"] \
                    or (s["source"] == "demo") != (meta.get("source") == "demo"):
                continue
            for q in self.meta(s["id"])["laps"]:
                if q.get("valid") and q.get("complete") and q.get("time") and not q.get("pit") \
                        and is_wet(q.get("cond") or {}) == wet and (best is None or q["time"] < best["time"]):
                    best = {"sid": s["id"], "n": q["n"], "time": q["time"], "when": s["when"]}
        return best

    def _ref(self, c, key: str | None):
        """Référence demandée : « sid:n », « rival » exclu (voir compare), ou ton record."""
        m, tr = c["meta"], c["tr"]
        sid = c["sid"]
        pb = None
        if not key or key == "pb":
            pb = self.pb(m)
            if pb is None:
                return None
            key = f"{pb['sid']}:{pb['n']}"
        rs, _, rn = key.rpartition(":")
        n = int(rn)
        if rs == sid:
            lp = next((x for x in c["laps"] if x.meta["n"] == n), None)
            if lp is None or not lp.ok:
                return None
            lab = "ton record, fait dans cette séance" if pb else f"ton tour {n}"
            return C.Ref(lp, tr, lab, True, key)
        rm = self.meta(rs)
        if rm is None or self.tkey(rm["track"], rm.get("length", 0)) != tr.key:
            return None
        q = next((x for x in rm["laps"] if x["n"] == n), None)
        if q is None:
            return None
        f, s, sc, _ = R.load_lap(self.sess / rs / q["file"])
        lp = C.Lap(f, s, sc, q)
        C.prepare([lp], rm.get("wheel_deg", 0), c["car"] if car_key(rm) == car_key(m) else None)
        if rm.get("source") == "lmu" and not (tr.base and tr.base.get("sid") == rs):
            others = []
            for q2 in rm["laps"]:
                if q2["n"] != n and q2.get("complete") and len(others) < 3:
                    f2, s2, sc2, _ = R.load_lap(self.sess / rs / q2["file"])
                    others.append(C.Lap(f2, s2, sc2, q2))
            self._align([lp] + others, tr)
        C.place(lp, tr)
        C._mono(lp, tr)
        if not lp.ok:
            return None
        other = bool(rm.get("guest"))
        who = rm.get("guest")
        lab = f"le tour de {who}" if other else ("ton record" if pb else "ton tour") + f" du {rm.get('when', '')[:10]}"
        return C.Ref(lp, tr, lab, not other, key)

    def report(self, sid: str, ref: str | None = None) -> dict:
        with self.lock:
            m = self.meta(sid)
            if m is None:
                raise KeyError(sid)
            pbk = None
            if not ref or ref == "pb":
                p = self.pb(m)
                pbk = f"{p['sid']}:{p['n']}:{p['time']}" if p else "-"
            cache = self.sess / sid / "report.json"
            tk = self.track(m["track"], m.get("length", 0))
            stamp = {"v": [STORE, C.ENGINE], "n": len(m["laps"]), "done": m.get("done"), "ref": pbk, "rev": tk.rev if tk else None}
            if pbk is not None:
                j = _read_json(cache)
                if j and j.get("stamp") == stamp:
                    return j
            c = self._load(sid)
            tr = c["tr"]
            if tr is None or not tr.corners:
                return {"stamp": stamp, "id": sid, "meta": light(m), "empty":
                        "Il manque un tour complet sur ce circuit : boucle au moins un tour sans passer par les stands, "
                        "la carte et l'analyse apparaissent ensuite."}
            rf = self._ref(c, ref)
            res = C.analyse(c["laps"], tr, c["car"], rf, m)
            res["id"], res["meta"] = sid, light(m)
            res["pb"] = self.pb(m)
            res["level"] = self.level(m, res.get("best_time"))
            res["goal"] = self.goal(m, res)
            res["has_rivals"] = (self.sess / sid / "rivals.json").is_file()
            stamp["rev"] = tr.rev
            res["stamp"] = stamp
            res = clean_nan(res)
            if pbk is not None:
                _write_json(cache, res)
            return res

    # --- courbes ---
    def traces(self, sid: str, n: int, ref_sid: str | None = None) -> dict:
        """Courbes d'un tour, sur la grille de la piste (allégée pour l'affichage)."""
        with self.lock:
            base = self._load(ref_sid or sid)
            tr = base["tr"]
            if tr is None:
                raise ValueError("Piste inconnue.")
            if ref_sid and ref_sid != sid:
                rf = self._ref(base, f"{sid}:{n}")
                if rf is None:
                    raise KeyError(f"{sid}:{n}")
                lp = rf.lp
            else:
                lp = next((x for x in base["laps"] if x.meta["n"] == int(n)), None)
                if lp is None:
                    raise KeyError(n)
            g = C.grid_traces(lp, tr)
            st = step_for(tr)
            idx = np.arange(0, tr.N, st)
            dec = {"t": 3, "v": 1, "thr": 0, "brk": 0, "n": 2, "x": 2, "y": 2, "str": 1, "ay": 2, "ax": 2, "use": 0,
                   "gear": 0, "abs": 0, "tc": 0, "rpm": 0, "beta": 1, "tail": 1, "us": 0, "lock": 0, "spin": 0}
            out = {k: [None if not math.isfinite(x) else (int(x) if dec[k] == 0 else round(float(x), dec[k])) for x in
                       (np.rint(a[idx]) if dec[k] == 0 else a[idx])] for k, a in g.items()}
            return {"n": int(n), "sid": sid, "ds": st * tr.ds, "time": lp.meta.get("time"), "c": out}

    def map(self, sid: str) -> dict:
        with self.lock:
            tr = self._load(sid)["tr"]
            if tr is None:
                raise ValueError("Piste inconnue.")
            st = step_for(tr)
            i = np.arange(0, tr.N, st)
            nx, ny = -np.sin(tr.psi), np.cos(tr.psi)
            eL = tr.eL if tr.eL is not None else np.full(tr.N, 4.0)
            eR = tr.eR if tr.eR is not None else np.full(tr.N, -4.0)

            def rd(a):
                return np.round(a[i], 2).tolist()
            return {"ds": st * tr.ds, "L": tr.L, "x": rd(tr.x), "y": rd(tr.y), "lx": rd(tr.x + nx * eL), "ly": rd(tr.y + ny * eL),
                    "rx": rd(tr.x + nx * eR), "ry": rd(tr.y + ny * eR)}

    # --- niveau, objectif, progression ---
    def reference(self) -> dict:
        if not hasattr(self, "_reftab"):
            self._reftab = (_read_json(self.assets / "reference_lmgt3.json") if self.assets else None) or {"rows": [], "tiers": []}
        return self._reftab

    def level(self, meta: dict, best) -> dict | None:
        tab = self.reference()
        if class_name(meta.get("cls", "")) != tab.get("cls"):
            return None
        nm = (meta["track"] + " " + str(meta.get("layout") or "")).lower()
        rows = [r for r in tab["rows"] if any(w in nm for w in r["words"])]
        if not rows:
            return None
        tk = self.tkey(meta["track"], meta.get("length", 0))
        chosen = (self.prefs().get("level") or {}).get(tk)
        row = next((r for r in rows if r["name"] == chosen), None)
        sure = row is not None or len(rows) == 1
        L = float(meta.get("length") or 0)
        if row is None and len(rows) > 1:
            hit = [r for r in rows if r["var"] and all(w in nm for w in r["var"].replace("curvagrande", "curva").split())]
            byl = [r for r in rows if r.get("len") and L and abs(r["len"] - L) < 0.03 * L]
            pick = hit or byl
            row = max(pick, key=lambda r: len(r["var"])) if pick else rows[0]
            sure = bool(pick)
        row = row or rows[0]
        t = row["t"]
        out = {"row": row["name"], "options": [r["name"] for r in rows], "sure": sure, "times": t, "tiers": tab["tiers"], "source": tab["source"]}
        if best:
            k = next((i for i in range(1, len(t)) if best <= t[i]), None)
            out["pct"] = round(100 * best / t[1], 1)
            out["tier"] = tab["tiers"][k] if k else "au-delà du dernier palier"
            nx = (k - 1) if k and k > 1 else (len(t) - 1 if k is None else None)
            out["next"] = {"name": tab["tiers"][nx], "time": t[nx], "gap": round(best - t[nx], 3)} if nx else None
        return out

    def goal(self, meta: dict, res: dict) -> dict | None:
        tk = self.tkey(meta["track"], meta.get("length", 0))
        k = f"{tk}|{class_name(meta.get('cls', ''))}"
        g = (self.prefs().get("goals") or {}).get(k)
        mine = g is not None
        if g is None:
            nx = (res.get("level") or {}).get("next")
            g = nx["time"] if nx else None
        if g is None or not res.get("best_time"):
            return None
        gap = res["best_time"] - g
        picks, acc = [], 0.0
        for p in res.get("priorities", []):
            if acc >= max(gap, 0) and picks:
                break
            picks.append({"c": p["c"], "label": p["label"], "gain": p["gain"]})
            acc += p["gain"]
        return {"time": g, "mine": mine, "gap": round(gap, 3), "picks": picks if gap > 0 else [], "covered": round(acc, 3)}

    def set_goal(self, sid: str, t):
        m = self.meta(sid)
        tk = self.tkey(m["track"], m.get("length", 0))
        self.set_pref(f"goals/{tk}|{class_name(m.get('cls', ''))}", float(t) if t else None)
        (self.sess / sid / "report.json").unlink(missing_ok=True)

    def set_level_row(self, sid: str, name: str):
        m = self.meta(sid)
        self.set_pref(f"level/{self.tkey(m['track'], m.get('length', 0))}", name)
        for f in self.sess.glob("*/report.json"):
            f.unlink(missing_ok=True)

    def progress(self, sid: str) -> dict:
        """Toutes tes séances sur ce circuit avec cette voiture, dans l'ordre."""
        m = self.meta(sid)
        if m is None:
            raise KeyError(sid)
        tk, ck = self.tkey(m["track"], m.get("length", 0)), car_key(m)
        rows, todo, t0 = [], 0, time.monotonic()
        for s in sorted(self.sessions(), key=lambda s: s["created"])[-60:]:
            if s["tkey"] != tk or s["ckey"] != ck or s["guest"] or (s["source"] == "demo") != (m.get("source") == "demo"):
                continue
            q = self.meta(s["id"])
            ts = sorted(x["time"] for x in q["laps"] if x.get("valid") and x.get("complete") and x.get("time") and not x.get("pit"))
            if not ts:
                continue
            row = {"id": s["id"], "when": s["when"], "session": s["session"], "best": ts[0], "n": len(ts),
                   "median": round(float(np.median([t for t in ts if t < ts[0] * 1.07])), 3), "wet": s["wet"], "online": s["online"]}
            j = _read_json(self.sess / s["id"] / "report.json")
            if not j or (j.get("stamp") or {}).get("v") != [STORE, C.ENGINE]:
                j = None
                if time.monotonic() - t0 < 0.8:          # analyses manquantes : quelques-unes par appel
                    try:
                        j = self.report(s["id"])
                    except Exception as exc:
                        self.log("RaceTrace, %s : %s", s["id"], exc)
                else:
                    todo += 1
            if j and j.get("style"):
                row["style"] = {a["k"]: a["score"] for a in j["style"]["axes"]}
                row["theo"] = j.get("theo")
                by = (j.get("events") or {}).get("by") or {}
                row["inc"] = round(sum(b["n"] for k, b in by.items() if k != "tl") / max(1, j.get("count") or 1), 2)
                row["std"] = j.get("std")
            rows.append(row)
        return {"rows": rows, "todo": todo, "track": m["track"], "car": m.get("model") or m.get("car")}

    # --- réglages (setup) ---
    def setups(self, sid: str, reader=None) -> dict:
        """Tous tes tours sur ce circuit avec cette voiture, rangés par réglage, et le prochain changement à essayer."""
        m = self.meta(sid)
        if m is None:
            raise KeyError(sid)
        tk, ck, demo = self.tkey(m["track"], m.get("length", 0)), car_key(m), m.get("source") == "demo"
        wet = is_wet((m["laps"][-1].get("cond") or {})) if m["laps"] else False
        laps, infos, todo, opt, t0 = [], {}, 0, None, time.monotonic()
        for s in sorted(self.sessions(), key=lambda s: s["created"])[-60:]:
            if s["tkey"] != tk or s["ckey"] != ck or s["guest"] or (s["source"] == "demo") != demo:
                continue
            j = _read_json(self.sess / s["id"] / "report.json")
            if not j or (j.get("stamp") or {}).get("v") != [STORE, C.ENGINE] or (j["stamp"].get("n") != s["laps"]):
                j = None
                if s["id"] == sid or time.monotonic() - t0 < 0.8:
                    try:
                        j = self.report(s["id"])
                    except Exception as exc:
                        self.log("RaceTrace, %s : %s", s["id"], exc)
                else:
                    todo += 1
            if not j or j.get("empty"):
                continue
            for fp, q in (_read_json(self.sess / s["id"] / "setups.json", {}) or {}).items():
                infos[fp] = q
            ty = j.get("tyres") or {}
            opt = ty.get("opt") or opt
            tw = {r["n"]: r["w"] for r in ty.get("laps") or []}
            for q in j["laps"]:
                c = q.get("cond") or {}
                if not q.get("ok") or q.get("pit") or is_wet(c) != wet:
                    continue
                laps.append({"sid": s["id"], "at": s["created"] + q["n"], "n": q["n"], "time": q["time"], "setup": q.get("setup"),
                             "bal": q.get("bal"), "events": q["events"], "tyres": tw.get(q["n"]), "road": c.get("road"),
                             "clean": bool(q.get("valid")) and not (q.get("yellow") or 0) > 0.05
                             and not any(e["kind"] in C.DRAMA for e in q["events"])})
        mine = {round(q["time"], 2) for q in laps if not q["sid"].endswith("_lmu")}      # même tour vu par Orbit et par le jeu
        laps = [q for q in laps if not (q["sid"].endswith("_lmu") and round(q["time"], 2) in mine)]
        top = min((q["time"] for q in laps if q["clean"]), default=None)
        for q in laps:
            q["clean"] = q["clean"] and q["time"] < top * 1.04
        cur = next((x.get("setup") for x in reversed(m["laps"]) if x.get("setup")), None)
        res = P.study(laps, infos, cur, opt)
        res.update(todo=todo, wet=wet, track=m["track"], car=m.get("model") or m.get("car"),
                   dots=[[q["setup"] or "", q["time"], q["clean"], q["sid"], q["n"]] for q in laps][-400:])
        res["loaded"] = None
        if reader is not None and not demo:
            try:
                s = reader.current(m["track"])
            except Exception as exc:
                self.log("RaceTrace, réglage chargé : %s", exc)
                s = None
            old = infos.get(cur or "") or {}
            # un réglage chargé au garage mais pas encore roulé, pour la même voiture
            if s and s["fp"] != cur and old.get("vals") and s.get("car") and s["car"] == old.get("car"):
                res["loaded"] = {"title": P.title(s), "changes": P.diff(old["vals"], s["vals"])[:12]}
        return res

    # --- adversaires ---
    def rivals(self, sid: str) -> dict:
        m = self.meta(sid)
        if m is None:
            raise KeyError(sid)
        rows = _read_json(self._path(sid) / "rivals.json", []) or []
        out = []
        for i, r in enumerate(rows):
            laps = sorted(r.get("laps") or [])
            out.append({"i": i, "name": r["name"], "veh": r["veh"], "cls": class_name(r["cls"]), "time": r["time"], "s1": r["s1"],
                        "s2": r["s2"], "s3": r["s3"], "player": r.get("player"), "n": len(laps),
                        "median": round(float(np.median(laps)), 3) if laps else None, "trace": len(r.get("t") or []) > 60})
        return {"rows": out, "cls": class_name(m.get("cls", ""))}

    def rival_trace(self, sid: str, i: int) -> dict:
        """Tour d'un adversaire : temps, vitesse et ligne (5 mesures par seconde, pas de pédales)."""
        with self.lock:
            c = self._load(sid)
            tr = c["tr"]
            rows = _read_json(self._path(sid) / "rivals.json", []) or []
            r = rows[int(i)]
            s, t, v, n = (np.asarray(r[k], float) for k in ("s", "t", "v", "n"))
            if len(s) < 60 or tr is None:
                raise ValueError("Trace trop courte.")
            s = s.copy()
            s[(s > 0.85 * tr.L) & (t < 0.25 * r["time"])] -= tr.L
            s[(s < 0.15 * tr.L) & (t > 0.75 * r["time"])] += tr.L
            o = np.r_[True, np.diff(np.maximum.accumulate(s)) > 0.5]
            s, t, v, n = s[o], t[o], v[o], n[o]
            # le score arrive avec un léger retard : on recale le départ sur la ligne
            t = t - float(np.interp(0.0, s, t)) if s[0] < 0 < s[-1] else t
            st = step_for(tr)
            g = np.arange(0, tr.N, st) * tr.ds
            # intégration : temps cohérent avec la vitesse entre deux mesures
            T = np.interp(g, np.r_[0, s[s > 0], tr.L], np.r_[0, t[s > 0], r["time"]])
            V = np.interp(g, s, v) * 3.6
            lat = np.interp(g, s, n)
            off = self._centre(c, g)
            line = C.smooth(lat * (tr.sign or -1.0) - off, int(45 / (st * tr.ds))) if off is not None else None
            out = {"t": [round(float(x), 3) for x in T], "v": [round(float(x), 1) for x in V]}
            if line is not None:
                out["n"] = [round(float(x), 2) for x in line]
                k = np.rint(g / tr.ds).astype(int) % tr.N
                out["x"] = [round(float(x), 2) for x in tr.x[k] - np.sin(tr.psi[k]) * line]
                out["y"] = [round(float(x), 2) for x in tr.y[k] + np.cos(tr.psi[k]) * line]
            z = []
            for i_, cc in enumerate(tr.corners):
                a, b = (float(np.interp(q, np.r_[g, tr.L], np.r_[T, r["time"]])) for q in (cc["z0"], cc["z1"]))
                d = b - a
                if i_ == len(tr.corners) - 1:
                    d += float(np.interp(tr.corners[0]["z0"], g, T))
                z.append(round(d, 3))
            return {"name": r["name"], "veh": r["veh"], "time": r["time"], "ds": st * tr.ds, "c": out, "z": z, "rival": True}

    @staticmethod
    def _centre(c, g):
        """Écart entre la ligne centrale du jeu et notre ligne de base, appris sur tes tours."""
        tr, acc = c["tr"], []
        sg = tr.sign or -1.0
        for lp in [x for x in c["laps"] if x.ok][:8]:
            if lp.sc.get("plr") is None or len(lp.sc["plr"]) < 50:
                continue
            tc = np.asarray(lp.sc["tc"], float)
            s = np.interp(tc, lp.t, lp.sm)
            acc.append(np.interp(g, np.maximum.accumulate(s), sg * np.asarray(lp.sc["plr"], float) - np.interp(tc, lp.t, lp.n)))
        return C.smooth(np.median(acc, axis=0), 9) if acc else None

    # --- recherche d'un pilote (résultats du jeu + séances enregistrées) ---
    def results_dir(self):
        return self.game_dir / "UserData" / "Log" / "Results" if self.game_dir else None

    def _index_results(self) -> list:
        cachep = self.root / "results_index.json"
        idx = _read_json(cachep, {}) or {}
        if idx.get("store") != STORE:
            idx = {"store": STORE, "files": {}}
        files, d = idx["files"], self.results_dir()
        changed = False
        if d and d.is_dir():
            for p in d.glob("*.xml"):
                mt = int(p.stat().st_mtime)
                if files.get(p.name, [0])[0] != mt:
                    files[p.name] = [mt, parse_results(p)]
                    changed = True
        if changed:
            _write_json(cachep, idx)
        rows = []
        for _mt, rs in files.values():
            rows.extend(rs or [])
        return rows

    def drivers(self, q: str, track: str | None = None) -> dict:
        """Meilleurs chronos d'un pilote : tes courses passées (résultats du jeu) et tes séances enregistrées."""
        with self.lock:
            rows = list(self._index_results())
            for s in self.sessions():
                if s["source"] == "demo" and (track or "") != s["track"]:
                    continue                    # les pilotes de l'exemple ne se mêlent pas aux vrais
                for r in _read_json(self.sess / s["id"] / "rivals.json", []) or []:
                    rows.append({"name": r["name"], "veh": r["veh"], "cls": class_name(r["cls"]), "track": s["track"], "when": s["when"],
                                 "session": s["session"], "best": r["time"], "s": [r["s1"], r["s2"], r["s3"]],
                                 "n": len(r.get("laps") or []), "median": None, "sid": s["id"], "me": bool(r.get("player"))})
        words = [w for w in re.split(r"\s+", _plain_name(q or "").strip()) if w]
        tn = (track or "").lower()
        out = [r for r in rows if r.get("best") and (not words or all(w in _plain_name(r["name"]) for w in words))
               and (not tn or same_track(tn, r["track"].lower()))]
        mine = {}
        for r in rows:
            if r.get("me") and r.get("best"):
                k = (r["track"].lower(), r["cls"])
                if k not in mine or r["best"] < mine[k]["best"]:
                    mine[k] = r
        best = {}
        for r in out:
            k = (r["name"], r["track"].lower(), r["cls"])
            if k not in best or r["best"] < best[k]["best"]:
                best[k] = dict(r, count=best.get(k, {}).get("count", 0) + 1)
            else:
                best[k]["count"] += 1
        for r in best.values():
            me = mine.get((r["track"].lower(), r["cls"]))
            r["me_best"] = me["best"] if me else None
            r["me_s"] = me["s"] if me else None
        rs = sorted(best.values(), key=lambda r: r["best"])
        return {"rows": rs[:120], "total": len(rs), "results": bool(self.results_dir() and self.results_dir().is_dir()),
                "names": sorted({r["name"] for r in rows})[:4000] if not words else []}

    # --- fichiers de télémétrie du jeu ---
    def telemetry_dir(self):
        return self.game_dir / "UserData" / "Telemetry" if self.game_dir else None

    def game_files(self) -> dict:
        d = self.telemetry_dir()
        done = set()
        for s in self.sessions():
            m = self.meta(s["id"])
            if m and m.get("file"):
                done.add(m["file"])
        out = []
        if d and d.is_dir():
            for p in sorted(d.glob("*.duckdb"), key=lambda p: -p.stat().st_mtime)[:200]:
                out.append({"name": p.name, "size": p.stat().st_size, "when": time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)), "done": p.name in done})
        auto = None
        if self.game_dir:
            j = _read_json(self.game_dir / "UserData" / "player" / "Settings.JSON")
            if isinstance(j, dict):
                auto = _find_key(j, "Automatically Record Telemetry")
        return {"dir": str(d) if d else None, "files": out, "auto": auto, "reader": have_duckdb()}

    def import_duckdb(self, path: Path, guest: str = "") -> str:
        """Importe un fichier .duckdb du jeu (le tien, ou celui d'un autre pilote si `guest`)."""
        fast, slow, score, steps, laps, meta = read_duckdb(Path(path))
        meta["file"] = Path(path).name
        meta["source"] = "lmu"
        if guest:
            meta["guest"] = re.sub(r"[\x00-\x1f<>]", "", guest).strip()[:40]
        base = time.strftime("%Y%m%d-%H%M%S", time.localtime(meta["created"]))
        sid = f"{base}_{R.slug(meta['track'])}_lmu"
        d, k = self.sess / sid, 1
        while d.exists():
            k += 1
            d = self.sess / f"{sid}-{k}"
        tmp = self.sess / (".tmp-" + d.name)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            for q in laps:
                a, b = q.pop("t0"), q.pop("t1")
                cut = []
                for grp, tk in ((fast, "t"), (slow, "ts"), (score, "tc")):
                    t = grp.get(tk)
                    if t is None or not len(t):
                        cut.append({})
                        continue
                    i, j = int(np.searchsorted(t, a)), int(np.searchsorted(t, b))
                    g = {n: v[i:j] for n, v in grp.items()}
                    g[tk] = g[tk] - a
                    cut.append(g)
                R.save_lap(tmp / q["file"], *cut, steps, q)
            sv = P.from_game(meta.get("setup")) if meta.get("setup") else {"vals": {}}
            if len(sv["vals"]) >= 10:               # le jeu range le réglage complet dans ses fichiers
                fp = P.fingerprint(sv["vals"])
                _write_json(tmp / "setups.json", {fp: {"name": "", "base": "", "changes": [], "vals": sv["vals"], "car": "", "fixed": False}})
                for q in laps:
                    q["setup"] = fp
            meta["laps"], meta["id"], meta["done"] = laps, d.name, True
            _write_json(tmp / "session.json", meta, indent=1)
            os.replace(tmp, d)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return d.name


def light(m: dict) -> dict:
    return {k: v for k, v in m.items() if k not in ("laps", "setup")} | {
        "cls": class_name(m.get("cls", "")), "setup": bool(m.get("setup"))}


def step_for(tr) -> int:
    return max(2, int(math.ceil(tr.N / 2600)))


def same_track(a: str, b: str) -> bool:
    a, b = R.slug(a), R.slug(b)
    return a == b or a in b or b in a


def _find_key(o, name):
    if isinstance(o, dict):
        for k, v in o.items():
            if k == name:
                return v
            r = _find_key(v, name)
            if r is not None:
                return r
    return None


# ---------------------------------------------------------------------------------------
# Résultats du jeu : UserData\Log\Results\*.xml
# ---------------------------------------------------------------------------------------
def _plain_name(s: str) -> str:
    """Minuscules sans accents : « elodie » trouve « Élodie »."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if not unicodedata.combining(c))


def parse_results(p: Path) -> list:
    import xml.etree.ElementTree as ET
    try:
        raw = p.read_bytes()
        if len(raw) > 60_000_000:
            return []
        txt = raw.decode("utf-8", "replace")
        txt = re.sub(r"<!DOCTYPE.*?\]>", "", txt, count=1, flags=re.S)
        txt = re.sub(r"&(?!amp;|lt;|gt;|quot;|apos;|#)", "&amp;", txt)
        root = ET.fromstring(re.sub(r"^\s*<\?xml.*?\?>", "", txt, flags=re.S))
    except (OSError, ET.ParseError):
        return []
    rr = root.find(".//RaceResults")
    if rr is None:
        return []

    def tx(e, k, d=""):
        x = e.find(k)
        return (x.text or d).strip() if x is not None else d
    track = tx(rr, "TrackCourse") or tx(rr, "TrackVenue")
    when = tx(rr, "TimeString").replace("/", "-")[:16]
    out = []
    for sec in rr:
        drv = sec.findall("Driver")
        if not drv:
            continue
        nm = {"R": "Course", "Q": "Qualifications", "P": "Essais libres", "W": "Warm-up", "T": "Essais libres"}.get(sec.tag[:1], sec.tag)
        for d in drv:
            laps, best, bs = [], None, None
            for q in d.findall("Lap"):
                try:
                    t = float((q.text or "").strip())
                except ValueError:
                    continue
                if t > 20:
                    laps.append(t)
                    if best is None or t < best:
                        best = t
                        bs = [_f(q.get(k)) for k in ("s1", "s2", "s3")]
            if best is None:
                best = _f(tx(d, "BestLapTime"))
            if not best:
                continue
            good = [t for t in laps if t < best * 1.07]
            out.append({"name": tx(d, "Name"), "veh": tx(d, "VehName"), "cls": class_name(tx(d, "CarClass") or tx(d, "Category")), "track": track,
                        "when": when, "session": nm, "best": round(best, 3), "s": bs or [None] * 3, "n": len(laps),
                        "median": round(float(np.median(good)), 3) if good else None, "pos": tx(d, "ClassPosition") or tx(d, "Position"),
                        "me": tx(d, "isPlayer") == "1"})
    return out


def _f(x):
    try:
        v = float(x)
        return round(v, 3) if v > 0 else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------------------
# Télémétrie native de LMU (.duckdb) : une table par canal
# ---------------------------------------------------------------------------------------
def have_duckdb() -> bool:
    import importlib.util
    return importlib.util.find_spec("duckdb") is not None


class DuckError(Exception):
    pass


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_duckdb(path: Path, hz: int = 50):
    """(rapides, lents, score, pas, tours, méta), au même format que l'enregistreur d'Orbit."""
    try:
        import duckdb
    except ImportError:
        raise DuckError("Le lecteur de fichiers du jeu n'est pas installé.")
    if not path.is_file():
        raise DuckError("Fichier introuvable.")
    try:
        con = duckdb.connect(str(path), read_only=True)
    except Exception as exc:
        raise DuckError(f"Fichier illisible ou encore ouvert par le jeu ({exc.__class__.__name__}). Termine la séance, puis réessaie.")
    try:
        return _read_duck(con, path, hz)
    finally:
        con.close()


def _read_duck(con, path: Path, hz: int):
    ch = {r[0]: (float(r[1] or 0), (r[2] or "").strip()) for r in con.execute("SELECT name, frequency, unit FROM channelsList").fetchall()}
    evs = {r[0]: (r[1] or "").strip() for r in con.execute("SELECT name, unit FROM eventsList").fetchall()}
    md = {str(r[0]): r[1] for r in con.execute("SELECT key, value FROM metadata").fetchall()}
    low = {k.lower(): k for k in list(ch) + list(evs)}

    def col(name, cols="value"):
        r = con.execute(f"SELECT {cols} FROM {_q(name)} ORDER BY rowid").fetchnumpy()
        return np.column_stack([np.ma.filled(np.ma.asarray(r[k.strip()], dtype=np.float64), np.nan) for k in cols.split(",")])
    if "gps time" not in low or "ground speed" not in low or "lap" not in low:
        raise DuckError("Ce fichier ne contient pas les canaux attendus (GPS Time, Ground Speed, Lap).")
    gps = col(low["gps time"])[:, 0]
    if len(gps) < 500:
        raise DuckError("Enregistrement trop court.")
    gi = np.arange(len(gps), dtype=float)

    f0 = ch[low["gps time"]][0] or 100.0

    def base(n, f):
        """Instant réel de chaque mesure : rapport exact des fréquences, ou rapport constaté quand
        la fréquence annoncée est arrondie (canaux à 7 Hz)."""
        k = f0 / f if f else 0
        if not k or abs(len(gps) / k - n) > max(2.0, 0.002 * n):
            k = len(gps) / n
        return np.interp(np.arange(n) * k, gi, gps)

    def chan(name, wheel=False):
        k = low.get(name.lower())
        if k is None or k not in ch:
            return None
        a = col(k, "value1, value2, value3, value4" if wheel else "value")
        if len(a) < 2:
            return None
        return base(len(a), ch[k][0]), a, ch[k][1].lower()

    def event(name):
        k = low.get(name.lower())
        if k is None or k not in evs:
            return None
        a = col(k, "ts, value")
        return (a[:, 0], a[:, 1]) if len(a) else None
    t = np.arange(gps[0], gps[-1], 1.0 / hz)

    def on(tt, a):
        return np.interp(t, tt, a)

    def hold(ev, default=0.0):
        if ev is None:
            return None
        i = np.searchsorted(ev[0], t, "right") - 1
        return np.where(i >= 0, ev[1][np.clip(i, 0, None)], default)

    fast = {"t": t}
    tt, a, unit = chan("Ground Speed")
    fast["v"] = on(tt, a[:, 0]) / (3.6 if "km" in unit or np.nanmax(a) > 110 else 1.0)
    for key, nm in (("thr", "Throttle Pos"), ("brk", "Brake Pos"), ("fthr", "Throttle Pos"), ("fbrk", "Brake Pos")):
        raw = chan(nm + " Unfiltered") if key in ("thr", "brk") else None
        c = raw or chan(nm)
        if c is None:
            raise DuckError(f"Canal absent : {nm}.")
        q = on(c[0], c[1][:, 0])
        fast[key] = np.clip(q / (100.0 if np.nanmax(c[1]) > 1.5 else 1.0), 0, 1)
    c = chan("Steering Pos Unfiltered") or chan("Steering Pos")
    if c is None:
        raise DuckError("Canal absent : Steering Pos.")
    q = on(c[0], c[1][:, 0])
    fast["str"] = -q / (100.0 if np.nanmax(np.abs(c[1])) > 1.5 else 1.0)
    la, lo = chan("GPS Latitude"), chan("GPS Longitude")
    if la is None or lo is None:
        raise DuckError("Canaux GPS absents.")
    lat0, lon0 = float(np.median(la[1])), float(np.median(lo[1]))
    X, Y = (lo[1][:, 0] - lon0) * math.cos(math.radians(lat0)) * 111320.0, (la[1][:, 0] - lat0) * 110574.0
    fast["x"], fast["y"] = _cubic(la[0], X, t), _cubic(la[0], Y, t)
    # accélérations : deux canaux au nom trompeur, reconnus par leur lien avec la vitesse
    dv = np.gradient(C.smooth(fast["v"], 9), t)
    ga = [(n, chan(n)) for n in ("G Force Long", "G Force Lat", "Longitudinal Acceleration", "Lateral Acceleration")]
    ga = [(n, on(c[0], c[1][:, 0]), c[2]) for n, c in ga if c is not None]
    if ga:
        cor = [float(np.nan_to_num(np.corrcoef(a, dv)[0, 1])) for _n, a, _u in ga]
        i = int(np.argmax(np.abs(cor)))

        def scale(a):
            return G_ if np.nanpercentile(np.abs(a), 99.5) < 6 else 1.0
        if abs(cor[i]) > 0.5:
            fast["ax"] = ga[i][1] * np.sign(cor[i]) * scale(ga[i][1])
            crs = np.unwrap(np.arctan2(np.gradient(C.smooth(fast["y"], 15), t), np.gradient(C.smooth(fast["x"], 15), t)))
            lat = np.gradient(C.smooth(crs, 15), t) * fast["v"]
            best = None
            for j, (_n, a, _u) in enumerate(ga):
                if j != i:
                    r = float(np.nan_to_num(np.corrcoef(a, np.clip(lat, -40, 40))[0, 1]))
                    if best is None or abs(r) > abs(best[0]):
                        best = (r, j)
            if best and abs(best[0]) > 0.5:
                a = ga[best[1]][1]
                fast["ay"] = a * np.sign(best[0]) * scale(a)
    c = chan("Engine RPM")
    if c:
        fast["rpm"] = on(c[0], c[1][:, 0])
    for key, nm in (("gear", "Gear"), ("abs", "ABS"), ("tc", "TC"), ("lim", "Speed Limiter")):
        h = hold(event(nm))
        if h is None:
            c = chan(nm)
            h = (c[1][np.clip(np.searchsorted(c[0], t, "right") - 1, 0, len(c[0]) - 1), 0]) if c else None
        if h is not None:
            fast[key] = h if key == "gear" else (h > 0.5).astype(float)
    c = chan("Wheel Speed", True)
    if c:
        for i in range(4):
            fast[f"rot{i}"] = np.abs(on(c[0], c[1][:, i]))
    c = chan("SurfaceTypes", True)
    if c:
        k = np.clip(np.searchsorted(c[0], t, "right") - 1, 0, len(c[0]) - 1)
        for i in range(4):
            fast[f"surf{i}"] = c[1][k, i]
    c = chan("Time Gap Ahead")
    if c:
        fast["ahead"] = on(c[0], c[1][:, 0])
    # canaux lents (10 Hz)
    ts = np.arange(gps[0], gps[-1], 0.1)
    slow = {"ts": ts}
    bt_unit = None
    for key, nm in (("fuel", "Fuel Level"), ("ve", "Virtual Energy"), ("soc", "SoC"), ("water", "Engine Water Temp"), ("oil", "Engine Oil Temp")):
        c = chan(nm)
        if c:
            q = np.interp(ts, c[0], c[1][:, 0])
            slow[key] = q / 100.0 if key in ("ve", "soc") and np.nanmax(q) > 1.5 else q
    for key, nm in (("tl", "TyresTempLeft"), ("tm", "TyresTempCentre"), ("tr", "TyresTempRight"), ("pr", "TyresPressure"),
                    ("wear", "Tyres Wear"), ("bt", "Brakes Temp"), ("tc_", "TyresCarcassTemp")):
        c = chan(nm, True)
        if c:
            for i in range(4):
                q = np.interp(ts, c[0], c[1][:, i])
                slow[f"{key}{i}"] = q / 100.0 if key == "wear" and np.nanmax(q) > 1.5 else q
            if key == "bt":
                bt_unit = "C" if "c" in c[2] and "k" not in c[2] else None
    score = {}
    c = chan("Lap Dist")
    length = 0.0
    if c:
        score["tc"] = c[0]
        score["sd"] = c[1][:, 0]
        length = float(np.nanmax(c[1]))
        for key, nm in (("plr", "Path Lateral"), ("edge", "Track Edge")):
            e = chan(nm)
            if e:
                score[key] = np.interp(c[0], e[0], e[1][:, 0])
        for key, nm in (("yel", "Yellow Flag State"), ("pit", "In Pits")):
            e = event(nm)
            if e is not None:
                i = np.searchsorted(e[0], c[0], "right") - 1
                score[key] = np.where(i >= 0, (e[1][np.clip(i, 0, None)] > 0.5).astype(float), 0.0)
    # tours
    lp = event("Lap")
    if lp is None:
        raise DuckError("Aucun tour dans ce fichier.")
    lt, s1, s2 = event("Lap Time"), event("Last Sector1"), event("Last Sector2")
    bounds = [(float(a), int(n)) for a, n in zip(*lp)]
    if bounds[0][0] > gps[0] + 1:
        bounds.insert(0, (float(gps[0]), bounds[0][1] - 1))

    def near(ev, at):
        if ev is None:
            return None
        i = int(np.argmin(np.abs(ev[0] - at)))
        return float(ev[1][i]) if abs(ev[0][i] - at) < 1.5 else None
    laps = []
    for k, (a, num) in enumerate(bounds):
        last = k + 1 >= len(bounds)
        b = float(gps[-1]) if last else bounds[k + 1][0]
        if b - a < 8:
            continue
        off = None if last else near(lt, b)
        q1, q2 = (None, None) if last else (near(s1, b), near(s2, b))
        m = (score.get("tc") is not None) and (score["tc"] >= a) & (score["tc"] < b)
        pit = bool(np.any(score["pit"][m] > 0.5)) if "pit" in score else False
        whole = not last and (k > 0 or (length and np.min(score["sd"][m], initial=9e9) < 30))
        tm = off if off and off > 20 else (b - a)
        laps.append({"n": len(laps) + 1, "lap": num, "file": f"lap_{len(laps) + 1:03d}.npz", "complete": bool(whole), "t0": a, "t1": b,
                     "time": round(tm, 3) if whole else None, "s1": round(q1, 3) if q1 and q1 > 0 else None,
                     "s2": round(q2 - q1, 3) if q1 and q2 and q2 > q1 > 0 else None,
                     "s3": round(off - q2, 3) if off and q2 and off > q2 > 0 else None, "valid": bool(whole and off and off > 0), "pit": pit,
                     "yellow": round(float(np.mean(score["yel"][m] > 0.5)), 3) if "yel" in score and np.any(m) else 0.0,
                     "start": round(a, 3), "aids": {}, "cond": {}})
    if not laps:
        raise DuckError("Aucun tour complet dans ce fichier.")
    air, road = chan("Ambient Temperature"), chan("Track Temperature")
    cond = {"air": round(float(np.median(air[1])), 1) if air else None, "road": round(float(np.median(road[1])), 1) if road else None}
    for q in laps:
        q["cond"] = dict(cond)
    try:
        created = path.stat().st_mtime
        mt = re.search(r"(\d{4})-(\d\d)-(\d\d)T(\d\d)[_:](\d\d)[_:](\d\d)", path.name)
        if mt:
            import calendar
            created = calendar.timegm(tuple(int(x) for x in mt.groups()) + (0, 0, 0))
    except (OSError, ValueError):
        created = time.time()
    st = str(md.get("SessionType") or "").lower()
    name = "Course" if st.startswith(("race", "r")) else ("Qualifications" if st.startswith("q") else ("Warm-up" if st.startswith("w") else "Essais libres"))
    setup = md.get("CarSetup")
    meta = {"format": R.FORMAT, "created": created, "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(created)),
            "track": str(md.get("TrackName") or path.stem.split("_")[0]), "layout": md.get("TrackLayout"), "length": length,
            "car": str(md.get("CarName") or ""), "model": "", "cls": str(md.get("CarClass") or ""), "driver": "", "session": name, "online": False,
            "air": cond["air"], "road": cond["road"], "rain": 0.0, "wet": 0.0, "wheel_deg": 0.0, "rpm_max": 0.0, "fuel_cap": None,
            "tyres": [], "hz": hz, "bt_unit": bt_unit, "setup": setup if isinstance(setup, str) and len(setup) < 400_000 else None}
    steps = dict(R.STEPS, v=0.01, x=0.02, y=0.02)
    return fast, slow, score, steps, laps, meta


G_ = 9.81


def _cubic(t0, a, t):
    """Interpolation douce (Hermite) : le GPS du jeu n'a que 10 points par seconde."""
    keep = np.r_[True, np.diff(t0) > 1e-4]
    t0, a = t0[keep], a[keep]
    m = np.gradient(a, t0)
    i = np.clip(np.searchsorted(t0, t, "right") - 1, 0, len(t0) - 2)
    h = t0[i + 1] - t0[i]
    u = np.clip((t - t0[i]) / h, 0, 1)
    return ((2 * u**3 - 3 * u**2 + 1) * a[i] + (u**3 - 2 * u**2 + u) * h * m[i]
            + (-2 * u**3 + 3 * u**2) * a[i + 1] + (u**3 - u**2) * h * m[i + 1])
