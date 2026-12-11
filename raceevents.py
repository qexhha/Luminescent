"""Lumières de course pour Le Mans Ultimate.

Lit la mémoire partagée de LMU (lecture seule, comme irdashies ou TinyPedal), repère les
faits de course (drapeaux, contact, pénalité, meilleur tour…) et demande des « scènes »
de lumière à Luminescent. Ce module ne dépend pas de Qt : il est testé seul.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time

try:
    import lmu_shm
    LAYOUT_OK = lmu_shm.check_layout()
except Exception:            # fichier absent ou disposition inattendue
    lmu_shm = None
    LAYOUT_OK = False

SHM_NAME = "LMU_Data"
POLL = 0.1                   # 10 lectures par seconde

# --- réglage par défaut de chaque fait de course ------------------------------------
# kind : "state" = tant que ça dure, "event" = un éclat de `seconds` secondes
EVENTS = {
    "red":      dict(kind="state", prio=100, on=True, color=(255, 0, 0), mode="static"),
    "green":    dict(kind="event", prio=95, on=True, color=(0, 255, 70), mode="static", seconds=4.0),
    "contact":  dict(kind="event", prio=90, on=True, color=(255, 0, 0), mode="flash", seconds=2.5),
    "finish":   dict(kind="event", prio=88, on=False, color=(255, 255, 255), mode="flash", seconds=6.0),
    "penalty":  dict(kind="event", prio=85, on=True, color=(255, 90, 0), mode="flash", seconds=5.0),
    "fcy":      dict(kind="state", prio=80, on=True, color=(255, 190, 0), mode="static"),
    "best_lap": dict(kind="event", prio=75, on=True, color=(180, 60, 255), mode="static", seconds=4.0),
    "yellow":   dict(kind="state", prio=70, on=True, color=(255, 190, 0), mode="pulse"),
    "blue":     dict(kind="state", prio=60, on=True, color=(30, 90, 255), mode="pulse"),
}
MODES = ("static", "pulse", "flash")
DEFAULT_CONFIG = {
    "enabled": True,
    "rig": True,
    "pc": False,
    "ambient": "off",             # "off" : ta couleur, "breathe" : respiration de ta couleur
    "contact_threshold": 300.0,
    "events": {k: {"on": v["on"], "color": list(v["color"]), "mode": v["mode"],
                   "seconds": v.get("seconds", 0.0)} for k, v in EVENTS.items()},
}


def merged_config(saved: dict | None) -> dict:
    """Réglage enregistré complété par les valeurs par défaut."""
    cfg = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_CONFIG.items()}
    saved = saved or {}
    for k in ("enabled", "rig", "pc"):
        if k in saved:
            cfg[k] = bool(saved[k])
    if saved.get("ambient") in ("off", "breathe"):
        cfg["ambient"] = saved["ambient"]
    try:
        cfg["contact_threshold"] = max(0.0, float(saved.get("contact_threshold",
                                                            cfg["contact_threshold"])))
    except (TypeError, ValueError):
        pass
    ev = {}
    for name, base in DEFAULT_CONFIG["events"].items():
        e = dict(base)
        s = (saved.get("events") or {}).get(name) or {}
        if "on" in s:
            e["on"] = bool(s["on"])
        if s.get("mode") in MODES:
            e["mode"] = s["mode"]
        if isinstance(s.get("color"), (list, tuple)) and len(s["color"]) == 3:
            try:
                e["color"] = [max(0, min(255, int(v))) for v in s["color"]]
            except (TypeError, ValueError):
                pass
        if "seconds" in s and EVENTS[name]["kind"] == "event":
            try:
                e["seconds"] = max(0.5, min(30.0, float(s["seconds"])))
            except (TypeError, ValueError):
                pass
        ev[name] = e
    cfg["events"] = ev
    return cfg


# --- lecture de la mémoire partagée -------------------------------------------------
def _text(raw: bytes) -> str:
    return bytes(raw).split(b"\0", 1)[0].decode("utf-8", "replace")


def extract(obj) -> dict:
    """Les valeurs utiles d'une image de la mémoire partagée (LMUObjectOut)."""
    info = obj.scoring.scoringInfo
    n = max(0, min(int(info.mNumVehicles), lmu_shm.LMU_MAX_VEHICLES))
    me = None
    for i in range(n):
        v = obj.scoring.vehScoringInfo[i]
        if v.mIsPlayer:
            me = v
            break
    tel = obj.telemetry
    out = {
        "scoring_tick": int(obj.generic.events.SME_UPDATE_SCORING),
        "session": int(info.mSession),
        "track": _text(info.mTrackName),
        "et": float(info.mCurrentET),
        "phase": int(info.mGamePhase),
        "yellow_state": int(info.mYellowFlagState),
        "sector_flags": tuple(int(x) for x in info.mSectorFlag),
        "in_realtime": bool(info.mInRealtime),
        "player": None,
        "impact_et": 0.0,
        "impact_mag": 0.0,
    }
    if me is not None:
        out["player"] = {
            "flag": int(me.mFlag), "under_yellow": bool(me.mUnderYellow),
            "penalties": int(me.mNumPenalties), "best": float(me.mBestLapTime),
            "finish": int(me.mFinishStatus), "place": int(me.mPlace),
            "in_pits": bool(me.mInPits), "sector": int(me.mSector),
            "laps": int(me.mTotalLaps)}
    if tel.playerHasVehicle and int(tel.playerVehicleIdx) < lmu_shm.LMU_MAX_VEHICLES:
        t = tel.telemInfo[int(tel.playerVehicleIdx)]
        out["impact_et"] = float(t.mLastImpactET)
        out["impact_mag"] = float(t.mLastImpactMagnitude)
    return out


