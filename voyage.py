# -*- coding: utf-8 -*-
"""Le passage d'une app à l'autre : un vaisseau qui arrive sur une planète, ou qui s'en éloigne.

Chaque app est une planète. Entrer : on avance vers elle dans les étoiles, son disque grandit et la page
apparaît à sa surface jusqu'à remplir l'écran. Revenir à Orbit : exactement l'inverse, la page redevient la
planète, qui reprend sa place parmi les autres.

Tout dépend d'un seul nombre, l'altitude u : 0 = vue d'ensemble, 1 = posé sur la planète. L'aller et le retour
utilisent le même dessin. Les pages sont photographiées une fois avant le départ : pendant le vol, rien d'autre
n'est redessiné. L'horloge ne démarre qu'à la première image affichée : un PC occupé retarde le vol, il ne
l'avale pas.
"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient)
from PySide6.QtWidgets import QWidget

IN_MS, HOP_MS, OUT_MS = 1080, 1180, 980
MELT_MS = 200                          # page web : la photo s'efface sur la vraie page, au lieu de céder d'un coup
BASE = QColor(9, 8, 15)
SPRITE = 720                           # taille de la planète dessinée une fois puis agrandie


# --- calculs (sans Qt, testés seuls) ---------------------------------------------------------
def bezier(x: float, x1: float, y1: float, x2: float, y2: float) -> float:
    """Courbe d'accélération « cubic-bezier » : avancement du temps x (0..1) -> avancement du mouvement."""
    if x <= 0.0 or x >= 1.0:
        return max(0.0, min(1.0, x))
    lo, hi = 0.0, 1.0
    for _ in range(24):
        s = (lo + hi) / 2
        if 3 * (1 - s) ** 2 * s * x1 + 3 * (1 - s) * s * s * x2 + s ** 3 < x:
            lo = s
        else:
            hi = s
    s = (lo + hi) / 2
    return 3 * (1 - s) ** 2 * s * y1 + 3 * (1 - s) * s * s * y2 + s ** 3


def ramp(a: float, b: float, x: float) -> float:
    """0 avant a, 1 après b, en douceur entre les deux."""
    k = max(0.0, min(1.0, (x - a) / (b - a)))
    return k * k * (3 - 2 * k)


def altitude(p: float, out: bool) -> float:
    """Le pilotage : départ en douceur, croisière, long freinage avant de se poser."""
    return 1.0 - bezier(p, 0.50, 0.0, 0.16, 1.0) if out else bezier(p, 0.46, 0.0, 0.14, 1.0)


def camera(u: float, w: float, h: float, at, r0: float):
    """(x, y, rayon) du disque de la planète à l'altitude u. À u = 1 il couvre tout l'écran."""
    full = math.hypot(w, h) / 2 * 1.03
    r = r0 * (full / r0) ** u                       # grossissement constant : la sensation d'avancer
    k = ramp(0.0, 1.0, u)
    bank = math.sin(math.pi * u) * 0.035            # approche légèrement courbe, comme une mise en orbite
    dx, dy = w / 2 - at[0], h / 2 - at[1]
    return at[0] + dx * k - dy * bank, at[1] + dy * k + dx * bank, r


def page_scale(r: float, w: float, h: float) -> float:
    """Taille de la page sur le disque : elle le recouvre quand il est petit, puis se pose à 100 % pile."""
    f = lambda q: (1.0 + q ** -6) ** (-1.0 / 6)
    m = min(w, h)
    return f(max(1e-3, 2.6 * r / m)) / f(2.6 * (math.hypot(w, h) / 2 * 1.03) / m)


def layers(u: float, hop: bool) -> dict:
    """Ce qu'on voit à l'altitude u, de 0 (absent) à 1."""
    return {
        "scene": 0.0 if hop else 1.0 - ramp(0.10, 0.46, u),          # les autres planètes, les anneaux, le nom
        "left": 1.0 - ramp(0.0, 0.26, u) if hop else 0.0,            # la page quittée
        "stars": ramp(0.02, 0.20, u) * (1.0 - ramp(0.70, 0.94, u)),
        "body": ramp(0.0, 0.10, u),
        "halo": ramp(0.04, 0.34, u),
        "mark": 1.0 - ramp(0.30, 0.47, u),                           # le logo s'efface avant que la page arrive
        "page": ramp(0.43, 0.72, u),
        "shade": 1.0 - ramp(0.66, 0.97, u),
        "veil": 0.07 * ramp(0.50, 0.74, u) * (1.0 - ramp(0.76, 1.0, u)),
        "bg": ramp(0.45, 0.92, u),
    }


