#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Luminescent — panneau de contrôle de l'éclairage RGB du PC.

Parle au matériel à travers le serveur SDK d'OpenRGB (127.0.0.1:6742) :
GPU Aorus, prises ARGB de la carte mère, et tout ce qu'OpenRGB détecte.
"""
from __future__ import annotations

import colorsys
import json
import math
import os
import socket
import subprocess
import sys
import time
from dataclasses import replace as dc_replace
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
    QLabel, QLayout, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QProgressBar,
    QPushButton, QScrollArea, QSlider, QSpinBox, QStackedWidget, QVBoxLayout,
    QWidget,
)

try:
    from openrgb import OpenRGBClient
    from openrgb.utils import RGBColor
except ImportError:  # message clair au lieu d'un plantage
    OpenRGBClient = None
    RGBColor = None

try:  # énumérations attendues par certaines versions de openrgb-python
    from openrgb.utils import ModeColors, ModeDirections
except Exception:  # pragma: no cover
    ModeColors = None
    ModeDirections = None

try:
    from PIL import Image, ImageSequence
except ImportError:
    Image = None
    ImageSequence = None

# Protocole de l'écran LCD : module « aorus_lcd » de c-drew (MIT), épinglé sur
# la version testée par d'autres projets (commit 3aa594f). Luminescent n'invente
# aucun octet envoyé à l'écran : trames, en-têtes et pacing viennent de là.
try:
    from aorus_lcd import protocol as LP
    from aorus_lcd import render as LR
    LCD_PROTO_ERROR = ""
except Exception as _exc:  # module absent ou incompatible
    LP = LR = None
    LCD_PROTO_ERROR = str(_exc)

# Écran LCD Edge View de l'Aorus RTX 5090 : 320 × 170 pixels
LCD_W, LCD_H = 320, 170
# Rythme imposé par le firmware de l'écran (doc AorusLcd) :
# 0,5 s après BEGIN, 1,0 s après l'en-tête, ~10 ms par bloc de 256 octets.
LCD_FIXED_S, LCD_CHUNK_S, LCD_CHUNK = 1.5, 0.010, 256
AORUSLCD_CANDIDATES = [
    r"C:\Program Files\AorusLcd\AorusLcd.Gui.exe",
    r"C:\Program Files (x86)\AorusLcd\AorusLcd.Gui.exe",
    str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "AorusLcd" / "AorusLcd.Gui.exe"),
]


APP_NAME = "Luminescent"
APP_DIR = Path(__file__).resolve().parent
try:
    APP_VERSION = (APP_DIR / "VERSION").read_text("utf-8").strip() or "0.0.0"
except OSError:
    APP_VERSION = "0.0.0"
_APPDATA = Path(os.environ.get("APPDATA", str(Path.home())))
CONFIG_DIR = _APPDATA / "Luminescent"
CONFIG_FILE = CONFIG_DIR / "config.json"
_OLD_CONFIG = _APPDATA / "LumiereRGB" / "config.json"   # ancienne appli « Lumière »
LOG_FILE = CONFIG_DIR / "luminescent.log"


def _make_logger():
    import logging
    from logging.handlers import RotatingFileHandler
    log = logging.getLogger("luminescent")
    if not log.handlers:
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            h = RotatingFileHandler(LOG_FILE, maxBytes=256_000, backupCount=1,
                                    encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s"))
            log.addHandler(h)
            log.setLevel(logging.INFO)
        except Exception:
            pass
    return log


LOG = _make_logger()
DEFAULT_OPENRGB = r"C:\Program Files\OpenRGB\OpenRGB.exe"
SDK_HOST, SDK_PORT = "127.0.0.1", 6742

# Drapeaux de mode du protocole OpenRGB
F_SPEED = 1 << 0
F_DIR_LR = 1 << 1
F_DIR_UD = 1 << 2
F_DIR_HV = 1 << 3
F_BRIGHT = 1 << 4
F_PER_LED = 1 << 5
F_MODE_COLOR = 1 << 6
F_RANDOM = 1 << 7
F_MANUAL_SAVE = 1 << 8
F_AUTO_SAVE = 1 << 9

COLOR_PER_LED, COLOR_MODE_SPECIFIC, COLOR_RANDOM = 1, 2, 3

DIRECTIONS = {
    F_DIR_LR: [(0, "Vers la gauche"), (1, "Vers la droite")],
    F_DIR_UD: [(2, "Vers le haut"), (3, "Vers le bas")],
    F_DIR_HV: [(4, "Horizontal"), (5, "Vertical")],
}

TYPE_LABELS = {
    "MOTHERBOARD": "Carte mère", "DRAM": "Mémoire", "GPU": "Carte graphique",
    "COOLER": "Refroidissement", "LEDSTRIP": "Bande LED", "KEYBOARD": "Clavier",
    "MOUSE": "Souris", "MOUSEMAT": "Tapis", "HEADSET": "Casque",
    "HEADSET_STAND": "Support casque", "GAMEPAD": "Manette", "LIGHT": "Luminescent",
    "SPEAKER": "Enceinte", "VIRTUAL": "Virtuel", "STORAGE": "Stockage",
    "CASE": "Boîtier", "UNKNOWN": "Autre",
}

# (identifiant, libellé, nombre de couleurs réglables)
EFFECTS = [
    ("static", "Couleur fixe", 1),
    ("breathe", "Respiration", 1),
    ("rainbow", "Arc-en-ciel", 0),
    ("wave", "Vague arc-en-ciel", 0),
    ("fade", "Fondu entre couleurs", 4),
    ("comet", "Comète", 1),
    ("off", "Éteint", 0),
]

# Palette « Luminescent » : verre sombre et liserés irisés (turquoise, pervenche, lavande)
TEXT = "#ECE9F8"
MUTED = "#9A95B8"
TEAL = "#8FE3DA"
PERI = "#7F8BEA"
LAV = "#C3A6F0"
OK = "#7FE3B8"
ERR = "#F38BA0"
WARN = "#F2C17E"
DEEP = QColor(8, 6, 14, 190)          # fond des aperçus (bande LED, écran LCD)
GLASS_ALPHA_BLUR = 150                # opacité du fond quand le flou Windows est actif
GLASS_ALPHA_SOLID = 238               # sans flou (autre système, option désactivée)
# Anciens noms conservés pour le reste du code
GRAPHITE = TEXT
STEEL = MUTED
HAIRLINE = "#3A3550"
DEFAULT_ACCENT = PERI


# --------------------------------------------------------------------------
# Utilitaires
# --------------------------------------------------------------------------

def enum_or_int(enum_cls, value):
    if enum_cls is None:
        return value
    try:
        return enum_cls(value)
    except Exception:
        return value


def qcolor_to_rgb(c: QColor):
    return RGBColor(c.red(), c.green(), c.blue())


def rgb_to_qcolor(c) -> QColor:
    try:
        return QColor(c.red, c.green, c.blue)
    except Exception:
        return QColor("#ffffff")


def dot_icon(color: str, size: int = 12) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)


def type_name(dev) -> str:
    t = getattr(dev, "type", None)
    key = getattr(t, "name", str(t)).upper()
    return key


def short_name(name: str) -> str:
    """« Gigabyte AORUS GeForce RTX 5090 MASTER ICE » → « RTX 5090 MASTER ICE »."""
    out = name
    for word in ("Gigabyte ", "GIGABYTE ", "AORUS GeForce ", "GeForce ", "NVIDIA "):
        out = out.replace(word, "")
    return out.strip() or name


def is_gpu(dev) -> bool:
    return type_name(dev) == "GPU"


def mode_flags(mode) -> int:
    try:
        return int(getattr(mode, "flags", 0))
    except Exception:
        return 0


def pct_from_value(v, vmin, vmax) -> int:
    if vmax == vmin:
        return 100
    return int(round((v - vmin) * 100 / (vmax - vmin)))


def value_from_pct(p, vmin, vmax) -> int:
    # OpenRGB : *_min = le plus lent/sombre, *_max = le plus rapide/lumineux,
    # même quand les nombres sont inversés. Le pourcentage gère les deux cas.
    return int(round(vmin + (vmax - vmin) * p / 100))


def zone_key(dev, zone) -> str:
    return f"{dev.name}::{zone.name}"


# Appareils dont OpenRGB n'applique qu'une couleur pour l'ensemble des LEDs
# (testé le 29/11/2026 : seule la dernière zone compte, et elle colore toute la carte)
SINGLE_COLOR_HINTS = ("RTX 5090 MASTER",)


def single_color_device(dev) -> bool:
    name = dev.name.upper()
    return any(h in name for h in SINGLE_COLOR_HINTS)


def zone_is_resizable(dev, zone) -> bool:
    lo = getattr(zone, "leds_min", None)
    hi = getattr(zone, "leds_max", None)
    if lo is not None and hi is not None:
        return lo != hi
    name = zone.name.upper()
    return type_name(dev) == "MOTHERBOARD" and ("ARGB" in name or "D_LED" in name)


def zone_max(zone) -> int:
    hi = getattr(zone, "leds_max", None)
    return int(hi) if hi else 120


# --------------------------------------------------------------------------
# Effets animés (calculés par l'appli, envoyés en mode Direct)
# --------------------------------------------------------------------------

def effect_frame(effect, colors, speed, bright, count, t, start=0, total=None):
    """Couleurs (r, g, b) de `count` LEDs à l'instant t."""
    total = total or count or 1
    f = 0.03 + (speed / 100.0) * 0.6  # cycles par seconde
    k = max(0.0, min(1.0, bright / 100.0))
    base = colors[0] if colors else (255, 255, 255)
    out = []
    for i in range(count):
        g = start + i
        if effect == "static":
            r, gr, b = base
        elif effect == "breathe":
            v = (1 - math.cos(2 * math.pi * f * t)) / 2
            v = 0.06 + 0.94 * v
            r, gr, b = (c * v for c in base)
        elif effect == "rainbow":
            r, gr, b = (c * 255 for c in colorsys.hsv_to_rgb((f * t) % 1.0, 1, 1))
        elif effect == "wave":
            h = (f * t + g / total) % 1.0
            r, gr, b = (c * 255 for c in colorsys.hsv_to_rgb(h, 1, 1))
        elif effect == "fade":
            pal = colors or [base]
            pos = (f * t) % len(pal)
            idx = int(pos)
            x = pos - idx
            x = x * x * (3 - 2 * x)
            c1, c2 = pal[idx], pal[(idx + 1) % len(pal)]
            r, gr, b = (c1[j] + (c2[j] - c1[j]) * x for j in range(3))
        elif effect == "comet":
            head = (f * t * total) % total
            d = (head - g) % total
            tail = max(total * 0.3, 1)
            v = max(0.0, 1 - d / tail) ** 2
            r, gr, b = (c * v for c in base)
        else:
            r = gr = b = 0
        out.append((int(r * k), int(gr * k), int(b * k)))
    return out


# --------------------------------------------------------------------------
# Préparation des médias pour l'écran LCD
# --------------------------------------------------------------------------

LCD_DEFAULT_OPTS = {"fit": "fill", "vpos": 50, "scale": 100, "ox": 0, "oy": 0,
                    "bg": (0, 0, 0), "rotate": False, "max_frames": 40, "colors": 64,
                    "speed": 100}
LCD_SAFE_BYTES = 600_000   # cible de l'optimisation automatique


def lcd_fit(frame, fit: str, vpos: int = 50, scale: int = 100, ox: int = 0, oy: int = 0,
            bg=(0, 0, 0)):
    """Ramène une image à 320 × 170.
    « fill » recadre, « fit » ajoute des bandes, « place » laisse libre la taille
    (100 % = image entière) et la position (décalage en pixels depuis le centre)."""
    w, h = frame.size
    if fit == "fill":
        s = max(LCD_W / w, LCD_H / h)
        nw, nh = max(LCD_W, round(w * s)), max(LCD_H, round(h * s))
        im = frame.convert("RGB").resize((nw, nh), Image.LANCZOS)
        left = (nw - LCD_W) // 2
        top = round((nh - LCD_H) * vpos / 100)
        return im.crop((left, top, left + LCD_W, top + LCD_H))
    s = min(LCD_W / w, LCD_H / h) * (scale / 100 if fit == "place" else 1)
    nw, nh = max(1, round(w * s)), max(1, round(h * s))
    im = frame.convert("RGBA").resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (LCD_W, LCD_H), tuple(bg))
    x = (LCD_W - nw) // 2 + (int(ox) if fit == "place" else 0)
    y = (LCD_H - nh) // 2 + (int(oy) if fit == "place" else 0)
    canvas.paste(im, (x, y), im)
    return canvas


def lcd_load(path):
    """Décode une image ou un GIF une seule fois : (images RGBA, durées en ms)."""
    src = Image.open(path)
    frames, durations = [], []
    for fr in ImageSequence.Iterator(src):
        frames.append(fr.convert("RGBA"))
        d = fr.info.get("duration", src.info.get("duration", 100)) or 100
        durations.append(int(d))
    return frames, durations


def lcd_pick_indices(count: int, max_frames: int) -> list[int]:
    if count <= max_frames:
        return list(range(count))
    step = count / max_frames
    return [int(i * step) for i in range(max_frames)]


def lcd_process(frames, durations, opts=None, indices=None):
    """Applique cadrage, rotation, nombre d'images et palette aux images décodées."""
    o = dict(LCD_DEFAULT_OPTS, **(opts or {}))
    original = len(frames)
    idx = lcd_pick_indices(original, o["max_frames"]) if indices is None else indices
    merged = []
    for k, i in enumerate(idx):
        j = idx[k + 1] if k + 1 < len(idx) else original
        merged.append(sum(durations[i:j]) if indices is None else durations[i])
    merged = [max(20, int(d * 100 / max(o["speed"], 1))) for d in merged]
    quant = getattr(getattr(Image, "Quantize", None), "MEDIANCUT", 0)
    nodither = getattr(getattr(Image, "Dither", None), "NONE", 0)
    out = []
    for i in idx:
        f = lcd_fit(frames[i], o["fit"], o["vpos"], o["scale"], o["ox"], o["oy"], o["bg"])
        if o["rotate"]:
            f = f.rotate(180)
        if o["colors"] < 256:
            f = f.quantize(colors=o["colors"], method=quant, dither=nodither).convert("RGB")
        out.append(f)
    return out, merged, original


def lcd_prepare(path, fit="fill", vpos=50, rotate=False, max_frames=40,
                colors=64, speed=100):
    """Compatibilité : charge puis prépare un fichier en une fois."""
    frames, durations = lcd_load(path)
    return lcd_process(frames, durations, {"fit": fit, "vpos": vpos, "rotate": rotate,
                                           "max_frames": max_frames, "colors": colors,
                                           "speed": speed})


def lcd_payload_estimate(frames) -> int:
    n = len(frames)
    if n <= 1:
        return LCD_W * LCD_H * 2 + 12
    sample = frames[:: max(1, n // 8)][:8]
    avg = sum(rle_estimate(f) for f in sample) / len(sample)
    return int(2 + 10 * n + avg * n)


def lcd_optimize(frames, durations, opts, target=LCD_SAFE_BYTES):
    """Cherche le meilleur couple (images, couleurs) sous la taille cible, en ne
    traitant qu'un échantillon d'images pour chaque essai. Renvoie (n, couleurs)
    ou None si même le réglage le plus léger dépasse."""
    original = len(frames)
    base_n = min(opts.get("max_frames", 40), original)
    frame_steps = sorted({n for n in (base_n, 40, 32, 24, 20, 16, 12, 10, 8)
                          if 2 <= n <= base_n}, reverse=True)
    color_steps = [c for c in (256, 128, 64, 48, 32, 24, 16)
                   if c <= opts.get("colors", 64)] or [16]
    for n in frame_steps:
        idx = lcd_pick_indices(original, n)
        sample_idx = idx[:: max(1, len(idx) // 6)][:6]
        for c in color_steps:
            sample, _, _ = lcd_process(frames, durations, dict(opts, colors=c),
                                       indices=sample_idx)
            avg = sum(rle_estimate(f) for f in sample) / len(sample)
            if 2 + 10 * n + avg * n <= target:
                return n, c
    return None


TEXT_FONTS = {
    "Bahnschrift": ["bahnschrift.ttf"],
    "Segoe UI": ["segoeuib.ttf", "segoeui.ttf"],
    "Terminal (Cascadia)": ["CascadiaMono.ttf", "CascadiaCode.ttf", "consola.ttf"],
}


def _font(name: str, size: int):
    from PIL import ImageFont
    folders = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
               Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
    for fname in TEXT_FONTS.get(name, []):
        for folder in folders:
            f = folder / fname
            if f.exists():
                try:
                    font = ImageFont.truetype(str(f), size)
                    if fname == "bahnschrift.ttf":
                        try:
                            font.set_variation_by_name("Bold")
                        except Exception:
                            pass
                    return font
                except Exception:
                    pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def lcd_text_frames(text, size=48, font="Bahnschrift", colors=((143, 227, 218),),
                    animate=False, align="center", nframes=16, frame_ms=70):
    """Texte sur fond transparent en 320 × 170. Une couleur = uni ; plusieurs =
    dégradé, qui défile si `animate` (renvoie alors plusieurs images)."""
    from PIL import ImageDraw
    text = text.strip("\n") or " "
    size = int(size)
    while True:   # réduit la taille jusqu'à ce que le texte tienne
        f = _font(font, size)
        probe = ImageDraw.Draw(Image.new("L", (1, 1)))
        box = probe.multiline_textbbox((0, 0), text, font=f, align=align, spacing=4)
        tw, th = box[2] - box[0], box[3] - box[1]
        if (tw <= LCD_W - 16 and th <= LCD_H - 12) or size <= 10:
            break
        size -= 2
    mask = Image.new("L", (LCD_W, LCD_H), 0)
    d = ImageDraw.Draw(mask)
    x = {"left": 10, "right": LCD_W - 10 - tw}.get(align, (LCD_W - tw) // 2) - box[0]
    y = (LCD_H - th) // 2 - box[1]
    d.multiline_text((x, y), text, font=f, fill=255, align=align, spacing=4)
    cols = list(colors) or [(255, 255, 255)]
    count = nframes if (animate and len(cols) > 1) else 1
    frames = []
    for k in range(count):
        if len(cols) == 1:
            fill = Image.new("RGBA", (LCD_W, LCD_H), tuple(cols[0]) + (255,))
        else:
            loop = cols + [cols[0]]
            grad = Image.new("RGBA", (LCD_W, 1))
            shift = k / count
            for px in range(LCD_W):
                t = ((px / LCD_W) + shift) % 1.0 * (len(loop) - 1)
                i = int(t)
                u = t - i
                a, b = loop[i], loop[min(i + 1, len(loop) - 1)]
                grad.putpixel((px, 0), tuple(int(a[j] + (b[j] - a[j]) * u)
                                             for j in range(3)) + (255,))
            fill = grad.resize((LCD_W, LCD_H))
        out = Image.new("RGBA", (LCD_W, LCD_H), (0, 0, 0, 0))
        out.paste(fill, (0, 0), mask)
        frames.append(out)
    return frames, [frame_ms] * len(frames)


def rle_estimate(frame) -> int:
    """Taille approximative d'une image compressée (RLE 16 bits de l'écran)."""
    data = frame.tobytes()
    px = [((data[i] >> 3) << 11) | ((data[i + 1] >> 2) << 5) | (data[i + 2] >> 3)
          for i in range(0, len(data), 3)]
    total, lit, i, n = 0, 0, 0, len(px)
    while i < n:
        j = i
        while j + 1 < n and px[j + 1] == px[i] and j - i < 0x7FFE:
            j += 1
        run = j - i + 1
        if run >= 3:
            if lit:
                total += 2 + 2 * lit
                lit = 0
            total += 4
        else:
            lit += run
            if lit >= 0x7FFF:
                total += 2 + 2 * lit
                lit = 0
        i = j + 1
    if lit:
        total += 2 + 2 * lit
    return total


def upload_seconds(payload_bytes: int) -> float:
    return LCD_FIXED_S + math.ceil(payload_bytes / LCD_CHUNK) * LCD_CHUNK_S


def pil_to_pixmap(im) -> QPixmap:
    rgba = im.convert("RGBA")
    qi = QImage(rgba.tobytes("raw", "RGBA"), rgba.width, rgba.height,
                QImage.Format_RGBA8888)
    return QPixmap.fromImage(qi.copy())


def find_aoruslcd(configured: str) -> str:
    for p in [configured] + AORUSLCD_CANDIDATES:
        if p and Path(p).exists():
            return p
    return ""


# --------------------------------------------------------------------------
# Outils système Windows (service OpenRGB, lancement en administrateur)
# --------------------------------------------------------------------------

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _run(cmd) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              creationflags=NO_WINDOW, timeout=10).stdout or ""
    except Exception:
        return ""


def openrgb_services() -> list[str]:
    out = _run(["sc", "query", "type=", "service", "state=", "all"])
    names = []
    for line in out.splitlines():
        s = line.strip()
        if s.upper().startswith("SERVICE_NAME") and "OPENRGB" in s.upper():
            names.append(s.split(":", 1)[1].strip())
    return names


def openrgb_process_running() -> bool:
    out = _run(["tasklist", "/FI", "IMAGENAME eq OpenRGB.exe", "/NH"])
    return "openrgb.exe" in out.lower()


def shell_runas(program: str, params: str | None = None, show: int = 1) -> bool:
    """Lance un programme en administrateur (une invite UAC)."""
    if sys.platform != "win32":
        return False
    import ctypes
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", program, params, None, show)
    return int(r) > 32


def elevated_powershell(script: str) -> bool:
    return shell_runas("powershell.exe",
                       f'-NoProfile -WindowStyle Hidden -Command "{script}"', 0)


PS_STOP_OPENRGB = ("Get-Service -Name '*OpenRGB*' -ErrorAction SilentlyContinue | "
                   "Stop-Service -Force; Get-Process -Name 'OpenRGB' "
                   "-ErrorAction SilentlyContinue | Stop-Process -Force")
PS_START_OPENRGB = ("Get-Service -Name '*OpenRGB*' -ErrorAction SilentlyContinue | "
                    "Start-Service")


# --------------------------------------------------------------------------
# Écran LCD : accès natif via le bus I2C interne de la carte (NVAPI, Windows)
# --------------------------------------------------------------------------

LCD_ADDR = 0x61          # contrôleur de l'écran : la SEULE adresse autorisée
LCD_PORT = 1             # port I2C interne de la carte
GIGABYTE_VENDOR = 0x1458
NVAPI_IDS = {
    "initialize": 0x0150E828,
    "enum_gpus": 0xE5AC921F,
    "pci_ids": 0x2DDFB66E,
    "i2c_write_ex": 0x283AC65A,
    "i2c_read_ex": 0x4D7B0709,
}
NV_I2C_SPEED_400KHZ = 6


class NvI2C:
    """Écritures et lectures I2C brutes vers l'écran, via nvapi64.dll.

    Garde-fous : seule l'adresse 0x61 est accessible (jamais le contrôleur
    RGB en 0x75, qu'une lecture peut bloquer), port 1, 400 kHz."""

    def __init__(self):
        import ctypes as C
        self.C = C
        if sys.platform != "win32":
            raise RuntimeError("L'accès à l'écran ne fonctionne que sous Windows.")
        try:
            dll = C.WinDLL("nvapi64.dll")
        except OSError:
            raise RuntimeError("nvapi64.dll introuvable : le pilote NVIDIA est-il installé ?")
        qi = dll.nvapi_QueryInterface
        qi.restype = C.c_void_p
        qi.argtypes = [C.c_uint32]

        def fn(key, *argtypes):
            addr = qi(NVAPI_IDS[key])
            if not addr:
                raise RuntimeError(f"Fonction NVAPI « {key} » indisponible.")
            return C.CFUNCTYPE(C.c_int, *argtypes)(addr)

        class Info(C.Structure):
            _fields_ = [("version", C.c_uint32), ("displayMask", C.c_uint32),
                        ("bIsDDCPort", C.c_uint8), ("i2cDevAddress", C.c_uint8),
                        ("pbI2cRegAddress", C.POINTER(C.c_uint8)),
                        ("regAddrSize", C.c_uint32), ("pbData", C.POINTER(C.c_uint8)),
                        ("cbSize", C.c_uint32), ("i2cSpeed", C.c_uint32),
                        ("i2cSpeedKhz", C.c_uint32), ("portId", C.c_uint8),
                        ("bIsPortIdSet", C.c_uint32)]
        self.Info = Info

        if fn("initialize")() != 0:
            raise RuntimeError("Initialisation de NVAPI impossible.")
        handles = (C.c_void_p * 64)()
        count = C.c_uint32(0)
        fn("enum_gpus", C.c_void_p, C.POINTER(C.c_uint32))(handles, C.byref(count))
        pci = fn("pci_ids", C.c_void_p, *[C.POINTER(C.c_uint32)] * 4)
        self.handle, self.subsystem = None, 0
        for i in range(count.value):
            dev, sub, rev, ext = (C.c_uint32() for _ in range(4))
            if pci(handles[i], C.byref(dev), C.byref(sub), C.byref(rev), C.byref(ext)) != 0:
                continue
            if sub.value & 0xFFFF == GIGABYTE_VENDOR:
                self.handle, self.subsystem = handles[i], sub.value
                break
        if self.handle is None:
            raise RuntimeError("Aucune carte graphique Gigabyte trouvée.")
        self._write = fn("i2c_write_ex", C.c_void_p, C.POINTER(Info), C.POINTER(C.c_uint32))
        self._read = fn("i2c_read_ex", C.c_void_p, C.POINTER(Info), C.POINTER(C.c_uint32))

    def _info(self, buf, size):
        C = self.C
        info = self.Info()
        info.version = C.sizeof(self.Info) | (3 << 16)
        info.displayMask = 0
        info.bIsDDCPort = 0
        info.i2cDevAddress = LCD_ADDR << 1
        info.pbI2cRegAddress = None
        info.regAddrSize = 0
        info.pbData = C.cast(buf, C.POINTER(C.c_uint8))
        info.cbSize = size
        info.i2cSpeed = 0xFFFF
        info.i2cSpeedKhz = NV_I2C_SPEED_400KHZ
        info.portId = LCD_PORT
        info.bIsPortIdSet = 1
        return info

    def write(self, addr: int, data: bytes):
        if addr != LCD_ADDR:
            raise PermissionError("Adresse I2C refusée : seul l'écran (0x61) est autorisé.")
        C = self.C
        buf = (C.c_uint8 * len(data)).from_buffer_copy(bytes(data))
        info = self._info(buf, len(data))
        unknown = C.c_uint32(0)
        st = self._write(self.handle, C.byref(info), C.byref(unknown))
        if st != 0:
            raise IOError(f"écriture I2C refusée (code NVAPI {st})")

    def read(self, addr: int, size: int) -> bytes:
        if addr != LCD_ADDR:
            raise PermissionError("Adresse I2C refusée : seul l'écran (0x61) est autorisé.")
        C = self.C
        buf = (C.c_uint8 * size)()
        info = self._info(buf, size)
        unknown = C.c_uint32(0)
        st = self._read(self.handle, C.byref(info), C.byref(unknown))
        if st != 0:
            raise IOError(f"lecture I2C refusée (code NVAPI {st})")
        return bytes(buf)


def lcd_probe(bus: NvI2C) -> bytes:
    """Requête d'état EB 03 puis lecture de 4 octets. Aucune écriture de contenu."""
    bus.write(LCD_ADDR, LP.cmd_frame(0xEB, bytes([3])))
    time.sleep(0.05)
    reply = bus.read(LCD_ADDR, 4)
    if reply in (b"\x00" * 4, b"\xff" * 4):
        raise IOError(f"réponse vide de l'écran ({reply.hex(' ')})")
    return reply


def lcd_static_steps(frame_img, save: bool):
    """Séquence d'envoi d'une image fixe, reprise du script testé sur une
    RTX 5080 Master ICE (tc820806/gigabyte-rtx5080-lcd) : emplacement image
    0x01300000, effacements de 4 Ko (correctif du blocage « Loading »)."""
    upload = LP.still_upload(LR.to_rgb565(frame_img), "image")
    upload = dc_replace(upload, erase_mode=LP.ERASE_SECTOR)
    fr = upload.frames
    chunks = fr[2:-1]
    steps = [("Allumage de l'écran", LP.open_lcd(True), 2.0),
             ("Début de l'envoi", fr[0], 0.5),
             ("En-tête et effacement", fr[1], upload.header_pause)]
    for i, c in enumerate(chunks):
        steps.append((f"Données {i + 1}/{len(chunks)}", c, LP.PACE_CHUNK))
    steps.append(("Fin de l'envoi, stabilisation", fr[-1], 20))
    overlay_off = LP.cmd_frame(LP.OP_SET_DISPLAY, bytes(8) + bytes([1]))
    if save:
        steps += [("Masquer les statistiques", overlay_off, 0),
                  ("Boucle sur l'image", LP.set_loop([LP.MODE_IMAGE], 1), 0),
                  ("Afficher l'image", LP.set_mode(LP.MODE_IMAGE), 0),
                  ("Mémoriser", LP.save(), 0.3),
                  ("Afficher l'image", LP.set_mode(LP.MODE_IMAGE), 0),
                  ("Mémoriser", LP.save(), 0)]
    else:
        steps += [("Masquer les statistiques", overlay_off, 0),
                  ("Boucle sur l'image", LP.set_loop([LP.MODE_IMAGE], 1), 0),
                  ("Afficher l'image", LP.set_mode(LP.MODE_IMAGE), 0.3),
                  ("Afficher l'image", LP.set_mode(LP.MODE_IMAGE), 0)]
    return steps


LCD_GIF_MAX_BYTES = 2_000_000   # un GIF de 2,7 Mo a déjà figé un écran (5080 ICE)
LCD_GIF_WARN_BYTES = 600_000


def lcd_gif_upload(frames_img, durations):
    """Construit l'envoi GIF avec gif_upload de c-drew : images en RGB565
    little-endian, délai unique en ms (le module le borne à 1..255)."""
    blobs = [LR.to_rgb565(f) for f in frames_img]
    delay = sum(durations) / max(len(durations), 1)
    return LP.gif_upload(blobs, delay)


def lcd_gif_steps(upload, save: bool):
    """Le GIF s'écrit dans un tampon vivant : le mode GIF est choisi AVANT
    l'envoi (Upload.mode_first). Effacements de 4 Ko par défaut dans Upload."""
    fr = upload.frames
    chunks = fr[2:-1]
    steps = [("Allumage de l'écran", LP.open_lcd(True), 2.0),
             ("Passage en mode GIF", LP.set_mode(LP.MODE_GIF), 0.5),
             ("Début de l'envoi", fr[0], LP.PACE_BEGIN),
             ("En-tête et effacement", fr[1], upload.header_pause)]
    for i, c in enumerate(chunks):
        steps.append((f"Données {i + 1}/{len(chunks)}", c, LP.PACE_CHUNK))
    steps.append(("Fin de l'envoi", fr[-1], 3.0))
    overlay_off = LP.cmd_frame(LP.OP_SET_DISPLAY, bytes(8) + bytes([1]))
    steps += [("Masquer les statistiques", overlay_off, 0),
              ("Boucle sur le GIF", LP.set_loop([LP.MODE_GIF], 1), 0),
              ("Afficher le GIF", LP.set_mode(LP.MODE_GIF), 0.3)]
    if save:
        steps += [("Mémoriser", LP.save(), 0.3),
                  ("Afficher le GIF", LP.set_mode(LP.MODE_GIF), 0),
                  ("Mémoriser", LP.save(), 0)]
    else:
        steps += [("Afficher le GIF", LP.set_mode(LP.MODE_GIF), 0)]
    return steps


def lcd_mode_steps(mode: int):
    return [("Allumage de l'écran", LP.open_lcd(True), 1.0),
            ("Changement de mode", LP.set_mode(mode), 0.3),
            ("Changement de mode", LP.set_mode(mode), 0)]


import threading
LCD_BUS_LOCK = threading.Lock()


class LcdJob(QThread):
    """Exécute une séquence d'écritures, arrêt à la première erreur, sans réessai."""
    progress = Signal(int, int, str)
    done = Signal(bool, str)

    def __init__(self, steps=None, probe_only=False, parent=None):
        super().__init__(parent)
        self.steps = steps or []
        self.probe_only = probe_only

    def run(self):
        with LCD_BUS_LOCK:
            self._run()

    def _run(self):
        try:
            bus = NvI2C()
            reply = lcd_probe(bus)
        except Exception as exc:
            self.done.emit(False, f"Écran non détecté : {exc}")
            return
        info = f"réponse {reply.hex(' ')}, carte {bus.subsystem >> 16:04x}"
        if self.probe_only:
            self.done.emit(True, f"Écran détecté ({info}).")
            return
        n = len(self.steps)
        for i, (label, frame, pause) in enumerate(self.steps, 1):
            try:
                bus.write(LCD_ADDR, frame)
            except Exception as exc:
                self.done.emit(False, f"Arrêt à l'étape {i}/{n} ({label}) : {exc}")
                return
            self.progress.emit(i, n, label)
            time.sleep(pause)
        self.done.emit(True, "Terminé.")


# --------------------------------------------------------------------------
# Statistiques du GPU sur l'écran : capteurs NVML + envoi E3 à 1 Hz
# --------------------------------------------------------------------------

STAT_LABELS = {"temp": "Température", "clock": "Fréquence GPU", "usage": "Utilisation",
               "fan": "Ventilateurs", "vram_clock": "Fréquence mémoire",
               "vram": "Mémoire utilisée", "fps": "FPS", "power": "TGP (puissance)"}
STAT_UNITS = {"temp": "°C", "clock": "MHz", "usage": "%", "fan": "%", "vram_clock": "MHz",
              "vram": "%", "fps": "fps", "power": "W"}
STAT_DEFAULT_POS = (146, 64)   # position par défaut du bloc de valeurs (c-drew)


class Nvml:
    """Lecture des capteurs via nvml.dll (livrée avec le pilote NVIDIA)."""

    def __init__(self):
        import ctypes as C
        self.C = C
        lib = None
        for path in ("nvml.dll",
                     r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll"):
            try:
                lib = C.WinDLL(path)
                break
            except OSError:
                continue
        if lib is None:
            raise RuntimeError("nvml.dll introuvable : le pilote NVIDIA est-il installé ?")
        self.lib = lib
        if lib.nvmlInit_v2() != 0:
            raise RuntimeError("Initialisation de NVML impossible.")

        class Pci(C.Structure):
            _fields_ = [("busIdLegacy", C.c_char * 16), ("domain", C.c_uint),
                        ("bus", C.c_uint), ("device", C.c_uint),
                        ("pciDeviceId", C.c_uint), ("pciSubSystemId", C.c_uint),
                        ("busId", C.c_char * 32)]

        class Util(C.Structure):
            _fields_ = [("gpu", C.c_uint), ("memory", C.c_uint)]

        class Mem(C.Structure):
            _fields_ = [("total", C.c_ulonglong), ("free", C.c_ulonglong),
                        ("used", C.c_ulonglong)]
        self.Util, self.Mem = Util, Mem
        count = C.c_uint(0)
        lib.nvmlDeviceGetCount_v2(C.byref(count))
        self.h = None
        for i in range(count.value):
            h = C.c_void_p()
            if lib.nvmlDeviceGetHandleByIndex_v2(i, C.byref(h)) != 0:
                continue
            pci = Pci()
            lib.nvmlDeviceGetPciInfo_v3(h, C.byref(pci))
            if self.h is None or pci.pciSubSystemId & 0xFFFF == GIGABYTE_VENDOR:
                self.h = h
        if self.h is None:
            raise RuntimeError("Aucune carte NVIDIA trouvée par NVML.")

    def _uint(self, fn, *args):
        v = self.C.c_uint(0)
        return v.value if getattr(self.lib, fn)(self.h, *args, self.C.byref(v)) == 0 else 0

    def sample(self) -> dict:
        C = self.C
        util, mem = self.Util(), self.Mem()
        usage = util.gpu if self.lib.nvmlDeviceGetUtilizationRates(self.h, C.byref(util)) == 0 \
            else 0
        vram = round(mem.used * 100 / mem.total) \
            if self.lib.nvmlDeviceGetMemoryInfo(self.h, C.byref(mem)) == 0 and mem.total else 0
        return {"temp": self._uint("nvmlDeviceGetTemperature", 0),
                "clock": self._uint("nvmlDeviceGetClockInfo", 0),
                "usage": usage,
                "fan": self._uint("nvmlDeviceGetFanSpeed"),
                "vram_clock": self._uint("nvmlDeviceGetClockInfo", 2),
                "vram": vram,
                "fps": 0,
                "power": round(self._uint("nvmlDeviceGetPowerUsage") / 1000)}

    def power_w(self) -> float:
        return self._uint("nvmlDeviceGetPowerUsage") / 1000

    def energy_wh(self):
        """Énergie consommée par la carte depuis le chargement du pilote (≈ depuis
        l'allumage), en Wh. None si le pilote ne la fournit pas."""
        v = self.C.c_ulonglong(0)
        try:
            if self.lib.nvmlDeviceGetTotalEnergyConsumption(self.h, self.C.byref(v)) != 0:
                return None
        except AttributeError:
            return None
        return v.value / 3.6e6   # mJ → Wh


class StatsFeed(QThread):
    """Envoie les valeurs à l'écran chaque seconde (sinon elles se figent).
    Coût : une lecture NVML et une écriture I2C de 256 octets par seconde."""
    values = Signal(dict)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        try:
            nvml = Nvml()
            bus = NvI2C()
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        errors = 0
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                vals = nvml.sample()
                frame = LP.sensor_feed(LP.Sample(**vals))
                if LCD_BUS_LOCK.acquire(timeout=0.5):   # un envoi de média passe avant
                    try:
                        bus.write(LCD_ADDR, frame)
                    finally:
                        LCD_BUS_LOCK.release()
                errors = 0
                self.values.emit(vals)
            except Exception as exc:
                errors += 1
                if errors >= 5:
                    self.failed.emit(f"Statistiques arrêtées : {exc}")
                    return
            self._stop.wait(max(0.05, 1.0 - (time.monotonic() - t0)))


def lcd_overlay_steps(widgets, interval, color, pos, save):
    """Active (ou coupe, si `widgets` est vide) les statistiques, pour les modes
    image et GIF, avec la couleur et la position choisies."""
    steps = [("Allumage de l'écran", LP.open_lcd(True), 0.5)]
    if widgets:
        for kind, label in ((LP.TEMPLATE_IMAGE, "image"), (LP.TEMPLATE_GIF, "GIF")):
            steps.append((f"Style des statistiques ({label})",
                          LP.set_template(color, data_pos=pos, enabled=True, kind=kind), 0.2))
    steps.append(("Choix des statistiques", LP.set_display(list(widgets), interval), 0.3))
    if save:
        steps.append(("Mémoriser", LP.save(), 0.3))
    return steps


HW_EFFECT_MODES = {
    "breathe": ("breathing", "breathe", "pulse", "pulsing"),
    "rainbow": ("spectrum cycle", "color cycle", "colour cycle", "rainbow", "cycle"),
    "wave": ("color wave", "colour wave", "rainbow wave", "wave"),
    "fade": ("color shift", "colour shift", "color pulse", "fade"),
    "comet": ("comet", "meteor", "marquee"),
    "off": ("off",),
}


def hw_mode_for(dev, effect):
    """Mode intégré de l'appareil équivalent à un effet animé, ou None."""
    wanted = HW_EFFECT_MODES.get(effect, ())
    by_name = {m.name.strip().lower(): m for m in dev.modes}
    for name in wanted:
        if name in by_name:
            return by_name[name]
    return None


def apply_hw_effect(dev, mode, params):
    """Règle un mode intégré avec la vitesse, la luminosité et les couleurs de l'effet."""
    fl = mode_flags(mode)
    if fl & F_SPEED:
        mode.speed = value_from_pct(params["speed"], mode.speed_min, mode.speed_max)
    if fl & F_BRIGHT:
        mode.brightness = value_from_pct(params["brightness"],
                                         getattr(mode, "brightness_min", 0),
                                         getattr(mode, "brightness_max", 100))
    if fl & F_MODE_COLOR and params["colors"]:
        cmin = max(1, int(getattr(mode, "colors_min", 1) or 1))
        cmax = max(cmin, int(getattr(mode, "colors_max", 1) or 1))
        cols = list(params["colors"])[:cmax]
        while len(cols) < cmin:
            cols.append(cols[-1])
        mode.color_mode = enum_or_int(ModeColors, COLOR_MODE_SPECIFIC)
        mode.colors = [RGBColor(*c) for c in cols]
    elif fl & F_RANDOM and params["effect"] in ("rainbow", "wave"):
        mode.color_mode = enum_or_int(ModeColors, COLOR_RANDOM)
    dev.set_mode(mode)


class EffectEngine:
    def __init__(self, on_error):
        self.on_error = on_error
        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.targets = []
        self.hw_devices = []
        self.params = {}
        self.t0 = 0.0

    @property
    def running(self) -> bool:
        return self.timer.isActive()

    def start(self, targets, params, fps, hw_first=True):
        """Effets animés : chaque appareil qui possède un mode intégré équivalent
        l'utilise (fluide, aucun envoi continu) ; les autres reçoivent l'animation
        image par image en mode Direct."""
        self.stop()
        targets = [d for d in targets if len(d.leds) > 0]
        self.hw_devices = []
        if hw_first and params["effect"] not in ("static",):
            soft = []
            for d in targets:
                m = hw_mode_for(d, params["effect"])
                if m is None:
                    soft.append(d)
                    continue
                try:
                    apply_hw_effect(d, m, params)
                    self.hw_devices.append(d.name)
                except Exception:
                    soft.append(d)
            targets = soft
        self.targets = targets
        self.params = dict(params)
        self.t0 = time.monotonic()
        for d in self.targets:
            try:
                d.set_custom_mode()
            except Exception:
                pass
        if not self.targets:
            return
        self._tick()
        if self.params["effect"] not in ("static", "off"):
            # moins d'images par seconde pour les gros contrôleurs (évite le scintillement)
            big = max(len(d.leds) for d in self.targets) > 60
            self.timer.start(max(15, int(1000 / (min(fps, 12) if big else fps))))

    def stop(self):
        self.timer.stop()

    def _tick(self):
        p = self.params
        t = time.monotonic() - self.t0
        total = sum(len(d.leds) for d in self.targets) or 1
        start = 0
        try:
            for d in self.targets:
                n = len(d.leds)
                frame = effect_frame(p["effect"], p["colors"], p["speed"],
                                     p["brightness"], n, t, start, total)
                d.set_colors([RGBColor(*c) for c in frame], fast=True)
                start += n
        except Exception as exc:
            self.stop()
            self.on_error(f"Effet arrêté : {exc}")


# --------------------------------------------------------------------------
# Configuration et connexion
# --------------------------------------------------------------------------

class Config:
    def __init__(self):
        self.data = {
            "openrgb_path": DEFAULT_OPENRGB,
            "aoruslcd_path": "",
            "lcd_export_dir": str(Path.home() / "Pictures" / "Luminescent LCD"),
            "auto_launch": True,
            "fps": 20,
            "gpu_in_effects": False,
            "zone_sizes": {},
            "profiles": {},
            "startup_profile": "",
            "update_repo": "",
            "update_branch": "main",
            "update_check": True,
        }
        try:
            src = CONFIG_FILE if CONFIG_FILE.exists() else _OLD_CONFIG
            if src.exists():
                self.data.update(json.loads(src.read_text("utf-8")))
                if src is _OLD_CONFIG:
                    self.data["lcd_export_dir"] = str(Path.home() / "Pictures" /
                                                      "Luminescent LCD")
                    self.data["update_repo"] = ""
        except Exception:
            pass

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()

    def save(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), "utf-8")


class Backend:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.client = None

    @staticmethod
    def server_up() -> bool:
        try:
            with socket.create_connection((SDK_HOST, SDK_PORT), timeout=0.5):
                return True
        except OSError:
            return False

    def launch_openrgb(self) -> bool:
        path = self.cfg["openrgb_path"]
        if not path or not Path(path).exists():
            return False
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([path, "--server", "--startminimized"], creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True

    def connect(self):
        self.disconnect()
        self.client = OpenRGBClient(SDK_HOST, SDK_PORT, name=APP_NAME)

    def disconnect(self):
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:
                pass
        self.client = None

    @property
    def devices(self):
        return list(self.client.devices) if self.client else []

    def update(self):
        self.client.update()

    def rescan(self):
        fn = getattr(self.client, "rescan", None)
        if callable(fn):
            fn()
            time.sleep(1.5)
        self.client.update()

    def refresh_device(self, dev):
        fn = getattr(dev, "update", None)
        if callable(fn):
            fn()
        else:
            self.client.update()


# --------------------------------------------------------------------------
# Mises à jour depuis GitHub (dépôt public, sans Git installé)
# --------------------------------------------------------------------------

def version_tuple(v: str):
    parts = []
    for p in v.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts + [0] * (3 - len(parts)))


def http_get(url: str, timeout: float = 15) -> bytes:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Luminescent-updater",
                                               "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def remote_version(repo: str, branch: str) -> str:
    url = f"https://raw.githubusercontent.com/{repo}/{branch}/VERSION?t={int(time.time())}"
    return http_get(url, timeout=8).decode("utf-8").strip()


def install_update(repo: str, branch: str) -> tuple[str, bool]:
    """Télécharge la branche, sauvegarde la version actuelle, remplace les
    fichiers. Renvoie (nouvelle version, dépendances modifiées ?)."""
    import io
    import shutil
    import zipfile
    data = http_get(f"https://codeload.github.com/{repo}/zip/refs/heads/{branch}", 60)
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = [n for n in zf.namelist() if not n.endswith("/")]
    if not names:
        raise RuntimeError("archive vide")
    root = names[0].split("/", 1)[0] + "/"
    files = {n[len(root):]: n for n in names if n.startswith(root) and n[len(root):]}
    if "luminescent.py" not in files:
        raise RuntimeError("luminescent.py absent du dépôt : vérifie le nom du dépôt.")
    old_req = (APP_DIR / "requirements.txt").read_bytes() \
        if (APP_DIR / "requirements.txt").exists() else b""
    backup = APP_DIR / ".backup" / APP_VERSION
    backup.mkdir(parents=True, exist_ok=True)
    for rel in files:
        cur = APP_DIR / rel
        if cur.is_file():
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cur, backup / rel)
    for rel, src in files.items():
        if rel.startswith((".git/", ".backup/")):
            continue
        dest = APP_DIR / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(zf.read(src))
    new_ver = (APP_DIR / "VERSION").read_text("utf-8").strip() \
        if (APP_DIR / "VERSION").exists() else "?"
    new_req = (APP_DIR / "requirements.txt").read_bytes() \
        if (APP_DIR / "requirements.txt").exists() else b""
    return new_ver, new_req != old_req


def pip_install_requirements() -> bool:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":   # pip a besoin de python.exe
        exe = exe.with_name("python.exe")
    r = subprocess.run([str(exe), "-m", "pip", "install", "-r",
                        str(APP_DIR / "requirements.txt")],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    return r.returncode == 0


# --- Mise à jour par simple téléchargement du zip --------------------------

UPDATE_DIRS_OK = ("assets/", "outils/")


def downloads_dir() -> Path:
    """Dossier Téléchargements de Windows (même s'il a été déplacé)."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows"
                                r"\CurrentVersion\Explorer\User Shell Folders") as k:
                raw = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
                p = Path(os.path.expandvars(str(raw)))
                if p.is_dir():
                    return p
        except OSError:
            pass
    return Path.home() / "Downloads"


def _zip_files(zf) -> dict:
    """Fichiers de l'archive à installer : {chemin dans l'appli: nom dans le zip}."""
    names = [n for n in zf.namelist() if not n.endswith("/")]
    root = ""
    if "luminescent.py" not in names:            # zip d'un dossier : on retire le dossier
        tops = {n.split("/", 1)[0] for n in names}
        if len(tops) == 1 and f"{next(iter(tops))}/luminescent.py" in names:
            root = next(iter(tops)) + "/"
    files = {}
    for n in names:
        rel = n[len(root):] if root and n.startswith(root) else n
        if (not rel or rel.startswith(("/", "\\")) or ".." in rel.split("/") or ":" in rel
                or "\\" in rel or rel.startswith((".git/", ".backup/"))):
            continue
        if "/" in rel and not rel.startswith(UPDATE_DIRS_OK):
            continue
        files[rel] = n
    return files


def zip_update_version(path: Path) -> str:
    """Version contenue dans un zip de Luminescent, ou "" s'il n'en est pas un."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as zf:
            files = _zip_files(zf)
            if "luminescent.py" not in files or "VERSION" not in files:
                return ""
            return zf.read(files["VERSION"]).decode("utf-8", "replace").strip()[:20]
    except (OSError, zipfile.BadZipFile, KeyError):
        return ""


def find_update_zip() -> tuple[Path | None, str]:
    """Le zip de Luminescent le plus récent des Téléchargements, s'il est plus
    récent que la version lancée."""
    best, best_ver = None, APP_VERSION
    try:
        cands = [p for p in downloads_dir().glob("luminescent*.zip") if p.is_file()]
    except OSError:
        return None, ""
    for p in sorted(cands, key=lambda x: x.stat().st_mtime, reverse=True)[:12]:
        ver = zip_update_version(p)
        if ver and version_tuple(ver) > version_tuple(best_ver):
            best, best_ver = p, ver
    return (best, best_ver) if best else (None, "")


def install_zip_update(path: Path) -> tuple[str, bool]:
    """Sauvegarde la version actuelle puis installe les fichiers du zip.
    Renvoie (nouvelle version, dépendances modifiées ?)."""
    import shutil
    import zipfile
    with zipfile.ZipFile(path) as zf:
        files = _zip_files(zf)
        if "luminescent.py" not in files:
            raise RuntimeError("ce zip ne contient pas Luminescent")
        old_req = (APP_DIR / "requirements.txt").read_bytes() \
            if (APP_DIR / "requirements.txt").exists() else b""
        backup = APP_DIR / ".backup" / APP_VERSION
        for rel in files:
            cur = APP_DIR / rel
            if cur.is_file():
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cur, backup / rel)
        for rel, src in files.items():
            dest = APP_DIR / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(src))
    new_ver = (APP_DIR / "VERSION").read_text("utf-8").strip()
    new_req = (APP_DIR / "requirements.txt").read_bytes() \
        if (APP_DIR / "requirements.txt").exists() else b""
    return new_ver, new_req != old_req


def find_git() -> str:
    """git du système, sinon celui livré avec GitHub Desktop."""
    import shutil
    g = shutil.which("git")
    if g:
        return g
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "GitHubDesktop"
    found = sorted(base.glob("app-*/resources/app/git/cmd/git.exe"), reverse=True)
    return str(found[0]) if found else ""


def git_publish(version: str) -> tuple[bool, str]:
    """Commit et push de la nouvelle version dans le dépôt de l'appli."""
    if not (APP_DIR / ".git").exists():
        return False, "pas de dépôt Git dans le dossier"
    git = find_git()
    if not git:
        return False, "Git introuvable"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def run(*args, timeout=30):
        return subprocess.run([git, *args], cwd=str(APP_DIR), capture_output=True, text=True,
                              env=env, timeout=timeout, creationflags=NO_WINDOW)
    try:
        run("add", "-A")
        c = run("commit", "-m", f"Luminescent {version}")
        if c.returncode != 0 and "nothing to commit" not in (c.stdout + c.stderr):
            return False, "commit refusé : " + (c.stderr or c.stdout).strip()[:160]
        p = run("push", timeout=90)
        if p.returncode != 0:
            LOG.warning("git push : %s", (p.stderr or p.stdout).strip())
            return False, "commit fait, mais le push a échoué : clique sur Push dans GitHub Desktop"
        return True, "envoyée sur GitHub"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Git : {exc}"


class ZipUpdateJob(QThread):
    """Installe un zip de mise à jour, ses dépendances et pousse le tout sur GitHub."""
    done = Signal(str, bool, str, str)     # version, dépendances OK, état Git, erreur

    def __init__(self, path: Path, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self):
        try:
            ver, req_changed = install_zip_update(self.path)
        except Exception as exc:
            LOG.error("Mise à jour par zip : %s", exc)
            self.done.emit("", False, "", str(exc))
            return
        deps_ok = pip_install_requirements() if req_changed else True
        ok, git_msg = git_publish(ver)
        LOG.info("Mise à jour %s installée depuis %s (dépendances %s, Git : %s)", ver,
                 self.path.name, "OK" if deps_ok else "en échec", git_msg)
        self.done.emit(ver, deps_ok, git_msg, "")


STARTUP_LINK = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / \
    "Start Menu" / "Programs" / "Startup" / "Luminescent.lnk"


def set_autostart(on: bool) -> bool:
    """Raccourci dans le dossier Démarrage : lance l'appli réduite (--tray)."""
    if sys.platform != "win32":
        return False
    try:
        if not on:
            if STARTUP_LINK.exists():
                STARTUP_LINK.unlink()
            return True
        pyw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pyw if pyw.exists() else sys.executable)
        script = str(APP_DIR / "luminescent.py")
        icon = str(ASSETS / "luminescent.ico")
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
              "$s.TargetPath='{exe}';$s.Arguments='\"{script}\" --tray';"
              "$s.WorkingDirectory='{wd}';$s.IconLocation='{icon}';$s.Save()").format(
            lnk=str(STARTUP_LINK).replace("'", "''"), exe=exe.replace("'", "''"),
            script=script.replace("'", "''"), wd=str(APP_DIR).replace("'", "''"),
            icon=icon.replace("'", "''"))
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, creationflags=NO_WINDOW)
        return r.returncode == 0 and STARTUP_LINK.exists()
    except Exception:
        return False


