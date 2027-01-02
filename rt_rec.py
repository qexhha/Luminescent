# -*- coding: utf-8 -*-
"""RaceTrace, partie 1 : enregistrer la télémétrie de Le Mans Ultimate sans peser sur le jeu.

- lecture seule de la mémoire partagée officielle « LMU_Data » (celle que lisent déjà les lumières
  de course) : rien n'est écrit dans le jeu, aucun fichier du jeu n'est modifié ;
- pendant que tu roules, on recopie seulement les octets de ta voiture (environ 2 Ko par mesure) ;
  tout le reste (conversion, compression, écriture) se fait à la fin du tour, dans un fil à part ;
- hors piste (menus, garage, jeu fermé), le fil dort.

Aucune dépendance à Qt : module testé seul.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import numpy as np

try:
    import lmu_shm
    LAYOUT_OK = lmu_shm.check_layout()
except Exception:                     # fichier absent ou disposition inattendue
    lmu_shm = None
    LAYOUT_OK = False

FORMAT = 1
DEFAULT_HZ = 60
SLOW_EVERY = 6                        # 1 mesure lente (pneus, freins, énergie) pour 6 rapides
CHUNK = 240                           # mesures converties par paquet (environ 4 s)
WHEELS = ("FL", "FR", "RL", "RR")

# ---------------------------------------------------------------------------------------
# Canaux. Repère commun : carte (x, y) vue de dessus, avance +, gauche +, lacet + à gauche.
# (nom, champ du jeu, pas de quantification, facteur)
# ---------------------------------------------------------------------------------------
FAST = (
    ("x", "mPos.x", 0.005, 1.0), ("y", "mPos.z", 0.005, 1.0), ("h", "mPos.y", 0.01, 1.0),
    ("u", "mLocalVel.z", 0.01, -1.0), ("w", "mLocalVel.x", 0.005, 1.0),
    ("ax", "mLocalAccel.z", 0.02, -1.0), ("ay", "mLocalAccel.x", 0.02, 1.0),
    ("az", "mLocalAccel.y", 0.05, 1.0),
    ("r", "mLocalRot.y", 0.0005, -1.0),
    ("thr", "mUnfilteredThrottle", 0.002, 1.0), ("brk", "mUnfilteredBrake", 0.002, 1.0),
    ("str", "mUnfilteredSteering", 0.0005, -1.0), ("clu", "mUnfilteredClutch", 0.01, 1.0),
    ("fthr", "mFilteredThrottle", 0.005, 1.0), ("fbrk", "mFilteredBrake", 0.005, 1.0),
    ("rpm", "mEngineRPM", 2.0, 1.0), ("gear", "mGear", 1.0, 1.0),
    ("shaft", "mSteeringShaftTorque", 0.02, 1.0),
    ("rhf", "mFrontRideHeight", 0.0002, 1.0), ("rhr", "mRearRideHeight", 0.0002, 1.0),
    ("abs", "mABSActive", 1.0, 1.0), ("tc", "mTCActive", 1.0, 1.0),
    ("inval", "mLapInvalidated", 1.0, 1.0), ("lim", "mSpeedLimiterActive", 1.0, 1.0),
    ("tlim", "mTrackLimitsSteps", 1.0, 1.0),
    ("ahead", "mTimeGapCarAhead", 0.02, 1.0),
    ("imt", "mLastImpactET", 0.01, 1.0), ("img", "mLastImpactMagnitude", 1.0, 1.0),
)
FAST_WHEEL = (
    ("rot", "mRotation", 0.02, 1.0), ("wlat", "mLateralGroundVel", 0.01, 1.0),
    ("wlon", "mLongitudinalGroundVel", 0.02, 1.0), ("plat", "mLateralPatchVel", 0.01, 1.0),
    ("plon", "mLongitudinalPatchVel", 0.01, 1.0), ("sus", "mSuspensionDeflection", 0.0002, 1.0),
    ("fz", "mTireLoad", 10.0, 1.0), ("fy", "mLateralForce", 10.0, 1.0),
    ("fx", "mLongitudinalForce", 10.0, 1.0), ("grip", "mGripFract", 0.005, 1.0),
    ("surf", "mSurfaceType", 1.0, 1.0),
)
SLOW = (
    ("fuel", "mFuel", 0.01, 1.0), ("water", "mEngineWaterTemp", 0.1, 1.0),
    ("oil", "mEngineOilTemp", 0.1, 1.0), ("soc", "mStateOfCharge", 0.001, 1.0),
    ("ve", "mVirtualEnergy", 0.0005, 1.0), ("bias", "mRearBrakeBias", 0.001, 1.0),
)
SLOW_WHEEL = (
    ("bt", "mBrakeTemp", 0.5, 1.0), ("pr", "mPressure", 0.1, 1.0), ("wear", "mWear", 0.0002, 1.0),
    ("tl", "mTemperature.0", 0.1, 1.0), ("tm", "mTemperature.1", 0.1, 1.0),
    ("tr", "mTemperature.2", 0.1, 1.0), ("tc_", "mTireCarcassTemperature", 0.1, 1.0),
    ("bp", "mBrakePressure", 0.005, 1.0),
)
SCORE = (("sd", 0.05), ("plr", 0.01), ("edge", 0.01), ("yel", 1.0), ("pit", 1.0), ("place", 1.0))


def _dtype(struct) -> np.dtype:
    return np.dtype(struct)


def _field(arr, path: str):
    """arr['mPos']['x'] ou arr['mTemperature'][:, 1] à partir de « mPos.x » / « mTemperature.1 »."""
    for part in path.split("."):
        arr = arr[:, int(part)] if part.isdigit() else arr[part]
    return arr


# ---------------------------------------------------------------------------------------
# Compression : pas fixe + différences, puis zip. Un tour de 2 minutes pèse quelques centaines de Ko.
# ---------------------------------------------------------------------------------------
def pack(cols: dict, steps: dict) -> dict:
    out = {}
    for name, a in cols.items():
        step = steps[name]
        q = np.rint(np.nan_to_num(np.asarray(a, dtype=np.float64), posinf=0, neginf=0) / step)
        q = np.clip(q, -2**46, 2**46).astype(np.int64)
        d = np.diff(q, prepend=np.int64(0))
        lo, hi = (int(d[1:].min()), int(d[1:].max())) if len(d) > 1 else (0, 0)
        first = int(q[0]) if len(q) else 0
        if len(d):
            d[0] = 0
        for dt in (np.int8, np.int16, np.int32, np.int64):
            ii = np.iinfo(dt)
            if ii.min <= lo and hi <= ii.max:
                break
        out["d_" + name] = d.astype(dt)
        out["m_" + name] = np.array([first, step], dtype=np.float64)
    return out


def unpack(z) -> dict:
    out = {}
    for k in (z.files if hasattr(z, "files") else list(z)):
        if k.startswith("d_"):
            first, step = z["m_" + k[2:]]
            out[k[2:]] = (np.cumsum(z[k].astype(np.int64)) + int(first)) * float(step)
    return out


def save_lap(path: Path, fast: dict, slow: dict, score: dict, steps: dict, meta: dict):
    data = {}
    for grp, cols in (("f", fast), ("s", slow), ("c", score)):
        for k, v in pack(cols, steps).items():
            data[f"{grp}.{k}"] = v
    data["meta"] = np.frombuffer(json.dumps(meta, ensure_ascii=False).encode("utf-8"), dtype=np.uint8)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        np.savez_compressed(f, **data)
    os.replace(tmp, path)


def load_lap(path: Path) -> tuple[dict, dict, dict, dict]:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(bytes(z["meta"]).decode("utf-8"))
        groups = {"f": {}, "s": {}, "c": {}}
        for k in z.files:
            if "." in k:
                g, rest = k.split(".", 1)
                groups[g][rest] = z[k]
        return unpack(groups["f"]), unpack(groups["s"]), unpack(groups["c"]), meta


STEPS = {"t": 0.0005, "ts": 0.0005, "tc": 0.0005, "psi": 0.0002, "sd": 0.05, "plr": 0.01,
         "edge": 0.01, "yel": 1.0, "pit": 1.0, "place": 1.0, "pch": 0.0005, "rol": 0.0005}
STEPS.update({n: s for n, _p, s, _k in FAST + SLOW})
STEPS.update({f"{n}{i}": s for n, _p, s, _k in FAST_WHEEL + SLOW_WHEEL for i in range(4)})


def text(raw) -> str:
    return bytes(raw).split(b"\0", 1)[0].decode("utf-8", "replace").strip()


def slug(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:48] or "piste"


# ---------------------------------------------------------------------------------------
# Accès à la mémoire partagée
# ---------------------------------------------------------------------------------------
class ShmSource:
    """« LMU_Data » en lecture seule. N'est jamais créée par nous : jeu fermé = rien à lire."""

    def __init__(self):
        self.h = self.v = None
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
        h = k32.OpenFileMappingW(0x0004, 0, "LMU_Data")            # FILE_MAP_READ
        if not h:
            return False
        v = k32.MapViewOfFile(h, 0x0004, 0, 0, 0)
        if not v:
            k32.CloseHandle(ctypes.c_void_p(h))
            return False
        self.h, self.v = h, v
        self.obj = ctypes.cast(v, ctypes.POINTER(lmu_shm.LMUObjectOut)).contents
        return True

    def close(self):
        self.obj = None
        if sys.platform == "win32":
            k32 = ctypes.windll.kernel32
            if self.v:
                k32.UnmapViewOfFile(ctypes.c_void_p(self.v))
            if self.h:
                k32.CloseHandle(ctypes.c_void_p(self.h))
        self.h = self.v = None