def star_field(n: int = 170, seed: int = 7):
    """[(angle, distance, profondeur, éclat, teinté ?)] : les étoiles proches filent plus vite que les lointaines."""
    rnd = random.Random(seed)
    return [(rnd.random() * 2 * math.pi, 0.05 + 1.05 * rnd.random() ** 0.8, 0.35 + 1.15 * rnd.random() ** 2,
             0.35 + 0.65 * rnd.random(), rnd.random() < 0.3) for _ in range(n)]


STARS = star_field()


def star_at(s, u: float, full: float):
    """Distance au point visé, pour une étoile à l'altitude u."""
    return s[1] * full * 0.42 * math.exp(s[2] * 1.9 * u)


def mix(c, d, k):
    return tuple(int(round(a + (b - a) * k)) for a, b in zip(c, d))


# --- dessin ----------------------------------------------------------------------------------
def _blank(w: int, h: int) -> QPixmap:
    pm = QPixmap(max(1, w), max(1, h))
    pm.fill(Qt.transparent)
    return pm


def mark_sprite(mark) -> QPixmap:
    """Le logo de l'app, net même de près."""
    pm = _blank(SPRITE, SPRITE)
    if mark is not None:
        qp = QPainter(pm)
        qp.setRenderHint(QPainter.Antialiasing)
        qp.translate(SPRITE / 2, SPRITE / 2)
        mark(qp, SPRITE / 2 - 1)
        qp.end()
    return pm


def planet_sprite(acc) -> QPixmap:
    """La planète telle qu'on la voit dans Orbit : un corps sombre à peine teinté."""
    pm = _blank(SPRITE, SPRITE)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.Antialiasing)
    c, r = SPRITE / 2, SPRITE / 2 - 1
    g = QRadialGradient(QPointF(c - r * 0.34, c - r * 0.40), r * 1.55)
    g.setColorAt(0.0, QColor(*mix((34, 30, 58), acc, 0.30)))
    g.setColorAt(0.45, QColor(*mix((22, 19, 40), acc, 0.10)))
    g.setColorAt(1.0, QColor(9, 8, 17))
    qp.setPen(Qt.NoPen)
    qp.setBrush(QBrush(g))
    qp.drawEllipse(QPointF(c, c), r, r)
    qp.end()
    return pm


def halo_sprite(acc) -> QPixmap:
    """L'atmosphère : une lueur autour du disque, plus vive du côté éclairé (en haut à gauche)."""
    pm = _blank(SPRITE, SPRITE)
    qp = QPainter(pm)
    c, edge = SPRITE / 2, 1 / 1.34                   # le disque occupe 1/1,34 du carré
    g = QRadialGradient(QPointF(c, c), c)
    lite = mix(acc, (255, 255, 255), 0.35)
    for pos, col, a in ((0.0, acc, 0), (edge * 0.94, acc, 0), (edge, lite, 215), (edge * 1.035, acc, 120),
                        (edge * 1.12, acc, 46), (1.0, acc, 0)):
        g.setColorAt(min(1.0, pos), QColor(*col, a))
    qp.fillRect(QRectF(0, 0, SPRITE, SPRITE), QBrush(g))
    qp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    k = QLinearGradient(QPointF(SPRITE * 0.14, SPRITE * 0.10), QPointF(SPRITE * 0.86, SPRITE * 0.92))
    k.setColorAt(0.0, QColor(0, 0, 0, 255))
    k.setColorAt(0.55, QColor(0, 0, 0, 120))
    k.setColorAt(1.0, QColor(0, 0, 0, 46))
    qp.fillRect(QRectF(0, 0, SPRITE, SPRITE), QBrush(k))
    qp.end()
    return pm


def shade_sprite() -> QPixmap:
    """L'ombre qui donne son volume à la sphère, côté nuit."""
    pm = _blank(SPRITE, SPRITE)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.Antialiasing)
    c, r = SPRITE / 2, SPRITE / 2
    g = QRadialGradient(QPointF(c - r * 0.30, c - r * 0.34), r * 1.48)
    g.setColorAt(0.0, QColor(6, 5, 13, 0))
    g.setColorAt(0.50, QColor(6, 5, 13, 26))
    g.setColorAt(0.80, QColor(6, 5, 13, 128))
    g.setColorAt(1.0, QColor(6, 5, 13, 220))
    qp.setPen(Qt.NoPen)
    qp.setBrush(QBrush(g))
    qp.drawEllipse(QPointF(c, c), r, r)
    qp.end()
    return pm


def _put(qp, pm, x: float, y: float, w: float, h: float):
    qp.drawPixmap(QRectF(x, y, w, h), pm, QRectF(pm.rect()))