class UpdateCheck(QThread):
    result = Signal(str, str)   # version distante, erreur

    def __init__(self, repo, branch, parent=None):
        super().__init__(parent)
        self.repo, self.branch = repo, branch

    def run(self):
        try:
            self.result.emit(remote_version(self.repo, self.branch), "")
        except Exception as exc:
            self.result.emit("", str(exc))


# --------------------------------------------------------------------------
# Petits composants
# --------------------------------------------------------------------------

SWATCHES = ["#8FE3DA", "#7F8BEA", "#C3A6F0", "#FFFFFF", "#FF3B5C", "#FF8A3D",
            "#FFD84D", "#5CFF8A", "#3DE0FF", "#3D6BFF", "#B84DFF", "#FF5CC8"]
RECENT_COLORS: list[str] = []


class SVSquare(QWidget):
    """Carré saturation (horizontal) / luminosité (vertical) pour une teinte donnée."""
    changed = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.h, self.s, self.v = 0.0, 1.0, 1.0
        self.setMinimumSize(220, 150)
        self.setCursor(Qt.CrossCursor)

    def set_hsv(self, h, s, v):
        self.h, self.s, self.v = h, s, v
        self.update()

    def paintEvent(self, _):
        from PySide6.QtGui import QLinearGradient
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        qp.setPen(Qt.NoPen)
        base = QColor.fromHsvF(self.h, 1, 1)
        g1 = QLinearGradient(r.topLeft(), r.topRight())
        g1.setColorAt(0, QColor(255, 255, 255))
        g1.setColorAt(1, base)
        qp.setBrush(g1)
        qp.drawRoundedRect(r, 10, 10)
        g2 = QLinearGradient(r.topLeft(), r.bottomLeft())
        g2.setColorAt(0, QColor(0, 0, 0, 0))
        g2.setColorAt(1, QColor(0, 0, 0, 255))
        qp.setBrush(g2)
        qp.drawRoundedRect(r, 10, 10)
        x = r.left() + self.s * r.width()
        y = r.top() + (1 - self.v) * r.height()
        qp.setBrush(Qt.NoBrush)
        qp.setPen(QColor(255, 255, 255, 230))
        qp.drawEllipse(QPointF(x, y), 7, 7)
        qp.setPen(QColor(0, 0, 0, 120))
        qp.drawEllipse(QPointF(x, y), 8.5, 8.5)
        qp.end()

    def _pick(self, pos):
        s = min(1.0, max(0.0, pos.x() / max(1, self.width())))
        v = 1 - min(1.0, max(0.0, pos.y() / max(1, self.height())))
        self.s, self.v = s, v
        self.update()
        self.changed.emit(s, v)

    def mousePressEvent(self, e):
        self._pick(e.position())

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._pick(e.position())


class HueBar(QWidget):
    changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.h = 0.0
        self.setFixedHeight(16)
        self.setCursor(Qt.PointingHandCursor)

    def set_hue(self, h):
        self.h = h
        self.update()

    def paintEvent(self, _):
        from PySide6.QtGui import QLinearGradient
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 3, -1, -3)
        g = QLinearGradient(r.topLeft(), r.topRight())
        for i in range(7):
            g.setColorAt(i / 6, QColor.fromHsvF((i / 6) % 1.0, 1, 1))
        qp.setPen(Qt.NoPen)
        qp.setBrush(g)
        qp.drawRoundedRect(r, 5, 5)
        x = r.left() + self.h * r.width()
        qp.setBrush(QColor.fromHsvF(self.h, 1, 1))
        qp.setPen(QColor(255, 255, 255, 235))
        qp.drawEllipse(QPointF(x, self.height() / 2), 7, 7)
        qp.end()

    def _pick(self, pos):
        self.h = min(0.999, max(0.0, pos.x() / max(1, self.width())))
        self.update()
        self.changed.emit(self.h)

    def mousePressEvent(self, e):
        self._pick(e.position())

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._pick(e.position())


class ColorPicker(QWidget):
    """Sélecteur intégré : carré teinte/luminosité, barre de teinte, code HEX,
    nuancier Luminescent et couleurs récentes. `colorChanged` suit le geste."""
    colorChanged = Signal(QColor)

    def __init__(self, color="#8FE3DA", parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.square = SVSquare()
        self.hue = HueBar()
        lay.addWidget(self.square, 1)
        lay.addWidget(self.hue)
        row = QHBoxLayout()
        self.chip = QLabel()
        self.chip.setFixedSize(34, 26)
        self.hex = QLineEdit()
        self.hex.setObjectName("mono")
        self.hex.setMaxLength(7)
        self.hex.setFixedWidth(96)
        self.rgb = QLabel()
        self.rgb.setObjectName("monoHint")
        row.addWidget(self.chip)
        row.addWidget(self.hex)
        row.addWidget(self.rgb, 1)
        lay.addLayout(row)
        self.swatch_row = QHBoxLayout()
        self.swatch_row.setSpacing(6)
        lay.addLayout(self.swatch_row)
        self.recent_row = QHBoxLayout()
        self.recent_row.setSpacing(6)
        lay.addLayout(self.recent_row)
        for c in SWATCHES:
            self.swatch_row.addWidget(self._swatch(c))
        self.swatch_row.addStretch(1)
        self.square.changed.connect(self._sv)
        self.hue.changed.connect(self._h)
        self.hex.editingFinished.connect(self._hex)
        self._color = QColor(color)
        self.setColor(self._color, emit=False)
        self._fill_recent()

    def _swatch(self, c):
        b = QPushButton()
        b.setFixedSize(20, 20)
        b.setObjectName("swatch")
        b.setStyleSheet(f"QPushButton#swatch {{ background: {c}; border-radius: 10px;"
                        " border: 1px solid rgba(255,255,255,0.25); padding: 0; }"
                        " QPushButton#swatch:hover { border: 2px solid white; }")
        b.setFocusPolicy(Qt.NoFocus)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False, col=c: self.setColor(QColor(col)))
        return b

    def _fill_recent(self):
        while self.recent_row.count():
            it = self.recent_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if RECENT_COLORS:
            lab = QLabel("récentes")
            lab.setObjectName("monoHint")
            self.recent_row.addWidget(lab)
            for c in RECENT_COLORS[:8]:
                self.recent_row.addWidget(self._swatch(c))
        self.recent_row.addStretch(1)

    def color(self) -> QColor:
        return QColor(self._color)

    def setColor(self, c: QColor, emit=True):
        self._color = QColor(c)
        h, sat, v, _ = self._color.getHsvF()
        h = max(0.0, h) if h >= 0 else self.hue.h
        self.square.set_hsv(h, sat, v)
        self.hue.set_hue(h)
        self._sync()
        if emit:
            self.colorChanged.emit(self.color())

    def _sv(self, s_, v):
        self._color = QColor.fromHsvF(self.hue.h, s_, v)
        self._sync()
        self.colorChanged.emit(self.color())

    def _h(self, h):
        self.square.set_hsv(h, self.square.s, self.square.v)
        self._color = QColor.fromHsvF(h, self.square.s, self.square.v)
        self._sync()
        self.colorChanged.emit(self.color())

    def _hex(self):
        c = QColor(self.hex.text().strip())
        if c.isValid():
            self.setColor(c)
        else:
            self._sync()

    def _sync(self):
        c = self._color
        self.hex.setText(c.name().upper())
        self.rgb.setText(f"{c.red():>3} {c.green():>3} {c.blue():>3}")
        self.chip.setStyleSheet(f"background: {c.name()}; border-radius: 8px;"
                                " border: 1px solid rgba(255,255,255,0.25);")

    def remember(self):
        name = self._color.name().upper()
        if name in RECENT_COLORS:
            RECENT_COLORS.remove(name)
        RECENT_COLORS.insert(0, name)
        del RECENT_COLORS[12:]


