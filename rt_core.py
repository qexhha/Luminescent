# -*- coding: utf-8 -*-
"""RaceTrace, partie 2 : le moteur d'analyse (numpy seulement, sans Qt ni réseau).

Principe : tous les tours sont projetés sur la même piste, mètre par mètre. On peut alors comparer
au même endroit la vitesse, les pédales, le volant et la ligne, mesurer où le temps se perd, et
expliquer pourquoi. Les signes et les constantes de la voiture (rayon des roues, angle de volant
normal, dérive normale) sont appris sur tes propres tours : rien n'est supposé sur la voiture.
"""
from __future__ import annotations

import math
import re

import numpy as np

ENGINE = 10                           # change quand le calcul change : les analyses en cache sont refaites
G = 9.81
HALF_W = 1.0                          # demi-largeur de voiture utilisée pour la marge au bord
OFF_SURF = (2, 3, 4)                  # herbe, terre, gravier
KERB = 5


# ---------------------------------------------------------------------------------------
# Petits outils
# ---------------------------------------------------------------------------------------
def smooth(a, n: int):
    """Moyenne glissante (fenêtre de Hann) sans décalage ni effet de bord."""
    n = int(n) | 1
    if n < 3 or len(a) < n:
        return np.asarray(a, dtype=np.float64)
    k = np.hanning(n + 2)[1:-1]
    k /= k.sum()
    m = n // 2
    a = np.asarray(a, dtype=np.float64)
    return np.convolve(np.r_[np.full(m, a[0]), a, np.full(m, a[-1])], k, "valid")


def smooth_loop(a, n: int):
    n = int(n) | 1
    k = np.hanning(n + 2)[1:-1]
    k /= k.sum()
    m = n // 2
    return np.convolve(np.r_[a[-m:], a, a[:m]], k, "valid")


def runs(mask, t, min_s: float = 0.0, gap_s: float = 0.0):
    """Plages [i0, i1) où mask est vrai, fusionnées si l'écart est court, filtrées en durée."""
    m = np.asarray(mask, dtype=np.int8)
    if not len(m) or not m.any():
        return []
    d = np.diff(np.r_[0, m, 0])
    a, b = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
    out = []
    for i, j in zip(a.tolist(), b.tolist()):
        if out and t[i] - t[out[-1][1] - 1] <= gap_s:
            out[-1][1] = j
        else:
            out.append([i, j])
    return [(i, j) for i, j in out if t[j - 1] - t[i] >= min_s]


def wrap(a):
    return (np.asarray(a) + np.pi) % (2 * np.pi) - np.pi


def first(mask, default=None):
    i = int(np.argmax(mask)) if len(mask) else 0
    return i if len(mask) and mask[i] else default


def sustained(mask, t, dur: float):
    """Premier indice où mask reste vrai au moins `dur` secondes."""
    for i, _j in runs(mask, t, dur):
        return i
    return None


def med(a):
    a = [x for x in a if x is not None and not (isinstance(x, float) and math.isnan(x))]
    return float(np.median(a)) if a else None


def r1(x, n=1):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), n)


