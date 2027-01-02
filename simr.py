# -*- coding: utf-8 -*-
"""
SpaceRace : logique de l'onglet simracing de Luminescent (sans Qt, donc testable).

- catalogue des logiciels lancés avec la session (Virtual Desktop, VNM SimCenter, GoFast,
  OpenKneeboard, VoiceRace, Voicemeeter, OBS, SimHub, tes propres entrées) ;
- recherche de leur emplacement (réglage, dossiers connus, raccourcis du menu Démarrer) ;
- lancement réduit (ShellExecute), lancement de Le Mans Ultimate par Steam ;
- état : processus en cours, runtime OpenXR actif, VoiceRace (la dictée vocale) ;
- plan de lancement ordonné avec les temporisations.

Rien ici ne lit ni n'écrit dans Le Mans Ultimate : on démarre des programmes comme
un double-clic le ferait, et on lit des états (liste des processus, registre OpenXR).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from urllib.parse import quote

IS_WIN = sys.platform == "win32"
NO_WINDOW = 0x08000000 if IS_WIN else 0
DETACHED = 0x00000008 if IS_WIN else 0

LMU_APPID = 2399420
SW_SHOWNORMAL, SW_SHOWMINNOACTIVE = 1, 7


# --------------------------------------------------------------------------
# Catalogue
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Entry:
    key: str
    name: str
    note: str = ""                        # une phrase d'aide sous le nom
    kind: str = "app"                     # app | steam | voicerace
    hints: tuple = ()                     # mots cherchés dans les raccourcis du menu Démarrer
    paths: tuple = ()                     # emplacements habituels (variables d'environnement permises)
    exes: tuple = ()                      # noms de processus connus (minuscules)
    on: bool = True                       # coché par défaut
    delay: float = 0.0                    # attente après son lancement avant le suivant (s)
    minimized: bool = True


CATALOG: tuple = (
    Entry("vd", "Virtual Desktop Streamer",
          "Lien sans fil vers le Quest : à lancer avant le jeu.",
          hints=("virtual desktop streamer",),
          paths=(r"%ProgramFiles%\Virtual Desktop Streamer\VirtualDesktop.Streamer.exe",),
          exes=("virtualdesktop.streamer.exe",), delay=1.0),
    Entry("simcenter", "VNM SimCenter",
          "Ouvert en arrière-plan : sans lui, le retour de force est parfois absent.",
          hints=("simcenter", "vnm center", "vnm"), exes=("simcenter.exe",), delay=2.0),
    Entry("gofast", "GoFast",
          "Overlays dans le casque et à l'écran.",
          hints=("gofast", "go fast"), exes=("gofast.exe",), delay=1.5),
    Entry("openkneeboard", "OpenKneeboard",
          "Tablette dans le casque (facultatif si GoFast te suffit).",
          hints=("openkneeboard",),
          paths=(r"%ProgramFiles%\OpenKneeboard\OpenKneeboardApp.exe",),
          exes=("openkneeboardapp.exe",), on=False, delay=1.0),
    Entry("voicerace", "VoiceRace",
          "Dictée vocale FR/EN vers un texte anglais pour le chat.",
          kind="voicerace", delay=0.5),
    Entry("voicemeeter", "Voicemeeter",
          "Routage audio (micro, casque, sorties).",
          hints=("voicemeeter",),
          paths=(r"%ProgramFiles(x86)%\VB\Voicemeeter\voicemeeter8x64.exe",
                 r"%ProgramFiles(x86)%\VB\Voicemeeter\voicemeeterpro_x64.exe",
                 r"%ProgramFiles(x86)%\VB\Voicemeeter\voicemeeter_x64.exe"),
          exes=("voicemeeter8x64.exe", "voicemeeterpro_x64.exe", "voicemeeter_x64.exe",
                "voicemeeter8.exe", "voicemeeterpro.exe", "voicemeeter.exe"), on=False),
    Entry("obs", "OBS Studio", "Enregistrement ou diffusion de la course.",
          hints=("obs studio",), paths=(r"%ProgramFiles%\obs-studio\bin\64bit\obs64.exe",),
          exes=("obs64.exe",), on=False),
    Entry("simhub", "SimHub", "Tableaux de bord et télémétrie.",
          hints=("simhub",), paths=(r"%ProgramFiles(x86)%\SimHub\SimHubWPF.exe",),
          exes=("simhubwpf.exe",), on=False),
    Entry("lmu", "Le Mans Ultimate",
          "Lancé par Steam, en dernier, quand tout le reste tourne.",
          kind="steam", exes=("le mans ultimate.exe", "lemansultimate.exe"), minimized=False),
)
BY_KEY = {e.key: e for e in CATALOG}
LMU_EXES = BY_KEY["lmu"].exes


def default_config() -> dict:
    return {
        "steps": {e.key: {"enabled": e.on, "path": "", "args": "", "delay": e.delay,
                          "minimized": e.minimized} for e in CATALOG},
        "custom": [],                      # [{"key","name","path","args","delay","minimized","enabled"}]
        "lmu_args": "",                    # options de lancement transmises à Steam (facultatif)
        "order": [],                       # ordre personnalisé des clés (vide = ordre du catalogue)
    }


def normalize_config(raw) -> dict:
    """Complète et nettoie la config enregistrée (clés inconnues ignorées, types forcés)."""
    cfg = default_config()
    raw = raw if isinstance(raw, dict) else {}
    steps = raw.get("steps") if isinstance(raw.get("steps"), dict) else {}
    for key, base in cfg["steps"].items():
        s = steps.get(key)
        if not isinstance(s, dict):
            continue
        if isinstance(s.get("enabled"), bool):
            base["enabled"] = s["enabled"]
        for f in ("path", "args"):
            if isinstance(s.get(f), str):
                base[f] = s[f].strip()
        if isinstance(s.get("delay"), (int, float)) and not isinstance(s.get("delay"), bool):
            base["delay"] = max(0.0, min(120.0, float(s["delay"])))
        if isinstance(s.get("minimized"), bool):
            base["minimized"] = s["minimized"]
    custom = []
    seen = set(BY_KEY)
    for c in raw.get("custom") or []:
        if not isinstance(c, dict) or not isinstance(c.get("path"), str) or not c["path"].strip():
            continue
        key = str(c.get("key") or "")
        if not re.fullmatch(r"c[0-9]{1,4}", key) or key in seen:
            key = next_custom_key(seen)
        seen.add(key)
        name = str(c.get("name") or "").strip() or PureWindowsPath(c["path"]).stem
        delay = c.get("delay")
        custom.append({
            "key": key, "name": name[:40], "path": c["path"].strip(),
            "args": str(c.get("args") or "").strip(),
            "delay": max(0.0, min(120.0, float(delay))) if isinstance(delay, (int, float))
            and not isinstance(delay, bool) else 0.0,
            "minimized": bool(c.get("minimized", True)),
            "enabled": bool(c.get("enabled", True)),
        })
    cfg["custom"] = custom
    if isinstance(raw.get("lmu_args"), str):
        cfg["lmu_args"] = raw["lmu_args"].strip()
    valid = set(cfg["steps"]) | {c["key"] for c in custom}
    order = [k for k in (raw.get("order") or []) if isinstance(k, str) and k in valid]
    cfg["order"] = list(dict.fromkeys(order))
    return cfg


def next_custom_key(taken) -> str:
    n = 1
    while f"c{n}" in taken:
        n += 1
    return f"c{n}"


def ordered_keys(cfg: dict) -> list[str]:
    """Ordre de lancement : l'ordre choisi, puis le reste dans l'ordre du catalogue,
    Le Mans Ultimate toujours en dernier."""
    base = [e.key for e in CATALOG if e.key != "lmu"] + [c["key"] for c in cfg["custom"]]
    chosen = [k for k in cfg.get("order", []) if k in base]
    rest = [k for k in base if k not in chosen]
    return chosen + rest + ["lmu"]


# --------------------------------------------------------------------------
# Emplacements
# --------------------------------------------------------------------------

def start_menu_dirs() -> list[Path]:
    out = []
    for var in ("ProgramData", "APPDATA"):
        base = os.environ.get(var)
        if base:
            out.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return out


_BAD_LNK = re.compile(r"(uninstall|d[ée]sinstall|readme|documentation|website|site web|manual|"
                      r"manuel|license|licence|release notes|support|help|aide)", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def find_start_menu_shortcut(hints, dirs=None, max_depth: int = 3):
    """Le raccourci du menu Démarrer qui correspond le mieux aux mots donnés (ou None)."""
    best, best_score = None, None
    for base in (dirs if dirs is not None else start_menu_dirs()):
        base = Path(base)
        if not base.is_dir():
            continue
        root_depth = len(base.parts)
        try:
            for dp, dn, fn in os.walk(base):
                if len(Path(dp).parts) - root_depth >= max_depth:
                    dn[:] = []
                for f in fn:
                    if not f.lower().endswith(".lnk") or _BAD_LNK.search(f):
                        continue
                    stem = _norm(f[:-4])
                    for rank, h in enumerate(hints):
                        nh = _norm(h)
                        if nh and nh in stem:
                            score = (rank, len(stem))          # mot le plus précis, nom le plus court
                            if best_score is None or score < best_score:
                                best, best_score = Path(dp) / f, score
                            break
        except OSError:
            continue
    return best


def known_path(entry: Entry):
    for p in entry.paths:
        q = Path(os.path.expandvars(p))
        if q.is_file():
            return q
    return None


def locate(entry: Entry, configured: str = "", dirs=None):
    """(chemin, origine) de l'appli : réglage, emplacement connu ou raccourci Démarrer."""
    if configured:
        p = Path(os.path.expandvars(configured))
        return (p, "réglage") if p.exists() else (None, "réglage introuvable")
    p = known_path(entry)
    if p:
        return p, "auto"
    if entry.hints:
        lnk = find_start_menu_shortcut(entry.hints, dirs)
        if lnk:
            return lnk, "menu Démarrer"
    return None, "introuvable"


