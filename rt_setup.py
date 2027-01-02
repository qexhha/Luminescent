# -*- coding: utf-8 -*-
"""RaceTrace, partie 6 : ton réglage (setup) et les conseils au cas par cas.

- Reconnaître : Le Mans Ultimate écrit le réglage chargé dans UserData/player/TempModFile.svm. On le lit
  (lecture seule), on l'associe au tour, et on retrouve son nom en le comparant à tes fichiers enregistrés.
- Comparer : tous tes tours sur ce circuit avec cette voiture sont rangés par réglage ; chaque changement
  reçoit un verdict, avec sa marge d'incertitude.
- Conseiller : un symptôme mesuré sur plusieurs tours -> un seul changement à essayer, d'un cran, en partant
  de ta valeur actuelle. Ce qui a déjà empiré chez toi passe en dernier. Ce qui disparaît dans tes meilleurs
  tours est annoncé comme du pilotage, pas comme un réglage.

Rien n'est jamais écrit dans les dossiers du jeu. Aucune dépendance à Qt ni à numpy.
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics as st
import time
import urllib.request
from pathlib import Path

# clé -> (nom, famille, mot pour « moins », mot pour « plus »)
PARAM = {
    "RWSetting": ("Aileron arrière", "Aéro", "un cran d'appui en moins", "un cran d'appui en plus"),
    "FWSetting": ("Appui avant", "Aéro", "un cran d'appui en moins", "un cran d'appui en plus"),
    "BrakeDuctSetting": ("Écopes de frein avant", "Aéro", "un cran plus ouvertes", "un cran plus fermées"),
    "BrakeDuctRearSetting": ("Écopes de frein arrière", "Aéro", "un cran plus ouvertes", "un cran plus fermées"),
    "WaterRadiatorSetting": ("Radiateur d'eau", "Aéro", "un cran plus ouvert", "un cran plus fermé"),
    "OilRadiatorSetting": ("Radiateur d'huile", "Aéro", "un cran plus ouvert", "un cran plus fermé"),
    "FrontAntiSwaySetting": ("Barre antiroulis avant", "Suspension", "un cran plus souple", "un cran plus ferme"),
    "RearAntiSwaySetting": ("Barre antiroulis arrière", "Suspension", "un cran plus souple", "un cran plus ferme"),
    "FrontToeInSetting": ("Pincement avant", "Géométrie", "un cran vers l'ouverture", "un cran vers le pincement"),
    "RearToeInSetting": ("Pincement arrière", "Géométrie", "un cran de pincement en moins", "un cran de pincement en plus"),
    "SteerLockSetting": ("Butée de direction", "Commandes", "un cran de moins", "un cran de plus"),
    "RearBrakeSetting": ("Répartition de frein", "Freins", "un cran vers l'avant", "un cran vers l'arrière"),
    "BrakeMigrationSetting": ("Migration de frein", "Freins", "un cran de moins", "un cran de plus"),
    "BrakePressureSetting": ("Pression de frein max", "Freins", "un cran de moins", "un cran de plus"),
    "TractionControlMapSetting": ("Antipatinage (TC)", "Électronique", "un cran de moins", "un cran de plus"),
    "TCPowerCutMapSetting": ("TC, coupure", "Électronique", "un cran de moins", "un cran de plus"),
    "TCSlipAngleMapSetting": ("TC, glissement permis", "Électronique", "un cran de moins", "un cran de plus"),
    "AntilockBrakeSystemMapSetting": ("ABS", "Électronique", "un cran de moins", "un cran de plus"),
    "EngineMixtureSetting": ("Cartographie moteur", "Électronique", "un cran de moins", "un cran de plus"),
    "EngineBrakingMapSetting": ("Frein moteur", "Électronique", "un cran de moins", "un cran de plus"),
    "RatioSetSetting": ("Rapports de boîte", "Transmission", "plus courts", "plus longs"),
    "FinalDriveSetting": ("Pont", "Transmission", "un cran plus court", "un cran plus long"),
    "DiffPowerSetting": ("Différentiel, accélération", "Transmission", "un cran de moins", "un cran de plus"),
    "DiffCoastSetting": ("Différentiel, décélération", "Transmission", "un cran de moins", "un cran de plus"),
    "DiffPreloadSetting": ("Précharge de différentiel", "Transmission", "un cran de moins", "un cran de plus"),
    "CamberSetting": ("Carrossage", "Géométrie", "un cran moins négatif", "un cran plus négatif"),
    "PressureSetting": ("Pression des pneus", "Pneus", "un cran de moins", "un cran de plus"),
    "SpringSetting": ("Ressorts", "Suspension", "un cran plus souples", "un cran plus fermes"),
    "TenderSpringSetting": ("Ressorts auxiliaires", "Suspension", "un cran plus souples", "un cran plus fermes"),
    "PackerSetting": ("Butées de suspension", "Suspension", "un cran de moins", "un cran de plus"),
    "RideHeightSetting": ("Hauteur de caisse", "Suspension", "un cran plus bas", "un cran plus haut"),
    "SlowBumpSetting": ("Compression lente", "Amortisseurs", "un cran plus souple", "un cran plus ferme"),
    "FastBumpSetting": ("Compression rapide", "Amortisseurs", "un cran plus souple", "un cran plus ferme"),
    "SlowReboundSetting": ("Détente lente", "Amortisseurs", "un cran plus souple", "un cran plus ferme"),
    "FastReboundSetting": ("Détente rapide", "Amortisseurs", "un cran plus souple", "un cran plus ferme"),
    "BrakeDiscSetting": ("Disques de frein", "Freins", "un cran plus fins", "un cran plus épais"),
}
FAMILIES = ("Aéro", "Suspension", "Amortisseurs", "Géométrie", "Pneus", "Freins", "Électronique", "Transmission", "Commandes")
# ce qui change d'une sortie à l'autre sans être un réglage de la voiture
IGNORE = re.compile(r"(Fuel|VirtualEnergy|Pitstop|Compound|^Notes$|^Symmetric$|^Custom$|^Downforce$|^Balance$|^Ride$|^Gearing$)", re.I)
FIXED = re.compile(r"^(non-?adjustable|n/?a|fixed|none|-*)$", re.I)
WHEELS = {"FRONTLEFT": "FL", "FRONTRIGHT": "FR", "REARLEFT": "RL", "REARRIGHT": "RR"}


# ---------------------------------------------------------------------------------------
# Lecture des fichiers .svm
# ---------------------------------------------------------------------------------------
def parse_svm(raw) -> dict:
    """{"car": ..., "vals": {"SUSPENSION.FrontAntiSwaySetting": [4, "P4"], "FL.CamberSetting": [...]}}"""
    if isinstance(raw, (bytes, bytearray)):
        for enc in ("utf-8-sig", "cp1252"):
            try:
                raw = bytes(raw).decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raw = bytes(raw).decode("latin-1")
    sec, car, vals = "", "", {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        m = re.fullmatch(r"\[(\w+)\]", line)
        if m:
            sec = WHEELS.get(m.group(1).upper(), m.group(1).upper())
            continue
        k, eq, v = line.partition("=")
        if not eq:
            continue
        if k == "VehicleClassSetting":
            car = v.split("//")[0].strip().strip('"')
            continue
        idx, _, disp = v.partition("//")
        if not sec or sec == "BASIC" or not re.fullmatch(r"-?\d+", idx.strip()):
            continue
        if k.strip():
            vals[f"{sec}.{k.strip()}"] = [int(idx), disp.strip()]
    return {"car": car, "vals": vals}


# noms utilisés par le jeu hors des fichiers .svm (page du garage, fichiers de télémétrie)
_VM = (("FRONT_ANTISWAY", "SUSPENSION.FrontAntiSwaySetting"), ("REAR_ANTISWAY", "SUSPENSION.RearAntiSwaySetting"),
       ("REAR_WING", "REARWING.RWSetting"), ("FRONT_WING", "FRONTWING.FWSetting"), ("BRAKE_DUCTS_REAR", "BODYAERO.BrakeDuctRearSetting"),
       ("BRAKE_DUCTS", "BODYAERO.BrakeDuctSetting"), ("BRAKE_BALANCE", "CONTROLS.RearBrakeSetting"),
       ("BRAKE_PRESSURE", "CONTROLS.BrakePressureSetting"), ("TRACTIONCONTROLMAP", "CONTROLS.TractionControlMapSetting"),
       ("ANTILOCKBRAKESYSTEMMAP", "CONTROLS.AntilockBrakeSystemMapSetting"), ("STEER_LOCK", "CONTROLS.SteerLockSetting"),
       ("DIFF_PRELOAD", "DRIVELINE.DiffPreloadSetting"), ("FRONT_TOE_IN", "SUSPENSION.FrontToeInSetting"),
       ("REAR_TOE_IN", "SUSPENSION.RearToeInSetting"))
_WM = {"CAMBER": "CamberSetting", "PRESSURE": "PressureSetting", "SPRING": "SpringSetting", "RIDE_HEIGHT": "RideHeightSetting",
       "RIDEHEIGHT": "RideHeightSetting", "PACKER": "PackerSetting", "SLOW_BUMP": "SlowBumpSetting", "FAST_BUMP": "FastBumpSetting",
       "SLOW_REBOUND": "SlowReboundSetting", "FAST_REBOUND": "FastReboundSetting"}


def from_game(j) -> dict:
    """Réglage donné par le jeu sous forme d'objets {"value", "stringValue"} : mêmes clés que les .svm quand
    la correspondance est connue, sinon le nom du jeu."""
    if isinstance(j, str):
        try:
            j = json.loads(j)
        except ValueError:
            j = None
    while isinstance(j, dict) and len(j) == 1 and isinstance(next(iter(j.values())), dict):
        j = next(iter(j.values()))
    vals = {}
    for k, v in (j.items() if isinstance(j, dict) else ()):
        if not isinstance(v, dict) or isinstance(v.get("value"), bool) or not isinstance(v.get("value"), (int, float)):
            continue
        u, key = str(k).upper(), ""
        if u.startswith("WM_"):
            w = re.search(r"(?:^|[^A-Z])(FL|FR|RL|RR)$", u) or re.search(r"(FRONT|REAR)_?(LEFT|RIGHT)", u)
            n = re.sub(r"[-_ ]*(W_)?(FL|FR|RL|RR|(FRONT|REAR)_?(LEFT|RIGHT))$", "", u[3:])
            if w and n in _WM:
                side = w.group(1) if len(w.group(1)) == 2 else w.group(1)[0] + w.group(2)[0]
                key = f"{side}.{_WM[n]}"
        else:
            key = next((t for q, t in _VM if u == "VM_" + q), "")
        vals[key or "LMU." + str(k)] = [int(v["value"]), str(v.get("stringValue") or "")]
    return {"car": "", "vals": vals}


def identity(vals: dict) -> dict:
    return {k: v[0] for k, v in vals.items() if not IGNORE.search(k.split(".", 1)[-1])
            and not re.search(r"(FUEL|ENERGY|PITSTOP|COMPOUND|TIRE_COMP)", k if k.startswith("LMU.") else "")}


def fingerprint(vals: dict) -> str:
    return hashlib.sha1(json.dumps(sorted(identity(vals).items())).encode()).hexdigest()[:10]


def adjustable(vals: dict, key: str) -> bool:
    v = vals.get(key)
    return bool(v) and not FIXED.match(v[1])


def label(key: str) -> str:
    """« FL.CamberSetting » -> « Carrossage avant gauche »."""
    sec, _, k = key.partition(".")
    p = PARAM.get(k)
    name = p[0] if p else re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", k.replace("Setting", "")).replace("_", " ").strip()
    side = {"FL": " avant gauche", "FR": " avant droit", "RL": " arrière gauche", "RR": " arrière droit",
            "F": " avant", "R": " arrière"}.get(sec, "")
    return name + side


def show(v) -> str:
    """Valeur comme dans le jeu, avec la virgule française."""
    t = (v[1] or str(v[0])) if v else "?"
    t = t.replace("(soft)", "(souple)").replace("(stiff)", "(ferme)").replace("Open", "ouvertes").replace(" deg", "°")
    return re.sub(r"(?<=\d)\.(?=\d)", ",", t)


def diff(a: dict, b: dict) -> list:
    """Ce qui change de a à b ; une même modification à gauche et à droite ne compte qu'une fois."""
    A, B = identity(a), identity(b)
    keys = [k for k in {**A, **B} if k in A and k in B and A[k] != B[k]]
    out, done = [], set()
    for k in sorted(keys):
        if k in done:
            continue
        sec, _, name = k.partition(".")
        pair = {"FL": "FR", "RL": "RR"}.get(sec)
        twin = f"{pair}.{name}" if pair else None
        if twin in keys and A.get(twin) == A[k] and B.get(twin) == B[k]:
            done.add(twin)
            k2 = ("F" if sec == "FL" else "R") + "." + name
        else:
            k2 = k
        out.append({"key": k2, "name": label(k2), "from": show(a[k]), "to": show(b[k]), "d": B[k] - A[k]})
    return out