def draw_flight(qp, w: float, h: float, u: float, speed: float, t: dict):
    """Une image du vol. speed : altitude gagnée par seconde (longueur des traînées). t : voir Voyage.fly."""
    hop = t["scene"] is None
    on = layers(u, hop)
    x, y, r = camera(u, w, h, t["at"], t["r"])
    full = math.hypot(w, h) / 2 * 1.03
    acc = t["acc"]
    qp.setRenderHint(QPainter.Antialiasing)
    qp.setRenderHint(QPainter.SmoothPixmapTransform)
    # le ciel, de la teinte de départ à celle d'arrivée (pixels remplacés : la transparence reste exacte)
    # arrivée sur une page web : fond plein, sinon elle se devinerait déjà à travers la fenêtre translucide
    solid = bool(t["web"])
    exact = QPainter.CompositionMode_SourceOver if solid else QPainter.CompositionMode_Source
    if solid:
        qp.fillRect(QRectF(0, 0, w, h), BASE)
    qp.setCompositionMode(exact)
    _put(qp, t["bg0"], 0, 0, w, h)
    if on["bg"] > 0.0:
        qp.setOpacity(on["bg"])
        _put(qp, t["bg1"], 0, 0, w, h)
    qp.setCompositionMode(QPainter.CompositionMode_SourceOver)
    if on["left"] > 0.0:                            # la page quittée : on la dépasse
        k = 1.0 + 0.34 * u
        qp.setOpacity(on["left"])
        _put(qp, t["left"], w / 2 * (1 - k), h / 2 * (1 - k), w * k, h * k)
    if on["scene"] > 0.0:                           # le système d'Orbit grossit autour de la planète visée
        k = r / t["r"]
        qp.setOpacity(on["scene"])
        _put(qp, t["scene"], x - t["at"][0] * k, y - t["at"][1] * k, w * k, h * k)
    if on["stars"] > 0.0:
        qp.setOpacity(on["stars"])
        tint = mix(acc, (255, 255, 255), 0.45)
        for s in STARS:
            d = star_at(s, u, full)
            a = s[0] + 0.16 * u
            ca, sa = math.cos(a), math.sin(a)
            px, py = x + d * ca, y + d * sa
            if not (-40 < px < w + 40 and -40 < py < h + 40) or d < r * 0.98:
                continue
            tail = min(70.0, d * s[2] * 1.9 * abs(speed) * 0.030)
            pen = QPen(QColor(*(tint if s[4] else (240, 236, 255)), int(215 * s[3])), 0.8 + 0.7 * s[2] * (0.5 + 0.5 * u))
            pen.setCapStyle(Qt.RoundCap)
            qp.setPen(pen)
            qp.drawLine(QPointF(px, py), QPointF(px - (tail + 0.4) * ca, py - (tail + 0.4) * sa))
    if on["halo"] > 0.0 and r < full:
        qp.setOpacity(on["halo"] * (1.0 - 0.35 * on["page"]))
        _put(qp, t["halo"], x - r * 1.34, y - r * 1.34, r * 2.68, r * 2.68)
    inside = math.hypot(max(x, w - x), max(y, h - y)) <= r      # le disque couvre déjà tout
    if on["body"] > 0.0 and on["page"] < 1.0:
        qp.setOpacity(on["body"])
        _put(qp, t["body"], x - r, y - r, 2 * r, 2 * r)
        if on["mark"] > 0.0:
            qp.setOpacity(on["body"] * on["mark"])
            _put(qp, t["logo"], x - r, y - r, 2 * r, 2 * r)
    if on["page"] > 0.0:                            # la page, à la surface
        k = page_scale(r, w, h)
        qp.save()
        if not inside:
            disc = QPainterPath()
            disc.addEllipse(QPointF(x, y), r - 0.5, r - 0.5)
            qp.setClipPath(disc)
        qp.setOpacity(on["page"])
        qp.setCompositionMode(exact)
        _put(qp, t["bg1"], 0, 0, w, h)
        _put(qp, t["page"], x - w / 2 * k, y - h / 2 * k, w * k, h * k)
        qp.restore()
        qp.setCompositionMode(QPainter.CompositionMode_SourceOver)
    if on["shade"] > 0.0 and on["body"] > 0.0:
        qp.setOpacity(on["shade"] * on["body"])
        _put(qp, t["shade"], x - r, y - r, 2 * r, 2 * r)
    if not inside and on["body"] > 0.0:             # le liseré de lumière sur le bord éclairé
        lite = mix(acc, (255, 255, 255), 0.55)
        g = QLinearGradient(QPointF(x - r * 0.75, y - r * 0.8), QPointF(x + r * 0.6, y + r * 0.75))
        g.setColorAt(0.0, QColor(*lite, 245))
        g.setColorAt(0.5, QColor(*acc, 110))
        g.setColorAt(1.0, QColor(*acc, 26))
        qp.setOpacity(on["body"])
        qp.setPen(QPen(QBrush(g), 1.5 + 0.9 * on["halo"]))
        qp.setBrush(Qt.NoBrush)
        qp.drawEllipse(QPointF(x, y), r, r)
    if on["veil"] > 0.004:                          # l'entrée dans l'atmosphère
        qp.setOpacity(on["veil"])
        qp.fillRect(QRectF(0, 0, w, h), QColor(*mix(acc, (255, 255, 255), 0.25)))
    qp.setOpacity(1.0)


