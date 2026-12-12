"""Rubans LED Bluetooth « Lotus Lantern » (contrôleurs BLEDOM / ELK-BLEDOM) pour Luminescent.

Ce module ne dépend pas de Qt : il parle aux rubans en Bluetooth Low Energy avec « bleak »,
dans un fil à part, pour ne jamais bloquer l'interface.

Protocole (documenté par d'autres projets, rétro-ingénierie de l'appli Android) :
service 0xFFF0, caractéristique d'écriture 0xFFF3, trames de 9 octets 7E … EF.
"""
from __future__ import annotations

import asyncio
import colorsys
import math
import threading
import time
from dataclasses import asdict, dataclass, field

try:
    from bleak import BleakClient, BleakScanner
    BLEAK_ERROR = ""
except Exception as _exc:        # bleak absent : la page l'indique, rien ne plante
    BleakClient = BleakScanner = None
    BLEAK_ERROR = str(_exc) or "module bleak absent"

CHAR = "0000fff3-0000-1000-8000-00805f9b34fb"
NAME_HINTS = ("bledom", "elk-ble", "melk", "bledob", "led-ble")
BUILTIN_FIRST, BUILTIN_COUNT = 0x87, 22      # effets intégrés 0x87 à 0x9C
ANIM_PERIOD = 0.125                          # 8 images/s pour les effets calculés


# --------------------------------------------------------------------------
# Trames (fonctions pures, testées)
# --------------------------------------------------------------------------
def _b(v) -> int:
    return max(0, min(255, int(round(v))))


def cmd_color(r, g, b) -> bytes:
    return bytes([0x7E, 0x07, 0x05, 0x03, _b(r), _b(g), _b(b), 0x10, 0xEF])


def cmd_power(on: bool) -> bytes:
    if on:
        return bytes([0x7E, 0x07, 0x04, 0xFF, 0x00, 0x01, 0x02, 0x01, 0xEF])
    return bytes([0x7E, 0x07, 0x04, 0x00, 0x00, 0x00, 0x02, 0x01, 0xEF])


def cmd_effect(index: int) -> bytes:
    """Effet intégré numéro 1 à 22."""
    n = max(1, min(BUILTIN_COUNT, int(index)))
    return bytes([0x7E, 0x07, 0x03, BUILTIN_FIRST + n - 1, 0x03, 0xFF, 0xFF, 0x00, 0xEF])


def cmd_speed(pct: int) -> bytes:
    return bytes([0x7E, 0x07, 0x02, max(0, min(100, int(pct))), 0xFF, 0xFF, 0xFF, 0x00, 0xEF])


# --------------------------------------------------------------------------
# Réglage commun aux rubans
# --------------------------------------------------------------------------
MODES = ("static", "breathe", "rainbow", "builtin", "flash")


@dataclass
class Look:
    power: bool = True
    mode: str = "static"
    color: tuple = (91, 45, 209)
    brightness: int = 100          # 0 à 100, appliqué par le logiciel (couleurs calculées)
    speed: int = 50                # 0 à 100
    builtin: int = 1               # numéro de l'effet intégré

    def clean(self) -> "Look":
        self.power = bool(self.power)
        self.mode = self.mode if self.mode in MODES else "static"
        c = tuple(self.color)[:3] if self.color else (255, 255, 255)
        self.color = tuple(_b(v) for v in (list(c) + [255, 255, 255])[:3])
        self.brightness = max(0, min(100, int(self.brightness)))
        self.speed = max(0, min(100, int(self.speed)))
        self.builtin = max(1, min(BUILTIN_COUNT, int(self.builtin)))
        return self

    def animated(self) -> bool:
        return self.power and self.mode in ("breathe", "rainbow", "flash")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["color"] = list(self.color)
        return d

    @staticmethod
    def from_dict(d: dict) -> "Look":
        keys = Look.__dataclass_fields__.keys()
        return Look(**{k: v for k, v in (d or {}).items() if k in keys}).clean()