def table(vals: dict) -> list:
    """Les réglages connus, par famille, gauche et droite réunis quand ils sont égaux."""
    fam = {f: [] for f in FAMILIES}
    for k, (name, f, _a, _b) in PARAM.items():
        for sec in sorted({x.split(".")[0] for x in vals if x.endswith("." + k)}):
            if sec in ("FR", "RR"):
                continue
            key = f"{sec}.{k}"
            if not adjustable(vals, key):
                continue
            if sec in ("FL", "RL"):
                o = vals.get(("FR." if sec == "FL" else "RR.") + k)
                same = not o or o[0] == vals[key][0]
                fam[f].append([name + (" avant" if sec == "FL" else " arrière"), show(vals[key]) + ("" if same else " / " + show(o))])
            else:
                fam[f].append([name, show(vals[key])])
    return [[f, rows] for f, rows in fam.items() if rows]


# ---------------------------------------------------------------------------------------
# Reconnaissance : quel réglage est sur la voiture ?
# ---------------------------------------------------------------------------------------
class Reader:
    """Appelé à la fin d'un tour, dans le fil d'écriture : jamais pendant la mesure."""
    MAX_FILES = 4000

    def __init__(self, game_dir, log=None):
        self.game_dir = game_dir                 # fonction : dossier du jeu ou None
        self.log = log or (lambda *a: None)
        self._cur = (None, None)
        self._files = {}                         # chemin -> (mtime, voiture, valeurs)
        self._scan = (0.0, None)
        self._no_garage = 0.0

    def player(self) -> Path | None:
        g = self.game_dir()
        p = Path(g) / "UserData" / "player" if g else None
        return p if p and p.is_dir() else None

    def current(self, track: str = "") -> dict | None:
        p = self.player()
        f = p / "TempModFile.svm" if p else None
        try:
            stt = f.stat()
            sig = (stt.st_mtime_ns, stt.st_size, track)
        except (AttributeError, OSError):
            return self.garage()
        if self._cur[0] == sig:
            return self._cur[1]
        s = parse_svm(f.read_bytes())
        if len(s["vals"]) < 10:
            return None                          # fichier en cours d'écriture ou format inconnu
        s["fp"] = fingerprint(s["vals"])
        s.update(self.name(p / "Settings", s, track))
        self._cur = (sig, s)
        return s

    def garage(self) -> dict | None:
        """Secours quand le fichier manque : la page du garage, que le jeu sert sur ce PC. Demande de lecture
        seule (GET), jamais d'envoi. Le nom du réglage n'y est pas donné."""
        now = time.monotonic()
        if now < self._no_garage:
            return None
        try:
            with self.fetch("http://127.0.0.1:6397/rest/garage/getPlayerGarageData", 0.8) as r:
                s = from_game(json.loads(r.read(4_000_000)))
        except Exception:
            s = {"vals": {}}
        if len(s["vals"]) < 10:
            self._no_garage = now + 60
            return None
        return dict(s, car="", fp=fingerprint(s["vals"]), name="", base="", changes=[])

    @staticmethod
    def fetch(url, timeout):
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=timeout)

    def _saved(self, root: Path) -> dict:
        now = time.monotonic()
        if self._scan[1] is not None and now - self._scan[0] < 20:
            return self._files
        seen = {}
        try:
            for i, f in enumerate(root.rglob("*.svm")):
                if i >= self.MAX_FILES:
                    break
                try:
                    mt = f.stat().st_mtime_ns
                    old = self._files.get(f)
                    if old and old[0] == mt:
                        seen[f] = old
                    else:
                        q = parse_svm(f.read_bytes())
                        seen[f] = (mt, q["car"], q["vals"])
                except OSError:
                    continue
        except OSError as exc:
            self.log("RaceTrace, réglages : %s", exc)
        self._files, self._scan = seen, (now, True)
        return seen

    def name(self, root: Path, s: dict, track: str) -> dict:
        """Nom exact si un fichier est identique, sinon le plus proche et ce qui a changé depuis."""
        words = set(re.findall(r"[a-z]{4,}", track.lower()))
        best = None
        mine = identity(s["vals"])
        for f, (mt, car, vals) in self._saved(root).items():
            if car != s["car"]:
                continue
            o = identity(vals)
            n = sum(1 for k, v in mine.items() if o.get(k, v) != v)
            near = len(words & set(re.findall(r"[a-z]{4,}", f.parent.name.lower())))
            rank = (n, -near, -mt)
            if best is None or rank < best[0]:
                best = (rank, f, vals, n)
        if best is None or best[3] > 24:
            return {"name": "", "base": "", "changes": []}        # réglage jamais enregistré, ou trop différent
        _r, f, vals, n = best
        ch = diff(vals, s["vals"]) if n else []
        return {"name": f.stem if not ch else "", "base": f.stem, "changes": ch}