class Voyage(QWidget):
    """Calque posé au-dessus des pages le temps du vol. Un clic, ou un autre onglet, le termine aussitôt."""

    def __init__(self, parent, log=None):
        super().__init__(parent)
        self.log = log or (lambda *a: None)
        self.trip = None
        self._sprites = {}
        self._shade = None
        self._t0 = None
        self._asked = 0.0
        self._last = (0.0, 0.0)
        self._opaque(True)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.hide()

    def _opaque(self, on: bool):
        """Opaque : Qt ne redessine pas les pages cachées dessous, c'est ce qui rend le vol fluide."""
        self.setAttribute(Qt.WA_OpaquePaintEvent, on)

    def sprites(self, acc, name: str, mark):
        key = (name, tuple(acc))
        if key not in self._sprites:
            self._sprites[key] = (planet_sprite(acc), mark_sprite(mark), halo_sprite(acc))
        if self._shade is None:
            self._shade = shade_sprite()
        return (*self._sprites[key], self._shade)

    def warm(self, apps):
        """Prépare les planètes à l'avance, pour que le premier clic parte tout de suite. apps : [(teinte, nom, logo)]."""
        for acc, name, mark in apps:
            self.sprites(acc, name, mark)

    def fly(self, area: QRect, trip: dict, done=None):
        """trip : bg0, bg1 (ciel au départ de l'altitude 0 et à l'altitude 1), scene (Orbit, ou None d'une app à
        l'autre), left (page quittée), page (à la surface), at, r (planète vue de loin), acc, name, mark, out, web."""
        self.stop()
        t = dict(trip)
        t["body"], t["logo"], t["halo"], t["shade"] = self.sprites(t["acc"], t["name"], t["mark"])
        t["ms"] = OUT_MS if t["out"] else HOP_MS if t["scene"] is None else IN_MS
        t["done"] = done
        self.trip, self._t0, self._asked = t, None, time.monotonic()
        self._last = (0.0, altitude(0.0, t["out"]))
        self._opaque(True)
        self.setGeometry(area)
        self.show()
        self.raise_()
        self.timer.start(8)

    def stop(self):
        """Fin du vol, prévue ou non : la vraie page est dessous, déjà prête."""
        self.timer.stop()
        t, self.trip = self.trip, None
        if t is None:
            return
        self.hide()
        if t["done"] is not None:
            t["done"]()

    def _tick(self):
        t = self.trip
        if t is None:
            self.timer.stop()
            return
        now = time.monotonic()
        if self._t0 is None:                        # rien d'affiché au bout d'une seconde : on n'insiste pas
            if now - self._asked > 1.0:
                self.stop()
            return
        ms = (now - self._t0) * 1000.0
        if ms >= t["ms"] + (MELT_MS if t["web"] and not t["out"] else 0):
            self.stop()
            return
        if ms >= t["ms"] and self.testAttribute(Qt.WA_OpaquePaintEvent):
            self._opaque(False)
        self.update()

    def mousePressEvent(self, ev):
        self.stop()
        ev.accept()

    def paintEvent(self, _ev):
        t = self.trip
        if t is None:
            return
        now = time.monotonic()
        if self._t0 is None:
            self._t0 = now
        ms = (now - self._t0) * 1000.0
        w, h = float(self.width()), float(self.height())
        qp = QPainter(self)
        try:
            if ms >= t["ms"] and not t["out"]:      # posé
                qp.setRenderHint(QPainter.SmoothPixmapTransform)
                if self.testAttribute(Qt.WA_OpaquePaintEvent):
                    if t["web"]:
                        qp.fillRect(QRectF(0, 0, w, h), BASE)
                    else:
                        qp.setCompositionMode(QPainter.CompositionMode_Source)
                else:
                    qp.setOpacity(max(0.0, 1.0 - (ms - t["ms"]) / MELT_MS))
                _put(qp, t["page"], 0, 0, w, h)
            else:
                p = min(1.0, ms / t["ms"])
                u = altitude(p, t["out"])
                dt = now - self._last[0]
                speed = (u - self._last[1]) / dt if 0.0 < dt < 0.25 else 0.0
                self._last = (now, u)
                draw_flight(qp, w, h, u, speed, t)
        except Exception as exc:                    # un souci de dessin ne doit jamais bloquer l'appli
            self.log("Voyage entre les apps interrompu : %s", exc)
            QTimer.singleShot(0, self.stop)
        finally:
            qp.end()