def resolve_lnk(path: Path, timeout: float = 8.0) -> str:
    """Cible d'un raccourci .lnk (PowerShell, WScript.Shell) ; vide si impossible."""
    if not IS_WIN:
        return ""
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
          "[Console]::OutputEncoding=[Text.Encoding]::UTF8;Write-Output $s.TargetPath"
          % str(path).replace("'", "''"))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           timeout=timeout, creationflags=NO_WINDOW)
        return r.stdout.decode("utf-8", "replace").strip()
    except Exception:
        return ""


def exe_name_of(path: Path, resolver=resolve_lnk) -> str:
    """Nom de processus (minuscules) que lancera ce chemin."""
    if path.suffix.lower() == ".lnk":
        target = resolver(path)
        return PureWindowsPath(target).name.lower() if target else ""
    return path.name.lower()


# --------------------------------------------------------------------------
# Processus
# --------------------------------------------------------------------------

def running_exes() -> set[str]:
    """Noms (minuscules) des processus en cours."""
    if IS_WIN:
        return _toolhelp_names()
    names = set()
    try:
        for p in Path("/proc").iterdir():
            if p.name.isdigit():
                try:
                    names.add((p / "comm").read_text().strip().lower())
                except OSError:
                    pass
    except OSError:
        pass
    return names