def title(s: dict | None) -> str:
    if not s:
        return "Réglage inconnu"
    if s.get("fixed"):
        return "Réglage imposé"
    if s.get("name"):
        return s["name"]
    n = len(s.get("changes") or [])
    if s.get("base"):
        return f"{s['base']} + {n} changement{'s' if n > 1 else ''}"
    return s.get("tag") or "Réglage non enregistré"


def tag(infos: dict, order: list):
    """Un nom court à ceux que le jeu ne nomme pas : Réglage A, B, C… dans l'ordre où tu les as utilisés."""
    n = 0
    for fp in order:
        s = infos.get(fp)
        if s and not (s.get("fixed") or s.get("name") or s.get("base")):
            s["tag"] = "Réglage " + (chr(65 + n) if n < 26 else str(n + 1))
            n += 1


def attach(reader: Reader, log=None):
    """Fonction à brancher sur l'enregistreur : note le réglage du tour et le range avec la séance."""
    def hook(meta: dict, folder: Path):
        s = {"fp": "fixed", "fixed": True, "vals": {}, "car": ""} if meta.get("fixed_setup") else reader.current(meta.get("track", ""))
        if not s:
            return None
        f = folder / "setups.json"
        try:
            all_ = json.loads(f.read_text("utf-8"))
        except (OSError, ValueError):
            all_ = {}
        if s["fp"] not in all_:
            all_[s["fp"]] = {k: s.get(k) for k in ("name", "base", "changes", "vals", "car", "fixed")}
            tmp = f.with_name("setups.json.tmp")
            tmp.write_text(json.dumps(all_, ensure_ascii=False, separators=(",", ":")), "utf-8")
            tmp.replace(f)
        return s["fp"]
    return hook


