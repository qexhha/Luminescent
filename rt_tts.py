# -*- coding: utf-8 -*-
"""RaceTrace, partie 8 : la voix naturelle, côté Orbit. Installe, lance et pilote voix_service.py ; écrit les
nombres et les sigles en toutes lettres, parce qu'un modèle de voix lit mal « 1:50,4 » ou « 153 m ».

Sans Qt. Si la voix naturelle manque ou tombe en panne, say() répond faux et Orbit reprend la voix de Windows."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
VOICES = [("estelle", "Estelle", "femme, la plus naturelle"), ("h1", "Homme 1", ""), ("h2", "Homme 2", ""), ("h3", "Homme 3", ""),
          ("h4", "Homme 4", ""), ("h5", "Homme 5", ""), ("windows", "Voix de Windows", "robotique")]
PACKS = {"estelle": ["pocket-tts==4.0.1", "sounddevice>=0.5"], "homme": ["supertonic==1.3.1", "sounddevice>=0.5"]}
HELLO = "Voilà, c'est ma nouvelle voix. Débrief, réglages, essence : demande-moi, je te réponds."
IDLE_S = 600                                     # jeu fermé et plus de question : la mémoire est rendue


def pack_of(voice: str) -> str:
    return "estelle" if voice == "estelle" else "homme"


# --- écrire comme on parle -------------------------------------------------------------------
_U = ("zéro un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit "
      "dix-neuf").split()
_D = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}
_FEM = r"(?:minutes?|secondes?|heures?|pénalités?|sorties?|pertes?|fautes?|glisses?|places?|séances?|voitures?)"


def number(n: int) -> str:
    """0 à 999 999 en toutes lettres."""
    if n < 20:
        return _U[n]
    if n < 70:
        d, u = divmod(n, 10)
        return _D[d] + ("" if not u else " et un" if u == 1 else "-" + _U[u])
    if n < 80:
        return "soixante" + (" et onze" if n == 71 else "-" + _U[n - 60])
    if n < 100:
        return "quatre-vingt" + ("s" if n == 80 else "-" + _U[n - 80])
    if n < 1000:
        c, r = divmod(n, 100)
        return ("cent" if c == 1 else _U[c] + " cent" + ("s" if not r else "")) + (" " + number(r) if r else "")
    m, r = divmod(n, 1000)
    return ("mille" if m == 1 else re.sub(r"(vingt|cent)s$", r"\1", number(m)) + " mille") + (" " + number(r) if r else "")


def ordinal(n: int) -> str:
    if n == 1:
        return "premier"
    w = re.sub(r"s$", "", number(n)) if n % 100 == 80 or (n % 100 == 0 and n < 1000) else number(n)
    w = re.sub(r"cinq$", "cinqu", re.sub(r"neuf$", "neuv", w))
    return re.sub(r"e$", "", w) + "ième"


def words(s: str) -> str:
    """Le texte déjà préparé pour l'oreille (rt_inge.spoken), sans plus aucun chiffre ni sigle."""
    for a, b in ((r"\s*\(TC\)", ""), (r"\bTC\b", "antipatinage"), (r"\bABS\b", "A B S"), (r"\bLMGT3\b|\bGT3\b", "GT 3"),
                 (r"\s*\(([^)]*)\)", r", \1,"), (r"\s*[:;]\s*", ", "), (r"\s*(?:→|->)\s*", " vers "), (r"\s+\+\s+", " plus "), (r"[«»\"]", ""),
                 (r"(\d)\s?(?:er|ère)\b", r"\1 ORD"), (r"(\d)\s?e\b", r"\1 ORD")):
        s = re.sub(a, b, s)
    s = re.sub(r"\b(\d{1,6}) ORD", lambda m: ordinal(int(m[1])), s)

    def dec(m):
        d = m[2]
        z = len(d) - len(d.lstrip("0"))
        return number(int(m[1])) + " virgule " + " ".join(["zéro"] * z + ([number(int(d))] if int(d) else []))
    s = re.sub(r"\b(\d{1,6}),(\d{1,3})\b", dec, s)
    s = re.sub(r"\b(\d{1,6})(?= " + _FEM + r"\b)", lambda m: re.sub(r"\bun$", "une", number(int(m[1]))), s)
    s = re.sub(r"\d{1,6}", lambda m: number(int(m[0])), s)
    s = re.sub(r"\s*,\s*(?=[,.!?])", "", s)
    return re.sub(r"\s{2,}", " ", re.sub(r"\s+([,.])", r"\1", s)).strip(" ,")