class LmuReader:
    """Ouvre « LMU_Data » en lecture seule. Ne crée jamais la zone : si le jeu n'est pas
    lancé, il n'y a simplement rien à lire."""

    def __init__(self):
        self.handle = None
        self.view = None
        self.obj = None

    @property
    def usable(self) -> bool:
        return sys.platform == "win32" and lmu_shm is not None and LAYOUT_OK

    def open(self) -> bool:
        if self.obj is not None:
            return True
        if not self.usable:
            return False
        k32 = ctypes.windll.kernel32
        k32.OpenFileMappingW.restype = ctypes.c_void_p
        k32.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                      ctypes.c_uint32, ctypes.c_size_t]
        h = k32.OpenFileMappingW(0x0004, 0, SHM_NAME)          # FILE_MAP_READ
        if not h:
            return False
        v = k32.MapViewOfFile(h, 0x0004, 0, 0, 0)
        if not v:
            k32.CloseHandle(ctypes.c_void_p(h))
            return False
        self.handle, self.view = h, v
        self.obj = ctypes.cast(v, ctypes.POINTER(lmu_shm.LMUObjectOut)).contents
        return True

    def read(self):
        if not self.open():
            return None
        try:
            return extract(self.obj)
        except (OSError, ValueError):
            self.close()
            return None

    def close(self):
        self.obj = None
        if sys.platform == "win32":
            k32 = ctypes.windll.kernel32
            if self.view:
                k32.UnmapViewOfFile(ctypes.c_void_p(self.view))
            if self.handle:
                k32.CloseHandle(ctypes.c_void_p(self.handle))
        self.view = self.handle = None


# --- détection des faits de course ---------------------------------------------------
class Detector:
    """Transforme les lectures successives en états (qui durent) et en événements."""

    def __init__(self, contact_threshold: float = 300.0):
        self.contact_threshold = contact_threshold
        self.reset()

    def reset(self):
        self.key = None
        self.last_et = None
        self.phase = None
        self.yellow = 0
        self.penalties = None
        self.best = None
        self.finish = 0
        self.impact_et = None

    def feed(self, s: dict | None) -> tuple[set, list]:
        """Renvoie (états actifs, événements nouveaux)."""
        if not s or s.get("player") is None:
            self.reset()
            return set(), []
        p = s["player"]
        key = (s["session"], s["track"])
        if key != self.key or (self.last_et is not None and s["et"] < self.last_et - 5.0):
            self.reset()
            self.key = key
        self.last_et = s["et"]
        events = []
        phase, ystate = s["phase"], s["yellow_state"]

        if self.phase is not None:
            if phase == 5 and self.phase in (3, 4, 6, 7):
                events.append("green")
            elif phase == 5 and self.yellow > 0 and ystate == 0:
                events.append("green")
        self.phase, self.yellow = phase, ystate

        if self.penalties is not None and p["penalties"] > self.penalties:
            events.append("penalty")
        self.penalties = p["penalties"]

        if self.best is not None and p["best"] > 0 and 0 < self.best and p["best"] < self.best - 1e-4:
            events.append("best_lap")
        if self.best is None or self.best <= 0 or 0 < p["best"] < self.best:
            self.best = p["best"]

        if p["finish"] == 1 and self.finish != 1:
            events.append("finish")
        self.finish = p["finish"]

        if self.impact_et is not None and s["impact_et"] > self.impact_et + 1e-6 \
                and s["impact_mag"] >= self.contact_threshold:
            events.append("contact")
        self.impact_et = s["impact_et"]

        states = set()
        if s["in_realtime"]:
            if phase == 7 or ystate == 7:
                states.add("red")
            elif phase == 6 or 1 <= ystate <= 6:
                states.add("fcy")
            if p["under_yellow"] or any(s["sector_flags"]):
                states.add("yellow")
            if p["flag"] == 1:
                states.add("blue")
        return states, events