# ---------------------------------------------------------------------------------------
# Adversaires : meilleur tour de chacun (vitesse et ligne, 5 mesures par seconde)
# ---------------------------------------------------------------------------------------
class Rivals:
    FIELDS = ("mLapDist", "mPathLateral", "mTotalLaps", "mInPits")
    KEEP_S = 420.0

    def __init__(self):
        self.ticks = []                    # (et, ids, lapdist, lateral, vitesse, tours, stands)
        self.laps = {}                     # slot -> (tours, et de départ)
        self.best = {}                     # clé pilote -> dict

    def feed(self, et: float, veh: np.ndarray):
        if self.ticks and et < self.ticks[-1][0] - 1:
            self.ticks.clear()
            self.laps.clear()
        vel = veh["mLocalVel"]
        spd = np.sqrt(vel["x"] ** 2 + vel["y"] ** 2 + vel["z"] ** 2).astype(np.float32)
        ids = veh["mID"].copy()
        self.ticks.append((et, ids, veh["mLapDist"].astype(np.float32),
                           veh["mPathLateral"].astype(np.float32), spd,
                           veh["mTotalLaps"].copy(), veh["mInPits"].copy()))
        while self.ticks and et - self.ticks[0][0] > self.KEEP_S:
            self.ticks.pop(0)
        for k in range(len(veh)):
            slot, n = int(ids[k]), int(veh["mTotalLaps"][k])
            prev = self.laps.get(slot)
            if prev is None or n < prev[0]:
                self.laps[slot] = (n, None)
            elif n > prev[0]:
                start = float(veh["mLapStartET"][k])
                if prev[1] is not None:
                    self._lap_done(veh[k], slot, prev[1], start)
                self.laps[slot] = (n, start)

    def _lap_done(self, v, slot: int, t0: float, t1: float):
        lap = float(v["mLastLapTime"])
        if not 20 < lap < 900 or abs((t1 - t0) - lap) > 1.5:
            return
        name = text(v["mDriverName"])
        veh = text(v["mVehicleName"])
        key = f"{name}|{veh}"
        old = self.best.get(key)
        laps = (old["laps"] if old else []) + [round(lap, 3)]
        if old is not None and old["time"] <= lap:
            old["laps"] = laps[-60:]
            return
        t, s, n, sp = [], [], [], []
        for et, ids, ld, lat, spd, _l, pits in self.ticks:
            if et < t0 - 0.3 or et > t1 + 0.3:
                continue
            j = np.nonzero(ids == slot)[0]
            if len(j) and not pits[j[0]]:
                t.append(et - t0)
                s.append(float(ld[j[0]]))
                n.append(float(lat[j[0]]))
                sp.append(float(spd[j[0]]))
        s1, s2 = float(v["mLastSector1"]), float(v["mLastSector2"])
        self.best[key] = {
            "name": name, "veh": veh, "cls": text(v["mVehicleClass"]), "time": round(lap, 3),
            "s1": round(s1, 3) if s1 > 0 else None,
            "s2": round(s2 - s1, 3) if s2 > s1 > 0 else None,
            "s3": round(lap - s2, 3) if s2 > 0 else None,
            "player": bool(v["mIsPlayer"]), "laps": laps[-60:],
            "t": np.round(t, 2).tolist(), "s": np.round(s, 1).tolist(),
            "n": np.round(n, 2).tolist(), "v": np.round(sp, 2).tolist()}

    def export(self) -> list:
        return sorted(self.best.values(), key=lambda d: d["time"])