def frames_for(look: Look, t: float, gain=(1.0, 1.0, 1.0)) -> list:
    """Trames à envoyer, sous forme (clé, octets). La clé sert à ne pas renvoyer deux fois
    la même trame. `gain` corrige la teinte du ruban (étalonnage rouge, vert, bleu)."""
    if not look.power:
        return [("power", cmd_power(False)), ("color", cmd_color(0, 0, 0))]
    out = [("power", cmd_power(True))]
    k = look.brightness / 100.0
    gr, gg, gb = gain
    r, g, b = (look.color[0] * gr, look.color[1] * gg, look.color[2] * gb)
    r, g, b = (min(255.0, r), min(255.0, g), min(255.0, b))
    if look.mode == "static":
        out.append(("color", cmd_color(r * k, g * k, b * k)))
    elif look.mode == "breathe":
        period = 7.0 - 5.0 * look.speed / 100.0              # 7 s (lent) à 2 s (rapide)
        f = 0.5 - 0.5 * math.cos(2 * math.pi * (t % period) / period)
        level = k * (0.06 + 0.94 * f)
        out.append(("color", cmd_color(r * level, g * level, b * level)))
    elif look.mode == "flash":
        period = 1.2 - 0.9 * look.speed / 100.0              # 1,2 s (lent) à 0,3 s (rapide)
        on = (t % period) < period / 2
        out.append(("color", cmd_color(r * k, g * k, b * k) if on else cmd_color(0, 0, 0)))
    elif look.mode == "rainbow":
        period = 30.0 - 26.0 * look.speed / 100.0            # 30 s à 4 s par tour
        rr, g2, bb = colorsys.hsv_to_rgb((t % period) / period, 1.0, k)
        out.append(("color", cmd_color(min(255, rr * 255 * gr), min(255, g2 * 255 * gg),
                                       min(255, bb * 255 * gb))))
    else:                                                     # effet intégré du contrôleur
        out.append(("effect", cmd_effect(look.builtin)))
        out.append(("speed", cmd_speed(look.speed)))
    return out


# --------------------------------------------------------------------------
# Un ruban et le contrôleur du groupe
# --------------------------------------------------------------------------
class Strip:
    def __init__(self, addr: str, name: str = "", enabled: bool = True):
        self.addr = addr.upper()
        self.name = name or addr
        self.enabled = enabled
        self.state = "idle" if enabled else "disabled"   # idle connecting ok busy lost disabled
        self.msg = ""
        self.client = None
        self.look = None           # réglage propre à ce ruban (sinon celui du groupe)
        self.dirty = None          # réglage à renvoyer
        self.wake = None           # reconnexion demandée (activation, bouton)
        self.last = {}
        self.last_mode = None
        self.resend_at = 0.0

    def to_dict(self) -> dict:
        return {"addr": self.addr, "name": self.name, "enabled": self.enabled}