class ColorPopup(QFrame):
    """Fenêtre flottante translucide qui contient un ColorPicker."""

    def __init__(self, color, on_change, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("popup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("popupCard")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 14)
        self.picker = ColorPicker(color.name())
        self.picker.colorChanged.connect(on_change)
        lay.addWidget(self.picker)
        self.setFixedSize(300, 330)

    def hideEvent(self, e):
        self.picker.remember()
        super().hideEvent(e)


class ColorButton(QPushButton):
    colorChanged = Signal(QColor)

    def __init__(self, color="#ffffff", parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(46, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Choisir une couleur")
        self.clicked.connect(self._pick)
        self._refresh()

    def color(self) -> QColor:
        return QColor(self._color)

    def setColor(self, c: QColor):
        self._color = QColor(c)
        self._refresh()

    def _refresh(self):
        c = self._color.name()
        self.setStyleSheet(
            f"QPushButton {{ background: {c}; border: 2px solid rgba(255,255,255,0.14);"
            f" border-radius: 10px; padding: 0; }}"
            f" QPushButton:hover {{ border: 2px solid rgba(255,255,255,0.55); }}"
            f" QPushButton:focus {{ border: 2px solid {LAV}; }}"
            f" QPushButton:disabled {{ background: rgba(255,255,255,0.05); }}")

    def _pick(self):
        def live(c):
            self.setColor(c)
            self.colorChanged.emit(c)
        pop = ColorPopup(self._color, live, self)
        pos = self.mapToGlobal(self.rect().bottomLeft())
        pop.move(pos.x(), pos.y() + 6)
        pop.show()


class PercentSlider(QWidget):
    valueChanged = Signal(int)

    def __init__(self, left: str, right: str, value=50, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(value)
        lo, hi = QLabel(left), QLabel(right)
        for lab in (lo, hi):
            lab.setObjectName("hint")
        self.val = QLabel(f"{value} %")
        self.val.setMinimumWidth(42)
        self.slider.valueChanged.connect(self._changed)
        lay.addWidget(lo)
        lay.addWidget(self.slider, 1)
        lay.addWidget(hi)
        lay.addWidget(self.val)

    def _changed(self, v):
        self.val.setText(f"{v} %")
        self.valueChanged.emit(v)

    def value(self) -> int:
        return self.slider.value()

    def setValue(self, v: int):
        self.slider.setValue(int(v))


class LedStrip(QWidget):
    """Aperçu animé de l'effet global : une rangée de LEDs."""

    def __init__(self, params_fn, parent=None):
        super().__init__(parent)
        self.params_fn = params_fn
        self.count = 28
        self.setMinimumHeight(86)
        self.t0 = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)

    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(40)          # 25 images/s, seulement quand on la voit

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _):
        p = self.params_fn()
        t = time.monotonic() - self.t0
        frame = effect_frame(p["effect"], p["colors"], p["speed"], p["brightness"],
                             self.count, t)
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        qp.setPen(Qt.NoPen)
        qp.setBrush(DEEP)
        qp.setPen(QColor(255, 255, 255, 22))
        qp.drawRoundedRect(r, 14, 14)
        qp.setPen(Qt.NoPen)
        step = r.width() / self.count
        cy = r.center().y()
        rad = min(step * 0.28, 9)
        for i, (cr, cg, cb) in enumerate(frame):
            cx = r.left() + step * (i + 0.5)
            glow = QRadialGradient(QPointF(cx, cy), rad * 3.2)
            glow.setColorAt(0, QColor(cr, cg, cb, 150))
            glow.setColorAt(1, QColor(cr, cg, cb, 0))
            qp.setBrush(glow)
            qp.drawEllipse(QPointF(cx, cy), rad * 3.2, rad * 3.2)
            qp.setBrush(QColor(max(cr, 28), max(cg, 30), max(cb, 34)))
            qp.drawEllipse(QPointF(cx, cy), rad, rad)
        qp.end()


class FlowLayout(QLayout):
    """Disposition en lignes qui passe à la ligne, pour les pastilles de mode."""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._layout(QRectF(0, 0, w, 0).toRect(), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        from PySide6.QtCore import QSize
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        return size

    def _layout(self, rect, test):
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            nx = x + hint.width() + self._sp
            if nx - self._sp > rect.right() and line > 0:
                x, y = rect.x(), y + line + self._sp
                nx = x + hint.width() + self._sp
                line = 0
            if not test:
                from PySide6.QtCore import QRect
                it.setGeometry(QRect(x, y, hint.width(), hint.height()))
            x, line = nx, max(line, hint.height())
        return y + line - rect.y()


ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
SECTION_ICONS = {
    "Effet": "\ue790", "Appareils concernés": "\ue772", "Mode matériel": "\ue706",
    "Couleur rapide": "\ue790", "Zones et prises": "\ue772", "Média": "\ue8b9",
    "Texte": "\ue8d2", "Réglages du média": "\ue713", "Envoi vers l'écran": "\ue898",
    "Animations Gigabyte": "\ue768", "Statistiques du GPU": "\ue9d9",
    "Si l'écran se fige": "\ue946",
}


def glyph_icon(glyph: str, color: str = TEAL, size: int = 18) -> QIcon:
    """Icône dessinée à partir de la police d'icônes de Windows."""
    from PySide6.QtGui import QFont
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.Antialiasing)
    f = QFont(ICON_FONTS[0])
    f.setFamilies(list(ICON_FONTS))
    f.setPixelSize(int(size * 1.5))
    qp.setFont(f)
    qp.setPen(QColor(color))
    qp.drawText(pm.rect(), Qt.AlignCenter, glyph)
    qp.end()
    return QIcon(pm)


class IconTile(QWidget):
    """Pastille carrée avec une icône et une lueur, façon tableau de bord."""

    def __init__(self, glyph: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.setFixedSize(34, 34)

    def paintEvent(self, _):
        from PySide6.QtGui import QFont, QLinearGradient, QPen
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        bg = QLinearGradient(0, 0, 0, r.height())
        bg.setColorAt(0, QColor(40, 34, 70, 220))
        bg.setColorAt(1, QColor(14, 12, 26, 220))
        qp.setBrush(bg)
        edge = QLinearGradient(0, 0, r.width(), r.height())
        edge.setColorAt(0, QColor(143, 227, 218, 110))
        edge.setColorAt(1, QColor(195, 166, 240, 60))
        qp.setPen(QPen(edge, 1))
        qp.drawRoundedRect(r, 10, 10)
        glow = QRadialGradient(QPointF(r.center().x(), r.bottom()), r.width() * 0.7)
        glow.setColorAt(0, QColor(143, 227, 218, 70))
        glow.setColorAt(1, QColor(143, 227, 218, 0))
        qp.setPen(Qt.NoPen)
        qp.setBrush(glow)
        qp.drawRoundedRect(r, 10, 10)
        f = QFont(ICON_FONTS[0])
        f.setFamilies(list(ICON_FONTS))
        f.setPixelSize(16)
        qp.setFont(f)
        qp.setPen(QColor(TEAL))
        qp.drawText(self.rect(), Qt.AlignCenter, self.glyph)
        qp.end()


class GlowCard(QFrame):
    """Carte translucide : au survol, le liseré s'illumine et un halo suit le curseur."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.spot = None
        self.hover = False

    def set_spot(self, pos):
        self.spot = pos
        self.update()

    def enterEvent(self, e):
        self.hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.hover = False
        self.spot = None
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _):
        from PySide6.QtGui import QLinearGradient, QPen
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        qp.setPen(Qt.NoPen)
        qp.setBrush(QColor(255, 255, 255, 9 if not self.hover else 13))
        qp.drawRoundedRect(r, 16, 16)
        if self.hover and self.spot is not None:
            k = min(1.0, max(0.0, self.spot.x() / max(1.0, r.width())))
            c = QColor.fromRgbF(0.56 + 0.2 * k, 0.89 - 0.24 * k, 0.85 + 0.09 * k)
            g = QRadialGradient(QPointF(self.spot), 260)
            c.setAlpha(46)
            g.setColorAt(0, c)
            c.setAlpha(0)
            g.setColorAt(1, c)
            qp.setBrush(g)
            qp.drawRoundedRect(r, 16, 16)
        if self.hover:
            edge = QLinearGradient(0, 0, r.width(), r.height())
            edge.setColorAt(0, QColor(143, 227, 218, 140))
            edge.setColorAt(0.5, QColor(127, 139, 234, 90))
            edge.setColorAt(1, QColor(195, 166, 240, 130))
            qp.setPen(QPen(edge, 1))
        else:
            qp.setPen(QColor(255, 255, 255, 20))
        qp.setBrush(Qt.NoBrush)
        qp.drawRoundedRect(r, 16, 16)
        qp.end()


class OverviewTile(GlowCard):
    """Tuile de tableau de bord : pastille d'icône, titre coloré, valeur et détail."""

    def __init__(self, glyph: str, title: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(8)
        lay.addWidget(IconTile(glyph))
        t = QLabel(title)
        t.setObjectName("tileTitle")
        self.value = QLabel("—")
        self.value.setObjectName("tileValue")
        self.detail = QLabel("")
        self.detail.setObjectName("hint")
        self.detail.setWordWrap(True)
        for w in (t, self.value, self.detail):
            lay.addWidget(w)
        lay.addStretch(1)
        self.setMinimumHeight(150)

    def set(self, value: str, detail: str = ""):
        self.value.setText(value)
        self.detail.setText(detail)


def section(title: str, hint: str | None = None):
    box = GlowCard()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(20, 16, 20, 18)
    lay.setSpacing(10)
    head = QHBoxLayout()
    head.setSpacing(12)
    glyph = SECTION_ICONS.get(title)
    if glyph:
        head.addWidget(IconTile(glyph), 0, Qt.AlignTop)
    tcol = QVBoxLayout()
    tcol.setSpacing(3)
    t = QLabel(title)
    t.setObjectName("sectionTitle")
    tcol.addWidget(t)
    if hint:
        h = QLabel(hint)
        h.setObjectName("hint")
        h.setWordWrap(True)
        tcol.addWidget(h)
    head.addLayout(tcol, 1)
    lay.addLayout(head)
    return box, lay


def scroll_page(inner: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setWidget(inner)
    return sa


# --------------------------------------------------------------------------
# Assistant de détection d'une prise ARGB
# --------------------------------------------------------------------------

class ZoneDetectDialog(QDialog):
    def __init__(self, win, dev, zone_index, parent=None):
        super().__init__(parent)
        self.win, self.dev, self.zi = win, dev, zone_index
        self.zone = dev.zones[zone_index]
        self.setWindowTitle(f"Détecter : {self.zone.name}")
        self.setMinimumWidth(460)
        self.test_size = min(60, zone_max(self.zone))

        lay = QVBoxLayout(self)
        intro = QLabel(
            "Une prise ARGB ne signale pas ce qui y est branché. L'assistant allume "
            f"jusqu'à {self.test_size} LEDs sur « {self.zone.name} » : regarde ton PC.")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        self.blink_btn = QPushButton("Faire clignoter la prise")
        self.blink_btn.clicked.connect(self.blink)
        lay.addWidget(self.blink_btn)

        q = QLabel("Quelque chose s'est allumé ?")
        q.setObjectName("sectionTitle")
        lay.addWidget(q)
        row = QHBoxLayout()
        self.none_btn = QPushButton("Non, rien n'est branché")
        self.none_btn.clicked.connect(self.nothing)
        self.yes_btn = QPushButton("Oui, compter les LEDs")
        self.yes_btn.setObjectName("primary")
        self.yes_btn.clicked.connect(self.show_count)
        row.addWidget(self.none_btn)
        row.addWidget(self.yes_btn)
        lay.addLayout(row)

        self.count_box = QFrame()
        cl = QVBoxLayout(self.count_box)
        cl.setContentsMargins(0, 8, 0, 0)
        expl = QLabel(
            "Les LEDs comptées s'allument en bleu, la dernière en blanc. Augmente le "
            "nombre jusqu'à ce que la dernière LED physique soit blanche, puis valide.")
        expl.setWordWrap(True)
        expl.setObjectName("hint")
        cl.addWidget(expl)
        sr = QHBoxLayout()
        self.spin = QSpinBox()
        self.spin.setRange(1, self.test_size)
        self.spin.setValue(min(8, self.test_size))
        self.spin.valueChanged.connect(self.paint_count)
        sr.addWidget(QLabel("Nombre de LEDs"))
        sr.addWidget(self.spin)
        sr.addStretch(1)
        cl.addLayout(sr)
        self.ok_btn = QPushButton("Valider ce nombre")
        self.ok_btn.setObjectName("primary")
        self.ok_btn.clicked.connect(self.validate)
        cl.addWidget(self.ok_btn)
        self.count_box.hide()
        lay.addWidget(self.count_box)

        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        self._prepare()

    def _zone(self):
        return self.dev.zones[self.zi]

    def _prepare(self):
        try:
            self.win.engine.stop()
            self.dev.set_custom_mode()
            self._zone().resize(self.test_size)
            self.win.backend.refresh_device(self.dev)
        except Exception as exc:
            self.status.setText(f"Impossible de préparer la prise : {exc}")

    def _fill(self, colors):
        z = self._zone()
        n = len(z.leds)
        colors = (colors + [RGBColor(0, 0, 0)] * n)[:n]
        z.set_colors(colors)

    def blink(self):
        try:
            for _ in range(3):
                self._fill([RGBColor(255, 255, 255)] * self.test_size)
                QApplication.processEvents()
                time.sleep(0.35)
                self._fill([])
                QApplication.processEvents()
                time.sleep(0.25)
            self._fill([RGBColor(255, 255, 255)] * self.test_size)
            self.status.setText("La prise est allumée en blanc.")
        except Exception as exc:
            self.status.setText(f"Erreur : {exc}")

    def show_count(self):
        self.count_box.show()
        self.paint_count(self.spin.value())

    def paint_count(self, n):
        cols = [RGBColor(40, 120, 255)] * (n - 1) + [RGBColor(255, 255, 255)]
        try:
            self._fill(cols)
        except Exception as exc:
            self.status.setText(f"Erreur : {exc}")

    def _set_size(self, n):
        self._zone().resize(n)
        self.win.backend.refresh_device(self.dev)
        sizes = dict(self.win.cfg["zone_sizes"])
        sizes[zone_key(self.dev, self._zone())] = n
        self.win.cfg["zone_sizes"] = sizes

    def nothing(self):
        try:
            self._fill([])
            self._set_size(0)
            self.accept()
        except Exception as exc:
            self.status.setText(f"Erreur : {exc}")

    def validate(self):
        try:
            self._set_size(self.spin.value())
            self.accept()
        except Exception as exc:
            self.status.setText(f"Erreur : {exc}")


# --------------------------------------------------------------------------
# Page « Tout l'éclairage »
# --------------------------------------------------------------------------

class GlobalPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.color_buttons = []
        self.target_boxes = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)

        title = QLabel("Tout l'éclairage")
        title.setObjectName("pageTitle")
        lay.addWidget(title)
        sub = QLabel("Un seul effet, synchronisé sur les appareils choisis.")
        sub.setObjectName("hint")
        lay.addWidget(sub)

        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        self.tile_hw = OverviewTile("\ue772", "Matériel")
        self.tile_fx = OverviewTile("\ue790", "Effet")
        self.tile_lcd = OverviewTile("\ue7f4", "Écran LCD")
        for t in (self.tile_hw, self.tile_fx, self.tile_lcd):
            tiles.addWidget(t, 1)
        lay.addLayout(tiles)

        self.strip = LedStrip(self.params)
        lay.addWidget(self.strip)

        box, bl = section("Effet")
        self.effect = QComboBox()
        for key, label, _ in EFFECTS:
            self.effect.addItem(label, key)
        self.effect.currentIndexChanged.connect(self._effect_changed)
        bl.addWidget(self.effect)

        self.colors_row = QHBoxLayout()
        self.colors_row.setSpacing(8)
        defaults = ["#3E8FCB", "#E0457B", "#F2B134", "#43C59E"]
        for c in defaults:
            b = ColorButton(c)
            b.colorChanged.connect(self._color_changed)
            self.color_buttons.append(b)
            self.colors_row.addWidget(b)
        self.ncolors = QSpinBox()
        self.ncolors.setRange(2, 4)
        self.ncolors.setValue(3)
        self.ncolors.setPrefix("Couleurs : ")
        self.ncolors.valueChanged.connect(self._effect_changed)
        self.colors_row.addWidget(self.ncolors)
        self.colors_row.addStretch(1)
        copy_btn = QPushButton("Copier le code couleur")
        copy_btn.setToolTip("Pour reporter la même couleur dans le Web Driver du clavier")
        copy_btn.clicked.connect(self.copy_color)
        self.colors_row.addWidget(copy_btn)
        bl.addLayout(self.colors_row)

        form = QFormLayout()
        self.speed = PercentSlider("Lent", "Rapide", 35)
        self.bright = PercentSlider("Sombre", "Vif", 100)
        form.addRow("Vitesse", self.speed)
        form.addRow("Luminosité", self.bright)
        bl.addLayout(form)
        lay.addWidget(box)

        tbox, self.tl = section(
            "Appareils concernés",
            "Les effets animés tournent tant que l'appli est ouverte. Pour un éclairage "
            "qui reste sans l'appli, utilise les modes matériels de chaque appareil.")
        self.targets_holder = QVBoxLayout()
        self.tl.addLayout(self.targets_holder)
        lay.addWidget(tbox)

        row = QHBoxLayout()
        self.run_btn = QPushButton("Appliquer l'effet")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self.run)
        self.stop_btn = QPushButton("Arrêter l'animation")
        self.stop_btn.clicked.connect(self.stop)
        row.addWidget(self.run_btn)
        row.addWidget(self.stop_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        self._effect_changed()

    # --- état ---
    def effect_key(self):
        return self.effect.currentData()

    def params(self):
        key = self.effect_key()
        n = dict((k, n) for k, _, n in EFFECTS)[key]
        if key == "fade":
            n = self.ncolors.value()
        cols = [b.color() for b in self.color_buttons[:max(n, 1)]]
        return {
            "effect": key,
            "colors": [(c.red(), c.green(), c.blue()) for c in cols],
            "speed": self.speed.value(),
            "brightness": self.bright.value(),
        }

    def set_params(self, p):
        i = self.effect.findData(p.get("effect", "static"))
        if i >= 0:
            self.effect.setCurrentIndex(i)
        for b, c in zip(self.color_buttons, p.get("colors", [])):
            b.setColor(QColor(*c))
        if p.get("effect") == "fade":
            self.ncolors.setValue(max(2, len(p.get("colors", [])) or 2))
        self.speed.setValue(p.get("speed", 35))
        self.bright.setValue(p.get("brightness", 100))
        self._effect_changed()

    def _effect_changed(self, *_):
        key = self.effect_key()
        if hasattr(self, "tile_fx"):
            self.refresh_tiles()
        n = dict((k, n) for k, _, n in EFFECTS)[key]
        if key == "fade":
            n = self.ncolors.value()
        for i, b in enumerate(self.color_buttons):
            b.setVisible(i < n)
        self.ncolors.setVisible(key == "fade")
        static = key in ("static", "off")
        self.speed.setEnabled(not static)
        self._color_changed()

    def _color_changed(self, *_):
        self.win.set_accent(self.color_buttons[0].color())

    def copy_color(self):
        c = self.color_buttons[0].color()
        text = f"{c.name().upper()}  (R {c.red()}, V {c.green()}, B {c.blue()})"
        QApplication.clipboard().setText(c.name().upper())
        self.win.notify(f"Copié : {text}")

    def rebuild_targets(self, devices):
        while self.targets_holder.count():
            item = self.targets_holder.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.target_boxes = {}
        if not devices:
            lab = QLabel("Aucun appareil détecté pour l'instant.")
            lab.setObjectName("hint")
            self.targets_holder.addWidget(lab)
            return
        for dev in devices:
            n = len(dev.leds)
            text = f"{dev.name}  ({n} LED{'s' if n > 1 else ''})"
            cb = QCheckBox(text)
            if n == 0:
                cb.setEnabled(False)
                cb.setText(f"{dev.name}  (aucune LED configurée)")
            elif is_gpu(dev):
                cb.setChecked(bool(self.win.cfg["gpu_in_effects"]))
                cb.setToolTip("Désactivé par défaut : écrire en continu sur le GPU peut "
                              "gêner l'écran LCD. Modifiable dans Réglages.")
            else:
                cb.setChecked(True)
            self.target_boxes[dev.name] = cb
            self.targets_holder.addWidget(cb)

    def refresh_tiles(self):
        devs = self.win.backend.devices
        if devs:
            leds = sum(len(d.leds) for d in devs)
            self.tile_hw.set(f"{len(devs)} appareil{'s' if len(devs) > 1 else ''}",
                             f"{leds} LEDs pilotées via OpenRGB")
        else:
            self.tile_hw.set("Hors ligne", "En attente du serveur OpenRGB")
        label = dict((k, l) for k, l, _ in EFFECTS).get(self.effect_key(), "")
        eng = self.win.engine
        if eng.running:
            self.tile_fx.set(label, "Animation en cours")
        elif eng.hw_devices:
            self.tile_fx.set(label, "Mode intégré : " + ", ".join(
                short_name(n) for n in eng.hw_devices))
        else:
            self.tile_fx.set(label, "Prêt à appliquer")
        cfg = self.win.cfg.data
        if cfg.get("overlay_enabled"):
            n = len(cfg.get("overlay_widgets", []))
            self.tile_lcd.set("Statistiques", f"{n} valeur{'s' if n > 1 else ''} en défilement")
        elif cfg.get("lcd_last_mode") is not None:
            self.tile_lcd.set("Média affiché", "Image ou GIF envoyé par Luminescent")
        else:
            self.tile_lcd.set("Par défaut", "Animation d'origine de l'écran")

    def selected_devices(self):
        return [d for d in self.win.backend.devices
                if self.target_boxes.get(d.name) and self.target_boxes[d.name].isChecked()]

    def run(self):
        devs = self.selected_devices()
        if not devs:
            self.win.notify("Coche au moins un appareil.")
            return
        if self.win.writes_blocked():
            return
        self.win.engine.start(devs, self.params(), self.win.cfg["fps"],
                              hw_first=self.win.cfg.data.get("hw_effects", True))
        key = self.effect_key()
        hw = self.win.engine.hw_devices
        if key in ("static", "off"):
            self.win.notify("Effet appliqué.")
        elif hw and not self.win.engine.running:
            self.win.notify("Effet appliqué avec les modes intégrés du matériel : "
                            + ", ".join(hw) + ".")
        elif hw:
            self.win.notify("Modes intégrés sur " + ", ".join(hw) + ", animation par "
                            "l'appli sur les autres appareils.")
        else:
            self.win.notify("Animation en cours. Elle s'arrête si tu fermes l'appli.")
        self.win.remember_state()
        self.refresh_tiles()

    def stop(self):
        self.win.engine.stop()
        self.win.notify("Animation arrêtée.")
        self.refresh_tiles()


# --------------------------------------------------------------------------
# Page d'un appareil (modes matériels + zones)
# --------------------------------------------------------------------------

class DevicePage(QWidget):
    def __init__(self, win, dev):
        super().__init__()
        self.win, self.dev = win, dev
        self.mode_colors = []
        self.zone_colors = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)

        title = QLabel(dev.name)
        title.setObjectName("pageTitle")
        title.setWordWrap(True)
        lay.addWidget(title)
        meta = getattr(dev, "metadata", None)
        bits = [TYPE_LABELS.get(type_name(dev), "Appareil")]
        for attr in ("vendor", "location", "version"):
            v = getattr(meta, attr, "") if meta else ""
            if v:
                bits.append(str(v))
        info = QLabel("  ·  ".join(bits))
        info.setObjectName("hint")
        info.setWordWrap(True)
        lay.addWidget(info)

        mbox, ml = section("Mode matériel",
                           "Géré par l'appareil lui-même. Une fois enregistré, il reste "
                           "actif sans l'appli.")
        self.mode_combo = QComboBox()
        for m in dev.modes:
            self.mode_combo.addItem(m.name)
        active = getattr(dev, "active_mode", 0) or 0
        if 0 <= active < len(dev.modes):
            self.mode_combo.setCurrentIndex(active)
        self.mode_combo.currentIndexChanged.connect(self._build_mode_controls)
        self.mode_combo.hide()            # piloté par les pastilles ci-dessous
        ml.addWidget(self.mode_combo)
        pills = QWidget()
        self.pill_flow = FlowLayout(pills)
        self.pills = []
        from PySide6.QtWidgets import QButtonGroup
        self.pill_group = QButtonGroup(self)
        self.pill_group.setExclusive(True)
        for i, m in enumerate(dev.modes):
            b = QPushButton(m.name)
            b.setObjectName("pill")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(i == self.mode_combo.currentIndex())
            b.clicked.connect(lambda _=False, i=i: self.mode_combo.setCurrentIndex(i))
            self.pill_group.addButton(b)
            self.pill_flow.addWidget(b)
            self.pills.append(b)
        ml.addWidget(pills)
        self.mode_area = QVBoxLayout()
        ml.addLayout(self.mode_area)
        row = QHBoxLayout()
        self.apply_btn = QPushButton("Appliquer le mode")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self.apply_mode)
        self.save_btn = QPushButton("Enregistrer dans l'appareil")
        self.save_btn.clicked.connect(self.save_mode)
        row.addWidget(self.apply_btn)
        row.addWidget(self.save_btn)
        row.addStretch(1)
        ml.addLayout(row)
        self.save_hint = QLabel("")
        self.save_hint.setObjectName("hint")
        self.save_hint.setWordWrap(True)
        ml.addWidget(self.save_hint)
        lay.addWidget(mbox)

        qbox, ql = section("Couleur rapide",
                           "Une couleur unie sur tout l'appareil, appliquée en direct "
                           "pendant que tu choisis. Pour la garder sans l'appli, choisis "
                           "ensuite le mode Static et enregistre-le dans l'appareil.")
        qrow = QHBoxLayout()
        self.quick = ColorPicker("#8FE3DA")
        self.quick.setMaximumWidth(380)
        qrow.addWidget(self.quick)
        qside = QVBoxLayout()
        self.live = QCheckBox("Appliquer en direct")
        self.live.setChecked(True)
        qside.addWidget(self.live)
        qapply = QPushButton("Appliquer cette couleur")
        qapply.setObjectName("primary")
        qapply.clicked.connect(lambda: self._push_quick(force=True))
        qside.addWidget(qapply)
        qside.addStretch(1)
        qrow.addLayout(qside)
        qrow.addStretch(1)
        ql.addLayout(qrow)
        lay.addWidget(qbox)
        self._quick_pending = None
        self._quick_timer = QTimer(self)
        self._quick_timer.setSingleShot(True)
        self._quick_timer.timeout.connect(self._push_quick)
        self._direct_ready = False
        self.quick.colorChanged.connect(self._quick_changed)
        self._zone_timer = QTimer(self)
        self._zone_timer.setSingleShot(True)
        self._zone_timer.timeout.connect(self._push_zones)

        zbox, self.zl = section("Zones et prises")
        self.zone_grid = QGridLayout()
        self.zone_grid.setHorizontalSpacing(12)
        self.zone_grid.setVerticalSpacing(8)
        self.zl.addLayout(self.zone_grid)
        lay.addWidget(zbox)
        lay.addStretch(1)

        self._build_mode_controls()
        self._build_zones()

    # --- modes ---
    def current_mode(self):
        i = self.mode_combo.currentIndex()
        return self.dev.modes[i] if 0 <= i < len(self.dev.modes) else None

    def _clear(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear(item.layout())

    def _build_mode_controls(self, *_):
        i = self.mode_combo.currentIndex()
        for j, b in enumerate(getattr(self, "pills", [])):
            b.setChecked(j == i)
        self._clear(self.mode_area)
        self.mode_colors = []
        self.speed = self.bright = self.direction = self.random_box = None
        m = self.current_mode()
        if m is None:
            return
        fl = mode_flags(m)
        form = QFormLayout()

        if fl & F_SPEED:
            smin, smax = m.speed_min, m.speed_max
            self.speed = PercentSlider("Lent", "Rapide",
                                       pct_from_value(m.speed, smin, smax))
            form.addRow("Vitesse", self.speed)
        if fl & F_BRIGHT:
            bmin = getattr(m, "brightness_min", 0)
            bmax = getattr(m, "brightness_max", 100)
            bcur = getattr(m, "brightness", bmax)
            self.bright = PercentSlider("Sombre", "Vif", pct_from_value(bcur, bmin, bmax))
            form.addRow("Luminosité", self.bright)
        dirs = []
        for flag, opts in DIRECTIONS.items():
            if fl & flag:
                dirs += opts
        if dirs:
            self.direction = QComboBox()
            for v, label in dirs:
                self.direction.addItem(label, v)
            i = self.direction.findData(int(getattr(m, "direction", 0) or 0))
            if i >= 0:
                self.direction.setCurrentIndex(i)
            form.addRow("Sens", self.direction)
        self.mode_area.addLayout(form)

        if fl & F_MODE_COLOR:
            cmin = max(1, int(getattr(m, "colors_min", 1) or 1))
            cmax = max(cmin, int(getattr(m, "colors_max", 1) or 1))
            existing = list(getattr(m, "colors", []) or [])
            n = max(cmin, min(len(existing) or cmin, cmax, 8))
            row = QHBoxLayout()
            row.addWidget(QLabel("Couleurs"))
            for i in range(n):
                c = rgb_to_qcolor(existing[i]) if i < len(existing) else QColor("#ffffff")
                b = ColorButton(c.name())
                self.mode_colors.append(b)
                row.addWidget(b)
            row.addStretch(1)
            self.mode_area.addLayout(row)
        if fl & F_RANDOM:
            self.random_box = QCheckBox("Couleurs aléatoires")
            self.random_box.setChecked(int(getattr(m, "color_mode", 0) or 0) == COLOR_RANDOM)
            self.mode_area.addWidget(self.random_box)
        if fl & F_PER_LED:
            lab = QLabel("Ce mode se règle zone par zone, juste en dessous.")
            lab.setObjectName("hint")
            self.mode_area.addWidget(lab)
        if not fl & (F_SPEED | F_BRIGHT | F_MODE_COLOR | F_RANDOM | F_PER_LED) and not dirs:
            lab = QLabel("Ce mode n'a pas de réglage.")
            lab.setObjectName("hint")
            self.mode_area.addWidget(lab)

        self.save_btn.setEnabled(bool(fl & F_MANUAL_SAVE))
        if fl & F_AUTO_SAVE:
            self.save_hint.setText("L'appareil enregistre ce mode tout seul.")
        elif fl & F_MANUAL_SAVE:
            self.save_hint.setText("Clique sur « Enregistrer dans l'appareil » pour le "
                                   "garder après un redémarrage.")
        else:
            self.save_hint.setText("Cet appareil ne peut pas mémoriser ce mode : "
                                   "il revient à son effet d'usine sans logiciel.")
        for b in self.zone_colors.values():
            b.setEnabled(bool(fl & F_PER_LED))

    def _fill_mode(self, m):
        fl = mode_flags(m)
        if self.speed is not None:
            m.speed = value_from_pct(self.speed.value(), m.speed_min, m.speed_max)
        if self.bright is not None:
            m.brightness = value_from_pct(self.bright.value(),
                                          getattr(m, "brightness_min", 0),
                                          getattr(m, "brightness_max", 100))
        if self.direction is not None:
            m.direction = enum_or_int(ModeDirections, self.direction.currentData())
        if self.random_box is not None and self.random_box.isChecked():
            m.color_mode = enum_or_int(ModeColors, COLOR_RANDOM)
        elif self.mode_colors:
            m.color_mode = enum_or_int(ModeColors, COLOR_MODE_SPECIFIC)
            m.colors = [qcolor_to_rgb(b.color()) for b in self.mode_colors]
        elif fl & F_PER_LED:
            m.color_mode = enum_or_int(ModeColors, COLOR_PER_LED)
        return m

    def apply_mode(self):
        m = self.current_mode()
        if m is None:
            return
        self.win.engine_release(self.dev)
        try:
            self.dev.set_mode(self._fill_mode(m))
            self._direct_ready = False
            if mode_flags(m) & F_PER_LED:
                for zi, b in self.zone_colors.items():
                    if len(self.dev.zones[zi].leds):
                        self.dev.zones[zi].set_color(qcolor_to_rgb(b.color()))
            self.win.notify(f"Mode « {m.name} » appliqué sur {self.dev.name}.")
            self.win.remember_state()
        except Exception as exc:
            self.win.notify(f"Échec : {exc}", error=True)

    def save_mode(self):
        m = self.current_mode()
        if m is None:
            return
        try:
            self.apply_mode()
            fn = getattr(self.dev, "save_mode", None)
            if callable(fn):
                try:
                    fn(m)
                except TypeError:
                    fn()
                self.win.notify(f"Mode « {m.name} » enregistré dans {self.dev.name}.")
            else:
                self.win.notify("Ta version d'openrgb-python ne sait pas enregistrer.",
                                error=True)
        except Exception as exc:
            self.win.notify(f"Échec de l'enregistrement : {exc}", error=True)

    # --- couleur rapide ---
    def _quick_changed(self, c):
        if self.live.isChecked() and not self._quick_timer.isActive():
            self._quick_timer.start(70)   # au plus ~14 envois par seconde

    def _push_quick(self, force=False):
        if not (self.live.isChecked() or force) or not len(self.dev.leds):
            return
        c = self.quick.color()
        for b in self.zone_colors.values():       # les zones affichent la même couleur
            b.setColor(c)
        self._push_colors([qcolor_to_rgb(c)] * len(self.dev.leds))

    def _zone_changed(self, *_):
        if not self._zone_timer.isActive():
            self._zone_timer.start(70)

    def _push_zones(self):
        """Envoie toutes les zones d'un coup (une seule écriture), chacune à sa couleur."""
        colors = []
        for zi, z in enumerate(self.dev.zones):
            b = self.zone_colors.get(zi)
            c = qcolor_to_rgb(b.color()) if b is not None else RGBColor(0, 0, 0)
            colors += [c] * len(z.leds)
        if colors:
            self._push_colors(colors)

    def _push_colors(self, colors):
        if self.win.writes_blocked():
            return
        try:
            self.win.engine_release(self.dev)
            if not self._direct_ready:
                self.dev.set_custom_mode()
                self._direct_ready = True
            self.dev.set_colors(colors, fast=True)
            self.win.remember_state()
        except Exception as exc:
            self._direct_ready = False
            self.win.notify(f"Couleur non appliquée : {exc}", error=True)

    # --- zones ---
    def _build_zones(self):
        self._clear(self.zone_grid)
        self.zone_colors = {}
        if single_color_device(self.dev):
            lab = QLabel("Toute la carte")
            self.zone_grid.addWidget(lab, 0, 0)
            n = len(self.dev.leds)
            cur = rgb_to_qcolor(self.dev.colors[-1]) if getattr(self.dev, "colors", None) \
                else QColor("#ffffff")
            cb = ColorButton(cur.name())
            cb.setToolTip("Couleur de toutes les LEDs de la carte, appliquée en direct")
            cb.colorChanged.connect(lambda c: (self.quick.setColor(c, emit=False),
                                               self._push_colors([qcolor_to_rgb(c)] * n)))
            self.zone_grid.addWidget(cb, 0, 1)
            info = QLabel("Ta carte n'accepte qu'une couleur pour toutes ses LEDs "
                          "(ventilateurs, tranche et logos) : les zones séparées "
                          "arriveront avec le contrôle natif du GPU.")
            info.setObjectName("hint")
            info.setWordWrap(True)
            self.zone_grid.addWidget(info, 1, 0, 1, 4)
            return
        heads = ["Zone", "État", "Couleur", "LEDs"]
        for col, h in enumerate(heads):
            lab = QLabel(h)
            lab.setObjectName("colHead")
            self.zone_grid.addWidget(lab, 0, col)
        per_led = bool(mode_flags(self.current_mode()) & F_PER_LED) \
            if self.current_mode() else False
        for zi, z in enumerate(self.dev.zones):
            r = zi + 1
            n = len(z.leds)
            name = QLabel(z.name)
            self.zone_grid.addWidget(name, r, 0)
            state = QLabel()
            if n:
                state.setText(f"● {n} LED{'s' if n > 1 else ''}")
                state.setStyleSheet("color: #7FE3B8;")
            else:
                state.setText("○ rien de configuré")
                state.setStyleSheet(f"color: {STEEL};")
            self.zone_grid.addWidget(state, r, 1)
            cur = rgb_to_qcolor(z.colors[0]) if getattr(z, "colors", None) else QColor("#ffffff")
            cb = ColorButton(cur.name())
            cb.setEnabled(n > 0)
            cb.setToolTip("Couleur de cette zone, appliquée en direct")
            cb.colorChanged.connect(self._zone_changed)
            self.zone_colors[zi] = cb
            self.zone_grid.addWidget(cb, r, 2)
            if zone_is_resizable(self.dev, z):
                w = QWidget()
                hl = QHBoxLayout(w)
                hl.setContentsMargins(0, 0, 0, 0)
                spin = QSpinBox()
                spin.setRange(0, zone_max(z))
                spin.setValue(n)
                set_btn = QPushButton("Appliquer")
                set_btn.clicked.connect(lambda _=False, i=zi, s=spin: self.resize_zone(i, s.value()))
                det_btn = QPushButton("Détecter…")
                det_btn.clicked.connect(lambda _=False, i=zi: self.detect_zone(i))
                hl.addWidget(spin)
                hl.addWidget(set_btn)
                hl.addWidget(det_btn)
                self.zone_grid.addWidget(w, r, 3)
            else:
                fixed = QLabel("fixe")
                fixed.setObjectName("hint")
                self.zone_grid.addWidget(fixed, r, 3)

    def resize_zone(self, zi, n):
        try:
            self.win.engine_release(self.dev)
            z = self.dev.zones[zi]
            z.resize(n)
            self.win.backend.refresh_device(self.dev)
            sizes = dict(self.win.cfg["zone_sizes"])
            sizes[zone_key(self.dev, self.dev.zones[zi])] = n
            self.win.cfg["zone_sizes"] = sizes
            self.win.notify(f"{z.name} : {n} LEDs.")
            self.win.reload_ui(keep=self.dev.name)
        except Exception as exc:
            self.win.notify(f"Échec du redimensionnement : {exc}", error=True)

    def detect_zone(self, zi):
        dlg = ZoneDetectDialog(self.win, self.dev, zi, self)
        dlg.exec()
        self.win.reload_ui(keep=self.dev.name)


# --------------------------------------------------------------------------
# Page « Écran LCD »
# --------------------------------------------------------------------------

class DragPreview(QLabel):
    """Aperçu de l'écran : glisser pour déplacer, molette pour redimensionner."""
    dragged = Signal(float, float)   # déplacement en pixels de l'écran LCD
    zoomed = Signal(int)             # pas de molette (+1 / -1)
    released = Signal()

    def __init__(self, scale, parent=None):
        super().__init__(parent)
        self.scale = scale
        self.movable = False
        self._last = None

    def mousePressEvent(self, e):
        if self.movable and e.button() == Qt.LeftButton:
            self._last = e.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self.movable and self._last is not None:
            d = e.position() - self._last
            self._last = e.position()
            self.dragged.emit(d.x() / self.scale, d.y() / self.scale)

    def mouseReleaseEvent(self, e):
        if self._last is not None:
            self._last = None
            self.setCursor(Qt.OpenHandCursor if self.movable else Qt.ArrowCursor)
            self.released.emit()

    def wheelEvent(self, e):
        if self.movable:
            self.zoomed.emit(1 if e.angleDelta().y() > 0 else -1)
            e.accept()

    def set_movable(self, on):
        self.movable = on
        self.setCursor(Qt.OpenHandCursor if on else Qt.ArrowCursor)
        self.setToolTip("Glisse pour déplacer, molette pour redimensionner" if on else "")


class LcdPage(QWidget):
    PREVIEW_SCALE = 1.5

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.src_path = ""
        self.src_frames, self.src_durations = [], []
        self.frames, self.durations, self.pixmaps = [], [], []
        self._show_mock = False
        self.frame_i = 0
        self.saved_path = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)
        title = QLabel("Écran LCD")
        title.setObjectName("pageTitle")
        lay.addWidget(title)
        sub = QLabel("Prépare une image ou un GIF au format exact de l'écran de la carte "
                     "graphique, puis envoie-le sans conflit avec l'éclairage.")
        sub.setObjectName("hint")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        if Image is None:
            warn = QLabel("Le module Pillow manque. Relance installer.bat pour l'ajouter.")
            warn.setStyleSheet("color: #F38BA0;")
            lay.addWidget(warn)

        # --- média et aperçu ---
        mbox, ml = section("Média")
        row = QHBoxLayout()
        pick = QPushButton("Choisir une image ou un GIF…")
        pick.setObjectName("primary")
        pick.clicked.connect(self.pick_file)
        pick.setEnabled(Image is not None)
        self.file_label = QLabel("Aucun fichier choisi.")
        self.file_label.setObjectName("hint")
        row.addWidget(pick)
        row.addWidget(self.file_label, 1)
        ml.addLayout(row)
        self.preview = DragPreview(self.PREVIEW_SCALE)
        self.preview.setText("L'aperçu apparaîtra ici, à l'échelle de l'écran.")
        self.preview.dragged.connect(self._drag)
        self.preview.zoomed.connect(self._zoom)
        self.preview.released.connect(lambda: self.debounce.start(150))
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setFixedSize(int(LCD_W * self.PREVIEW_SCALE),
                                  int(LCD_H * self.PREVIEW_SCALE))
        self.preview.setStyleSheet(f"background: rgba(8, 6, 14, 0.75); color: {STEEL};"
                                   " border: 1px solid rgba(255,255,255,0.08);"
                                   " border-radius: 10px;")
        ml.addWidget(self.preview)
        irow = QHBoxLayout()
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setObjectName("mono")
        irow.addWidget(self.info, 1)
        self.opt_btn = QPushButton("Optimiser automatiquement")
        self.opt_btn.setToolTip("Réduit images et couleurs jusqu'à une taille sûre "
                                f"(moins de {LCD_SAFE_BYTES // 1000} Ko)")
        self.opt_btn.clicked.connect(self.optimize)
        self.opt_btn.setEnabled(False)
        irow.addWidget(self.opt_btn, 0, Qt.AlignTop)
        ml.addLayout(irow)
        lay.addWidget(mbox)

        # --- texte ---
        tbox, tl = section("Texte", "Écris un message : il remplace le média, et tu peux "
                                    "le placer et l'envoyer comme une image.")
        self.text_edit = QLineEdit()
        self.text_edit.setPlaceholderText("Ton texte (| pour aller à la ligne)")
        tl.addWidget(self.text_edit)
        trow = QHBoxLayout()
        self.text_font = QComboBox()
        for name in TEXT_FONTS:
            self.text_font.addItem(name)
        self.text_size = QSpinBox()
        self.text_size.setRange(10, 120)
        self.text_size.setValue(52)
        self.text_size.setSuffix(" px")
        self.text_style = QComboBox()
        self.text_style.addItem("Couleur unie", "solid")
        self.text_style.addItem("Dégradé Luminescent", "grad")
        self.text_style.addItem("Dégradé animé", "anim")
        self.text_color = ColorButton(TEAL)
        trow.addWidget(self.text_font)
        trow.addWidget(self.text_size)
        trow.addWidget(self.text_style)
        trow.addWidget(self.text_color)
        trow.addStretch(1)
        tl.addLayout(trow)
        tgo = QPushButton("Créer depuis le texte")
        tgo.setObjectName("primary")
        tgo.clicked.connect(self.make_text)
        tgo.setEnabled(Image is not None)
        tl.addWidget(tgo, 0, Qt.AlignLeft)
        lay.addWidget(tbox)

        # --- réglages ---
        sbox, sl = section("Réglages du média")
        form = QFormLayout()
        self.fit = QComboBox()
        self.fit.addItem("Remplir l'écran (recadrer)", "fill")
        self.fit.addItem("Image entière (bandes noires)", "fit")
        self.fit.addItem("Libre : déplacer et redimensionner", "place")
        self.vpos = PercentSlider("Haut", "Bas", 50)
        self.scale_sl = PercentSlider("Petit", "Grand", 100)
        self.scale_sl.slider.setRange(10, 300)
        self.offset_x, self.offset_y = 0, 0
        self.bg = ColorButton("#000000")
        center = QPushButton("Recentrer")
        center.clicked.connect(self._center)
        place_row = QHBoxLayout()
        place_row.addWidget(self.bg)
        place_row.addWidget(QLabel("fond"))
        place_row.addSpacing(12)
        place_row.addWidget(center)
        place_row.addStretch(1)
        self.rotate = QCheckBox("Retourner de 180° (carte montée à l'envers)")
        self.max_frames = QSpinBox()
        self.max_frames.setRange(2, 120)
        self.max_frames.setValue(40)
        self.colors = QComboBox()
        for n in (32, 64, 128, 256):
            self.colors.addItem(f"{n} couleurs", n)
        self.colors.setCurrentIndex(1)
        self.speed = QSpinBox()
        self.speed.setRange(25, 400)
        self.speed.setSuffix(" %")
        self.speed.setValue(100)
        form.addRow("Cadrage", self.fit)
        form.addRow("Position verticale", self.vpos)
        form.addRow("Taille", self.scale_sl)
        form.addRow("", place_row)
        self._place_rows = (self.scale_sl, center, self.bg)
        form.addRow("", self.rotate)
        form.addRow("Images maximum", self.max_frames)
        form.addRow("Palette", self.colors)
        form.addRow("Vitesse de lecture", self.speed)
        sl.addLayout(form)
        tip = QLabel("Moins d'images et moins de couleurs, c'est un envoi plus court. "
                     "Le tramage est toujours désactivé : il empêche la compression.")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        sl.addWidget(tip)
        lay.addWidget(sbox)

        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.reprocess)
        for sig in (self.fit.currentIndexChanged, self.vpos.valueChanged,
                    self.rotate.toggled, self.max_frames.valueChanged,
                    self.colors.currentIndexChanged, self.speed.valueChanged,
                    self.scale_sl.valueChanged, self.bg.colorChanged):
            sig.connect(lambda *_: self.debounce.start(350))
        self.fit.currentIndexChanged.connect(self._fit_mode)
        self._fit_mode()

        # --- envoi natif ---
        ebox, el = section(
            "Envoi vers l'écran",
            "Luminescent parle directement à l'écran de la carte graphique. Pendant l'envoi, "
            "les effets animés sont mis en pause : ne lance aucun autre logiciel RGB.")
        if LP is None:
            miss = QLabel("Le module de protocole de l'écran manque. Relance installer.bat. "
                          f"Détail : {LCD_PROTO_ERROR}")
            miss.setStyleSheet("color: #F38BA0;")
            miss.setWordWrap(True)
            el.addWidget(miss)
        prow = QHBoxLayout()
        self.probe_btn = QPushButton("Vérifier l'écran")
        self.probe_btn.clicked.connect(self.probe)
        self.probe_label = QLabel("Écran pas encore vérifié.")
        self.probe_label.setObjectName("hint")
        self.probe_label.setWordWrap(True)
        prow.addWidget(self.probe_btn)
        prow.addWidget(self.probe_label, 1)
        el.addLayout(prow)
        self.remember = QCheckBox("Mémoriser dans l'écran (garde l'image après un "
                                  "redémarrage)")
        self.remember.setChecked(True)
        el.addWidget(self.remember)
        brow = QHBoxLayout()
        self.send_btn = QPushButton("Envoyer sur l'écran")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.send)
        self.show_btn = QPushButton("Réafficher mon image")
        self.show_btn.setToolTip("Au démarrage, l'écran peut alterner image et horloge : "
                                 "ceci repasse sur l'image seule, sans la renvoyer.")
        self.show_btn.clicked.connect(lambda: self.run_mode(LP.MODE_IMAGE if LP else 3,
                                                            "Image affichée."))
        self.factory_btn = QPushButton("Animation d'origine")
        self.factory_btn.clicked.connect(lambda: self.run_mode(0, "Animation d'origine "
                                                               "rétablie."))
        self.save_btn = QPushButton("Enregistrer le fichier")
        self.save_btn.clicked.connect(self.save_file)
        self.send_btn.setEnabled(False)
        self.save_btn.setEnabled(False)
        for b in (self.send_btn, self.show_btn, self.factory_btn, self.save_btn):
            brow.addWidget(b)
        brow.addStretch(1)
        el.addLayout(brow)
        self.bar = QProgressBar()
        self.bar.setTextVisible(True)
        self.bar.hide()
        el.addWidget(self.bar)
        self.bus_label = QLabel("")
        self.bus_label.setWordWrap(True)
        el.addWidget(self.bus_label)
        diag = QPushButton("Copier le diagnostic")
        diag.setToolTip("À m'envoyer si quelque chose ne marche pas")
        diag.clicked.connect(self.copy_diag)
        el.addWidget(diag, 0, Qt.AlignLeft)
        lay.addWidget(ebox)

        abox, al = section("Animations Gigabyte",
                           "Les animations intégrées à l'écran, sans rien envoyer.")
        arow = QHBoxLayout()
        self.anim_btns = []
        for label, attr in (("Faith 1", "MODE_FAITH1"), ("Faith 2", "MODE_FAITH2"),
                            ("Faith 3", "MODE_FAITH3"), ("Horloge Chibi", "MODE_CHIBI")):
            b = QPushButton(label)
            b.setObjectName("pill")
            b.setEnabled(LP is not None)
            b.clicked.connect(lambda _=False, a=attr, l=label:
                              self.run_mode(getattr(LP, a), f"{l} affiché."))
            arow.addWidget(b)
            self.anim_btns.append(b)
        arow.addStretch(1)
        al.addLayout(arow)
        lay.addWidget(abox)

        cfg = self.win.cfg.data
        stbox, stl = section(
            "Statistiques du GPU",
            "Affichées par-dessus ton image ou ton GIF, en défilement, comme dans GCC. "
            "Luminescent envoie les valeurs une fois par seconde : il doit rester ouvert "
            "ou réduit près de l'horloge, sinon elles se figent.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        self.stat_boxes = {}
        chosen = set(cfg.get("overlay_widgets", ["temp", "power", "clock", "usage"]))
        widgets = LP.WIDGETS if LP else tuple(STAT_LABELS)
        for i, w in enumerate(widgets):
            cb = QCheckBox(STAT_LABELS.get(w, w))
            cb.setChecked(w in chosen and w != "fps")
            if w == "fps":
                cb.setEnabled(False)
                cb.setToolTip("Le pilote NVIDIA ne fournit pas les FPS : la valeur resterait à 0.")
            self.stat_boxes[w] = cb
            grid.addWidget(cb, i // 2, i % 2)
        stl.addLayout(grid)
        srow = QHBoxLayout()
        self.stat_interval = QSpinBox()
        self.stat_interval.setRange(1, 60)
        self.stat_interval.setValue(int(cfg.get("overlay_interval", 3)))
        self.stat_interval.setSuffix(" s")
        self.stat_color = ColorButton(cfg.get("overlay_color", "#ECE9F8"))
        self.stat_x = QSpinBox()
        self.stat_x.setRange(0, LCD_W - 1)
        self.stat_y = QSpinBox()
        self.stat_y.setRange(0, LCD_H - 1)
        px, py = cfg.get("overlay_pos", list(STAT_DEFAULT_POS))
        self.stat_x.setValue(int(px))
        self.stat_y.setValue(int(py))
        self.stat_x.setPrefix("x ")
        self.stat_y.setPrefix("y ")
        reset = QPushButton("Position par défaut")
        reset.clicked.connect(lambda: (self.stat_x.setValue(STAT_DEFAULT_POS[0]),
                                       self.stat_y.setValue(STAT_DEFAULT_POS[1])))
        for w_, lab in ((self.stat_interval, "défilement"), (self.stat_color, "couleur"),
                        (self.stat_x, ""), (self.stat_y, "")):
            if lab:
                srow.addWidget(QLabel(lab))
            srow.addWidget(w_)
        srow.addWidget(reset)
        srow.addStretch(1)
        stl.addLayout(srow)
        tipp = QLabel("Le bloc de valeurs part de la position choisie vers la droite. "
                      "Au-delà de y = 64, il dépasse en bas de l'écran.")
        tipp.setObjectName("hint")
        tipp.setWordWrap(True)
        stl.addWidget(tipp)
        self.stat_live = QLabel("Valeurs en direct : en attente.")
        self.stat_live.setObjectName("mono")
        self.stat_live.setWordWrap(True)
        stl.addWidget(self.stat_live)
        orow = QHBoxLayout()
        self.stat_on = QPushButton("Afficher les statistiques")
        self.stat_on.setObjectName("primary")
        self.stat_on.clicked.connect(lambda: self.apply_overlay(True))
        self.stat_off = QPushButton("Masquer")
        self.stat_off.clicked.connect(lambda: self.apply_overlay(False))
        self.reshow = QCheckBox("Au lancement, réafficher mon média et les statistiques")
        self.reshow.setChecked(bool(cfg.get("lcd_reshow", True)))
        self.reshow.toggled.connect(lambda on: self.win.cfg.__setitem__("lcd_reshow", on))
        for b in (self.stat_on, self.stat_off):
            b.setEnabled(LP is not None)
            orow.addWidget(b)
        orow.addStretch(1)
        stl.addLayout(orow)
        stl.addWidget(self.reshow)
        lay.addWidget(stbox)
        self._show_mock = False

        def touched(*_):
            self._show_mock = True
            self._next_frame(redraw=True)
        for w_ in (self.stat_x, self.stat_y):
            w_.valueChanged.connect(touched)
        for cb in self.stat_boxes.values():
            cb.toggled.connect(touched)
        self.stat_color.colorChanged.connect(touched)

        hbox, _ = section(
            "Si l'écran se fige",
            "Clique sur « Animation d'origine ». Si l'écran ne répond plus du tout, "
            "éteins le PC et coupe l'interrupteur de l'alimentation 30 secondes : un "
            "simple redémarrage ne suffit pas, l'écran reste alimenté en veille.")
        lay.addWidget(hbox)
        lay.addStretch(1)

        self.job = None
        self.probed = False

        self.anim = QTimer(self)
        self.anim.setSingleShot(True)
        self.anim.timeout.connect(self._next_frame)

    # --- média ---
    def pick_file(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Choisir une image ou un GIF", str(Path.home() / "Pictures"),
            "Images (*.gif *.png *.jpg *.jpeg *.webp *.bmp)")
        if not p:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.src_frames, self.src_durations = lcd_load(p)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self.info.setText(f"Impossible de lire ce fichier : {exc}")
            self.info.setStyleSheet(f"color: {ERR};")
            return
        QApplication.restoreOverrideCursor()
        self.src_path = p
        self.file_label.setText(Path(p).name)
        self.reprocess()

    def opts(self) -> dict:
        c = self.bg.color()
        return {"fit": self.fit.currentData(), "vpos": self.vpos.value(),
                "scale": self.scale_sl.value(), "ox": self.offset_x, "oy": self.offset_y,
                "bg": (c.red(), c.green(), c.blue()), "rotate": self.rotate.isChecked(),
                "max_frames": self.max_frames.value(),
                "colors": self.colors.currentData(), "speed": self.speed.value()}

    def _fit_mode(self, *_):
        place = self.fit.currentData() == "place"
        for w in self._place_rows:
            w.setEnabled(place)
        self.vpos.setEnabled(self.fit.currentData() == "fill")
        self.preview.set_movable(place)

    def _center(self):
        self.offset_x = self.offset_y = 0
        self.scale_sl.setValue(100)
        self.debounce.start(50)

    def _quick_preview(self):
        """Pendant le glisser : seule la première image, sans palette, pour la fluidité."""
        if not self.src_frames:
            return
        o = self.opts()
        f = lcd_fit(self.src_frames[0], o["fit"], o["vpos"], o["scale"], o["ox"], o["oy"],
                    o["bg"])
        if o["rotate"]:
            f = f.rotate(180)
        self.anim.stop()
        self.preview.setPixmap(pil_to_pixmap(f).scaled(
            self.preview.size(), Qt.KeepAspectRatio, Qt.FastTransformation))

    def _drag(self, dx, dy):
        self.offset_x = int(max(-LCD_W, min(LCD_W, self.offset_x + dx)))
        self.offset_y = int(max(-LCD_H, min(LCD_H, self.offset_y + dy)))
        self._quick_preview()

    def _zoom(self, step):
        self.scale_sl.setValue(max(10, min(300, self.scale_sl.value() + 5 * step)))
        self._quick_preview()

    def make_text(self):
        text = self.text_edit.text().replace("|", "\n").strip()
        if not text:
            self.text_edit.setFocus()
            return
        style = self.text_style.currentData()
        if style == "solid":
            c = self.text_color.color()
            colors = [(c.red(), c.green(), c.blue())]
        else:
            colors = [QColor(x).getRgb()[:3] for x in (TEAL, PERI, LAV)]
        self.src_frames, self.src_durations = lcd_text_frames(
            text, self.text_size.value(), self.text_font.currentText(), colors,
            animate=(style == "anim"))
        self.src_path = "texte"
        self.file_label.setText(f"Texte : « {text.replace(chr(10), ' ')} »")
        if self.fit.currentData() == "fill":
            self.fit.setCurrentIndex(self.fit.findData("fit"))
        self.reprocess()

    def reprocess(self):
        if not self.src_frames or Image is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.frames, self.durations, original = lcd_process(
                self.src_frames, self.src_durations, self.opts())
            payload = lcd_payload_estimate(self.frames)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self.info.setText(f"Préparation impossible : {exc}")
            self.info.setStyleSheet(f"color: {ERR};")
            return
        target = self.preview.size()
        self.pixmaps = [pil_to_pixmap(f).scaled(target, Qt.KeepAspectRatio,
                                                Qt.SmoothTransformation)
                        for f in self.frames]
        QApplication.restoreOverrideCursor()
        n = len(self.frames)
        secs = upload_seconds(payload)
        dur = sum(self.durations) / 1000
        kind = f"{n} images / {original}, boucle {dur:.1f} s" if n > 1 else "image fixe"
        msg = f"{kind}  ·  ~{payload / 1024:.0f} Ko  ·  envoi ~{self._fmt(secs)}"
        if n > 1 and payload > LCD_GIF_MAX_BYTES:
            msg += "\ntrop lourd pour l'écran : clique sur « Optimiser automatiquement »"
            self.info.setStyleSheet(f"color: {ERR};")
        elif n > 1 and payload > LCD_SAFE_BYTES:
            msg += "\nun peu lourd : l'optimisation automatique est conseillée"
            self.info.setStyleSheet(f"color: {WARN};")
        else:
            self.info.setStyleSheet(f"color: {OK};")
        self.info.setText(msg)
        self.opt_btn.setEnabled(n > 1)
        self.save_btn.setEnabled(True)
        self._busy(False)
        self.saved_path = ""
        self.frame_i = 0
        self._next_frame()

    def optimize(self):
        if len(self.src_frames) < 2:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            best = lcd_optimize(self.src_frames, self.src_durations, self.opts())
        finally:
            QApplication.restoreOverrideCursor()
        if best is None:
            self.info.setText("Même au plus léger (8 images, 16 couleurs), ce média reste "
                              "trop lourd : choisis un GIF avec plus d'aplats de couleur.")
            self.info.setStyleSheet(f"color: {ERR};")
            return
        n, c = best
        for w in (self.max_frames, self.colors):
            w.blockSignals(True)
        self.max_frames.setValue(n)
        i = self.colors.findData(c)
        if i < 0:
            self.colors.addItem(f"{c} couleurs", c)
            i = self.colors.count() - 1
        self.colors.setCurrentIndex(i)
        for w in (self.max_frames, self.colors):
            w.blockSignals(False)
        self.reprocess()
        self.win.notify(f"Optimisé : {n} images, {c} couleurs.")

    @staticmethod
    def _fmt(secs: float) -> str:
        if secs < 60:
            return f"{secs:.0f} s"
        return f"{int(secs // 60)} min {int(secs % 60):02d} s"

    def _overlay_mock(self, pm: QPixmap) -> QPixmap:
        """Maquette indicative de la position des statistiques sur l'aperçu."""
        widgets = [w for w, cb in getattr(self, "stat_boxes", {}).items() if cb.isChecked()]
        if not widgets or not (self._show_mock or self.win.cfg.data.get("overlay_enabled")):
            return pm
        out = QPixmap(pm)
        qp = QPainter(out)
        qp.setRenderHint(QPainter.Antialiasing)
        k = out.width() / LCD_W
        x, y = self.stat_x.value() * k, self.stat_y.value() * k
        c = self.stat_color.color()
        f = qp.font()
        f.setPointSizeF(7 * k)
        qp.setFont(f)
        qp.setPen(c)
        qp.drawText(QPointF(x, y + 10 * k), STAT_LABELS.get(widgets[0], widgets[0]))
        f.setPointSizeF(20 * k)
        f.setBold(True)
        qp.setFont(f)
        qp.drawText(QPointF(x, y + 40 * k), f"54 {STAT_UNITS.get(widgets[0], '')}")
        qp.setPen(QColor(255, 255, 255, 90))
        qp.setBrush(Qt.NoBrush)
        qp.drawRect(QRectF(x - 2, y, out.width() - x - 4, 46 * k))
        qp.end()
        return out

    def _next_frame(self, redraw=False):
        if not self.pixmaps:
            return
        if redraw:
            self.frame_i = (self.frame_i - 1) % len(self.pixmaps)
        self.preview.setPixmap(self._overlay_mock(self.pixmaps[self.frame_i]))
        if redraw and len(self.pixmaps) > 1:
            self.frame_i = (self.frame_i + 1) % len(self.pixmaps)
            return
        if len(self.pixmaps) > 1:
            self.anim.start(self.durations[self.frame_i])
            self.frame_i = (self.frame_i + 1) % len(self.pixmaps)

    def save_file(self) -> str:
        if not self.frames:
            return ""
        folder = Path(self.win.cfg["lcd_export_dir"])
        try:
            folder.mkdir(parents=True, exist_ok=True)
            stem = Path(self.src_path).stem + "_lcd"
            if len(self.frames) > 1:
                out = folder / f"{stem}.gif"
                self.frames[0].save(out, save_all=True, append_images=self.frames[1:],
                                    duration=self.durations, loop=0, disposal=2)
            else:
                out = folder / f"{stem}.png"
                self.frames[0].save(out)
        except Exception as exc:
            self.win.notify(f"Enregistrement impossible : {exc}", error=True)
            return ""
        self.saved_path = str(out)
        QApplication.clipboard().setText(self.saved_path)
        self.win.notify(f"Fichier enregistré et chemin copié : {self.saved_path}")
        return self.saved_path

    # --- envoi natif ---
    def _busy(self, on: bool):
        ready = not on and LP is not None
        self.probe_btn.setEnabled(ready)
        # chaque action vérifie elle-même l'écran avant d'écrire : pas besoin
        # d'une vérification préalable pour masquer, réafficher ou envoyer
        self.show_btn.setEnabled(ready)
        self.factory_btn.setEnabled(ready)
        self.send_btn.setEnabled(ready and bool(self.frames))
        for b in getattr(self, "anim_btns", []) + [getattr(self, "stat_on", None),
                                                    getattr(self, "stat_off", None)]:
            if b is not None:
                b.setEnabled(ready)

    def _start(self, job: LcdJob, on_ok=None):
        if self.job is not None and self.job.isRunning():
            return
        self.win.pause_for_lcd(True)
        self.job = job
        self._busy(True)
        self.bar.setValue(0)
        self.bar.setVisible(bool(job.steps))
        job.progress.connect(self._on_progress)
        job.done.connect(lambda ok, msg: self._on_done(ok, msg, on_ok))
        job.start()

    def _on_progress(self, i, n, label):
        self.bar.setMaximum(n)
        self.bar.setValue(i)
        self.bar.setFormat(f"{label}  ({int(i * 100 / n)} %)")

    def _on_done(self, ok, msg, on_ok):
        self.win.pause_for_lcd(False)
        if ok and on_ok:
            on_ok()
        if self.job is not None and self.job.probe_only:
            self.probe_label.setText(msg)
            self.probe_label.setStyleSheet(f"color: {OK if ok else ERR};")
        else:
            self.set_bus_state(msg, error=not ok)
        self.bar.hide()
        self._busy(False)

    def probe(self):
        if LP is None:
            return

        def ok():
            self.probed = True
        self.probe_label.setText("Vérification…")
        self._start(LcdJob(probe_only=True, parent=self), on_ok=ok)

    def send(self):
        if not self.frames or LP is None:
            return
        save = self.remember.isChecked()
        try:
            if len(self.frames) > 1:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    upload = lcd_gif_upload(self.frames, self.durations)
                finally:
                    QApplication.restoreOverrideCursor()
                size = len(upload.payload)
                if size > LCD_GIF_MAX_BYTES:
                    self.set_bus_state(
                        f"GIF trop lourd ({size / 1024:.0f} Ko compressé) : un GIF de "
                        "cette taille peut figer l'écran. Réduis le nombre d'images "
                        "ou la palette.", error=True)
                    return
                mean = sum(self.durations) / len(self.durations)
                msg = (f"Envoyer ce GIF de {len(self.frames)} images "
                       f"({size / 1024:.0f} Ko, environ "
                       f"{upload.estimate_seconds():.0f} s) ?")
                if mean > 255:
                    msg += ("\n\nL'écran limite le délai entre images à 255 ms : "
                            "l'animation sera plus rapide que l'original. Augmente le "
                            "nombre d'images pour garder la vitesse.")
                if size > LCD_GIF_WARN_BYTES:
                    msg += "\n\nC'est un gros GIF : pour un premier essai, préfère "\
                           "un GIF plus léger."
                if QMessageBox.question(self, "Envoi du GIF", msg) != QMessageBox.Yes:
                    return
                steps = lcd_gif_steps(upload, save)
            else:
                steps = lcd_static_steps(self.frames[0], save)
        except Exception as exc:
            self.set_bus_state(f"Préparation impossible : {exc}", error=True)
            return
        last_mode = LP.MODE_GIF if len(self.frames) > 1 else LP.MODE_IMAGE
        if self.win.cfg.data.get("overlay_enabled"):
            widgets, interval, color, pos = self.overlay_settings()
            if widgets:
                steps += lcd_overlay_steps(widgets, interval, color, pos, save)[1:]
        total = sum(p for _, _, p in steps)
        self.set_bus_state(f"Envoi en cours, environ {total:.0f} s. Ne ferme pas "
                           "l'appli et n'éteins pas le PC.")
        job = LcdJob(steps, parent=self)
        job.done.connect(lambda ok, _m: ok and (self.win.cfg.__setitem__("lcd_last_mode",
                                                                          last_mode),
                                                self.win.global_page.refresh_tiles()))
        self._start(job)

    def overlay_settings(self):
        widgets = [w for w, cb in self.stat_boxes.items() if cb.isChecked()]
        c = self.stat_color.color()
        return (widgets, self.stat_interval.value(), (c.red(), c.green(), c.blue()),
                (self.stat_x.value(), self.stat_y.value()))

    def _store_overlay(self, enabled):
        widgets, interval, color, pos = self.overlay_settings()
        self.win.cfg.data.update({"overlay_enabled": enabled, "overlay_widgets": widgets,
                                  "overlay_interval": interval,
                                  "overlay_color": "#%02X%02X%02X" % color,
                                  "overlay_pos": list(pos)})
        self.win.cfg.save()
        self.win.global_page.refresh_tiles()

    def apply_overlay(self, on: bool):
        if LP is None:
            return
        widgets, interval, color, pos = self.overlay_settings()
        if on and not widgets:
            self.set_bus_state("Coche au moins une statistique.", error=True)
            return
        self._store_overlay(on)
        steps = lcd_overlay_steps(widgets if on else [], interval, color, pos,
                                  self.remember.isChecked())
        job = LcdJob(steps, parent=self)
        self._start(job)
        if on:
            job.done.connect(lambda ok, _m: ok and (self.win.start_stats(),
                                                   self.set_bus_state("Statistiques affichées.")))
        else:
            self.win.stop_stats()
            job.done.connect(lambda ok, _m: ok and self.set_bus_state("Statistiques masquées."))

    def show_values(self, vals: dict):
        if not self.isVisible():
            return
        parts = [f"{k:<10} {vals.get(k, 0):>5} {STAT_UNITS[k]}" for k in STAT_LABELS
                 if k != "fps"]
        self.stat_live.setText("   ".join(parts[:4]) + "\n" + "   ".join(parts[4:]))

    def startup_steps(self):
        """Au lancement : réaffiche le dernier média et remet les statistiques."""
        cfg = self.win.cfg.data
        steps = []
        last = cfg.get("lcd_last_mode")
        if last is not None:
            steps += lcd_mode_steps(int(last))
        if cfg.get("overlay_enabled"):
            widgets, interval, color, pos = self.overlay_settings()
            steps += lcd_overlay_steps(widgets, interval, color, pos, False)[1:]
        return steps

    def run_mode(self, mode, done_msg):
        if LP is None:
            return
        job = LcdJob(lcd_mode_steps(mode), parent=self)
        self._start(job)
        job.done.connect(lambda ok, _m: ok and self.set_bus_state(done_msg))

    @staticmethod
    def _sources() -> str:
        """Code source des fonctions de statistiques, pour les brancher sans deviner."""
        if LP is None:
            return ""
        import inspect
        out = []
        for name in ("set_display", "sensor_feed", "Sample", "set_template", "parse_display",
                     "query", "set_loop", "WIDGETS", "TEMPLATE_GIF", "TEMPLATE_IMAGE"):
            obj = getattr(LP, name, None)
            if obj is None:
                continue
            try:
                out.append(inspect.getsource(obj))
            except Exception:
                out.append(f"{name} = {obj!r}")
        return "\n".join(out)

    def copy_diag(self):
        names = sorted(n for n in dir(LP) if not n.startswith("_")) if LP else []
        text = "\n".join([
            f"Luminescent, protocole chargé : {LP is not None} {LCD_PROTO_ERROR}",
            f"Vérification : {self.probe_label.text()}",
            f"Dernier état : {self.bus_label.text()}",
            "Fonctions du protocole : " + ", ".join(names),
            "",
            self._sources(),
        ])
        QApplication.clipboard().setText(text)
        self.win.notify("Diagnostic copié dans le presse-papiers.")

    def set_bus_state(self, text, error=False):
        self.bus_label.setStyleSheet(f"color: {ERR if error else OK};")
        self.bus_label.setText(text)


# --------------------------------------------------------------------------
# Profils et réglages
# --------------------------------------------------------------------------

def capture_state(win):
    devices = {}
    for d in win.backend.devices:
        idx = getattr(d, "active_mode", 0) or 0
        if not (0 <= idx < len(d.modes)):
            continue
        m = d.modes[idx]
        devices[d.name] = {
            "mode": m.name,
            "speed": getattr(m, "speed", None),
            "brightness": getattr(m, "brightness", None),
            "direction": int(getattr(m, "direction", 0) or 0),
            "color_mode": int(getattr(m, "color_mode", 0) or 0),
            "colors": [rgb_to_qcolor(c).name() for c in (getattr(m, "colors", []) or [])],
            "leds": [rgb_to_qcolor(c).name() for c in (getattr(d, "colors", []) or [])],
            "zones": {z.name: rgb_to_qcolor(z.colors[0]).name()
                      for z in d.zones if getattr(z, "colors", None)},
        }
    return {
        "devices": devices,
        "global": win.global_page.params(),
        "global_running": win.engine.running,
        "global_targets": [d.name for d in win.global_page.selected_devices()],
    }


def apply_state(win, state):
    partial = bool(state.get("_partial"))   # un seul appareil : ne touche pas à l'animation
    if not partial:
        win.engine.stop()
    for d in win.backend.devices:
        s = state.get("devices", {}).get(d.name)
        if not s:
            continue
        m = next((x for x in d.modes if x.name == s["mode"]), None)
        if m is None:
            continue
        try:
            if s.get("speed") is not None and hasattr(m, "speed"):
                m.speed = s["speed"]
            if s.get("brightness") is not None and hasattr(m, "brightness"):
                m.brightness = s["brightness"]
            m.direction = enum_or_int(ModeDirections, s.get("direction", 0))
            m.color_mode = enum_or_int(ModeColors, s.get("color_mode", 0))
            if s.get("colors"):
                m.colors = [qcolor_to_rgb(QColor(h)) for h in s["colors"]]
            d.set_mode(m)
            if mode_flags(m) & F_PER_LED and len(d.leds):
                leds = s.get("leds") or []
                if len(leds) == len(d.leds):
                    d.set_colors([qcolor_to_rgb(QColor(h)) for h in leds])
                else:
                    # le nombre de LEDs a changé : on repart des couleurs par zone
                    zones = s.get("zones") or {}
                    fallback = leds[0] if leds else "#000000"
                    cols = []
                    for z in d.zones:
                        cols += [qcolor_to_rgb(QColor(zones.get(z.name, fallback)))] * len(z.leds)
                    d.set_colors(cols)
        except Exception as exc:
            win.notify(f"{d.name} : {exc}", error=True)
    if partial:
        return
    win.global_page.set_params(state.get("global", {}))
    targets = set(state.get("global_targets", []))
    for name, cb in win.global_page.target_boxes.items():
        if cb.isEnabled():
            cb.setChecked(name in targets)
    if state.get("global_running"):
        win.global_page.run()


class ProfilesDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Profils")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        hint = QLabel("Un profil mémorise le mode de chaque appareil et l'effet global.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.list = QListWidget()
        lay.addWidget(self.list)
        self.startup = QCheckBox("Appliquer ce profil au lancement de l'appli")
        self.startup.toggled.connect(self._startup_toggled)
        lay.addWidget(self.startup)
        row = QHBoxLayout()
        b_save = QPushButton("Enregistrer l'état actuel…")
        b_save.setObjectName("primary")
        b_save.clicked.connect(self.save_current)
        b_apply = QPushButton("Appliquer")
        b_apply.clicked.connect(self.apply_selected)
        b_del = QPushButton("Supprimer")
        b_del.clicked.connect(self.delete_selected)
        for b in (b_save, b_apply, b_del):
            row.addWidget(b)
        lay.addLayout(row)
        self.list.currentTextChanged.connect(self._sync_startup)
        self._fill()

    def _fill(self):
        self.list.clear()
        for name in sorted(self.win.cfg["profiles"]):
            self.list.addItem(name)
        if self.list.count():
            self.list.setCurrentRow(0)
        self._sync_startup(self.list.currentItem().text() if self.list.currentItem() else "")

    def _sync_startup(self, name):
        self.startup.blockSignals(True)
        self.startup.setChecked(bool(name) and self.win.cfg["startup_profile"] == name)
        self.startup.setEnabled(bool(name))
        self.startup.blockSignals(False)

    def _startup_toggled(self, on):
        item = self.list.currentItem()
        if not item:
            return
        self.win.cfg["startup_profile"] = item.text() if on else ""

    def save_current(self):
        name, ok = QInputDialog.getText(self, "Enregistrer le profil", "Nom du profil :")
        if not ok or not name.strip():
            return
        try:
            self.win.backend.update()
        except Exception:
            pass
        profiles = dict(self.win.cfg["profiles"])
        profiles[name.strip()] = capture_state(self.win)
        self.win.cfg["profiles"] = profiles
        self._fill()
        self.win.notify(f"Profil « {name.strip()} » enregistré.")

    def apply_selected(self):
        item = self.list.currentItem()
        if item:
            apply_state(self.win, self.win.cfg["profiles"][item.text()])
            self.win.notify(f"Profil « {item.text()} » appliqué.")
            self.win.remember_state()

    def delete_selected(self):
        item = self.list.currentItem()
        if not item:
            return
        profiles = dict(self.win.cfg["profiles"])
        profiles.pop(item.text(), None)
        self.win.cfg["profiles"] = profiles
        if self.win.cfg["startup_profile"] == item.text():
            self.win.cfg["startup_profile"] = ""
        self._fill()


class SettingsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Réglages")
        self.setMinimumWidth(520)
        self._initial_opacity = int(win.cfg.data.get("glass_opacity", 45))
        lay = QVBoxLayout(self)
        form = QFormLayout()
        prow = QHBoxLayout()
        self.path = QLineEdit(win.cfg["openrgb_path"])
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._browse)
        prow.addWidget(self.path, 1)
        prow.addWidget(browse)
        form.addRow("OpenRGB.exe", prow)
        self.auto = QCheckBox("Lancer OpenRGB en arrière-plan s'il n'est pas déjà ouvert")
        self.auto.setChecked(win.cfg["auto_launch"])
        form.addRow("", self.auto)
        self.export_dir = QLineEdit(win.cfg["lcd_export_dir"])
        form.addRow("Dossier des médias LCD", self.export_dir)
        self.repo = QLineEdit(win.cfg["update_repo"])
        self.repo.setPlaceholderText("ton-pseudo/luminescent")
        form.addRow("Dépôt GitHub", self.repo)
        self.branch = QLineEdit(win.cfg["update_branch"])
        form.addRow("Branche", self.branch)
        self.glass_box = QCheckBox("Effet verre flouté (désactive-le si la fenêtre "
                                   "rame quand tu la déplaces)")
        self.glass_box.setChecked(win.cfg.data.get("glass", True))
        form.addRow("", self.glass_box)
        self.opacity = PercentSlider("Transparent", "Opaque",
                                     int(win.cfg.data.get("glass_opacity", 45)))
        self.opacity.slider.setRange(25, 100)
        self.opacity.valueChanged.connect(self._preview_opacity)
        form.addRow("Opacité du fond", self.opacity)
        self.cursor_box = QCheckBox("Halo lumineux qui suit le curseur")
        self.cursor_box.setChecked(win.cfg.data.get("cursor_fx", True))
        form.addRow("", self.cursor_box)
        self.anim_box = QCheckBox("Fond animé (lueurs, particules et liseré)")
        self.anim_box.setChecked(win.cfg.data.get("animations", True))
        form.addRow("", self.anim_box)
        self.tray_box = QCheckBox("Fermer dans la zone de notification au lieu de quitter")
        self.tray_box.setChecked(win.cfg.data.get("tray", True))
        form.addRow("", self.tray_box)
        self.autostart_box = QCheckBox("Lancer avec Windows, réduit dans la zone de "
                                       "notification")
        self.autostart_box.setChecked(STARTUP_LINK.exists())
        form.addRow("", self.autostart_box)
        self.off_box = QCheckBox("Éteindre les LEDs à l'arrêt du PC et en veille")
        self.off_box.setChecked(win.cfg.data.get("off_on_shutdown", True))
        form.addRow("", self.off_box)
        self.check_start = QCheckBox("Chercher une mise à jour au lancement")
        self.check_start.setChecked(win.cfg["update_check"])
        form.addRow("", self.check_start)
        self.fps = QSpinBox()
        self.fps.setRange(5, 40)
        self.fps.setSuffix(" images/s")
        self.fps.setValue(win.cfg["fps"])
        form.addRow("Fluidité des effets", self.fps)
        self.hw_box = QCheckBox("Effets animés : utiliser les modes intégrés du matériel quand "
                                "ils existent (plus fluide, sans scintillement)")
        self.hw_box.setChecked(win.cfg.data.get("hw_effects", True))
        form.addRow("", self.hw_box)
        self.gpu = QCheckBox("Inclure le GPU dans les effets animés")
        self.gpu.setChecked(win.cfg["gpu_in_effects"])
        form.addRow("", self.gpu)
        lay.addLayout(form)
        logrow = QHBoxLayout()
        logbtn = QPushButton("Ouvrir le journal")
        logbtn.setToolTip(str(LOG_FILE))
        logbtn.clicked.connect(lambda: LOG_FILE.exists() and os.startfile(str(LOG_FILE)))
        logrow.addWidget(logbtn)
        logrow.addStretch(1)
        lay.addLayout(logrow)
        warn = QLabel("Le GPU partage son bus interne avec l'écran LCD : Luminescent met les "
                      "effets en pause pendant chaque envoi vers l'écran.")
        warn.setObjectName("hint")
        warn.setWordWrap(True)
        lay.addWidget(warn)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText("Enregistrer")
        bb.button(QDialogButtonBox.Cancel).setText("Annuler")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Trouver OpenRGB.exe", self.path.text(),
                                           "OpenRGB (OpenRGB.exe);;Programmes (*.exe)")
        if p:
            self.path.setText(p)

    def _preview_opacity(self, v):
        self.win.cfg.data["glass_opacity"] = v   # aperçu en direct
        self.win.apply_opacity()

    def reject(self):
        self.win.cfg.data["glass_opacity"] = self._initial_opacity
        self.win.apply_opacity()
        super().reject()

    def accept(self):
        if self.autostart_box.isChecked() != STARTUP_LINK.exists():
            if not set_autostart(self.autostart_box.isChecked()):
                QMessageBox.warning(self, "Démarrage automatique",
                                    "Impossible de modifier le démarrage automatique.")
        super().accept()

    def _browse_lcd(self):
        p, _ = QFileDialog.getOpenFileName(self, "Trouver AorusLcd", self.lcd_path.text(),
                                           "AorusLcd (AorusLcd.Gui.exe);;Programmes (*.exe)")
        if p:
            self.lcd_path.setText(p)

    def _save(self):
        cfg = self.win.cfg
        cfg.data.update({
            "lcd_export_dir": self.export_dir.text().strip() or cfg["lcd_export_dir"],
            "update_repo": self.repo.text().strip().strip("/")
                           .replace("https://github.com/", ""),
            "update_branch": self.branch.text().strip() or "main",
            "update_check": self.check_start.isChecked(),
            "glass": self.glass_box.isChecked(),
            "glass_opacity": self.opacity.value(),
            "animations": self.anim_box.isChecked(),
            "cursor_fx": self.cursor_box.isChecked(),
            "tray": self.tray_box.isChecked(),
            "off_on_shutdown": self.off_box.isChecked(),
            "openrgb_path": self.path.text().strip(),
            "auto_launch": self.auto.isChecked(),
            "fps": self.fps.value(),
            "gpu_in_effects": self.gpu.isChecked(),
            "hw_effects": self.hw_box.isChecked(),
        })
        cfg.save()
        self.accept()


# --------------------------------------------------------------------------
# Télécommande depuis le téléphone (réseau local)
# --------------------------------------------------------------------------

REMOTE_DEFAULT_PORT = 8765
# Tarif réglementé EDF option Base ≤ 6 kVA, en vigueur depuis le 1er août 2026
DEFAULT_KWH_PRICE = 0.2001
FIREWALL_RULE = "Luminescent (téléphone)"

REMOTE_PAGE = """<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#07060D">
<link rel="manifest" href="/manifest.webmanifest?k=__TOKEN__">
<link rel="icon" href="/icon.png">
<link rel="apple-touch-icon" href="/icon.png">
<title>Luminescent</title>
<style>
:root{--teal:#8FE3DA;--peri:#7F8BEA;--lav:#C3A6F0;--text:#ECE9F8;--muted:#9A95B8;--err:#F38BA0;--ok:#7FE3B8;--yt:#C9C6F5}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;background:#07060D;color:var(--text);
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;min-height:100%}
body{min-height:100vh;overflow-x:hidden}
button{font:inherit;color:inherit}
.bg{position:fixed;inset:0;z-index:0;pointer-events:none;
  background:
   radial-gradient(60% 40% at 8% 18%,rgba(143,227,218,.17),transparent 70%),
   radial-gradient(60% 45% at 96% 88%,rgba(195,166,240,.15),transparent 70%),
   radial-gradient(55% 35% at 60% -6%,rgba(127,139,234,.14),transparent 70%)}
.dots{position:fixed;inset:0;z-index:0;pointer-events:none}
.dots i{position:absolute;width:2px;height:2px;border-radius:50%;background:var(--teal);
  opacity:.0;animation:tw 6s ease-in-out infinite}
@keyframes tw{0%,100%{opacity:0}50%{opacity:.7}}
.wrap{position:relative;z-index:1;max-width:460px;margin:0 auto;
  padding:calc(env(safe-area-inset-top) + 20px) 18px calc(env(safe-area-inset-bottom) + 28px)}
header{display:flex;align-items:center;gap:10px}
header svg{width:22px;height:28px;flex:none}
h1{font-size:17px;letter-spacing:2px;font-weight:700;margin:0}
.ver{color:var(--muted);font:12px ui-monospace,Consolas,monospace}
.pill{margin-left:auto;display:flex;align-items:center;gap:7px;font-size:12px;color:var(--muted);white-space:nowrap;
  padding:6px 11px;border:1px solid rgba(255,255,255,.09);border-radius:20px;background:rgba(255,255,255,.03)}
.pill b{width:8px;height:8px;border-radius:50%;background:var(--muted)}
.pill.on b{background:var(--ok);box-shadow:0 0 10px var(--ok)}
.pill.off b{background:var(--err)}
.lang{display:flex;padding:2px;border:1px solid rgba(255,255,255,.09);border-radius:9px;background:rgba(0,0,0,.25)}
.lang button{border:0;background:none;padding:4px 7px;border-radius:7px;color:var(--muted);
  font:600 11px ui-monospace,Consolas,monospace;letter-spacing:.08em;cursor:pointer}
.lang button.on{background:rgba(143,227,218,.16);color:var(--teal);box-shadow:inset 0 0 0 1px rgba(143,227,218,.45)}
.tabs{display:grid;grid-template-columns:1fr 1fr;gap:4px;margin:20px 0 4px;padding:4px;border-radius:14px;
  border:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.03)}
.tabs button{border:0;background:none;padding:10px;border-radius:10px;font-size:14px;font-weight:600;
  color:var(--muted);cursor:pointer;display:flex;align-items:center;justify-content:center;gap:8px;transition:.2s}
.tabs button svg{width:17px;height:17px}
.tabs button.on{color:var(--text);background:linear-gradient(90deg,rgba(143,227,218,.16),rgba(195,166,240,.16));
  box-shadow:inset 0 0 0 1px rgba(195,166,240,.35)}
.page{display:none}.page.on{display:block;animation:fade .25s ease}
@keyframes fade{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.power{width:186px;height:186px;border-radius:50%;margin:30px auto 6px;display:grid;place-items:center;
  position:relative;border:0;color:var(--text);cursor:pointer;
  background:radial-gradient(circle at 50% 32%,rgba(255,255,255,.08),rgba(255,255,255,.015) 70%);
  box-shadow:0 0 70px rgba(127,139,234,.22),inset 0 0 40px rgba(143,227,218,.07);transition:box-shadow .3s,transform .15s}
.power:active{transform:scale(.97)}
.power::before{content:"";position:absolute;inset:0;border-radius:50%;padding:2px;
  background:conic-gradient(from 0deg,var(--teal),var(--peri),var(--lav),var(--teal));
  -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);
  -webkit-mask-composite:xor;mask-composite:exclude;animation:spin 9s linear infinite;opacity:.85}
@keyframes spin{to{transform:rotate(360deg)}}
.power svg{width:64px;height:64px}
.power.armed{box-shadow:0 0 90px rgba(243,139,160,.45),inset 0 0 40px rgba(243,139,160,.12)}
.power.armed::before{background:conic-gradient(var(--err),var(--lav),var(--err))}
.plabel{text-align:center;font-size:14px;color:var(--muted);min-height:20px}
.force{display:flex;justify-content:center;align-items:center;gap:8px;margin:10px 0 24px;
  font-size:13px;color:var(--muted)}
.force input{appearance:none;-webkit-appearance:none;width:20px;height:20px;margin:0;border-radius:6px;
  border:1px solid rgba(255,255,255,.22);background:rgba(8,6,16,.5);display:grid;place-items:center}
.force input:checked{border-color:transparent;background:linear-gradient(90deg,var(--teal),var(--peri),var(--lav))}
.force input:checked::after{content:"";width:5px;height:9px;border:solid #0F0C1A;border-width:0 2px 2px 0;
  transform:rotate(45deg) translate(-1px,-1px)}
.card{border:1px solid rgba(255,255,255,.08);border-radius:18px;background:rgba(255,255,255,.035);
  backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);padding:16px}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.stat span{display:block;font-size:12px;color:var(--teal);font-weight:600;margin-bottom:3px}
.stat b{font-size:22px;font-weight:700}
.stat small{color:var(--muted);font-size:12px;margin-left:3px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:14px}
.cost{margin-top:12px;display:flex;align-items:center;gap:14px;overflow:hidden;
  max-height:0;padding-top:0;padding-bottom:0;opacity:0;border-width:0;
  transition:max-height .35s ease,opacity .3s ease,padding .35s ease,margin .35s ease}
.cost.open{max-height:140px;padding:16px;opacity:1;border-width:1px}
.cost:not(.open){margin-top:0}
.tap{cursor:pointer;border-radius:12px;margin:-6px;padding:6px;transition:background .2s}
.tap.on{background:rgba(143,227,218,.08)}
.tap .hint{display:block;color:var(--muted);font-size:11px;font-weight:400;margin:2px 0 0 0}
.cost .big{font-size:30px;font-weight:700;letter-spacing:-.5px;
  background:linear-gradient(90deg,var(--teal),var(--peri),var(--lav));
  -webkit-background-clip:text;background-clip:text;color:transparent}
.cost span{display:block;font-size:12px;color:var(--teal);font-weight:600;margin-bottom:2px}
.cost small{display:block;color:var(--muted);font-size:12px;margin-top:3px}
.act{display:flex;flex-direction:column;align-items:flex-start;gap:12px;text-align:left;
  border:1px solid rgba(255,255,255,.08);border-radius:18px;padding:15px;cursor:pointer;
  color:var(--text);background:rgba(255,255,255,.035);font-size:15px;font-weight:600;
  transition:border-color .2s,background .2s,transform .12s}
.act:active{transform:scale(.97)}
.ic{width:38px;height:38px;border-radius:11px;display:grid;place-items:center;flex:none;
  border:1px solid rgba(143,227,218,.35);
  background:linear-gradient(rgba(40,34,70,.9),rgba(14,12,26,.9));
  box-shadow:inset 0 -12px 18px -10px rgba(143,227,218,.45)}
.ic svg{width:19px;height:19px;stroke:var(--teal)}
.act small{display:block;font-weight:400;font-size:12px;color:var(--muted);margin-top:2px}
.act.armed{border-color:rgba(243,139,160,.6);background:rgba(243,139,160,.08)}
.act.wide{grid-column:1 / -1;flex-direction:row;align-items:center}
.act.locked{border-color:rgba(195,166,240,.45);background:rgba(195,166,240,.07)}
.act.armed .ic svg{stroke:var(--err)}
.wol{margin-top:14px;font-size:13px;color:var(--muted);line-height:1.5}
.wol code{color:var(--text);font:13px ui-monospace,Consolas,monospace}
/* --- musique (dans l'esprit du mini-lecteur de Brave) --- */
.mus{position:relative;overflow:hidden;margin-top:18px;padding:16px;background:rgba(36,35,44,.72)}
.mus::before{content:"";position:absolute;inset:-40px;background-image:var(--art,none);background-size:cover;
  background-position:center;filter:blur(40px) saturate(1.4);opacity:.32;transition:opacity .6s;z-index:-1}
.mtop{display:flex;align-items:center;gap:14px}
.art{width:84px;height:84px;border-radius:10px;flex:none;background:linear-gradient(135deg,#2A1460,#5B2DD1 55%,#8FE3DA);
  background-size:cover;background-position:center;box-shadow:0 8px 24px rgba(0,0,0,.45)}
.minfo{flex:1;min-width:0}
.msrc{display:flex;align-items:center;gap:6px;font-size:12px;color:#BDBACB}
.msrc i{width:14px;height:14px;border-radius:50%;background:linear-gradient(135deg,var(--teal),var(--lav));display:grid;place-items:center;flex:none}
.msrc i::after{content:"";border-left:5px solid #15112A;border-top:3px solid transparent;border-bottom:3px solid transparent;margin-left:1px}
.mtitle{font-size:16px;font-weight:700;margin:6px 0 3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.martist{font-size:14px;color:#D8D6E6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mplay{width:58px;height:58px;border-radius:50%;border:0;flex:none;cursor:pointer;display:grid;place-items:center;
  background:#46437A;color:#E6E3FF;box-shadow:0 6px 20px rgba(0,0,0,.35);transition:transform .12s,background .2s}
.mplay:active{transform:scale(.93)}
.mplay svg{width:24px;height:24px;fill:currentColor}
.mbar{display:flex;align-items:center;gap:6px;margin-top:14px}
.mic{width:40px;height:40px;border:0;border-radius:50%;background:none;cursor:pointer;display:grid;place-items:center;
  color:#D8D6E6;flex:none;transition:background .2s}
.mic:active{background:rgba(255,255,255,.1)}
.mic svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.mic.fill svg{fill:currentColor;stroke:none}
.mic:disabled{opacity:.35}
.mic.on{color:var(--err)}
.mseek{flex:1;min-width:0}
.mtimes{display:flex;justify-content:space-between;font:11px ui-monospace,Consolas,monospace;color:#AFACC0;margin-top:2px}
input[type=range]{-webkit-appearance:none;appearance:none;width:100%;height:22px;background:transparent;margin:0;--p:0%;--fill:var(--yt)}
input[type=range]::-webkit-slider-runnable-track{height:4px;border-radius:2px;
  background:linear-gradient(90deg,var(--fill) 0 var(--p),rgba(255,255,255,.18) var(--p))}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:5px;height:18px;border-radius:3px;background:var(--fill);margin-top:-7px}
input[type=range]::-moz-range-track{height:4px;border-radius:2px;background:rgba(255,255,255,.18)}
input[type=range]::-moz-range-progress{height:4px;border-radius:2px;background:var(--fill)}
input[type=range]::-moz-range-thumb{width:5px;height:18px;border:0;border-radius:3px;background:var(--fill)}
input[type=range]:disabled{opacity:.4}
.mnote{font-size:12px;color:var(--muted);margin-top:8px;display:none;line-height:1.45}
/* --- Voicemeeter --- */
.vm{margin-top:14px}
.vhead{display:flex;align-items:center;gap:10px}
.vhead .tt{flex:1;min-width:0}
.vhead b{display:block;font-size:15px}
.vhead small{display:block;font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.vk{font:600 10px ui-monospace,Consolas,monospace;letter-spacing:.12em;color:var(--teal);
  border:1px solid rgba(143,227,218,.35);border-radius:6px;padding:3px 6px}
.vdb{text-align:center;margin:16px 0 6px;font-size:13px;color:var(--muted)}
.vdb b{font-size:34px;font-weight:700;color:var(--text);letter-spacing:-.5px;font-variant-numeric:tabular-nums}
.vrow{display:flex;align-items:center;gap:12px}
.vbtn{width:48px;height:48px;border-radius:14px;border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.04);
  font-size:24px;line-height:1;cursor:pointer;flex:none;transition:transform .12s,border-color .2s}
.vbtn:active{transform:scale(.94);border-color:var(--teal)}
input.vgain{flex:1;--fill:var(--teal)}
input.vgain::-webkit-slider-thumb{background:var(--teal);box-shadow:0 0 10px rgba(143,227,218,.6)}
input.vgain::-moz-range-thumb{background:var(--teal)}
.vticks{position:relative;height:14px;font:10px ui-monospace,Consolas,monospace;color:#77728F;margin:2px 62px 0}
.vticks span{position:absolute;transform:translateX(-50%)}
.vmute{width:100%;margin-top:14px;padding:12px;border-radius:14px;border:1px solid rgba(255,255,255,.1);
  background:rgba(255,255,255,.035);font-size:14px;font-weight:600;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:8px}
.vmute svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.vmute.on{border-color:rgba(243,139,160,.55);background:rgba(243,139,160,.09);color:var(--err)}
.vm.off .vrow,.vm.off .vticks,.vm.off .vmute,.vm.off .vdb{opacity:.35;pointer-events:none}
/* --- recherche YouTube Music --- */
.scrim{position:fixed;inset:0;z-index:6;background:rgba(5,4,10,.6);opacity:0;pointer-events:none;transition:opacity .25s}
.scrim.on{opacity:1;pointer-events:auto}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:7;max-width:520px;margin:0 auto;max-height:84vh;overflow:auto;
  padding:10px 16px calc(env(safe-area-inset-bottom) + 20px);border-radius:22px 22px 0 0;
  background:#141122;border:1px solid rgba(195,166,240,.22);border-bottom:0;
  box-shadow:0 -20px 60px rgba(0,0,0,.5);transform:translateY(105%);transition:transform .32s cubic-bezier(.2,.9,.3,1)}
.sheet.on{transform:none}
.shandle{width:40px;height:4px;border-radius:2px;background:rgba(255,255,255,.2);margin:0 auto 12px}
.sbar{display:flex;align-items:center;gap:10px;padding:0 6px 0 14px;height:48px;border-radius:14px;
  border:1px solid rgba(143,227,218,.35);background:rgba(0,0,0,.3);box-shadow:0 0 0 3px rgba(143,227,218,.08)}
.sbar svg{width:18px;height:18px;flex:none;fill:none;stroke:var(--teal);stroke-width:2;stroke-linecap:round}
.sbar input{flex:1;min-width:0;border:0;outline:0;background:none;color:var(--text);font-size:16px}
.sbar input::-webkit-search-cancel-button{display:none}
.sx{width:36px;height:36px;border:0;border-radius:10px;background:rgba(255,255,255,.06);color:var(--muted);cursor:pointer}
.slabel{font:600 10px ui-monospace,Consolas,monospace;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);margin:16px 2px 8px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.04);border-radius:20px;padding:8px 13px;
  font-size:13px;font-weight:600;color:#D8D6E6;cursor:pointer;transition:border-color .2s,background .2s,transform .12s}
.chip:active{transform:scale(.95)}
.chip.busy{border-color:var(--teal);background:rgba(143,227,218,.12);color:#fff}
.chip.recent{font-weight:500;color:var(--muted);border-style:dashed}
.results{display:flex;flex-direction:column;gap:2px}
.res{display:flex;align-items:center;gap:12px;padding:8px;border-radius:12px;border:0;background:none;text-align:left;cursor:pointer;width:100%}
.res:active{background:rgba(255,255,255,.06)}
.res .th{width:50px;height:50px;border-radius:8px;flex:none;background:#2A2440 center/cover;position:relative}
.res .th.pl::after{content:"♫";position:absolute;right:-4px;bottom:-4px;width:18px;height:18px;border-radius:6px;
  display:grid;place-items:center;font-size:11px;color:#0F0C1A;background:var(--teal);box-shadow:0 0 0 2px #15122A}
.res .tx{flex:1;min-width:0}
.res b{display:block;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.res small{display:block;font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.res .kd{font:600 9px ui-monospace,Consolas,monospace;letter-spacing:.1em;color:var(--teal);flex:none}
.sempty{color:var(--muted);font-size:13px;padding:10px 4px}
.toast{position:fixed;left:50%;bottom:calc(env(safe-area-inset-bottom) + 22px);transform:translateX(-50%) translateY(20px);
  opacity:0;transition:.25s;background:rgba(28,24,50,.96);border:1px solid rgba(195,166,240,.35);
  padding:11px 16px;border-radius:14px;font-size:14px;z-index:9;max-width:90vw}
.toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
.veil{position:fixed;inset:0;z-index:4;display:none;place-items:center;text-align:center;
  background:rgba(7,6,13,.88);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);padding:30px}
.veil.show{display:grid}
.veil h2{margin:0 0 8px;font-size:20px}
.veil p{color:var(--muted);margin:0;line-height:1.5}
.spin{width:44px;height:44px;margin:0 auto 18px;border-radius:50%;border:3px solid rgba(255,255,255,.1);
  border-top-color:var(--teal);animation:spin 1s linear infinite}
</style>
</head>
<body>
<div class="bg"></div><div class="dots" id="dots"></div>
<div class="wrap">
  <header>
    <svg viewBox="24 8 88 112"><defs><linearGradient id="g" x1="32" y1="112" x2="104" y2="16" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#8FE3DA"/><stop offset=".55" stop-color="#7F8BEA"/><stop offset="1" stop-color="#C3A6F0"/></linearGradient></defs><path d="M40 24V88Q40 104 56 104H96" fill="none" stroke="url(#g)" stroke-width="16" stroke-linecap="round" stroke-linejoin="round"/><circle cx="92" cy="40" r="10" fill="url(#g)"/></svg>
    <div style="min-width:0"><h1>LUMINESCENT</h1><div class="ver" id="host">__HOST__</div></div>
    <div class="pill" id="pill"><b></b><span id="pilltxt"></span></div>
    <div class="lang"><button id="l_fr">FR</button><button id="l_en">EN</button></div>
  </header>

  <nav class="tabs">
    <button id="t_pc" data-tab="pc"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 3v8"/><path d="M6.3 6.6a8 8 0 1 0 11.4 0"/></svg><span data-i="tab_pc"></span></button>
    <button id="t_son" data-tab="son"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/></svg><span data-i="tab_son"></span></button>
  </nav>

  <section class="page" id="p_pc">
  <button class="power" id="power" aria-label="Power">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 3v8"/><path d="M6.3 6.6a8 8 0 1 0 11.4 0"/></svg>
  </button>
  <div class="plabel" id="plabel"></div>
  <label class="force"><input type="checkbox" id="force" checked> <span data-i="force"></span></label>

  <div class="card stats">
    <div class="stat"><span>GPU</span><b id="s_temp">—</b><small>°C</small></div>
    <div class="stat tap" id="tgp"><span>TGP</span><b id="s_power">—</b><small>W</small>
      <small class="hint" id="tgphint"></small></div>
    <div class="stat"><span data-i="st_up"></span><b id="s_up" style="font-size:18px">—</b></div>
    <div class="stat"><span data-i="st_leds"></span><b id="s_leds" style="font-size:18px">—</b></div>
  </div>

  <div class="card cost" id="cost">
    <div style="flex:1"><span id="c_title"></span>
      <div class="big" id="c_cost">—</div>
      <small id="c_detail">—</small></div>
  </div>

  <div class="grid">
    <button class="act" data-a="restart" data-confirm="1"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/></svg></span><span><span data-i="a_restart"></span><small data-i="dbl"></small></span></button>
    <button class="act" data-a="bios" data-confirm="1"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/></svg></span><span><span data-i="a_bios"></span><small data-i="dbl"></small></span></button>
    <button class="act" data-a="sleep" data-confirm="1"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"/></svg></span><span><span data-i="a_sleep"></span><small data-i="dbl"></small></span></button>
    <button class="act" data-a="lock" id="lockbtn"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg></span><span id="locklbl"></span></button>
    <button class="act wide" data-a="lights_toggle" id="ledbtn"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18h6"/><path d="M10 21h4"/><path d="M12 3a6 6 0 0 0-4 10.5c.6.6 1 1.4 1 2.5h6c0-1.1.4-1.9 1-2.5A6 6 0 0 0 12 3z"/></svg></span><span id="ledlbl"></span></button>
  </div>

  <div class="wol card" id="wol"></div>
  </section>

  <section class="page" id="p_son">
    <div class="card mus" id="mus">
      <div class="mtop">
        <div class="art" id="m_art"></div>
        <div class="minfo">
          <div class="msrc"><i></i><span id="m_app">—</span></div>
          <div class="mtitle" id="m_title">—</div>
          <div class="martist" id="m_artist">—</div>
        </div>
        <button class="mplay" id="m_play" aria-label="Play / pause"><svg viewBox="0 0 24 24" id="m_playic"><path d="M8 5v14l11-7z"/></svg></button>
      </div>
      <div class="mbar">
        <button class="mic fill" id="m_prev" aria-label="Previous"><svg viewBox="0 0 24 24"><path d="M6 5h2v14H6zM20 5v14L9 12z"/></svg></button>
        <div class="mseek"><input type="range" id="m_seek" min="0" max="100" step="0.5" value="0">
          <div class="mtimes"><span id="m_pos">0:00</span><span id="m_dur">0:00</span></div></div>
        <button class="mic fill" id="m_next" aria-label="Next"><svg viewBox="0 0 24 24"><path d="M16 5h2v14h-2zM4 5v14l11-7z"/></svg></button>
        <button class="mic" id="m_find" aria-label="Search"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg></button>
      </div>
      <div class="mnote" id="m_note"></div>
    </div>

    <div class="card vm off" id="vm">
      <div class="vhead">
        <span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="2" width="12" height="20" rx="2"/><circle cx="12" cy="14" r="4"/><path d="M12 6h.01"/></svg></span>
        <div class="tt"><b id="v_name"></b><small id="v_dev">—</small></div>
        <span class="vk" id="v_bus">—</span>
      </div>
      <div class="vdb"><b id="v_db">—</b> dB</div>
      <div class="vrow">
        <button class="vbtn" id="v_minus" aria-label="-2 dB">−</button>
        <input type="range" class="vgain" id="v_gain" min="-60" max="12" step="0.5" value="0">
        <button class="vbtn" id="v_plus" aria-label="+2 dB">+</button>
      </div>
      <div class="vticks"><span style="left:0">-60</span><span style="left:41.67%">-30</span><span style="left:83.33%">0</span><span style="left:100%">+12</span></div>
      <button class="vmute" id="v_mute"></button>
    </div>
  </section>
</div>

<div class="sheet" id="sheet">
  <div class="shandle"></div>
  <form class="sbar" id="sform">
    <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
    <input id="q" type="search" autocomplete="off" enterkeyhint="search">
    <button type="button" class="sx" id="s_close" aria-label="Close">✕</button>
  </form>
  <div class="slabel" data-i="styles"></div>
  <div class="chips" id="chips"></div>
  <div class="slabel" id="s_rlabel" style="display:none"></div>
  <div class="results" id="results"></div>
</div>
<div class="scrim" id="scrim"></div>
<div class="veil" id="veil"><div><div class="spin" id="vspin"></div><h2 id="vtitle"></h2><p id="vtext"></p></div></div>
<div class="toast" id="toast"></div>

<script>
const K = new URLSearchParams(location.search).get("k") || "__TOKEN__";
const MAC0 = "__MAC__";
const $ = id => document.getElementById(id);
const store = {get(k, d) { try { return localStorage.getItem(k) || d; } catch (e) { return d; } },
               set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }};
const I18N = {
 fr: {tab_pc: "PC", tab_son: "Son", connecting: "connexion…", online: "en ligne", offline: "hors ligne",
  badcode: "code refusé", p_off: "Éteindre le PC", p_again: "Appuie encore pour éteindre",
  force: "Forcer la fermeture des applis", st_up: "Allumé depuis", st_leds: "Éclairage",
  tgp_show: "touche pour le coût", tgp_hide: "touche pour masquer", on: "allumé", off: "éteint",
  no_rgb: "OpenRGB absent", cost_boot: "Coût du GPU depuis l'allumage",
  cost_launch: "Coût du GPU depuis le lancement de Luminescent", avg: "moyenne",
  a_restart: "Redémarrer", a_bios: "Vers le BIOS", a_sleep: "Veille", dbl: "double appui",
  lock: "Verrouiller", lock_s: "écran de connexion", locked: "Verrouillé", locked_s: "déverrouille sur le PC",
  leds_on: "LEDs allumées", leds_on_s: "touche pour éteindre", leds_off: "LEDs éteintes", leds_off_s: "touche pour rallumer",
  wol: "Pour <b>rallumer</b> le PC ou le <b>sortir de veille</b> : ton raccourci Wake-on-LAN, avec l'adresse <code>MAC</code>.",
  mac_na: "voir Luminescent",
  shut_t: "Extinction…", shut_p: "Les LEDs s'éteignent, puis le PC s'arrête.",
  off_t: "PC éteint", off_p: "Pour le rallumer, utilise ton raccourci Wake-on-LAN.",
  zz_t: "PC en veille", zz_p: "Pour le réveiller, utilise ton raccourci Wake-on-LAN.",
  inbios_t: "Dans le BIOS", inbios_p: "Le PC est dans le BIOS : la télécommande reviendra au prochain démarrage de Windows.",
  restart_t: "Redémarrage…", restart_p: "Le PC revient dans un instant.",
  bios_t: "Vers le BIOS…", bios_p: "Le PC redémarre directement dans le BIOS.",
  sleep_t: "Mise en veille…", sleep_p: "Les LEDs s'éteignent, puis le PC se met en veille.",
  unreachable: "PC injoignable", refused: "Refusé",
  bios_needed: "Active d'abord « Redémarrage vers le BIOS » dans Luminescent, onglet Téléphone.",
  ok_shutdown: "Extinction du PC…", ok_restart: "Redémarrage…", ok_bios: "Redémarrage vers le BIOS…",
  ok_sleep: "Mise en veille…", ok_lock: "PC verrouillé.", ok_lights_off: "LEDs éteintes.", ok_lights_on: "LEDs rallumées.",
  m_nothing: "Rien en lecture", m_hint: "Lance une musique sur le PC",
  m_keys: "Titre et pochette indisponibles : lance installer.bat sur le PC. Les boutons marchent quand même.",
  m_noseek: "Ce lecteur ne permet pas de se déplacer dans le titre.",
  styles: "Styles", recent: "Récents", results: "Résultats", find_ph: "Titre, artiste ou style…",
  searching: "Recherche…", none: "Aucun résultat", playing: "Lecture : ", launching: "Lancement…",
  s_down: "Recherche indisponible : relance installer.bat sur le PC.", playlist: "PLAYLIST", song: "TITRE",
  v_name: "Enceintes", v_mute: "Couper les enceintes", v_unmute: "Rétablir le son des enceintes",
  v_off: "Voicemeeter n'est pas lancé sur le PC"},
 en: {tab_pc: "PC", tab_son: "Sound", connecting: "connecting…", online: "online", offline: "offline",
  badcode: "code rejected", p_off: "Shut down the PC", p_again: "Tap again to shut down",
  force: "Force-close apps", st_up: "Up for", st_leds: "Lighting",
  tgp_show: "tap for cost", tgp_hide: "tap to hide", on: "on", off: "off",
  no_rgb: "OpenRGB missing", cost_boot: "GPU cost since boot",
  cost_launch: "GPU cost since Luminescent started", avg: "average",
  a_restart: "Restart", a_bios: "To BIOS", a_sleep: "Sleep", dbl: "double tap",
  lock: "Lock", lock_s: "sign-in screen", locked: "Locked", locked_s: "unlock on the PC",
  leds_on: "LEDs on", leds_on_s: "tap to turn off", leds_off: "LEDs off", leds_off_s: "tap to turn on",
  wol: "To <b>turn the PC on</b> or <b>wake it</b>: your Wake-on-LAN shortcut, with the address <code>MAC</code>.",
  mac_na: "see Luminescent",
  shut_t: "Shutting down…", shut_p: "The LEDs go off, then the PC shuts down.",
  off_t: "PC is off", off_p: "Use your Wake-on-LAN shortcut to turn it back on.",
  zz_t: "PC is asleep", zz_p: "Use your Wake-on-LAN shortcut to wake it.",
  inbios_t: "In the BIOS", inbios_p: "The PC is in the BIOS: the remote comes back when Windows starts.",
  restart_t: "Restarting…", restart_p: "The PC will be back in a moment.",
  bios_t: "Going to the BIOS…", bios_p: "The PC restarts straight into the BIOS.",
  sleep_t: "Going to sleep…", sleep_p: "The LEDs go off, then the PC goes to sleep.",
  unreachable: "PC unreachable", refused: "Refused",
  bios_needed: "First turn on “Restart to BIOS” in Luminescent, Phone tab.",
  ok_shutdown: "Shutting down…", ok_restart: "Restarting…", ok_bios: "Restarting to the BIOS…",
  ok_sleep: "Going to sleep…", ok_lock: "PC locked.", ok_lights_off: "LEDs off.", ok_lights_on: "LEDs back on.",
  m_nothing: "Nothing playing", m_hint: "Play some music on the PC",
  m_keys: "Title and artwork unavailable: run installer.bat on the PC. The buttons still work.",
  m_noseek: "This player doesn't allow seeking.",
  styles: "Styles", recent: "Recent", results: "Results", find_ph: "Song, artist or style…",
  searching: "Searching…", none: "No results", playing: "Playing: ", launching: "Starting…",
  s_down: "Search unavailable: run installer.bat on the PC.", playlist: "PLAYLIST", song: "SONG",
  v_name: "Speakers", v_mute: "Mute the speakers", v_unmute: "Unmute the speakers",
  v_off: "Voicemeeter isn't running on the PC"}
};
let lang = store.get("lum_lang", (navigator.language || "fr").toLowerCase().startsWith("fr") ? "fr" : "en");
let tab = store.get("lum_tab", "pc");
const t = k => (I18N[lang] && I18N[lang][k]) || I18N.fr[k] || k;
let ledsOn = null, locked = false, armTimer = null, armedEl = null, ending = false, last = null, pillKey = "connecting";
let mac = MAC0;

for (let i = 0; i < 26; i++) {
  const d = document.createElement("i");
  d.style.left = Math.random()*100 + "%"; d.style.top = Math.random()*100 + "%";
  d.style.animationDelay = (Math.random()*6) + "s";
  if (Math.random() < .5) d.style.background = "#C3A6F0";
  $("dots").appendChild(d);
}

function toast(txt) {
  const el = $("toast"); el.textContent = txt; el.classList.add("show");
  clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("show"), 2600);
}
function veil(key, spin) {
  $("vtitle").textContent = t(key + "_t"); $("vtext").textContent = t(key + "_p");
  $("vspin").style.display = spin ? "block" : "none"; $("veil").classList.add("show");
}
function setPill(state, key) { pillKey = key; $("pill").className = "pill " + state; $("pilltxt").textContent = t(key); }
function fmtUp(s) {
  const h = Math.floor(s/3600), m = Math.floor(s%3600/60);
  return h ? h + " h " + String(m).padStart(2,"0") : m + " min";
}
const fr = (n, d) => n.toLocaleString(lang === "fr" ? "fr-FR" : "en-GB", {minimumFractionDigits: d, maximumFractionDigits: d});
const api = (path, body) => fetch(path, body === undefined ? {headers: {"X-Token": K}, cache: "no-store"} :
  {method: "POST", headers: {"X-Token": K, "Content-Type": "application/json"}, body: JSON.stringify(body)});

function applyLang() {
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i]").forEach(e => e.textContent = t(e.dataset.i));
  $("l_fr").classList.toggle("on", lang === "fr"); $("l_en").classList.toggle("on", lang === "en");
  $("pilltxt").textContent = t(pillKey);
  if (!armedEl) $("plabel").textContent = t("p_off");
  $("tgphint").textContent = t($("cost").classList.contains("open") ? "tgp_hide" : "tgp_show");
  $("wol").innerHTML = t("wol").replace("MAC", "<span id='mac'></span>");
  $("mac").textContent = mac || t("mac_na");
  $("v_name").textContent = t("v_name");
  renderStatus(); renderMedia(); renderVm();
  if ($("sheet").classList.contains("on")) renderChips();
}
function setLang(l) { lang = l; store.set("lum_lang", l); applyLang(); }
$("l_fr").onclick = () => setLang("fr"); $("l_en").onclick = () => setLang("en");

function setTab(name) {
  tab = name; store.set("lum_tab", name);
  $("t_pc").classList.toggle("on", name === "pc"); $("t_son").classList.toggle("on", name === "son");
  $("p_pc").classList.toggle("on", name === "pc"); $("p_son").classList.toggle("on", name === "son");
  if (name === "son") { media(); audio(); }
}
$("t_pc").onclick = () => setTab("pc"); $("t_son").onclick = () => setTab("son");

function renderStatus() {
  const s = last; if (!s) return;
  $("s_temp").textContent = s.gpu_temp ?? "—";
  $("s_power").textContent = s.gpu_power ?? "—";
  $("s_up").textContent = fmtUp(s.uptime);
  $("lockbtn").classList.toggle("locked", locked);
  $("locklbl").innerHTML = locked ? t("locked") + "<small>" + t("locked_s") + "</small>"
                                  : t("lock") + "<small>" + t("lock_s") + "</small>";
  $("ledlbl").innerHTML = s.leds_on ? t("leds_on") + "<small>" + t("leds_on_s") + "</small>"
                                    : t("leds_off") + "<small>" + t("leds_off_s") + "</small>";
  $("s_leds").textContent = s.devices ? (s.leds_on ? t("on") : t("off")) : t("no_rgb");
  if (s.gpu_wh != null) {
    const eur = s.gpu_cost;
    $("c_cost").textContent = eur < 1 ? fr(eur * 100, eur < 0.1 ? 2 : 1) + " cts" : fr(eur, 2) + " €";
    const kwh = s.gpu_wh / 1000, h = Math.max(s.energy_seconds / 3600, 1/60);
    const avg = s.energy_seconds > 300 ? " · " + t("avg") + " " + fr(s.gpu_wh / h, 0) + " W" : "";
    $("c_detail").textContent = (kwh < 1 ? fr(s.gpu_wh, 0) + " Wh" : fr(kwh, 2) + " kWh") +
      avg + " · " + fr(s.kwh_price, 4) + " €/kWh";
    $("c_title").textContent = t(s.energy_since === "allumage" ? "cost_boot" : "cost_launch");
  }
}

async function status() {
  try {
    const r = await api("/api/status");
    if (r.status === 403) { setPill("off", "badcode"); return; }
    last = await r.json();
    setPill("on", "online");
    ledsOn = last.leds_on; locked = !!last.locked;
    if (last.mac && last.mac !== mac) { mac = last.mac; if ($("mac")) $("mac").textContent = mac; }
    renderStatus();
    if (ending) return;
    $("veil").classList.remove("show");
  } catch (e) {
    setPill("off", "offline");
    if (ending === "veille") veil("zz", false);
    else if (ending === "bios") veil("inbios", false);
    else if (ending) veil("off", false);
  }
}

async function send(action) {
  try {
    const r = await api("/api/action", {action, force: $("force").checked});
    const s = await r.json();
    if (!r.ok) { toast(r.status === 409 ? t("bios_needed") : (s.error || t("refused"))); return false; }
    toast(t("ok_" + action));
    return true;
  } catch (e) { toast(t("unreachable")); return false; }
}

function disarm() {
  if (armedEl) armedEl.classList.remove("armed");
  $("power").classList.remove("armed"); $("plabel").textContent = t("p_off");
  armedEl = null; clearTimeout(armTimer);
}
function arm(el, onArm) {
  disarm(); armedEl = el; el.classList.add("armed");
  if (onArm) onArm();
  if (navigator.vibrate) navigator.vibrate(15);
  armTimer = setTimeout(disarm, 4000);
}

$("power").onclick = async () => {
  if (armedEl !== $("power")) {
    arm($("power"), () => { $("power").classList.add("armed"); $("plabel").textContent = t("p_again"); });
    return;
  }
  disarm();
  if (await send("shutdown")) { ending = true; veil("shut", true); }
};

document.querySelectorAll(".act").forEach(b => b.onclick = async () => {
  let a = b.dataset.a;
  if (a === "lights_toggle") a = ledsOn ? "lights_off" : "lights_on";
  if (b.dataset.confirm && armedEl !== b) { arm(b); return; }
  disarm();
  const ok = await send(a);
  if (ok && (a === "restart" || a === "sleep" || a === "bios")) {
    ending = a === "sleep" ? "veille" : a === "bios" ? "bios" : false;
    veil(a, true);
    if (a === "restart") setTimeout(() => $("veil").classList.remove("show"), 60000);
  }
  setTimeout(status, 1200);
});

$("tgp").onclick = () => {
  const open = $("cost").classList.toggle("open");
  $("tgp").classList.toggle("on", open);
  $("tgphint").textContent = t(open ? "tgp_hide" : "tgp_show");
};
$("cost").onclick = () => $("tgp").onclick();

/* ---------------- musique ---------------- */
let M = null, mAt = 0, seeking = false, artId = "", artUrl = "";
const ICON_PLAY = '<path d="M8 5v14l11-7z"/>';
const ICON_PAUSE = '<path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z"/>';
const ICON_VOL = '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M19 5a10 10 0 0 1 0 14"/>';
const ICON_MUTED = '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M22 9l-6 6M16 9l6 6"/>';
const mmss = s => { s = Math.max(0, Math.floor(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = String(s % 60).padStart(2, "0");
  return h ? h + ":" + String(m).padStart(2, "0") + ":" + x : m + ":" + x; };
function curPos() {
  if (!M || !M.available) return 0;
  let p = M.position || 0;
  if (M.playing) p += (Date.now() - mAt) / 1000;
  return M.duration ? Math.min(p, M.duration) : p;
}
function paintSeek(v, max) {
  const sk = $("m_seek"); sk.max = max || 100; if (!seeking) sk.value = v;
  sk.style.setProperty("--p", (max ? Math.min(100, sk.value / max * 100) : 0) + "%");
}
function renderMedia() {
  const s = M; const note = $("m_note");
  if (!s) return;
  const has = !!s.available;
  $("m_app").textContent = has ? (s.app || "—") : "—";
  $("m_title").textContent = has ? (s.title || "—") : t("m_nothing");
  $("m_artist").textContent = has ? (s.artist || "") : t("m_hint");
  $("m_playic").innerHTML = has && s.playing ? ICON_PAUSE : ICON_PLAY;
  $("m_prev").disabled = has && s.can_prev === false; $("m_next").disabled = has && s.can_next === false;
  $("m_seek").disabled = !(has && s.can_seek);
  $("m_dur").textContent = has && s.duration ? mmss(s.duration) : "0:00";
  const p = curPos(); $("m_pos").textContent = mmss(p); paintSeek(p, has ? s.duration : 0);
  note.style.display = s.keys_only ? "block" : "none"; note.textContent = s.keys_only ? t("m_keys") : "";
}
function showArt(u) {
  $("m_art").style.backgroundImage = u ? "url(" + u + ")" : "";
  if (u) $("mus").style.setProperty("--art", "url(" + u + ")"); else $("mus").style.removeProperty("--art");
}
async function loadArt(id) {
  if (!id && M && M.available && M.art_url) { if (artId !== M.art_url) { artId = M.art_url; showArt(M.art_url); } return; }
  if (!id) { artId = ""; showArt(""); return; }
  if (id === artId) return;
  artId = id;
  try {
    const r = await api("/api/media/art"); if (!r.ok) return;
    const u = URL.createObjectURL(await r.blob());
    if (artUrl) URL.revokeObjectURL(artUrl); artUrl = u;
    showArt(u);
  } catch (e) {}
}
async function media() {
  try {
    const r = await api("/api/media"); if (!r.ok) return;
    M = await r.json(); mAt = Date.now();
    renderMedia(); loadArt(M.available ? M.art : "");
  } catch (e) {}
}
async function mcmd(cmd, value) {
  try {
    const r = await api("/api/media", {cmd, value});
    const s = await r.json();
    if (!r.ok) { toast(cmd === "seek" ? t("m_noseek") : (s.error || t("refused"))); }
    if (s.media) { M = s.media; mAt = Date.now(); renderMedia(); loadArt(M.available ? M.art : ""); }
    else setTimeout(media, 350);
  } catch (e) { toast(t("unreachable")); }
}
$("m_play").onclick = () => { if (M && M.available) { M.playing = !M.playing; M.position = curPos(); mAt = Date.now(); renderMedia(); } mcmd("toggle"); };
$("m_prev").onclick = () => mcmd("prev");
$("m_next").onclick = () => mcmd("next");
/* ---------------- recherche YouTube Music ---------------- */
const STYLES = [["Jazz", "Jazz", "jazz"], ["Lo-fi", "Lo-fi", "lofi hip hop"], ["Chill", "Chill", "chill"],
  ["Pop", "Pop", "pop"], ["Rock", "Rock", "rock"], ["Électro", "Electronic", "electro"],
  ["Rap FR", "French rap", "rap français"], ["Classique", "Classical", "classical"],
  ["Ambient", "Ambient", "ambient"], ["Soul", "Soul", "soul"]];
const esc = v => String(v == null ? "" : v).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
let recents = [];
try { recents = JSON.parse(store.get("lum_recent", "[]")) || []; } catch (e) { recents = []; }
function renderChips() {
  const box = $("chips"); box.innerHTML = "";
  const add = (label, q, recent) => { const b = document.createElement("button"); b.className = "chip" + (recent ? " recent" : "");
    b.textContent = label; b.onclick = () => recent ? (($("q").value = q), search(q)) : playStyle(b, q); box.appendChild(b); };
  STYLES.forEach(st => add(lang === "fr" ? st[0] : st[1], st[2], false));
  const known = STYLES.flat().map(x => x.toLowerCase());
  recents.filter(q => known.indexOf(q.toLowerCase()) < 0).slice(0, 5).forEach(q => add(q, q, true));
  $("q").placeholder = t("find_ph");
}
function openSheet() { renderChips(); $("sheet").classList.add("on"); $("scrim").classList.add("on"); setTimeout(() => $("q").focus(), 320); }
function closeSheet() { $("sheet").classList.remove("on"); $("scrim").classList.remove("on"); $("q").blur(); }
$("m_find").onclick = openSheet; $("s_close").onclick = closeSheet; $("scrim").onclick = closeSheet;
async function playStyle(btn, q) {
  btn.classList.add("busy"); toast(t("launching"));
  await play({style: q});
  btn.classList.remove("busy");
}
async function play(body) {
  try {
    const r = await api("/api/music/play", body); const s = await r.json();
    if (!r.ok) { toast(r.status === 503 && lang === "en" ? t("s_down") : (s.error || t("refused"))); return; }
    toast(t("playing") + s.title); closeSheet(); setTimeout(media, 2500); setTimeout(media, 6000);
  } catch (e) { toast(t("unreachable")); }
}
async function search(q) {
  q = q.trim(); if (!q) return;
  recents = [q].concat(recents.filter(x => x.toLowerCase() !== q.toLowerCase())).slice(0, 5);
  store.set("lum_recent", JSON.stringify(recents)); renderChips();
  const box = $("results"); $("s_rlabel").style.display = "block"; $("s_rlabel").textContent = t("results");
  box.innerHTML = "<div class='sempty'>" + t("searching") + "</div>";
  try {
    const r = await fetch("/api/music/search?q=" + encodeURIComponent(q), {headers: {"X-Token": K}, cache: "no-store"});
    const s = await r.json();
    if (!r.ok) { box.innerHTML = "<div class='sempty'>" + esc(lang === "en" ? t("s_down") : (s.error || t("s_down"))) + "</div>"; return; }
    if (!s.results.length) { box.innerHTML = "<div class='sempty'>" + t("none") + "</div>"; return; }
    box.innerHTML = "";
    s.results.forEach(it => {
      const b = document.createElement("button"); b.className = "res";
      b.innerHTML = "<span class='th" + (it.kind === "playlist" ? " pl" : "") + "'></span><span class='tx'><b>" + esc(it.title) +
        "</b><small>" + esc(it.sub) + (it.duration ? " · " + esc(it.duration) : "") + "</small></span><span class='kd'>" +
        t(it.kind === "playlist" ? "playlist" : "song") + "</span>";
      if (it.thumb && /^https:/.test(it.thumb)) b.querySelector(".th").style.backgroundImage = "url('" + it.thumb.replace(/'/g, "%27") + "')";
      b.onclick = () => { toast(t("launching")); play({kind: it.kind, id: it.id}); };
      box.appendChild(b);
    });
  } catch (e) { box.innerHTML = "<div class='sempty'>" + t("unreachable") + "</div>"; }
}
$("sform").onsubmit = e => { e.preventDefault(); search($("q").value); $("q").blur(); };
$("m_seek").oninput = e => { seeking = true; $("m_pos").textContent = mmss(+e.target.value); paintSeek(+e.target.value, +e.target.max); };
$("m_seek").onchange = e => { const v = +e.target.value; seeking = false;
  if (M) { M.position = v; mAt = Date.now(); } mcmd("seek", v); };
setInterval(() => { if (tab === "son" && M && M.available && M.playing && !seeking) { const p = curPos(); $("m_pos").textContent = mmss(p); paintSeek(p, M.duration); } }, 500);

/* ---------------- Voicemeeter ---------------- */
let V = null, vSending = 0, vTimer = null, vDrag = false;
function paintGain(v) {
  const g = $("v_gain"); if (!vDrag) g.value = v;
  g.style.setProperty("--p", ((+g.value + 60) / 72 * 100) + "%");
  const n = +g.value; $("v_db").textContent = (n > 0 ? "+" : n < 0 ? "−" : "") + fr(Math.abs(n), 1);
}
function renderVm() {
  const s = V; if (!s) return;
  const ok = !!s.available;
  $("vm").classList.toggle("off", !ok);
  $("v_dev").textContent = ok ? (s.device || s.kind) : (lang === "fr" && s.reason ? s.reason : t("v_off"));
  $("v_bus").textContent = ok ? s.label : "—";
  if (ok && s.gain != null) paintGain(s.gain);
  const vm = $("v_mute"); vm.classList.toggle("on", ok && s.mute);
  vm.innerHTML = "<svg viewBox='0 0 24 24'>" + (ok && s.mute ? ICON_MUTED : ICON_VOL) + "</svg>" + t(ok && s.mute ? "v_unmute" : "v_mute");
}
async function audio() {
  try { const r = await api("/api/audio"); if (!r.ok) return; V = await r.json(); renderVm(); } catch (e) {}
}
async function vcmd(cmd, value) {
  vSending++;
  try {
    const r = await api("/api/audio", {cmd, value}); const s = await r.json();
    if (!r.ok) toast(s.error || t("refused"));
    if (s.audio) { V = s.audio; if (!vDrag) renderVm(); }
  } catch (e) { toast(t("unreachable")); }
  vSending--;
}
$("v_gain").oninput = e => { vDrag = true; paintGain(+e.target.value);
  clearTimeout(vTimer); vTimer = setTimeout(() => vcmd("gain", +e.target.value), 120); };
$("v_gain").onchange = e => { clearTimeout(vTimer); vDrag = false; vcmd("gain", +e.target.value); };
$("v_minus").onclick = () => { if (V && V.gain != null) paintGain(V.gain = Math.max(-60, V.gain - 2)); vcmd("step", -2); };
$("v_plus").onclick = () => { if (V && V.gain != null) paintGain(V.gain = Math.min(12, V.gain + 2)); vcmd("step", 2); };
$("v_mute").onclick = () => vcmd("mute");

/* ---------------- démarrage ---------------- */
applyLang(); setTab(tab === "son" ? "son" : "pc"); setPill("", "connecting");
status();
setInterval(() => { if (!document.hidden) status(); }, 5000);
setInterval(() => { if (!document.hidden && tab === "son") media(); }, 2000);
setInterval(() => { if (!document.hidden && tab === "son" && !vSending && !vDrag) audio(); }, 4000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { status(); if (tab === "son") { media(); audio(); } } });
</script>
</body>
</html>
"""


BIOS_TASK = r"Luminescent\RebootBIOS"


def bios_task_ready() -> bool:
    """La tâche « redémarrer vers le BIOS » existe-t-elle ? (shutdown /fw exige les
    droits administrateur : une tâche planifiée créée une fois les lui donne.)"""
    if sys.platform != "win32":
        return False
    try:
        r = subprocess.run(["schtasks", "/query", "/tn", BIOS_TASK], capture_output=True,
                           creationflags=NO_WINDOW, timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def create_bios_task() -> bool:
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "shutdown.exe")
    params = (f'/create /f /tn "{BIOS_TASK}" /tr "{exe} /r /fw /f /t 0" '
              f'/sc once /st 00:00 /rl highest')
    return shell_runas("schtasks", params, 0)


def local_ip() -> str:
    """Adresse du PC sur le réseau local (aucun paquet n'est envoyé)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 9))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def ethernet_mac() -> str:
    """Adresse MAC de la carte Ethernet connectée (pour le Wake-on-LAN)."""
    ps = ("Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and "
          "$_.MediaType -eq '802.3' } | Select-Object -First 1 -ExpandProperty MacAddress")
    out = _run(["powershell", "-NoProfile", "-Command", ps]).strip()
    return out.replace("-", ":") if out else ""


def uptime_seconds() -> int:
    if sys.platform == "win32":
        import ctypes
        f = ctypes.windll.kernel32.GetTickCount64
        f.restype = ctypes.c_ulonglong
        return int(f() // 1000)
    return int(time.monotonic())


# ---------------------------------------------------------------------------
# Musique (contrôles multimédias de Windows) et Voicemeeter, pour le téléphone
# ---------------------------------------------------------------------------

VK_MEDIA = {"toggle": 0xB3, "next": 0xB0, "prev": 0xB1}

# Lecteurs connus : mot trouvé dans l'identifiant d'appli Windows → (nom, processus)
MEDIA_APPS = (("brave", "Brave", "brave"), ("chrome", "Chrome", "chrome"),
              ("msedge", "Edge", "msedge"), ("edge", "Edge", "msedge"),
              ("firefox", "Firefox", "firefox"), ("opera", "Opera", "opera"),
              ("vivaldi", "Vivaldi", "vivaldi"), ("spotify", "Spotify", "spotify"),
              ("deezer", "Deezer", "deezer"), ("tidal", "Tidal", "tidal"),
              ("applemusic", "Apple Music", "applemusic"), ("itunes", "iTunes", "itunes"),
              ("vlc", "VLC", "vlc"), ("foobar", "foobar2000", "foobar2000"),
              ("musicbee", "MusicBee", "musicbee"), ("aimp", "AIMP", "aimp"),
              ("zunemusic", "Lecteur multimédia", "media.player"))


def media_app(aumid: str) -> tuple[str, str]:
    """(nom affiché, mot-clé du nom de processus) d'après l'identifiant d'appli."""
    low = (aumid or "").lower()
    for key, label, proc in MEDIA_APPS:
        if key in low:
            return label, proc
    base = (aumid or "").replace("!", ".").split(".")[0].strip() or "Lecteur"
    return base, base.lower()


def press_media_key(vk: int):
    """Touche multimédia du clavier, comprise par tous les lecteurs."""
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.windll.user32
    user32.keybd_event(vk, 0, 0x1, 0)            # KEYEVENTF_EXTENDEDKEY
    user32.keybd_event(vk, 0, 0x1 | 0x2, 0)      # … puis KEYEVENTF_KEYUP


def _secs(value) -> float:
    """Durée WinRT (timedelta, ou ticks de 100 ns selon la version) en secondes."""
    if value is None:
        return 0.0
    if hasattr(value, "total_seconds"):
        return float(value.total_seconds())
    try:
        return float(value) / 10_000_000
    except (TypeError, ValueError):
        return 0.0


class MediaSession:
    """Le lecteur en cours (Brave, Spotify…) vu par les contrôles multimédias de
    Windows, la même source que le petit lecteur de Brave. Une boucle asyncio
    tourne dans son propre fil. Sans le module winrt, seules les touches
    multimédia (lecture, suivant, précédent) restent disponibles."""

    def __init__(self):
        self.ok = False
        self.error = ""
        self.state = {"available": False}
        self.art = b""
        self.art_id = ""
        self._art_key = None
        self._loop = None
        self._manager = None
        self._wanted = 0.0
        self._fresh = 0.0
        self._ready = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="luminescent-media").start()

    # -- fil de la boucle ---------------------------------------------------
    def _run(self):
        import asyncio
        try:   # importé ici : l'appartement COM de ce fil, pas celui de Qt
            from winrt.windows.media.control import \
                GlobalSystemMediaTransportControlsSessionManager as Manager
        except Exception as exc:
            self.error = "module winrt absent"
            LOG.info("Musique : %s (%s), touches multimédia seulement", self.error, exc)
            self._ready.set()
            return
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._manager = self._loop.run_until_complete(Manager.request_async())
            self.ok = True
        except Exception as exc:
            self.error = f"contrôles multimédias indisponibles ({exc})"
            LOG.warning("Musique : %s", self.error)
        self._ready.set()
        if self.ok:
            self._loop.create_task(self._poll())
            self._loop.run_forever()

    async def _poll(self):
        import asyncio
        while True:
            if time.monotonic() - self._wanted < 30:      # quelqu'un regarde
                try:
                    await self._refresh()
                except Exception as exc:
                    LOG.debug("Musique : %s", exc)
            await asyncio.sleep(1)

    async def _refresh(self):
        from datetime import datetime, timezone
        session = self._manager.get_current_session()
        if session is None:
            self.state = {"available": False, "reason": "Rien en lecture"}
            self._fresh = time.monotonic()
            return
        aumid = session.source_app_user_model_id or ""
        info = session.get_playback_info()
        status = int(info.playback_status) if info is not None else 0
        ctl = info.controls if info is not None else None
        tl = session.get_timeline_properties()
        start, end = _secs(tl.start_time), _secs(tl.end_time)
        pos = _secs(tl.position) - start
        duration = max(0.0, end - start)
        playing = status == 4
        updated = getattr(tl, "last_updated_time", None)
        if playing and updated is not None and hasattr(updated, "tzinfo"):
            try:
                ref = updated if updated.tzinfo else updated.replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - ref).total_seconds()
                if 0 < age < 6 * 3600:
                    pos += age
            except Exception:
                pass
        if duration:
            pos = min(max(pos, 0.0), duration)
        props = await session.try_get_media_properties_async()
        title = (props.title or "") if props else ""
        artist = (props.artist or props.album_artist or "") if props else ""
        key = (aumid, title, artist)
        if key != self._art_key:
            self._art_key = key
            self.art = await self._thumbnail(props.thumbnail if props else None)
            self.art_id = f"{abs(hash(key)) & 0xFFFFFF:06x}" if self.art else ""
        label, _proc = media_app(aumid)
        self.state = {
            "available": True, "app": label, "aumid": aumid,
            "title": title, "artist": artist,
            "album": (props.album_title or "") if props else "",
            "playing": playing, "position": round(pos, 1), "duration": round(duration, 1),
            "can_seek": bool(ctl and ctl.is_playback_position_enabled and duration > 0),
            "can_next": bool(ctl is None or ctl.is_next_enabled),
            "can_prev": bool(ctl is None or ctl.is_previous_enabled),
            "art": self.art_id,
        }
        self._fresh = time.monotonic()

    async def _thumbnail(self, ref) -> bytes:
        """Pochette en JPEG carré de 320 px, ou b"" si le lecteur n'en donne pas."""
        if ref is None or Image is None:
            return b""
        try:
            from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
            stream = await ref.open_read_async()
            size = int(stream.size)
            if not 0 < size < 8_000_000:
                return b""
            buf = Buffer(size)
            got = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
            n = int(got.length)
            try:
                raw = bytes(memoryview(got))[:n]
            except TypeError:
                reader = DataReader.from_buffer(got)
                try:
                    arr = bytearray(n)
                    reader.read_bytes(arr)
                    raw = bytes(arr)
                except TypeError:
                    raw = bytes(reader.read_bytes(n))
            import io
            from PIL import ImageOps
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            im = ImageOps.fit(im, (320, 320), method=Image.LANCZOS)
            out = io.BytesIO()
            im.save(out, "JPEG", quality=86)
            return out.getvalue()
        except Exception as exc:
            LOG.debug("Musique : pochette illisible (%s)", exc)
            return b""

    async def _command(self, cmd, value):
        import asyncio
        session = self._manager.get_current_session()
        if session is None:
            return False
        if cmd == "toggle":
            ok = await session.try_toggle_play_pause_async()
        elif cmd == "pause":
            info = session.get_playback_info()
            if info is None or int(info.playback_status) != 4:
                return True                      # déjà en pause : rien à faire
            ok = await session.try_pause_async()
        elif cmd == "next":
            ok = await session.try_skip_next_async()
        elif cmd == "prev":
            ok = await session.try_skip_previous_async()
        elif cmd == "seek":
            start = _secs(session.get_timeline_properties().start_time)
            ticks = int((start + max(0.0, float(value))) * 10_000_000)
            ok = await session.try_change_playback_position_async(ticks)
        else:
            return False
        await asyncio.sleep(0.3)
        await self._refresh()
        return bool(ok)

    # -- appelé par le serveur ---------------------------------------------
    def snapshot(self) -> dict:
        import asyncio
        self._wanted = time.monotonic()
        self._ready.wait(3)
        if not self.ok:
            return {"available": False, "keys_only": True,
                    "reason": "Infos du titre indisponibles : " + (self.error or "chargement")}
        if time.monotonic() - self._fresh > 2.5:          # première demande : on lit tout de suite
            try:
                asyncio.run_coroutine_threadsafe(self._refresh(), self._loop).result(3)
            except Exception as exc:
                LOG.debug("Musique : %s", exc)
        return dict(self.state)

    def command(self, cmd: str, value=None) -> tuple[bool, str]:
        import asyncio
        if cmd not in ("toggle", "pause", "next", "prev", "seek"):
            return False, "Commande inconnue."
        if self.ok:
            try:
                fut = asyncio.run_coroutine_threadsafe(self._command(cmd, value), self._loop)
                if fut.result(5):
                    return True, ""
            except Exception as exc:
                LOG.debug("Musique : %s", exc)
            if cmd == "seek":
                return False, "Ce lecteur ne permet pas de se déplacer dans le titre."
        if cmd in VK_MEDIA:
            press_media_key(VK_MEDIA[cmd])
            return True, ""
        if cmd == "pause":
            return True, ""
        return False, "Lecteur indisponible."