# ---------------------------------------------------------------------------------------
# Statistiques par réglage
# ---------------------------------------------------------------------------------------
SPEED = {"slow": "virages lents", "mid": "virages moyens", "fast": "virages rapides"}
PHASE = {"entry": "en entrée", "mid": "au milieu", "exit": "en sortie"}
US_MAX, TAIL_MAX = 30.0, 2.5            # au-delà : volant en trop (%), arrière qui décroche (degrés)


def _fr(s: str) -> str:
    return re.sub(r"(?<=\d)\.(?=\d)", ",", s)


def _med(a):
    return st.median(a) if a else None


def _sd(a):
    """Écart-type robuste : un tour raté ne compte pas comme de l'irrégularité."""
    if len(a) < 3:
        return None
    m = st.median(a)
    return max(0.08, 1.4826 * st.median([abs(x - m) for x in a]))


def group_laps(laps: list) -> list:
    """Groupes dans l'ordre d'apparition. Un tour : voir rt_store.setups."""
    out = {}
    for q in laps:
        out.setdefault(q["setup"] or "", []).append(q)
    return [stats(fp, v) for fp, v in out.items()]


def stats(fp: str, laps: list) -> dict:
    t = sorted(q["time"] for q in laps if q["clean"])
    half = t[:max(3, (len(t) + 1) // 2)]                     # le rythme : la meilleure moitié de tes tours propres
    cells = {}
    for c in {k for q in laps for k in (q.get("bal") or {})}:
        v = [(q["bal"][c], q["time"]) for q in laps if c in (q.get("bal") or {})]
        us, ta = [x[0][0] for x in v if x[0][0] is not None], [x[0][1] for x in v if x[0][1] is not None]
        fast = sorted(v, key=lambda x: x[1])[:max(2, len(v) // 3)]
        cells[c] = {"us": _med(us), "tail": _med(ta), "n": sum(x[0][2] for x in v), "laps": len(v),
                    "us_share": sum(x > US_MAX for x in us) / len(us) if us else 0,
                    "tail_share": sum(x > TAIL_MAX for x in ta) / len(ta) if ta else 0,
                    "us_fast": _med([x[0][0] for x in fast if x[0][0] is not None]),
                    "tail_fast": _med([x[0][1] for x in fast if x[0][1] is not None])}
    ev = {}
    for q in laps:
        for e in q["events"]:
            ev.setdefault(e["kind"], []).append(e)
    ty = [q["tyres"] for q in laps if q.get("tyres")]
    road = [q["road"] for q in laps if q.get("road") is not None]
    return {"fp": fp, "laps": len(laps), "clean": len(t), "best": t[0] if t else None, "pace": _med(half) if len(t) >= 3 else None,
            "sd": _sd(half), "n": len(half), "bal": cells, "ev": ev, "tyres": ty, "road": _med(road),
            "first": laps[0]["at"], "last": laps[-1]["at"], "sids": sorted({q["sid"] for q in laps})}


def verdict(a: dict, b: dict) -> dict:
    """b est-il plus rapide que a ? Seulement si l'écart dépasse le bruit de tes propres tours."""
    if not a.get("pace") or not b.get("pace"):
        need = max(0, 3 - min(a["clean"], b["clean"]))
        return {"k": "wait", "text": f"Pas encore assez de tours propres ({need} de plus)." if need else "Pas encore assez de tours propres."}
    d = b["pace"] - a["pace"]
    sa, sb = a["sd"] or 0.25, b["sd"] or 0.25
    err = 1.7 * (sa * sa / a["n"] + sb * sb / b["n"]) ** 0.5
    road = (b["road"] or 0) - (a["road"] or 0) if a["road"] and b["road"] else 0
    note = f" Attention : piste {abs(road):.0f} °C plus {'chaude' if road > 0 else 'froide'}." if abs(road) >= 4 else ""
    if abs(d) <= max(0.08, err):
        return {"k": "same", "d": round(d, 3), "err": round(err, 3), "text": "Pas de différence nette au chrono." + note}
    return {"k": "better" if d < 0 else "worse", "d": round(d, 3), "err": round(err, 3),
            "text": _fr(f"{'Plus rapide' if d < 0 else 'Plus lent'} de {abs(d):.2f} s (± {err:.2f} s).") + note}


def balance_shift(a: dict, b: dict) -> list:
    """Ce qui a bougé dans l'équilibre, en clair, entre deux réglages."""
    out = []
    for c, q in b["bal"].items():
        p = a["bal"].get(c)
        if not p or min(p["n"], q["n"]) < 5:
            continue
        sp, ph = c.split(".")
        where = f"{PHASE[ph]} des {SPEED[sp]}"
        if p["us"] is not None and q["us"] is not None and abs(q["us"] - p["us"]) >= 15 and max(p["us"], q["us"]) > US_MAX * .8:
            out.append((abs(q["us"] - p["us"]) / 15, f"{'moins' if q['us'] < p['us'] else 'plus'} de sous-virage {where}"))
        if p["tail"] is not None and q["tail"] is not None and abs(q["tail"] - p["tail"]) >= 1.0 and max(p["tail"], q["tail"]) > TAIL_MAX * .8:
            out.append((abs(q["tail"] - p["tail"]), f"l'arrière glisse {'moins' if q['tail'] < p['tail'] else 'plus'} {where}"))
    return [t for _w, t in sorted(out, reverse=True)[:3]]


# ---------------------------------------------------------------------------------------
# Conseils
# ---------------------------------------------------------------------------------------
# (clé, sens, pourquoi, ce que ça peut dégrader : symptôme)
S = "SUSPENSION."
RULES = {
    ("us", "entry", "slow"): (
        ("CONTROLS.RearBrakeSetting", 1, "libère le train avant au freinage et aide la voiture à pivoter", "os.entry"),
        ("DRIVELINE.DiffPreloadSetting", -1, "laisse la voiture tourner quand tu lâches les gaz", "os.entry"),
        (S + "FrontToeInSetting", -1, "rend l'avant plus vif à l'inscription", ""),
        (S + "FrontAntiSwaySetting", -1, "donne plus de grip au train avant", "os.mid")),
    ("us", "entry", "fast"): (
        ("REARWING.RWSetting", -1, "rend plus de poids à l'avant à haute vitesse", "os.mid.fast"),
        (S + "FrontAntiSwaySetting", -1, "donne plus de grip au train avant", "os.mid"),
        ("F.RideHeightSetting", -1, "charge davantage l'avant", "")),
    ("us", "mid", "slow"): (
        (S + "FrontAntiSwaySetting", -1, "donne plus de grip au train avant", "os.mid"),
        (S + "RearAntiSwaySetting", 1, "fait travailler l'arrière et soulage l'avant", "os.exit"),
        ("F.SpringSetting", -1, "charge mieux les pneus avant", ""),
        ("F.CamberSetting", 1, "met plus de gomme au sol en appui", "")),
    ("us", "mid", "fast"): (
        ("REARWING.RWSetting", -1, "rend plus de poids à l'avant à haute vitesse", "os.mid.fast"),
        ("FRONTWING.FWSetting", 1, "ajoute de l'appui à l'avant", "os.mid.fast"),
        ("F.RideHeightSetting", -1, "charge davantage l'avant", ""),
        (S + "FrontAntiSwaySetting", -1, "donne plus de grip au train avant", "os.mid")),
    ("us", "exit", "slow"): (
        (S + "RearAntiSwaySetting", 1, "fait pivoter la voiture à la remise des gaz", "os.exit"),
        ("F.SlowReboundSetting", -1, "garde le poids sur l'avant quand tu accélères", ""),
        ("DRIVELINE.DiffPreloadSetting", -1, "évite que l'arrière pousse la voiture tout droit", "os.entry")),
    ("os", "entry", "slow"): (
        ("CONTROLS.RearBrakeSetting", -1, "calme l'arrière au freinage", "us.entry"),
        ("DRIVELINE.DiffPreloadSetting", 1, "stabilise la voiture quand tu lâches les gaz", "us.entry"),
        ("R.SlowReboundSetting", -1, "garde les roues arrière au sol quand le poids passe devant", ""),
        (S + "RearAntiSwaySetting", -1, "donne plus de grip à l'arrière", "us.mid")),
    ("os", "entry", "fast"): (
        ("REARWING.RWSetting", 1, "plaque l'arrière au sol à haute vitesse", "us.mid.fast"),
        ("CONTROLS.RearBrakeSetting", -1, "calme l'arrière au freinage", "us.entry"),
        ("R.RideHeightSetting", -1, "rend l'arrière plus stable", "")),
    ("os", "mid", "slow"): (
        (S + "RearAntiSwaySetting", -1, "donne plus de grip à l'arrière", "us.mid"),
        ("R.SpringSetting", -1, "laisse l'arrière s'asseoir et accrocher", ""),
        (S + "FrontAntiSwaySetting", 1, "calme la rotation de la voiture", "us.mid")),
    ("os", "mid", "fast"): (
        ("REARWING.RWSetting", 1, "plaque l'arrière au sol à haute vitesse", "us.mid.fast"),
        (S + "RearAntiSwaySetting", -1, "donne plus de grip à l'arrière", "us.mid"),
        ("R.RideHeightSetting", -1, "rend l'arrière plus stable", "")),
    ("os", "exit", "slow"): (
        (S + "RearAntiSwaySetting", -1, "donne plus de motricité", "us.mid"),
        (S + "RearToeInSetting", 1, "stabilise l'arrière à l'accélération", ""),
        ("CONTROLS.TractionControlMapSetting", 1, "rattrape plus tôt le patinage", ""),
        ("R.SpringSetting", -1, "laisse l'arrière s'asseoir et accrocher", "")),
    ("os", "exit", "fast"): (
        ("REARWING.RWSetting", 1, "plaque l'arrière au sol à haute vitesse", "us.mid.fast"),
        (S + "RearToeInSetting", 1, "stabilise l'arrière à l'accélération", ""),
        ("CONTROLS.TractionControlMapSetting", 1, "rattrape plus tôt le patinage", "")),
    ("lock", "F", ""): (
        ("CONTROLS.RearBrakeSetting", 1, "soulage les freins avant", "os.entry"),
        ("CONTROLS.AntilockBrakeSystemMapSetting", 1, "intervient plus tôt sur le blocage", ""),
        ("CONTROLS.BrakePressureSetting", -1, "rend la pédale moins brutale", "")),
    ("lock", "R", ""): (
        ("CONTROLS.RearBrakeSetting", -1, "soulage les freins arrière", "us.entry"),
        ("DRIVELINE.DiffPreloadSetting", 1, "lie mieux les deux roues arrière", "us.entry")),
    ("wspin", "R", ""): (
        ("CONTROLS.TractionControlMapSetting", 1, "rattrape plus tôt le patinage", ""),
        (S + "RearAntiSwaySetting", -1, "donne plus de motricité", "us.mid")),
}
DRIVER_CAUSE = {"us": {"speed"}, "os": {"gas", "down"}, "lock": {"press"}, "wspin": {"gas"}}
DRIVER_TIP = {("us", "entry"): "Entre un peu moins vite et garde un filet de frein jusqu'à la corde.",
              ("us", "mid"): "Attends que l'avant accroche avant de remettre du volant.",
              ("us", "exit"): "Redresse le volant avant de pousser l'accélérateur.",
              ("os", "entry"): "Relâche le frein plus progressivement et rétrograde un peu plus tard.",
              ("os", "mid"): "Évite de lever brusquement en plein appui.",
              ("os", "exit"): "Monte les gaz en une fois, quand le volant commence à se redresser."}


def find(vals: dict, key: str):
    """Clé réelle dans le fichier : « F.SpringSetting » désigne la roue avant gauche (et la droite avec)."""
    k = {"F.": "FL.", "R.": "RL."}.get(key[:2], key[:2]) + key[2:]
    return k if k in vals else None


def proposal(vals: dict, key: str, d: int, why: str, hist: dict, present: set, harm: str) -> dict | None:
    real = find(vals, key) if vals else None
    known = bool(vals)
    if known and (not real or not adjustable(vals, real) or (d < 0 and vals[real][0] <= 0 and "Camber" not in key and "Toe" not in key)):
        return None                                      # absent, bloqué, ou déjà au bout
    k = key.split(".", 1)[1]
    p = PARAM[k]
    now = vals[real] if known else None
    to = ""
    if now:
        m = re.fullmatch(r"P(\d+)( \(\w+\))?", now[1])
        if m and int(m.group(1)) + d >= 1:
            to = f"P{int(m.group(1)) + d}"
        elif re.fullmatch(r"\d{1,2}", now[1]) and int(now[1]) == now[0]:       # valeur affichée = numéro du cran
            to = str(now[0] + d)
    past = hist.get((key, d))
    back = hist.get((key, -d))
    score, memo = 0.0, ""
    if past == "worse" or back == "better":
        score, memo = 3.0, "Tu l'as déjà essayé dans ce sens : c'était plus lent."
    elif past == "better":
        score, memo = -1.0, "Ce changement t'a déjà fait gagner du temps : continue d'un cran."
    elif past == "same":
        score, memo = 0.6, "Déjà essayé : pas de différence nette la première fois."
    side = ""
    if harm and any(h.startswith(harm) for h in present):
        score += 1.5
        side = "Peut aggraver " + ("le sous-virage" if harm.startswith("us") else "la glisse de l'arrière") + " que tu as déjà ailleurs."
    return {"key": key, "name": label(key), "dir": d, "move": p[2] if d < 0 else p[3],
            "now": show(now) if now else "", "to": to, "why": why, "memo": memo, "side": side, "score": score}


def findings(g: dict, vals: dict, hist: dict, opt=None) -> list:
    """Symptômes répétés -> changement à essayer. g : statistiques des tours à expliquer."""
    sym = []
    for c, q in g["bal"].items():
        sp, ph = c.split(".")
        for kind, lim, unit in (("us", US_MAX, "%"), ("tail", TAIL_MAX, "°")):
            v = q[kind]
            if v is None or v <= lim or q["laps"] < 3 or q["n"] < 5 or q[kind + "_share"] < 0.55:
                continue
            sym.append({"k": "us" if kind == "us" else "os", "ph": ph, "sp": sp, "v": v, "lim": lim, "q": q,
                        "share": q[kind + "_share"], "fast": q[kind + "_fast"], "sev": v / lim})
    present = {f"{s['k']}.{s['ph']}" + (".fast" if s["sp"] == "fast" else "") for s in sym}
    # une seule fiche par symptôme et moment du virage : lents et moyens se règlent pareil
    merged = {}
    for s in sorted(sym, key=lambda s: -s["sev"]):
        k = (s["k"], s["ph"], "fast" if s["sp"] == "fast" else "slow")
        merged.setdefault(k, []).append(s)
    out = []
    for (kind, ph, sp), ss in merged.items():
        s = ss[0]
        where = " et ".join(dict.fromkeys(SPEED[x["sp"]].replace("virages ", "") for x in ss))
        head = f"{'Sous-virage' if kind == 'us' else 'L’arrière glisse'} {PHASE[ph]} des virages {where}"
        n, laps = sum(x["q"]["n"] for x in ss), max(x["q"]["laps"] for x in ss)
        proof = (f"{s['v']:.0f} % de volant en trop" if kind == "us" else f"{s['v']:.1f}° de trop") + f", sur {n} passages en {laps} tours."
        ev = [e for e in g["ev"].get(kind, []) if not e.get("minor")]
        cause = sum(1 for e in ev if e.get("cause") in DRIVER_CAUSE[kind]) / len(ev) if len(ev) >= 3 else 0
        # dans tes tours les plus rapides, le défaut disparaît : c'est une façon de conduire, pas la voiture
        driver = s["fast"] is not None and s["fast"] < s["lim"] * 0.75
        rules = RULES.get((kind, ph, sp)) or RULES.get((kind, ph, "slow"), ())
        out.append(_card(head.replace("’", "'"), proof, s["sev"] * (0.5 + s["share"]), rules, vals, hist, present, laps,
                         driver, cause, DRIVER_TIP.get((kind, ph), "")))
    for kind, name in (("lock", "Blocages"), ("wspin", "Patinage")):
        ev = [e for e in g["ev"].get(kind, []) if not e.get("minor")]
        if g["laps"] < 3 or len(ev) / g["laps"] < 0.5:
            continue
        fr = sum(1 for e in ev if any(w < 2 for w in e.get("wheels") or [])) / len(ev) if kind == "lock" else 0
        ax = "F" if fr > 0.6 else "R"
        out.append(_card(f"{name} {'avant' if ax == 'F' else 'arrière'}", f"{len(ev)} en {g['laps']} tours.", 1 + len(ev) / g["laps"],
                         RULES[(kind, ax, "")], vals, hist, present, g["laps"], False,
                         sum(1 for e in ev if e.get("cause") in DRIVER_CAUSE[kind]) / len(ev),
                         "Relâche la pression à mesure que la vitesse baisse." if kind == "lock" else "Monte les gaz plus progressivement."))
    out += tyre_findings(g, vals, hist, opt)
    out.sort(key=lambda f: (f["kind"] == "driver", -f["w"]))
    return out


def _card(head, proof, w, rules, vals, hist, present, laps, driver, cause, tip) -> dict:
    pr = [p for p in (proposal(vals, k, d, why, hist, present, harm) for k, d, why, harm in rules) if p]
    order = sorted(range(len(pr)), key=lambda i: (pr[i]["score"] + i * 0.5, i))
    pr = [pr[i] for i in order]
    return {"what": head, "proof": _fr(proof), "w": round(w, 2),
            "kind": "driver" if driver else "car", "tip": tip,
            "mixed": bool(not driver and cause >= 0.5), "sure": "solide" if laps >= 6 else "à confirmer", "try": [] if driver else pr[:3]}


def tyre_findings(g: dict, vals: dict, hist: dict, opt) -> list:
    rows = g["tyres"][-8:]
    if len(rows) < 3:
        return []
    out = []
    for ax, name, ids, duct in (("F", "avant", (0, 1), "BODYAERO.BrakeDuctSetting"), ("R", "arrière", (2, 3), "BODYAERO.BrakeDuctRearSetting")):
        m = {k: _med([r[i][k] for r in rows for i in ids]) for k in ("in", "mid", "out")}
        if any(v is None for v in m.values()):
            continue
        edge, mean = (m["in"] + m["out"]) / 2, (m["in"] + m["mid"] + m["out"]) / 3
        o = opt[0 if ax == "F" else 1] if opt else None
        got = []
        if m["mid"] - edge > 5:
            got.append((f"Pneus {name} : le centre chauffe plus que les bords", f"{m['mid'] - edge:.0f} °C d'écart.", (f"{ax}.PressureSetting", -1, "pose mieux toute la bande de roulement", "")))
        elif edge - m["mid"] > 6:
            got.append((f"Pneus {name} : les bords chauffent plus que le centre", f"{edge - m['mid']:.0f} °C d'écart.", (f"{ax}.PressureSetting", 1, "pose mieux toute la bande de roulement", "")))
        if m["in"] - m["out"] > 16:
            got.append((f"Pneus {name} : l'intérieur chauffe trop", f"{m['in'] - m['out']:.0f} °C de plus que l'extérieur.", (f"{ax}.CamberSetting", -1, "répartit l'effort sur toute la largeur", "")))
        elif m["out"] - m["in"] > 4:
            got.append((f"Pneus {name} : l'extérieur chauffe trop", f"{m['out'] - m['in']:.0f} °C de plus que l'intérieur.", (f"{ax}.CamberSetting", 1, "répartit l'effort sur toute la largeur", "")))
        if o and mean < o - 14:
            got.append((f"Pneus {name} trop froids", f"{mean:.0f} °C en moyenne, optimum annoncé {o:.0f} °C.", (duct, 1, "garde la chaleur des freins dans les roues", "")))
        elif o and mean > o + 12:
            got.append((f"Pneus {name} trop chauds", f"{mean:.0f} °C en moyenne, optimum annoncé {o:.0f} °C.", (duct, -1, "évacue la chaleur", "")))
        for head, proof, rule in got:
            c = _card(head, proof, 0.8, (rule,), vals, hist, set(), len(rows), False, 0, "")
            peak = _med([r[i].get("bmax") or 0 for r in rows for i in ids])
            if c["try"] and rule[0] == duct and rule[1] > 0 and peak > 750:
                c["try"][0]["side"] = f"Surveille tes freins : ils montent déjà à {peak:.0f} °C en pointe."
            out.append(c)
    return out


def history(groups: list, infos: dict) -> tuple[list, dict]:
    """Chaque réglage face au précédent le plus proche ; et ce que chaque changement simple a donné."""
    rows, hist = [], {}
    known = [g for g in groups if g["fp"] and infos.get(g["fp"], {}).get("vals")]
    for i, g in enumerate(known[1:], 1):
        near = min(known[:i], key=lambda o: (len(diff(infos[o["fp"]]["vals"], infos[g["fp"]]["vals"])), -known.index(o)))
        ch = diff(infos[near["fp"]]["vals"], infos[g["fp"]]["vals"])
        if not ch:
            continue
        v = verdict(near, g)
        rows.append({"fp": g["fp"], "from": near["fp"], "changes": ch[:12], "more": max(0, len(ch) - 12), "v": v,
                     "feel": balance_shift(near, g), "at": g["first"]})
        if len(ch) == 1 and v["k"] in ("better", "worse", "same"):
            k = ch[0]["key"]
            hist[(k, 1 if physical(k, ch[0]) > 0 else -1)] = v["k"]
    return rows[::-1], hist


def physical(key: str, c: dict) -> float:
    """Sens réel du changement. Pour un angle négatif, « plus » veut dire plus négatif ; ailleurs, le sens des crans."""
    if "Camber" in key:
        n = [re.search(r"-?\d+(?:,\d+)?", c[k]) for k in ("from", "to")]
        if all(n):
            a, b = (float(x.group().replace(",", ".")) for x in n)
            return a - b
    if "Toe" in key:
        n = [re.search(r"-?\d+(?:,\d+)?", c[k]) for k in ("from", "to")]
        if all(n):
            a, b = (float(x.group().replace(",", ".")) for x in n)
            return b - a
    if "RearBrakeSetting" in key:                        # « 49.9 / 50.1 » : avant / arrière
        n = [re.search(r"\d+(?:,\d+)?", c[k]) for k in ("from", "to")]
        if all(n):
            a, b = (float(x.group().replace(",", ".")) for x in n)
            return a - b
    return c["d"]


def study(laps: list, infos: dict, cur: str | None, opt=None) -> dict:
    """Tout ce que la page et l'ingé ont besoin de savoir. `laps` : du plus ancien au plus récent."""
    groups = group_laps(laps)
    tag(infos, [g["fp"] for g in groups])
    rows, hist = history(groups, infos)
    g = next((x for x in groups if x["fp"] == (cur or "")), None)
    scope = "ce réglage"
    if g is None or g["laps"] < 3:
        pool = [q for q in laps if q["setup"]] or laps
        g, scope = (stats(cur or "", pool[-15:]), "tes derniers tours, tous réglages confondus") if pool else (None, "")
    info = infos.get(cur or "") or {}
    f = findings(g, info.get("vals") or {}, hist, opt) if g and g["laps"] >= 3 else []
    best = min((x for x in groups if x["pace"]), key=lambda x: x["pace"], default=None)
    return {"current": {"fp": cur, "title": title(info or None), "known": bool(info), "fixed": bool(info.get("fixed")),
                        "changes": info.get("changes") or [], "base": info.get("base") or "", "table": table(info.get("vals") or {})},
            "groups": [{k: x[k] for k in ("fp", "laps", "clean", "best", "pace", "sd", "road", "first", "last", "sids")} | {
                "title": title(infos.get(x["fp"])) if x["fp"] else "Réglage inconnu", "cur": x["fp"] == (cur or "")} for x in groups][::-1],
            "history": rows, "findings": f, "scope": scope, "laps": g["laps"] if g else 0,
            "best": best["fp"] if best else None}