# --- choix de la scène ----------------------------------------------------------------
class SceneManager:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.until = {}                      # événement -> fin de l'éclat

    def trigger(self, name: str, now: float, seconds: float | None = None):
        c = self.cfg["events"].get(name)
        if c is None or not c["on"]:
            return
        dur = seconds if seconds is not None else (c["seconds"] or 4.0)
        self.until[name] = max(self.until.get(name, 0.0), now + dur)

    def pick(self, now: float, states: set, events: list):
        for e in events:
            if EVENTS[e]["kind"] == "event":
                self.trigger(e, now)
        self.until = {k: v for k, v in self.until.items() if v > now}
        active = set(self.until) | {s for s in states if self.cfg["events"][s]["on"]}
        if active:
            best = max(active, key=lambda n: EVENTS[n]["prio"])
            c = self.cfg["events"][best]
            return {"name": best, "mode": c["mode"], "color": tuple(c["color"])}
        if self.cfg["ambient"] == "breathe":
            return {"name": "ambient", "mode": "pulse", "color": None}
        return None


# --- boucle de fond ---------------------------------------------------------------------
class RaceLights:
    """Fil de lecture. `apply(scene | None)` est appelé quand la scène change."""

    def __init__(self, cfg: dict, apply, on_status=None, log=None):
        self.cfg = merged_config(cfg)
        self.apply = apply
        self.on_status = on_status or (lambda s: None)
        self.log = log or (lambda *a: None)
        self.reader = LmuReader()
        self.detector = Detector(self.cfg["contact_threshold"])
        self.scenes = SceneManager(self.cfg)
        self.status = {"connected": False, "phase": None, "scene": None, "track": ""}
        self.thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._test = (None, 0.0)
        self._sig = object()

    @property
    def available(self) -> bool:
        return self.reader.usable

    def configure(self, cfg: dict):
        with self._lock:
            self.cfg = merged_config(cfg)
            self.detector.contact_threshold = self.cfg["contact_threshold"]
            self.scenes.cfg = self.cfg
            self._sig = object()        # force un nouvel envoi

    def start(self):
        if self.thread is not None:
            return
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, name="course-lmu", daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()
        if self.thread is not None:
            self.thread.join(2)
        self.thread = None
        self.reader.close()
        self._emit(None)

    def test(self, name: str, seconds: float = 4.0):
        """Joue une scène sans le jeu, même si cet effet est coupé dans le réglage."""
        c = self.cfg["events"].get(name)
        if c is None:
            return
        with self._lock:
            self._test = ({"name": name, "mode": c["mode"], "color": tuple(c["color"])},
                          time.monotonic() + seconds)

    def _emit(self, scene):
        sig = None if scene is None else (scene["name"], scene["mode"], scene["color"])
        if sig == self._sig:
            return
        self._sig = sig
        try:
            self.apply(scene)
        except Exception as exc:                # un souci d'affichage ne doit pas tuer le fil
            self.log("Lumières de course : %s", exc)
        self.status["scene"] = None if scene is None else scene["name"]
        self.on_status(dict(self.status))

    def _run(self):
        last_open_try = 0.0
        last_change = time.monotonic()
        last_tick = None
        last_et = None
        while not self._stop.is_set():
            now = time.monotonic()
            snap = None
            if self.reader.obj is not None or now - last_open_try > 2.0:
                last_open_try = now
                snap = self.reader.read()
            if snap is not None:
                key = (snap["scoring_tick"], round(snap["et"], 1))
                if key != last_tick or snap["et"] != last_et:
                    last_tick, last_et, last_change = key, snap["et"], now
                elif now - last_change > 3.0:     # le jeu ne publie plus : fermé ou en pause
                    snap = None
            with self._lock:
                states, events = self.detector.feed(snap)
                for e in events:
                    self.log("Course : %s (phase %s, jaune %s)", e, snap["phase"],
                             snap["yellow_state"])
                scene = self.scenes.pick(now, states, events)
                test_scene, test_until = self._test
                enabled = self.cfg["enabled"]
            if now < test_until:
                self._emit(test_scene)             # un test en cours garde la main
            else:
                self._emit(scene if enabled else None)
            connected = snap is not None
            phase = snap["phase"] if snap else None
            opened = self.reader.obj is not None      # la zone existe, même sans données utiles
            if (connected != self.status["connected"] or phase != self.status["phase"]
                    or opened != self.status.get("opened")):
                self.status.update(connected=connected, phase=phase, opened=opened,
                                   track=snap["track"] if snap else "")
                self.on_status(dict(self.status))
            self._stop.wait(POLL)