def _yt_id(value) -> str:
    """Identifiant YouTube sûr (lettres, chiffres, - et _), sinon chaîne vide."""
    v = str(value or "")
    return v if 5 <= len(v) <= 80 and all(c.isalnum() or c in "-_" for c in v) else ""


class MusicSearch:
    """Recherche sur YouTube Music (module ytmusicapi, sans compte) et lancement du
    résultat dans le navigateur par défaut du PC. Sert aussi de pochette de secours."""

    def __init__(self):
        self._yt = None
        self.error = ""
        self.lock = threading.Lock()
        self._thumbs = {}

    def _client(self):
        if self._yt is None:
            try:
                from ytmusicapi import YTMusic
            except Exception:
                self.error = "module ytmusicapi absent : relance installer.bat"
                return None
            try:
                self._yt = YTMusic(language="fr", location="FR")
            except Exception as exc:
                self.error = f"YouTube Music injoignable ({exc})"
                return None
        return self._yt

    @staticmethod
    def _thumb(item, size=100) -> str:
        thumbs = [t for t in (item.get("thumbnails") or []) if t.get("url")]
        if not thumbs:
            return ""
        big = [t for t in thumbs if (t.get("width") or 0) >= size]
        pick = min(big, key=lambda t: t.get("width") or 0) if big else \
            max(thumbs, key=lambda t: t.get("width") or 0)
        return str(pick["url"])

    @staticmethod
    def _names(value) -> str:
        if isinstance(value, list):
            return ", ".join(str(a.get("name", "")) for a in value if isinstance(a, dict))
        return str(value or "")

    def _search(self, yt, q, kind, limit):
        try:
            return (yt.search(q, filter=kind, limit=limit) or [])[:limit]
        except Exception as exc:
            LOG.warning("YouTube Music : recherche %s impossible (%s)", kind, exc)
            return []

    def search(self, q: str, limit: int = 10):
        """Playlists puis titres, ou None si la recherche est indisponible."""
        yt = self._client()
        if yt is None:
            return None
        with self.lock:
            lists = self._search(yt, q, "featured_playlists", 3) or \
                self._search(yt, q, "playlists", 3)
            songs = self._search(yt, q, "songs", 7)
        out = []
        for it in lists:
            pid = _yt_id(str(it.get("browseId") or it.get("playlistId") or "").removeprefix("VL"))
            if pid:
                count = it.get("itemCount")
                sub = self._names(it.get("author"))
                out.append({"kind": "playlist", "id": pid, "title": str(it.get("title", "")),
                            "sub": f"{sub} · {count}" if count else sub,
                            "thumb": self._thumb(it)})
        for it in songs:
            vid = _yt_id(it.get("videoId"))
            if vid:
                out.append({"kind": "song", "id": vid, "title": str(it.get("title", "")),
                            "sub": self._names(it.get("artists")),
                            "duration": str(it.get("duration") or ""),
                            "thumb": self._thumb(it)})
        return out[:limit]

    def play(self, kind: str, ident: str, style: str = "") -> tuple[bool, str]:
        """Ouvre un titre, une playlist, ou la meilleure playlist d'un style."""
        yt = self._client()
        title = ""
        if style:
            if yt is None:
                return False, self.error
            found = self.search(style) or []
            first = next((r for r in found if r["kind"] == "playlist"), None) or \
                next(iter(found), None)
            if first is None:
                return False, f"Rien trouvé pour « {style} »."
            kind, ident, title = first["kind"], first["id"], first["title"]
        ident = _yt_id(ident)
        if not ident or kind not in ("song", "playlist"):
            return False, "Choix invalide."
        if kind == "song":
            url = f"https://music.youtube.com/watch?v={ident}"
        else:
            url = f"https://music.youtube.com/watch?list={ident}"
            if yt is not None:          # premier titre, pour que la lecture démarre seule
                try:
                    with self.lock:
                        tracks = (yt.get_playlist(ident, limit=1) or {}).get("tracks") or []
                    vid = _yt_id(tracks[0].get("videoId")) if tracks else ""
                    if vid:
                        url = f"https://music.youtube.com/watch?v={vid}&list={ident}"
                except Exception as exc:
                    LOG.debug("YouTube Music : playlist %s (%s)", ident, exc)
        try:
            if sys.platform == "win32":
                os.startfile(url)
            else:
                import webbrowser
                webbrowser.open(url)
        except OSError as exc:
            return False, f"Impossible d'ouvrir le navigateur ({exc})."
        return True, title or ident

    def thumb_for(self, title: str, artist: str) -> str:
        """Pochette trouvée sur YouTube Music pour un titre (en arrière-plan, mise en cache)."""
        key = (title, artist)
        if key in self._thumbs:
            return self._thumbs[key]
        if len(self._thumbs) > 200:
            self._thumbs.clear()
        self._thumbs[key] = ""

        def work():
            yt = self._client()
            if yt is None:
                return
            with self.lock:
                found = self._search(yt, f"{title} {artist}".strip(), "songs", 1)
            if found:
                self._thumbs[key] = self._thumb(found[0], 400)

        threading.Thread(target=work, daemon=True, name="luminescent-cover").start()
        return ""


