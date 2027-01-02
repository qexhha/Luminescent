# -*- coding: utf-8 -*-
"""RaceTrace, partie 5 : une phrase après chaque tour (facultatif, coupé par défaut).

La voix est celle de Windows (System.Speech) : rien à installer, rien n'est envoyé sur Internet."""
from __future__ import annotations

import base64
import re
import subprocess
import sys

SHORT = {
    "early": "tu freines trop tôt", "late": "tu freines trop tard", "soft": "tu n'appuies pas assez sur le frein",
    "slowatt": "ton coup de frein est trop mou", "double": "tu freines en deux fois", "coast": "trop de roue libre",
    "trail": "tu lâches le frein trop tôt", "slowmin": "tu passes trop lentement", "fastmin": "tu entres trop vite",
    "lategas": "tu reprends les gaz trop tard", "latefull": "tu es à fond trop tard", "hesit": "tu hésites sur les gaz",
    "apex": "tu rates la corde", "earlyapex": "ta corde est trop tôt", "lateapex": "ta corde est trop tard",
    "narrow": "tu entres trop à l'intérieur", "unused": "élargis plus en sortie", "push": "la voiture sous-vire",
    "slide": "l'arrière glisse trop", "slowexit": "sortie trop lente", "straight": "perdu en ligne droite",
    "notfull": "tu n'es pas à fond en ligne droite", "spin": "tête-à-queue", "loss": "perte de contrôle",
    "off": "sortie de piste", "hit": "contact", "os": "l'arrière glisse", "us": "la voiture sous-vire",
    "lock": "roue bloquée", "wspin": "les roues patinent",
}


def spoken_time(t: float) -> str:
    """1:51.495 -> « 1 minute 51 virgule 5 »."""
    t = round(t, 1)
    m, s = int(t // 60), t - 60 * int(t // 60)
    sec = f"{s:.1f}".replace(".", " virgule ")
    return f"{m} minute{'s' if m > 1 else ''} {sec}" if m else f"{sec} secondes"


def spoken_gap(d: float) -> str:
    a = abs(d)
    if a < 0.05:
        return "comme ton record"
    sec, tenths = divmod(int(round(a * 10)), 10)
    what = (f"{tenths} dixième{'s' if tenths > 1 else ''}" if not sec
            else f"{sec} seconde{'s' if sec > 1 else ''}" + (f" {tenths}" if tenths else ""))
    return f"{what} de {'plus' if d > 0 else 'moins'} que ton record"


def place(label: str) -> str:
    m = re.fullmatch(r"[VT](\d+)", label or "")
    return f"virage {m.group(1)}" if m else label


def phrase(report: dict, n: int) -> str:
    """La phrase du tour n, à partir du rapport de la séance. Vide s'il n'y a rien d'utile à dire."""
    row = next((x for x in report.get("laps", []) if x["n"] == n), None)
    if not row or not row.get("ok") or not row.get("time"):
        return ""
    out = [spoken_time(row["time"])]
    pb = report.get("pb") or {}
    if pb.get("time"):
        if pb.get("sid") == report.get("id") and pb.get("n") == n:
            out.append("nouveau record")
        else:
            out.append(spoken_gap(row["time"] - pb["time"]))
    if not row.get("valid"):
        out.append("tour invalidé")
    top = (row.get("top") or [None])[0]
    if top and top["loss"] >= 0.08:
        why = SHORT.get(top.get("code") or "", "")
        out.append(f"le plus perdu : {place(top['label'])}" + (f", {why}" if why else ""))
    return ". ".join(out) + "."


def script(text: str) -> str:
    safe = text.replace("'", "''")
    return ("Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "try{$s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::NotSet,"
            "[System.Speech.Synthesis.VoiceAge]::NotSet,0,[Globalization.CultureInfo]'fr-FR')}catch{};"
            f"$s.Rate=1;$s.Speak('{safe}')")


def say(text: str, popen=subprocess.Popen) -> bool:
    if not text or (sys.platform != "win32" and popen is subprocess.Popen):
        return False
    enc = base64.b64encode(script(text).encode("utf-16-le")).decode("ascii")
    popen(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], creationflags=0x08000000
          if sys.platform == "win32" else 0, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True