# ---------------------------------------------------------------------------------------
# Enregistreur
# ---------------------------------------------------------------------------------------
SESSION_NAMES = {0: "Essais libres", 1: "Essais libres", 2: "Essais libres", 3: "Essais libres",
                 4: "Essais libres", 5: "Qualifications", 6: "Qualifications", 7: "Qualifications",
                 8: "Qualifications", 9: "Warm-up", 10: "Course", 11: "Course", 12: "Course",
                 13: "Course"}


class LapBuffer:
    """Un tour en cours : octets bruts, convertis par paquets en colonnes float32."""

    def __init__(self, lap: int, start: float):
        self.lap, self.start = lap, start
        self.first = start                 # première mesure : un tour pris en route n'est pas complet
        self.raw = bytearray()
        self.count = 0
        self.parts = []
        self.slow = []
        self.score = {k: [] for k in ("tc",) + tuple(n for n, _ in SCORE)}
        self.n_total = 0

    def add(self, raw: bytes):
        self.raw += raw
        self.count += 1
        self.n_total += 1
        if self.count >= CHUNK:
            self.convert()

    def add_score(self, et: float, v):
        s = self.score
        s["tc"].append(et - self.start)
        s["sd"].append(v.mLapDist)
        s["plr"].append(v.mPathLateral)
        s["edge"].append(v.mTrackEdge)
        s["yel"].append(1.0 if v.mUnderYellow else 0.0)
        s["pit"].append(1.0 if v.mInPits else 0.0)
        s["place"].append(float(v.mPlace))

    def convert(self):
        if not self.count:
            return
        a = np.frombuffer(bytes(self.raw), dtype=_dtype(lmu_shm.LMUVehicleTelemetry))
        self.raw = bytearray()
        offset = self.n_total - self.count
        self.count = 0
        fast = {"t": a["mElapsedTime"] - self.start}
        for n, p, _s, k in FAST:
            fast[n] = np.float32(k) * _field(a, p).astype(np.float32)
        ori = a["mOri"]                      # lignes de la matrice d'orientation
        # avant de la voiture = -z local ; en carte : (-Xz, -Zz)
        fx, fy = -ori["z"][:, 0], -ori["z"][:, 2]
        fast["psi"] = np.arctan2(fy, fx)
        fast["pch"] = np.arcsin(np.clip(-ori["z"][:, 1], -1, 1)).astype(np.float32)
        fast["rol"] = np.arcsin(np.clip(ori["x"][:, 1], -1, 1)).astype(np.float32)
        wh = a["mWheels"]
        for n, p, _s, k in FAST_WHEEL:
            f = _field_w(wh, p)
            for i in range(4):
                fast[f"{n}{i}"] = np.float32(k) * f[:, i].astype(np.float32)
        self.parts.append(fast)
        pick = np.arange((-offset) % SLOW_EVERY, len(a), SLOW_EVERY)
        if len(pick):
            b = a[pick]
            slow = {"ts": b["mElapsedTime"] - self.start}
            for n, p, _s, k in SLOW:
                slow[n] = np.float32(k) * _field(b, p).astype(np.float32)
            wb = b["mWheels"]
            for n, p, _s, k in SLOW_WHEEL:
                f = _field_w(wb, p)
                for i in range(4):
                    slow[f"{n}{i}"] = np.float32(k) * f[:, i].astype(np.float32)
            self.slow.append(slow)

    def columns(self):
        self.convert()
        fast = {k: np.concatenate([p[k] for p in self.parts]) for k in self.parts[0]} if self.parts else {}
        if fast:
            fast["psi"] = np.unwrap(fast["psi"])
        slow = {k: np.concatenate([p[k] for p in self.slow]) for k in self.slow[0]} if self.slow else {}
        score = {k: np.asarray(v, dtype=np.float64) for k, v in self.score.items()}
        return fast, slow, score