class Voicemeeter:
    """Pilote Voicemeeter par son API officielle (VoicemeeterRemote64.dll, livrée
    avec Voicemeeter). Sert à monter ou baisser la sortie des enceintes."""

    BUS_NAMES = {1: ["A", "B"], 2: ["A1", "A2", "A3", "B1", "B2"],
                 3: ["A1", "A2", "A3", "A4", "A5", "B1", "B2", "B3"]}
    KIND_NAMES = {1: "Voicemeeter", 2: "Voicemeeter Banana", 3: "Voicemeeter Potato"}

    def __init__(self):
        self.dll = None
        self.logged = False
        self.error = ""
        self.lock = threading.Lock()

    @staticmethod
    def _dll_path():
        found = []
        try:
            import winreg
            for base in (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
                         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                        base + r"\VB:Voicemeeter {17359A74-1236-5467}") as k:
                        uninstall = str(winreg.QueryValueEx(k, "UninstallString")[0])
                        found.append(Path(uninstall.strip('"')).parent / "VoicemeeterRemote64.dll")
                except OSError:
                    pass
        except ImportError:
            pass
        for env, default in (("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                             ("ProgramFiles", r"C:\Program Files")):
            found.append(Path(os.environ.get(env, default)) / "VB" / "Voicemeeter" /
                         "VoicemeeterRemote64.dll")
        return next((p for p in found if p.exists()), None)

    def _connect(self) -> bool:
        if self.logged:
            return True
        if sys.platform != "win32":
            self.error = "Windows uniquement"
            return False
        import ctypes
        if self.dll is None:
            path = self._dll_path()
            if path is None:
                self.error = "Voicemeeter n'est pas installé"
                return False
            try:
                d = ctypes.WinDLL(str(path))
            except OSError as exc:
                self.error = f"API Voicemeeter illisible ({exc})"
                return False
            for name in ("VBVMR_Login", "VBVMR_Logout", "VBVMR_IsParametersDirty"):
                getattr(d, name).restype = ctypes.c_long
            d.VBVMR_GetVoicemeeterType.argtypes = [ctypes.POINTER(ctypes.c_long)]
            d.VBVMR_GetParameterFloat.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_float)]
            d.VBVMR_GetParameterStringW.argtypes = [ctypes.c_char_p, ctypes.c_wchar_p]
            d.VBVMR_SetParameterFloat.argtypes = [ctypes.c_char_p, ctypes.c_float]
            self.dll = d
        if self.dll.VBVMR_Login() < 0:
            self.error = "connexion à Voicemeeter refusée"
            return False
        self.logged = True
        for _ in range(5):                       # laisse le temps aux valeurs d'arriver
            self.dll.VBVMR_IsParametersDirty()
            time.sleep(0.02)
        return True

    def close(self):
        with self.lock:
            if self.logged and self.dll is not None:
                try:
                    self.dll.VBVMR_Logout()
                except OSError:
                    pass
            self.logged = False

    def _kind(self) -> int:
        import ctypes
        k = ctypes.c_long(0)
        return int(k.value) if self.dll.VBVMR_GetVoicemeeterType(ctypes.byref(k)) == 0 else 0

    def _get(self, name: str) -> float | None:
        import ctypes
        v = ctypes.c_float()
        self.dll.VBVMR_IsParametersDirty()
        if self.dll.VBVMR_GetParameterFloat(name.encode("ascii"), ctypes.byref(v)) != 0:
            return None
        return float(v.value)

    def _text(self, name: str) -> str:
        import ctypes
        buf = ctypes.create_unicode_buffer(512)
        if self.dll.VBVMR_GetParameterStringW(name.encode("ascii"), buf) != 0:
            return ""
        return buf.value

    def _buses(self, kind: int) -> list[dict]:
        out = []
        for i, label in enumerate(self.BUS_NAMES.get(kind, [])):
            out.append({"index": i, "label": label,
                        "device": self._text(f"Bus[{i}].device.name")})
        return out

    def _target(self, kind: int, wanted) -> tuple[int, str, str]:
        buses = self._buses(kind)
        if not buses:
            return 0, "A1", ""
        if isinstance(wanted, int) and 0 <= wanted < len(buses):
            b = buses[wanted]
        else:   # auto : la sortie dont l'appareil s'appelle « Altec », sinon A1
            b = next((x for x in buses if "altec" in x["device"].lower()), buses[0])
        return b["index"], b["label"], b["device"]

    def status(self, wanted=None) -> dict:
        with self.lock:
            if not self._connect():
                return {"available": False, "reason": self.error}
            kind = self._kind()
            if kind <= 0:
                return {"available": False, "reason": "Voicemeeter n'est pas lancé"}
            i, label, device = self._target(kind, wanted)
            gain = self._get(f"Bus[{i}].Gain")
            mute = self._get(f"Bus[{i}].Mute")
            return {"available": True, "kind": self.KIND_NAMES.get(kind, "Voicemeeter"),
                    "bus": i, "label": label, "device": device,
                    "gain": None if gain is None else round(gain, 1),
                    "mute": bool(mute) if mute is not None else False,
                    "buses": self._buses(kind)}

    def command(self, cmd: str, value=None, wanted=None) -> tuple[bool, str]:
        with self.lock:
            if not self._connect():
                return False, self.error
            kind = self._kind()
            if kind <= 0:
                return False, "Voicemeeter n'est pas lancé."
            i, _label, _device = self._target(kind, wanted)
            if cmd == "mute":
                cur = self._get(f"Bus[{i}].Mute") or 0.0
                rc = self.dll.VBVMR_SetParameterFloat(f"Bus[{i}].Mute".encode(), 0.0 if cur else 1.0)
            elif cmd in ("gain", "step"):
                try:
                    v = float(value)
                except (TypeError, ValueError):
                    return False, "Valeur illisible."
                if cmd == "step":
                    v += self._get(f"Bus[{i}].Gain") or 0.0
                v = max(-60.0, min(12.0, v))
                rc = self.dll.VBVMR_SetParameterFloat(f"Bus[{i}].Gain".encode(), round(v, 1))
            else:
                return False, "Commande inconnue."
            self.dll.VBVMR_IsParametersDirty()
            return rc == 0, "" if rc == 0 else "Voicemeeter a refusé le réglage."


