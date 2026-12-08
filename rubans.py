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
MODES = ("static", "breathe", "rainbow", "builtin")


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
        return self.power and self.mode in ("breathe", "rainbow")

    def to_dict(self) -> dict:
        d = asdict(self)
        d["color"] = list(self.color)
        return d

    @staticmethod
    def from_dict(d: dict) -> "Look":
        keys = Look.__dataclass_fields__.keys()
        return Look(**{k: v for k, v in (d or {}).items() if k in keys}).clean()


def frames_for(look: Look, t: float) -> list:
    """Trames à envoyer, sous forme (clé, octets). La clé sert à ne pas renvoyer deux fois
    la même trame."""
    if not look.power:
        return [("power", cmd_power(False)), ("color", cmd_color(0, 0, 0))]
    out = [("power", cmd_power(True))]
    k = look.brightness / 100.0
    r, g, b = look.color
    if look.mode == "static":
        out.append(("color", cmd_color(r * k, g * k, b * k)))
    elif look.mode == "breathe":
        period = 7.0 - 5.0 * look.speed / 100.0              # 7 s (lent) à 2 s (rapide)
        f = 0.5 - 0.5 * math.cos(2 * math.pi * (t % period) / period)
        level = k * (0.06 + 0.94 * f)
        out.append(("color", cmd_color(r * level, g * level, b * level)))
    elif look.mode == "rainbow":
        period = 30.0 - 26.0 * look.speed / 100.0            # 30 s à 4 s par tour
        rr, gg, bb = colorsys.hsv_to_rgb((t % period) / period, 1.0, k)
        out.append(("color", cmd_color(rr * 255, gg * 255, bb * 255)))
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
        self.dirty = None          # réglage à renvoyer
        self.wake = None           # reconnexion demandée (activation, bouton)
        self.last = {}
        self.last_mode = None

    def to_dict(self) -> dict:
        return {"addr": self.addr, "name": self.name, "enabled": self.enabled}


class RigController:
    """Garde les rubans connectés et leur envoie le réglage courant. Tout est sans risque
    depuis n'importe quel fil : les appels sont transmis à la boucle Bluetooth."""

    def __init__(self, strips, look: Look | None = None, on_change=None, log=None):
        self.strips = [Strip(s["addr"], s.get("name", ""), s.get("enabled", True))
                       for s in strips]
        self.look = (look or Look()).clean()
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
    def set_look(self, **kw):
        for k, v in kw.items():
            if hasattr(self.look, k):
                setattr(self.look, k, v)
        self.look.clean()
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
            wait = ANIM_PERIOD if self.look.animated() else 2.0
            try:
                await asyncio.wait_for(s.dirty.wait(), wait)
            except asyncio.TimeoutError:
                if not self.look.animated():
                    continue                       # simple contrôle de la connexion
            s.dirty.clear()
            if not s.enabled or self._stopping:
                return
            await asyncio.sleep(0.04)              # regroupe les gestes rapprochés (curseurs)
            if s.last_mode != self.look.mode:      # changement de mode : tout renvoyer
                s.last.clear()
                s.last_mode = self.look.mode
            for key, data in frames_for(self.look, time.monotonic() - self._t0):
                if s.last.get(key) != data:
                    await self._write(s, data)
                    s.last[key] = data

    async def _write(self, s: Strip, data: bytes):
        try:
            await s.client.write_gatt_char(CHAR, data, response=False)
        except Exception:
            await s.client.write_gatt_char(CHAR, data, response=True)