def fmt_time(t):
    if t is None:
        return "—"
    m = int(t // 60)
    return f"{m}:{t - 60 * m:06.3f}"


# ---------------------------------------------------------------------------------------
# La piste
# ---------------------------------------------------------------------------------------
class Track:
    """Ligne de base (un point par mètre), bords estimés et virages."""

    def __init__(self, name: str, length: float):
        self.name, self.L = name, float(length)
        self.N = 0
        self.x = self.y = self.psi = self.kap = None
        self.eL = self.eR = None              # bords : décalages par rapport à la ligne (+ gauche)
        self.corners = []
        self.names = {}

    @property
    def ready(self) -> bool:
        return self.x is not None and len(self.corners) > 0

    def set_path(self, x, y):
        """x, y : points quasi réguliers d'un tour complet, du passage de la ligne au suivant."""
        d = np.r_[0, np.cumsum(np.hypot(np.diff(x), np.diff(y)))]
        close = math.hypot(x[0] - x[-1], y[0] - y[-1])
        total = d[-1] + close
        if self.L <= 0:
            self.L = total
        N = self.N = int(round(self.L))
        g = np.arange(N) * total / N
        xs, ys = np.interp(g, np.r_[d, total], np.r_[x, x[0]]), np.interp(g, np.r_[d, total], np.r_[y, y[0]])
        # raccord du départ et de l'arrivée : l'écart de ligne est étalé sur 60 m
        self.x, self.y = smooth_loop(xs, 21), smooth_loop(ys, 21)
        self.ds = self.L / N
        dx, dy = np.roll(self.x, -2) - np.roll(self.x, 2), np.roll(self.y, -2) - np.roll(self.y, 2)
        self.psi = np.arctan2(dy, dx)
        step = np.hypot(dx, dy)
        self.kap = smooth_loop(wrap(np.roll(self.psi, -2) - np.roll(self.psi, 2)) / np.maximum(step, 1e-3), 13)
        self.eL = self.eR = None

    def project(self, x, y, hint, half: int = 45):
        """(station en mètres, écart latéral + à gauche) de chaque point, près de la station devinée."""
        N, ds = self.N, self.ds
        i0 = np.rint(np.asarray(hint) / ds).astype(np.int64)
        off = np.arange(-half, half + 1, 3)
        idx = (i0[:, None] + off) % N
        d2 = (x[:, None] - self.x[idx]) ** 2 + (y[:, None] - self.y[idx]) ** 2
        i1 = i0 + off[np.argmin(d2, axis=1)]
        off = np.arange(-3, 4)
        idx = (i1[:, None] + off) % N
        d2 = (x[:, None] - self.x[idx]) ** 2 + (y[:, None] - self.y[idx]) ** 2
        i2 = i1 + off[np.argmin(d2, axis=1)]
        j = i2 % N
        c, s = np.cos(self.psi[j]), np.sin(self.psi[j])
        ex, ey = x - self.x[j], y - self.y[j]
        return i2 * ds + np.clip(ex * c + ey * s, -3, 3), ey * c - ex * s

    # --- virages ---
    def find_corners(self, v):
        """Virages à partir de la courbure et de la vitesse du meilleur tour (tableaux par mètre)."""
        k = self.kap
        dem = k * np.asarray(v) ** 2                      # accélération latérale demandée
        sgn = np.where(np.abs(dem) > 2.2, np.sign(k), 0) * (np.abs(k) > 1 / 900)
        segs, i, N = [], 0, self.N
        while i < N:
            if sgn[i] == 0:
                i += 1
                continue
            j = i
            while j + 1 < N and sgn[j + 1] == sgn[i]:
                j += 1
            segs.append([i, j, int(sgn[i])])
            i = j + 1
        merged = []
        for sg in segs:
            if merged and merged[-1][2] == sg[2] and sg[0] - merged[-1][1] < 28:
                merged[-1][1] = sg[1]
            else:
                merged.append(sg)
        out = []
        for a, b, s in merged:
            ang = math.degrees(float(np.sum(k[a:b + 1]) * self.ds))
            peak = float(np.max(np.abs(dem[a:b + 1])))
            if abs(ang) < 11 or peak < 4.0 or b - a < 8:
                continue
            # deux pointes de courbure bien séparées dans le même sens : deux virages
            ks = smooth(np.abs(k[a:b + 1]), 25)
            cut = None
            if b - a > 90:
                hi = [q for q in range(2, len(ks) - 2) if ks[q] >= ks[q - 1] and ks[q] > ks[q + 1] and ks[q] > 1 / 400]
                if len(hi) >= 2:
                    p1, p2 = sorted(sorted(hi, key=lambda q: -ks[q])[:2])
                    dip = p1 + int(np.argmin(ks[p1:p2 + 1]))
                    if p2 - p1 > 55 and ks[dip] < 0.5 * min(ks[p1], ks[p2]):
                        cut = a + dip
            for a2, b2 in ([(a, cut), (cut, b)] if cut else [(a, b)]):
                ang2 = math.degrees(float(np.sum(k[a2:b2 + 1]) * self.ds))
                if abs(ang2) < 9:
                    continue
                w = np.abs(k[a2:b2 + 1]) ** 2
                ap = a2 + int(round(float(np.sum(w * np.arange(len(w))) / np.sum(w))))
                out.append({"s0": a2 * self.ds, "s1": b2 * self.ds, "ap": ap * self.ds, "dir": s,
                            "angle": round(abs(ang2)), "r": round(1 / float(np.max(np.abs(k[a2:b2 + 1]))))})
        self.corners = out
        for n, c in enumerate(out, 1):
            c["n"] = n
        return out

    def label(self, i: int) -> str:
        n = self.corners[i]["n"]
        return self.names.get(str(n)) or f"V{n}"

    def set_zones(self, onset):
        """Zones : du début du freinage d'un virage au début du freinage du suivant.
        `onset[i]` = station où le meilleur tour commence à freiner (ou lever) pour le virage i."""
        cs = self.corners
        for i, c in enumerate(cs):
            prev = cs[i - 1] if i else None
            z = onset[i] - 25 if onset[i] is not None else c["s0"] - 15
            if prev is not None:
                z = max(z, min(prev["s1"] + 8, c["s0"] - 4), (prev["ap"] + c["s0"]) / 2)
                z = min(z, max(c["s0"] - 4, prev["s1"]))
            c["z0"] = max(0.0, z)
        for i, c in enumerate(cs):
            c["z1"] = cs[i + 1]["z0"] if i + 1 < len(cs) else self.L
        if cs:
            cs[0]["z0"] = 0.0 if cs[0]["z0"] < 1 else cs[0]["z0"]

    def zone_of(self, s: float) -> int:
        """Virage dont la zone contient la station s (le premier tronçon compte pour le dernier virage)."""
        for i, c in enumerate(self.corners):
            if c["z0"] <= s < c["z1"]:
                return i
        return len(self.corners) - 1

    # --- bords ---
    def learn_edges(self, prj, score_edges=None):
        """Largeur utilisable : d'abord la largeur donnée par le jeu (moyennée), puis élargie
        par ce que tes roues ont réellement touché (piste et vibreurs)."""
        N = self.N
        lo, hi = np.full(N, np.nan), np.full(N, np.nan)
        for s, n, ok in prj:
            i = np.rint(s / self.ds).astype(int) % N
            i, n = i[ok], n[ok]
            a = np.full(N, -np.inf)
            np.maximum.at(a, i, n + HALF_W)
            hi = np.fmax(hi, np.where(np.isfinite(a), a, np.nan))
            b = np.full(N, np.inf)
            np.minimum.at(b, i, n - HALF_W)
            lo = np.fmin(lo, np.where(np.isfinite(b), b, np.nan))

        def fill(v, fb):
            ok = np.isfinite(v)
            if ok.sum() < 20:
                return np.full(N, fb)
            q = np.arange(N)
            return np.interp(q, q[ok], v[ok], period=N)
        L, R = fill(hi, 4.0), fill(lo, -4.0)
        if score_edges is not None:
            sl, el, sr, er = score_edges
            for s, e, left in ((sl, el, True), (sr, er, False)):
                if len(s) < 30:
                    continue
                b = (np.asarray(s) / 20).astype(int)
                nb = int(self.L / 20) + 1
                mv = np.array([np.median(e[b == q]) if (b == q).any() else np.nan for q in range(nb)])
                ok = np.isfinite(mv)
                g = np.interp(np.arange(N) * self.ds, (np.arange(nb)[ok] + 0.5) * 20, mv[ok])
                if left:
                    L = np.maximum(L, g)
                else:
                    R = np.minimum(R, g)
        L, R = np.clip(L, 0.8, 16), np.clip(R, -16, -0.8)
        self.eL, self.eR = smooth_loop(L, 31), smooth_loop(R, 31)

    # --- fichier ---
    def dump(self) -> dict:
        return {"name": self.name, "L": self.L, "x": self.x, "y": self.y, "eL": self.eL, "eR": self.eR}

    @classmethod
    def restore(cls, d, corners, names) -> "Track":
        t = cls(str(d["name"]), float(d["L"]))
        x, y = np.asarray(d["x"], float), np.asarray(d["y"], float)
        t.x, t.y, t.N = x, y, len(x)
        t.ds = t.L / t.N
        dx, dy = np.roll(x, -2) - np.roll(x, 2), np.roll(y, -2) - np.roll(y, 2)
        t.psi = np.arctan2(dy, dx)
        t.kap = smooth_loop(wrap(np.roll(t.psi, -2) - np.roll(t.psi, 2)) / np.maximum(np.hypot(dx, dy), 1e-3), 13)
        t.eL = np.asarray(d["eL"], float) if d.get("eL") is not None else None
        t.eR = np.asarray(d["eR"], float) if d.get("eR") is not None else None
        t.corners, t.names = corners, names
        return t


# ---------------------------------------------------------------------------------------
# Un tour
# ---------------------------------------------------------------------------------------
class Lap:
    """Tour chargé : canaux rapides sur leur temps, canaux lents interpolés à la demande."""

    def __init__(self, fast, slow, score, meta):
        self.meta = meta
        self.f = {k: np.asarray(v, dtype=np.float64) for k, v in fast.items()}
        self.sl, self.sc = slow or {}, score or {}
        t = self.f["t"]
        keep = np.r_[True, np.diff(t) > 1e-4]
        if not keep.all():
            self.f = {k: v[keep] for k, v in self.f.items()}
        self.t = self.f["t"]
        f = self.f
        if "u" in f and "w" in f:
            self.v = np.hypot(f["u"], f["w"])
        else:
            self.v = f["v"]
        self.dt = float(np.median(np.diff(self.t))) if len(self.t) > 2 else 0.02
        self.s = self.n = None
        self.cal = {}

    def has(self, *names) -> bool:
        for k in names:
            a = self.f.get(k)
            if a is None or not len(a) or not np.any(a):
                return False
        return True

    def win(self, sec: float) -> int:
        return max(1, int(round(sec / self.dt))) | 1

    def slow_on(self, name):
        a = self.sl.get(name)
        ts = self.sl.get("ts")
        if a is None or ts is None or len(ts) < 2:
            return None
        return np.interp(self.t, ts, a)

    def hint(self, L: float):
        """Station approchée : distance donnée par le jeu, sinon distance parcourue."""
        sd, tc = self.sc.get("sd"), self.sc.get("tc")
        cum = np.r_[0, np.cumsum(0.5 * (self.v[1:] + self.v[:-1]) * np.diff(self.t))]
        if sd is not None and len(sd) > 5:
            sd, tc = np.asarray(sd, float).copy(), np.asarray(tc, float)
            T = self.t[-1]
            sd[(sd > 0.85 * L) & (tc < 0.25 * T)] -= L
            sd[(sd < 0.15 * L) & (tc > 0.75 * T)] += L
            ok = np.r_[True, np.abs(np.diff(sd)) < 120]
            if ok.sum() > 5:
                return np.interp(self.t, tc[ok], sd[ok]) + np.where(
                    self.t < tc[ok][0], cum - np.interp(tc[ok][0], self.t, cum), 0)
        return cum * (L / cum[-1]) if self.meta.get("complete") and cum[-1] > 0 else cum


def signs(laps) -> dict:
    """Vérifie les conventions de signe sur les données elles-mêmes (lacet, dérive, volant)."""
    out = {"r": 1.0, "w": 1.0, "str": 1.0}
    acc = {"r": 0.0, "w": 0.0, "str": 0.0}
    for lp in laps:
        f = lp.f
        m = lp.v > 15
        if m.sum() < 100:
            continue
        w = lp.win(0.15)
        cx, cy = smooth(f["x"], w), smooth(f["y"], w)
        chi = np.unwrap(np.arctan2(np.gradient(cy, lp.t), np.gradient(cx, lp.t)))
        rate = smooth(np.gradient(chi, lp.t), w)
        if "r" in f:
            acc["r"] += float(np.sum(f["r"][m] * rate[m]))
        acc["str"] += float(np.sum(f["str"][m] * rate[m]))
        if "psi" in f and "w" in f:
            bg = wrap(chi - f["psi"])
            m2 = m & (np.abs(bg) < 0.5)
            acc["w"] += float(np.sum(f["w"][m2] * bg[m2]))
    for k, a in acc.items():
        if a < 0:
            out[k] = -1.0
    return out


def apply_signs(lp: Lap, sg: dict):
    for k in ("r", "w", "str"):
        if k in lp.f and sg.get(k, 1) < 0:
            lp.f[k] = -lp.f[k]
    if sg.get("w", 1) < 0:
        for i in range(4):
            if f"wlat{i}" in lp.f:
                lp.f[f"wlat{i}"] = -lp.f[f"wlat{i}"]


def derive(lp: Lap):
    """Dérive, courbure suivie, accélérations : tout ce qui ne dépend pas de la voiture."""
    f, t = lp.f, lp.t
    w = lp.win(0.12)
    if "w" in f and "u" in f:
        beta = np.where(lp.v > 3.0, np.arctan2(f["w"], np.where(np.abs(f["u"]) < 0.1, 0.1, f["u"])), 0.0)
        lp.beta = beta
        lp.full = "psi" in f and "r" in f
    else:
        lp.beta = np.zeros_like(t)
        lp.full = False
    if lp.full:
        course = f["psi"] + np.where(np.abs(lp.beta) < 1.2, lp.beta, 0)
        rate = smooth(np.gradient(np.unwrap(course), t), w)
    elif "ay" in f and np.any(f["ay"]):
        rate = smooth(f["ay"], w) / np.maximum(lp.v, 4)
    else:
        w2 = lp.win(0.3)
        cx, cy = smooth(f["x"], w2), smooth(f["y"], w2)
        rate = smooth(np.gradient(np.unwrap(np.arctan2(np.gradient(cy, t), np.gradient(cx, t))), t), w2)
    lp.rate = rate
    lp.k = np.where(lp.v > 4, rate / np.maximum(lp.v, 4), 0.0)
    lp.ay = smooth(f["ay"], lp.win(0.06)) if "ay" in f and np.any(f["ay"]) else rate * lp.v
    lp.ax = smooth(f["ax"], lp.win(0.06)) if "ax" in f and np.any(f["ax"]) else smooth(np.gradient(lp.v, t), w)


class Car:
    """Ce que tes tours apprennent sur la voiture : rayons des roues, volant normal, dérive normale,
    adhérence disponible selon la vitesse."""

    def __init__(self):
        self.R = [None] * 4
        self.c = None                         # volant = c0·courbure + c1·courbure·v²
        self.d = None                         # dérive = d0·courbure + d1·courbure·v²
        self.wheel_deg = 540.0
        self.env_v = self.env_a = None
        self.ay_max = 15.0
        self.brake_max = 15.0

    def fit(self, laps, wheel_deg=0.0):
        if wheel_deg and 180 <= wheel_deg <= 1440:
            self.wheel_deg = float(wheel_deg)
        cat = {}
        for k in ("v", "ay", "ax", "k", "beta"):
            cat[k] = np.concatenate([getattr(lp, k) for lp in laps])
        for k in ("thr", "brk", "str"):
            cat[k] = np.concatenate([lp.f[k] for lp in laps])
        v, ay, ax, kap = cat["v"], cat["ay"], cat["ax"], cat["k"]
        self.fit_ok = len(v) > 500
        # rayons : roue libre, en ligne, à allure stable
        free = (v > 18) & (cat["brk"] < 0.01) & (np.abs(ay) < 1.5) & (np.abs(ax) < 1.2)
        if free.sum() < 60:
            free = (v > 18) & (cat["brk"] < 0.01) & (np.abs(ay) < 3) & (ax < 4)
        for i in range(4):
            if all(lp.has(f"rot{i}") for lp in laps):
                w = np.abs(np.concatenate([lp.f[f"rot{i}"] for lp in laps]))
                ok = free & (w > 5)
                if ok.sum() > 40:
                    self.R[i] = float(np.median(v[ok] / w[ok]))
        # enveloppe d'adhérence selon la vitesse
        tot = np.hypot(ax, ay)
        good = (np.abs(cat["beta"]) < 0.25) & (v > 8)
        edges = np.arange(8, 100, 8.0)
        ev, ea = [], []
        for a, b in zip(edges[:-1], edges[1:]):
            m = good & (v >= a) & (v < b)
            if m.sum() > 80:
                ev.append((a + b) / 2)
                ea.append(float(np.percentile(tot[m], 97)))
        if len(ev) >= 2:
            # l'adhérence ne diminue pas avec la vitesse (appui) ; sur les vitesses atteintes seulement en
            # ligne droite, on prolonge la valeur précédente
            ea = np.maximum.accumulate(np.array(ea))
            self.env_v, self.env_a = np.array(ev), ea
        m = good & (v > 12)
        if m.sum() > 200:
            self.ay_max = float(np.percentile(np.abs(ay[m]), 98.5))
            self.brake_max = float(-np.percentile(ax[m], 0.7))
        # volant et dérive « normaux » : appui modéré, ni frein ni pleins gaz
        calm = (v > 11) & (np.abs(ay) > 1.2) & (np.abs(ay) < 0.72 * self.ay_max) & (cat["brk"] < 0.05) \
            & (np.abs(cat["beta"]) < 0.12)
        X = np.c_[kap, kap * v ** 2 / 1000]
        for name, yv in (("c", cat["str"]), ("d", cat["beta"])):
            if name == "d" and not any(getattr(lp, "full", False) for lp in laps):
                continue
            w = calm.astype(float)
            if calm.sum() < 150:
                continue
            co = None
            for _ in range(6):                 # moindres carrés robustes
                co = np.linalg.lstsq(X * w[:, None], yv * w, rcond=None)[0]
                res = yv - X @ co
                sc = 1.4826 * np.median(np.abs(res[calm])) + 1e-6
                w = calm / np.maximum(1, np.abs(res) / (1.5 * sc))
            setattr(self, name, co)
        return self

    def grip(self, v):
        if self.env_v is None:
            return np.full_like(np.asarray(v, float), self.ay_max)
        return np.interp(v, self.env_v, self.env_a)

    def dump(self):
        return {"R": [r1(x, 4) for x in self.R], "c": None if self.c is None else [float(x) for x in self.c],
                "d": None if self.d is None else [float(x) for x in self.d], "wheel": self.wheel_deg,
                "ay": r1(self.ay_max / G, 2), "brake": r1(self.brake_max / G, 2)}


def balance(lp: Lap, car: Car):
    """Par rapport au comportement normal appris : volant en trop (sous-virage, en degrés au volant),
    arrière qui décroche (survirage, en degrés), glissement de chaque roue, adhérence utilisée."""
    f, v = lp.f, lp.v
    sg = np.sign(smooth(lp.rate, lp.win(0.25)))
    sg = np.where(np.abs(lp.rate) < 0.02, 0, sg)
    lp.sg = sg
    half = car.wheel_deg / 2
    X = lp.k, lp.k * v ** 2 / 1000
    if car.c is not None:
        pred = car.c[0] * X[0] + car.c[1] * X[1]
        lp.us = np.where((v > 9), (f["str"] - pred) * sg, 0.0) * half
        lp.pred = np.abs(pred) * half
    else:
        lp.us = np.zeros_like(v)
        lp.pred = np.zeros_like(v)
    lp.counter = (f["str"] * sg < -0.008) & (v > 9) & (np.abs(lp.rate) > 0.06)
    if lp.full and car.d is not None:
        res = lp.beta - (car.d[0] * X[0] + car.d[1] * X[1])
        tail = np.where(sg != 0, -res * sg, np.abs(res))
        lp.tail = np.degrees(np.where(v > 6, smooth(tail, lp.win(0.05)), 0.0))
        lp.slide = np.degrees(np.abs(np.where(v > 3, res, 0)))
    else:
        lp.tail = np.zeros_like(v)
        lp.slide = np.zeros_like(v)
    lp.slip = [None] * 4
    for i in range(4):
        if car.R[i] and lp.has(f"rot{i}"):
            side = 0.83 if i in (0, 2) else -0.83
            vw = v if not lp.full else np.abs(f["u"] - f["r"] * side)
            lp.slip[i] = np.where(v > 6, np.abs(f[f"rot{i}"]) * car.R[i] / np.maximum(vw, 3) - 1, 0.0)
    lp.use = np.clip(np.hypot(lp.ax, lp.ay) / np.maximum(car.grip(v), 4), 0, 1.3)


def place(lp: Lap, tr: Track):
    """Projette le tour sur la piste et construit le temps en fonction de la distance."""
    s, n = tr.project(lp.f["x"], lp.f["y"], lp.hint(tr.L))
    lp.s, lp.n = s, n
    sm = np.maximum.accumulate(s)
    keep = np.r_[True, np.diff(sm) > 0.02]
    sg, tg = sm[keep], lp.t[keep]
    T = lp.meta.get("time")
    grid = np.arange(tr.N) * tr.ds
    lp.cover = (float(sg[0]), float(sg[-1]))
    if sg[0] > 0 and sg[0] < 60:
        sg, tg = np.r_[0, sg], np.r_[0, tg]
    if T and sg[-1] < tr.L and sg[-1] > tr.L - 120 and T > tg[-1]:
        sg, tg = np.r_[sg, tr.L], np.r_[tg, T]
    lp.T = np.interp(grid, sg, tg, left=np.nan, right=np.nan)
    lp.ok = bool(lp.meta.get("complete")) and np.isfinite(lp.T).all() and bool(T)
    return lp


def on_grid(lp: Lap, a):
    """Canal échantillonné à chaque mètre de piste."""
    return np.interp(lp.T, lp.t, a)


def grid_traces(lp: Lap, tr: Track) -> dict:
    f = lp.f
    g = {"t": lp.T, "v": on_grid(lp, lp.v) * 3.6, "thr": on_grid(lp, f["thr"]) * 100,
         "brk": on_grid(lp, f["brk"]) * 100, "n": on_grid(lp, lp.n), "x": on_grid(lp, f["x"]),
         "y": on_grid(lp, f["y"]), "ay": on_grid(lp, lp.ay) / G, "ax": on_grid(lp, lp.ax) / G,
         "use": on_grid(lp, lp.use) * 100}
    g["str"] = on_grid(lp, f["str"]) * getattr(lp, "half", 270.0)
    idx = np.clip(np.searchsorted(lp.t, np.nan_to_num(lp.T)), 0, len(lp.t) - 1)
    for k in ("gear", "abs", "tc"):
        if k in f:
            g[k] = f[k][idx]
    if "rpm" in f:
        g["rpm"] = on_grid(lp, f["rpm"])
    if lp.full:
        g["beta"] = np.degrees(on_grid(lp, np.clip(lp.beta, -1.5, 1.5)))
        g["tail"] = on_grid(lp, lp.tail)
    g["us"] = on_grid(lp, lp.us)
    if lp.slip[0] is not None:
        sl = np.array([on_grid(lp, x) for x in lp.slip if x is not None]) * 100
        g["lock"] = sl.min(axis=0)
        g["spin"] = sl[-2:].max(axis=0)
    return g


# ---------------------------------------------------------------------------------------
# Glisses, pertes de contrôle, blocages, sorties…
# ---------------------------------------------------------------------------------------
KINDS = {
    "spin": "Tête-à-queue", "loss": "Perte de contrôle", "off": "Sortie de piste", "hit": "Contact",
    "os": "Glisse de l'arrière", "us": "Sous-virage", "lock": "Blocage de roue",
    "wspin": "Patinage", "tl": "Tour invalidé",
}
WHEEL_FR = ("avant gauche", "avant droite", "arrière gauche", "arrière droite")


def _pct(x):
    return f"{int(round(100 * x))} %"


def cause_rear(lp: Lap, i: int, j: int, dirs: str) -> tuple[str, str]:
    """Pourquoi l'arrière part : regarde ce que tu faisais dans la seconde d'avant."""
    f, t = lp.f, lp.t
    a = max(0, int(np.searchsorted(t, t[i] - 0.9)))
    k = min(j, i + lp.win(0.25))
    thr, brk = f["thr"][a:k], f["brk"][a:k]
    st = np.abs(f["str"][a:k]) * getattr(lp, "half", 270)
    dthr = np.max(thr) - thr[0] if len(thr) else 0
    drop = np.max(thr) - thr[-1] if len(thr) else 0
    surf = [f.get(f"surf{q}") for q in range(4)]
    kerb = any(x is not None and np.any(x[a:k] == KERB) for x in surf)
    grass = any(x is not None and np.any(np.isin(x[a:k], OFF_SURF)) for x in surf)
    shift = "gear" in f and np.any(np.diff(f["gear"][a:k]) < 0)
    spin = max((float(np.max(lp.slip[q][a:k])) for q in (2, 3) if lp.slip[q] is not None), default=0)
    now_thr, now_brk = float(f["thr"][i]), float(np.max(brk)) if len(brk) else 0
    vol = float(np.max(st)) if len(st) else 0
    if grass:
        return "grass", "une roue était dans l'herbe ou le gravier juste avant"
    if now_thr > 0.35 and dthr > 0.25 and brk[-1] < 0.05:
        rate = dthr / max(0.05, t[a + int(np.argmax(thr))] - t[a + int(np.argmin(thr))]) if np.argmax(thr) > np.argmin(thr) else 0
        extra = f", les roues patinent ({_pct(spin)})" if spin > 0.08 else ""
        return "gas", (f"gaz remis trop fort : {_pct(float(np.max(thr)))} avec encore {vol:.0f}° de volant"
                       + (f", montée en {dthr / rate:.1f} s" if rate > 0 else "") + extra)
    if now_brk > 0.15:
        if shift:
            return "down", f"rétrogradage pendant que tu freines encore à {_pct(now_brk)} en tournant : le frein moteur bloque l'arrière"
        return "trail", f"encore {_pct(now_brk)} de frein en tournant ({vol:.0f}° de volant) : l'arrière est délesté"
    if drop > 0.35 and now_thr < 0.3:
        return "lift", "lever de pied brutal en appui : le poids part vers l'avant"
    if kerb:
        return "kerb", "passage sur le vibreur en appui"
    if now_brk > 0.05:
        return "release", "frein relâché d'un coup au moment de tourner"
    return "speed", "vitesse trop élevée pour l'adhérence disponible à cet endroit"


def cause_front(lp: Lap, i: int, j: int) -> tuple[str, str]:
    f = lp.f
    thr, brk = float(np.mean(f["thr"][i:j])), float(np.max(f["brk"][max(0, i - lp.win(0.3)):j]))
    if brk > 0.25:
        return "brake", f"trop de frein ({_pct(brk)}) en braquant : les pneus avant ne peuvent pas freiner et tourner à la fois"
    if thr > 0.35:
        return "gas", f"gaz remis ({_pct(thr)}) avant que la voiture ait fini de tourner : l'avant est délesté"
    return "speed", "entrée trop rapide : braquer plus ne fait que frotter les pneus avant"


def thresholds(laps) -> dict:
    """Seuils adaptés à ta voiture : au-dessus du bruit normal de tes tours propres."""
    tail = np.concatenate([lp.tail[lp.use > 0.5] for lp in laps]) if laps else np.zeros(1)
    p = float(np.percentile(tail, 95)) if len(tail) > 50 else 2.0
    return {"os": float(np.clip(1.45 * p, 3.0, 5.0))}


def events(lp: Lap, tr: Track, th: dict) -> list:
    f, t, v = lp.f, lp.t, lp.v
    ev = []

    def add(kind, i, j, sev, text, cause="", **kw):
        s = float(lp.s[i]) % tr.L
        c = tr.zone_of(s)
        ev.append(dict(kind=kind, i=int(i), j=int(j), t=round(float(t[i]), 2),
                       dur=round(float(t[min(j, len(t)) - 1] - t[i]), 2), s=round(s, 1), c=c,
                       v=round(float(v[i]) * 3.6), sev=sev, text=text, cause=cause, **kw))
    # têtes-à-queue et pertes de contrôle
    used = np.zeros(len(t), bool)
    ab = np.degrees(np.abs(lp.beta))
    for i, j in runs((ab > 50) & (v > 1.5), t, 0.05, 2.5):
        k = i
        while k > 0 and lp.slide[k] > 4 and t[i] - t[k] < 2.5:
            k -= 1
        code, why = cause_rear(lp, k, i, "")
        lost = v[k] * 3.6 - float(np.min(v[i:min(len(v), j + lp.win(1.5))])) * 3.6
        add("spin", k, j, 3, f"Tête-à-queue à {v[k] * 3.6:.0f} km/h ({lost:.0f} km/h perdus). Cause probable : {why}.", code)
        e1 = min(len(t), j + lp.win(2.5))
        while e1 < len(t) and v[e1] < 14 and t[e1] - t[j - 1] < 25:
            e1 += 1
        used[max(0, k - lp.win(0.5)):e1] = True
    if lp.full:
        for i, j in runs((lp.tail > th["os"]) & ~used, t, 0.12, 0.25):
            if used[i:j].any():
                continue
            pk = float(np.max(lp.tail[i:j]))
            cs = bool(np.any(lp.counter[i:j]))
            k = i + int(np.argmax(lp.tail[i:j]))
            code, why = cause_rear(lp, i, k + 1, "")
            big = pk > 13 or (pk > 9 and float(np.max(lp.slide[i:j])) > 12)
            sev = 3 if big else (2 if pk > th["os"] * 1.7 or cs else 1)
            kind = "loss" if big else "os"
            head = "Perte de contrôle rattrapée" if big else "L'arrière glisse"
            add(kind, i, j, sev, f"{head} : {pk:.0f}° de trop"
                + (", contre-braquage" if cs else "") + f". Cause probable : {why}.", code, peak=round(pk, 1))
            used[i:j] = True
    else:
        # sans mesure de dérive : contre-braquage net, en plein appui, lacet de même sens avant et après
        w = lp.win(0.3)
        pad = np.lib.stride_tricks.sliding_window_view(np.pad(lp.rate, w // 2, mode="edge"), w)
        calm = (np.sign(pad.min(axis=1)) == np.sign(pad.max(axis=1))) & (np.abs(pad).min(axis=1) > 0.15)
        for i, j in runs(lp.counter & calm & (np.abs(f["str"]) * lp.half > 5) & (np.abs(lp.ay) > 5), t, 0.18, 0.25):
            code, why = cause_rear(lp, i, j, "")
            add("os", i, j, 2, f"Contre-braquage : l'arrière glisse. Cause probable : {why}.", code)
            used[i:j] = True
    # sous-virage : volant bien au-delà du normal alors que l'adhérence est déjà prise
    m = (lp.us > np.maximum(10, 0.22 * lp.pred + 6)) & (lp.use > 0.80) & (v > 11) & ~used & (lp.tail < th["os"])
    for i, j in runs(m, t, 0.35, 0.2):
        pk = float(np.max(lp.us[i:j]))
        code, why = cause_front(lp, i, j)
        add("us", i, j, 2 if pk > 0.5 * float(np.max(lp.pred[i:j])) + 12 or t[j - 1] - t[i] > 1.0 else 1,
            f"La voiture tire tout droit : {pk:.0f}° de volant en trop pendant {t[j - 1] - t[i]:.1f} s. Cause probable : {why}.",
            code, peak=round(pk, 1))
    # blocages et patinage
    if lp.slip[0] is not None:
        sl = np.array([x if x is not None else np.zeros_like(v) for x in lp.slip])
        low = sl.min(axis=0)
        for i, j in runs((low < -0.20) & (f["brk"] > 0.08) & (v > 7) & ~_near(used, lp, 0.4), t, 0.06, 0.15):
            who = [q for q in range(4) if float(np.min(sl[q, i:j])) < -0.20]
            pk = -float(np.min(low[i:j]))
            brk = float(np.max(f["brk"][i:j]))
            turning = abs(float(f["str"][i])) * lp.half > 12
            why = f"{_pct(brk)} de pédale à {v[i] * 3.6:.0f} km/h"
            why += (" alors que tu tournes déjà : la roue intérieure est délestée" if turning
                    else " : relâche légèrement la pression quand la vitesse baisse")
            add("lock", i, j, 3 if pk > 0.7 and t[j - 1] - t[i] > 0.3 else (2 if pk > 0.4 else 1),
                f"Blocage {' et '.join(WHEEL_FR[q] for q in who[:2])} ({_pct(pk)} de glissement, {t[j - 1] - t[i]:.2f} s). {why}.",
                "turn" if turning else "press", peak=round(pk, 2), wheels=who)
        hi = sl[2:].max(axis=0)
        hi_f = sl[:2].max(axis=0)
        drv = np.maximum(hi, hi_f)
        for i, j in runs((drv > 0.13) & (f["thr"] > 0.2) & (v > 6) & ~used, t, 0.12, 0.15):
            pk = float(np.max(drv[i:j]))
            vol = abs(float(f["str"][i])) * lp.half
            add("wspin", i, j, 2 if pk > 0.25 else 1,
                f"Patinage {_pct(pk)} avec {_pct(float(f['thr'][i:j].max()))} de gaz et {vol:.0f}° de volant : "
                "redresse le volant avant d'écraser.", "gas", peak=round(pk, 2))
    # hors-piste
    if all(f"surf{q}" in f for q in range(4)):
        cnt = sum(np.isin(f[f"surf{q}"], OFF_SURF).astype(int) for q in range(4))
        for i, j in runs(cnt >= 3, t, 0.08, 0.6):
            lost = (v[i] - float(np.min(v[i:j]))) * 3.6
            side = "à l'extérieur" if lp.n[i] * (tr.corners[tr.zone_of(float(lp.s[i]) % tr.L)]["dir"] if tr.corners else 1) < 0 else "à l'intérieur"
            add("off", i, j, 3 if lost > 25 or t[j - 1] - t[i] > 1.2 else 2,
                f"Sortie de piste {side} pendant {t[j - 1] - t[i]:.1f} s ({lost:.0f} km/h perdus).", "off")
        lp.kerb = sum((f[f"surf{q}"] == KERB).astype(int) for q in range(4)) > 0
        lp.out2 = cnt
    if "img" in f and "imt" in f:
        ch = np.nonzero((np.diff(f["imt"]) > 1e-3) & (f["img"][1:] > 60))[0] + 1
        lastt = -9
        for i in ch:
            if t[i] - lastt > 1.0:
                mg = float(f["img"][i])
                add("hit", i, i + 1, 3 if mg > 1500 else (2 if mg > 400 else 1), f"Contact (force {mg:.0f}).", "hit")
                lastt = t[i]
    if "inval" in f and f["inval"][0] < 0.5 and np.any(f["inval"] > 0.5):
        i = first(f["inval"] > 0.5, 0)
        add("tl", i, i + 1, 1, "Le jeu invalide le tour ici (limites de piste).", "tl")
    ev.sort(key=lambda e: e["t"])
    # une glisse qui finit en tête-à-queue ou en sortie reste une seule histoire : on relie
    for a, b in zip(ev, ev[1:]):
        if b["kind"] in ("off", "spin") and b["t"] - a["t"] - a["dur"] < 1.5 and a["kind"] in ("os", "loss", "us", "lock"):
            b["after"] = a["kind"]
            b["text"] += f" Conséquence directe : {KINDS[a['kind']].lower()} juste avant."
    return ev


def _near(mask, lp, sec):
    n = lp.win(sec)
    return np.convolve(mask.astype(float), np.ones(n), "same") > 0


RANK = ("spin", "off", "hit", "loss", "os", "lock", "us", "wspin", "tl")


def event_costs(ev: list, lp: Lap, ref_T, tr: Track):
    """Temps perdu, de l'instant d'avant la faute jusqu'à 180 m après, par rapport à la référence au
    même endroit. Des fautes qui s'enchaînent comptent une seule fois, sur la plus grave."""
    d = lp.T - ref_T if ref_T is not None else None
    groups = []
    for e in ev:
        a = max(0.0, e["s"] - 20)
        b = max(float(lp.s[min(e["j"], len(lp.s)) - 1]), e["s"]) + 180
        if groups and a < groups[-1][1] - 60:
            groups[-1][1] = max(groups[-1][1], b)
            groups[-1][2].append(e)
        else:
            groups.append([a, b, [e]])
    for a, b, es in groups:
        es_ = sorted(es, key=lambda e: (e["kind"] not in ("spin", "off"), -e["sev"], RANK.index(e["kind"])))
        cost = None
        if d is not None:
            ia, ib = int(a / tr.ds), int(min(tr.L - 1, b) / tr.ds)
            if ib > ia and np.isfinite(d[ia]) and np.isfinite(d[ib]):
                cost = round(float(d[ib] - d[ia]), 3)
        for e in es:
            e["cost"] = cost if e is es_[0] else 0.0
            if e is not es_[0]:
                e["with"] = es_[0]["kind"]
        for e in es:
            e["minor"] = (cost is None or cost < 0.03) and (
                (e["sev"] == 1 and e["kind"] in ("os", "wspin", "lock")) or (e["kind"] == "us" and e["sev"] < 3))


# ---------------------------------------------------------------------------------------
# Mesures d'un passage dans un virage
# ---------------------------------------------------------------------------------------
def at(lp: Lap, s: float) -> float:
    """Temps du tour à la station s."""
    N = len(lp.T)
    q = s / (lp.ds if hasattr(lp, "ds") else 1.0)
    if q >= N - 1:
        return float(lp.meta["time"] or lp.T[-1]) if q >= N else float(lp.T[-1])
    i = int(q)
    return float(lp.T[i] + (lp.T[i + 1] - lp.T[i]) * (q - i))


def corner_metrics(lp: Lap, tr: Track, i: int, marks=None) -> dict | None:
    c = tr.corners[i]
    f, t, v, sm = lp.f, lp.t, lp.v, lp.sm
    z0, z1, ap, d = c["z0"], c["z1"], c["ap"], c["dir"]
    a, b = int(np.searchsorted(sm, z0)), int(np.searchsorted(sm, z1))
    if b - a < 8 or not np.isfinite(at(lp, z0)):
        return None
    ia = int(np.clip(np.searchsorted(sm, ap), a + 1, b - 1))
    i_in = int(np.clip(np.searchsorted(sm, c["s0"]), a, ia))
    i_out = int(np.clip(np.searchsorted(sm, c["s1"]), ia, b - 1))
    lo = int(np.clip(np.searchsorted(sm, max(z0, c["s0"] - 30)), a, ia))
    hi = int(np.clip(np.searchsorted(sm, min(z1, c["s1"] + 20)), ia, b - 1)) + 1
    iv = lo + int(np.argmin(v[lo:hi]))
    brk, thr = f["brk"], f["thr"]
    st = f["str"] * d * lp.half
    m = {"vmin": v[iv] * 3.6, "svmin": sm[iv] - ap}
    # braquage
    mx = float(np.max(st[i_in:max(i_out, i_in + 2)])) if i_out > i_in else float(np.max(st[a:b]))
    m["steer"] = mx
    q = sustained(st[a:ia + 1] > 0.3 * max(mx, 2), t[a:ia + 1], 0.08) if mx > 2 else None
    i_t = a + q if q is not None else i_in
    m["turn"] = ap - sm[i_t]
    m["vin"] = v[i_t] * 3.6
    # freinage : la dernière grande séquence avant le point le plus lent
    apps = [(p + a, r + a) for p, r in runs(brk[a:iv + lp.win(0.4)] > 0.05, t[a:iv + lp.win(0.4)], 0.05, 0.04)]
    apps = [x for x in apps if float(np.max(brk[x[0]:x[1]])) > 0.10]
    if apps:
        big = max(float(np.max(brk[x:y])) for x, y in apps)
        apps = [x for x in apps if float(np.max(brk[x[0]:x[1]])) > 0.25 * big]
        ib, ie = apps[0][0], apps[-1][1]
        pk = float(np.max(brk[ib:ie]))
        m.update(bp=ap - sm[ib], vb=v[ib] * 3.6, pk=100 * pk, nb=len(apps))
        ip = ib + int(np.argmax(brk[ib:ie] >= 0.9 * pk))
        m["att"] = t[ip] - t[ib]
        il = ib + int(np.nonzero(brk[ib:ie] >= 0.75 * pk)[0][-1])
        m["rel"] = t[ie - 1] - t[il]
        m["trail"] = max(0.0, sm[ie - 1] - sm[i_t])
        dec = -lp.ax[ib:ie]
        m["dec"] = float(np.percentile(dec, 85)) / G if len(dec) > 3 else None
        if "abs" in f:
            m["abs"] = 100 * float(np.mean(f["abs"][ib:ie] > 0.5))
        m["boff"] = sm[ie - 1] - ap
    else:
        lift = sustained(thr[a:iv + 1] < 0.9, t[a:iv + 1], 0.1)
        ib = a + lift if lift is not None else iv
        ie = ib
        m.update(bp=None, pk=0.0, nb=0, lift=(ap - sm[ib]) if lift is not None else None, vb=v[ib] * 3.6)
    # remise des gaz
    start = max(ie, min(iv, i_out)) if apps else min(iv, ia)
    start = max(a, start - lp.win(0.6))
    q = None
    for x, _y in runs(thr[start:b] > 0.10, t[start:b], 0.15):
        if not apps or start + x >= ie - lp.win(0.15) or start + x >= iv - lp.win(0.3):
            q = start + x
            break
    if q is None:
        q = min(b - 1, iv)
    m["ton"] = sm[q] - ap
    x = sustained(thr[q:b] > 0.95, t[q:b], 0.15)
    i_f = q + x if x is not None else b - 1
    m["tfull"] = sm[i_f] - ap
    m["tramp"] = t[i_f] - t[q]
    seg = thr[q:min(b, i_f + lp.win(1.0))]
    if len(seg) > 4:
        dip = np.maximum.accumulate(seg) - seg
        m["lifts"] = len(runs(dip > 0.15, t[q:q + len(seg)], 0.06, 0.15))
    else:
        m["lifts"] = 0
    lo2 = min(ib, iv)
    m["coast"] = float(np.sum((brk[lo2:q] < 0.05) & (thr[lo2:q] < 0.10))) * lp.dt if q > lo2 else 0.0
    m["over"] = float(np.sum((brk[a:b] > 0.08) & (thr[a:b] > 0.15))) * lp.dt
    if "tc" in f:
        m["tc"] = 100 * float(np.mean(f["tc"][q:max(i_f, q + 2)] > 0.5))
    far = int(np.searchsorted(sm, z1 - 35))
    if far - i_f > lp.win(0.6):
        m["full"] = 100 * float(np.mean(thr[i_f:far] > 0.95))
    m["vex"] = v[i_out] * 3.6
    m["vend"] = float(np.max(v[iv:b])) * 3.6
    # ligne (positif = vers l'intérieur)
    inn = lp.n * d
    m["n_in"], m["n_ap"], m["n_out"] = float(inn[i_t]), float(inn[ia]), float(inn[i_out])
    edge = (tr.eL if d > 0 else -tr.eR)
    oute = (-tr.eR if d > 0 else tr.eL)
    gi = np.rint(lp.s / tr.ds).astype(int) % tr.N
    if edge is not None:
        dist = edge[gi] - inn - HALF_W
        w0, w1 = int(np.searchsorted(sm, max(z0, c["s0"] - 10))), int(np.searchsorted(sm, min(z1, c["s1"] + 10)))
        if w1 - w0 > 3:
            q2 = w0 + int(np.argmin(dist[w0:w1]))
            m["clip"], m["gap"] = sm[q2] - ap, float(dist[q2])
        m["room_in"] = float(oute[gi[i_t]] + inn[i_t] - HALF_W)
        e0, e1 = i_out, min(b - 1, i_out + lp.win(1.2))
        m["room_out"] = float(np.min((oute[gi] + inn - HALF_W)[e0:e1 + 1]))
    # équilibre et propreté
    mid = slice(i_t, max(i_t + 3, i_out))
    m["us"] = float(np.mean(lp.us[mid]))
    m["tail"] = float(np.max(lp.tail[i_t:max(i_t + 3, i_f)])) if lp.full else None
    dst = np.diff(smooth(st[mid], lp.win(0.08)))
    rev = np.diff(np.sign(np.where(np.abs(dst) < 0.12, 0, dst)))
    m["rev"] = int(np.sum(np.abs(rev) == 2))
    m["use"] = 100 * float(np.mean(lp.use[ib:max(i_f, ib + 2)])) if i_f > ib else None
    if "gear" in f:
        m["gear"] = int(np.median(f["gear"][max(a, ia - 2):ia + 3]))
    m["kerb"] = bool(np.any(lp.kerb[a:b])) if getattr(lp, "kerb", None) is not None else None
    if "ahead" in f:
        g = f["ahead"][a:b]
        g = g[g > 0.01]
        m["ahead"] = float(np.median(g)) if len(g) else None
    m["marks"] = [z0, float(sm[i_t]), float(sm[iv]), float(sm[min(i_f, b - 1)]), z1]
    return m


def zone_time(lp: Lap, tr: Track, i: int) -> float:
    c = tr.corners[i]
    x = at(lp, c["z1"]) - at(lp, c["z0"])
    if i == len(tr.corners) - 1:
        x += at(lp, tr.corners[0]["z0"])
    return x


PHASES = ("brake", "entry", "exit", "straight")
PHASE_FR = {"brake": "au freinage", "entry": "en entrée, jusqu'au point le plus lent",
            "exit": "à la remise des gaz", "straight": "dans la ligne droite qui suit"}


def phase_times(lp: Lap, tr: Track, i: int, marks) -> list:
    """Temps passé dans chaque phase, entre des bornes fixes (celles de la référence)."""
    z0, a, b, c, z1 = marks
    a = min(max(a, z0), z1)
    b = min(max(b, a), z1)
    c = min(max(c, b), z1)
    q = [at(lp, x) for x in (z0, a, b, c, z1)]
    out = [q[k + 1] - q[k] for k in range(4)]
    if i == len(tr.corners) - 1:
        out[3] += at(lp, tr.corners[0]["z0"])
    return out


# ---------------------------------------------------------------------------------------
# Pourquoi c'est plus lent : règles de pilotage, du plus coûteux au moins coûteux
# ---------------------------------------------------------------------------------------
def explain(cur: dict, ref: dict, dph, mine: bool = True) -> list:
    """Compare un passage (ou la médiane de plusieurs) à la cible. Renvoie des constats triés :
    {phase, w, code, what, do}. `mine` : la cible est un de tes propres passages."""
    out = []
    who = "quand tu passes vite ici" if mine else "la référence"

    def diff(k):
        a, b = cur.get(k), ref.get(k)
        return None if a is None or b is None else a - b

    def add(phase, w, code, what, do):
        out.append({"phase": phase, "w": w, "code": code, "what": what, "do": do})
    L = dict(zip(PHASES, dph))
    d = diff("bp")
    vb = ref.get("vb") or 150
    if d is not None:
        if d > max(4, 0.018 * vb):
            add("brake", d / 6 + 30 * max(L["brake"], 0), "early",
                f"Tu freines {d:.0f} m plus tôt ({cur['bp']:.0f} m avant la corde, contre {ref['bp']:.0f} m {who}).",
                f"Retarde ton repère par paliers de 3 m, jusqu'à {ref['bp']:.0f} m avant la corde, sans changer le reste.")
        elif d < -max(4, 0.018 * vb) and (L["entry"] + L["exit"] > 0.03):
            add("entry", -d / 6 + 30 * max(L["entry"] + L["exit"], 0), "late",
                f"Tu freines {-d:.0f} m plus tard que {who}, mais tu le repaies ensuite : la voiture n'est pas prête à tourner.",
                f"Reviens à un freinage vers {ref['bp']:.0f} m avant la corde : entrer un peu moins vite fait gagner la sortie.")
    d = diff("pk")
    if d is not None and d < -9 and ref["pk"] > 40:
        add("brake", -d / 12 + 20 * max(L["brake"], 0), "soft",
            f"Tu appuies moins fort : {cur['pk']:.0f} % de pédale, contre {ref['pk']:.0f} %.",
            "Monte à la pression maximale tout de suite, puis relâche progressivement en approchant de la corde.")
    d = diff("att")
    if d is not None and d > 0.10:
        add("brake", d * 6 + 15 * max(L["brake"], 0), "slowatt",
            f"Ton attaque de frein est lente : {cur['att']:.2f} s pour atteindre le maximum, contre {ref['att']:.2f} s.",
            "Le premier coup de pédale doit être franc : c'est à haute vitesse que la voiture freine le mieux.")
    if (cur.get("nb") or 0) >= 1.6 and (ref.get("nb") or 0) < 1.6:
        add("brake", 1.2 + 15 * max(L["brake"], 0), "double", "Tu freines en plusieurs fois.",
            "Une seule pression, puis un seul relâché continu.")
    d = diff("coast")
    if d is not None and d > 0.12:
        add("entry", d * 6 + 20 * max(L["entry"], 0), "coast",
            f"La voiture roule en roue libre {cur['coast']:.2f} s (contre {ref['coast']:.2f} s) : ni frein ni gaz.",
            "Garde un filet de frein jusqu'à la corde, puis enchaîne directement sur les gaz.")
    d = diff("trail")
    if d is not None and d < -8 and 10 < ref["trail"] < 90:
        add("entry", -d / 10 + 20 * max(L["entry"], 0), "trail",
            f"Tu lâches le frein {-d:.0f} m trop tôt : tu ne freines plus en entrant ({cur['trail']:.0f} m contre {ref['trail']:.0f} m).",
            "Prolonge un frein léger après avoir commencé à tourner : il garde du poids sur l'avant et la voiture tourne mieux.")
    d = diff("vmin")
    if d is not None:
        if d < -2.0:
            add("entry", -d / 2 + 30 * max(L["entry"], 0), "slowmin",
                f"Tu passes {-d:.0f} km/h moins vite au point le plus lent ({cur['vmin']:.0f} contre {ref['vmin']:.0f} km/h).",
                "Relâche le frein un peu plus tôt et laisse rouler la voiture jusqu'à la corde.")
        elif d > 2.0 and L["exit"] + L["straight"] > 0.03:
            add("exit", d / 2 + 30 * max(L["exit"] + L["straight"], 0), "fastmin",
                f"Tu entres trop vite : {cur['vmin']:.0f} km/h au point le plus lent contre {ref['vmin']:.0f}, et la sortie en souffre.",
                "Accepte de perdre 2 ou 3 km/h en entrée pour remettre les gaz plus tôt.")
    d = diff("ton")
    if d is not None and d > 5:
        add("exit", d / 6 + 30 * max(L["exit"], 0), "lategas",
            f"Tu remets les gaz {d:.0f} m plus tard.",
            "Dès que tu commences à redresser le volant, commence à accélérer, doucement.")
    d = diff("tfull")
    if d is not None and d > 9:
        add("exit", d / 9 + 30 * max(L["exit"], 0), "latefull",
            f"Tu es à fond {d:.0f} m plus tard ({cur['tfull']:.0f} m après la corde, contre {ref['tfull']:.0f} m).",
            "Prépare la sortie : ligne plus large en entrée, corde un peu plus tard, puis une seule montée de gaz.")
    if (cur.get("lifts") or 0) >= 0.9 and (ref.get("lifts") or 0) < 0.6:
        add("exit", 1.5 + 25 * max(L["exit"], 0), "hesit",
            "Tu hésites sur les gaz : tu accélères puis tu relèves le pied.",
            "Attends un peu plus avant d'accélérer, mais ne relâche plus ensuite.")
    d = diff("gap")
    if d is not None and d > 0.5:
        add("entry", d * 1.5 + 15 * max(L["entry"] + L["exit"], 0), "apex",
            f"Tu rates la corde de {d:.1f} m de plus que {who}.",
            "Regarde la corde avant de tourner : la roue intérieure doit frôler le vibreur.")
    d = diff("clip")
    if d is not None and not cur.get("_long") and abs(d) < 45 and abs(ref.get("gap") or 0) < 2.5 and (cur.get("gap") or 9) < 2.5:
        if d < -7:
            add("exit", -d / 9 + 20 * max(L["exit"], 0), "earlyapex",
                f"Ta corde est {-d:.0f} m trop tôt : tu dois resserrer en sortie.",
                "Tourne un peu plus tard et vise la corde plus loin : tu pourras ouvrir le volant en accélérant.")
        elif d > 9:
            add("entry", d / 12 + 15 * max(L["entry"], 0), "lateapex",
                f"Ta corde est {d:.0f} m plus tard : tu rallonges l'entrée.",
                "Commence à tourner un peu plus tôt.")
    d = diff("room_in")
    if d is not None and d > 0.8:
        add("entry", d + 15 * max(L["entry"] + L["exit"], 0), "narrow",
            f"Tu entres {d:.1f} m trop à l'intérieur : le virage devient plus serré.",
            "Colle-toi au bord extérieur avant de tourner.")
    d = diff("room_out")
    if d is not None and d > 0.9:
        add("exit", d + 15 * max(L["exit"] + L["straight"], 0), "unused",
            f"Il reste {cur['room_out']:.1f} m de piste inutilisés en sortie (contre {ref['room_out']:.1f} m).",
            "Laisse la voiture s'élargir jusqu'au vibreur extérieur : moins de volant, plus de vitesse.")
    d = diff("us")
    if d is not None and d > 6:
        add("entry", d / 6 + 20 * max(L["entry"] + L["exit"], 0), "push",
            f"La voiture sous-vire : {d:.0f}° de volant en plus pour la même courbe.",
            "Braquer plus ne sert à rien une fois l'avant saturé : ralentis un peu plus tôt, ou rends du volant.")
    d = diff("tail")
    if d is not None and d > 2.5:
        add("exit", d / 3 + 20 * max(L["exit"], 0), "slide",
            f"L'arrière glisse davantage ({cur['tail']:.0f}° contre {ref['tail']:.0f}°) : ça use les pneus et freine la voiture.",
            "Remets les gaz plus progressivement, volant déjà en train de revenir.")
    d = diff("vex")
    if d is not None and d < -2.5 and not any(o["phase"] == "exit" for o in out):
        add("exit", -d / 3 + 25 * max(L["exit"] + L["straight"], 0), "slowexit",
            f"Tu sors {-d:.0f} km/h moins vite.",
            "La vitesse de sortie se paie sur toute la ligne droite : privilégie une entrée plus calme.")
    d = diff("full")
    if d is not None and d < -8 and L["straight"] > 0.02:
        add("straight", 20 * L["straight"] - d / 20, "notfull",
            f"Tu n'es à fond que {cur['full']:.0f} % de la ligne droite (contre {ref['full']:.0f} %).",
            "Si ce n'est pas pour économiser du carburant ou de l'énergie, garde le pied au plancher jusqu'au repère de freinage.")
    elif L["straight"] > 0.04 and not any(o["phase"] == "exit" for o in out):
        ah = cur.get("ahead")
        add("straight", 12 * L["straight"], "straight",
            "La perte est dans la ligne droite, pas dans le virage.",
            "Une voiture devant toi te gêne." if ah and ah < 1.2 else
            "Vérifie l'aspiration, l'énergie et les passages de rapport : le pilotage du virage n'est pas en cause.")
    out.sort(key=lambda o: -o["w"])
    return out


# ---------------------------------------------------------------------------------------
# Construction de la piste à partir des tours
# ---------------------------------------------------------------------------------------
def usable_base(lp: Lap, L: float) -> bool:
    m = lp.meta
    if not m.get("complete") or not m.get("time") or m.get("pit"):
        return False
    d = float(np.sum(0.5 * (lp.v[1:] + lp.v[:-1]) * np.diff(lp.t)))
    return d > 0.9 * L if L > 0 else d > 800


def build_track(name: str, length: float, laps: list) -> Track | None:
    """Piste à partir du tour complet le plus rapide (valide si possible)."""
    cand = [lp for lp in laps if usable_base(lp, length)]
    if not cand:
        return None
    cand.sort(key=lambda lp: (not lp.meta.get("valid"), lp.meta["time"]))
    lp = cand[0]
    tr = Track(name, length)
    x, y, t = lp.f["x"], lp.f["y"], lp.t
    if t[0] > 0.004 and len(t) > 4:          # premier point : exactement sur la ligne
        vx, vy = (x[3] - x[0]) / (t[3] - t[0]), (y[3] - y[0]) / (t[3] - t[0])
        x, y = np.r_[x[0] - vx * t[0], x], np.r_[y[0] - vy * t[0], y]
    keep = np.r_[True, np.hypot(np.diff(x), np.diff(y)) > 0.02]
    tr.set_path(x[keep], y[keep])
    place(lp, tr)
    v = on_grid(lp, lp.v)
    v = np.where(np.isfinite(v), v, np.nanmedian(v))
    tr.find_corners(v)
    _mono(lp, tr)
    onset = []
    for i, c in enumerate(tr.corners):
        a = tr.corners[i - 1]["ap"] if i else 0.0
        ia, ib = int(np.searchsorted(lp.sm, a)), int(np.searchsorted(lp.sm, c["ap"]))
        q = None
        if ib - ia > 4:
            rr = runs(lp.f["brk"][ia:ib] > 0.05, lp.t[ia:ib], 0.08, 0.1)
            if rr:
                q = rr[0][0] if len(rr) == 1 else max(rr, key=lambda p: p[1] - p[0])[0]
            else:
                th = lp.f["thr"][ia:ib]
                lf = runs(th < 0.9, lp.t[ia:ib], 0.1, 0.1)
                q = lf[-1][0] if lf and lf[-1][0] > 0 else None
        onset.append(float(lp.sm[ia + q]) if q is not None else None)
        c["flat"] = q is None
    tr.set_zones(onset)
    return tr


def _mono(lp: Lap, tr: Track):
    lp.sm = np.maximum.accumulate(lp.s)
    lp.ds = tr.ds


def lateral_sign(laps, tr: Track) -> float | None:
    """Sens de l'écart latéral donné par le jeu, trouvé en comparant deux tours au même endroit."""
    grid = np.arange(0, tr.L, 15.0)
    cols = []
    for lp in laps:
        sc = lp.sc
        if sc.get("plr") is None or len(sc["plr"]) < 50:
            continue
        tc = np.asarray(sc["tc"], float)
        s = np.interp(tc, lp.t, lp.sm)
        o = np.argsort(s)
        cols.append((np.interp(grid, s[o], np.asarray(sc["plr"], float)[o]),
                     np.interp(grid, lp.sm, lp.n)))
    if len(cols) < 2:
        return None
    acc = 0.0
    for (p1, n1), (p2, n2) in zip(cols, cols[1:]):
        acc += float(np.sum(np.clip(p1 - p2, -3, 3) * np.clip(n1 - n2, -3, 3)))
    return None if abs(acc) < 1.0 else (1.0 if acc > 0 else -1.0)


def learn_edges(tr: Track, laps, sign: float | None):
    prj, sl, el, sr, er = [], [], [], [], []
    for lp in laps:
        ok = np.ones(len(lp.s), bool)
        if all(f"surf{q}" in lp.f for q in range(4)):
            ok = ~np.any([np.isin(lp.f[f"surf{q}"], OFF_SURF) for q in range(4)], axis=0)
        ok &= np.abs(lp.beta) < 0.6
        prj.append((lp.s, lp.n, ok))
        sc = lp.sc
        if sign and sc.get("edge") is not None and len(sc["edge"]) > 30:
            tc = np.asarray(sc["tc"], float)
            n = np.interp(tc, lp.t, lp.n)
            s = np.interp(tc, lp.t, lp.sm)
            p, e = np.asarray(sc["plr"], float), np.asarray(sc["edge"], float)
            pos = n + sign * (e - p)
            left = pos > n
            good = (np.abs(e) > 1.5) & (np.abs(e) < 20)
            for m, S, E in ((left & good, sl, el), (~left & good, sr, er)):
                S.extend(s[m])
                E.extend(pos[m])
    se = (np.array(sl), np.array(el), np.array(sr), np.array(er)) if len(sl) + len(sr) > 60 else None
    tr.learn_edges(prj, se)


# ---------------------------------------------------------------------------------------
# Analyse d'une séance
# ---------------------------------------------------------------------------------------
NUM_KEYS = ("vmin", "svmin", "steer", "turn", "vin", "bp", "vb", "pk", "nb", "att", "rel", "trail", "dec",
            "abs", "ton", "tfull", "tramp", "lifts", "coast", "over", "tc", "vex", "vend", "n_in", "n_ap",
            "n_out", "clip", "gap", "room_in", "room_out", "us", "tail", "rev", "use", "gear", "ahead", "boff", "full")
DRAMA = ("spin", "off", "hit", "loss")


def median_metrics(ms: list) -> dict:
    out = {}
    for k in NUM_KEYS:
        v = [m[k] for m in ms if m.get(k) is not None]
        out[k] = float(np.mean(v)) if (v and k in ("nb", "lifts", "rev")) else (float(np.median(v)) if v else None)
    return out


def prepare(laps: list, wheel_deg: float = 0.0, car: Car | None = None, sg: dict | None = None):
    """Signes, dérivées, modèle de la voiture, équilibre."""
    sg = sg or signs(laps)
    for lp in laps:
        apply_signs(lp, sg)
        derive(lp)
    if car is None:
        src = [lp for lp in laps if lp.meta.get("complete")] or laps
        car = Car().fit(src, wheel_deg)
    for lp in laps:
        lp.half = car.wheel_deg / 2
        balance(lp, car)
    return car, sg


class Ref:
    """Tour de référence déjà placé sur la piste."""

    def __init__(self, lp: Lap, tr: Track, label: str, mine: bool = True, key: str = ""):
        self.lp, self.label, self.mine, self.key = lp, label, mine, key
        self.T = lp.T
        self.m = [corner_metrics(lp, tr, i) for i in range(len(tr.corners))]
        self.z = [zone_time(lp, tr, i) for i in range(len(tr.corners))]


def analyse(laps: list, tr: Track, car: Car, ref: Ref | None = None, meta: dict | None = None) -> dict:
    """Le rapport complet d'une séance. `laps` : tours préparés (voir prepare)."""
    meta = meta or {}
    for lp in laps:
        if lp.s is None or getattr(lp, "sm", None) is None:
            place(lp, tr)
        _mono(lp, tr)
    nC = len(tr.corners)
    ok = [lp for lp in laps if lp.ok and not lp.meta.get("pit")]
    valid = [lp for lp in ok if lp.meta.get("valid")]
    pool = valid or ok
    best = min(pool, key=lambda lp: lp.meta["time"]) if pool else None
    if ref is None and best is not None:
        ref = Ref(best, tr, "ton meilleur tour de la séance", True, f"lap:{best.meta['n']}")
    th = thresholds([lp for lp in ok if lp.full] or [])
    refT = ref.T if ref is not None else None
    tmax = best.meta["time"] * 1.09 if best is not None else 0
    rows = []
    for lp in laps:
        lp.ev = events(lp, tr, th)
        event_costs(lp.ev, lp, refT if lp is not (ref.lp if ref else None) else (best.T if best is not None else None), tr)
        lp.m = [corner_metrics(lp, tr, i) if lp.ok else None for i in range(nC)]
        lp.z = [zone_time(lp, tr, i) if lp.ok else None for i in range(nC)]
        lp.bad = set()
        for e in lp.ev:
            if e["kind"] in DRAMA:
                lp.bad.add(e["c"])
                lp.bad.add((e["c"] + 1) % nC if nC else 0)
    # passages propres par virage
    passes = []
    for i in range(nC):
        ps = [(lp.z[i], lp) for lp in ok if lp.z[i] and lp.m[i] and i not in lp.bad
              and (lp.meta.get("yellow") or 0) < 0.05 and lp.meta["time"] < tmax]
        free = [p for p in ps if not (p[1].m[i].get("ahead") and p[1].m[i]["ahead"] < 1.0)]
        passes.append(free if len(free) >= 3 else ps)
    corners = [corner_report(tr, i, passes[i], ref, ok) for i in range(nC)]
    # temps théorique : meilleur passage de chaque virage, sur des tours valides
    theo = None
    if pool and nC:
        bz = []
        for i in range(nC):
            z = [lp.z[i] for lp in pool if lp.z[i] and not any(e["c"] == i and e["kind"] in ("off", "tl") for e in lp.ev)]
            bz.append(min(z) if z else best.z[i])
        theo = float(sum(bz))
    for lp in laps:
        rows.append(lap_row(lp, tr, ref, best))
    clean = [lp for lp in pool if lp.meta["time"] < tmax and not any(e["kind"] in DRAMA for e in lp.ev)]
    times = [lp.meta["time"] for lp in clean]
    res = {
        "engine": ENGINE, "track": track_json(tr), "laps": rows,
        "best": best.meta["n"] if best else None, "best_time": best.meta["time"] if best else None,
        "ref": {"label": ref.label, "time": ref.lp.meta.get("time"), "mine": ref.mine, "key": ref.key} if ref else None,
        "theo": r1(theo, 3), "count": len(ok), "valid": len(valid), "clean": len(clean),
        "median": r1(med(times), 3), "std": r1(float(np.std(times)), 3) if len(times) > 2 else None,
        "car": car.dump(), "full": bool(laps and any(lp.full for lp in laps)), "th": th,
        "corners": corners,
    }
    res["priorities"] = priorities(corners, ok)
    res["strengths"] = strengths(corners)
    res["events"] = event_summary(ok or laps, tr)
    res["balance"] = balance_map(ok, tr)
    for row, lp in zip(rows, laps):               # équilibre tour par tour : sert à comparer les réglages
        row["setup"] = lp.meta.get("setup")
        if lp.ok and not lp.meta.get("pit"):
            row["bal"] = {f"{a}.{b}": [c["us"], c["tail"], c["n"]] for a, q in balance_map([lp], tr).items() for b, c in q.items() if c}
    res["tyres"] = tyre_report(laps, meta)
    res["energy"] = energy_report(laps, meta)
    res["style"] = style_report(ok, tr, corners, car, res)
    res["setup"] = setup_hints(res, tr)
    res["trend"] = trend(clean, tmax)
    res["gg"] = gg(ok[-6:], car)
    return fr_text(res)


_TEXT_KEYS = ("what", "do", "text", "why", "say", "note", "try", "sure")


def fr_text(o, inside=False):
    """Virgule décimale dans les phrases (pas dans les noms ni les nombres bruts)."""
    if isinstance(o, str):
        return re.sub(r"(?<=\d)\.(?=\d)", ",", o) if inside else o
    if isinstance(o, dict):
        return {k: fr_text(v, k in _TEXT_KEYS and not isinstance(v, (int, float))) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [fr_text(v, inside) for v in o]
    return o


def track_json(tr: Track) -> dict:
    return {"name": tr.name, "L": round(tr.L, 1), "corners": [
        {k: (round(v, 1) if isinstance(v, float) else v) for k, v in c.items()} | {"label": tr.label(i)}
        for i, c in enumerate(tr.corners)]}


def corner_report(tr: Track, i: int, ps: list, ref: Ref | None, ok: list) -> dict:
    c = tr.corners[i]
    out = {"i": i, "label": tr.label(i), "n": len(ps), "flat": bool(c.get("flat")), "gain": 0.0, "why": [],
           "times": [[lp.meta["n"], r1(z, 3)] for z, lp in ps]}
    if not ps:
        return out
    zs = sorted(z for z, _lp in ps)
    out["med"], out["best"] = r1(float(np.median(zs)), 3), r1(zs[0], 3)
    out["spread"] = r1(float(np.percentile(zs, 75) - np.percentile(zs, 25)), 3) if len(zs) > 3 else None
    cur = median_metrics([lp.m[i] for _z, lp in ps])
    out["cur"] = {k: r1(v, 2) for k, v in cur.items()}
    fast = sorted(ps, key=lambda p: p[0])
    fast = fast[:max(1, min(5, round(len(ps) * 0.25)))]
    best_pass = fast[0]
    out["best_lap"] = best_pass[1].meta["n"]
    marks = list((ref.m[i] or best_pass[1].m[i])["marks"] if ref is not None and ref.m[i] else best_pass[1].m[i]["marks"])
    # la remise des gaz se termine là où les deux sont à fond : le temps perdu tombe dans la bonne phase
    if cur.get("tfull") is not None:
        marks[3] = min(max(marks[3], c["ap"] + cur["tfull"]), max(marks[3], c["z1"] - 30))
    ext = ref is not None and ref.m[i] is not None and (not ref.mine or ref.z[i] < fast[-1][0] - 0.005)
    if ext:                                   # la référence fait mieux que tes meilleurs passages du jour
        tgt, tz, tph, mine = ref.m[i], ref.z[i], phase_times(ref.lp, tr, i, marks), ref.mine
        out["target"] = ref.label
    else:
        tgt = median_metrics([lp.m[i] for _z, lp in fast])
        tz = float(np.mean([z for z, _ in fast]))
        tph = np.mean([phase_times(lp, tr, i, marks) for _z, lp in fast], axis=0)
        mine = True
        out["target"] = "tes meilleurs passages" if len(fast) > 1 else "ton meilleur passage"
    out["tgt"] = {k: r1(tgt.get(k), 2) for k in NUM_KEYS}
    out["tgt_time"] = r1(tz, 3)
    ph = np.median([phase_times(lp, tr, i, marks) for _z, lp in ps], axis=0)
    dph = [float(a - b) for a, b in zip(ph, tph)]
    out["phases"] = [r1(x, 3) for x in dph]
    out["gain"] = r1(max(0.0, float(np.median(zs)) - tz), 3)
    out["marks"] = [r1(x, 1) for x in marks]
    if out["gain"] > 0.015:
        cur["_long"] = c["s1"] - c["s0"] > 150
        out["why"] = [{k: (r1(v, 2) if k == "w" else v) for k, v in w.items()} for w in explain(cur, tgt, dph, mine)[:4]]
    # ce qui fait vraiment varier ton temps ici
    if len(ps) >= 7:
        z = np.array([p[0] for p in ps])
        if np.std(z) > 0.02:
            best_r = None
            for k, lab in (("bp", "ton point de freinage"), ("vmin", "ta vitesse au point le plus lent"),
                           ("vex", "ta vitesse de sortie"), ("tfull", "l'endroit où tu es à fond"),
                           ("gap", "la distance à la corde"), ("ton", "l'endroit où tu reprends les gaz"),
                           ("trail", "ton frein en entrée")):
                x = [p[1].m[i].get(k) for p in ps]
                if any(q is None for q in x) or np.std(x) < 1e-6:
                    continue
                r = float(np.corrcoef(_rank(x), _rank(z))[0, 1])       # rangs : un tour à part ne décide pas
                if best_r is None or abs(r) > abs(best_r[0]):
                    best_r = (r, k, lab)
            if best_r and abs(best_r[0]) >= 0.7:
                out["key"] = {"r": r1(best_r[0], 2), "k": best_r[1], "text": f"Ton temps ici dépend surtout de {best_r[2]}."}
    return out


def _rank(a):
    a = np.asarray(a, float)
    r = np.empty(len(a))
    r[np.argsort(a, kind="stable")] = np.arange(len(a))
    return r


def lap_row(lp: Lap, tr: Track, ref: Ref | None, best) -> dict:
    m = lp.meta
    row = {k: m.get(k) for k in ("n", "lap", "time", "s1", "s2", "s3", "valid", "pit", "complete", "aids", "cond", "yellow")}
    row["ok"] = lp.ok
    row["events"] = [{k: v for k, v in e.items() if k not in ("i", "j")} for e in lp.ev]
    row["vmax"] = r1(float(np.max(lp.v)) * 3.6, 0)
    ah = lp.f.get("ahead")
    row["traffic"] = r1(float(np.mean((ah > 0.01) & (ah < 1.0))), 2) if ah is not None and len(ah) else None
    if lp.ok:
        row["z"] = [r1(z, 3) for z in lp.z]
        if ref is not None:
            row["dz"] = [r1(z - q, 3) for z, q in zip(lp.z, ref.z)]
            order = sorted(range(len(lp.z)), key=lambda i: -(lp.z[i] - ref.z[i]))[:4]
            top = []
            for i in order:
                loss = lp.z[i] - ref.z[i]
                if loss < 0.03:
                    break
                ev = [e for e in lp.ev if e["c"] == i and e["kind"] not in ("tl",) and e["sev"] >= 2]
                why, code = None, ""
                if ev:
                    e = max(ev, key=lambda e: (e.get("cost") or 0, e["sev"]))
                    why, code = e["text"], e["kind"]
                elif lp.m[i] and ref.m[i]:
                    mk = list(ref.m[i]["marks"])
                    mk[3] = min(max(mk[3], lp.m[i]["marks"][3]), max(mk[3], mk[4] - 30))
                    dph = [a - b for a, b in zip(phase_times(lp, tr, i, mk), phase_times(ref.lp, tr, i, mk))]
                    ex = explain(lp.m[i], ref.m[i], dph, ref.mine)
                    code = ex[0]["code"] if ex else ""
                    why = ex[0]["what"] if ex else f"Perdu surtout {PHASE_FR[PHASES[int(np.argmax(dph))]]}."
                top.append({"c": i, "label": tr.label(i), "loss": r1(loss, 3), "why": why, "code": code})
            row["top"] = top
    row["_m"] = [{k: r1(v, 2) for k, v in x.items() if k in NUM_KEYS} if x else None for x in lp.m]
    return row


def priorities(corners: list, ok: list) -> list:
    """Les virages où travailler en premier : gain possible par tour, avec la cause principale."""
    out = []
    for c in corners:
        if c["gain"] >= 0.02 and c["n"] >= 1:
            w = c["why"][0] if c["why"] else None
            ph = PHASES[int(np.argmax(c["phases"]))] if c.get("phases") else None
            out.append({"c": c["i"], "label": c["label"], "gain": c["gain"], "n": c["n"],
                        "phase": PHASE_FR.get(ph), "what": w["what"] if w else
                        f"Le temps se perd {PHASE_FR.get(ph, 'ici')}, sans geste unique en cause.",
                        "do": w["do"] if w else "Compare tes courbes à celles de ton meilleur passage dans l'onglet Virages.",
                        "sure": "solide" if c["n"] >= 6 else ("à confirmer" if c["n"] >= 3 else "un seul passage comparé")})
    out.sort(key=lambda p: -p["gain"])
    return out[:8]


def strengths(corners: list) -> list:
    good = [c for c in corners if c["n"] >= 4 and not c["flat"] and c.get("spread") is not None]
    good.sort(key=lambda c: (c["gain"] or 0) + (c["spread"] or 0))
    return [{"c": c["i"], "label": c["label"], "spread": c["spread"], "gain": c["gain"]} for c in good[:3]
            if c["gain"] < 0.08 and c["spread"] < 0.12]


def event_summary(laps: list, tr: Track) -> dict:
    by, hot = {}, {}
    for lp in laps:
        for e in lp.ev:
            if e.get("minor"):
                continue
            b = by.setdefault(e["kind"], {"n": 0, "cost": 0.0, "sev3": 0})
            b["n"] += 1
            b["cost"] += max(0.0, e.get("cost") or 0.0)
            b["sev3"] += e["sev"] == 3
            if e["kind"] != "tl" and e["sev"] >= 1:
                h = hot.setdefault(e["c"], {"n": 0, "cost": 0.0, "kinds": {}, "cause": {}})
                h["n"] += 1
                h["cost"] += max(0.0, e.get("cost") or 0.0)
                h["kinds"][e["kind"]] = h["kinds"].get(e["kind"], 0) + 1
                h["cause"][e["cause"]] = h["cause"].get(e["cause"], 0) + 1
    n = max(1, len(laps))
    for b in by.values():
        b["cost"] = r1(b["cost"], 2)
        b["per_lap"] = r1(b["n"] / n, 2)
    spots = []
    for c, h in hot.items():
        k = max(h["kinds"], key=h["kinds"].get)
        spots.append({"c": c, "label": tr.label(c) if tr.corners else "—", "n": h["n"], "cost": r1(h["cost"], 2),
                      "kind": k, "kinds": h["kinds"], "name": KINDS[k], "cause": max(h["cause"], key=h["cause"].get)})
    spots.sort(key=lambda s: (-s["cost"], -s["n"]))
    return {"by": by, "spots": spots[:8], "laps": len(laps)}


def balance_map(laps: list, tr: Track) -> dict:
    """Tendance de la voiture à la limite : vitesse (lent, moyen, rapide) × moment du virage."""
    cls = ("slow", "mid", "fast")
    acc = {(a, b): [[], [], 0] for a in cls for b in ("entry", "mid", "exit")}
    for lp in laps:
        for i, m in enumerate(lp.m):
            if not m or i in lp.bad or tr.corners[i].get("flat"):
                continue
            k = "slow" if m["vmin"] < 110 else ("mid" if m["vmin"] < 170 else "fast")
            _z, a, b, c, _e = m["marks"]
            span = max(8.0, (b - a) * 0.35)
            for ph, x0, x1 in (("entry", a, b - span), ("mid", b - span, b + span), ("exit", b + span, max(c, b + span + 5))):
                i0, i1 = int(np.searchsorted(lp.sm, x0)), int(np.searchsorted(lp.sm, x1))
                if i1 - i0 < 3:
                    continue
                w = lp.use[i0:i1] > 0.65
                if w.sum() < 3:
                    continue
                q = acc[(k, ph)]
                q[0].append(float(np.mean(lp.us[i0:i1][w]) / max(25.0, float(np.mean(lp.pred[i0:i1][w])))))
                q[1].append(float(np.percentile(lp.tail[i0:i1][w], 75)))
                q[2] += 1
    out = {}
    for (a, b), (us, ta, n) in acc.items():
        out.setdefault(a, {})[b] = {"us": r1(100 * float(np.median(us)), 0), "tail": r1(float(np.median(ta)), 1), "n": n} if us else None
    return out


def _temp(a):
    """Température en °C, que le fichier soit en kelvins ou non."""
    a = np.asarray(a, float)
    return a - 273.15 if len(a) and np.median(a) > 200 else a


def tyre_report(laps: list, meta: dict) -> dict | None:
    rows = []
    bt_min = None
    for lp in laps:
        if "bt0" in lp.sl and len(lp.sl["bt0"]):
            q = min(float(np.min(lp.sl[f"bt{i}"])) for i in range(4))
            bt_min = q if bt_min is None else min(bt_min, q)
    # freins : le jeu donne des kelvins ; un fichier déjà en °C descend sous 270 quelque part
    kelvin = (bt_min or 0) > 270 and meta.get("bt_unit") != "C"
    for lp in laps:
        sl = lp.sl
        if "tm0" not in sl or len(sl["tm0"]) < 20:
            continue
        w = []
        for i in range(4):
            L, M, R = (_temp(sl[f"{k}{i}"]) for k in ("tl", "tm", "tr"))
            inn, out = (R, L) if i in (0, 2) else (L, R)
            bt = np.asarray(sl.get(f"bt{i}", [0.0]), float) - (273.15 if kelvin else 0)
            wear = np.asarray(sl.get(f"wear{i}", [1.0]), float)
            w.append({"in": r1(np.mean(inn)), "mid": r1(np.mean(M)), "out": r1(np.mean(out)),
                      "max": r1(max(np.max(inn), np.max(M), np.max(out))), "pr": r1(np.mean(sl[f"pr{i}"])) if f"pr{i}" in sl else None,
                      "wear": r1(100 * float(wear[-1]), 2), "use": r1(100 * float(wear[0] - wear[-1]), 3),
                      "bmax": r1(np.max(bt), 0), "bavg": r1(np.mean(bt), 0)})
        rows.append({"n": lp.meta["n"], "w": w})
    if not rows:
        return None
    opt = meta.get("tyre_opt") or [0, 0]
    return {"laps": rows, "opt": opt if opt and opt[0] and opt[0] > 20 else None}


def energy_report(laps: list, meta: dict) -> dict | None:
    fu, ve = [], []
    for lp in laps:
        if not lp.meta.get("complete") or lp.meta.get("pit"):
            continue
        for k, acc in (("fuel", fu), ("ve", ve)):
            a = lp.sl.get(k)
            if a is not None and len(a) > 10 and np.max(a) > 0:
                d = float(a[0] - a[-1])
                if d > 0:
                    acc.append([lp.meta["n"], d])
    if not fu and not ve:
        return None
    out = {}
    if fu:
        m = float(np.median([x[1] for x in fu]))
        out["fuel"] = {"per_lap": r1(m, 2), "laps": [[n, r1(x, 2)] for n, x in fu],
                       "range": r1(meta["fuel_cap"] / m, 1) if meta.get("fuel_cap") and m > 0.05 else None}
    if ve:
        m = float(np.median([x[1] for x in ve]))
        out["ve"] = {"per_lap": r1(100 * m, 2), "laps": [[n, r1(100 * x, 2)] for n, x in ve],
                     "range": r1(1 / m, 1) if m > 1e-3 else None}
    return out


def trend(pool: list, tmax: float) -> dict | None:
    pts = [(lp.meta["n"], lp.meta["time"]) for lp in pool if lp.meta["time"] < tmax]
    if len(pts) < 5:
        return None
    x, y = np.array(pts, float).T
    k = np.polyfit(x, y, 1)
    resid = float(np.std(y - np.polyval(k, x)))
    return {"slope": r1(k[0], 3), "resid": r1(resid, 3), "n": len(pts)}


def gg(laps: list, car: Car) -> dict | None:
    if not laps:
        return None
    ax = np.concatenate([lp.ax[::6] for lp in laps]) / G
    ay = np.concatenate([lp.ay[::6] for lp in laps]) / G
    v = np.concatenate([lp.v[::6] for lp in laps]) * 3.6
    if len(ax) > 2600:
        q = np.linspace(0, len(ax) - 1, 2600).astype(int)
        ax, ay, v = ax[q], ay[q], v[q]
    env = None
    if car.env_v is not None:
        env = [[r1(a * 3.6, 0), r1(b / G, 2)] for a, b in zip(car.env_v, car.env_a)]
    return {"ax": [r1(q, 2) for q in ax], "ay": [r1(q, 2) for q in ay], "v": [r1(q, 0) for q in v], "env": env}


# ---------------------------------------------------------------------------------------
# Ton style, avec les chiffres derrière chaque note
# ---------------------------------------------------------------------------------------
def style_report(laps: list, tr: Track, corners: list, car: Car, res: dict) -> dict | None:
    if not laps or not tr.corners:
        return None
    ms = [(i, m, lp) for lp in laps for i, m in enumerate(lp.m) if m and i not in lp.bad and not tr.corners[i].get("flat")]
    if len(ms) < 4:
        return None

    def clip(x):
        return float(np.clip(x, 0, 1))
    brk = [(i, m) for i, m, _l in ms if m.get("bp") is not None and m["pk"] > 35]
    ax = []

    def axis(key, name, score, text):
        ax.append({"k": key, "name": name, "score": int(round(100 * clip(score))), "text": text})
    if brk:
        dec = med([m["dec"] for _i, m in brk if m.get("dec")])
        att = med([m["att"] for _i, m in brk])
        sd = med([float(np.std([m["bp"] for j, m in brk if j == i])) for i in {i for i, _ in brk}
                  if sum(j == i for j, _ in brk) >= 3])
        bmax = car.brake_max / G
        s = 0.5 * clip((dec or 0) / (0.9 * bmax)) + 0.25 * (1 - clip((att - 0.15) / 0.6)) + \
            0.25 * (1 - clip(((sd if sd is not None else 4) - 1.5) / 9))
        axis("brake", "Freinage", s, f"{dec:.2f} g en appui sur le frein (maximum vu : {bmax:.2f} g), maximum atteint en "
             f"{att:.2f} s" + ((f", repère précis à ± {sd:.0f} m." if sd >= 1 else ", repère précis à moins d'un mètre près.") if sd is not None else "."))
        tr_ = [clip(m["trail"] / max(6.0, 0.65 * max(6.0, m["turn"] + m["svmin"]))) for i, m in brk
               if tr.corners[i]["angle"] > 35 and m["turn"] + m["svmin"] > 8]
        if tr_:
            share = float(np.median(tr_))
            axis("trail", "Frein en entrée", share, "Tu gardes du frein en tournant sur "
                 f"{_pct(share)} de la distance utile entre le braquage et le point le plus lent.")
    use = med([m["use"] for _i, m, _l in ms])
    lo = med([c["cur"]["vmin"] - c["tgt"]["vmin"] for c in corners if c.get("cur") and c.get("tgt") and c["tgt"].get("vmin")])
    axis("speed", "Vitesse de passage", 0.55 * clip((use - 60) / 32) + 0.45 * (1 - clip(-(lo or 0) / 7)),
         f"{use:.0f} % de l'adhérence disponible utilisée en virage ; {abs(lo or 0):.1f} km/h "
         + ("de moins" if (lo or 0) < 0 else "de plus") + " que tes meilleurs passages au point le plus lent.")
    dt = med([c["cur"]["tfull"] - c["tgt"]["tfull"] for c in corners if c.get("cur") and c.get("tgt") and c["tgt"].get("tfull") is not None
              and c["cur"].get("tfull") is not None])
    lf = float(np.mean([m["lifts"] for _i, m, _l in ms]))
    axis("gas", "Remise des gaz", 0.6 * (1 - clip((dt or 0) / 22)) + 0.4 * (1 - clip(lf / 0.7)),
         ("Tu es à fond au même endroit que" if abs(dt or 0) < 1.5 else f"Tu es à fond {abs(dt):.0f} m " + ("plus tard" if dt > 0 else "plus tôt") + " que")
         + f" dans tes meilleurs passages ; {lf:.1f} hésitation par virage en moyenne.")
    rv = float(np.mean([m["rev"] for _i, m, _l in ms]))
    axis("wheel", "Fluidité du volant", 1 - clip((rv - 1.0) / 6), f"{rv:.1f} changements de sens du volant par virage.")
    sd_n = [float(np.std([m["n_ap"] for j, m, _l in ms if j == i])) for i in {i for i, _m, _l in ms}
            if sum(j == i for j, _m, _l in ms) >= 3]
    gp = med([m["gap"] for i, m, _l in ms if m.get("gap") is not None and tr.corners[i]["angle"] > 35])
    if sd_n:
        q = float(np.median(sd_n))
        axis("line", "Trajectoire", 0.55 * (1 - clip((q - 0.15) / 1.0)) + 0.45 * (1 - clip(((gp if gp is not None else 0.6) - 0.3) / 2.0)),
             f"Ta corde varie de ± {q:.1f} m d'un tour à l'autre" + (f", à {max(0, gp):.1f} m du bord intérieur." if gp is not None else "."))
    if res.get("std") is not None and res.get("best_time"):
        rel = 100 * res["std"] / res["best_time"]
        axis("steady", "Régularité", 1 - clip((rel - 0.12) / 1.1), f"Tes tours varient de ± {res['std']:.2f} s ({rel:.2f} %).")
    w = {"spin": 9, "loss": 5, "off": 5, "hit": 3, "os": 1, "us": 0.8, "lock": 0.8, "wspin": 0.5, "tl": 0.6}
    evs = [e for lp in laps for e in lp.ev if not e.get("minor")]
    pts = sum(w.get(e["kind"], 0) * (0.5 + 0.5 * e["sev"]) for e in evs) / len(laps)
    nev = sum(1 for e in evs if e["kind"] != "tl") / len(laps)
    axis("control", "Maîtrise", 1 - clip(pts / 14), f"{nev:.1f} faute par tour en moyenne (glisses, blocages, sorties…)." if nev < 2 else f"{nev:.1f} fautes par tour en moyenne (glisses, blocages, sorties…).")
    # portrait en phrases
    say = []
    if brk:
        rel_ = med([m["rel"] for _i, m in brk])
        if att < 0.22:
            say.append("Tu attaques le frein d'un coup franc.")
        elif att > 0.5:
            say.append("Tu montes en pression lentement au freinage : c'est du temps perdu à haute vitesse.")
        if rel_ is not None and rel_ < 0.22:
            say.append("Tu relâches le frein d'un bloc, ce qui déséquilibre la voiture au moment de tourner.")
        elif rel_ is not None and rel_ > 0.7:
            say.append("Tu relâches le frein progressivement : bonne base pour faire tourner la voiture.")
        a_ = med([m["abs"] for _i, m in brk if m.get("abs") is not None])
        if a_ is not None and a_ > 55:
            say.append(f"L'ABS travaille pendant {a_:.0f} % de tes freinages : tu appuies plus que nécessaire.")
    co = med([m["coast"] for _i, m, _l in ms if m.get("bp") is not None])
    if co is not None and co > 0.3:
        say.append(f"Tu laisses la voiture en roue libre {co:.2f} s par virage en moyenne : ni frein, ni gaz.")
    vs = med([m["svmin"] for i, m, _l in ms if tr.corners[i]["angle"] > 45])
    if vs is not None:
        if vs < -9:
            say.append("Ton point le plus lent est avant la corde : style « en V », tourné vers la sortie.")
        elif vs > 7:
            say.append("Ton point le plus lent est après la corde : tu entres vite et tu le paies en sortie.")
    ra = med([m["tramp"] for _i, m, _l in ms])
    if ra is not None and ra < 0.35:
        say.append("Tu passes à fond très vite : efficace si l'arrière tient, sinon source de glisses.")
    elif ra is not None and ra > 1.6:
        say.append("Tu remets les gaz très progressivement : il y a peut-être de la marge en sortie.")
    return {"axes": ax, "say": say}


# ---------------------------------------------------------------------------------------
# Pistes de réglage (jamais des valeurs à appliquer les yeux fermés)
# ---------------------------------------------------------------------------------------
def setup_hints(res: dict, tr: Track) -> list:
    out = []
    bal = res.get("balance") or {}
    n = res.get("count") or 0

    def cell(a, b):
        return (bal.get(a) or {}).get(b)

    def add(what, tries, note=""):
        out.append({"what": what, "try": tries, "note": note})
    for sp, lab in (("slow", "virages lents"), ("mid", "virages moyens"), ("fast", "virages rapides")):
        e, m, x = (cell(sp, k) for k in ("entry", "mid", "exit"))
        us = [q["us"] for q in (e, m) if q and q["n"] >= 4 and q["us"] is not None]
        if us and float(np.mean(us)) > 45:
            add(f"Sous-virage marqué dans les {lab} ({np.mean(us):.0f} % de volant en plus que la normale).",
                ["moins d'appui arrière ou plus d'appui avant"] if sp == "fast" else
                ["barre antiroulis avant plus souple (ou arrière plus ferme)", "moins de précharge de différentiel",
                 "répartition de frein un peu plus vers l'arrière"],
                "Essaie d'abord côté pilotage : une entrée trop rapide donne exactement le même symptôme.")
        if x and x["n"] >= 4 and x["tail"] is not None and x["tail"] > 3.2:
            add(f"L'arrière glisse à l'accélération dans les {lab} ({x['tail']:.1f}° de trop).",
                ["antipatinage un cran plus haut", "barre antiroulis arrière plus souple"]
                + (["plus d'aileron arrière"] if sp == "fast" else []),
                "À confirmer si ça arrive aussi pneus chauds et sans à-coup sur les gaz.")
        if e and e["n"] >= 4 and e["tail"] is not None and e["tail"] > 3.0:
            add(f"L'arrière décroche en entrée dans les {lab} ({e['tail']:.1f}° de trop).",
                ["répartition de frein un peu plus vers l'avant", "plus de précharge de différentiel",
                 "plus d'aileron arrière" if sp == "fast" else "rétrogradages un peu plus tardifs"], "")
    lk = [e for r in res["laps"] for e in r["events"] if e["kind"] == "lock"]
    if n and len(lk) / n >= 0.7:
        fr = sum(1 for e in lk if any(q < 2 for q in e.get("wheels", [])))
        if fr > 0.75 * len(lk):
            add(f"{len(lk)} blocages en {n} tours, surtout à l'avant.",
                ["répartition de frein 0,5 à 1 % vers l'arrière", "ABS un cran plus haut"],
                "Vérifie aussi que tu relâches la pression quand la vitesse baisse.")
        elif fr < 0.25 * len(lk):
            add(f"{len(lk)} blocages en {n} tours, surtout à l'arrière.",
                ["répartition de frein 0,5 à 1 % vers l'avant", "rétrograder un peu plus tard"], "")
    ty = res.get("tyres")
    if ty and len(ty["laps"]) >= 3:
        last = ty["laps"][-min(4, len(ty["laps"])):]
        for i, w in enumerate(WHEEL_FR):
            inn, mid, out_ = (float(np.mean([r["w"][i][k] for r in last])) for k in ("in", "mid", "out"))
            if inn - out_ > 16:
                add(f"Pneu {w} : intérieur {inn - out_:.0f} °C plus chaud que l'extérieur.",
                    ["un peu moins de carrossage négatif"], "")
            elif out_ - inn > 6:
                add(f"Pneu {w} : extérieur {out_ - inn:.0f} °C plus chaud que l'intérieur.",
                    ["un peu plus de carrossage négatif"], "")
            edge = (inn + out_) / 2
            if mid - edge > 7:
                add(f"Pneu {w} : centre {mid - edge:.0f} °C plus chaud que les bords.", ["pression un peu plus basse"], "")
            elif edge - mid > 9:
                add(f"Pneu {w} : bords {edge - mid:.0f} °C plus chauds que le centre.", ["pression un peu plus haute"], "")
        if ty.get("opt"):
            for ax_, ids, o in (("avant", (0, 1), ty["opt"][0]), ("arrière", (2, 3), ty["opt"][1])):
                mt = float(np.mean([r["w"][i]["mid"] for r in last for i in ids]))
                if o and abs(mt - o) > 14:
                    add(f"Pneus {ax_} à {mt:.0f} °C en moyenne, pour un optimum annoncé par le jeu de {o:.0f} °C.",
                        ["volet de refroidissement de freins plus fermé", "attaquer davantage dans le tour de chauffe"] if mt < o else
                        ["moins de glisse en sortie (voir l'onglet Glisses)", "volet de refroidissement de freins plus ouvert"], "")
    return out[:9]