class WheelGuard(QObject):
    """La molette fait défiler la page au lieu de changer un curseur, une liste ou
    un champ numérique survolé. Après un clic sur le réglage, elle le règle."""

    TYPES = (QSlider, QComboBox, QSpinBox, QDoubleSpinBox)

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.Type.Polish and isinstance(obj, self.TYPES):
            obj.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        elif et == QEvent.Type.Wheel and isinstance(obj, self.TYPES) and not obj.hasFocus():
            event.ignore()           # le parent (la page) reçoit la molette
            return True
        return False


class RemoteBridge(QObject):
    """Fait passer les ordres reçus par le serveur au fil principal de l'appli."""
    action = Signal(str, bool)


class RemoteServer:
    """Petit serveur HTTP sur le réseau local : une page pour le téléphone et deux
    routes (/api/status, /api/action). Protégé par un code d'accès, et seules les
    adresses du réseau local sont acceptées."""

    def __init__(self, win):
        self.win = win
        self.bridge = RemoteBridge()
        self.bridge.action.connect(win.remote_action)
        self.httpd = None
        self.thread = None
        self.mac = ""
        self._nvml = None
        self._nvml_failed = False
        self._energy_stop = threading.Event()
        self._integrated_wh = 0.0       # si le pilote ne fournit pas l'énergie totale
        self._integrate_since = 0.0
        self._media = None
        self._media_lock = threading.Lock()
        self.vm = Voicemeeter()
        self.music = MusicSearch()

    @property
    def media(self) -> MediaSession:
        with self._media_lock:          # démarre le fil musique à la première demande
            if self._media is None:
                self._media = MediaSession()
            return self._media

    def media_state(self) -> dict:
        """État du lecteur ; pochette de secours trouvée sur YouTube Music si besoin."""
        state = self.media.snapshot()
        if state.get("available") and not state.get("art") and state.get("title"):
            state["art_url"] = self.music.thumb_for(state["title"], state.get("artist", ""))
        return state

    def vm_bus(self):
        v = self.win.cfg.data.get("vm_bus")
        return v if isinstance(v, int) else None

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def url(self) -> str:
        cfg = self.win.cfg.data
        return (f"http://{local_ip()}:{cfg.get('remote_port', REMOTE_DEFAULT_PORT)}/"
                f"?k={cfg.get('remote_token', '')}")

    def start(self):
        import http.server
        self.stop()
        cfg = self.win.cfg.data
        port = int(cfg.get("remote_port", REMOTE_DEFAULT_PORT))
        handler = self._handler()
        try:
            self.httpd = http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)
        except OSError as exc:
            self.httpd = None
            LOG.error("Télécommande : port %s indisponible (%s)", port, exc)
            return str(exc)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True,
                                       name="luminescent-remote")
        self.thread.start()
        threading.Thread(target=self._load_mac, daemon=True).start()
        self._energy_stop.clear()
        threading.Thread(target=self._integrate, daemon=True, name="luminescent-energy").start()
        LOG.info("Télécommande active sur le port %s", port)
        return ""

    def stop(self):
        self._energy_stop.set()
        self.vm.close()
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
            LOG.info("Télécommande arrêtée")

    def _integrate(self):
        """Secours : additionne la puissance mesurée toutes les 5 s, si le pilote ne
        donne pas l'énergie totale. Une lecture NVML toutes les 5 s, rien de plus."""
        self._gpu()
        if self._nvml is None or self._nvml.energy_wh() is not None:
            return                        # rien à faire : le pilote compte lui-même
        self._integrate_since = time.time()
        last = time.monotonic()
        while not self._energy_stop.wait(5):
            now = time.monotonic()
            try:
                self._integrated_wh += self._nvml.power_w() * (now - last) / 3600
            except Exception:
                pass
            last = now

    def energy(self):
        """(Wh consommés, depuis quand en secondes, source) pour la carte graphique."""
        self._gpu()
        if self._nvml is None:
            return None, 0, ""
        total = self._nvml.energy_wh()
        if total is not None:
            return total, uptime_seconds(), "allumage"
        if self._integrate_since:
            return self._integrated_wh, time.time() - self._integrate_since, "lancement"
        return None, 0, ""

    def _load_mac(self):
        try:
            self.mac = ethernet_mac()
        except Exception:
            self.mac = ""

    def _gpu(self):
        if self._nvml is None and not self._nvml_failed:
            try:
                self._nvml = Nvml()
            except Exception:
                self._nvml_failed = True
        if self._nvml is None:
            return None, None
        try:
            v = self._nvml.sample()
            return v.get("temp"), v.get("power")
        except Exception:
            return None, None

    def status(self) -> dict:
        win = self.win
        temp, power = self._gpu()
        wh, since, source = self.energy()
        price = float(win.cfg.data.get("kwh_price", DEFAULT_KWH_PRICE))
        cost = None if wh is None else round(wh / 1000 * price, 4)
        return {"host": socket.gethostname(), "version": APP_VERSION,
                "uptime": uptime_seconds(),
                "gpu_wh": None if wh is None else round(wh, 1),
                "energy_since": source, "energy_seconds": int(since),
                "kwh_price": price, "gpu_cost": cost,
                "devices": len(getattr(win, "device_signature", None) or ()),
                "leds_on": not getattr(win, "lights_are_off", False),
                "locked": bool(getattr(win, "session_locked", False)),
                "gpu_temp": temp, "gpu_power": power, "mac": self.mac}

    def _handler(self):
        import hmac
        import http.server
        import ipaddress
        from urllib.parse import parse_qs, urlparse
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            server_version = "Luminescent"

            def log_message(self, fmt, *args):   # pas de bruit dans la console
                pass

            def _local(self) -> bool:
                try:
                    ip = ipaddress.ip_address(self.client_address[0])
                    return ip.is_private or ip.is_loopback or ip.is_link_local
                except ValueError:
                    return False

            def _authorized(self, token: str) -> bool:
                good = server.win.cfg.data.get("remote_token", "")
                return bool(good) and hmac.compare_digest(token or "", good)

            def _send(self, code, body, ctype="application/json; charset=utf-8"):
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)

            def _json(self, code, obj):
                self._send(code, json.dumps(obj, ensure_ascii=False))

            def do_GET(self):
                if not self._local():
                    return self._send(403, "Réseau local uniquement.", "text/plain; charset=utf-8")
                url = urlparse(self.path)
                token = (parse_qs(url.query).get("k") or [""])[0] or self.headers.get("X-Token", "")
                if url.path == "/icon.png":
                    icon = ASSETS / "luminescent-icon-256.png"
                    if icon.exists():
                        return self._send(200, icon.read_bytes(), "image/png")
                    return self._send(404, "")
                if not self._authorized(token):
                    return self._send(403, "<h1 style='font-family:sans-serif'>Code d'accès "
                                      "invalide</h1><p>Rescanne le QR code affiché dans "
                                      "Luminescent, onglet Téléphone.</p>",
                                      "text/html; charset=utf-8")
                if url.path == "/":
                    page = (REMOTE_PAGE.replace("__TOKEN__", token)
                            .replace("__HOST__", socket.gethostname())
                            .replace("__MAC__", server.mac or ""))
                    return self._send(200, page, "text/html; charset=utf-8")
                if url.path == "/manifest.webmanifest":
                    return self._json(200, {
                        "name": "Luminescent", "short_name": "Luminescent",
                        "start_url": f"/?k={token}", "display": "standalone",
                        "background_color": "#07060D", "theme_color": "#07060D",
                        "icons": [{"src": "/icon.png", "sizes": "256x256", "type": "image/png"}]})
                if url.path == "/api/status":
                    return self._json(200, server.status())
                if url.path == "/api/media":
                    return self._json(200, server.media_state())
                if url.path == "/api/music/search":
                    q = (parse_qs(url.query).get("q") or [""])[0].strip()[:80]
                    if not q:
                        return self._json(400, {"error": "Recherche vide."})
                    found = server.music.search(q)
                    if found is None:
                        return self._json(503, {"error": server.music.error})
                    return self._json(200, {"results": found})
                if url.path == "/api/media/art":
                    art = server.media.art
                    return self._send(200, art, "image/jpeg") if art else self._send(404, "")
                if url.path == "/api/audio":
                    return self._json(200, server.vm.status(server.vm_bus()))
                return self._send(404, "")

            def do_POST(self):
                if not self._local():
                    return self._json(403, {"error": "Réseau local uniquement."})
                if not self._authorized(self.headers.get("X-Token", "")):
                    return self._json(403, {"error": "Code d'accès invalide."})
                path = urlparse(self.path).path
                if path not in ("/api/action", "/api/media", "/api/audio", "/api/music/play"):
                    return self._json(404, {"error": "Inconnu."})
                try:
                    n = min(int(self.headers.get("Content-Length", 0)), 4096)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    if not isinstance(body, dict):
                        raise ValueError
                except Exception:
                    return self._json(400, {"error": "Requête illisible."})
                if path == "/api/media":
                    cmd = str(body.get("cmd", ""))
                    ok, msg = server.media.command(cmd, body.get("value"))
                    if not ok:
                        return self._json(409 if cmd == "seek" else 400, {"error": msg})
                    return self._json(200, {"ok": True, "message": msg,
                                            "media": server.media_state()})
                if path == "/api/music/play":
                    server.media.command("pause")       # coupe le titre en cours d'abord
                    ok, msg = server.music.play(str(body.get("kind", "")), str(body.get("id", "")),
                                                str(body.get("style", ""))[:60])
                    if not ok:
                        return self._json(503, {"error": msg})
                    LOG.info("Téléphone : lecture YouTube Music « %s »", msg)
                    return self._json(200, {"ok": True, "title": msg})
                if path == "/api/audio":
                    ok, msg = server.vm.command(str(body.get("cmd", "")), body.get("value"),
                                                server.vm_bus())
                    audio = server.vm.status(server.vm_bus())
                    if not ok:
                        return self._json(409, {"error": msg, "audio": audio})
                    return self._json(200, {"ok": True, "audio": audio})
                action = str(body.get("action", ""))
                messages = {"shutdown": "Extinction du PC…", "restart": "Redémarrage…",
                            "bios": "Redémarrage vers le BIOS…",
                            "sleep": "Mise en veille…", "lock": "PC verrouillé.",
                            "lights_off": "LEDs éteintes.", "lights_on": "LEDs rallumées."}
                if action not in messages:
                    return self._json(400, {"error": "Action inconnue."})
                if action == "bios" and not bios_task_ready():
                    return self._json(409, {"error": "Active d'abord « Redémarrage vers le "
                                                     "BIOS » dans Luminescent, onglet Téléphone."})
                LOG.info("Téléphone (%s) : %s", self.client_address[0], action)
                server.bridge.action.emit(action, bool(body.get("force")))
                return self._json(200, {"ok": True, "message": messages[action]})

        return Handler