# --- le programme de voix --------------------------------------------------------------------
class NaturalVoice:
    """get() / put(nom) : la voix choisie, gardée dans les réglages d'Orbit ("" : pas encore choisie)."""

    def __init__(self, script: Path, get, put, root: Path | None = None, log=None, on_fail=None, alive=None,
                 popen=subprocess.Popen, run=subprocess.run):
        self.script, self.get, self.put = Path(script), get, put
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        self.root = Path(root) if root else Path(base) / "OrbitVoix"
        self.log = log or (lambda *a: None)
        self.on_fail = on_fail or (lambda text: None)
        self.alive = alive or (lambda: False)    # le jeu tourne-t-il ?
        self.popen, self.run = popen, run
        self.lock = threading.RLock()
        self.p = None
        self.voice = ""                          # celle du programme lancé
        self.ready = False
        self.job = ""                            # installation en cours : ce qu'on fait
        self.error = ""
        self.fresh = False                       # lancé avec le droit de télécharger
        self.n = 0
        self.wait = {}                           # phrases envoyées, pas encore commencées
        self.used = time.monotonic()
        self.timer = None

    # --- état ---
    @property
    def python(self) -> Path:
        return self.root / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    def packs(self) -> list:
        try:
            p = json.loads((self.root / "ok.json").read_text("utf-8"))["packs"]
            return [x for x in p if x in PACKS] if self.python.is_file() else []
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def chosen(self) -> str:
        v = self.get() or ""
        return v if any(v == x[0] for x in VOICES) else ""

    def active(self) -> bool:
        """La voix choisie est une voix naturelle installée."""
        v = self.chosen()
        return v not in ("", "windows") and pack_of(v) in self.packs()

    def state(self) -> dict:
        have = self.packs()
        return {"voices": [{"id": i, "name": n, "note": t, "have": i == "windows" or pack_of(i) in have} for i, n, t in VOICES],
                "voice": self.chosen() or "windows", "job": self.job, "error": self.error, "ready": self.ready, "on": self.p is not None}

    # --- installation ---
    def install(self, voice: str = "estelle"):
        """Une seule fois par moteur : environnement à part, bibliothèques, modèle, puis une phrase pour l'entendre."""
        if voice == "windows" or not any(voice == x[0] for x in VOICES):
            raise ValueError("Voix inconnue.")
        with self.lock:
            if self.job:
                raise ValueError("Une installation est déjà en cours.")
            self.job, self.error = "Préparation…", ""
        threading.Thread(target=self._install, args=(voice,), name="voix-installation", daemon=True).start()

    def _install(self, voice: str):
        try:
            if not (3, 10) <= sys.version_info[:2] < (3, 15):
                raise RuntimeError("Il faut Python 3.10 à 3.14 (ici %d.%d)." % sys.version_info[:2])
            self.root.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.root).free < 3_000_000_000:
                raise RuntimeError("Il faut au moins 3 Go libres sur le disque de Windows.")
            if not self.python.is_file():
                exe = Path(sys.executable)
                if exe.name.lower() == "pythonw.exe":
                    exe = exe.with_name("python.exe")
                self._step([str(exe), "-m", "venv", str(self.root / "venv")], 300)
            self.job = "Téléchargement du moteur de voix (le plus long, quelques minutes)…"
            self._step([str(self.python), "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
                        *PACKS[pack_of(voice)]], 2400)
            self.job = "Téléchargement de la voix…"
            self.quit()
            if not self._start(voice, fresh=True) or not self._wait_ready(1800):
                raise RuntimeError(self.error or "La voix ne démarre pas.")
            packs = sorted({*self.packs(), pack_of(voice)})
            (self.root / "ok.json").write_text(json.dumps({"packs": packs}), "utf-8")
            self.put(voice)
            self.job = ""
            self.say(HELLO, True)
        except Exception as exc:
            self.log("Voix naturelle, installation : %s", exc)
            self.quit()
            self.error, self.job = str(exc)[:300], ""

    def _step(self, cmd: list, timeout: int):
        r = self.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                     creationflags=NO_WINDOW)
        if r.returncode:
            tail = (r.stderr or r.stdout or "").strip()
            self.log("Voix naturelle, %s : %s", cmd[1:4], tail[-1500:])
            last = tail.splitlines()[-1] if tail else "erreur inconnue"
            raise RuntimeError("Téléchargement ou installation impossible : " + last[:200])

    def choose(self, voice: str):
        """Change de voix et la fait entendre ; installe son moteur s'il manque."""
        if not any(voice == x[0] for x in VOICES):
            raise ValueError("Voix inconnue.")
        self.error = ""
        if voice != "windows" and pack_of(voice) not in self.packs():
            return self.install(voice)
        self.put(voice)
        self.quit()
        if voice != "windows":
            self.say(HELLO, True)

    # --- vie du programme ---
    def _start(self, voice: str, fresh: bool = False) -> bool:
        with self.lock:
            if self.p is not None and self.p.poll() is None and self.voice == voice:
                return True
            env = dict(os.environ, HF_HOME=str(self.root / "modeles"), HF_HUB_DISABLE_TELEMETRY="1", PYTHONUTF8="1",
                       HF_HUB_DISABLE_SYMLINKS_WARNING="1", HF_HUB_DISABLE_PROGRESS_BARS="1")
            if not fresh:
                env["HF_HUB_OFFLINE"] = "1"      # tout est déjà là : aucune connexion, démarrage plus court
            try:
                err = open(self.root / "voix.log", "wb")
                self.p = p = self.popen([str(self.python), str(self.script), voice], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=err, env=env, cwd=str(self.root), creationflags=NO_WINDOW)
                err.close()
            except OSError as exc:
                self.p, self.error = None, f"La voix ne démarre pas : {exc}"
                return False
            self.voice, self.ready, self.fresh = voice, False, fresh
            threading.Thread(target=self._listen, args=(p,), name="voix", daemon=True).start()
            self._arm()
            return True

    def _wait_ready(self, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.p is not None:
            if self.ready:
                return True
            time.sleep(0.1)
        return self.ready

    def _listen(self, p):
        for line in iter(p.stdout.readline, b""):
            try:
                d = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            ev = d.get("ev")
            if ev == "ready":
                self.ready = True
                self.log("Voix naturelle prête (%s, %s s)", d.get("voice"), d.get("s"))
            elif ev == "error":
                self.error = str(d.get("text"))
            elif ev in ("start", "end", "fail"):
                text = self.wait.pop(d.get("id"), None)
                if ev == "fail":
                    self.log("Voix naturelle : %s", d.get("text"))
                    if text:
                        self.on_fail(text)
                elif ev == "end":
                    self.log("Voix naturelle : %s s dites, calcul %s fois la durée", d.get("s"), d.get("ratio"))
        with self.lock:
            if self.p is not p:
                return                            # arrêté exprès, ou déjà remplacé
            early = not self.ready and not self.fresh and not self.job
            self.p, self.ready = None, False
            lost, self.wait = [self.wait[k] for k in sorted(self.wait)][-1:], {}
        if early:                                 # un fichier manque peut-être : un seul nouvel essai, en ligne
            self.log("Voix naturelle, nouvel essai en ligne : %s", self.error)
            self.error = ""
            if self._start(self.voice, fresh=True):
                for text in lost:
                    self.say(text, True)
                return
        self.error = self.error or "La voix naturelle s'est arrêtée."
        self.log("Voix naturelle arrêtée : %s", self.error)
        for text in lost:
            self.on_fail(text)                    # la réponse est dite quand même, par la voix de Windows

    def _send(self, d: dict) -> bool:
        p = self.p
        try:
            p.stdin.write((json.dumps(d, ensure_ascii=False) + "\n").encode("utf-8"))
            p.stdin.flush()
            return True
        except (AttributeError, OSError, ValueError):
            return False

    def say(self, text: str, cut: bool) -> bool:
        """Dit text (rendu à on_fail en cas de panne). Faux : la voix naturelle n'est pas là."""
        if not self.active():
            return False
        self.used = time.monotonic()
        if not text:
            if self.p is not None:
                self._send({"cmd": "stop", "id": self.n + 1})
            return True
        with self.lock:
            if not self._start(self.chosen()):
                return False
            self.n += 1
            n = self.n
            if cut:
                self.wait.clear()
            self.wait[n] = text
        if self._send({"cmd": "say", "id": n, "text": words(text), "cut": cut}):
            return True
        self.wait.pop(n, None)
        return False

    def wake(self):
        """Le jeu s'ouvre : la voix se charge d'avance, pour que la première réponse n'attende pas."""
        if self.p is None and self.active() and not self.job:
            threading.Thread(target=self._start, args=(self.chosen(),), name="voix-reveil", daemon=True).start()

    def _arm(self):
        t, self.timer = self.timer, threading.Timer(60, self._rest)
        if t is not None:
            t.cancel()
        self.timer.daemon = True
        self.timer.start()

    def _rest(self):
        if self.p is None:
            return
        if not self.job and time.monotonic() - self.used > IDLE_S and not self.alive():
            self.quit()
        else:
            self._arm()

    def quit(self):
        with self.lock:
            p, self.p, self.ready, self.wait = self.p, None, False, {}
            t, self.timer = self.timer, None
        if t is not None:
            t.cancel()
        if p is None:
            return
        try:
            p.stdin.close()                       # il s'arrête tout seul quand la liaison se ferme
        except OSError:
            pass

        def end():
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        threading.Thread(target=end, daemon=True).start()