def _field_w(wh, path: str):
    """Comme _field, mais pour le tableau [mesure, roue]."""
    parts = path.split(".")
    a = wh[parts[0]]
    return a[:, :, int(parts[1])] if len(parts) > 1 else a


class Recorder:
    """Fil d'enregistrement. `on_event(kind, payload)` : "status", "lap" (tour écrit), "session"."""

    def __init__(self, root: Path, hz: int = DEFAULT_HZ, source=None, on_event=None, log=None,
                 rivals: bool = True):
        self.root = Path(root)
        self.hz = max(20, min(100, int(hz)))
        self.src = source or ShmSource()
        self.on_event = on_event or (lambda k, p: None)
        self.log = log or (lambda *a: None)
        self.want_rivals = rivals
        self.enabled = True
        self.setup_hook = None                # fonction (séance, dossier) -> identifiant du réglage
        self._io = threading.Lock()           # la mémoire du jeu ne se ferme pas pendant une lecture directe
        self.thread = None
        self._stop = threading.Event()
        self._jobs = []
        self._cv = threading.Condition()
        self._writer = None
        self.state = {"state": "off", "track": "", "car": "", "lap": 0, "laps": 0, "session": ""}
        self._reset_session()

    # --- cycle de vie ---
    @property
    def available(self) -> bool:
        return self.src.usable

    def start(self):
        if self.thread is not None:
            return
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, name="racetrace-rec", daemon=True)
        self.thread.start()

    def stop(self, wait: float = 4.0):
        self._stop.set()
        t, self.thread = self.thread, None
        if t is not None:
            t.join(wait)
        w = self._writer
        if w is not None:
            with self._cv:
                self._cv.notify_all()
            w.join(wait)
        with self._io:
            self.src.close()

    def live(self) -> dict | None:
        """La course en ce moment, lue une seule fois à la demande (pour l'ingé). None : jeu fermé ou figé."""
        with self._io:
            o = self.src.obj
            if o is None:
                return None
            info, tel = o.scoring.scoringInfo, o.telemetry
            et0, tick = float(info.mCurrentET), int(o.generic.events.SME_UPDATE_SCORING)
            end = time.monotonic() + 0.6
            while time.monotonic() < end:           # une mémoire qui ne bouge plus = jeu fermé ou en pause
                if int(o.generic.events.SME_UPDATE_SCORING) != tick or float(info.mCurrentET) != et0:
                    break
                time.sleep(0.03)
            else:
                return None
            n = max(0, min(int(info.mNumVehicles), lmu_shm.LMU_MAX_VEHICLES))
            vs = [o.scoring.vehScoringInfo[i] for i in range(n)]
            cars = [{"name": text(v.mDriverName), "cls": text(v.mVehicleClass), "place": int(v.mPlace), "laps": int(v.mTotalLaps),
                     "me": bool(v.mIsPlayer), "lead": float(v.mTimeBehindLeader), "lead_laps": int(v.mLapsBehindLeader),
                     "best": float(v.mBestLapTime), "last": float(v.mLastLapTime), "pit": bool(v.mInPits),
                     "stops": int(v.mNumPitstops), "pen": int(v.mNumPenalties), "garage": bool(v.mInGarageStall)} for v in vs]
            out = {"track": text(info.mTrackName), "session": SESSION_NAMES.get(int(info.mSession), "Séance"), "race": int(info.mSession) >= 10,
                   "left": float(info.mEndET) - float(info.mCurrentET), "max_laps": int(info.mMaxLaps), "driving": bool(info.mInRealtime),
                   "air": float(info.mAmbientTemp), "road": float(info.mTrackTemp), "rain": float(info.mRaining),
                   "wet": float(info.mAvgPathWetness), "phase": int(info.mGamePhase), "cars": cars, "car": None}
            idx = int(tel.playerVehicleIdx)
            if tel.playerHasVehicle and idx < lmu_shm.LMU_MAX_VEHICLES:
                t = tel.telemInfo[idx]
                w = [t.mWheels[i] for i in range(4)]
                out["car"] = {
                    "name": text(t.mVehicleName), "fuel": float(t.mFuel), "fuel_cap": float(t.mFuelCapacity), "ve": float(t.mVirtualEnergy),
                    "lap_start": float(t.mLapStartET), "tyre": [float(sum(q.mTemperature)) / 3 - 273.15 for q in w],
                    "pr": [float(q.mPressure) for q in w], "wear": [float(q.mWear) for q in w], "brake": [float(q.mBrakeTemp) - 273.15 for q in w],
                    "opt": [float(w[i].mOptimalTemp) for i in (0, 2)], "flat": [bool(q.mFlat) for q in w], "lost": [bool(q.mDetached) for q in w],
                    "dent": [int(x) for x in t.mDentSeverity], "parts": bool(t.mDetached), "hot": bool(t.mOverheating),
                    "water": float(t.mEngineWaterTemp), "tc": int(t.mTC), "abs": int(t.mABS), "bias_r": float(t.mRearBrakeBias)}
            return out

    def _set(self, **kw):
        new = dict(self.state, **kw)
        if new != self.state:
            self.state = new
            self._emit("status", dict(new))

    def _emit(self, kind, payload):
        try:
            self.on_event(kind, payload)
        except Exception as exc:                # l'affichage ne doit jamais couper l'enregistrement
            self.log("RaceTrace : %s", exc)

    def _reset_session(self):
        self.key = None
        self.dir = None
        self.meta = None
        self.buf = None
        self.pending = None
        self.tick = None
        self.last_et = None
        self.stint = 0
        self.rivals = Rivals()

    # --- boucle ---
    def _run(self):
        fine = False
        period = 1.0 / self.hz
        nxt = time.perf_counter()
        try:
            while not self._stop.is_set():
                live = False
                if self.enabled and self.src.open():
                    try:
                        live = self.step()
                    except Exception as exc:
                        self.log("RaceTrace, lecture : %s: %s", type(exc).__name__, exc)
                        self._close_session()
                        self._stop.wait(2.0)
                        continue
                elif self.key is not None:
                    self._close_session()
                if live != fine and sys.platform == "win32" and sys.version_info < (3, 11):
                    try:                        # avant Python 3.11, sleep() est à 15 ms près
                        (ctypes.windll.winmm.timeBeginPeriod if live
                         else ctypes.windll.winmm.timeEndPeriod)(1)
                    except Exception:
                        pass
                fine = live
                if live:
                    nxt += period
                    d = nxt - time.perf_counter()
                    if d > 0:
                        time.sleep(d)
                    elif d < -0.25:
                        nxt = time.perf_counter()
                else:
                    self._stop.wait(0.5 if self.src.obj is not None else 3.0)
                    nxt = time.perf_counter()
        finally:
            self._close_session()

    def step(self) -> bool:
        """Une mesure. Vrai tant que tu es en piste (cadence rapide)."""
        o = self.src.obj
        info = o.scoring.scoringInfo
        tel = o.telemetry
        idx = int(tel.playerVehicleIdx)
        if not info.mInRealtime or not tel.playerHasVehicle or idx >= lmu_shm.LMU_MAX_VEHICLES:
            if self.buf is not None or self.pending is not None:
                self._finish_lap(None)           # retour au garage : le tour en cours est incomplet
                self._flush_pending(force=True)
            self._set(state="wait" if info.mNumVehicles else "menu")
            return False
        t = tel.telemInfo[idx]
        addr = ctypes.addressof(t)
        size = ctypes.sizeof(lmu_shm.LMUVehicleTelemetry)
        for _ in range(3):                       # évite une image à cheval sur deux mises à jour
            et = t.mElapsedTime
            raw = ctypes.string_at(addr, size)
            if t.mElapsedTime == et:
                break
        if et == self.last_et:
            return True
        track, car = text(t.mTrackName) or text(info.mTrackName), text(t.mVehicleName)
        key = (track, car, int(info.mSession))
        if key != self.key or (self.last_et is not None and et < self.last_et - 2.0):
            self._close_session()
            self.key = key
            self.meta = self._session_meta(o, t, track, car)
        gap = self.last_et is not None and et - self.last_et > 1.5
        self.last_et = et
        # score : 5 fois par seconde
        sc = int(o.generic.events.SME_UPDATE_SCORING)
        new_score = sc != self.tick
        me = None
        if new_score:
            self.tick = sc
            me = self._me(o, int(t.mID))
            if me is not None:
                self._on_score(o, info, me, et)
        ctrl_ok = self._control in (0, None)
        lap, start = int(t.mLapNumber), float(t.mLapStartET)
        b = self.buf
        if b is not None:
            # le numéro du tour et l'heure de départ ne changent pas toujours dans la même mise à jour
            if gap:
                self._finish_lap(None)
            elif abs(start - b.start) > 1.0:            # passage de la ligne, ou nouveau départ
                crossed = start > b.start + 15 and abs(et - start) < 2.5
                self._finish_lap(start if crossed else None)
            elif lap != b.lap:
                if et - b.start < 3.0:
                    b.lap = lap
                else:
                    self._late = self._late if self._late is not None else et
                    if et - self._late > 0.6:
                        self._finish_lap(None)
            b = self.buf
        if not ctrl_ok or self._garage:
            self._set(state="wait")
            return self._garage is False
        if b is None:
            self._late = None
            b = self.buf = LapBuffer(lap, start)
            b.first = et
            self._set(state="rec", track=track, car=car, lap=lap, session=self.meta["session"])
        b.add(raw)
        if me is not None:
            b.add_score(et, me)
        return True

    _late = None
    _control = None
    _garage = False
    _me_idx = 0

    def _me(self, o, slot: int):
        n = max(0, min(int(o.scoring.scoringInfo.mNumVehicles), lmu_shm.LMU_MAX_VEHICLES))
        vs = o.scoring.vehScoringInfo
        i = self._me_idx
        if i < n and vs[i].mIsPlayer:
            return vs[i]
        for i in range(n):
            if vs[i].mIsPlayer:
                self._me_idx = i
                return vs[i]
        return None

    def _on_score(self, o, info, me, et: float):
        c = int(me.mControl)
        self._control = c if c < 128 else None
        self._garage = bool(me.mInGarageStall)
        p = self.pending
        if p is not None:
            if int(me.mTotalLaps) != p["laps_before"] or et - p["at"] > 2.0:
                if int(me.mTotalLaps) != p["laps_before"]:
                    p["last"] = (float(me.mLastSector1), float(me.mLastSector2), float(me.mLastLapTime))
                self._flush_pending(force=True)
        self._laps_done = int(me.mTotalLaps)
        if self.want_rivals:
            n = max(0, min(int(info.mNumVehicles), lmu_shm.LMU_MAX_VEHICLES))
            if n:
                v0 = o.scoring.vehScoringInfo
                raw = ctypes.string_at(ctypes.addressof(v0), n * ctypes.sizeof(lmu_shm.LMUVehicleScoring))
                self.rivals.feed(float(info.mCurrentET),
                                 np.frombuffer(raw, dtype=_dtype(lmu_shm.LMUVehicleScoring)))

    _laps_done = 0

    # --- session ---
    def _session_meta(self, o, t, track, car) -> dict:
        info = o.scoring.scoringInfo
        me = self._me(o, int(t.mID))
        now = time.time()
        return {
            "format": FORMAT, "source": "orbit", "created": now,
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
            "track": track, "length": float(info.mLapDist), "car": car,
            "model": text(t.mVehicleModel), "cls": text(me.mVehicleClass) if me is not None else "",
            "driver": text(me.mDriverName) if me is not None else text(info.mPlayerName),
            "session": SESSION_NAMES.get(int(info.mSession), "Séance"),
            "online": bool(int(info.mGameMode) in (2, 3) and int(info.mServerPublicIP)),
            "server": text(info.mServerName), "game": int(o.generic.gameVersion),
            "air": round(float(info.mAmbientTemp), 1), "road": round(float(info.mTrackTemp), 1),
            "rain": round(float(info.mRaining), 2), "wet": round(float(info.mAvgPathWetness), 3),
            "wheel_deg": float(t.mPhysicalSteeringWheelRange) or float(t.mVisualSteeringWheelRange),
            "rpm_max": float(t.mEngineMaxRPM), "fuel_cap": float(t.mFuelCapacity),
            "tyres": [text(t.mFrontTireCompoundName), text(t.mRearTireCompoundName)],
            "tyre_opt": [round(float(t.mWheels[i].mOptimalTemp), 1) for i in (0, 2)],
            "fixed_setup": bool(info.mIsFixedSetup), "hz": self.hz, "laps": []}

    def _ensure_dir(self, meta) -> Path:
        if meta.get("id") is None:
            base = time.strftime("%Y%m%d-%H%M%S", time.localtime(meta["created"]))
            name = f"{base}_{slug(meta['track'])}"
            d, n = self.root / name, 1
            while d.exists():
                n += 1
                d = self.root / f"{name}-{n}"
            d.mkdir(parents=True)
            meta["id"] = d.name
        return self.root / meta["id"]

    def _close_session(self):
        self._finish_lap(None)
        self._flush_pending(force=True)
        if self.meta is not None and self.meta.get("id"):
            self._queue(("rivals", self.meta, self.rivals.export()))
            self._queue(("end", self.meta))
        self._reset_session()
        self._set(state="idle" if self.src.obj is not None else "off", lap=0)

    # --- tours ---
    def _finish_lap(self, next_start):
        b, self.buf = self.buf, None
        if b is None:
            return
        o = self.src.obj
        if b.n_total < self.hz * 8:               # moins de 8 s : rien à analyser
            return
        t = None
        if o is not None:
            tel = o.telemetry
            i = int(tel.playerVehicleIdx)
            if i < lmu_shm.LMU_MAX_VEHICLES:
                t = tel.telemInfo[i]
        if b.first - b.start > 1.5:
            next_start = None
        aids = {}
        if t is not None:
            aids = {"tc": int(t.mTC), "tc_slip": int(t.mTCSlip), "tc_cut": int(t.mTCCut),
                    "abs": int(t.mABS), "map": int(t.mMotorMap), "arb_f": int(t.mFrontAntiSway),
                    "arb_r": int(t.mRearAntiSway), "bias_r": round(float(t.mRearBrakeBias), 4)}
        info = o.scoring.scoringInfo if o is not None else None
        self._flush_pending(force=True)
        self.pending = {
            "buf": b, "complete": next_start is not None,
            "time": (next_start - b.start) if next_start is not None else None,
            "laps_before": self._laps_done, "at": self.last_et or 0.0, "last": None, "aids": aids,
            "cond": {"air": round(float(info.mAmbientTemp), 1), "road": round(float(info.mTrackTemp), 1),
                     "rain": round(float(info.mRaining), 2), "wet": round(float(info.mAvgPathWetness), 3)}
            if info is not None else {}}
        if next_start is None:
            self._flush_pending(force=True)

    def _flush_pending(self, force=False):
        p = self.pending
        if p is None or not force:
            return
        self.pending = None
        self._queue(("lap", self.meta, p))

    # --- écriture (fil séparé, ne vit que quand il y a du travail) ---
    def _queue(self, job):
        with self._cv:
            self._jobs.append(job)
            if self._writer is None or not self._writer.is_alive():
                self._writer = threading.Thread(target=self._write_loop, name="racetrace-save",
                                                daemon=True)
                self._writer.start()
            self._cv.notify()

    def _write_loop(self):
        while True:
            with self._cv:
                if not self._jobs:
                    self._cv.wait(20)
                if not self._jobs:
                    self._writer = None
                    return
                job = self._jobs.pop(0)
            try:
                self._do_job(job)
            except Exception as exc:
                self.log("RaceTrace, écriture : %s: %s", type(exc).__name__, exc)

    def drain(self, timeout: float = 30.0):
        """Attend la fin des écritures (tests, fermeture)."""
        end = time.monotonic() + timeout
        while self._jobs and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.05)

    def _do_job(self, job):
        kind, meta = job[0], job[1]
        if kind == "lap":
            self._save_lap(meta, job[2])
        elif kind == "rivals":
            if job[2]:
                p = self._ensure_dir(meta) / "rivals.json"
                p.write_text(json.dumps(job[2], ensure_ascii=False, separators=(",", ":")), "utf-8")
        elif kind == "end":
            self._write_meta(meta, done=True)
            self._emit("session", dict(meta))

    def _write_meta(self, meta, done=False):
        d = self._ensure_dir(meta)
        m = dict(meta, done=done)
        tmp = d / "session.json.tmp"
        tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, d / "session.json")

    def _save_lap(self, meta, p):
        b = p["buf"]
        fast, slow, score = b.columns()
        if not fast:
            return
        d = self._ensure_dir(meta)
        n = len(meta["laps"]) + 1
        last = p["last"]
        official = last[2] if last and last[2] > 0 else None
        calc = p["time"]
        if official is not None and calc is not None and abs(official - calc) > 1.0:
            official = None                     # score d'un autre tour : on garde le temps calculé
            last = None
        inval = fast["inval"] > 0.5
        rec = {
            "n": n, "lap": b.lap, "file": f"lap_{n:03d}.npz", "complete": bool(p["complete"]),
            "time": round(official if official is not None else calc, 3) if calc else None,
            "s1": round(last[0], 3) if last and last[0] > 0 else None,
            "s2": round(last[1] - last[0], 3) if last and last[1] > last[0] > 0 else None,
            "s3": round(last[2] - last[1], 3) if last and last[2] > last[1] > 0 else None,
            "valid": bool(p["complete"]) and not bool(inval.any())
            and not (last is not None and last[2] <= 0),
            "pit": bool((score["pit"] > 0.5).any()) if len(score["pit"]) else False,
            "yellow": round(float((score["yel"] > 0.5).mean()), 3) if len(score["yel"]) else 0.0,
            "start": round(b.start, 3), "aids": p["aids"], "cond": p["cond"]}
        if self.setup_hook is not None:          # le réglage ne change qu'au garage : le lire ici suffit
            try:
                fp = self.setup_hook(meta, d)
                if fp:
                    rec["setup"] = fp
            except Exception as exc:
                self.log("RaceTrace, réglage : %s: %s", type(exc).__name__, exc)
        save_lap(d / rec["file"], fast, slow, score, STEPS, rec)
        meta["laps"].append(rec)
        if self.want_rivals and self.rivals.best and self.meta is meta:
            (d / "rivals.json").write_text(json.dumps(self.rivals.export(), ensure_ascii=False,
                                                      separators=(",", ":")), "utf-8")
        self._write_meta(meta)
        if self.meta is meta:
            self._set(laps=len(meta["laps"]))
        self._emit("lap", {"session": meta["id"], "lap": rec, "online": meta["online"]})