WOL_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$a = Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.MediaType -eq '802.3' } |
     Select-Object -First 1
if ($a) {
  Enable-NetAdapterPowerManagement -Name $a.Name -WakeOnMagicPacket
  Set-NetAdapterAdvancedProperty -Name $a.Name -RegistryKeyword '*WakeOnMagicPacket' -RegistryValue 1
  Set-NetAdapterAdvancedProperty -Name $a.Name -RegistryKeyword 'S5WakeOnLan' -RegistryValue 1
  Set-NetAdapterAdvancedProperty -Name $a.Name -RegistryKeyword '*ModernStandbyWoLMagicPacket' -RegistryValue 1
}
# Démarrage rapide désactivé : le PC s'éteint vraiment, la carte réseau reste à l'écoute
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -Name HiberbootEnabled -Value 0
"""


class RemoteDialog(QDialog):
    """Onglet « Téléphone » : activation, QR code, pare-feu et Wake-on-LAN."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Téléphone")
        self.setMinimumWidth(560)
        cfg = win.cfg.data
        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        box, bl = section("Télécommande",
                          "Éteins, redémarre, mets en veille, verrouille le PC ou gère les LEDs "
                          "depuis ton téléphone, connecté au même réseau que le PC. "
                          "Luminescent doit être lancé (il peut rester réduit près de l'horloge).")
        self.enable = QCheckBox("Activer la télécommande")
        self.enable.setChecked(bool(cfg.get("remote_enabled")))
        self.enable.toggled.connect(self._toggle)
        bl.addWidget(self.enable)
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setReadOnly(True)
        self.url.setObjectName("mono")
        copy = QPushButton("Copier")
        copy.clicked.connect(lambda: (QApplication.clipboard().setText(self.url.text()),
                                      self.win.notify("Adresse copiée.")))
        row.addWidget(self.url, 1)
        row.addWidget(copy)
        bl.addLayout(row)
        qrow = QHBoxLayout()
        self.qr = QLabel()
        self.qr.setFixedSize(180, 180)
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setStyleSheet("background: white; border-radius: 12px;")
        qrow.addWidget(self.qr)
        steps = QLabel("1. Scanne le QR code avec l'appareil photo du téléphone.\n"
                       "2. Dans Chrome : menu ⋮, puis « Ajouter à l'écran d'accueil ».\n"
                       "3. La télécommande s'ouvre ensuite comme une appli.\n\n"
                       "Le code d'accès est dans l'adresse : ne la partage pas.")
        steps.setWordWrap(True)
        qrow.addWidget(steps, 1)
        bl.addLayout(qrow)
        brow = QHBoxLayout()
        self.bios_btn = QPushButton()
        self.bios_btn.clicked.connect(self._bios)
        fw = QPushButton("Autoriser dans le pare-feu Windows")
        fw.setToolTip("Ajoute une règle limitée au réseau local (une invite administrateur)")
        fw.clicked.connect(self._firewall)
        regen = QPushButton("Nouveau code d'accès")
        regen.setToolTip("Les anciens liens et raccourcis cesseront de fonctionner")
        regen.clicked.connect(self._regen)
        brow.addWidget(fw)
        brow.addWidget(self.bios_btn)
        brow.addWidget(regen)
        brow.addStretch(1)
        bl.addLayout(brow)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        bl.addWidget(self.state)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Prix de l'électricité"))
        self.price = QDoubleSpinBox()
        self.price.setDecimals(4)
        self.price.setRange(0.01, 2.0)
        self.price.setSingleStep(0.005)
        self.price.setSuffix(" €/kWh")
        self.price.setValue(float(cfg.get("kwh_price", DEFAULT_KWH_PRICE)))
        self.price.valueChanged.connect(lambda v: self.win.cfg.__setitem__("kwh_price",
                                                                           round(v, 4)))
        prow.addWidget(self.price)
        ptip = QLabel("pour le coût du GPU (tarif EDF Base par défaut)")
        ptip.setObjectName("hint")
        prow.addWidget(ptip, 1)
        bl.addLayout(prow)
        lay.addWidget(box)

        sbox, sl = section("Son depuis le téléphone",
                           "L'onglet Son de la télécommande pilote la musique en cours (Brave, "
                           "Spotify…) et le volume d'une sortie de Voicemeeter.")
        self.music_state = QLabel("Musique : vérification…")
        self.music_state.setWordWrap(True)
        sl.addWidget(self.music_state)
        vrow = QHBoxLayout()
        vrow.addWidget(QLabel("Sortie Voicemeeter réglée"))
        self.vm_combo = QComboBox()
        self.vm_combo.addItem("Automatique : les enceintes Altec, sinon A1", None)
        self.vm_combo.currentIndexChanged.connect(self._vm_pick)
        vrow.addWidget(self.vm_combo, 1)
        sl.addLayout(vrow)
        self.vm_state = QLabel("")
        self.vm_state.setObjectName("hint")
        self.vm_state.setWordWrap(True)
        sl.addWidget(self.vm_state)
        lay.addWidget(sbox)

        wbox, wl = section("Allumer le PC depuis le téléphone",
                           "Le PC éteint ne peut pas servir la page : pour l'allumer, il faut "
                           "le Wake-on-LAN, un signal envoyé à la carte réseau. Le PC doit être "
                           "branché en Ethernet.")
        self.mac = QLabel("Adresse MAC : recherche…")
        self.mac.setObjectName("mono")
        self.mac.setTextInteractionFlags(Qt.TextSelectableByMouse)
        wl.addWidget(self.mac)
        how = QLabel("1. BIOS (Suppr au démarrage) : <b>ErP</b> sur <b>Disabled</b>, et "
                     "<b>Wake on LAN</b> sur <b>Enabled</b> s'il existe (cherche « Wake » "
                     "ou « ErP » avec la recherche du BIOS).<br>"
                     "2. Clique sur « Préparer Windows » ci-dessous.<br>"
                     "3. Sur le téléphone : une appli <b>Wake On Lan</b> du Play Store, avec "
                     "l'adresse MAC ci-dessus et l'adresse de diffusion <b>255.255.255.255</b>. "
                     "Ajoute son widget à l'écran d'accueil.")
        how.setWordWrap(True)
        how.setTextFormat(Qt.RichText)
        wl.addWidget(how)
        prep = QPushButton("Préparer Windows pour le Wake-on-LAN")
        prep.setToolTip("Active le réveil par « paquet magique » sur la carte Ethernet et "
                        "désactive le démarrage rapide (une invite administrateur)")
        prep.clicked.connect(self._prepare_wol)
        wl.addWidget(prep, 0, Qt.AlignLeft)
        lay.addWidget(wbox)

        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Fermer")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._refresh()
        self._bios_state()
        QTimer.singleShot(50, self._load_mac)
        QTimer.singleShot(80, self._load_sound)

    def _load_sound(self):
        media = self.win.remote.media
        media._ready.wait(2)
        if media.ok:
            self.music_state.setText("Musique : titre, pochette et commandes disponibles ✓")
            self.music_state.setStyleSheet(f"color: {OK};")
        else:
            self.music_state.setText("Musique : boutons seulement (" + (media.error or "…") +
                                     "). Relance installer.bat pour avoir le titre et la pochette.")
            self.music_state.setStyleSheet(f"color: {WARN};")
        st = self.win.remote.vm.status(self.win.remote.vm_bus())
        self.vm_combo.blockSignals(True)
        while self.vm_combo.count() > 1:
            self.vm_combo.removeItem(1)
        for b in st.get("buses", []):
            self.vm_combo.addItem(f"{b['label']} : {b['device'] or 'aucun appareil'}", b["index"])
        want = self.win.cfg.data.get("vm_bus")
        idx = self.vm_combo.findData(want) if isinstance(want, int) else 0
        self.vm_combo.setCurrentIndex(max(0, idx))
        self.vm_combo.blockSignals(False)
        if st.get("available"):
            gain = "" if st.get("gain") is None else f", {st['gain']:+.1f} dB"
            self.vm_state.setText(f"{st['kind']} : sortie {st['label']} "
                                  f"({st['device'] or 'sans nom'}){gain}.")
        else:
            self.vm_state.setText(f"Voicemeeter : {st.get('reason', 'indisponible')}.")

    def _vm_pick(self, _i):
        self.win.cfg["vm_bus"] = self.vm_combo.currentData()
        self._load_sound()

    def _load_mac(self):
        mac = self.win.remote.mac or ethernet_mac()
        self.win.remote.mac = mac
        self.mac.setText(f"Adresse MAC : {mac}" if mac else
                         "Adresse MAC : aucune carte Ethernet connectée trouvée")

    def _toggle(self, on):
        cfg = self.win.cfg
        if on and not cfg.data.get("remote_token"):
            import secrets
            cfg.data["remote_token"] = secrets.token_urlsafe(9)
        cfg["remote_enabled"] = on
        err = self.win.apply_remote()
        if err:
            self.state.setText(f"Impossible de démarrer : {err}")
            self.state.setStyleSheet(f"color: {ERR};")
            return
        self._refresh()

    def _bios_state(self):
        ready = bios_task_ready()
        self.bios_btn.setText("Redémarrage BIOS : activé ✓" if ready
                              else "Activer le redémarrage vers le BIOS")
        self.bios_btn.setToolTip("Crée une tâche Windows qui redémarre directement dans le "
                                 "BIOS (une invite administrateur, une seule fois)")

    def _bios(self):
        if bios_task_ready():
            self.win.notify("Le redémarrage vers le BIOS est déjà activé.")
            return
        if create_bios_task():
            QTimer.singleShot(1500, self._bios_state)
            self.win.notify("Redémarrage vers le BIOS activé.")
            LOG.info("Tâche de redémarrage vers le BIOS créée")
        else:
            self.win.notify("Autorisation refusée : rien n'a été créé.", error=True)

    def _regen(self):
        import secrets
        self.win.cfg["remote_token"] = secrets.token_urlsafe(9)
        self._refresh()
        self.win.notify("Nouveau code d'accès : rescanne le QR code sur le téléphone.")

    def _firewall(self):
        port = int(self.win.cfg.data.get("remote_port", REMOTE_DEFAULT_PORT))
        params = (f'advfirewall firewall add rule name="{FIREWALL_RULE}" dir=in action=allow '
                  f'protocol=TCP localport={port} remoteip=localsubnet profile=any')
        subprocess.run(["netsh", "advfirewall", "firewall", "delete", "rule",
                        f"name={FIREWALL_RULE}"], capture_output=True, creationflags=NO_WINDOW)
        if shell_runas("netsh", params, 0):
            self.win.notify("Règle du pare-feu ajoutée (réseau local uniquement).")
        else:
            self.win.notify("Autorisation refusée : la règle n'a pas été ajoutée.", error=True)

    def _prepare_wol(self):
        script = CONFIG_DIR / "preparer_wol.ps1"
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            script.write_text(WOL_SCRIPT, encoding="utf-8-sig")
        except OSError as exc:
            self.win.notify(f"Impossible d'écrire le script : {exc}", error=True)
            return
        if shell_runas("powershell.exe", f'-NoProfile -ExecutionPolicy Bypass -File "{script}"', 0):
            self.win.notify("Windows est prêt pour le Wake-on-LAN. Pense au réglage ErP du BIOS.")
            LOG.info("Préparation du Wake-on-LAN lancée")
        else:
            self.win.notify("Autorisation refusée : rien n'a été modifié.", error=True)

    def _refresh(self):
        on = self.win.remote.running
        self.url.setText(self.win.remote.url() if on else "")
        self.qr.clear()
        if on:
            try:
                import qrcode
                img = qrcode.make(self.url.text(), border=2)
                img = img.get_image() if hasattr(img, "get_image") else getattr(img, "_img", img)
                img = img.convert("RGB")
                self.qr.setPixmap(pil_to_pixmap(img).scaled(
                    170, 170, Qt.KeepAspectRatio, Qt.FastTransformation))
            except Exception:
                self.qr.setText("QR code indisponible :\nrelance installer.bat")
                self.qr.setStyleSheet("background: rgba(255,255,255,0.06); border-radius: 12px;"
                                      f" color: {MUTED};")
            self.state.setText("Télécommande active.")
            self.state.setStyleSheet(f"color: {OK};")
        else:
            self.qr.setText("Désactivée")
            self.state.setText("")


# --------------------------------------------------------------------------
# Fenêtre « verre » : fond translucide, flou Windows, barre de titre maison
# --------------------------------------------------------------------------

ASSETS = APP_DIR / "assets"


def enable_glass(hwnd: int) -> bool:
    """Flou acrylique derrière la fenêtre (Windows 10/11) et coins arrondis (Windows 11)."""
    if sys.platform != "win32":
        return False
    import ctypes as C
    try:
        pref = C.c_int(2)  # DWMWCP_ROUND
        C.windll.dwmapi.DwmSetWindowAttribute(C.c_void_p(hwnd), 33, C.byref(pref),
                                              C.sizeof(pref))
    except Exception:
        pass
    try:
        class Accent(C.Structure):
            _fields_ = [("AccentState", C.c_int), ("AccentFlags", C.c_int),
                        ("GradientColor", C.c_uint), ("AnimationId", C.c_int)]

        class Data(C.Structure):
            _fields_ = [("Attribute", C.c_int), ("Data", C.c_void_p),
                        ("SizeOfData", C.c_size_t)]
        # ACCENT_ENABLE_ACRYLICBLURBEHIND, teinte AABBGGRR très légère (violet nuit)
        accent = Accent(4, 2, 0x221B0E12, 0)
        data = Data(19, C.cast(C.pointer(accent), C.c_void_p), C.sizeof(accent))
        return bool(C.windll.user32.SetWindowCompositionAttribute(C.c_void_p(hwnd),
                                                                  C.byref(data)))
    except Exception:
        return False


class GlassRoot(QWidget):
    """Fond de la fenêtre : verre quasi noir, lueurs d'ambiance, particules
    scintillantes et halo qui suit le curseur. L'animation lente ne tourne que
    fenêtre active ; le halo ne redessine que la zone autour du curseur."""

    GLOW_R = 340

    def __init__(self, parent=None):
        super().__init__(parent)
        import random
        rnd = random.Random(7)
        self.alpha = GLASS_ALPHA_SOLID
        self.animated = True
        self.t0 = time.monotonic()
        self.cursor = None
        self.particles = [(rnd.random(), rnd.random(), 0.6 + rnd.random() * 1.6,
                           rnd.random() * 6.28, 0.3 + rnd.random() * 0.9) for _ in range(70)]
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)

    def set_running(self, on: bool):
        if on and self.animated:
            if not self.timer.isActive():
                self.timer.start(90)
        else:
            self.timer.stop()

    def _glow_rect(self, p):
        from PySide6.QtCore import QRect
        r = self.GLOW_R
        return QRect(int(p.x() - r), int(p.y() - r), 2 * r, 2 * r)

    def set_cursor(self, pos):
        old = self.cursor
        self.cursor = pos
        if old is not None:
            self.update(self._glow_rect(old))
        if pos is not None:
            self.update(self._glow_rect(pos))

    def paintEvent(self, ev):
        from PySide6.QtGui import QLinearGradient, QPainterPath, QPen
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 0 if self.window().isMaximized() else 10
        clip = QPainterPath()
        clip.addRoundedRect(r, radius, radius)
        qp.setClipPath(clip)
        qp.setClipRect(ev.rect(), Qt.IntersectClip)
        qp.setPen(Qt.NoPen)
        qp.fillRect(r, QColor(7, 6, 13, self.alpha))
        w, h = r.width(), r.height()
        t = time.monotonic() - self.t0 if self.animated else 0.0
        # lueurs d'ambiance, comme un éclairage de fond de vitrine
        for (cx, cy, col, a) in ((0.08 + 0.03 * math.sin(t * 0.11), 0.35, (143, 227, 218), 46),
                                 (0.92, 0.85 + 0.04 * math.cos(t * 0.09), (195, 166, 240), 40),
                                 (0.55 + 0.05 * math.sin(t * 0.07), -0.1, (127, 139, 234), 30)):
            g = QRadialGradient(QPointF(w * cx, h * cy), max(w, h) * 0.55)
            g.setColorAt(0, QColor(*col, a))
            g.setColorAt(1, QColor(*col, 0))
            qp.setBrush(g)
            qp.drawRect(r)
        # particules lumineuses qui scintillent et dérivent lentement
        for (px, py, size, ph, sp) in self.particles:
            x = ((px + t * 0.004 * sp) % 1.0) * w
            y = ((py - t * 0.006 * sp) % 1.0) * h
            a = int(40 + 90 * (0.5 + 0.5 * math.sin(t * sp + ph)))
            col = QColor(143, 227, 218, a) if px < 0.5 else QColor(195, 166, 240, a)
            qp.setBrush(col)
            qp.drawEllipse(QPointF(x, y), size, size)
        # halo du curseur : sa teinte glisse du turquoise à la lavande selon la position
        if self.cursor is not None:
            k = min(1.0, max(0.0, self.cursor.x() / max(1.0, w)))
            c = QColor.fromRgbF(0.56 + 0.2 * k, 0.89 - 0.24 * k, 0.85 + 0.09 * k)
            g = QRadialGradient(QPointF(self.cursor), self.GLOW_R)
            c.setAlpha(42)
            g.setColorAt(0, c)
            c.setAlpha(14)
            g.setColorAt(0.45, c)
            c.setAlpha(0)
            g.setColorAt(1, c)
            qp.setBrush(g)
            qp.drawEllipse(QPointF(self.cursor), self.GLOW_R, self.GLOW_R)
        # liseré lumineux qui glisse sous la barre de titre
        pos = (t * 0.08) % 1.4 - 0.2
        line = QLinearGradient(0, 0, w, 0)
        for stop, a in ((max(0.0, pos - 0.2), 0), (min(1.0, max(0.0, pos)), 150),
                        (min(1.0, pos + 0.2), 0)):
            line.setColorAt(stop, QColor(143, 227, 218, a))
        qp.setBrush(line)
        qp.drawRect(QRectF(0, 46, w, 1))
        qp.setClipping(False)
        edge = QLinearGradient(0, 0, w, h)
        edge.setColorAt(0, QColor(143, 227, 218, 70))
        edge.setColorAt(0.5, QColor(127, 139, 234, 30))
        edge.setColorAt(1, QColor(195, 166, 240, 60))
        qp.setBrush(Qt.NoBrush)
        qp.setPen(QPen(edge, 1))
        qp.drawRoundedRect(r, radius, radius)
        qp.end()