def _toolhelp_names() -> set[str]:
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    invalid = ctypes.c_void_p(-1).value
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)           # TH32CS_SNAPPROCESS
    if not snap or snap == invalid:
        return set()
    names = set()
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            names.add(pe.szExeFile.lower())
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k32.CloseHandle(snap)
    return names


# --------------------------------------------------------------------------
# Lancement
# --------------------------------------------------------------------------

def shell_execute(target: str, args: str = "", workdir: str = "", minimized: bool = False) -> bool:
    """Ouvre un fichier, un raccourci ou une adresse comme un double-clic (ShellExecuteW)."""
    if not IS_WIN:
        raise OSError("le lancement des logiciels ne marche que sous Windows")
    import ctypes
    from ctypes import wintypes
    fn = ctypes.windll.shell32.ShellExecuteW
    fn.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                   wintypes.LPCWSTR, ctypes.c_int]
    fn.restype = ctypes.c_void_p
    show = SW_SHOWMINNOACTIVE if minimized else SW_SHOWNORMAL
    r = fn(None, "open", target, args or None, workdir or None, show)
    return bool(r) and r > 32


def steam_url(appid: int = LMU_APPID, args: str = "") -> str:
    """Adresse Steam du jeu. Sans option : celles que Steam connaît déjà (clic droit >
    Propriétés > Options de lancement) ; avec des options, elles sont transmises à Steam."""
    args = (args or "").strip()
    if not args:
        return f"steam://rungameid/{int(appid)}"
    return f"steam://run/{int(appid)}//{quote(args, safe='')}/"