class RigController:
    """Garde les rubans connectés et leur envoie le réglage courant. Tout est sans risque
    depuis n'importe quel fil : les appels sont transmis à la boucle Bluetooth."""

    def __init__(self, strips, look: Look | None = None, on_change=None, log=None):
        self.strips = [Strip(s["addr"], s.get("name", ""), s.get("enabled", True))
                       for s in strips]
        self.look = (look or Look()).clean()
        self.gain = (1.0, 1.0, 1.0)
        self.override = None       # scène imposée par la course (prioritaire, sans toucher au réglage)
        self.on_change = on_change or (lambda: None)
        self.log = log or (lambda *a: None)
        self.loop = None
        self.thread = None
        self._stopping = False
        self._t0 = time.monotonic()
        self._tasks = {}

    # --- cycle de vie ---
    @property
    def available(self) -> bool:
        return BleakClient is not None

    def start(self):
        if self.thread is not None or not self.available:
            return
        ready = threading.Event()

        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            for s in self.strips:
                self._spawn(s)
            ready.set()
            self.loop.run_forever()
            self.loop.close()

        self.thread = threading.Thread(target=run, name="rubans-ble", daemon=True)
        self.thread.start()
        ready.wait(3)

    def stop(self):
        self._stopping = True
        if self.loop is None:
            return

        async def bye():
            for t in list(self._tasks.values()):
                t.cancel()
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
            for s in self.strips:
                await self._disconnect(s)
            self.loop.call_soon(self.loop.stop)      # après avoir rendu le résultat
        try:
            asyncio.run_coroutine_threadsafe(bye(), self.loop).result(5)
        except Exception:
            pass
        if self.thread is not None:
            self.thread.join(2)

    def _spawn(self, s: Strip):
        s.dirty = asyncio.Event()
        s.wake = asyncio.Event()
        self._tasks[s.addr] = self.loop.create_task(self._strip_task(s))

    def _call(self, fn):
        if self.loop is not None and not self._stopping:
            self.loop.call_soon_threadsafe(fn)

    def _mark_all(self):
        for s in self.strips:
            if s.dirty is not None:
                s.dirty.set()

    # --- commandes (tous fils) ---
    def set_look(self, addr: str | None = None, **kw):
        """Sans `addr` : réglage du groupe (les réglages propres à un ruban sont effacés).
        Avec `addr` : réglage de ce seul ruban."""
        if addr:
            s = self.find(addr)
            if s is None:
                return
            if s.look is None:
                s.look = Look.from_dict(self.look.to_dict())
            target = s.look
        else:
            target = self.look
            for s in self.strips:
                s.look = None
        for k, v in kw.items():
            if hasattr(target, k):
                setattr(target, k, v)
        target.clean()
        self._call(self._mark_all)

    def flush_off(self, timeout: float = 2.5) -> bool:
        """Attend que chaque ruban connecté ait reçu l'ordre d'extinction (arrêt du PC :
        les prises USB de la multiprise restent alimentées, les rubans resteraient allumés).
        Renvoie vrai si tous les rubans joignables sont éteints."""
        off_power, off_color = cmd_power(False), cmd_color(0, 0, 0)
        end = time.monotonic() + timeout
        while True:
            pending = [s for s in self.strips
                       if s.enabled and s.client is not None and s.state == "ok"
                       and (s.last.get("power") != off_power or s.last.get("color") != off_color)]
            if not pending:
                return True
            if time.monotonic() >= end:
                self.log("Extinction des rubans non confirmée : %s",
                         ", ".join(s.name for s in pending))
                return False
            time.sleep(0.05)

    def look_of(self, s: Strip) -> Look:
        base = s.look or self.look
        if self.override is not None and base.power:
            return self.override
        return base

    def set_override(self, mode: str | None, color=None, speed: int = 70):
        """Impose une scène (statique, pulsée ou clignotante) ; `mode=None` rend la main au
        réglage de l'utilisateur. Un ruban éteint par l'utilisateur reste éteint."""
        if mode is None:
            self.override = None
        else:
            c = tuple(color) if color is not None else self.look.color
            bright = self.look.brightness if color is None else 100
            m = {"pulse": "breathe", "flash": "flash", "static": "static"}.get(mode, "static")
            self.override = Look(power=True, mode=m, color=c, brightness=bright,
                                 speed=speed).clean()
        self._call(self._mark_all)

    def set_gain(self, r: float, g: float, b: float):
        self.gain = tuple(max(0.3, min(1.5, float(v))) for v in (r, g, b))
        for s in self.strips:
            s.last = {}
        self._call(self._mark_all)

    def set_enabled(self, addr: str, on: bool):
        s = self.find(addr)
        if s is None:
            return
        s.enabled = bool(on)
        s.state = "idle" if on else "disabled"
        self._call(lambda: self._nudge(s))
        self.on_change()

    def add_strip(self, addr: str, name: str = "") -> bool:
        if self.find(addr) is not None:
            return False
        s = Strip(addr, name)
        self.strips.append(s)
        if self.loop is not None:
            self._call(lambda: self._spawn(s))
        self.on_change()
        return True

    def remove_strip(self, addr: str):
        s = self.find(addr)
        if s is None:
            return
        self.strips.remove(s)
        s.enabled = False

        def drop():
            t = self._tasks.pop(s.addr, None)
            if t:
                t.cancel()
            self.loop.create_task(self._disconnect(s))
        self._call(drop)
        self.on_change()

    @staticmethod
    def _nudge(s: Strip):
        """Réveille la tâche du ruban, où qu'elle en soit (écriture ou attente)."""
        if s.dirty is not None:
            s.dirty.set()
        if s.wake is not None:
            s.wake.set()

    def find(self, addr: str):
        addr = addr.upper()
        return next((s for s in self.strips if s.addr == addr), None)

    def reconnect(self):
        for s in self.strips:
            if s.enabled and s.state != "ok":
                self._call(lambda s=s: s.wake and s.wake.set())

    def strips_config(self) -> list:
        return [s.to_dict() for s in self.strips]

    # --- recherche ---
    def scan(self, seconds: float = 6.0, done=None):
        """Cherche des contrôleurs à proximité ; `done(liste de (nom, adresse), erreur)`."""
        if not self.available:
            if done:
                done([], BLEAK_ERROR)
            return

        def work():
            async def go():
                found = await BleakScanner.discover(timeout=seconds, return_adv=True)
                out = []
                for addr, item in found.items():
                    dev = item[0] if isinstance(item, tuple) else item
                    name = (getattr(dev, "name", "") or "")
                    if any(h in name.lower() for h in NAME_HINTS):
                        out.append((name, addr.upper()))
                return sorted(out)
            err = ""
            res = []
            try:
                res = asyncio.run(go())
            except Exception as exc:
                err = str(exc)
            if done:
                done(res, err)
        threading.Thread(target=work, name="rubans-scan", daemon=True).start()

    # --- boucle Bluetooth ---
    def _set(self, s: Strip, state: str, msg: str = ""):
        if s.state != state or s.msg != msg:
            s.state, s.msg = state, msg
            self.log("Ruban %s (%s) : %s %s", s.name, s.addr, state, msg)
            try:
                self.on_change()
            except Exception:
                pass

    async def _disconnect(self, s: Strip):
        c, s.client = s.client, None
        if c is not None:
            try:
                await c.disconnect()
            except Exception:
                pass

    async def _strip_task(self, s: Strip):
        backoff = 3.0
        while not self._stopping:
            if not s.enabled:
                await self._disconnect(s)
                self._set(s, "disabled")
                await self._sleep(s, 1.0)
                continue
            try:
                self._set(s, "connecting")
                dev = await BleakScanner.find_device_by_address(s.addr, timeout=8.0)
                client = BleakClient(dev or s.addr)
                await client.connect(timeout=12.0)
                s.client = client
                s.last = {}
                s.last_mode = None
                s.resend_at = time.monotonic() + 1.5      # certains rubans ignorent les ordres juste après la connexion
                self._set(s, "ok")
                backoff = 3.0
                s.dirty.set()
                await self._pump(s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                text = str(exc) or exc.__class__.__name__
                busy = any(w in text.lower() for w in ("in use", "already", "denied", "busy"))
                self._set(s, "busy" if busy else "lost", text[:90])
            await self._disconnect(s)
            if s.enabled and s.state == "ok":
                self._set(s, "lost", "connexion perdue")
            if s.enabled:
                await self._sleep(s, backoff)
            backoff = min(backoff * 1.6, 20.0)

    async def _sleep(self, s: Strip, seconds: float):
        """Attente entre deux tentatives : seule une demande de reconnexion la coupe,
        pas un geste sur un curseur."""
        try:
            await asyncio.wait_for(s.wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        s.wake.clear()

    async def _pump(self, s: Strip):
        while not self._stopping and s.enabled and s.client is not None:
            if not s.client.is_connected:
                self._set(s, "lost", "connexion perdue")
                return
            look = self.look_of(s)
            wait = ANIM_PERIOD if look.animated() else 2.0
            try:
                await asyncio.wait_for(s.dirty.wait(), wait)
            except asyncio.TimeoutError:
                if not look.animated():
                    if time.monotonic() < s.resend_at:
                        continue                   # simple contrôle de la connexion
                    s.last.clear()                 # on réaffirme l'état : télécommande, autre appli, ordre ignoré
                    s.resend_at = time.monotonic() + 20.0
            look = self.look_of(s)
            s.dirty.clear()
            if not s.enabled or self._stopping:
                return
            await asyncio.sleep(0.04)              # regroupe les gestes rapprochés (curseurs)
            if s.last_mode != look.mode:           # changement de mode : tout renvoyer
                s.last.clear()
                s.last_mode = look.mode
            for key, data in frames_for(look, time.monotonic() - self._t0, self.gain):
                if s.last.get(key) != data:
                    await self._write(s, data)
                    s.last[key] = data

    async def _write(self, s: Strip, data: bytes):
        try:
            await s.client.write_gatt_char(CHAR, data, response=False)
        except Exception:
            await s.client.write_gatt_char(CHAR, data, response=True)