class CursorFX(QObject):
    """Suit la souris dans toute l'appli : halo du fond et halo de la carte survolée.
    Limité à ~60 mises à jour par seconde, et seulement fenêtre active."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.card = None
        self.last = 0.0

    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        et = ev.type()
        if et == QEvent.MouseMove and self.win.isActiveWindow():
            now = time.monotonic()
            if now - self.last < 0.016:
                return False
            self.last = now
            from PySide6.QtGui import QCursor
            gp = QCursor.pos()
            if self.win.cfg.data.get("cursor_fx", True):
                self.win.glass.set_cursor(self.win.glass.mapFromGlobal(gp))
            w = QApplication.widgetAt(gp)
            card = None
            while w is not None:
                if isinstance(w, GlowCard):
                    card = w
                    break
                w = w.parentWidget()
            if card is not self.card and self.card is not None:
                self.card.set_spot(None)
            self.card = card
            if card is not None:
                card.set_spot(card.mapFromGlobal(gp))
        elif et == QEvent.Leave and obj is self.win:
            self.win.glass.set_cursor(None)
        return False


class TitleBar(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setFixedHeight(46)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 8, 0)
        lay.setSpacing(10)
        logo = QLabel()
        mark = ASSETS / "luminescent-mark.svg"
        if mark.exists():
            logo.setPixmap(QIcon(str(mark)).pixmap(18, 23))
        lay.addWidget(logo)
        name = QLabel(APP_NAME)
        name.setObjectName("titleName")
        ver = QLabel(APP_VERSION)
        ver.setObjectName("titleVersion")
        lay.addWidget(name)
        lay.addWidget(ver)
        lay.addStretch(1)
        for text, tip, obj, slot in (("–", "Réduire", "winBtn", win.showMinimized),
                                     ("▢", "Agrandir", "winBtn", self.toggle_max),
                                     ("✕", "Fermer", "winClose", win.close)):
            b = QPushButton(text)
            b.setObjectName(obj)
            b.setToolTip(tip)
            b.setFixedSize(40, 30)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            lay.addWidget(b)

    def toggle_max(self):
        self.win.showNormal() if self.win.isMaximized() else self.win.showMaximized()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.win.windowHandle():
            self.win.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.toggle_max()


# --------------------------------------------------------------------------
# Fenêtre principale
# --------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = Config()
        self.backend = Backend(self.cfg)
        self.engine = EffectEngine(lambda msg: self.notify(msg, error=True))
        self.device_signature = None
        self.pages = {}
        self._connect_tries = 0
        self.bus_free = False

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.resize(1120, 740)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if (ASSETS / "luminescent.ico").exists():
            self.setWindowIcon(QIcon(str(ASSETS / "luminescent.ico")))

        self.glass = GlassRoot()
        self.glass.setObjectName("root")
        self.setCentralWidget(self.glass)
        shell = QVBoxLayout(self.glass)
        shell.setContentsMargins(1, 1, 1, 1)
        shell.setSpacing(0)
        shell.addWidget(TitleBar(self))
        body = QWidget()
        shell.addWidget(body, 1)
        outer = QHBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(280)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 18, 16, 16)
        sl.setSpacing(10)
        self.conn_label = QLabel("Connexion…")
        self.conn_label.setObjectName("hint")
        self.conn_label.setWordWrap(True)
        sl.addWidget(self.conn_label)
        self.nav = QListWidget()
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setTextElideMode(Qt.ElideRight)
        self.nav.setWordWrap(True)
        self.nav.setObjectName("nav")
        self.nav.currentRowChanged.connect(self._nav_changed)
        sl.addWidget(self.nav, 1)
        for text, slot, primary in (
            ("Redétecter le matériel", self.rescan, False),
            ("Profils", self.open_profiles, False),
            ("Réglages", self.open_settings, False),
            ("Téléphone", self.open_remote, False),
            ("Mettre à jour", self.check_update, False),
            ("Tout éteindre", self.all_off, False),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            sl.addWidget(b)
        outer.addWidget(side)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        self.global_page = GlobalPage(self)
        self.global_scroll = scroll_page(self.global_page)
        self.lcd_page = LcdPage(self)
        self.lcd_scroll = scroll_page(self.lcd_page)

        footer = QFrame()
        footer.setObjectName("footer")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 4, 4, 4)
        self.message = QLabel("")
        self.message.setObjectName("toast")
        fl.addWidget(self.message, 1)
        from PySide6.QtWidgets import QSizeGrip
        fl.addWidget(QSizeGrip(footer), 0, Qt.AlignBottom | Qt.AlignRight)
        self.glass.layout().addWidget(footer)
        self.statusBar().hide()

        self.empty_page = self._make_empty_page()
        self.reload_ui()

        self.poll = QTimer(self)
        self.poll.timeout.connect(self._poll_hardware)
        self.started_at = time.monotonic()
        self.seen_devices = set()
        self.cursor_fx = CursorFX(self)
        QApplication.instance().installEventFilter(self.cursor_fx)
        self.winId()   # crée la fenêtre native : indispensable pour recevoir l'arrêt et la veille
        self.session_locked = False
        if sys.platform == "win32":
            try:   # être prévenu du verrouillage et du déverrouillage de la session
                import ctypes
                ctypes.windll.wtsapi32.WTSRegisterSessionNotification(int(self.winId()), 0)
            except Exception as exc:
                LOG.warning("Suivi du verrouillage indisponible : %s", exc)
        LOG.info("Démarrage de Luminescent %s %s", APP_VERSION, " ".join(sys.argv[1:]))
        QTimer.singleShot(150, self.start_connection)
        self.setup_tray()
        self.lights_are_off = False
        self.remote = RemoteServer(self)
        self.apply_remote()
        QTimer.singleShot(4000, self.lcd_startup)
        self.update_job = None
        if self.cfg["update_repo"] and self.cfg["update_check"]:
            QTimer.singleShot(3000, lambda: self.check_update(silent=True))
        self._watch_downloads()
        self._start_ipc()

    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_glass_done", False):
            self._glass_done = True
            self.glass_on = bool(self.cfg.data.get("glass", True)
                                 and enable_glass(int(self.winId())))
            self.apply_opacity()
            self.glass.update()
        self._update_activity()

    def apply_opacity(self):
        """Opacité du fond : réglable avec le flou, presque opaque sans."""
        pct = int(self.cfg.data.get("glass_opacity", 45))
        alpha = int(255 * pct / 100)
        if not getattr(self, "glass_on", False):
            alpha = max(alpha, 215)   # sans flou, trop de transparence nuit à la lecture
        self.glass.alpha = alpha
        self.glass.update()

    def changeEvent(self, e):
        super().changeEvent(e)
        if hasattr(self, "glass"):
            self._update_activity()
            self.glass.update()

    def _update_activity(self):
        """Animations seulement fenêtre visible, non réduite et active : en arrière-plan,
        l'appli ne redessine plus rien."""
        visible = self.isVisible() and not self.isMinimized()
        self.glass.animated = bool(self.cfg.data.get("animations", True))
        self.glass.set_running(visible and self.isActiveWindow())

    def hideEvent(self, e):
        self.glass.set_running(False)
        super().hideEvent(e)

    # --- apparence ---
    def set_accent(self, color: QColor):
        """La palette reste fixe ; seule la pastille de la navigation suit la couleur."""
        item = self.nav.item(0) if hasattr(self, "nav") else None
        if item is not None and item.data(Qt.UserRole) == "__global__":
            item.setIcon(glyph_icon("\ue790", color.name()))

    def notify(self, msg, error=False):
        self.message.setStyleSheet(f"color: {ERR if error else GRAPHITE};")
        self.message.setText(msg)

    # --- connexion ---
    def _make_empty_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(40, 40, 40, 40)
        t = QLabel("En attente d'OpenRGB")
        t.setObjectName("pageTitle")
        lay.addWidget(t)
        self.empty_text = QLabel(
            "L'appli pilote l'éclairage à travers le serveur d'OpenRGB. Ouvre OpenRGB, "
            "onglet « SDK Server », puis clique sur « Start Server ». Tu peux aussi "
            "indiquer l'emplacement d'OpenRGB.exe dans Réglages pour qu'il soit lancé "
            "automatiquement.")
        self.empty_text.setWordWrap(True)
        lay.addWidget(self.empty_text)
        retry = QPushButton("Réessayer la connexion")
        retry.setObjectName("primary")
        retry.clicked.connect(self.start_connection)
        lay.addWidget(retry, 0, Qt.AlignLeft)
        lay.addStretch(1)
        return w

    def start_connection(self):
        if OpenRGBClient is None:
            QMessageBox.critical(self, APP_NAME,
                                 "Le module openrgb-python manque.\n"
                                 "Installe-le avec : pip install openrgb-python")
            return
        self._connect_tries = 0
        self.bus_free = False
        if not self.backend.server_up() and self.cfg["auto_launch"]:
            if openrgb_services():
                # OpenRGB est installé en service : ne pas lancer une 2e instance.
                self.conn_label.setText("Attente du service OpenRGB…")
            elif self.backend.launch_openrgb():
                self.conn_label.setText("Démarrage d'OpenRGB…")
        self._try_connect()

    def _try_connect(self):
        if self.bus_free or self.writes_blocked():
            return
        self._connect_tries += 1
        if self.backend.server_up():
            try:
                self.backend.connect()
                self._on_connected()
                return
            except Exception as exc:
                self.conn_label.setText(f"Connexion refusée : {exc}")
        # Au démarrage de Windows, le service OpenRGB peut mettre une à deux minutes :
        # on réessaie toutes les 1,5 s pendant 90 s, puis toutes les 10 s, sans fin.
        if self._connect_tries == 1:
            LOG.info("Serveur OpenRGB pas encore prêt, attente…")
        delay = 1500 if self._connect_tries < 60 else 10000
        if self._connect_tries == 60:
            self.reload_ui()
            LOG.warning("OpenRGB toujours absent après 90 s, nouvel essai toutes les 10 s")
        self.conn_label.setText(f"Attente du serveur OpenRGB… ({self._connect_tries})")
        QTimer.singleShot(delay, self._try_connect)

    def _on_connected(self):
        LOG.info("Connecté à OpenRGB, attente de la fin de la détection du matériel")
        self.conn_label.setText("Connecté, détection du matériel…")
        self._settle_prev, self._settle_count, self._settle_t0 = None, 0, time.monotonic()
        self._settle()

    def _settle(self):
        """OpenRGB accepte les connexions avant d'avoir fini sa détection : on attend
        que la liste des appareils soit stable (deux relevés identiques à 3 s d'écart)."""
        try:
            self.backend.update()
        except Exception as exc:
            LOG.warning("Lecture des appareils impossible : %s", exc)
        sig = self._signature()
        stable = bool(sig) and sig == self._settle_prev
        self._settle_count = self._settle_count + 1 if stable else 0
        self._settle_prev = sig
        if self._settle_count < 1 and time.monotonic() - self._settle_t0 < 120:
            QTimer.singleShot(3000, self._settle)
            return
        self.conn_label.setText("Connecté à OpenRGB")
        LOG.info("Matériel prêt : %s", ", ".join(d.name for d in self.backend.devices) or "aucun")
        self.seen_devices = {d.name for d in self.backend.devices}
        self.reapply_zone_sizes()
        self.reload_ui()
        self.poll.start(15000)
        self.apply_startup_profile()

    def writes_blocked(self) -> bool:
        """Plus aucune écriture sur le matériel une fois l'arrêt de Windows commencé."""
        return bool(getattr(self, "_session_ending", False))

    def remember_state(self):
        """Mémorise l'éclairage actuel (2 s après le dernier réglage), pour le
        restaurer au prochain lancement s'il n'y a pas de profil de démarrage."""
        self.lights_are_off = False
        if not hasattr(self, "_remember_timer"):
            self._remember_timer = QTimer(self)
            self._remember_timer.setSingleShot(True)
            self._remember_timer.timeout.connect(self._save_last_state)
        self._remember_timer.start(2000)

    def _save_last_state(self):
        if self.writes_blocked() or self.backend.client is None:
            return
        try:
            self.backend.update()
            self.cfg["last_state"] = capture_state(self)
        except Exception as exc:
            LOG.warning("Mémorisation de l'éclairage impossible : %s", exc)

    def apply_startup_profile(self, reason="démarrage", only=None):
        name = self.cfg["startup_profile"]
        if not (name and name in self.cfg["profiles"]) and self.cfg.data.get("last_state"):
            if only is None and time.monotonic() - getattr(self, "_profile_at", -1e9) < 60:
                return
            self._profile_at = time.monotonic()
            state = self.cfg["last_state"]
            if only is not None:
                state = dict(state, devices={k: v for k, v in state.get("devices", {}).items()
                                             if k in only}, _partial=True)
            try:
                apply_state(self, state)
                self.lights_are_off = False
                LOG.info("Dernier éclairage restauré (%s)", reason)
            except Exception as exc:
                LOG.error("Restauration du dernier éclairage impossible : %s", exc)
            return
        if name and name in self.cfg["profiles"]:
            now = time.monotonic()
            if only is None and now - getattr(self, "_profile_at", -1e9) < 60:
                LOG.info("Profil déjà appliqué il y a moins d'une minute, ignoré (%s)", reason)
                return
            self._profile_at = now
            try:
                state = self.cfg["profiles"][name]
                if only is not None:
                    state = dict(state, devices={k: v for k, v in state.get("devices", {}).items()
                                                 if k in only}, _partial=True)
                apply_state(self, state)
                self.lights_are_off = False
                self.notify(f"Profil « {name} » appliqué ({reason}).")
                LOG.info("Profil « %s » appliqué (%s)", name, reason)
            except Exception as exc:
                LOG.error("Échec du profil « %s » : %s", name, exc)

    def reapply_zone_sizes(self, only=None):
        sizes = self.cfg["zone_sizes"]
        changed = False
        for d in self.backend.devices:
            if only is not None and d.name not in only:
                continue
            for z in d.zones:
                want = sizes.get(zone_key(d, z))
                if want is not None and zone_is_resizable(d, z) and len(z.leds) != want:
                    try:
                        z.resize(int(want))
                        changed = True
                        LOG.info("Taille de %s / %s : %d LEDs", d.name, z.name, int(want))
                    except Exception:
                        pass
        if changed:
            try:
                self.backend.update()
            except Exception:
                pass

    def _signature(self):
        return tuple((d.name, tuple(len(z.leds) for z in d.zones))
                     for d in self.backend.devices)

    def _poll_hardware(self):
        """Lecture seule : ne réapplique jamais rien, sauf pour un appareil réellement
        nouveau, une seule fois par appareil et par session. Fenêtre cachée, la
        surveillance ne tourne que pendant les 3 premières minutes (détection tardive)."""
        if self.engine.running or self.bus_free or self.writes_blocked():
            return
        if not self.isVisible() and time.monotonic() - self.started_at > 180:
            return
        try:
            self.backend.update()
        except Exception:
            self.poll.stop()
            self.backend.disconnect()
            self.conn_label.setText("Connexion perdue. Nouvelle tentative…")
            LOG.warning("Connexion à OpenRGB perdue")
            self.start_connection()
            return
        if self._signature() == self.device_signature:
            return
        names = {d.name for d in self.backend.devices}
        new = names - self.seen_devices
        LOG.info("Changement signalé par OpenRGB (appareils : %s ; nouveaux : %s)",
                 ", ".join(sorted(names)) or "aucun", ", ".join(sorted(new)) or "aucun")
        self.reload_ui()
        if new:
            self.seen_devices |= new
            self.notify("Nouvel appareil détecté : " + ", ".join(sorted(new)))
            self.reapply_zone_sizes(only=new)
            self.apply_startup_profile("nouvel appareil", only=new)

    def rescan(self):
        if not self.backend.client:
            self.start_connection()
            return
        self.engine.stop()
        try:
            self.backend.rescan()
            self.reapply_zone_sizes()
            self.reload_ui()
            self.notify("Matériel redétecté.")
        except Exception as exc:
            self.notify(f"Redétection impossible : {exc}", error=True)

    # --- interface ---
    def reload_ui(self, keep: str | None = None):
        current = keep or (self.nav.currentItem().data(Qt.UserRole)
                           if self.nav.currentItem() else None)
        devices = self.backend.devices
        self.device_signature = self._signature() if self.backend.client else None
        persistent = (self.global_scroll, self.empty_page, self.lcd_scroll)

        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            if w not in persistent:
                w.deleteLater()
        self.nav.blockSignals(True)
        self.nav.clear()
        self.pages = {}

        def add(widget, icon, label, key):
            self.stack.addWidget(widget)
            it = QListWidgetItem(icon, label)
            it.setData(Qt.UserRole, key)
            self.nav.addItem(it)
            return self.nav.count() - 1

        select_row = 0
        if devices:
            self.global_page.rebuild_targets(devices)
            add(self.global_scroll,
                glyph_icon("\ue790", self.global_page.color_buttons[0].color().name()),
                "Tout l'éclairage", "__global__")
        else:
            self.global_page.rebuild_targets([])
            label = "Bus libéré pour l'écran" if self.bus_free else "Aucun appareil"
            add(self.empty_page, glyph_icon("\ue946", STEEL), label, None)

        self.global_page.refresh_tiles()
        row = add(self.lcd_scroll, glyph_icon("\ue7f4", LAV), "Écran LCD", "__lcd__")
        if current == "__lcd__":
            select_row = row

        for d in devices:
            n = len(d.leds)
            label = (f"{short_name(d.name)}\n{TYPE_LABELS.get(type_name(d), 'Appareil')}, "
                     f"{n} LED{'s' if n > 1 else ''}")
            row = add(scroll_page(DevicePage(self, d)),
                      glyph_icon("\ue772", TEAL if n else STEEL), label, d.name)
            if d.name == current:
                select_row = row
        self.nav.blockSignals(False)
        self.nav.setCurrentRow(select_row)
        self.stack.setCurrentIndex(select_row)

    # --- bus de la carte graphique (écran LCD) ---
    def free_bus(self, then=None):
        """Arrête les effets, se déconnecte et ferme OpenRGB (service compris)."""
        self.engine.stop()
        self.poll.stop()
        self.backend.disconnect()
        self.bus_free = True
        self.lcd_page.set_bus_state("Libération du bus en cours…")
        needs_stop = bool(openrgb_services()) or openrgb_process_running() \
            or self.backend.server_up()
        if needs_stop and not elevated_powershell(PS_STOP_OPENRGB):
            self.lcd_page.set_bus_state(
                "Impossible d'arrêter OpenRGB (autorisation refusée ?). Ferme-le "
                "manuellement avant d'envoyer le média.", error=True)
            self.reload_ui(keep="__lcd__")
            return
        self.reload_ui(keep="__lcd__")
        self._wait_bus(then, 0)

    def _wait_bus(self, then, tries):
        busy = openrgb_process_running() or self.backend.server_up()
        if busy and tries < 20:
            QTimer.singleShot(500, lambda: self._wait_bus(then, tries + 1))
            return
        if busy:
            self.lcd_page.set_bus_state(
                "OpenRGB tourne encore. Ferme-le depuis le Gestionnaire des tâches "
                "avant d'envoyer le média.", error=True)
            return
        self.lcd_page.set_bus_state("Bus libéré : plus rien ne pilote la carte graphique.")
        self.notify("Bus libéré pour l'écran LCD.")
        if then:
            then()

    def pause_for_lcd(self, on: bool):
        """Met en pause tout ce que Luminescent envoie au matériel pendant l'accès à l'écran."""
        if on:
            self.engine.stop()
            self.poll.stop()
        elif self.backend.client and not self.bus_free:
            self.poll.start(15000)

    def resume_lighting(self):
        if openrgb_services():
            elevated_powershell(PS_START_OPENRGB)
        self.bus_free = False
        self.lcd_page.set_bus_state("Rallumage de l'éclairage…")
        QTimer.singleShot(2000, self.start_connection)

    def _nav_changed(self, row):
        if 0 <= row < self.stack.count():
            self.stack.setCurrentIndex(row)

    def engine_release(self, dev):
        """Arrête l'animation si elle pilote cet appareil."""
        if self.engine.running and any(d.name == dev.name for d in self.engine.targets):
            self.engine.stop()

    # --- statistiques du GPU sur l'écran ---
    def start_stats(self):
        if LP is None or getattr(self, "stats_feed", None) is not None:
            return
        self.stats_feed = StatsFeed(self)
        self.stats_feed.values.connect(self.lcd_page.show_values)
        self.stats_feed.failed.connect(self._stats_failed)
        self.stats_feed.finished.connect(self._stats_finished)
        self.stats_feed.start()

    def stop_stats(self):
        feed = getattr(self, "stats_feed", None)
        if feed is not None:
            feed.stop()
            feed.wait(2000)
            self.stats_feed = None

    def _stats_failed(self, msg):
        self.notify(msg, error=True)
        self.lcd_page.stat_live.setText(msg)

    def _stats_finished(self):
        self.stats_feed = None

    def lcd_startup(self, attempt=1):
        """Au lancement (ou au réveil) : réaffiche le média, remet les statistiques et
        relance le flux. Réessaie si le pilote NVIDIA n'est pas encore prêt."""
        if LP is None:
            return
        if not self.cfg.data.get("lcd_reshow", True):
            if self.cfg.data.get("overlay_enabled"):
                self.start_stats()
            return
        steps = self.lcd_page.startup_steps()
        if not steps:
            if self.cfg.data.get("overlay_enabled"):
                self.start_stats()
            return
        if self.lcd_page.job is not None and self.lcd_page.job.isRunning():
            QTimer.singleShot(5000, lambda: self.lcd_startup(attempt))
            return

        def done(ok, msg):
            LOG.info("Écran LCD au démarrage (essai %d) : %s", attempt, msg)
            if ok:
                if self.cfg.data.get("overlay_enabled"):
                    self.start_stats()
            elif attempt < 8:
                QTimer.singleShot(10000, lambda: self.lcd_startup(attempt + 1))
        job = LcdJob(steps, parent=self)
        job.done.connect(done)
        self.lcd_page.job = job
        job.start()

    # --- mise à jour par zip téléchargé ---
    def _watch_downloads(self):
        from PySide6.QtCore import QFileSystemWatcher
        self._zip_declined = set()
        self._zip_job = None
        self._zip_asking = False
        self._zip_timer = QTimer(self)
        self._zip_timer.setSingleShot(True)
        self._zip_timer.timeout.connect(self._zip_poll)
        folder = downloads_dir()
        if folder.is_dir():
            self._dl_watch = QFileSystemWatcher([str(folder)], self)
            self._dl_watch.directoryChanged.connect(lambda _p: self._zip_timer.start(1500))
        QTimer.singleShot(2500, self._zip_poll)

    def _zip_poll(self, manual=False) -> bool:
        """Propose le zip de Luminescent le plus récent des Téléchargements."""
        if self._zip_asking or (self._zip_job is not None and self._zip_job.isRunning()):
            return True
        path, ver = find_update_zip()
        if path is None or (ver in self._zip_declined and not manual):
            return False
        self._zip_asking = True
        try:
            if not self.isVisible():
                self.showNormal()
            self.raise_()
            self.activateWindow()
            r = QMessageBox.question(
                self, "Mise à jour",
                f"Luminescent {ver} est dans tes Téléchargements ({path.name}).\n\n"
                "L'installer maintenant ? Luminescent sauvegarde la version actuelle, installe "
                "les modules s'il en faut, envoie la version sur GitHub puis redémarre.")
        finally:
            self._zip_asking = False
        if r != QMessageBox.Yes:
            self._zip_declined.add(ver)
            return True
        if self.lcd_page.job is not None and self.lcd_page.job.isRunning():
            self.notify("Attends la fin de l'envoi vers l'écran, puis clique sur Mettre à jour.",
                        error=True)
            return True
        self._zip_job = ZipUpdateJob(path, self)
        self._zip_job.done.connect(self._zip_done)
        self._zip_job.start()
        self.notify(f"Installation de la version {ver}…")
        return True

    def _zip_done(self, ver, deps_ok, git_msg, error):
        if error:
            QMessageBox.warning(self, "Mise à jour", f"Échec de la mise à jour : {error}\n\n"
                                "La version actuelle n'a pas bougé ou est sauvegardée "
                                "dans le dossier .backup.")
            return
        note = f"Version {ver} installée, {git_msg}."
        if not deps_ok:
            note += " Modules non installés : relance installer.bat."
        self.notify(note + " Redémarrage…", error=not deps_ok)
        QTimer.singleShot(2500, self._restart_app)

    def _restart_app(self):
        self._close_ipc()
        self.engine.stop()
        self.stop_stats()
        self.remote.stop()
        self.backend.disconnect()
        subprocess.Popen([sys.executable, str(APP_DIR / "luminescent.py")], cwd=str(APP_DIR))
        QApplication.quit()

    # --- mises à jour ---
    def check_update(self, silent=False):
        if not silent and self._zip_poll(manual=True):
            return
        repo = self.cfg["update_repo"]
        if not repo:
            if not silent:
                QMessageBox.information(
                    self, "Mettre à jour",
                    f"Tu as la dernière version ({APP_VERSION}).\n\n"
                    "Pour mettre à jour, télécharge simplement le zip envoyé par Claude : "
                    "Luminescent le repère dans tes Téléchargements et te propose de "
                    "l'installer.")
            return
        if self.update_job is not None and self.update_job.isRunning():
            return
        self.update_job = UpdateCheck(repo, self.cfg["update_branch"], self)
        self.update_job.result.connect(lambda v, e: self._update_checked(v, e, silent))
        self.update_job.start()
        if not silent:
            self.notify("Recherche d'une mise à jour…")

    def _update_checked(self, remote, error, silent):
        if error:
            if not silent:
                self.notify(f"Vérification impossible : {error}", error=True)
            return
        if version_tuple(remote) <= version_tuple(APP_VERSION):
            if not silent:
                self.notify(f"Luminescent est à jour ({APP_VERSION}).")
            return
        r = QMessageBox.question(
            self, "Mise à jour disponible",
            f"La version {remote} est disponible (tu as la {APP_VERSION}).\n\n"
            "L'installer maintenant ? La version actuelle sera sauvegardée.")
        if r != QMessageBox.Yes:
            return
        if self.lcd_page.job is not None and self.lcd_page.job.isRunning():
            self.notify("Attends la fin de l'envoi vers l'écran.", error=True)
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            new_ver, req_changed = install_update(self.cfg["update_repo"],
                                                  self.cfg["update_branch"])
            deps_ok = pip_install_requirements() if req_changed else True
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Mise à jour", f"Échec de la mise à jour : {exc}")
            return
        QApplication.restoreOverrideCursor()
        extra = "" if deps_ok else ("\n\nLes dépendances n'ont pas pu être installées : "
                                    "relance installer.bat.")
        if QMessageBox.question(self, "Mise à jour installée",
                                f"Version {new_ver} installée.{extra}\n\n"
                                "Redémarrer Luminescent maintenant ?") == QMessageBox.Yes:
            self._restart_app()

    # --- actions ---
    def open_profiles(self):
        if not self.backend.client:
            self.notify("Connecte-toi à OpenRGB d'abord.", error=True)
            return
        ProfilesDialog(self).exec()

    def open_settings(self):
        if SettingsDialog(self).exec():
            self.apply_opacity()
            self._update_activity()
            self.global_page.rebuild_targets(self.backend.devices)
            self.notify("Réglages enregistrés. L'effet verre change au prochain lancement.")

    # --- télécommande depuis le téléphone ---
    def apply_remote(self) -> str:
        if self.cfg.data.get("remote_enabled") and self.cfg.data.get("remote_token"):
            if not self.remote.running:
                return self.remote.start()
            return ""
        self.remote.stop()
        return ""

    def open_remote(self):
        RemoteDialog(self).exec()

    def restore_lights(self, reason="téléphone"):
        """Rallume l'éclairage tel qu'il était avant l'extinction."""
        state = self.cfg.data.get("last_state")
        name = self.cfg["startup_profile"]
        if not state and name in self.cfg["profiles"]:
            state = self.cfg["profiles"][name]
        if not state:
            self.notify("Aucun éclairage mémorisé : règle-le une fois dans l'appli.", error=True)
            return
        try:
            apply_state(self, state)
            self.lights_are_off = False
            LOG.info("Éclairage rallumé (%s)", reason)
        except Exception as exc:
            LOG.error("Rallumage impossible : %s", exc)

    def remote_action(self, action: str, force: bool):
        if self.writes_blocked():
            return
        self.notify(f"Téléphone : {action}")
        if action in ("shutdown", "restart"):
            label = "arrêt" if action == "shutdown" else "redémarrage"
            self.lights_off_now(f"{label} depuis le téléphone")
            self._session_ending = True
            cmd = ["shutdown", "/s" if action == "shutdown" else "/r", "/t", "0"]
            if force:
                cmd.append("/f")
            QTimer.singleShot(1200, lambda: self._power_command(cmd))
        elif action == "bios":
            self.lights_off_now("redémarrage vers le BIOS depuis le téléphone")
            self._session_ending = True
            QTimer.singleShot(1200, lambda: self._power_command(
                ["schtasks", "/run", "/tn", BIOS_TASK]))
        elif action == "sleep":
            self.lights_suspended = True
            self.lights_off_now("veille depuis le téléphone")
            QTimer.singleShot(1200, self._suspend)
        elif action == "lock":
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.user32.LockWorkStation()
        elif action == "lights_off":
            self.all_off()
        elif action == "lights_on":
            self.restore_lights()

    def _power_command(self, cmd):
        LOG.info("Commande d'alimentation : %s", " ".join(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode != 0:
            LOG.error("Arrêt refusé par Windows : %s", (r.stderr or r.stdout).strip())
            self._session_ending = False
            self.notify("Windows a refusé l'arrêt.", error=True)
            return
        QTimer.singleShot(120000, self._shutdown_timeout)   # arrêt bloqué par une appli ?

    def _shutdown_timeout(self):
        if getattr(self, "_session_ending", False):
            LOG.warning("Le PC tourne toujours 2 min après l'ordre d'arrêt : reprise normale")
            self._session_ending = False
            self.restore_lights("arrêt annulé")
            if self.backend.client is not None:
                self.poll.start(15000)

    def _suspend(self):
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.powrprof.SetSuspendState(False, False, False)

    def all_off(self):
        self.lights_are_off = True
        self.engine.stop()
        for d in self.backend.devices:
            try:
                off = next((m for m in d.modes if m.name.lower() in ("off", "éteint")), None)
                if off is not None:
                    d.set_mode(off)
                elif len(d.leds):
                    d.set_custom_mode()
                    d.set_color(RGBColor(0, 0, 0))
            except Exception as exc:
                self.notify(f"{d.name} : {exc}", error=True)
        self.notify("Tout est éteint.")

    # --- arrêt, veille et réveil de Windows ---
    def lights_off_now(self, reason):
        """Éteint tout immédiatement (arrêt ou veille de Windows). La carte mère garde
        ses prises ARGB alimentées PC éteint : sans ça, les LEDs restent allumées."""
        if not self.cfg.data.get("off_on_shutdown", True):
            return
        LOG.info("Extinction des LEDs (%s)", reason)
        self.lights_are_off = True
        self.engine.stop()
        self.stop_stats()
        self.poll.stop()
        for d in self.backend.devices:
            try:
                if len(d.leds):
                    d.set_custom_mode()
                    d.set_colors([RGBColor(0, 0, 0)] * len(d.leds), fast=True)
            except Exception as exc:
                LOG.warning("Extinction de %s impossible : %s", d.name, exc)
        LOG.info("LEDs éteintes")

    def on_resume(self):
        LOG.info("Réveil de Windows : remise en place de l'éclairage")
        self.lights_suspended = False
        self._profile_at = -1e9
        if self.backend.client is not None:
            self.poll.start(15000)
        if self.backend.client is None or not self.backend.server_up():
            self.start_connection()
        else:
            self.apply_startup_profile("réveil")
        QTimer.singleShot(5000, self.lcd_startup)

    def nativeEvent(self, event_type, message):
        try:
            is_msg = sys.platform == "win32" and bytes(event_type) == b"windows_generic_MSG"
        except Exception:
            is_msg = False
        if is_msg:
            try:
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x02B1:                     # WM_WTSSESSION_CHANGE
                    if msg.wParam == 7:                       # WTS_SESSION_LOCK
                        self.session_locked = True
                    elif msg.wParam == 8:                     # WTS_SESSION_UNLOCK
                        self.session_locked = False
                elif msg.message == 0x0011:                   # WM_QUERYENDSESSION
                    if not getattr(self, "_session_ending", False):
                        self._session_ending = True
                        self.lights_off_now("arrêt de Windows")
                elif msg.message == 0x0218:                   # WM_POWERBROADCAST
                    if msg.wParam == 0x0004:                  # PBT_APMSUSPEND
                        self.lights_suspended = True
                        self.lights_off_now("mise en veille")
                    elif msg.wParam in (0x0007, 0x0012) and getattr(self, "lights_suspended",
                                                                     False):
                        QTimer.singleShot(6000, self.on_resume)   # laisse le matériel se réveiller
            except Exception as exc:
                LOG.warning("Message Windows non traité : %s", exc)
        return super().nativeEvent(event_type, message)

    def setup_tray(self):
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = QIcon(str(ASSETS / "luminescent.ico")) if (ASSETS / "luminescent.ico").exists() \
            else self.windowIcon()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        menu.addAction("Ouvrir Luminescent", self.restore_from_tray)
        menu.addAction("Tout éteindre", self.all_off)
        menu.addAction("Téléphone…", lambda: (self.restore_from_tray(), self.open_remote()))
        menu.addSeparator()
        menu.addAction("Quitter", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: reason == QSystemTrayIcon.Trigger and self.restore_from_tray())
        self.tray.show()

    def restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # --- instance unique : ordres reçus d'un autre lancement ou du terminal ---
    def _start_ipc(self):
        from PySide6.QtNetwork import QLocalServer
        QLocalServer.removeServer(IPC_NAME)
        self.ipc = QLocalServer(self)
        if not self.ipc.listen(IPC_NAME):
            LOG.warning("Canal local indisponible : %s", self.ipc.errorString())
            return
        self.ipc.newConnection.connect(self._ipc_connection)

    def _ipc_connection(self):
        while self.ipc.hasPendingConnections():
            sock = self.ipc.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._ipc_read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _ipc_read(self, sock):
        msg = bytes(sock.readAll()).decode("utf-8", "ignore").strip().lower()
        if msg == "quit":
            LOG.info("Fermeture demandée depuis le terminal")
            QTimer.singleShot(0, self.quit_app)
        elif msg == "show":
            self.restore_from_tray()

    def _close_ipc(self):
        if getattr(self, "ipc", None) is not None:
            self.ipc.close()          # le nouveau lancement doit pouvoir prendre la place

    def quit_app(self):
        self._quitting = True
        self.close()

    def closeEvent(self, e):
        if (self.cfg.data.get("tray", True) and getattr(self, "tray", None)
                and not getattr(self, "_quitting", False)):
            e.ignore()
            self.hide()
            if not self.cfg.data.get("tray_told", False):
                self.tray.showMessage(APP_NAME, "Luminescent continue en arrière-plan "
                                      "(animations et écran LCD). Clic droit sur l'icône "
                                      "pour quitter.", self.tray.icon(), 4000)
                self.cfg["tray_told"] = True
            return
        self.engine.stop()
        self.stop_stats()
        if getattr(self, "remote", None) is not None:
            self.remote.stop()
        self.backend.disconnect()
        if getattr(self, "tray", None):
            self.tray.hide()
        super().closeEvent(e)
        QApplication.quit()


# --------------------------------------------------------------------------
# Style
# --------------------------------------------------------------------------

def build_qss(accent: str = PERI, accent_text: str = "#0F0C1A") -> str:
    grad = f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {TEAL}, stop:0.5 {PERI}, stop:1 {LAV})"
    soft = ("qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(143,227,218,0.22), "
            "stop:1 rgba(195,166,240,0.22))")
    mono = '"Cascadia Mono", "Cascadia Code", "Consolas"'
    return f"""
    QWidget {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 10pt;
               color: {TEXT}; }}
    QMainWindow, #root, QScrollArea, QScrollArea > QWidget > QWidget,
    QStackedWidget, QStatusBar {{ background: transparent; }}
    QDialog, QMessageBox, QInputDialog, QFileDialog {{ background: #15122A; }}
    QToolTip {{ background: #1C1832; color: {TEXT}; border: 1px solid rgba(195,166,240,0.35);
                padding: 6px 9px; border-radius: 8px; }}
    #mono, #toast {{ font-family: {mono}; font-size: 9pt; }}
    #monoHint {{ font-family: {mono}; font-size: 8.5pt; color: {MUTED}; }}
    #titleName {{ font-family: "Bahnschrift"; font-size: 11pt; font-weight: 600;
                  letter-spacing: 1.5px; }}
    #titleVersion {{ font-family: {mono}; color: {MUTED}; font-size: 8.5pt; }}
    QPushButton#winBtn, QPushButton#winClose {{ background: transparent; border: none;
                  border-radius: 8px; padding: 0; color: {MUTED}; font-size: 11pt; }}
    QPushButton#winBtn:hover {{ background: rgba(255,255,255,0.08); color: {TEXT}; }}
    QPushButton#winClose:hover {{ background: rgba(240,98,126,0.85); color: white; }}
    #side {{ background: rgba(255,255,255,0.018);
             border-right: 1px solid rgba(255,255,255,0.06); }}
    #pageTitle {{ font-family: "Bahnschrift"; font-size: 25pt; font-weight: 700;
                  letter-spacing: 0.3px; color: white; }}
    #sectionTitle {{ font-family: "Bahnschrift"; font-size: 12pt; font-weight: 600;
                     color: {TEAL}; }}
    #card {{ background: transparent; border: none; }}
    #tileTitle {{ font-family: "Bahnschrift"; font-size: 10.5pt; font-weight: 600;
                  color: {TEAL}; }}
    #tileValue {{ font-family: "Bahnschrift"; font-size: 17pt; font-weight: 700;
                  color: white; }}
    #colHead {{ font-family: {mono}; color: {MUTED}; font-size: 8.5pt; }}
    #hint {{ color: {MUTED}; }}
    #section {{ background: rgba(255,255,255,0.032); border: 1px solid rgba(255,255,255,0.075);
                border-radius: 16px; }}
    #popupCard {{ background: rgba(22,18,38,0.97); border: 1px solid rgba(195,166,240,0.32);
                  border-radius: 16px; }}
    #nav {{ background: transparent; border: none; outline: none; }}
    #nav::item {{ padding: 10px 10px; border-radius: 10px; margin: 2px 0; color: {TEXT};
                  border: 1px solid transparent; }}
    #nav::item:selected {{ background: {soft}; color: {TEXT};
                           border: 1px solid rgba(195,166,240,0.35); }}
    #nav::item:hover:!selected {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                         stop:0 rgba(143,227,218,0.10), stop:1 rgba(195,166,240,0.04));
                         border: 1px solid rgba(143,227,218,0.18); }}
    QPushButton {{ background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.10);
                   border-radius: 10px; padding: 8px 16px; }}
    QPushButton:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                         stop:0 rgba(143,227,218,0.16), stop:1 rgba(195,166,240,0.18));
                         border: 1px solid rgba(195,166,240,0.55); color: white; }}
    QPushButton:pressed {{ background: rgba(127,139,234,0.10); }}
    QPushButton:focus {{ border: 1px solid {LAV}; }}
    QPushButton:disabled {{ color: rgba(236,233,248,0.30); background: rgba(255,255,255,0.02);
                            border-color: rgba(255,255,255,0.05); }}
    QPushButton#primary {{ background: {grad}; color: {accent_text}; font-weight: 600;
                           border: 1px solid rgba(255,255,255,0.28); }}
    QPushButton#primary:hover {{ border: 1px solid rgba(255,255,255,0.75); }}
    QPushButton#primary:pressed {{ border: 1px solid rgba(255,255,255,0.35); }}
    QPushButton#primary:disabled {{ background: rgba(127,139,234,0.14);
                                    color: rgba(236,233,248,0.38);
                                    border: 1px solid rgba(255,255,255,0.06); }}
    QPushButton#pill {{ border-radius: 14px; padding: 6px 14px; font-size: 9.5pt; }}
    QPushButton#pill:checked {{ background: {grad}; color: {accent_text}; font-weight: 600;
                                border: 1px solid rgba(255,255,255,0.35); }}
    QComboBox, QSpinBox, QLineEdit {{ background: rgba(8,6,16,0.38);
                   border: 1px solid rgba(255,255,255,0.10); border-radius: 9px;
                   padding: 6px 9px; min-height: 22px; selection-background-color: {PERI}; }}
    QComboBox:hover, QSpinBox:hover, QLineEdit:hover {{ border: 1px solid rgba(195,166,240,0.35); }}
    QComboBox:focus, QSpinBox:focus, QLineEdit:focus {{ border: 1px solid {LAV}; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox QAbstractItemView {{ background: #1A1630; border: 1px solid rgba(195,166,240,0.30);
                   border-radius: 8px; selection-background-color: rgba(127,139,234,0.35);
                   outline: none; padding: 4px; }}
    QSpinBox::up-button, QSpinBox::down-button {{ width: 18px; border: none;
                   background: transparent; }}
    QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,0.09);
                                  border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {grad}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ background: {TEXT}; border: 3px solid {PERI};
                   width: 10px; height: 10px; margin: -6px 0; border-radius: 8px; }}
    QSlider::handle:horizontal:hover {{ border: 3px solid {LAV}; }}
    QCheckBox {{ spacing: 9px; padding: 2px 0; }}
    QCheckBox:hover {{ color: white; }}
    QCheckBox::indicator {{ width: 17px; height: 17px; border-radius: 6px;
                            border: 1px solid rgba(255,255,255,0.20); background: rgba(8,6,16,0.35); }}
    QCheckBox::indicator:hover {{ border: 1px solid {LAV}; }}
    QCheckBox::indicator:checked {{ background: {grad}; border: 1px solid rgba(255,255,255,0.35); }}
    QProgressBar {{ background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.08);
                    border-radius: 9px; min-height: 18px; text-align: center; color: {TEXT};
                    font-family: {mono}; font-size: 8.5pt; }}
    QProgressBar::chunk {{ background: {grad}; border-radius: 8px; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 6px 2px; }}
    QScrollBar::handle:vertical {{ background: rgba(195,166,240,0.22); border-radius: 3px;
                                   min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: rgba(195,166,240,0.40); }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QMenu {{ background: #1A1630; border: 1px solid rgba(195,166,240,0.30); border-radius: 10px;
             padding: 5px; }}
    QMenu::item {{ padding: 7px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: rgba(127,139,234,0.30); }}
    #toast {{ padding: 2px 0; color: {MUTED}; }}
    #footer {{ background: transparent; border-top: 1px solid rgba(255,255,255,0.06); }}
    QSizeGrip {{ width: 14px; height: 14px; }}
    """


# Une seule instance : les lancements suivants (et « --quit ») parlent à celle qui tourne
IPC_NAME = "luminescent-" + "".join(c for c in (os.environ.get("USERNAME") or "user")
                                    if c.isascii() and c.isalnum())


def ipc_send(message: str, timeout_ms: int = 800) -> bool:
    """Envoie « show » ou « quit » à l'instance déjà lancée. Faux si aucune."""
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(message.encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return True


def _excepthook(kind, value, tb):
    import traceback
    LOG.error("Erreur non gérée :\n%s", "".join(traceback.format_exception(kind, value, tb)))
    sys.__excepthook__(kind, value, tb)


def main():
    sys.excepthook = _excepthook
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    if "--quit" in sys.argv:                  # luminescent.py --quit : ferme l'instance lancée
        sys.exit(0 if ipc_send("quit") else 1)
    if ipc_send("ping" if "--tray" in sys.argv else "show"):
        sys.exit(0)                           # déjà lancé : la fenêtre revient devant
    if (ASSETS / "luminescent.ico").exists():
        app.setWindowIcon(QIcon(str(ASSETS / "luminescent.ico")))
    if sys.platform == "win32":  # icône propre dans la barre des tâches
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Luminescent.App")
        except Exception:
            pass
    app.setStyleSheet(build_qss())
    app.setQuitOnLastWindowClosed(False)
    app.installEventFilter(WheelGuard(app))   # la molette fait défiler les pages
    win = MainWindow()
    app.commitDataRequest.connect(lambda _m: getattr(win, "_session_ending", False) or (
        setattr(win, "_session_ending", True), win.lights_off_now("fin de session")))
    if "--tray" in sys.argv and getattr(win, "tray", None):
        pass                      # démarre caché, seulement l'icône
    else:
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