def launch_app(path: Path, args: str = "", minimized: bool = True, launcher=shell_execute) -> bool:
    workdir = str(path.parent) if path.suffix.lower() != ".lnk" else ""
    return launcher(str(path), args, workdir, minimized)


def launch_lmu(args: str = "", launcher=shell_execute) -> bool:
    return launcher(steam_url(LMU_APPID, args), "", "", False)


# --------------------------------------------------------------------------
# OpenXR
# --------------------------------------------------------------------------

def openxr_runtime(reader=None) -> tuple[str, str]:
    """(nom lisible, chemin du manifeste) du runtime OpenXR actif ; ("", "") si inconnu.
    Lecture seule du registre : on ne change jamais de runtime ici."""
    path = ""
    try:
        if reader is not None:
            path = reader() or ""
        elif IS_WIN:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Khronos\OpenXR\1") as k:
                path = winreg.QueryValueEx(k, "ActiveRuntime")[0]
    except OSError:
        return "", ""
    if not path:
        return "", ""
    low = path.lower()
    for words, name in ((("virtualdesktop", "virtual desktop", "vdxr"), "Virtual Desktop (VDXR)"),
                        (("oculus", "meta"), "Meta Quest Link (Oculus)"),
                        (("steamvr",), "SteamVR"), (("mixedreality", "wmr"), "Windows Mixed Reality"),
                        (("varjo",), "Varjo"), (("pimax",), "Pimax"), (("pico",), "PICO")):
        if any(w in low for w in words):
            return name, path
    w = PureWindowsPath(path)
    return w.parent.name or w.name, path


# --------------------------------------------------------------------------
# VoiceRace (la dictée vocale, installée à part)
# --------------------------------------------------------------------------

def voicerace_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "LMUDictee"          # dossier créé par l'installeur, conservé tel quel


def voicerace_python(root: Path | None = None) -> Path | None:
    root = root or voicerace_dir()
    for name in ("pythonw.exe", "python.exe"):
        p = root / "venv" / "Scripts" / name
        if p.is_file():
            return p
    return None


def voicerace_installed(root: Path | None = None) -> bool:
    root = root or voicerace_dir()
    return (root / "dictee.py").is_file() and voicerace_python(root) is not None


def voicerace_config(root: Path | None = None) -> dict:
    root = root or voicerace_dir()
    try:
        data = json.loads((root / "config.json").read_text("utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def ptt_summary(cfg: dict) -> str:
    joy = cfg.get("ptt_joystick")
    if isinstance(joy, dict) and "button" in joy:
        return f"bouton {joy['button']} · {joy.get('name') or 'volant'}"
    if isinstance(joy, int) and not isinstance(joy, bool):
        return f"bouton {joy}"
    return str(cfg.get("ptt_key") or "ctrl+shift+d")


def voicerace_port(cfg: dict) -> int:
    try:
        p = int(cfg.get("port", 8765))
        return p if 1 <= p <= 65535 else 8765
    except (TypeError, ValueError):
        return 8765


def voicerace_state(port: int = 8765, timeout: float = 0.5, opener=urllib.request.urlopen):
    """Contenu de /state si VoiceRace répond, sinon None."""
    try:
        with opener(f"http://127.0.0.1:{int(port)}/state", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def voicerace_start(root: Path | None = None, popen=subprocess.Popen) -> bool:
    root = root or voicerace_dir()
    py = voicerace_python(root)
    if py is None or not (root / "dictee.py").is_file():
        return False
    voicerace_update(root)
    kw = {"cwd": str(root), "close_fds": True, "stdin": subprocess.DEVNULL,
          "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WIN:
        kw["creationflags"] = NO_WINDOW | DETACHED
    popen([str(py), str(root / "dictee.py")], **kw)
    return True


VR_SCRIPT = Path(__file__).resolve().parent / "assets" / "voicerace" / "Installer-Dictee-LMU.ps1"


def _version(text: str) -> tuple:
    m = re.search(r"""^\$?VERSION\s*=\s*['"](\d+(?:\.\d+)+)['"]""", text, re.M | re.I)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def voicerace_version(root: Path | None = None) -> tuple:
    try:
        return _version((root or voicerace_dir()).joinpath("dictee.py").read_text("utf-8", "replace"))
    except OSError:
        return ()


def voicerace_bundled(script: Path | None = None) -> tuple:
    """(version, programme) contenus dans l'installeur livré avec Orbit ; ((), b"") si illisible."""
    import base64
    try:
        t = (script or VR_SCRIPT).read_text("utf-8-sig")
        m = re.search(r"\$b64 = @\((.*?)\) -join ''", t, re.S)
        code = base64.b64decode("".join(re.findall(r"'([A-Za-z0-9+/=]*)'", m.group(1))), validate=True)
        v = _version(t)
        compile(code, "dictee.py", "exec")
        return (v, code) if v and v == _version(code.decode("utf-8")) else ((), b"")
    except Exception:
        return (), b""


def voicerace_update(root: Path | None = None, script: Path | None = None) -> bool:
    """Met à jour le programme de VoiceRace s'il est plus ancien que celui livré avec Orbit. Un seul fichier est
    remplacé (l'ancien reste en dictee.py.bak) ; réglages, modèle et bibliothèques ne bougent pas."""
    root = root or voicerace_dir()
    have = voicerace_version(root)
    if not have or not voicerace_installed(root):
        return False
    new, code = voicerace_bundled(script)
    if not new or new <= have:
        return False
    f, tmp = root / "dictee.py", root / "dictee.py.new"
    try:
        tmp.write_bytes(code)
        (root / "dictee.py.bak").write_bytes(f.read_bytes())
        os.replace(tmp, f)
        return True
    except OSError:
        return False


def voicerace_outdated(state: dict | None, root: Path | None = None) -> bool:
    """VoiceRace tourne encore avec l'ancien programme (avant la 1.3.0, il ne donnait pas sa version)."""
    if state is None:
        return False
    run = tuple(int(x) for x in re.findall(r"\d+", str(state.get("version") or "")))
    have = voicerace_version(root)
    return bool(have) and have >= (1, 3, 0) and run < have


def voicerace_stop(root: Path | None = None, runner=subprocess.run) -> bool:
    """Arrête uniquement les processus Python lancés sur le dictee.py de VoiceRace."""
    if not IS_WIN:
        return False
    root = root or voicerace_dir()
    script = str(root / "dictee.py").replace("'", "''")
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and "
          "$_.CommandLine.Contains('%s') -and $_.Name -match '^pythonw?\\.exe$' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" % script)
    try:
        r = runner(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                   timeout=15, creationflags=NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


def voicerace_tools(root: Path | None = None) -> Path | None:
    p = (root or voicerace_dir()) / "outils.cmd"
    return p if p.is_file() else None


# --------------------------------------------------------------------------
# Photographie de l'état (appelée hors du fil de l'interface)
# --------------------------------------------------------------------------

@dataclass
class StepInfo:
    key: str
    name: str
    note: str
    path: Path | None = None
    origin: str = ""
    exe: str = ""
    running: bool = False
    found: bool = False


@dataclass
class Snapshot:
    steps: dict = field(default_factory=dict)       # clé -> StepInfo
    lmu_running: bool = False
    openxr: tuple = ("", "")
    voicerace: dict | None = None                   # /state de VoiceRace s'il répond
    voicerace_installed: bool = False
    at: float = 0.0


def entry_for(cfg: dict, key: str):
    """(Entry-like, réglages) pour une clé du catalogue ou une entrée perso."""
    if key in BY_KEY:
        return BY_KEY[key], cfg["steps"][key]
    for c in cfg["custom"]:
        if c["key"] == key:
            e = Entry(key, c["name"], c["path"], hints=(), exes=(), on=c["enabled"],
                      delay=c["delay"], minimized=c["minimized"])
            return e, {"enabled": c["enabled"], "path": c["path"], "args": c["args"],
                       "delay": c["delay"], "minimized": c["minimized"]}
    return None, None


LOCATE_TTL = 30.0          # s : on ne refouille pas le menu Démarrer toutes les 2 secondes


def _located(cache: dict, finder, entry, configured: str):
    box = cache.setdefault("__loc__", {})
    key = (entry.key, configured)
    hit = box.get(key)
    now = time.time()
    if hit is not None and now - hit[0] < LOCATE_TTL:
        return hit[1]
    res = finder(entry, configured)
    box[key] = (now, res)
    return res


def take_snapshot(cfg: dict, exe_cache: dict | None = None, lister=running_exes, finder=locate,
                  runtime=openxr_runtime, vstate=voicerace_state, resolver=resolve_lnk,
                  voice_root: Path | None = None) -> Snapshot:
    """État courant. `exe_cache` (chemin -> nom de processus) évite de relancer PowerShell."""
    exe_cache = exe_cache if exe_cache is not None else {}
    names = lister()
    snap = Snapshot(at=time.time())
    for key in ordered_keys(cfg):
        entry, st = entry_for(cfg, key)
        if entry is None:
            continue
        info = StepInfo(key, entry.name, entry.note)
        if entry.kind == "voicerace":
            info.found = voicerace_installed(voice_root)
            info.origin = "installé" if info.found else "non installé"
            info.running = False                     # complété plus bas, avec /state
        elif entry.kind == "steam":
            info.found, info.origin = True, "Steam"
            info.running = any(x in names for x in entry.exes)
            snap.lmu_running = info.running
        else:
            info.path, info.origin = _located(exe_cache, finder, entry, st["path"])
            info.found = info.path is not None
            exes = set(entry.exes)
            if info.path is not None:
                ck = str(info.path)
                if ck not in exe_cache:
                    exe_cache[ck] = exe_name_of(info.path, resolver)
                if exe_cache[ck]:
                    exes.add(exe_cache[ck])
                    info.exe = exe_cache[ck]
            info.running = bool(exes & names)
        snap.steps[key] = info
    snap.openxr = runtime()
    snap.voicerace_installed = voicerace_installed(voice_root)
    vc = voicerace_config(voice_root)
    snap.voicerace = vstate(voicerace_port(vc)) if snap.voicerace_installed else None
    if "voicerace" in snap.steps:
        snap.steps["voicerace"].running = snap.voicerace is not None
    return snap


# --------------------------------------------------------------------------
# Plan de lancement
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PlanItem:
    key: str
    name: str
    action: str            # "app" | "steam" | "voicerace"
    path: Path | None
    args: str
    minimized: bool
    wait_after: float


def build_plan(cfg: dict, snap: Snapshot, only: str | None = None) -> tuple[list, list]:
    """(à lancer, ignorés avec la raison). `only` = une seule étape, même décochée."""
    todo, skipped = [], []
    for key in ordered_keys(cfg):
        if only is not None and key != only:
            continue
        entry, st = entry_for(cfg, key)
        info = snap.steps.get(key)
        if entry is None or info is None:
            continue
        if only is None and not st["enabled"]:
            continue
        if info.running:
            skipped.append((entry.name, "déjà lancé"))
            continue
        if not info.found:
            skipped.append((entry.name, "introuvable"))
            continue
        if entry.kind == "steam":
            todo.append(PlanItem(key, entry.name, "steam", None, cfg["lmu_args"], False, 0.0))
        elif entry.kind == "voicerace":
            todo.append(PlanItem(key, entry.name, "voicerace", None, "", True, st["delay"]))
        else:
            todo.append(PlanItem(key, entry.name, "app", info.path, st["args"],
                                 st["minimized"], st["delay"]))
    return todo, skipped


def run_item(item: PlanItem, launcher=shell_execute, voice_start=voicerace_start) -> bool:
    if item.action == "steam":
        return launch_lmu(item.args, launcher)
    if item.action == "voicerace":
        return voice_start()
    return launch_app(item.path, item.args, item.minimized, launcher)
