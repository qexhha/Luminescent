#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Orbit — les apps du PC et du rig au même endroit. Luminescent, l'une d'elles, pilote l'éclairage RGB.
(Ce fichier garde son premier nom : les raccourcis et les mises à jour déjà installés le cherchent ainsi.)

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

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QObject, QPointF, QRect,
                            QRectF, QSize, QThread, QTimer, QUrl, QVariantAnimation, Signal, Qt)
from PySide6.QtGui import (QBrush, QColor, QFont, QFontDatabase, QIcon, QImage,
                           QKeySequence, QLinearGradient, QPainter, QPen, QPixmap,
                           QRadialGradient, QShortcut, QDesktopServices)
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
    QLabel, QLayout, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QGraphicsEffect, QProgressBar,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QStyle,
    QStyledItemDelegate, QVBoxLayout, QWidget,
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


APP_NAME = "Orbit"                      # Luminescent est devenu l'app des LEDs, à l'intérieur d'Orbit
APP_DIR = Path(__file__).resolve().parent
try:
    APP_VERSION = (APP_DIR / "VERSION").read_text("utf-8").strip() or "0.0.0"
except OSError:
    APP_VERSION = "0.0.0"
_APPDATA = Path(os.environ.get("APPDATA", str(Path.home())))
CONFIG_DIR = _APPDATA / "Luminescent"   # nom d'origine gardé : réglages, séances et profils y sont déjà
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

try:  # navigateur intégré (page RaceControl) : à importer avant la création de QApplication
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
    HAVE_WEB = True
except Exception as _exc:
    HAVE_WEB = False
    LOG.warning("QtWebEngine indisponible : %s", _exc)

try:
    import liveries
except Exception as _exc:
    liveries = None
    LOG.warning("Module liveries indisponible : %s", _exc)

try:
    import raceevents
except Exception as _exc:
    raceevents = None
    LOG.warning("Module raceevents indisponible : %s", _exc)

try:
    import rushsync_core as rushsync
except Exception as _exc:            # numpy absent, par ex. : la page RushSync s'efface
    rushsync = None
    LOG.warning("Module rushsync_core indisponible : %s", _exc)

try:                                 # RaceTrace : télémétrie et analyse de conduite (numpy requis)
    import rt_rec
    import rt_server
    import rt_setup
    import rt_store
    import rt_voice
except Exception as _exc:
    rt_rec = rt_server = rt_setup = rt_store = rt_voice = None
    LOG.warning("RaceTrace indisponible : %s", _exc)

try:
    import simr
except Exception as _exc:             # sans lui, l'onglet SpaceRace n'a pas de lanceur
    simr = None
    LOG.warning("Module simr indisponible : %s", _exc)

try:
    import rubans
except Exception as _exc:            # fichier absent : le reste de l'appli fonctionne
    rubans = None
    LOG.warning("Module rubans indisponible : %s", _exc)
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
    "HEADSET_STAND": "Support casque", "GAMEPAD": "Manette", "LIGHT": "Lumière",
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
TEXT = "#ECEAF5"
MUTED = "#8E89A8"
TEAL = "#C3A0F5"
PERI = "#A98CF5"
LAV = "#E79AD3"
OK = "#5BE49B"
ERR = "#F29AAE"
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
# Thèmes : SpaceRace garde la palette d'origine (verre noir, violet) ; l'onglet Luminescent
# est « nuit » (azur et turquoise). Les couleurs de l'interface passent par uc()/uq()/uh() :
# avec le thème d'origine elles sont renvoyées telles quelles, avec les autres elles sont traduites.
# Les couleurs de LED (aperçus, pastilles, profils) ne passent jamais par là.
# --------------------------------------------------------------------------
class Theme:
    def __init__(self, name: str, dark: bool, tokens: dict, rgbmap=None, hexmap=None,
                 bg=(9, 9, 14), accent_text="#160B22"):
        self.name, self.dark = name, dark
        self.__dict__.update(tokens)
        self.rgbmap = dict(rgbmap or {})
        self.hexmap = {k.upper(): v for k, v in (hexmap or {}).items()}
        self.bg = bg
        self.accent_text = accent_text

    def c(self, r, g, b, a=255) -> QColor:
        m = self.rgbmap.get((r, g, b))
        if m is None:
            return QColor(r, g, b, a)
        (r2, g2, b2), k = m
        return QColor(r2, g2, b2, max(0, min(255, int(round(a * k)))))

    def rgba(self, r, g, b, a=255):
        """Même conversion que c(), en tuple (r, g, b, a) : sert au fondu entre deux thèmes."""
        m = self.rgbmap.get((r, g, b))
        if m is None:
            return (r, g, b, a)
        (r2, g2, b2), k = m
        return (r2, g2, b2, max(0, min(255, int(round(a * k)))))

    def q(self, r, g, b, a=1.0) -> str:
        m = self.rgbmap.get((r, g, b))
        if m is not None:
            (r, g, b), k = m
            a = max(0.0, min(1.0, a * k))
        return "rgba(%d,%d,%d,%s)" % (r, g, b, ("%.3f" % a).rstrip("0").rstrip("."))

    def h(self, s: str) -> str:
        return self.hexmap.get(s.upper(), s)

    def bg_color(self, alpha: int) -> QColor:
        return QColor(self.bg[0], self.bg[1], self.bg[2], alpha)


def mix_rgba(a, b, k: float):
    """Mélange deux couleurs (r, g, b, a) : k = 0 donne a, k = 1 donne b."""
    k = max(0.0, min(1.0, float(k)))
    return tuple(int(round(x + (y - x) * k)) for x, y in zip(a, b))


SPACERACE_THEME = Theme("spacerace", True, dict(
    text=TEXT, muted=MUTED, teal=TEAL, peri=PERI, lav=LAV, ok=OK, err=ERR, warn=WARN,
    hairline=HAIRLINE))

# Clair : perle bleutée, cartes blanches translucides, accent azur et turquoise
LIGHT_THEME = Theme("luminescent", False, dict(
    text="#151B2E", muted="#46506A", teal="#1A5FD0", peri="#2F7BF5", lav="#0E9488",
    ok="#0F7A50", err="#B52F49", warn="#9A5B0E", hairline="#CBD3E1"),
    rgbmap={
        (255, 255, 255): ((24, 34, 60), 2.0),      # voiles blancs -> encre
        (0, 0, 0): ((24, 34, 60), 0.5),
        (195, 160, 245): ((43, 120, 240), 1.15),   # lavande -> azur
        (231, 154, 211): ((16, 166, 152), 1.1),    # rose -> turquoise
        (9, 9, 14): ((255, 255, 255), 0.82),       # cartes
        (6, 6, 9): ((255, 255, 255), 1.0),
        (14, 20, 24): ((255, 255, 255), 1.0),
        (8, 8, 12): ((247, 249, 253), 1.0),
        (12, 12, 18): ((255, 255, 255), 1.0),
        (111, 106, 136): ((124, 135, 155), 1.0),
        (240, 98, 126): ((214, 69, 100), 1.0),
        (242, 154, 174): ((181, 47, 73), 1.0),
        (236, 234, 245): ((21, 27, 46), 1.0),
    },
    hexmap={
        "#ECEAF5": "#151B2E", "#FFFFFF": "#0A1020", "WHITE": "#0A1020",
        "#B9B4D0": "#4A5469", "#C9C5DD": "#38425A", "#A7A2BF": "#4E586F",
        "#8E89A8": "#46506A", "#6F6A88": "#7C879B",
        "#C3A0F5": "#1A5FD0", "#A98CF5": "#2F7BF5", "#E79AD3": "#0E9488",
        "#5BE49B": "#0F7A50", "#F29AAE": "#B52F49", "#F3C27B": "#9A5B0E", "#F2C17E": "#9A5B0E",
        "#D4B8F8": "#4F92F7", "#E6D3FF": "#BCD6FF", "#AB86EA": "#1F5FCB", "#160B22": "#FFFFFF",
        "#0C0C12": "#F6F8FC", "#111118": "#FFFFFF", "#08080C": "#EEF2F8", "#3A3550": "#CBD3E1",
        "#9C97B5": "#F2F5FA", "#4D4866": "#BAC4D6",
    },
    bg=(216, 224, 238), accent_text="#FFFFFF")

# Nuit : l'onglet Luminescent sur le même fond cosmos que le reste, accents azur et turquoise.
# (Pour revenir à l'ancien onglet clair : LUM_THEME = LIGHT_THEME.)
NIGHT_THEME = Theme("luminescent-nuit", True, dict(
    text=TEXT, muted=MUTED, teal="#7FB6FF", peri="#6EA8FF", lav="#4FD6C2", ok=OK, err=ERR,
    warn=WARN, hairline="#2A3350"),
    rgbmap={
        (195, 160, 245): ((110, 168, 255), 1.0),   # lavande -> azur
        (231, 154, 211): ((64, 208, 190), 1.0),    # rose -> turquoise
        (120, 100, 235): ((70, 130, 235), 1.0),    # lueur du coin -> bleu
        (9, 9, 14): ((8, 12, 24), 1.0),            # cartes, un peu plus bleutées
        (6, 6, 9): ((5, 8, 16), 1.0),
        (14, 20, 24): ((10, 16, 28), 1.0),
        (8, 8, 12): ((7, 10, 20), 1.0),
        (12, 12, 18): ((10, 14, 26), 1.0),
    },
    hexmap={
        "#C3A0F5": "#7FB6FF", "#A98CF5": "#6EA8FF", "#E79AD3": "#4FD6C2",
        "#D4B8F8": "#A9CEFF", "#E6D3FF": "#D6E7FF", "#AB86EA": "#4F86E8", "#160B22": "#07101F",
        "#0C0C12": "#080C18", "#111118": "#0A1020", "#08080C": "#070A14", "#3A3550": "#2A3350",
    },
    bg=(7, 10, 20), accent_text="#07101F")
LUM_THEME = NIGHT_THEME

THEME = SPACERACE_THEME
GLASS_DEFAULT_OPACITY = 88      # % d'opacité du fond par défaut (réglable dans Réglages)
TAB_FADE_MS = 240               # durée du fondu de teinte du fond entre deux apps


def uc(r, g, b, a=255) -> QColor:
    """Couleur d'interface (QColor) dans le thème actif."""
    return THEME.c(r, g, b, a)


def uq(r, g, b, a=1.0) -> str:
    """Couleur d'interface au format « rgba() » d'une feuille de style."""
    return THEME.q(r, g, b, a)


def uh(s: str) -> str:
    """Couleur d'interface en hexadécimal (ou « white ») dans le thème actif."""
    return THEME.h(s)


def set_theme(t: Theme) -> Theme:
    """Change le thème actif : palette du module et conversions. Renvoie l'ancien."""
    global THEME, TEXT, MUTED, TEAL, PERI, LAV, OK, ERR, WARN, HAIRLINE
    global GRAPHITE, STEEL, DEFAULT_ACCENT
    old = THEME
    THEME = t
    TEXT, MUTED, TEAL, PERI, LAV = t.text, t.muted, t.teal, t.peri, t.lav
    OK, ERR, WARN, HAIRLINE = t.ok, t.err, t.warn, t.hairline
    GRAPHITE, STEEL, DEFAULT_ACCENT = t.text, t.muted, t.peri
    return old


class theme_scope:
    """with theme_scope(LUM_THEME): ... construit des widgets avec ce thème, puis revient au précédent."""

    def __init__(self, t: Theme):
        self.t = t

    def __enter__(self):
        self.old = set_theme(self.t)
        return self.t

    def __exit__(self, *exc):
        set_theme(self.old)
        return False


# --------------------------------------------------------------------------
# Langue de l'interface (FR par défaut, EN au choix dans la barre de titre)
# --------------------------------------------------------------------------
LANG = "fr"

EN = {
    # RaceTrace
    "07 — télémétrie": "07 — telemetry", "télémétrie": "telemetry",
    "Roule, Orbit enregistre. Ici : où tu perds du temps, et pourquoi.":
        "Drive, Orbit records. Here: where you lose time, and why.",
    "Ouvrir dans une grande fenêtre": "Open in a large window",
    "RaceTrace ne peut pas démarrer": "RaceTrace can't start",
    "RaceTrace a besoin de numpy. Relance installer.bat dans le dossier de l'appli, puis rouvre Orbit.":
        "RaceTrace needs numpy. Run installer.bat again in the app folder, then reopen Orbit.",
    "Le navigateur intégré n'est pas disponible : clique sur « Ouvrir dans ton navigateur », en haut à droite.":
        "The built-in browser isn't available: click “Open in your browser”, top right.",
    # navigation, barre de titre, menu
    "Tout l'éclairage": "All lighting", "Écran LCD": "LCD screen",
    "// vue": "// view", "// appareils": "// devices",
    "Profils": "Profiles", "Téléphone": "Phone", "Redétecter": "Rescan",
    "Réglages": "Settings", "Mettre à jour": "Update", "Tout éteindre": "All off",
    "actif": "on", "Réduire": "Minimize", "Agrandir": "Maximize", "Fermer": "Close",
    "Aucun appareil": "No device", "Bus libéré pour l'écran": "Bus freed for the screen",
    "Langue de l'interface": "Interface language",
    "Redémarrage pour changer de langue…": "Restarting to switch language…",
    # état de la connexion
    "Connexion…": "Connecting…", "Attente du service OpenRGB…": "Waiting for the OpenRGB service…",
    "Démarrage d'OpenRGB…": "Starting OpenRGB…", "Connexion refusée": "Connection refused",
    "Attente du serveur OpenRGB…": "Waiting for the OpenRGB server…",
    "Connecté, détection du matériel…": "Connected, detecting hardware…",
    "Connexion perdue. Nouvelle tentative…": "Connection lost. Retrying…",
    "En attente d'OpenRGB": "Waiting for OpenRGB", "Réessayer la connexion": "Retry connection",
    "L'appli pilote l'éclairage à travers le serveur d'OpenRGB. Ouvre OpenRGB, onglet « SDK "
    "Server », puis clique sur « Start Server ». Tu peux aussi indiquer l'emplacement "
    "d'OpenRGB.exe dans Réglages pour qu'il soit lancé automatiquement.":
        "The app drives the lighting through the OpenRGB server. Open OpenRGB, “SDK Server” "
        "tab, then click “Start Server”. You can also set the location of OpenRGB.exe in "
        "Settings so it starts automatically.",
    # page « Tout l'éclairage »
    "01 — effet global": "01 — global effect",
    "Un seul effet, synchronisé sur les appareils choisis.":
        "One effect, synced across the devices you pick.",
    "Matériel": "Hardware", "LEDs": "LEDs", "Effet": "Effect", "Couleurs": "Colors",
    "Vitesse": "Speed", "Luminosité": "Brightness", "Lent": "Slow", "Rapide": "Fast",
    "Sombre": "Dim", "Vif": "Bright", "Appliquer": "Apply", "Arrêter": "Stop",
    "Copier le code couleur": "Copy color code", "aperçu en direct": "live preview",
    "Appareils concernés": "Target devices",
    "Les effets animés tournent tant que l'appli est ouverte. Pour un éclairage qui reste "
    "sans l'appli, utilise les modes matériels de chaque appareil.":
        "Animated effects run while the app is open. For lighting that stays without the "
        "app, use each device's hardware modes.",
    "Aucun appareil détecté pour l'instant.": "No device detected yet.",
    "aucune LED configurée": "no LED configured",
    "appareil": "device", "appareils": "devices",
    "Hors ligne": "Offline", "en attente du serveur OpenRGB": "waiting for the OpenRGB server",
    "pilotées via OpenRGB": "driven through OpenRGB",
    "Animation en cours": "Animation running", "Mode intégré": "Built-in mode",
    "Prêt à appliquer": "Ready to apply", "Statistiques": "Stats",
    "valeurs en défilement": "rotating values", "Média affiché": "Media shown",
    "image ou GIF de Luminescent": "image or GIF from Luminescent",
    "Par défaut": "Default", "animation d'origine": "stock animation",
    "Active au moins un appareil.": "Turn on at least one device.",
    "Chaque réglage s'applique tout de suite": "Every change applies right away",
    "En pause": "Paused",
    "Clic droit : supprimer": "Right-click: delete",
    "Effet appliqué.": "Effect applied.",
    "Animation en cours. Elle s'arrête si tu fermes l'appli.":
        "Animation running. It stops if you quit the app.",
    "Animation arrêtée.": "Animation stopped.", "Copié": "Copied",
    "Ajouter une couleur": "Add a color",
    "Clic : changer la couleur · clic droit : la retirer":
        "Click: change the color · right-click: remove it",
    "Désactivé par défaut : écrire en continu sur le GPU peut gêner l'écran LCD. "
    "Modifiable dans Réglages.":
        "Off by default: writing to the GPU continuously can disturb the LCD screen. "
        "Can be changed in Settings.",
    # effets
    "Couleur fixe": "Static color", "Respiration": "Breathing", "Arc-en-ciel": "Rainbow",
    "Vague arc-en-ciel": "Rainbow wave", "Fondu entre couleurs": "Color fade",
    "Comète": "Comet", "Éteint": "Off",
    # types d'appareils
    "Carte mère": "Motherboard", "Mémoire": "Memory", "Carte graphique": "Graphics card",
    "Refroidissement": "Cooling", "Bande LED": "LED strip", "Clavier": "Keyboard",
    "Souris": "Mouse", "Tapis": "Mousepad", "Casque": "Headset",
    "Support casque": "Headset stand", "Manette": "Gamepad", "Enceinte": "Speaker",
    "Virtuel": "Virtual", "Stockage": "Storage", "Boîtier": "Case", "Autre": "Other",
    "Appareil": "Device", "Choisir une couleur": "Pick a color",
    "Préréglages": "Presets", "Enregistrer": "Save", "Décrire une ambiance": "Describe a mood",
    "Nom du préréglage": "Preset name", "Supprimer ce préréglage ?": "Delete this preset?",
    "Préréglage enregistré": "Preset saved", "Mon ambiance": "My mood", "Live": "Live",
    "Assistant d'ambiance": "Mood assistant",
    "Décris l'éclairage que tu veux": "Describe the lighting you want",
    "Ex. : un fondu lent bleu nuit et violet, comme une aurore":
        "E.g.: a slow fade of midnight blue and purple, like an aurora",
    "Envoyer": "Send", "Enregistrer comme préréglage": "Save as preset", "Clé IA…": "AI key…",
    "IA Claude": "Claude AI", "Hors ligne": "Offline", "Réflexion…": "Thinking…",
    "IA indisponible": "AI unavailable", "Réponse de l’interprète local": "Local interpreter's answer",
    "Clé IA": "AI key", "clé API refusée": "API key rejected",
    "Sans clé API, un interprète local comprend les couleurs, les ambiances et les vitesses. "
    "Ajoute une clé Anthropic (« Clé IA… ») pour des demandes libres.":
        "Without an API key, a local interpreter understands colors, moods and speeds. Add an "
        "Anthropic key (“AI key…”) for free-form requests.",
    "Clé API Anthropic (console.anthropic.com), payante à l'usage. Laisse vide pour "
    "l'interprète local. Elle reste sur ce PC, dans la config d'Orbit.":
        "Anthropic API key (console.anthropic.com), pay as you go. Leave empty for the local "
        "interpreter. It stays on this PC, in Orbit's config.",
    "Dis-moi l'ambiance voulue : une fête, Noël, « océan calme », « rouge et or qui respire "
    "doucement »… Je l'applique tout de suite, et tu peux affiner : « plus lent », « plus "
    "sombre », « ajoute du rose ».":
        "Tell me the mood you want: a party, Christmas, “calm ocean”, “red and gold breathing "
        "softly”… I apply it right away, and you can refine: “slower”, “darker”, “add pink”.",
    "Je n'ai reconnu ni couleur ni ambiance. Essaie par exemple : « Noël », « fondu lent "
    "bleu nuit et violet », « océan calme », « rouge fixe tamisé ».":
        "I didn't recognise a color or a mood. Try for example: “Christmas”, “slow fade midnight "
        "blue and purple”, “calm ocean”, “dim static red”.",
    "Je n'ai pas pu composer cet éclairage.": "I couldn't build that lighting.",
    "lent": "slow", "rapide": "fast", "moyen": "medium", "couleurs": "colors",
    "Noël": "Christmas", "Minuit": "Midnight", "Aurore boréale": "Northern lights",
    "Coucher de soleil": "Sunset", "Océan": "Ocean", "Braise": "Embers", "Forêt": "Forest",
    "Ambiance perso": "Custom mood", "Fête": "Party", "Ambiance": "Mood",
    "couleur unique": "single color", "Connecté à OpenRGB": "Connected to OpenRGB",
    # pages appareil et écran
    "03 — appareil": "03 — device", "02 — écran": "02 — screen",
    "Prépare une image ou un GIF au format exact de l'écran de la carte graphique, puis "
    "envoie-le sans conflit avec l'éclairage.":
        "Prepare an image or a GIF in the exact format of the graphics card's screen, then "
        "send it without clashing with the lighting.",
    "Mode matériel": "Hardware mode",
    "Géré par l'appareil lui-même. Une fois enregistré, il reste actif sans l'appli.":
        "Handled by the device itself. Once saved, it stays active without the app.",
    "Couleur rapide": "Quick color", "Zones et prises": "Zones and headers",
    "Média": "Media", "Texte": "Text", "Réglages du média": "Media settings",
    "Envoi vers l'écran": "Send to the screen", "Animations Gigabyte": "Gigabyte animations",
    "Statistiques du GPU": "GPU stats", "Si l'écran se fige": "If the screen freezes",
}

EN.update({
    # --- rubans du rig ---
    "03 — rig": "03 — rig", "Rubans du rig": "Rig strips", "Bluetooth": "Bluetooth",
    "Les rubans Lotus Lantern (Bluetooth) du groupe « rig » : un seul réglage pour tous. Ferme l'appli Lotus Lantern sur le téléphone, un ruban n'accepte qu'une connexion à la fois.":
        "The Lotus Lantern (Bluetooth) strips of the “rig” group: one setting for all of them. Close the Lotus Lantern app on your phone, a strip only accepts one connection at a time.",
    "Rubans": "Strips", "Réglage du groupe": "Group setting", "Allumés": "On", "Fixe": "Static",
    "Effets du ruban": "Strip effects", "Couleur": "Colour", "Effet n°": "Effect no.",
    "Étalonnage des teintes": "Hue calibration",
    "Affiche la même couleur sur le PC et sur les rubans, puis baisse le rouge, le vert ou le bleu des rubans jusqu'à ce que la teinte soit la même que celle des LEDs du PC.":
        "Shows the same colour on the PC and on the strips, then lowers the strips' red, green or blue until the hue matches the PC's LEDs.",
    "Blanc": "White", "Rouge": "Red", "Vert": "Green", "Bleu": "Blue", "Orange": "Orange",
    "Violet": "Purple", "Rouge des rubans": "Strips' red", "Vert des rubans": "Strips' green",
    "Bleu des rubans": "Strips' blue", "Réinitialiser l'étalonnage": "Reset calibration",
    "Ajouter un ruban": "Add a strip",
    "Allume le ruban, ferme Lotus Lantern sur le téléphone, puis cherche.":
        "Turn the strip on, close Lotus Lantern on your phone, then search.",
    "Rechercher les rubans à proximité": "Search for nearby strips",
    "Aucun ruban : utilise la recherche ci-dessous.": "No strip: use the search below.",
    "Retirer": "Remove", "Recherche en cours (6 s)…": "Searching (6 s)…",
    "Aucun nouveau ruban trouvé.": "No new strip found.", "Rubans trouvés :": "Strips found:",
    "Ruban ajouté.": "Strip added.",
    "en attente": "waiting", "connexion…": "connecting…", "connecté": "connected",
    "occupé : ferme Lotus Lantern sur le téléphone": "busy: close Lotus Lantern on your phone",
    "hors de portée, nouvel essai…": "out of range, retrying…", "désactivé": "disabled",
    # --- lumières de course ---
    "Lumières de course": "Race lights", "LMU": "LMU", "04 — course": "04 — race",
    "Les lumières changent selon ce qui se passe dans Le Mans Ultimate : drapeaux, contacts, pénalités, meilleur tour. Lecture seule de la mémoire partagée du jeu.":
        "The lights change with what happens in Le Mans Ultimate: flags, contacts, penalties, best lap. Read-only access to the game's shared memory.",
    "État": "Status", "PC (couleur fixe)": "PC (solid colour)", "Sans fait de course": "No race event",
    "Ma couleur": "My colour", "Respiration de ma couleur": "Breathing in my colour",
    "Sensibilité au contact": "Contact sensitivity",
    "plus bas = plus sensible ; à régler après quelques tours": "lower = more sensitive; adjust after a few laps",
    "Faits de course": "Race events",
    "Active, choisis la couleur et l'effet. « Tester » joue la scène sur les rubans sans lancer le jeu.":
        "Switch on, pick the colour and the effect. “Test” plays the scene on the strips without starting the game.",
    "Tester": "Test", "// tant que ça dure": "// while it lasts", "// éclats": "// flashes",
    "Drapeau rouge": "Red flag", "Drapeau vert / reprise": "Green flag / restart", "Contact": "Contact",
    "Damier (arrivée)": "Chequered flag (finish)", "Pénalité": "Penalty",
    "Neutralisation (FCY)": "Full course yellow (FCY)", "Meilleur tour personnel": "Personal best lap",
    "Drapeau jaune": "Yellow flag", "Drapeau bleu": "Blue flag",
    "tant que la course est arrêtée": "while the race is stopped",
    "éclat au départ ou à la reprise": "flash at the start or restart", "éclat après un choc": "flash after an impact",
    "éclat quand tu passes la ligne": "flash when you cross the line",
    "éclat quand une pénalité tombe": "flash when a penalty is given",
    "tant que la neutralisation dure": "while the full course yellow lasts",
    "éclat quand tu bats ton meilleur temps": "flash when you beat your best time",
    "jaune local ou sur ton secteur": "local yellow or in your sector", "un plus rapide arrive": "a faster car is coming",
    "Pulsé": "Pulsing", "Clignotant": "Flashing",
    "avant la session": "before the session", "reconnaissance": "reconnaissance", "grille": "grid",
    "tour de formation": "formation lap", "feux de départ": "start lights", "course (vert)": "race (green)",
    "neutralisation": "full course yellow", "course arrêtée": "race stopped",
    "session terminée": "session over", "en pause": "paused", "scène": "scene",
    "LMU connecté": "LMU connected",
    "Zone de l'écran envoyée au téléphone": "Screen area sent to the phone",
    "16:9 centré": "16:9 centred", "16:9 à gauche": "16:9 left", "16:9 à droite": "16:9 right",
    "Écran entier": "Whole screen", "pour un écran ultra-large": "for an ultra-wide screen",
    "LMU détecté, en attente d'une session (menus, chargement ou pause).":
        "LMU detected, waiting for a session (menus, loading or pause).",
    "Lecture de LMU impossible sur ce système.": "Reading LMU is not possible on this system.",
    "LMU non détecté : lance le jeu, la lecture démarre toute seule.":
        "LMU not detected: start the game, reading starts by itself.",
    # --- RaceControl ---
    "05 — en ligne": "05 — online", "en ligne": "online",
    "Événements, inscriptions, stats et livrées du site officiel, sans quitter Orbit. Tu te connectes une fois : la session est conservée.":
        "Events, sign-ups, stats and liveries from the official site, without leaving Orbit. Sign in once: the session is kept.",
    "Le navigateur intégré n'est pas disponible (module QtWebEngine de PySide6 absent). Les boutons ouvrent le site dans ton navigateur.":
        "The built-in browser is not available (PySide6's QtWebEngine module is missing). The buttons open the site in your browser.",
    "Accueil": "Home", "Navigateur": "Browser", "Fenêtre séparée": "Separate window",
    "Ouvrir RaceControl": "Open RaceControl",
    "Où est Le Mans Ultimate ? (dossier « Le Mans Ultimate » de Steam)":
        "Where is Le Mans Ultimate? (Steam's “Le Mans Ultimate” folder)",
    "Téléchargement": "Downloading", "Téléchargement interrompu": "Download interrupted",
    "Livrée installée": "Livery installed", "dans le sous-dossier": "in the subfolder",
    "fichier(s)": "file(s)",
    "un fichier de même nom existait : rien n'a été écrasé": "a file with the same name existed: nothing was overwritten",
    "Dans le jeu, ouvre le showroom et appuie sur RELOAD.": "In the game, open the showroom and press RELOAD.",
    "Pas installé dans le jeu": "Not installed in the game", "fichier rangé dans": "file saved in",
    "ce n'est pas une livrée (.zip ou .tga)": "not a livery (.zip or .tga)",
    "module livrées absent": "liveries module missing", "dossier du jeu introuvable": "game folder not found",
    "archive illisible": "unreadable archive", "aucun fichier de livrée (.tga) dans l'archive": "no livery file (.tga) in the archive",
    "format non géré": "unsupported format", "installation impossible": "installation failed",
    # --- écran LCD et télécommande (textes déjà présents, manquants en anglais) ---
    "Une couleur unie sur tout l'appareil, appliquée en direct pendant que tu choisis. Pour la garder sans l'appli, choisis ensuite le mode Static et enregistre-le dans l'appareil.":
        "A solid colour on the whole device, applied live while you choose. To keep it without the app, then pick Static mode and save it in the device.",
    "Écris un message : il remplace le média, et tu peux le placer et l'envoyer comme une image.":
        "Write a message: it replaces the media, and you can place it and send it like an image.",
    "Luminescent parle directement à l'écran de la carte graphique. Pendant l'envoi, les effets animés sont mis en pause : ne lance aucun autre logiciel RGB.":
        "Luminescent talks directly to the graphics card's screen. While sending, animated effects are paused: do not run any other RGB software.",
    "Les animations intégrées à l'écran, sans rien envoyer.": "The animations built into the screen, without sending anything.",
    "Affichées par-dessus ton image ou ton GIF, en défilement, comme dans GCC. Luminescent envoie les valeurs une fois par seconde : Orbit doit rester ouvert ou réduit près de l'horloge, sinon elles se figent.":
        "Shown over your image or GIF, scrolling, like in GCC. Luminescent sends the values once a second: Orbit must stay open or minimised near the clock, otherwise they freeze.",
    "Clique sur « Animation d'origine ». Si l'écran ne répond plus du tout, éteins le PC et coupe l'interrupteur de l'alimentation 30 secondes : un simple redémarrage ne suffit pas, l'écran reste alimenté en veille.":
        "Click “Original animation”. If the screen no longer responds at all, turn the PC off and switch off the power supply for 30 seconds: a simple restart is not enough, the screen stays powered in standby.",
    "Télécommande": "Remote control",
    "Éteins, redémarre, mets en veille, verrouille le PC ou gère les LEDs depuis ton téléphone, connecté au même réseau que le PC. Orbit doit être lancé (il peut rester réduit près de l'horloge).":
        "Turn off, restart, sleep, lock the PC or manage the LEDs from your phone, on the same network as the PC. Orbit must be running (it can stay minimised near the clock).",
    "Son depuis le téléphone": "Sound from the phone",
    "L'onglet Son de la télécommande pilote la musique en cours (Brave, Spotify…) et le volume d'une sortie de Voicemeeter.":
        "The remote's Sound tab controls the music playing (Brave, Spotify…) and the volume of a Voicemeeter output.",
    "Allumer le PC depuis le téléphone": "Turn the PC on from the phone",
    "Le PC éteint ne peut pas servir la page : pour l'allumer, il faut le Wake-on-LAN, un signal envoyé à la carte réseau. Le PC doit être branché en Ethernet.":
        "A PC that is off cannot serve the page: to turn it on you need Wake-on-LAN, a signal sent to the network card. The PC must be connected by Ethernet.",
})


EN.update({
    # --- onglet SpaceRace ---
    "// séance": "// session", "// éclairage": "// lighting", "// outils": "// tools",
    "01 — session": "01 — session", "02 — rig": "02 — rig", "03 — course": "03 — race",
    "04 — voix": "04 — voice", "Session": "Session", "lancement": "launch", "voix": "voice",
    "Lancer la session": "Start the session", "Tout lancer": "Launch everything",
    "▶  Tout lancer": "▶  Launch everything",
    "Un clic démarre, dans l'ordre, le casque sans fil, VNM SimCenter, GoFast, VoiceRace… puis Le Mans Ultimate par Steam. Ce sont de simples lancements, comme un double-clic : rien n'est lu ni modifié dans le jeu.":
        "One click starts, in order, the wireless headset link, VNM SimCenter, GoFast, VoiceRace… then Le Mans Ultimate through Steam. They are plain launches, like a double-click: nothing is read or changed in the game.",
    "Coche les logiciels voulus, puis lance.": "Tick the programs you want, then launch.",
    "Logiciels de la session": "Session programs",
    "Les cases cochées démarrent avec « Tout lancer », dans l'ordre de la liste ; Le Mans Ultimate part toujours en dernier. Un logiciel déjà ouvert est laissé tranquille.":
        "Ticked programs start with “Launch everything”, in list order; Le Mans Ultimate always goes last. A program that is already open is left alone.",
    "Ajouter un logiciel…": "Add a program…", "Réglages de ce logiciel": "This program's settings",
    "Plus haut dans l'ordre": "Earlier in the order", "Plus bas dans l'ordre": "Later in the order",
    "Lancer": "Launch", "Lancement": "Launching", "Lancé": "Launched", "Ignoré": "Skipped",
    "Rien à lancer": "Nothing to launch", "Relevé de l'état…": "Checking status…", "Relevé…": "Checking…",
    "en cours": "running", "prêt": "ready", "introuvable": "not found", "non installé": "not installed",
    "déjà lancé": "already running", "lancement refusé": "launch refused",
    "Runtime OpenXR actif": "Active OpenXR runtime",
    "Runtime OpenXR : non détecté. Active celui de ton casque (Virtual Desktop Streamer, Meta Quest Link ou SteamVR).":
        "OpenXR runtime: not detected. Activate your headset's (Virtual Desktop Streamer, Meta Quest Link or SteamVR).",
    "Lien sans fil vers le Quest : à lancer avant le jeu.": "Wireless link to the Quest: start it before the game.",
    "Ouvert en arrière-plan : sans lui, le retour de force est parfois absent.":
        "Opened in the background: without it, force feedback is sometimes missing.",
    "Overlays dans le casque et à l'écran.": "Overlays in the headset and on screen.",
    "Tablette dans le casque (facultatif si GoFast te suffit).": "Kneeboard in the headset (optional if GoFast is enough).",
    "Dictée vocale FR/EN vers un texte anglais pour le chat.": "French/English voice dictation into English text for the chat.",
    "Routage audio (micro, casque, sorties).": "Audio routing (mic, headset, outputs).",
    "Enregistrement ou diffusion de la course.": "Recording or streaming the race.",
    "Tableaux de bord et télémétrie.": "Dashboards and telemetry.",
    "Lancé par Steam, en dernier, quand tout le reste tourne.": "Started through Steam, last, once everything else is running.",
    "Emplacement": "Location", "Arguments": "Arguments", "Nom": "Name",
    "Détecté tout seul s'il est installé": "Found automatically if installed",
    "Parcourir…": "Browse…", "Annuler": "Cancel", "Choisir le programme": "Choose the program",
    "Tous les fichiers": "All files", "Choisis le programme à lancer.": "Choose the program to launch.",
    "Lancer réduit (arrière-plan)": "Launch minimised (background)",
    "Attente avant le suivant": "Wait before the next one", "Retirer de la liste": "Remove from the list",
    "Options de lancement": "Launch options",
    "vide : les options déjà réglées dans Steam": "empty: the options already set in Steam",
    "Le jeu est lancé par Steam (comme un double-clic dans ta bibliothèque), en dernier. Pour le mode VR / OpenXR, le plus sûr est de régler les options de lancement dans Steam (clic droit sur le jeu, Propriétés) : Orbit les réutilise telles quelles. Tu peux aussi les écrire ici, elles sont alors transmises à Steam.":
        "The game is started through Steam (like a double-click in your library), last. For VR / OpenXR mode, the safest way is to set the launch options in Steam (right-click the game, Properties): Orbit reuses them as they are. You can also type them here, they are then passed to Steam.",
    "VoiceRace s'installe et se règle depuis son onglet.": "VoiceRace is installed and set up from its own page.",
    # --- VoiceRace ---
    "Tu parles en français ou en anglais, VoiceRace écrit le texte en anglais et le met dans le presse-papiers : tu colles (Ctrl+V) dans le chat du jeu et tu valides toi-même. Rien n'est envoyé tout seul. Tout reste sur ton PC. Si Ctrl+V ne colle pas en piste : « Outils » puis 7 fait taper le texte dans le chat à ta place.":
        "You speak French or English, VoiceRace writes the text in English and puts it on the clipboard: you paste (Ctrl+V) in the game chat and send it yourself. Nothing is sent automatically. Everything stays on your PC. If Ctrl+V does not paste on track: “Tools” then 7 makes it type the text into the chat for you.",
    "Commandes": "Controls", "Démarrer": "Start", "Arrêter": "Stop", "Arrêté": "Stopped",
    "Non installé": "Not installed", "Démarrage…": "Starting…", "Arrêt…": "Stopping…",
    "VoiceRace n'est pas installé.": "VoiceRace is not installed.",
    "L'ingé": "The engineer",
    "Lumière": "Light",
    "l'ingé": "the engineer",
    "Même bouton que la dictée. Commence ta phrase par « ok ingé » : elle ne va pas dans le chat, elle part à l'ingénieur de RaceTrace, qui te répond à voix haute. Orbit doit être ouvert.": "Same button as dictation. Start with “ok ingé” (in French): the sentence does not go to the chat, it goes to RaceTrace's engineer, who answers out loud. Orbit must be open.",
    "« Ok ingé, débrief »   « Ok ingé, je perds où ? »   « Ok ingé, virage 8 »   « Ok ingé, je change quoi ? »   « Ok ingé, il me reste combien de tours ? »   « Ok ingé, je suis combien ? »": "“Ok ingé, débrief”   “Ok ingé, je perds où ?”   “Ok ingé, virage 8”   “Ok ingé, je change quoi ?”   “Ok ingé, il me reste combien de tours ?”   “Ok ingé, je suis combien ?”",
    "VoiceRace tourne encore avec l'ancienne version : redémarre-le pour pouvoir appeler l'ingé.": "VoiceRace is still running the previous version: restart it to call the engineer.",
    "Redémarrer VoiceRace": "Restart VoiceRace",
    "Redémarrage…": "Restarting…",
    "Clique sur « Démarrer » (ou « Tout lancer » dans Session). Le premier chargement du modèle prend quelques secondes.":
        "Click “Start” (or “Launch everything” in Session). The first model load takes a few seconds.",
    "Clique sur « Installer / mettre à jour » : une fenêtre d'installation s'ouvre (environ 1 Go, une seule fois).":
        "Click “Install / update”: an installer window opens (about 1 GB, once).",
    "Installer / mettre à jour": "Install / update",
    "L'installeur s'est ouvert dans une fenêtre : suis-la jusqu'au bout.": "The installer opened in a window: follow it to the end.",
    "Installeur introuvable dans le dossier d'Orbit.": "Installer not found in Orbit's folder.",
    "Ouvrir la page d'affichage": "Open the display page", "Copier l'adresse": "Copy the address",
    "Adresse copiée.": "Address copied.", "Page d'affichage": "Display page",
    "Page web locale : à mettre dans GoFast ou OpenKneeboard pour voir le texte dans le casque.":
        "Local web page: add it to GoFast or OpenKneeboard to see the text in the headset.",
    "Outils : micro, bouton du volant…": "Tools: microphone, wheel button…",
    "Réglages en cours": "Current settings", "Parler": "Talk", "Modèle": "Model",
    "maintenu": "hold", "bascule": "toggle",
    "Lus dans le fichier config.json de VoiceRace. Le bouton du volant se choisit avec « Outils » (détection automatique).":
        "Read from VoiceRace's config.json. The wheel button is picked with “Tools” (automatic detection).",
    "L'écriture dans le chat est activée mais la touche du chat n'est pas définie : « Outils » puis 7. Rien n'est tapé tant qu'elle manque.":
        "Typing into the chat is on but the chat key is not set: “Tools” then 7. Nothing is typed until it is.",
    "L'envoi automatique dans le chat est activé (touches simulées, Entrée comprise). Ne l'utilise pas en course en ligne tant que Studio 397 n'a pas confirmé qu'elle est acceptée.":
        "Automatic sending into the chat is on (simulated keys, Enter included). Do not use it in online races until Studio 397 has confirmed it is accepted.",
    "Écriture dans le chat activée : VoiceRace tape le texte, tu valides avec Entrée. Ce sont des touches simulées : teste hors ligne, et pas en course en ligne tant que Studio 397 n'a pas confirmé qu'elles sont acceptées.":
        "Typing into the chat is on: VoiceRace types the text and you confirm with Enter. These are simulated keys: test offline, and not in online races until Studio 397 has confirmed they are accepted.",
    "chargement du modèle": "loading the model", "écoute": "listening", "traduction": "translating",
    "texte copié": "text copied", "erreur": "error",
    # --- RaceControl ---
    "Événements, inscriptions, stats et livrées du site officiel. Tu te connectes une fois : la session est conservée.":
        "Events, sign-ups, stats and liveries from the official site. Sign in once: the session is kept.",
    "Précédent (Alt+←)": "Back (Alt+←)", "Suivant (Alt+→)": "Forward (Alt+→)",
    "Recharger (F5)": "Reload (F5)", "Accueil RaceControl": "RaceControl home",
    "Arrêter le chargement": "Stop loading",
    "Adresse (Entrée pour y aller, Ctrl+L pour la sélectionner)": "Address (Enter to go, Ctrl+L to select it)",
    "Zoom arrière (Ctrl+−)": "Zoom out (Ctrl+−)", "Zoom à 100 % (Ctrl+0)": "Reset zoom to 100% (Ctrl+0)",
    "Zoom avant (Ctrl++)": "Zoom in (Ctrl++)", "Ouvrir dans ton navigateur": "Open in your browser",
    "Fenêtre séparée : même session, grande fenêtre normale": "Separate window: same session, a big normal window",
    "Plein espace : cache le menu (Échap pour revenir)": "Full space: hides the menu (Esc to come back)",
    "Le navigateur intégré n'est pas disponible (module QtWebEngine de PySide6 absent). Le bouton « Ouvrir dans ton navigateur » ouvre le site.":
        "The built-in browser is not available (PySide6's QtWebEngine module is missing). The “Open in your browser” button opens the site.",
    "La page n'a pas pu se charger. Vérifie ta connexion, puis clique sur Recharger (ou ouvre-la avec « Ouvrir dans ton navigateur »).":
        "The page could not load. Check your connection, then click Reload (or open it with “Open in your browser”).",
    "Le moteur web s'est arrêté : rechargement…": "The web engine stopped: reloading…",
    "Seules les adresses http et https sont ouvertes ici.": "Only http and https addresses are opened here.",
})


EN.update({
    # --- 2.9.0 : Réglages refondus ---
    '// réglages': '// settings',
    'Apparence': 'Appearance',
    'Comportement': 'Behavior',
    'Performances': 'Performance',
    'Mises à jour': 'Updates',
    'Lancer OpenRGB en arrière-plan': 'Run OpenRGB in the background',
    "S'il n'est pas déjà ouvert.": 'If it is not already open.',
    'Dossier des médias LCD': 'LCD media folder',
    'Effet verre flouté': 'Frosted glass effect',
    'Désactive-le si la fenêtre rame quand tu la déplaces. Pris en compte au prochain lancement.': 'Turn it off if the window lags when you move it. Applied at the next launch.',
    'Opacité du fond': 'Background opacity',
    "Identique pour Luminescent et SpaceRace. Plus c'est transparent, plus on voit le bureau flouté.": 'Same for Luminescent and SpaceRace. The more transparent, the more of the blurred desktop shows.',
    'Halo lumineux qui suit le curseur': 'Glow that follows the cursor',
    'Fond animé': 'Animated background',
    'Étoiles qui scintillent, orbites, lueurs et liseré.': 'Twinkling stars, orbits, glows and edge line.',
    'Transition douce entre les apps': 'Smooth transition between apps',
    "Un court fondu entre les apps, et un zoom quand tu entres dans une app depuis Orbit.": 'A short fade between apps, and a zoom when you enter an app from Orbit.',
    'État de la connexion': 'Connection status',
    "Ajouter une app à Orbit": 'Add an app to Orbit',
    'Programme (.exe), raccourci ou lien https://…': 'Program (.exe), shortcut or https:// link',
    'Programme ou lien': 'Program or link',
    'Il faut un nom et un programme ou un lien.': 'A name and a program or link are required.',
    'Choisir un programme': 'Choose a program',
    '+ Ajouter une app': '+ Add an app',
    'Clique pour modifier la phrase': 'Click to edit the tagline',
    "Retirer d'Orbit": 'Remove from Orbit',
    'LEDs, écrans, effets': 'LEDs, screens, effects',
    'Simracing : rig, course, dictée': 'Sim racing: rig, race, dictation',
    "Impossible d'ouvrir": "Couldn't open",
    'Orbit est plein.': 'Orbit is full.',
    'Fermer dans la zone de notification': 'Close to the notification area',
    "Au lieu de quitter l'appli.": 'Instead of quitting the app.',
    'Lancer avec Windows': 'Start with Windows',
    'Réduit dans la zone de notification.': 'Minimized to the notification area.',
    "Éteindre les LEDs à l'arrêt du PC": 'Turn the LEDs off when the PC shuts down',
    'Aussi à la mise en veille.': 'Also when it goes to sleep.',
    'Fluidité des effets': 'Effect smoothness',
    'Modes intégrés du matériel': 'Built-in hardware modes',
    'Pour les effets animés, quand le matériel en a : plus fluide, sans scintillement.': 'For animated effects, when the hardware has them: smoother, no flicker.',
    'Inclure le GPU dans les effets animés': 'Include the GPU in animated effects',
    "Le GPU partage son bus interne avec l'écran LCD : Luminescent met les effets en pause pendant chaque envoi vers l'écran.": 'The GPU shares its internal bus with the LCD screen: Luminescent pauses the effects during each upload to the screen.',
    'Dépôt GitHub': 'GitHub repository',
    'Branche': 'Branch',
    'Chercher une mise à jour au lancement': 'Check for an update at launch',
    'Journal': 'Log',
    'Fichier de suivi, utile en cas de problème.': 'Log file, useful when something goes wrong.',
    'Ouvrir le journal': 'Open the log',
})


def tr(text: str) -> str:
    """Texte dans la langue choisie (le français reste la référence)."""
    return text if LANG == "fr" else EN.get(text, text)


def plural(n: int, word: str) -> str:
    """« 1 appareil », « 2 appareils », traduit."""
    return f"{n} {tr(word + ('s' if n > 1 else ''))}"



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


def lcd_text_frames(text, size=48, font="Bahnschrift", colors=((195, 160, 245),),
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
            "rig_leds": [{"addr": "BE:68:73:00:0D:50", "name": "BLEDOM F6", "enabled": True},
                         {"addr": "BE:68:73:00:07:E7", "name": "BLEDOM 87", "enabled": True}],
            "rig_look": {},
            "race": {},
            "lmu_dir": "",
            "simr": {},
            "rushsync": {},
            "racetrace": {},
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
    req = urllib.request.Request(url, headers={"User-Agent": "Orbit-updater",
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
    """Version contenue dans un zip d'Orbit, ou "" s'il n'en est pas un."""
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
    """Le zip d'Orbit le plus récent des Téléchargements, s'il est plus
    récent que la version lancée."""
    best, best_ver = None, APP_VERSION
    try:
        cands = [p for k in ("orbit*.zip", "luminescent*.zip") for p in downloads_dir().glob(k) if p.is_file()]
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
            raise RuntimeError("ce zip ne contient pas Orbit")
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
        c = run("commit", "-m", f"Orbit {version}")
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
    "Start Menu" / "Programs" / "Startup" / "Orbit.lnk"
OLD_STARTUP_LINK = STARTUP_LINK.with_name("Luminescent.lnk")     # avant la 2.16.0


def autostart_on() -> bool:
    return STARTUP_LINK.exists() or OLD_STARTUP_LINK.exists()


def rename_shortcuts(popen=subprocess.Popen) -> bool:
    """Une seule fois : les raccourcis « Luminescent » du Bureau, du menu Démarrer et du démarrage de Windows
    deviennent « Orbit », avec la nouvelle icône. Seuls ceux qui lancent cette appli sont touchés."""
    if sys.platform != "win32" and popen is subprocess.Popen:
        return False
    q = lambda p: str(p).replace("'", "''")
    ps = ("$w=New-Object -ComObject WScript.Shell;$app='%s';"
          "foreach($k in 'Desktop','Programs','Startup'){$d=[Environment]::GetFolderPath($k);if(-not $d){continue};"
          "$old=Join-Path $d 'Luminescent.lnk';$new=Join-Path $d 'Orbit.lnk';if(-not(Test-Path -LiteralPath $old)){continue};"
          "$s=$w.CreateShortcut($old);"
          "$mine=($s.Arguments -like '*luminescent.py*') -and (($s.Arguments.ToLower().Contains($app.ToLower())) -or "
          "($s.WorkingDirectory.TrimEnd('\\') -ieq $app));if(-not $mine){continue};"
          "$s.IconLocation='%s';$s.Save();"
          "if(-not(Test-Path -LiteralPath $new)){Rename-Item -LiteralPath $old -NewName 'Orbit.lnk'}"
          "elseif($k -eq 'Startup'){Remove-Item -LiteralPath $old}}") % (q(APP_DIR), q(APP_ICON))
    try:
        popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], creationflags=NO_WINDOW,
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def set_autostart(on: bool) -> bool:
    """Raccourci dans le dossier Démarrage : lance l'appli réduite (--tray)."""
    if sys.platform != "win32":
        return False
    try:
        if not on:
            for link in (STARTUP_LINK, OLD_STARTUP_LINK):
                link.unlink(missing_ok=True)
            return True
        pyw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pyw if pyw.exists() else sys.executable)
        script = str(APP_DIR / "luminescent.py")
        icon = str(APP_ICON)
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
              "$s.TargetPath='{exe}';$s.Arguments='\"{script}\" --tray';"
              "$s.WorkingDirectory='{wd}';$s.IconLocation='{icon}';$s.Save()").format(
            lnk=str(STARTUP_LINK).replace("'", "''"), exe=exe.replace("'", "''"),
            script=script.replace("'", "''"), wd=str(APP_DIR).replace("'", "''"),
            icon=icon.replace("'", "''"))
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, creationflags=NO_WINDOW)
        ok = r.returncode == 0 and STARTUP_LINK.exists()
        if ok:
            OLD_STARTUP_LINK.unlink(missing_ok=True)
        return ok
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

SWATCHES = ["#C3A0F5", "#A98CF5", "#E79AD3", "#FFFFFF", "#FF3B5C", "#FF8A3D",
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

    def __init__(self, color="#C3A0F5", parent=None):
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
                        f" border: 1px solid {uq(255,255,255,0.25)}; padding: 0; }}"
                        f" QPushButton#swatch:hover {{ border: 2px solid {uh('white')}; }}")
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
                                f" border: 1px solid {uq(255,255,255,0.25)};")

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
    """Pastille de couleur arrondie. Clic : choisir la couleur ; clic droit : demander
    son retrait (utilisé par le fondu entre couleurs)."""
    colorChanged = Signal(QColor)
    removeRequested = Signal()

    def __init__(self, color="#ffffff", parent=None, size: int = 38):
        super().__init__(parent)
        self._color = QColor(color)
        self._selected = False
        self.setFixedSize(size + 8, size + 8)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setToolTip(tr("Choisir une couleur"))
        self.clicked.connect(self._pick)

    def color(self) -> QColor:
        return QColor(self._color)

    def setColor(self, c: QColor):
        self._color = QColor(c)
        self.update()

    def setSelected(self, on: bool):
        self._selected = bool(on)
        self.update()

    def contextMenuEvent(self, e):
        self.removeRequested.emit()
        e.accept()

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(4.5, 4.5, -4.5, -4.5)
        if not self.isEnabled():
            qp.setPen(QPen(uc(255, 255, 255, 30), 1))
            qp.setBrush(uc(255, 255, 255, 12))
            qp.drawRoundedRect(r, 10, 10)
            qp.end()
            return
        if self._selected:
            glow = QRadialGradient(r.center(), r.width() * 0.95)
            c = QColor(self._color)
            c.setAlpha(120)
            glow.setColorAt(0.5, c)
            c.setAlpha(0)
            glow.setColorAt(1, c)
            qp.setPen(Qt.NoPen)
            qp.setBrush(glow)
            qp.drawRoundedRect(QRectF(self.rect()), 14, 14)
        qp.setBrush(self._color)
        qp.setPen(QPen(uc(255, 255, 255, 40), 1))
        qp.drawRoundedRect(r, 10, 10)
        if self._selected:
            qp.setBrush(Qt.NoBrush)
            qp.setPen(QPen(uc(9, 9, 14), 2))
            qp.drawRoundedRect(r.adjusted(-1, -1, 1, 1), 11, 11)
            qp.setPen(QPen(QColor(TEAL), 2))
            qp.drawRoundedRect(r.adjusted(-3, -3, 3, 3), 13, 13)
        elif self.underMouse():
            qp.setBrush(Qt.NoBrush)
            qp.setPen(QPen(uc(255, 255, 255, 110), 1))
            qp.drawRoundedRect(r.adjusted(-2.5, -2.5, 2.5, 2.5), 12, 12)
        qp.end()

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
        lay.setSpacing(10)
        self.slider = SignalSlider(TEAL)
        self.slider.setRange(0, 100)
        self.slider.setValue(value)
        lo, hi = mono_label(tr(left), MUTED, 7.4), mono_label(tr(right), MUTED, 7.4)
        self.val = mono_label(f"{value}%", TEAL, 8.2, upper=False)
        self.val.setMinimumWidth(40)
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.slider.valueChanged.connect(self._changed)
        lay.addWidget(lo)
        lay.addWidget(self.slider, 1)
        lay.addWidget(hi)
        lay.addWidget(self.val)

    def _changed(self, v):
        self.val.setText(f"{v}%")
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
        self.count = 36
        self.setMinimumHeight(78)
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
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        qp.setBrush(QColor(6, 6, 9, 235))
        qp.setPen(QPen(QColor(255, 255, 255, 22), 1))
        qp.drawRoundedRect(r, 10, 10)
        qp.setFont(mono_font(7.0))
        qp.setPen(QColor(MUTED))
        qp.drawText(QRectF(r.left() + 14, r.top() + 8, 260, 14), Qt.AlignLeft | Qt.AlignVCenter,
                    tr("aperçu en direct").upper())
        label = tr(dict((k, l) for k, l, _ in EFFECTS).get(p["effect"], "")).upper()
        qp.drawText(QRectF(r.right() - 314, r.top() + 8, 300, 14),
                    Qt.AlignRight | Qt.AlignVCenter, label)
        area = r.adjusted(18, 26, -18, -10)
        qp.setPen(Qt.NoPen)
        step = area.width() / self.count
        cy = area.center().y()
        rad = min(step * 0.30, 6.5)
        for i, (cr, cg, cb) in enumerate(frame):
            cx = area.left() + step * (i + 0.5)
            glow = QRadialGradient(QPointF(cx, cy), rad * 3.0)
            glow.setColorAt(0, QColor(cr, cg, cb, 140))
            glow.setColorAt(1, QColor(cr, cg, cb, 0))
            qp.setBrush(glow)
            qp.drawEllipse(QPointF(cx, cy), rad * 3.0, rad * 3.0)
            qp.setBrush(QColor(max(cr, 24), max(cg, 24), max(cb, 30)))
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


def glyph_icon(glyph: str, color: str | None = None, size: int = 18) -> QIcon:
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
    qp.setPen(QColor(color or TEAL))
    qp.drawText(pm.rect(), Qt.AlignCenter, glyph)
    qp.end()
    return QIcon(pm)


class IconTile(QWidget):
    """Pastille carrée à filet fin avec une icône turquoise."""

    def __init__(self, glyph: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.setFixedSize(34, 34)

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        qp.setBrush(uc(255, 255, 255, 14))
        qp.setPen(Qt.NoPen)
        qp.drawRoundedRect(r, 10, 10)
        f = QFont(ICON_FONTS[0])
        f.setFamilies(list(ICON_FONTS))
        f.setPixelSize(15)
        qp.setFont(f)
        qp.setPen(QColor(TEAL))
        qp.drawText(self.rect(), Qt.AlignCenter, self.glyph)
        qp.end()


ICON_KINDS = ("up", "down", "back", "fwd", "plus", "minus", "stop", "reload", "home", "ext",
              "win", "focus", "gear")


def icon_prims(kind: str):
    """Dessin d'une icône en coordonnées de -1 à 1 (aucune police : jamais de case vide).
    Primitives : ("poly", [(x, y)…]) ligne brisée, ("ring", x, y, r) cercle, ("dot", x, y, r)
    disque, ("arc", x, y, r, départ°, étendue°) arc (sens Qt), ("tri", p1, p2, p3) triangle plein."""
    if kind == "up":
        return [("poly", [(-0.9, 0.4), (0.0, -0.5), (0.9, 0.4)])]
    if kind == "down":
        return [("poly", [(-0.9, -0.4), (0.0, 0.5), (0.9, -0.4)])]
    if kind == "back":
        return [("poly", [(0.4, -0.9), (-0.5, 0.0), (0.4, 0.9)])]
    if kind == "fwd":
        return [("poly", [(-0.4, -0.9), (0.5, 0.0), (-0.4, 0.9)])]
    if kind == "plus":
        return [("poly", [(-0.8, 0.0), (0.8, 0.0)]), ("poly", [(0.0, -0.8), (0.0, 0.8)])]
    if kind == "minus":
        return [("poly", [(-0.8, 0.0), (0.8, 0.0)])]
    if kind == "stop":
        return [("poly", [(-0.7, -0.7), (0.7, 0.7)]), ("poly", [(0.7, -0.7), (-0.7, 0.7)])]
    if kind == "reload":
        r, th = 0.8, math.radians(40)        # tête de flèche en haut à droite, sens horaire
        px, py = r * math.cos(th), -r * math.sin(th)
        tx, ty = math.sin(th), math.cos(th)  # direction du mouvement (écran, y vers le bas)
        nx, ny = -ty, tx
        h, w = 0.62, 0.42
        return [("arc", 0.0, 0.0, r, 40.0, 290.0),
                ("tri", (px + tx * h, py + ty * h), (px + nx * w, py + ny * w),
                 (px - nx * w, py - ny * w))]
    if kind == "home":
        return [("poly", [(-1.0, -0.05), (0.0, -0.95), (1.0, -0.05)]),
                ("poly", [(-0.7, -0.15), (-0.7, 0.9), (0.7, 0.9), (0.7, -0.15)])]
    if kind == "ext":
        return [("poly", [(-0.15, -0.8), (-0.9, -0.8), (-0.9, 0.9), (0.8, 0.9), (0.8, 0.15)]),
                ("poly", [(-0.1, 0.1), (0.9, -0.9)]),
                ("poly", [(0.25, -0.9), (0.9, -0.9), (0.9, -0.25)])]
    if kind == "win":
        return [("poly", [(-0.3, -0.9), (0.9, -0.9), (0.9, 0.3), (0.55, 0.3)]),
                ("poly", [(-0.9, -0.3), (0.3, -0.3), (0.3, 0.9), (-0.9, 0.9), (-0.9, -0.3)])]
    if kind == "focus":
        return [("poly", [(0.1, -0.1), (0.9, -0.9)]),
                ("poly", [(0.3, -0.9), (0.9, -0.9), (0.9, -0.3)]),
                ("poly", [(-0.1, 0.1), (-0.9, 0.9)]),
                ("poly", [(-0.3, 0.9), (-0.9, 0.9), (-0.9, 0.3)])]
    if kind == "gear":
        out = [("ring", 0.0, 0.0, 0.55), ("ring", 0.0, 0.0, 0.2)]
        for k in range(8):
            a = math.radians(45 * k)
            out.append(("poly", [(0.72 * math.cos(a), 0.72 * math.sin(a)),
                                 (0.98 * math.cos(a), 0.98 * math.sin(a))]))
        return out
    return []


class IconButton(QAbstractButton):
    """Bouton carré à icône dessinée : fond doux au survol, aucune bordure, aucune police
    (les anciennes cases vides venaient de symboles que la police ne contenait pas)."""

    def __init__(self, kind: str, tip: str = "", size: int = 36, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setFocusPolicy(Qt.NoFocus)
        if tip:
            self.setToolTip(tip)

    def set_kind(self, kind: str):
        if kind != self.kind:
            self.kind = kind
            self.update()

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        on = self.isEnabled()
        hover = on and self.underMouse()
        down = on and self.isDown()
        r = QRectF(self.rect())
        qp.setPen(Qt.NoPen)
        qp.setBrush(uc(195, 160, 245, 61) if down else uc(195, 160, 245, 38) if hover
                    else uc(255, 255, 255, 15 if on else 6))
        qp.drawRoundedRect(r, 10, 10)
        col = QColor(THEME.text if hover else THEME.muted)
        if not on:
            col.setAlphaF(0.35)
        pen = QPen(col, 1.7)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        c = r.center()
        a = min(r.width(), r.height()) * 0.23

        def pt(x, y):
            return QPointF(c.x() + x * a, c.y() + y * a)
        for prim in icon_prims(self.kind):
            qp.setPen(pen)
            qp.setBrush(Qt.NoBrush)
            op = prim[0]
            if op == "poly":
                pts = [pt(x, y) for x, y in prim[1]]
                for i in range(len(pts) - 1):
                    qp.drawLine(pts[i], pts[i + 1])
            elif op == "ring":
                qp.drawEllipse(pt(prim[1], prim[2]), prim[3] * a, prim[3] * a)
            elif op == "dot":
                qp.setPen(Qt.NoPen)
                qp.setBrush(col)
                qp.drawEllipse(pt(prim[1], prim[2]), prim[3] * a, prim[3] * a)
            elif op == "arc":
                rad = prim[3] * a
                qp.drawArc(QRectF(pt(prim[1], prim[2]).x() - rad, pt(prim[1], prim[2]).y() - rad,
                                  2 * rad, 2 * rad), int(prim[4] * 16), int(prim[5] * 16))
            elif op == "tri":
                qp.setPen(Qt.NoPen)
                qp.setBrush(col)
                from PySide6.QtGui import QPolygonF
                qp.drawPolygon(QPolygonF([pt(*q) for q in prim[1:]]))
        qp.end()


class GlowCard(QFrame):
    """Carte translucide : au survol, le liseré s'illumine et un halo suit le curseur."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.spot = None
        self.hover = False
        self._phase = (id(self) % 997) / 997 * 7.0
        Ambient.get().add(self, lambda w: QRect(0, 0, w.width(), 3))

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
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        qp.setPen(Qt.NoPen)
        qp.setBrush(uc(9, 9, 14, 200))
        qp.drawRoundedRect(r, 10, 10)
        if self.hover and self.spot is not None:
            g = QRadialGradient(QPointF(self.spot), 240)
            g.setColorAt(0, uc(195, 160, 245, 16))
            g.setColorAt(1, uc(195, 160, 245, 0))
            qp.setBrush(g)
            qp.drawRoundedRect(r, 10, 10)
        qp.setBrush(Qt.NoBrush)
        qp.setPen(QPen(uc(195, 160, 245, 44) if self.hover else uc(255, 255, 255, 12), 1))
        qp.drawRoundedRect(r, 10, 10)
        sweep_line(qp, r.left() + 12, r.right() - 12, r.top(), 8.0, self._phase, 120)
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
    """Panneau d'une rubrique : titre court en mono majuscules, explication dessous."""
    box = GlowCard()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(22, 18, 22, 20)
    lay.setSpacing(12)
    head = QHBoxLayout()
    t = mono_label(tr(title), uh("#ECEAF5"), 8.2)
    t.setObjectName("sectionTitle")
    head.addWidget(t)
    head.addStretch(1)
    lay.addLayout(head)
    if hint:
        h = QLabel(tr(hint))
        h.setObjectName("hint")
        h.setWordWrap(True)
        lay.addWidget(h)
    return box, lay


def scroll_page(inner: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setWidget(inner)
    return sa

# --------------------------------------------------------------------------
# Style « Signal » : polices, puces d'effet, interrupteurs, curseurs, bandeau de chiffres
# --------------------------------------------------------------------------
FONT_DISPLAY = "Space Grotesk"
FONT_MONO = "JetBrains Mono"
DISPLAY_STACK = f'"{FONT_DISPLAY}", "Bahnschrift"'
MONO_STACK = f'"{FONT_MONO}", "Cascadia Mono", "Consolas"'
FONTS_DIR = CONFIG_DIR / "fonts"
GOOGLE_FONTS = {"Space Grotesk": "500;600;700", "JetBrains Mono": "400;500;600"}


def load_fonts() -> int:
    """Charge les polices déjà téléchargées. Renvoie le nombre de fichiers chargés."""
    n = 0
    try:
        for p in sorted(FONTS_DIR.glob("*.ttf")):
            if QFontDatabase.addApplicationFont(str(p)) >= 0:
                n += 1
    except OSError:
        pass
    return n


def fonts_missing() -> bool:
    want = {f"{fam.replace(' ', '')}-{w}.ttf" for fam, ws in GOOGLE_FONTS.items()
            for w in ws.split(";")}
    have = {p.name for p in FONTS_DIR.glob("*.ttf")} if FONTS_DIR.exists() else set()
    return not want <= have


def download_fonts() -> bool:
    """Space Grotesk et JetBrains Mono (licence libre OFL), depuis Google Fonts."""
    import re
    import urllib.request
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    ok = False
    for fam, weights in GOOGLE_FONTS.items():
        url = ("https://fonts.googleapis.com/css2?family=" + fam.replace(" ", "+") +
               ":wght@" + weights)
        try:
            css = urllib.request.urlopen(url, timeout=15).read().decode("utf-8", "replace")
        except OSError as exc:
            LOG.info("Polices : %s indisponible (%s)", fam, exc)
            continue
        for block in css.split("@font-face")[1:]:
            w = re.search(r"font-weight:\s*(\d+)", block)
            src = re.search(r"url\((https://fonts\.gstatic\.com/[^)\s]+)\)", block)
            if not (w and src):
                continue
            dest = FONTS_DIR / f"{fam.replace(' ', '')}-{w.group(1)}.ttf"
            if dest.exists():
                ok = True
                continue
            try:
                data = urllib.request.urlopen(src.group(1), timeout=20).read()
            except OSError:
                continue
            if data[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
                dest.write_bytes(data)
                ok = True
    return ok


class FontJob(QThread):
    done = Signal(bool)

    def run(self):
        try:
            self.done.emit(download_fonts())
        except Exception as exc:
            LOG.info("Polices : %s", exc)
            self.done.emit(False)


def mono_font(pt: float = 8.0, weight=QFont.Weight.Medium, spacing: float = 1.2) -> QFont:
    f = QFont(FONT_MONO)
    f.setFamilies([FONT_MONO, "Cascadia Mono", "Consolas"])
    f.setPointSizeF(pt)
    f.setWeight(weight)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def display_font(pt: float = 28.0, weight=QFont.Weight.DemiBold) -> QFont:
    f = QFont(FONT_DISPLAY)
    f.setFamilies([FONT_DISPLAY, "Bahnschrift", "Segoe UI"])
    f.setPointSizeF(pt)
    f.setWeight(weight)
    f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 97)
    return f


def mono_label(text: str, color: str | None = None, pt: float = 8.0, upper: bool = True) -> QLabel:
    """Petit libellé technique : police mono, majuscules espacées."""
    lab = QLabel(text.upper() if upper else text)
    lab.setStyleSheet(f"color: {color or MUTED}; background: transparent;")
    lab.setFont(mono_font(pt))
    return lab


def page_header(kicker: str, title: str, subtitle: str = "", buttons=()):
    """En-tête de page : repère numéroté, grand titre, sous-titre et actions à droite."""
    row = QHBoxLayout()
    row.setSpacing(10)
    col = QVBoxLayout()
    col.setSpacing(6)
    col.addWidget(mono_label(kicker, TEAL, 8.5))
    t = QLabel(title)
    t.setObjectName("pageTitle")
    t.setFont(display_font(28))
    t.setWordWrap(True)
    col.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setObjectName("subtitle")
        s.setWordWrap(True)
        col.addWidget(s)
    row.addLayout(col, 1)
    for b in buttons:
        row.addWidget(b, 0, Qt.AlignBottom)
    return row


class StatusDot(QWidget):
    """Pastille d'état qui pulse doucement (vert : connecté, ambre : attente, rouge : erreur)."""

    @property
    def COLORS(self):
        return {"ok": OK, "wait": WARN, "err": ERR}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(14, 14)
        self.state = "wait"
        self.t0 = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)

    def set_state(self, state):
        self.state = state
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(80)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _):
        if not self.window().isActiveWindow():
            k = 1.0
        else:
            k = 0.55 + 0.45 * (0.5 + 0.5 * math.sin((time.monotonic() - self.t0) * 2.6))
        c = QColor(self.COLORS.get(self.state, WARN))
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        qp.setPen(Qt.NoPen)
        g = QRadialGradient(QPointF(7, 7), 7)
        c.setAlphaF(0.45 * k)
        g.setColorAt(0, c)
        c.setAlphaF(0.0)
        g.setColorAt(1, c)
        qp.setBrush(g)
        qp.drawEllipse(QPointF(7, 7), 7, 7)
        c.setAlphaF(0.35 + 0.65 * k)
        qp.setBrush(c)
        qp.drawEllipse(QPointF(7, 7), 3.2, 3.2)
        qp.end()


class StatusPill(QFrame):
    """État de la connexion dans la barre de titre. Garde l'interface d'un QLabel (setText)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("statusPill")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 12, 3)
        lay.setSpacing(6)
        self.dot = StatusDot()
        self.label = QLabel("")
        self.label.setStyleSheet(f"color: {uh('#B9B4D0')}; background: transparent;")
        self.label.setFont(mono_font(7.8))
        lay.addWidget(self.dot)
        lay.addWidget(self.label)
        self.setMaximumWidth(420)
        self.raw = ""               # dernier texte reçu, tel quel
        self.state = "wait"
        self.mirror = None          # autre pastille tenue à jour (celle des Réglages)

    def setText(self, text: str, state: str | None = None):
        if state is None:
            low = text.lower()
            state = ("err" if any(w in low for w in ("refus", "perdu", "lost", "impossible"))
                     else "ok" if low.startswith(("openrgb ·", "connecté à", "connected to"))
                     else "wait")
        self.dot.set_state(state)
        self.state, self.raw = state, text
        self.label.setText(text.upper())
        self.setToolTip(text)
        if self.mirror is not None:
            try:
                self.mirror.setText(text, state)
            except RuntimeError:        # pastille déjà détruite côté Qt
                self.mirror = None

    def text(self) -> str:
        return self.label.text()


class ChipGroup(QWidget):
    """Choix de l'effet en pastilles. La pastille choisie a une bordure dégradée qui
    tourne et un voyant qui pulse. Même interface utile qu'un QComboBox."""

    currentIndexChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.flow = FlowLayout(self, 8)
        self.items = []          # (libellé, donnée, bouton)
        self.index = -1
        self.angle = 0.0
        self.t0 = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    def addItem(self, label, data=None):
        b = ChipButton(label, self)
        i = len(self.items)
        b.clicked.connect(lambda _=False, i=i: self.setCurrentIndex(i))
        self.items.append((label, data, b))
        self.flow.addWidget(b)
        if self.index < 0:
            self.setCurrentIndex(0)

    def count(self):
        return len(self.items)

    def currentIndex(self):
        return self.index

    def currentData(self):
        return self.items[self.index][1] if 0 <= self.index < len(self.items) else None

    def currentText(self):
        return self.items[self.index][0] if 0 <= self.index < len(self.items) else ""

    def findData(self, data):
        return next((i for i, it in enumerate(self.items) if it[1] == data), -1)

    def setCurrentIndex(self, i):
        if not 0 <= i < len(self.items):
            return
        changed = i != self.index
        self.index = i
        for j, (_l, _d, b) in enumerate(self.items):
            b.setChecked(j == i)
        if changed:
            self.currentIndexChanged.emit(i)

    def showEvent(self, e):
        super().showEvent(e)
        self.timer.start(33)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _tick(self):
        if not self.window().isActiveWindow():
            return
        self.angle = ((time.monotonic() - self.t0) * 90.0) % 360.0   # un tour en 4 s
        if 0 <= self.index < len(self.items):
            self.items[self.index][2].update()


class ChipButton(QAbstractButton):
    PAD = 4      # marge pour le halo

    def __init__(self, text, group):
        super().__init__(group)
        self.group = group
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setFont(QFont("Segoe UI Variable Text", 10))

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(fm.horizontalAdvance(self.text()) + 28 + 14 + 2 * self.PAD, 34 + 2 * self.PAD)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        hover = self.underMouse()
        on = self.isChecked()
        t = time.monotonic() - self.group.t0
        qp.setPen(Qt.NoPen)
        if on:
            for grow, a in ((5, 12), (2, 22)):          # halo doux, sans contour
                qp.setBrush(uc(195, 160, 245, a))
                qp.drawRoundedRect(r.adjusted(-grow, -grow, grow, grow), 10 + grow, 10 + grow)
            fill = QLinearGradient(r.topLeft(), r.bottomRight())
            fill.setColorAt(0.0, uc(195, 160, 245, 74))
            fill.setColorAt(1.0, uc(231, 154, 211, 50))
            qp.setBrush(fill)
        else:
            qp.setBrush(uc(195, 160, 245, 24) if hover else uc(255, 255, 255, 11))
        qp.drawRoundedRect(r, 10, 10)
        # voyant
        c = QPointF(r.left() + 15, r.center().y())
        if on:
            k = 0.5 + 0.5 * math.sin(t * 3.4)
            g = QRadialGradient(c, 8)
            g.setColorAt(0, uc(195, 160, 245, int(120 + 100 * k)))
            g.setColorAt(1, uc(195, 160, 245, 0))
            qp.setPen(Qt.NoPen)
            qp.setBrush(g)
            qp.drawEllipse(c, 8, 8)
            qp.setBrush(QColor(230, 255, 252) if THEME.dark else QColor(TEAL))
            qp.drawEllipse(c, 2.6, 2.6)
        else:
            qp.setBrush(Qt.NoBrush)
            qp.setPen(QPen(uc(111, 106, 136), 1))
            qp.drawEllipse(c, 3, 3)
        qp.setPen(QColor(uh("#FFFFFF") if (on or hover) else uh("#B9B4D0")))
        qp.setFont(self.font())
        qp.drawText(r.adjusted(26, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        qp.end()


class ToggleSwitch(QAbstractButton):
    """Interrupteur : piste incrustée, ON/OFF en mono, bouton lumineux qui rebondit."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(60, 34)
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(300)
        self._anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self._anim.valueChanged.connect(self._moved)
        self.toggled.connect(self._animate)

    def sizeHint(self):
        return QSize(60, 34)

    def _moved(self, v):
        self._pos = float(v)
        self.update()

    def _animate(self, on):
        if not self.isVisible():
            self._pos = 1.0 if on else 0.0
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def showEvent(self, e):
        super().showEvent(e)
        if self._anim.state() != QAbstractAnimation.State.Running:
            self._pos = 1.0 if self.isChecked() else 0.0

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            qp.setOpacity(0.38)
        k = max(0.0, min(1.0, self._pos))
        track = QRectF(4, 4, 52, 26)
        if k > 0.01:                                   # halo quand c'est allumé
            qp.setPen(Qt.NoPen)
            qp.setBrush(uc(195, 160, 245, int(34 * k)))
            qp.drawRoundedRect(track.adjusted(-3, -3, 3, 3), 16, 16)
        off_fill, on_a = uc(255, 255, 255, 18), int(78 * k)
        grad = QLinearGradient(track.topLeft(), track.topRight())
        grad.setColorAt(0, uc(195, 160, 245, on_a + int(9 * (1 - k))))
        grad.setColorAt(1, uc(231, 154, 211, int(56 * k) + int(9 * (1 - k))))
        qp.setBrush(grad if k > 0.01 else off_fill)
        qp.setPen(Qt.NoPen)                            # piste sans contour : le remplissage suffit
        qp.drawRoundedRect(track, 13, 13)
        # ombre intérieure en haut : la piste paraît creusée
        shade = QLinearGradient(0, track.top(), 0, track.top() + 8)
        shade.setColorAt(0, QColor(0, 0, 0, 90))
        shade.setColorAt(1, QColor(0, 0, 0, 0))
        qp.setPen(Qt.NoPen)
        qp.setBrush(shade)
        qp.drawRoundedRect(track.adjusted(1, 1, -1, -1), 12, 12)
        # texte
        qp.setFont(mono_font(6.2, QFont.Weight.DemiBold, 0.8))
        if k >= 0.5:
            qp.setPen(QColor(223, 251, 247, int(255 * (k - 0.5) * 2)))
            qp.drawText(QRectF(track.left() + 7, track.top(), 22, track.height()),
                        Qt.AlignVCenter | Qt.AlignLeft, "ON")
        else:
            qp.setPen(uc(111, 106, 136, int(255 * (0.5 - k) * 2)))
            qp.drawText(QRectF(track.right() - 28, track.top(), 22, track.height()),
                        Qt.AlignVCenter | Qt.AlignRight, "OFF")
        # bouton
        x = track.left() + 3 + self._pos * (track.width() - 6 - 20)
        knob = QRectF(x, track.top() + 3, 20, 20)
        if k > 0.01:
            glow = QRadialGradient(knob.center(), 16)
            glow.setColorAt(0, uc(195, 160, 245, int(150 * k)))
            glow.setColorAt(1, uc(195, 160, 245, 0))
            qp.setBrush(glow)
            qp.drawEllipse(knob.center(), 16, 16)
        body = QRadialGradient(QPointF(knob.left() + 7, knob.top() + 6), 16)
        if k >= 0.5:
            body.setColorAt(0, QColor(uh("#F8FBFF") if not THEME.dark else "#FFFFFF"))
            body.setColorAt(1, QColor(uh("#E6D3FF")))
        else:
            body.setColorAt(0, QColor(uh("#9C97B5")))
            body.setColorAt(1, QColor(uh("#4D4866")))
        qp.setBrush(body)
        qp.setPen(QPen(QColor(0, 0, 0, 70), 1))
        qp.drawEllipse(knob)
        qp.end()


class SignalSlider(QSlider):
    """Curseur fin : graduations tous les 10 %, remplissage lumineux, repère en barre.
    Un clic n'importe où sur la piste place directement la valeur."""

    def __init__(self, accent: str | None = None, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.accent = QColor(accent or TEAL)
        self.setMinimumHeight(24)
        self.setCursor(Qt.PointingHandCursor)

    def _span(self):
        return 4.0, max(5.0, self.width() - 4.0)

    def _frac(self):
        lo, hi = self.minimum(), self.maximum()
        return 0.0 if hi == lo else (self.value() - lo) / (hi - lo)

    def _set_from_x(self, x):
        a, b = self._span()
        f = min(1.0, max(0.0, (x - a) / (b - a)))
        self.setValue(round(self.minimum() + f * (self.maximum() - self.minimum())))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.setSliderDown(True)
            self._set_from_x(e.position().x())
            e.accept()
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self._set_from_x(e.position().x())
            e.accept()
        else:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.isSliderDown():
            self.setSliderDown(False)
            e.accept()
        else:
            super().mouseReleaseEvent(e)

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            qp.setOpacity(0.35)
        a, b = self._span()
        cy = self.height() / 2.0
        qp.setPen(Qt.NoPen)
        qp.setBrush(uc(255, 255, 255, 20))
        qp.drawRect(QRectF(a, cy - 1, b - a, 2))
        for i in range(11):
            x = a + (b - a) * i / 10
            qp.setBrush(uc(255, 255, 255, 46))
            qp.drawRect(QRectF(x - 0.5, cy - 3, 1, 6))
        xv = a + (b - a) * self._frac()
        c = QColor(self.accent)
        c.setAlpha(45)
        qp.setBrush(c)
        qp.drawRoundedRect(QRectF(a, cy - 3, xv - a, 6), 3, 3)
        qp.setBrush(self.accent)
        qp.drawRect(QRectF(a, cy - 1, xv - a, 2))
        glow = QRadialGradient(QPointF(xv, cy), 14)
        c.setAlpha(150 if (self.isSliderDown() or self.underMouse()) else 95)
        glow.setColorAt(0, c)
        c.setAlpha(0)
        glow.setColorAt(1, c)
        qp.setBrush(glow)
        qp.drawEllipse(QPointF(xv, cy), 14, 14)
        qp.setBrush(QColor(uh("#FFFFFF")))
        qp.drawRoundedRect(QRectF(xv - 2, cy - 7, 4, 14), 2, 2)
        if self.hasFocus():
            qp.setBrush(Qt.NoBrush)
            qp.setPen(QPen(uc(195, 160, 245, 90), 1))
            qp.drawRoundedRect(QRectF(xv - 4, cy - 9, 8, 18), 3, 3)
        qp.end()


class LabeledSlider(QWidget):
    """Réglage en pourcentage : libellé et valeur au-dessus, curseur fin dessous."""
    valueChanged = Signal(int)

    def __init__(self, label: str, value=50, accent: str | None = None, parent=None):
        super().__init__(parent)
        accent = accent or TEAL
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        head = QHBoxLayout()
        head.addWidget(mono_label(label))
        head.addStretch(1)
        self.val = mono_label(f"{value}%", accent, 8.5, upper=False)
        head.addWidget(self.val)
        lay.addLayout(head)
        self.slider = SignalSlider(accent)
        self.slider.setRange(0, 100)
        self.slider.setValue(value)
        self.slider.valueChanged.connect(self._changed)
        lay.addWidget(self.slider)

    def _changed(self, v):
        self.val.setText(f"{v}%")
        self.valueChanged.emit(v)

    def value(self) -> int:
        return self.slider.value()

    def setValue(self, v: int):
        self.slider.setValue(int(v))


class StatStrip(QFrame):
    """Bandeau de chiffres séparés par des filets, en tête de page."""

    def __init__(self, labels, parent=None):
        super().__init__(parent)
        self.setObjectName("statStrip")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.cells = []
        for lab in labels:
            cell = QWidget()
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(18, 14, 18, 14)
            cl.setSpacing(4)
            cl.addWidget(mono_label(lab))
            v = QLabel("—")
            v.setStyleSheet(f"color: {uh('white')}; background: transparent;")
            v.setFont(display_font(19))
            v.setWordWrap(True)
            d = mono_label("", MUTED, 7.6)
            d.setWordWrap(True)
            cl.addWidget(v)
            cl.addWidget(d)
            cl.addStretch(1)
            lay.addWidget(cell, 1)
            self.cells.append((cell, v, d))

    def set(self, i: int, value: str, detail: str = ""):
        _c, v, d = self.cells[i]
        d.setText(detail.upper())
        old = v.text()
        if value.isdigit() and old.isdigit() and value != old and Ambient.get().enabled:
            a, b, width = int(old), int(value), len(value)
            anim = QVariantAnimation(self)
            anim.setStartValue(float(a))
            anim.setEndValue(float(b))
            anim.setDuration(650)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.valueChanged.connect(lambda x, v=v, w=width: v.setText(str(int(round(x))).zfill(w)))
            anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        else:
            v.setText(value)

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        qp.setBrush(uc(9, 9, 14, 200))
        qp.setPen(QPen(uc(255, 255, 255, 12), 1))
        qp.drawRoundedRect(r, 10, 10)
        qp.setPen(QPen(uc(255, 255, 255, 12), 1))
        for cell, _v, _d in self.cells[1:]:
            x = cell.geometry().left() + 0.5
            qp.drawLine(QPointF(x, r.top() + 1), QPointF(x, r.bottom() - 1))
        qp.end()


class SwatchCell(QWidget):
    """Pastille de couleur de l'effet, avec son code hexadécimal dessous."""

    def __init__(self, button, parent=None):
        super().__init__(parent)
        self.button = button
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(button, 0, Qt.AlignHCenter)
        self.hex = mono_label(button.color().name().upper(), uh("#A7A2BF"), 7.4, upper=False)
        self.hex.setAlignment(Qt.AlignHCenter)
        lay.addWidget(self.hex)
        button.colorChanged.connect(lambda c: self.hex.setText(c.name().upper()))

    def refresh(self):
        self.hex.setText(self.button.color().name().upper())


class DeviceRow(QWidget):
    """Ligne d'appareil : pastille, nom, détails en mono et interrupteur."""

    def __init__(self, name: str, meta: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_Hover)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(60)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(14)
        lay.addWidget(IconTile(""))
        col = QVBoxLayout()
        col.setSpacing(2)
        self.name = QLabel(name)
        self.name.setStyleSheet("font-size: 10.5pt; background: transparent;")
        col.addWidget(self.name)
        col.addWidget(mono_label(meta, MUTED, 7.6))
        lay.addLayout(col, 1)
        self.switch = ToggleSwitch()
        lay.addWidget(self.switch)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.switch.isEnabled():
            self.switch.click()
        super().mousePressEvent(e)

    def paintEvent(self, _):
        qp = QPainter(self)
        r = QRectF(self.rect())
        if self.underMouse() and self.switch.isEnabled():
            qp.fillRect(r, uc(195, 160, 245, 8))
            qp.fillRect(QRectF(0, 0, 2, r.height()), QColor(TEAL))
        qp.fillRect(QRectF(0, r.height() - 1, r.width(), 1), uc(255, 255, 255, 13))
        qp.end()


class SideRow(QPushButton):
    """Ligne compacte du bas de la barre latérale : action à gauche, indice mono à droite."""

    def __init__(self, text: str, hint: str = "", hint_color: str | None = None, danger=False):
        super().__init__()
        self.setObjectName("sideRow")
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        self.main = QLabel(text)
        self.main.setStyleSheet(f"color: {ERR if danger else uh('#C9C5DD')}; background: transparent;")
        self.hint = mono_label(hint, hint_color, 7.6, upper=False)
        for w in (self.main, self.hint):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay.addWidget(self.main)
        lay.addStretch(1)
        lay.addWidget(self.hint)
        self.setMinimumHeight(36)

    def set_hint(self, text: str, color: str | None = None):
        self.hint.setText(text)
        self.hint.setStyleSheet(f"color: {color or MUTED}; background: transparent;")


class NavDelegate(QStyledItemDelegate):
    """Navigation : numéro ou voyant, nom, détails en mono, repère turquoise à gauche.
    Un libellé de rubrique (// vue, // appareils) peut précéder un élément."""

    META, NUM, HEAD, ON = (int(Qt.ItemDataRole.UserRole) + k for k in (1, 2, 3, 4))

    def sizeHint(self, opt, idx):
        h = 54 if idx.data(self.META) else 40
        if idx.data(self.HEAD):
            h += 30
        return QSize(opt.rect.width() or 220, h)

    def paint(self, qp, opt, idx):
        qp.save()
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect)
        head = idx.data(self.HEAD)
        if head:
            qp.setFont(mono_font(7.6))
            qp.setPen(QColor(MUTED))
            qp.drawText(QRectF(r.left() + 10, r.top() + 8, r.width() - 20, 18),
                        Qt.AlignLeft | Qt.AlignVCenter, head.upper())
            r.setTop(r.top() + 30)
        box = r.adjusted(2, 2, -2, -2)
        sel = bool(opt.state & QStyle.StateFlag.State_Selected)
        hov = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        if sel:
            g = QLinearGradient(box.topLeft(), box.topRight())
            g.setColorAt(0, uc(195, 160, 245, 34))
            g.setColorAt(1, uc(195, 160, 245, 0))
            qp.setPen(Qt.NoPen)
            qp.setBrush(g)
            qp.drawRoundedRect(box, 8, 8)
            k = 0.5 + 0.5 * math.sin(Ambient.now() * 2.2) if Ambient.get().enabled else 1.0
            bar = QColor(TEAL)
            bar.setAlpha(int(150 + 105 * k))
            qp.fillRect(QRectF(box.left(), box.top() + 4, 2, box.height() - 8), bar)
            glow = QLinearGradient(box.left(), 0, box.left() + 26, 0)
            glow.setColorAt(0, uc(195, 160, 245, int(40 * k)))
            glow.setColorAt(1, uc(195, 160, 245, 0))
            qp.fillRect(QRectF(box.left() + 2, box.top() + 4, 26, box.height() - 8), glow)
        elif hov:
            qp.setPen(Qt.NoPen)
            qp.setBrush(uc(255, 255, 255, 10))
            qp.drawRoundedRect(box, 8, 8)
        num = idx.data(self.NUM)
        meta = idx.data(self.META)
        title = str(idx.data(Qt.DisplayRole) or "")
        x = box.left() + 12
        if num:
            qp.setFont(mono_font(7.8))
            qp.setPen(QColor(TEAL if sel else MUTED))
            qp.drawText(QRectF(x, box.top(), 24, box.height()), Qt.AlignVCenter, num)
            x += 28
        else:
            on = idx.data(self.ON)
            qp.setPen(Qt.NoPen)
            qp.setBrush(QColor(OK if on else MUTED))
            cy = box.top() + (17 if meta else box.height() / 2)
            qp.drawEllipse(QPointF(x + 3, cy), 3, 3)
            x += 14
        f = QFont("Segoe UI Variable Text", 10)
        qp.setFont(f)
        qp.setPen(QColor(uh("#FFFFFF") if sel else uh("#C9C5DD")))
        fm = qp.fontMetrics()
        if meta:
            qp.drawText(QRectF(x, box.top() + 6, box.right() - x - 8, 20), Qt.AlignVCenter,
                        fm.elidedText(title, Qt.ElideRight, int(box.right() - x - 8)))
            qp.setFont(mono_font(7.2))
            qp.setPen(QColor(MUTED))
            qp.drawText(QRectF(x, box.top() + 27, box.right() - x - 8, 16), Qt.AlignVCenter,
                        str(meta).upper())
        else:
            qp.drawText(QRectF(x, box.top(), box.right() - x - 8, box.height()), Qt.AlignVCenter,
                        fm.elidedText(title, Qt.ElideRight, int(box.right() - x - 8)))
        qp.restore()


# --------------------------------------------------------------------------
# Animations discrètes, préréglages d'effets et assistant d'ambiance
# --------------------------------------------------------------------------

class Ambient(QObject):
    """Une seule horloge (30 images/s) pour les petites animations de l'interface :
    reflet qui glisse sur les panneaux et sous la barre de titre, repère de la
    navigation qui respire. Seulement fenêtre active, et coupée par l'option
    « Animations » des Réglages. Chaque widget ne redessine qu'une fine bande."""

    _inst = None

    def __init__(self):
        super().__init__()
        self.items = []
        self.enabled = True
        self.t0 = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)

    @classmethod
    def get(cls) -> "Ambient":
        if cls._inst is None:
            cls._inst = Ambient()
        return cls._inst

    @classmethod
    def now(cls) -> float:
        return time.monotonic() - cls.get().t0

    def add(self, widget, region_fn=None):
        import weakref
        self.items.append((weakref.ref(widget), region_fn))

    def _tick(self):
        if not self.enabled or not self.items:
            return
        active = QApplication.activeWindow()
        if active is None:
            return
        keep = []
        for ref, fn in self.items:
            w = ref()
            if w is None:
                continue
            try:
                if w.isVisible() and w.window() is active:
                    region = fn(w) if fn else None
                    if region is None:
                        w.update()
                    elif not region.isEmpty():
                        w.update(region)
                keep.append((ref, fn))
            except RuntimeError:          # widget déjà détruit côté Qt
                continue
        self.items = keep


def sweep_line(qp, x0: float, x1: float, y: float, period: float, offset: float = 0.0,
               alpha: int = 150):
    """Reflet lumineux qui parcourt un filet de gauche à droite, puis se repose."""
    if not Ambient.get().enabled:
        return
    ph = ((Ambient.now() + offset) % period) / period
    if ph > 0.42:
        return
    k = ph / 0.42
    span = 160.0
    x = x0 - span + (x1 - x0 + 2 * span) * k
    g = QLinearGradient(x - span, 0, x + span, 0)
    g.setColorAt(0.0, uc(195, 160, 245, 0))
    g.setColorAt(0.5, uc(195, 160, 245, alpha))
    g.setColorAt(1.0, uc(231, 154, 211, 0))
    qp.setPen(QPen(QBrush(g), 1))
    qp.drawLine(QPointF(x0, y), QPointF(x1, y))


def hex_to_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# Préréglages fournis (le fondu entre couleurs, sauf mention contraire)
FX_PRESETS = [
    {"name": "Phantum", "effect": "fade", "colors": ["#C3A0F5", "#A98CF5", "#E79AD3"],
     "speed": 25, "brightness": 90},
    {"name": "Noël", "effect": "fade", "colors": ["#E3262E", "#1FA855", "#F2C14E", "#FFF1D6"],
     "speed": 30, "brightness": 100},
    {"name": "Minuit", "effect": "fade", "colors": ["#1A0B3D", "#3A1D7A", "#6B3FD1"],
     "speed": 15, "brightness": 80},
    {"name": "Aurore boréale", "effect": "fade", "colors": ["#00FFA3", "#00B3FF", "#7B2FF7"],
     "speed": 20, "brightness": 100},
    {"name": "Coucher de soleil", "effect": "fade", "colors": ["#FF5F6D", "#FFC371", "#A44CF5"],
     "speed": 20, "brightness": 100},
    {"name": "Océan", "effect": "fade", "colors": ["#003B73", "#0074B7", "#60A3D9", "#BFD7ED"],
     "speed": 18, "brightness": 90},
    {"name": "Braise", "effect": "fade", "colors": ["#FF2E00", "#FF8C00", "#FFC300"],
     "speed": 40, "brightness": 100},
    {"name": "Cyberpunk", "effect": "fade", "colors": ["#FF00A0", "#00F0FF", "#7A00FF"],
     "speed": 45, "brightness": 100},
    {"name": "Sakura", "effect": "fade", "colors": ["#FFB7C5", "#FF6F91", "#FFF0F5"],
     "speed": 15, "brightness": 85},
    {"name": "Forêt", "effect": "fade", "colors": ["#0B3D20", "#2E8B57", "#A3D977"],
     "speed": 15, "brightness": 85},
    {"name": "Halloween", "effect": "fade", "colors": ["#FF6A00", "#6A0DAD", "#39FF14"],
     "speed": 35, "brightness": 100},
]


def clean_preset(p: dict) -> dict | None:
    """Vérifie et borne un préréglage (venu de l'IA, de l'interprète ou de la config)."""
    import re
    keys = {k: n for k, _l, n in EFFECTS}
    eff = str(p.get("effect", "fade")).strip().lower()
    if eff not in keys:
        return None
    cols = [c.upper() for c in p.get("colors", []) if isinstance(c, str)
            and re.fullmatch(r"#[0-9A-Fa-f]{6}", c.strip() or "")]
    need = keys[eff]
    if eff == "fade":
        cols = cols[:4]
        if len(cols) == 1:
            cols.append(cols[0])
        if not cols:
            return None
    elif need:
        cols = cols[:1] or ["#C3A0F5"]
    else:
        cols = []

    def num(v, d):
        try:
            return max(0, min(100, int(round(float(v)))))
        except (TypeError, ValueError):
            return d
    return {"name": str(p.get("name") or "Ambiance")[:40], "effect": eff, "colors": cols,
            "speed": num(p.get("speed"), 35), "brightness": num(p.get("brightness"), 100)}


def _plain(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


AMB_COLORS = [   # (mots, couleur) : les expressions longues d'abord
    (("bleu nuit", "midnight blue", "navy", "marine"), "#0B1F5C"),
    (("bleu ciel", "sky blue"), "#6EC6FF"), (("bleu glace", "ice"), "#BDEBFF"),
    (("blanc chaud", "warm white"), "#FFD9A8"), (("blanc", "white"), "#FFF4E8"),
    (("rouge", "red", "rubis"), "#FF1E2D"), (("bordeaux", "burgundy"), "#7A0019"),
    (("fuchsia",), "#FF00A0"), (("magenta",), "#FF00C8"), (("rose", "pink"), "#FF5FA2"),
    (("orange", "ambre", "amber"), "#FF7A00"), (("jaune", "yellow"), "#FFD000"),
    (("dore", "gold", "golden"), "#F2C14E"), (("emeraude", "emerald"), "#00C281"),
    (("menthe", "mint"), "#7FFFD4"), (("vert", "green"), "#1FD15B"),
    (("turquoise", "teal"), "#40E0D0"), (("cyan",), "#00F0FF"), (("indigo",), "#4B2AD1"),
    (("bleu", "blue"), "#1E6BFF"), (("lavande", "lavender", "lilas", "lilac"), "#E79AD3"),
    (("mauve",), "#B57EDC"), (("violet", "purple", "pourpre"), "#7A2FF7"),
]
AMB_MOODS = [
    (("noel", "christmas", "xmas", "sapin"), "Noël"), (("halloween",), "Halloween"),
    (("ocean", "mer ", "sea", "plage", "beach"), "Océan"),
    (("feu", "fire", "braise", "flamme", "ember"), "Braise"),
    (("foret", "forest", "nature", "jungle"), "Forêt"),
    (("aurore", "aurora", "boreale", "northern"), "Aurore boréale"),
    (("coucher", "sunset", "miami", "crepuscule"), "Coucher de soleil"),
    (("cyber", "neon", "synthwave", "futur"), "Cyberpunk"),
    (("sakura", "cerisier", "printemps", "spring"), "Sakura"),
    (("minuit", "midnight"), "Minuit"), (("phantum",), "Phantum"),
]
AMB_EFFECTS = [
    (("arc-en-ciel", "arc en ciel", "rainbow"), "rainbow"), (("vague", "wave"), "wave"),
    (("respir", "pulse", "pulsation", "breath"), "breathe"), (("comete", "comet"), "comet"),
    (("fixe", "statique", "static", "solid", "unie"), "static"),
    (("fondu", "fade", "degrade", "gradient"), "fade"), (("eteins", "eteint", "turn off"), "off"),
]


def interpret_ambiance(text: str, current: dict) -> tuple[str, dict | None]:
    """Interprète local (sans IA) : couleurs, ambiances, effets, vitesse, luminosité."""
    import re
    t = " " + _plain(text) + " "
    en = LANG == "en"
    base = None
    for words, name in AMB_MOODS:
        if any(w in t for w in words):
            base = dict(next(p for p in FX_PRESETS if p["name"] == name))
            break
    zen = any(w in t for w in (" zen", "calme", "relax", "detente", " chill", "doux", "douce"))
    party = any(w in t for w in ("fete", "party", "soiree", " rave", "dance"))
    out = dict(base) if base else {
        "name": "Ambiance", "effect": current.get("effect", "fade"),
        "colors": ["#%02X%02X%02X" % tuple(c) for c in current.get("colors", [])] or ["#C3A0F5"],
        "speed": current.get("speed", 35), "brightness": current.get("brightness", 100)}
    found, used = [], set()
    for words, col in AMB_COLORS:
        for w in words:
            for m in re.finditer(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                span = set(range(m.start(), m.end()))
                if not span & used:
                    used |= span
                    found.append((m.start(), col))
    if not en:            # « rouge et or » : l'or, en français seulement
        for m in re.finditer(r"(?<![a-z])or(?![a-z])", t):
            if m.start() not in used:
                found.append((m.start(), "#F2C14E"))
    cols = [c for _pos, c in sorted(found)]
    cols = list(dict.fromkeys(cols))[:4]
    effect = next((e for words, e in AMB_EFFECTS if any(w in t for w in words)), None)
    if cols:
        out["colors"] = cols
        if not base:
            out["name"] = "Ambiance perso" if not en else "Custom mood"
    if effect:
        out["effect"] = effect
    elif cols and not base:
        out["effect"] = "fade" if len(cols) > 1 else ("breathe" if zen else "static")
    if effect and not cols and not base:
        out["name"] = dict((k, l) for k, l, _ in EFFECTS)[effect]
    if party and not effect and not cols:
        out.update(effect="rainbow", speed=80, name="Fête" if not en else "Party")
    if zen and not party:
        out["speed"] = 12
        if not effect and len(out.get("colors", [])) == 1:
            out["effect"] = "breathe"
    if any(w in t for w in ("tres lent", "very slow")):
        out["speed"] = 6
    elif any(w in t for w in ("plus lent", "slower")):
        out["speed"] = max(0, int(current.get("speed", 35)) - 20)
    elif any(w in t for w in ("lent", "slow")):
        out["speed"] = 15
    if any(w in t for w in ("tres rapide", "very fast")):
        out["speed"] = 95
    elif any(w in t for w in ("plus rapide", "faster")):
        out["speed"] = min(100, int(current.get("speed", 35)) + 20)
    elif any(w in t for w in ("rapide", "fast", "energi", "dynamique")):
        out["speed"] = 75
    if any(w in t for w in ("plus sombre", "moins fort", "darker", "dimmer")):
        out["brightness"] = max(5, int(current.get("brightness", 100)) - 25)
    elif any(w in t for w in ("tamise", "sombre", "faible", "dim ", "discret", "subtle")):
        out["brightness"] = 40
    elif any(w in t for w in ("plus vif", "plus fort", "brighter")):
        out["brightness"] = min(100, int(current.get("brightness", 100)) + 25)
    elif any(w in t for w in ("vif", "intense", "bright", "max")):
        out["brightness"] = 100
    understood = base or cols or effect or zen or party or any(
        w in t for w in ("lent", "slow", "rapide", "fast", "sombre", "tamise", "vif", "bright"))
    if not understood:
        return ((tr("Je n'ai reconnu ni couleur ni ambiance. Essaie par exemple : « Noël », "
                    "« fondu lent bleu nuit et violet », « océan calme », « rouge fixe tamisé ».")),
                None)
    p = clean_preset(out)
    if p is None:
        return tr("Je n'ai pas pu composer cet éclairage."), None
    eff = tr(dict((k, l) for k, l, _ in EFFECTS)[p["effect"]]).lower()
    speed = p["speed"]
    pace = (tr("lent") if speed < 25 else tr("rapide") if speed > 65 else tr("moyen"))
    cols_txt = f", {len(p['colors'])} {tr('couleurs')}" if len(p["colors"]) > 1 else ""
    return f"{tr(p['name'])} : {eff}{cols_txt}, {pace}, {p['brightness']} %.", p


AI_SYSTEM = (
    "Tu règles l'éclairage RGB d'un PC dans l'appli Luminescent (OpenRGB). Effets possibles : "
    "static (1 couleur), breathe (1 couleur qui respire), comet (1 couleur), fade (fondu entre "
    "2 et 4 couleurs), rainbow et wave (aucune couleur), off. speed et brightness vont de 0 à "
    "100 (speed 35 = moyen, 10 = très lent). Choisis des couleurs saturées qui rendent bien sur "
    "des LEDs : le gris et les couleurs très sombres rendent mal, sauf demande explicite. "
    "Réponds UNIQUEMENT par un objet JSON, sans texte autour : {\"reply\": une phrase courte "
    "dans la langue de l'utilisateur, \"name\": nom court de l'ambiance, \"effect\": ..., "
    "\"colors\": [\"#RRGGBB\", ...], \"speed\": entier, \"brightness\": entier}.")
AI_DEFAULT_MODEL = "claude-haiku-5-5"


def ask_claude(key: str, model: str, history: list, current: dict) -> tuple[str, dict | None]:
    """Une question à Claude (API Anthropic). Renvoie (réponse, préréglage)."""
    import urllib.error
    import urllib.request
    body = {"model": model or AI_DEFAULT_MODEL, "max_tokens": 500,
            "system": AI_SYSTEM + " État actuel : " + json.dumps(current, ensure_ascii=False),
            "messages": history[-12:]}
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=json.dumps(body).encode("utf-8"),
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError(tr("clé API refusée")) from None
        raise RuntimeError(f"HTTP {exc.code}") from None
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        return text.strip()[:300], None
    try:
        obj = json.loads(text[a:b + 1])
    except ValueError:
        return text.strip()[:300], None
    return str(obj.get("reply", "")).strip()[:400], clean_preset(obj)


class AiJob(QThread):
    done = Signal(str, object, str)     # réponse, préréglage, erreur

    def __init__(self, key, model, history, current, text, parent=None):
        super().__init__(parent)
        self.args = (key, model, list(history), dict(current), text)

    def run(self):
        key, model, history, current, text = self.args
        if key:
            try:
                reply, preset = ask_claude(key, model, history, current)
                self.done.emit(reply, preset, "")
                return
            except Exception as exc:
                err = str(exc)
                reply, preset = interpret_ambiance(text, current)
                self.done.emit(reply, preset, err)
                return
        reply, preset = interpret_ambiance(text, current)
        self.done.emit(reply, preset, "")


class ColorDots(QWidget):
    """Petite rangée de pastilles pour montrer les couleurs d'un préréglage."""

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self.colors = [QColor(c) for c in colors]
        self.setFixedHeight(16)
        self.setMinimumWidth(18 * max(1, len(self.colors)))

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        for i, c in enumerate(self.colors):
            qp.setBrush(c)
            qp.setPen(QPen(uc(255, 255, 255, 50), 1))
            qp.drawEllipse(QPointF(8 + i * 18, 8), 6, 6)
        qp.end()


class PresetChip(QAbstractButton):
    """Préréglage : petite barre dégradée de ses couleurs, puis son nom."""

    def __init__(self, preset: dict, user=False, kind="preset", parent=None):
        super().__init__(parent)
        self.preset = preset
        self.user = user
        self.kind = kind            # "preset", "save" ou "ai"
        self.active = False
        self.setText(tr(preset.get("name", "")) if kind == "preset" else preset.get("name", ""))
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setFont(QFont("Segoe UI Variable Text", 9))

    def sizeHint(self):
        fm = self.fontMetrics()
        extra = 46 if self.kind == "preset" else 22
        return QSize(fm.horizontalAdvance(self.text()) + extra + 12, 32)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        hover = self.underMouse()
        qp.setPen(Qt.NoPen)
        if self.kind == "ai":
            g = QLinearGradient(r.topLeft(), r.topRight())
            g.setColorAt(0, uc(195, 160, 245, 56 if hover else 38))
            g.setColorAt(1, uc(231, 154, 211, 56 if hover else 38))
            qp.setBrush(g)
        elif self.kind == "save":
            qp.setBrush(uc(195, 160, 245, 26) if hover else uc(255, 255, 255, 11))
        else:
            qp.setBrush(uc(195, 160, 245, 62) if self.active else
                        uc(195, 160, 245, 26) if hover else uc(255, 255, 255, 11))
        qp.drawRoundedRect(r, 10, 10)
        x = r.left() + 10
        if self.kind == "preset":
            cols = self.preset.get("colors") or ["#C3A0F5"]
            bar = QRectF(x, r.center().y() - 5, 26, 10)
            g = QLinearGradient(bar.topLeft(), bar.topRight())
            for i, c in enumerate(cols):
                g.setColorAt(i / max(1, len(cols) - 1), QColor(c))
            qp.setBrush(g)
            qp.setPen(QPen(uc(255, 255, 255, 36), 1))     # filet d'échantillon : garde lisibles les teintes sombres
            qp.drawRoundedRect(bar, 5, 5)
            x += 34
        qp.setPen(QColor(uh("#FFFFFF") if (hover or self.active) else uh("#C9C5DD")))
        if self.kind == "ai":
            qp.setPen(QColor(TEAL))
        qp.setFont(self.font())
        qp.drawText(QRectF(x, r.top(), r.right() - x - 8, r.height()),
                    Qt.AlignVCenter | Qt.AlignLeft, self.text())
        qp.end()


class AmbianceDialog(QDialog):
    """Conversation pour décrire l'éclairage voulu. Avec une clé API Anthropic, c'est
    Claude qui répond ; sinon un interprète local comprend couleurs, ambiances,
    effets, vitesse et luminosité. Chaque proposition s'applique tout de suite."""

    def __init__(self, page):
        super().__init__(page.win)
        self.page = page
        self.win = page.win
        self.history = []
        self.proposal = None
        self.job = None
        self.setWindowTitle(tr("Assistant d'ambiance"))
        self.setMinimumSize(560, 600)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(mono_label("✦ " + tr("Assistant d'ambiance"), TEAL, 8.2))
        t = QLabel(tr("Décris l'éclairage que tu veux"))
        t.setObjectName("pageTitle")
        t.setStyleSheet("font-size: 17pt;")
        col.addWidget(t)
        head.addLayout(col, 1)
        self.mode = StatusPill()
        head.addWidget(self.mode, 0, Qt.AlignTop)
        lay.addLayout(head)

        self.chat_box = QWidget()
        self.chat = QVBoxLayout(self.chat_box)
        self.chat.setContentsMargins(0, 0, 6, 0)
        self.chat.setSpacing(10)
        self.chat.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidget(self.chat_box)
        lay.addWidget(self.scroll, 1)

        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText(tr("Ex. : un fondu lent bleu nuit et violet, comme une aurore"))
        self.input.returnPressed.connect(self.send)
        self.send_btn = QPushButton(tr("Envoyer"))
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.send)
        row.addWidget(self.input, 1)
        row.addWidget(self.send_btn)
        lay.addLayout(row)

        foot = QHBoxLayout()
        self.save_btn = QPushButton(tr("Enregistrer comme préréglage"))
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save)
        keys = QPushButton(tr("Clé IA…"))
        keys.setObjectName("linkBtn")
        keys.setCursor(Qt.PointingHandCursor)
        keys.clicked.connect(self.set_key)
        close = QPushButton(tr("Fermer"))
        close.clicked.connect(self.accept)
        foot.addWidget(keys)
        foot.addStretch(1)
        foot.addWidget(self.save_btn)
        foot.addWidget(close)
        lay.addLayout(foot)
        self._mode_text()
        self.bubble(tr("Dis-moi l'ambiance voulue : une fête, Noël, « océan calme », "
                       "« rouge et or qui respire doucement »… Je l'applique tout de suite, "
                       "et tu peux affiner : « plus lent », « plus sombre », « ajoute du rose »."),
                    False)

    def _mode_text(self):
        if self.win.cfg.data.get("ai_key"):
            self.mode.setText(tr("IA Claude"), "ok")
        else:
            self.mode.setText(tr("Hors ligne"), "wait")
            self.mode.setToolTip(tr("Sans clé API, un interprète local comprend les couleurs, "
                                    "les ambiances et les vitesses. Ajoute une clé Anthropic "
                                    "(« Clé IA… ») pour des demandes libres."))

    def bubble(self, text: str, user: bool, colors=None):
        w = QFrame()
        w.setStyleSheet(
            "QFrame { border-radius: 10px; border: 1px solid %s; background: %s; }"
            % ((uq(195, 160, 245, 0.45), uq(195, 160, 245, 0.07)) if user
               else (uq(255, 255, 255, 0.09), uq(255, 255, 255, 0.025))))
        bl = QVBoxLayout(w)
        bl.setContentsMargins(12, 9, 12, 10)
        bl.setSpacing(6)
        lab = QLabel(text)
        lab.setWordWrap(True)
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lab.setStyleSheet("border: none; background: transparent;")
        bl.addWidget(lab)
        if colors:
            bl.addWidget(ColorDots(colors))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if user:
            row.addStretch(1)
            row.addWidget(w, 4)
        else:
            row.addWidget(w, 4)
            row.addStretch(1)
        self.chat.insertLayout(self.chat.count() - 1, row)
        QTimer.singleShot(30, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))

    def send(self):
        text = self.input.text().strip()
        if not text or (self.job is not None and self.job.isRunning()):
            return
        self.input.clear()
        self.bubble(text, True)
        self.history.append({"role": "user", "content": text})
        self.send_btn.setEnabled(False)
        self.mode.setText(tr("Réflexion…"), "wait")
        cfg = self.win.cfg.data
        self.job = AiJob(cfg.get("ai_key", ""), cfg.get("ai_model", AI_DEFAULT_MODEL),
                         self.history, self.page.params(), text, self)
        self.job.done.connect(self._answer)
        self.job.start()

    def _answer(self, reply, preset, error):
        self.send_btn.setEnabled(True)
        self._mode_text()
        if error:
            self.bubble(f"{tr('IA indisponible')} ({error}). {tr('Réponse de l’interprète local')} :",
                        False)
        self.history.append({"role": "assistant", "content": json.dumps(
            {"reply": reply, **(preset or {})}, ensure_ascii=False)})
        self.bubble(reply or "…", False, preset["colors"] if preset else None)
        if preset:
            self.proposal = preset
            self.save_btn.setEnabled(True)
            self.page.apply_preset(preset)

    def save(self):
        if self.proposal:
            self.page.save_preset(dict(self.proposal))

    def set_key(self):
        key, ok = QInputDialog.getText(
            self, tr("Clé IA"),
            tr("Clé API Anthropic (console.anthropic.com), payante à l'usage. Laisse vide "
               "pour l'interprète local. Elle reste sur ce PC, dans la config d'Orbit."),
            QLineEdit.Password, self.win.cfg.data.get("ai_key", ""))
        if ok:
            self.win.cfg["ai_key"] = key.strip()
            self._mode_text()


class LangToggle(QFrame):
    """Sélecteur FR / EN de la barre de titre."""

    def __init__(self, win):
        super().__init__()
        self.setObjectName("langToggle")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        self.buttons = {}
        for code in ("fr", "en"):
            b = QPushButton(code.upper())
            b.setObjectName("langBtn")
            b.setCheckable(True)
            b.setChecked(LANG == code)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setFont(mono_font(7.4, QFont.Weight.DemiBold))
            b.setToolTip(tr("Langue de l'interface"))
            b.clicked.connect(lambda _=False, c=code: self._pick(win, c))
            lay.addWidget(b)
            self.buttons[code] = b

    def _pick(self, win, code):
        for c, b in self.buttons.items():
            b.setChecked(c == code)
        win.set_language(code)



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
    DEFAULT_COLORS = ["#2A1460", "#5B2DD1", "#C3A0F5", "#E79AD3"]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.color_buttons = []
        self.swatches = []
        self.target_boxes = {}
        self.n_fade = 3

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)

        self.stop_btn = QPushButton(tr("Arrêter"))
        self.stop_btn.clicked.connect(self.stop)
        off_btn = QPushButton(tr("Tout éteindre"))
        off_btn.setObjectName("danger")
        off_btn.clicked.connect(win.all_off)
        self.live = StatusPill()
        self.live.setText(tr("Live"), "ok")
        self.live.setToolTip(tr("Chaque réglage s'applique tout de suite"))
        self.live.setMinimumHeight(40)
        for b in (self.stop_btn, off_btn):
            b.setMinimumHeight(40)
        lay.addLayout(page_header(tr("01 — effet global"), tr("Tout l'éclairage"),
                                  tr("Un seul effet, synchronisé sur les appareils choisis."),
                                  (self.stop_btn, off_btn, self.live)))
        self._loading = False
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.timeout.connect(lambda: self.run(quiet=True))
        run_key = QShortcut(QKeySequence("Ctrl+Return"), self)
        run_key.setContext(Qt.WidgetWithChildrenShortcut)
        run_key.activated.connect(self.run)

        self.stats = StatStrip([tr("Matériel"), tr("LEDs"), tr("Effet"), tr("Écran LCD")])
        lay.addWidget(self.stats)

        self.strip = LedStrip(self.params)
        lay.addWidget(self.strip)

        box, bl = section("Effet")
        self.effect = ChipGroup()
        for key, label, _ in EFFECTS:
            self.effect.addItem(tr(label), key)
        self.effect.currentIndexChanged.connect(self._effect_changed)
        bl.addWidget(self.effect)
        bl.addSpacing(4)
        bl.addWidget(mono_label(tr("Préréglages")))
        self.presets_box = QWidget()
        self.presets_flow = FlowLayout(self.presets_box, 8)
        bl.addWidget(self.presets_box)
        self._seed_presets()
        self.rebuild_presets()

        row = QHBoxLayout()
        row.setSpacing(34)
        ccol = QVBoxLayout()
        ccol.setSpacing(10)
        ccol.addWidget(mono_label(tr("Couleurs")))
        self.colors_row = QHBoxLayout()
        self.colors_row.setSpacing(8)
        for i, c in enumerate(self.DEFAULT_COLORS):
            b = ColorButton(c, size=46)
            b.colorChanged.connect(self._color_changed)
            b.colorChanged.connect(self.schedule_apply)
            b.clicked.connect(lambda _=False, i=i: self._select_swatch(i))
            b.removeRequested.connect(lambda i=i: self._remove_color(i))
            cell = SwatchCell(b)
            self.color_buttons.append(b)
            self.swatches.append(cell)
            self.colors_row.addWidget(cell, 0, Qt.AlignTop)
        self.add_btn = QPushButton("+")
        self.add_btn.setObjectName("addSwatch")
        self.add_btn.setFixedSize(46, 46)
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.setToolTip(tr("Ajouter une couleur"))
        self.add_btn.clicked.connect(self._add_color)
        add_wrap = QVBoxLayout()
        add_wrap.setContentsMargins(4, 4, 4, 0)
        add_wrap.addWidget(self.add_btn)
        add_wrap.addStretch(1)
        self.colors_row.addLayout(add_wrap)
        self.colors_row.addStretch(1)
        ccol.addLayout(self.colors_row)
        copy_btn = QPushButton(tr("Copier le code couleur").upper())
        copy_btn.setObjectName("linkBtn")
        copy_btn.setCursor(Qt.PointingHandCursor)
        copy_btn.setToolTip("Pour reporter la même couleur dans le Web Driver du clavier")
        copy_btn.clicked.connect(self.copy_color)
        ccol.addWidget(copy_btn, 0, Qt.AlignLeft)
        ccol.addStretch(1)
        row.addLayout(ccol)
        scol = QVBoxLayout()
        scol.setSpacing(18)
        self.speed = LabeledSlider(tr("Vitesse"), 35, TEAL)
        self.bright = LabeledSlider(tr("Luminosité"), 100, LAV)
        self.speed.valueChanged.connect(self.schedule_apply)
        self.bright.valueChanged.connect(self.schedule_apply)
        scol.addWidget(self.speed)
        scol.addWidget(self.bright)
        scol.addStretch(1)
        row.addLayout(scol, 1)
        bl.addLayout(row)
        lay.addWidget(box)

        tbox, self.tl = section(
            "Appareils concernés",
            "Les effets animés tournent tant que l'appli est ouverte. Pour un éclairage "
            "qui reste sans l'appli, utilise les modes matériels de chaque appareil.")
        self.tl.setSpacing(6)
        self.targets_holder = QVBoxLayout()
        self.targets_holder.setSpacing(0)
        self.tl.addLayout(self.targets_holder)
        lay.addWidget(tbox)
        lay.addStretch(1)
        self._select_swatch(0)
        self._effect_changed()

    # --- application immédiate ---
    def schedule_apply(self, *_):
        """Chaque réglage s'applique tout seul, 300 ms après le dernier geste."""
        if self._loading or not self.win.backend.devices:
            return
        self._live_timer.start(300)
        self.mark_active_preset()

    # --- préréglages ---
    def _seed_presets(self):
        """Au premier lancement : l'ambiance en cours devient « Mon ambiance »."""
        cfg = self.win.cfg
        if "fx_presets" in cfg.data:
            return
        mine = []
        last = (cfg.data.get("last_state") or {}).get("global") or {}
        if last.get("effect") == "fade" and last.get("colors"):
            p = clean_preset({"name": tr("Mon ambiance"), "effect": "fade",
                              "colors": ["#%02X%02X%02X" % tuple(c) for c in last["colors"]],
                              "speed": last.get("speed", 35),
                              "brightness": last.get("brightness", 100)})
            if p:
                mine.append(p)
        cfg["fx_presets"] = mine

    def rebuild_presets(self):
        while self.presets_flow.count():
            it = self.presets_flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.preset_chips = []
        user = self.win.cfg.data.get("fx_presets", [])
        for p in user + FX_PRESETS:
            chip = PresetChip(p, user=p in user)
            chip.clicked.connect(lambda _=False, p=p: self.apply_preset(p))
            if p in user:
                chip.setToolTip(tr("Clic droit : supprimer"))
                chip.setContextMenuPolicy(Qt.CustomContextMenu)
                chip.customContextMenuRequested.connect(lambda _pos, p=p: self.delete_preset(p))
            self.presets_flow.addWidget(chip)
            self.preset_chips.append(chip)
        save = PresetChip({"name": "+  " + tr("Enregistrer")}, kind="save")
        save.clicked.connect(self.save_current)
        ai = PresetChip({"name": "✦  " + tr("Décrire une ambiance")}, kind="ai")
        ai.clicked.connect(self.open_assistant)
        self.presets_flow.addWidget(save)
        self.presets_flow.addWidget(ai)
        self.presets_box.updateGeometry()
        self.mark_active_preset()

    def _hex_params(self):
        p = self.params()
        return {"effect": p["effect"], "colors": ["#%02X%02X%02X" % tuple(c) for c in p["colors"]],
                "speed": p["speed"], "brightness": p["brightness"]}

    def mark_active_preset(self):
        if not hasattr(self, "bright"):
            return                      # page encore en construction
        cur = self._hex_params()
        for chip in getattr(self, "preset_chips", []):
            pr = chip.preset
            chip.active = (pr.get("effect") == cur["effect"]
                           and [c.upper() for c in pr.get("colors", [])] == cur["colors"]
                           and pr.get("speed") == cur["speed"])
            chip.update()

    def apply_preset(self, preset: dict):
        p = clean_preset(preset)
        if p is None:
            return
        self.set_params({"effect": p["effect"], "colors": [hex_to_rgb(c) for c in p["colors"]],
                         "speed": p["speed"], "brightness": p["brightness"]})
        self.schedule_apply()
        self.win.notify(f"{tr('Préréglages')} : {tr(p['name'])}")

    def save_preset(self, preset: dict):
        p = clean_preset(preset)
        if p is None:
            return
        name, ok = QInputDialog.getText(self, tr("Enregistrer"), tr("Nom du préréglage"),
                                        QLineEdit.Normal, tr(p["name"]))
        if not ok or not name.strip():
            return
        p["name"] = name.strip()[:40]
        user = [x for x in self.win.cfg.data.get("fx_presets", []) if x.get("name") != p["name"]]
        self.win.cfg["fx_presets"] = [p] + user
        self.rebuild_presets()
        self.win.notify(f"{tr('Préréglage enregistré')} : {p['name']}")

    def save_current(self):
        self.save_preset(dict(self._hex_params(), name=tr("Mon ambiance")))

    def delete_preset(self, preset: dict):
        if QMessageBox.question(self, tr("Préréglages"),
                                f"{tr('Supprimer ce préréglage ?')}\n\n{preset.get('name', '')}") \
                != QMessageBox.Yes:
            return
        self.win.cfg["fx_presets"] = [x for x in self.win.cfg.data.get("fx_presets", [])
                                      if x != preset]
        self.rebuild_presets()

    def open_assistant(self):
        dlg = AmbianceDialog(self)
        dlg.exec()

    # --- état ---
    def effect_key(self):
        return self.effect.currentData()

    def _n_colors(self, key=None):
        key = key or self.effect_key()
        n = dict((k, n) for k, _, n in EFFECTS)[key]
        return self.n_fade if key == "fade" else n

    def params(self):
        key = self.effect_key()
        cols = [b.color() for b in self.color_buttons[:max(self._n_colors(key), 1)]]
        return {
            "effect": key,
            "colors": [(c.red(), c.green(), c.blue()) for c in cols],
            "speed": self.speed.value(),
            "brightness": self.bright.value(),
        }

    def set_params(self, p):
        self._loading = True
        try:
            self._set_params(p)
        finally:
            self._loading = False
        self.mark_active_preset()

    def _set_params(self, p):
        i = self.effect.findData(p.get("effect", "static"))
        if i >= 0:
            self.effect.setCurrentIndex(i)
        for b, c in zip(self.color_buttons, p.get("colors", [])):
            b.setColor(QColor(*c))
        for cell in self.swatches:
            cell.refresh()
        if p.get("effect") == "fade":
            self.n_fade = min(4, max(2, len(p.get("colors", [])) or 2))
        self.speed.setValue(p.get("speed", 35))
        self.bright.setValue(p.get("brightness", 100))
        self._effect_changed()

    def _effect_changed(self, *_):
        key = self.effect_key()
        if hasattr(self, "stats"):
            self.refresh_tiles()
        n = self._n_colors(key)
        for i, cell in enumerate(self.swatches):
            cell.setVisible(i < n)
        fade = key == "fade"
        self.add_btn.setVisible(fade and self.n_fade < 4)
        tip = tr("Clic : changer la couleur · clic droit : la retirer") if fade \
            else tr("Choisir une couleur")
        for b in self.color_buttons:
            b.setToolTip(tip)
        static = key in ("static", "off")
        self.speed.setEnabled(not static)
        self._color_changed()
        self.strip.update()
        if hasattr(self, "_live_timer"):
            self.schedule_apply()

    def _select_swatch(self, i):
        for j, b in enumerate(self.color_buttons):
            b.setSelected(j == i)

    def _add_color(self):
        if self.effect_key() != "fade" or self.n_fade >= 4:
            return
        self.n_fade += 1
        self._effect_changed()
        self._select_swatch(self.n_fade - 1)

    def _remove_color(self, i):
        if self.effect_key() != "fade" or self.n_fade <= 2 or i >= self.n_fade:
            return
        for j in range(i, self.n_fade - 1):
            self.color_buttons[j].setColor(self.color_buttons[j + 1].color())
        last = self.n_fade - 1
        self.color_buttons[last].setColor(QColor(self.DEFAULT_COLORS[last]))
        self.n_fade -= 1
        for cell in self.swatches:
            cell.refresh()
        self._select_swatch(max(0, i - 1))
        self._effect_changed()

    def _color_changed(self, *_):
        self.win.set_accent(self.color_buttons[0].color())

    def copy_color(self):
        c = self.color_buttons[0].color()
        text = f"{c.name().upper()}  (R {c.red()}, V {c.green()}, B {c.blue()})"
        QApplication.clipboard().setText(c.name().upper())
        self.win.notify(f"{tr('Copié')} : {text}")

    def rebuild_targets(self, devices):
        while self.targets_holder.count():
            item = self.targets_holder.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.target_boxes = {}
        if not devices:
            lab = QLabel(tr("Aucun appareil détecté pour l'instant."))
            lab.setObjectName("hint")
            self.targets_holder.addWidget(lab)
            return
        for dev in devices:
            n = len(dev.leds)
            kind = tr(TYPE_LABELS.get(type_name(dev), "Appareil"))
            if n == 0:
                meta = f"{kind} · {tr('aucune LED configurée')}"
            else:
                meta = f"{kind} · {n} LED{'S' if n > 1 else ''}"
                if single_color_device(dev):
                    meta += " · " + tr("couleur unique")
            row = DeviceRow(dev.name, meta)
            sw = row.switch
            sw.clicked.connect(lambda _=False, d=dev: self._device_toggled(d))
            if n == 0:
                sw.setEnabled(False)
            elif is_gpu(dev):
                sw.setChecked(bool(self.win.cfg["gpu_in_effects"]))
                row.setToolTip(tr("Désactivé par défaut : écrire en continu sur le GPU peut "
                                  "gêner l'écran LCD. Modifiable dans Réglages."))
            else:
                sw.setChecked(True)
            self.target_boxes[dev.name] = sw
            self.targets_holder.addWidget(row)

    def refresh_tiles(self):
        devs = self.win.backend.devices
        if devs:
            leds = sum(len(d.leds) for d in devs)
            self.stats.set(0, f"{len(devs):02d}", tr("appareils" if len(devs) > 1 else "appareil"))
            self.stats.set(1, str(leds), tr("pilotées via OpenRGB"))
        else:
            self.stats.set(0, tr("Hors ligne"), tr("en attente du serveur OpenRGB"))
            self.stats.set(1, "—", "")
        label = tr(dict((k, l) for k, l, _ in EFFECTS).get(self.effect_key(), ""))
        eng = self.win.engine
        if eng.running:
            self.stats.set(2, label, tr("Animation en cours"))
        elif eng.hw_devices:
            self.stats.set(2, label, tr("Mode intégré") + " : " + ", ".join(
                short_name(n) for n in eng.hw_devices))
        else:
            self.stats.set(2, label, tr("Prêt à appliquer"))
        cfg = self.win.cfg.data
        if cfg.get("overlay_enabled"):
            n = len(cfg.get("overlay_widgets", []))
            self.stats.set(3, tr("Statistiques"), f"{n} · {tr('valeurs en défilement')}")
        elif cfg.get("lcd_last_mode") is not None:
            self.stats.set(3, tr("Média affiché"), tr("image ou GIF de Luminescent"))
        else:
            self.stats.set(3, tr("Par défaut"), tr("animation d'origine"))

    def _device_toggled(self, dev):
        """Interrupteur d'un appareil : il rejoint l'effet ou s'éteint, sans rien d'autre à faire."""
        if self.win.writes_blocked():
            return
        on = self.target_boxes[dev.name].isChecked()
        self.run(quiet=True)
        if not on:
            try:
                dev.set_custom_mode()
                dev.set_color(RGBColor(0, 0, 0))
            except Exception as exc:
                self.win.notify(f"{dev.name} : {exc}", error=True)

    def selected_devices(self):
        return [d for d in self.win.backend.devices
                if self.target_boxes.get(d.name) and self.target_boxes[d.name].isChecked()]

    def run(self, quiet=False):
        devs = self.selected_devices()
        if self.win.writes_blocked():
            return
        if not devs:
            self.win.engine.stop()
            if not quiet:
                self.win.notify(tr("Active au moins un appareil."))
            self.refresh_tiles()
            return
        self.win.engine.start(devs, self.params(), self.win.cfg["fps"],
                              hw_first=self.win.cfg.data.get("hw_effects", True))
        key = self.effect_key()
        hw = self.win.engine.hw_devices
        self.live.setText(tr("Live"), "ok")
        if quiet:
            self.win.remember_state()
            self.refresh_tiles()
            return
        if key in ("static", "off"):
            self.win.notify(tr("Effet appliqué."))
        elif hw and not self.win.engine.running:
            self.win.notify("Effet appliqué avec les modes intégrés du matériel : "
                            + ", ".join(hw) + ".")
        elif hw:
            self.win.notify("Modes intégrés sur " + ", ".join(hw) + ", animation par "
                            "l'appli sur les autres appareils.")
        else:
            self.win.notify(tr("Animation en cours. Elle s'arrête si tu fermes l'appli."))
        self.win.remember_state()
        self.refresh_tiles()

    def stop(self):
        self.win.engine.stop()
        self.live.setText(tr("En pause"), "wait")
        self.win.notify(tr("Animation arrêtée."))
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
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)

        meta = getattr(dev, "metadata", None)
        bits = [tr(TYPE_LABELS.get(type_name(dev), "Appareil"))]
        for attr in ("vendor", "location", "version"):
            v = getattr(meta, attr, "") if meta else ""
            if v:
                bits.append(str(v))
        n_leds = len(dev.leds)
        lay.addLayout(page_header(f"{tr('03 — appareil')} · {n_leds} LED{'S' if n_leds > 1 else ''}",
                                  dev.name, "  ·  ".join(bits)))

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
        self.quick = ColorPicker("#C3A0F5")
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
                state.setStyleSheet(f"color: {OK};")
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


class RigPage(QWidget):
    """Rubans LED Bluetooth du rig (Lotus Lantern / BLEDOM) : un seul réglage pour le groupe."""
    changed = Signal()                  # venu du fil Bluetooth
    scanned = Signal(list, str)

    STATES = {"idle": ("en attente", MUTED), "connecting": ("connexion…", TEAL),
              "ok": ("connecté", "#5BE49B"), "busy": ("occupé : ferme Lotus Lantern sur le "
              "téléphone", "#F3C27B"), "lost": ("hors de portée, nouvel essai…", "#F3C27B"),
              "disabled": ("désactivé", MUTED)}

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.rig = win.rig
        self.rows = {}
        self._building = False
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self._save)
        self.changed.connect(self.refresh)
        self.scanned.connect(self._scan_done)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)
        lay.addLayout(page_header(
            tr("02 — rig"), tr("Rubans du rig"),
            tr("Les rubans Lotus Lantern (Bluetooth) du groupe « rig » : un seul réglage "
               "pour tous. Ferme l'appli Lotus Lantern sur le téléphone, un ruban n'accepte "
               "qu'une connexion à la fois.")))

        if not self.rig.available:
            warn = QLabel("Le module bleak manque (Bluetooth). Relance installer.bat pour "
                          "l'ajouter.")
            warn.setStyleSheet(f"color: {ERR};")
            warn.setWordWrap(True)
            lay.addWidget(warn)

        # --- rubans ---
        sbox, self.strip_lay = section("Rubans")
        lay.addWidget(sbox)

        # --- réglage commun ---
        cbox, cl = section("Réglage du groupe")
        row = QHBoxLayout()
        row.addWidget(mono_label(tr("Allumés")))
        self.power = ToggleSwitch()
        self.power.clicked.connect(self._power)
        row.addWidget(self.power)
        row.addStretch(1)
        cl.addLayout(row)

        self.mode = ChipGroup()
        for label, data in ((tr("Fixe"), "static"), (tr("Respiration"), "breathe"),
                            (tr("Arc-en-ciel"), "rainbow"), (tr("Effets du ruban"), "builtin")):
            self.mode.addItem(label, data)
        self.mode.currentIndexChanged.connect(self._mode)
        cl.addWidget(self.mode)

        crow = QHBoxLayout()
        crow.addWidget(mono_label(tr("Couleur")))
        self.color = ColorButton("#5B2DD1")
        self.color.colorChanged.connect(self._color)
        crow.addWidget(self.color)
        crow.addSpacing(24)
        self.builtin_label = mono_label(tr("Effet n°"))
        crow.addWidget(self.builtin_label)
        self.builtin = QSpinBox()
        self.builtin.setRange(1, 22)
        self.builtin.valueChanged.connect(self._builtin)
        crow.addWidget(self.builtin)
        crow.addStretch(1)
        cl.addLayout(crow)

        self.bright = LabeledSlider(tr("Luminosité"), 100, TEAL)
        self.bright.valueChanged.connect(self._bright)
        cl.addWidget(self.bright)
        self.speed = LabeledSlider(tr("Vitesse"), 50, TEAL)
        self.speed.valueChanged.connect(self._speed)
        cl.addWidget(self.speed)
        lay.addWidget(cbox)

        # --- étalonnage des teintes ---
        kbox, kl = section("Étalonnage des teintes",
                           "Affiche la même couleur sur le PC et sur les rubans, puis baisse le "
                           "rouge, le vert ou le bleu des rubans jusqu'à ce que la teinte soit "
                           "la même que celle des LEDs du PC.")
        trow = QHBoxLayout()
        for label, rgb in ((tr("Blanc"), (255, 255, 255)), (tr("Rouge"), (255, 0, 0)),
                           (tr("Vert"), (0, 255, 0)), (tr("Bleu"), (0, 0, 255)),
                           (tr("Orange"), (255, 120, 0)), (tr("Violet"), (91, 45, 209))):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, c=rgb: self.win.show_test_color(c))
            trow.addWidget(b)
        kl.addLayout(trow)
        self.gain_sliders = []
        for i, name in enumerate((tr("Rouge des rubans"), tr("Vert des rubans"),
                                  tr("Bleu des rubans"))):
            sl = LabeledSlider(name, int(round(self.rig.gain[i] * 100)), TEAL)
            sl.slider.setRange(30, 100)
            sl.setValue(int(round(self.rig.gain[i] * 100)))
            sl.valueChanged.connect(self._gain)
            kl.addWidget(sl)
            self.gain_sliders.append(sl)
        reset = QPushButton(tr("Réinitialiser l'étalonnage"))
        reset.clicked.connect(self._gain_reset)
        kl.addWidget(reset, 0, Qt.AlignLeft)
        lay.addWidget(kbox)

        # --- recherche ---
        fbox, fl = section("Ajouter un ruban",
                           "Allume le ruban, ferme Lotus Lantern sur le téléphone, puis cherche.")
        frow = QHBoxLayout()
        self.find_btn = QPushButton(tr("Rechercher les rubans à proximité"))
        self.find_btn.clicked.connect(self._scan)
        self.find_btn.setEnabled(self.rig.available)
        self.find_label = QLabel("")
        self.find_label.setObjectName("hint")
        self.find_label.setWordWrap(True)
        frow.addWidget(self.find_btn)
        frow.addWidget(self.find_label, 1)
        fl.addLayout(frow)
        self.found_lay = QVBoxLayout()
        fl.addLayout(self.found_lay)
        lay.addWidget(fbox)
        lay.addStretch(1)

        self.sync()
        self.refresh()

    # --- affichage ---
    def sync(self):
        """Recopie le réglage du contrôleur dans les contrôles, sans le renvoyer."""
        lk = self.rig.look
        self._building = True
        try:
            self.power.setChecked(lk.power)
            self.mode.setCurrentIndex(max(0, self.mode.findData(lk.mode)))
            self.color.setColor(QColor(*lk.color))
            self.builtin.setValue(lk.builtin)
            self.bright.setValue(lk.brightness)
            self.speed.setValue(lk.speed)
        finally:
            self._building = False
        self._visibility()

    def _visibility(self):
        m = self.rig.look.mode
        self.color.setVisible(m != "rainbow" and m != "builtin")
        self.builtin.setVisible(m == "builtin")
        self.builtin_label.setVisible(m == "builtin")
        self.speed.setVisible(m != "static")

    def refresh(self):
        want = [s.addr for s in self.rig.strips]
        if want != list(self.rows):
            while self.strip_lay.count() > 1:      # le premier élément est l'en-tête
                it = self.strip_lay.takeAt(1)
                w = it.widget()
                if w is not None:
                    w.deleteLater()
                elif it.layout() is not None:
                    while it.layout().count():
                        c = it.layout().takeAt(0).widget()
                        if c is not None:
                            c.deleteLater()
                    it.layout().deleteLater()
            self.rows = {}
            for s in self.rig.strips:
                self._add_row(s)
            if not self.rig.strips:
                self.empty = QLabel(tr("Aucun ruban : utilise la recherche ci-dessous."))
                self.empty.setObjectName("hint")
                self.strip_lay.addWidget(self.empty)
        for s in self.rig.strips:
            r = self.rows.get(s.addr)
            if r is None:
                continue
            raw, col = self.STATES.get(s.state, (s.state, MUTED))
            text = tr(raw)
            if s.state in ("lost", "busy") and s.msg and "occupé" not in raw:
                text = f"{text} ({s.msg})" if len(s.msg) < 50 else text
            r["state"].setText(text)
            r["state"].setStyleSheet(f"color: {col}; background: transparent;")
            r["sw"].blockSignals(True)
            r["sw"].setChecked(s.enabled)
            r["sw"].blockSignals(False)

    def _add_row(self, s):
        row = QHBoxLayout()
        sw = ToggleSwitch()
        sw.setChecked(s.enabled)
        sw.clicked.connect(lambda _=False, a=s.addr, w=sw: self._enable(a, w.isChecked()))
        name = QLabel(f"{s.name}")
        name.setStyleSheet("color: white; background: transparent;")
        addr = mono_label(s.addr, MUTED, 7.6, upper=False)
        state = QLabel("")
        rm = QPushButton(tr("Retirer"))
        rm.clicked.connect(lambda _=False, a=s.addr: self._remove(a))
        row.addWidget(sw)
        row.addWidget(name)
        row.addWidget(addr)
        row.addStretch(1)
        row.addWidget(state)
        row.addWidget(rm)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.strip_lay.addWidget(holder)
        self.rows[s.addr] = {"state": state, "sw": sw}

    # --- actions ---
    def _push(self, **kw):
        if self._building:
            return
        self.rig.set_look(**kw)
        self.save_timer.start(500)

    def _power(self):
        self.win.rig_user_power = self.power.isChecked()
        self._push(power=self.power.isChecked())

    def _mode(self, _i):
        data = self.mode.currentData()
        if data:
            self._push(mode=data)
            self._visibility()

    def _color(self, c):
        self._push(color=(c.red(), c.green(), c.blue()))

    def _builtin(self, v):
        self._push(builtin=int(v))

    def _bright(self, v):
        self._push(brightness=int(v))

    def _speed(self, v):
        self._push(speed=int(v))

    def _gain(self, _v=None):
        if self._building:
            return
        self.rig.set_gain(*(sl.value() / 100.0 for sl in self.gain_sliders))
        self.save_timer.start(500)

    def _gain_reset(self):
        self._building = True
        for sl in self.gain_sliders:
            sl.setValue(100)
        self._building = False
        self._gain()

    def _enable(self, addr, on):
        self.rig.set_enabled(addr, on)
        self.save_timer.start(500)

    def _remove(self, addr):
        self.rig.remove_strip(addr)
        self.refresh()
        self.save_timer.start(500)

    def _save(self):
        self.win.save_rig()

    def _scan(self):
        self.find_btn.setEnabled(False)
        self.find_label.setText(tr("Recherche en cours (6 s)…"))
        self.rig.scan(6.0, lambda res, err: self.scanned.emit(res, err))

    def _scan_done(self, res, err):
        self.find_btn.setEnabled(self.rig.available)
        while self.found_lay.count():
            w = self.found_lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        if err:
            self.find_label.setText(f"Recherche impossible : {err}. Le Bluetooth de Windows "
                                    "est-il activé ?")
            return
        new = [(n, a) for n, a in res if self.rig.find(a) is None]
        self.find_label.setText(tr("Aucun nouveau ruban trouvé.") if not new
                                else tr("Rubans trouvés :"))
        for name, addr in new:
            b = QPushButton(f"Ajouter {name}  ·  {addr}")
            b.clicked.connect(lambda _=False, n=name, a=addr: self._add(n, a))
            self.found_lay.addWidget(b)

    def _add(self, name, addr):
        self.rig.add_strip(addr, name)
        self.refresh()
        self.save_timer.start(300)
        self.find_label.setText(tr("Ruban ajouté."))


class SegMode(QWidget):
    """Choix d'un effet en trois pastilles collées (même interface utile qu'un QComboBox)."""
    currentIndexChanged = Signal(int)

    def __init__(self, options, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.items = []
        self.index = -1
        for i, (data, label) in enumerate(options):
            b = QPushButton(label)
            b.setObjectName("pill")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self.setCurrentIndex(i))
            lay.addWidget(b)
            self.items.append((data, b))
        self.setCurrentIndex(0)

    def currentData(self):
        return self.items[self.index][0] if self.index >= 0 else None

    def findData(self, data):
        return next((i for i, it in enumerate(self.items) if it[0] == data), -1)

    def setCurrentIndex(self, i):
        changed = i != self.index
        self.index = i
        for k, (_, b) in enumerate(self.items):
            b.setChecked(k == i)
        if changed:
            self.currentIndexChanged.emit(i)


class EventCard(QFrame):
    """Une ligne de la page Course : carte à liseré lumineux de la couleur du fait de course."""

    def __init__(self, color: QColor, on: bool):
        super().__init__()
        self._color = QColor(color)
        self._on = on
        self._hover = False
        self.setObjectName("evCard")
        self.setAttribute(Qt.WA_Hover, True)
        self.setMinimumHeight(64)

    def set_color(self, c: QColor):
        self._color = QColor(c)
        self.update()

    def set_on(self, on: bool):
        self._on = on
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        c = QColor(self._color)
        # halo de la couleur, côté gauche
        g = QLinearGradient(r.left(), 0, r.left() + r.width() * 0.45, 0)
        c1, c2 = QColor(c), QColor(c)
        c1.setAlpha(46 if self._on else 12)
        c2.setAlpha(0)
        g.setColorAt(0, c1)
        g.setColorAt(1, c2)
        p.setPen(Qt.NoPen)
        p.setBrush(uc(255, 255, 255, 7))
        p.drawRoundedRect(r, 10, 10)
        p.setBrush(QBrush(g))
        p.drawRoundedRect(r, 10, 10)
        border = uc(195, 160, 245, 72) if self._hover else uc(255, 255, 255, 22)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(border, 1))
        p.drawRoundedRect(r, 10, 10)
        # liseré de couleur
        bar = QColor(c)
        bar.setAlpha(255 if self._on else 70)
        p.setPen(Qt.NoPen)
        p.setBrush(bar)
        p.drawRoundedRect(QRectF(r.left() + 1, r.top() + 11, 3, r.height() - 22), 1.5, 1.5)


class RacePage(QWidget):
    """Lumières de course : les rubans (et le PC, en option) réagissent à LMU."""
    status = Signal(dict)
    pc_scene = Signal(object)

    NAMES = {"red": "Drapeau rouge", "green": "Drapeau vert / reprise", "contact": "Contact",
             "finish": "Damier (arrivée)", "penalty": "Pénalité", "fcy": "Neutralisation (FCY)",
             "best_lap": "Meilleur tour personnel", "yellow": "Drapeau jaune", "blue": "Drapeau bleu"}
    HINTS = {"red": "tant que la course est arrêtée", "green": "éclat au départ ou à la reprise",
             "contact": "éclat après un choc", "finish": "éclat quand tu passes la ligne",
             "penalty": "éclat quand une pénalité tombe", "fcy": "tant que la neutralisation dure",
             "best_lap": "éclat quand tu bats ton meilleur temps",
             "yellow": "jaune local ou sur ton secteur", "blue": "un plus rapide arrive"}
    MODE_LABELS = (("static", "Fixe"), ("pulse", "Pulsé"), ("flash", "Clignotant"))
    PHASES = {0: "avant la session", 1: "reconnaissance", 2: "grille", 3: "tour de formation",
              4: "feux de départ", 5: "course (vert)", 6: "neutralisation", 7: "course arrêtée",
              8: "session terminée", 9: "en pause"}

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.race = win.race
        self.rows = {}
        self._building = True
        self.status.connect(self._status)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self._save)
        cfg = self.race.cfg

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)
        lay.addLayout(page_header(
            tr("03 — course"), tr("Lumières de course"),
            tr("Les lumières changent selon ce qui se passe dans Le Mans Ultimate : drapeaux, "
               "contacts, pénalités, meilleur tour. Lecture seule de la mémoire partagée du jeu.")))

        if not self.race.available:
            warn = QLabel("Lecture de LMU indisponible (Windows et fichier lmu_shm.py requis).")
            warn.setStyleSheet(f"color: {ERR};")
            warn.setWordWrap(True)
            lay.addWidget(warn)

        # --- état et réglages généraux ---
        gbox, gl = section("État")
        self.state_label = QLabel("")
        self.state_label.setWordWrap(True)
        gl.addWidget(self.state_label)
        row = QHBoxLayout()
        row.addWidget(mono_label(tr("Lumières de course")))
        self.enabled = ToggleSwitch()
        self.enabled.setChecked(cfg["enabled"])
        self.enabled.clicked.connect(self._changed)
        row.addWidget(self.enabled)
        row.addSpacing(26)
        row.addWidget(mono_label(tr("Rubans")))
        self.t_rig = ToggleSwitch()
        self.t_rig.setChecked(cfg["rig"])
        self.t_rig.clicked.connect(self._changed)
        row.addWidget(self.t_rig)
        row.addSpacing(26)
        row.addWidget(mono_label(tr("PC (couleur fixe)")))
        self.t_pc = ToggleSwitch()
        self.t_pc.setChecked(cfg["pc"])
        self.t_pc.clicked.connect(self._changed)
        row.addWidget(self.t_pc)
        row.addStretch(1)
        gl.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(mono_label(tr("Sans fait de course")))
        self.ambient = ChipGroup()
        self.ambient.addItem(tr("Ma couleur"), "off")
        self.ambient.addItem(tr("Respiration de ma couleur"), "breathe")
        self.ambient.setCurrentIndex(max(0, self.ambient.findData(cfg["ambient"])))
        self.ambient.currentIndexChanged.connect(self._changed)
        row.addWidget(self.ambient, 1)
        gl.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(mono_label(tr("Sensibilité au contact")))
        self.threshold = QSpinBox()
        self.threshold.setRange(0, 20000)
        self.threshold.setSingleStep(50)
        self.threshold.setFixedWidth(90)
        self.threshold.setAlignment(Qt.AlignCenter)
        self.threshold.setValue(int(cfg["contact_threshold"]))
        self.threshold.valueChanged.connect(self._changed)
        row.addWidget(self.threshold)
        hint = QLabel(tr("plus bas = plus sensible ; à régler après quelques tours"))
        hint.setObjectName("hint")
        row.addWidget(hint, 1)
        gl.addLayout(row)
        lay.addWidget(gbox)

        # --- un réglage par fait de course ---
        ebox, el = section("Faits de course",
                           "Active, choisis la couleur et l'effet. « Tester » joue la scène "
                           "sur les rubans sans lancer le jeu.")
        groups = (("// tant que ça dure", "state"), ("// éclats", "event"))
        for title_text, kind in groups:
            names = sorted((n for n in raceevents.EVENTS if raceevents.EVENTS[n]["kind"] == kind),
                           key=lambda n: -raceevents.EVENTS[n]["prio"])
            if not names:
                continue
            el.addSpacing(4)
            el.addWidget(mono_label(title_text, TEAL, 8.2))
            for name in names:
                ec = cfg["events"][name]
                card = EventCard(QColor(*ec["color"]), ec["on"])
                r = QHBoxLayout(card)
                r.setContentsMargins(18, 8, 14, 8)
                r.setSpacing(12)
                sw = ToggleSwitch()
                sw.setChecked(ec["on"])
                title = QVBoxLayout()
                title.setSpacing(1)
                nm = QLabel(tr(self.NAMES[name]))
                nm.setStyleSheet("color: #ECEAF5; background: transparent; font-weight: 600;")
                sub = QLabel(tr(self.HINTS[name]))
                sub.setObjectName("hint")
                title.addStretch(1)
                title.addWidget(nm)
                title.addWidget(sub)
                title.addStretch(1)
                col = ColorButton(QColor(*ec["color"]).name(), size=26)
                mode = SegMode([(d, tr(l)) for d, l in self.MODE_LABELS])
                mode.setCurrentIndex(max(0, mode.findData(ec["mode"])))
                secs = None
                if kind == "event":
                    secs = QSpinBox()
                    secs.setButtonSymbols(QSpinBox.NoButtons)
                    secs.setAlignment(Qt.AlignCenter)
                    secs.setFixedWidth(64)
                    secs.setRange(1, 30)
                    secs.setSuffix(" s")
                    secs.setValue(int(round(ec["seconds"] or 4)))
                    secs.setStyleSheet("QSpinBox { padding: 4px 4px; }")
                test = QPushButton("▶  " + tr("Tester"))
                test.setFixedWidth(96)
                test.setStyleSheet("QPushButton { padding: 6px 10px; }")
                controls = [col, mode] + ([secs] if secs is not None else [])   # « Tester » reste actif

                def _apply(on, card=card, controls=controls):
                    card.set_on(on)
                    for w in controls:
                        w.setEnabled(on)

                sw.clicked.connect(lambda on, f=_apply: f(bool(on)))
                col.colorChanged.connect(lambda *_, c=col, card=card: card.set_color(c.color()))
                sw.clicked.connect(self._changed)
                col.colorChanged.connect(self._changed)
                mode.currentIndexChanged.connect(self._changed)
                if secs is not None:
                    secs.valueChanged.connect(self._changed)
                test.clicked.connect(lambda _=False, n=name: self._test(n))
                r.addWidget(sw)
                r.addLayout(title, 1)
                r.addWidget(col)
                r.addWidget(mode)
                r.addWidget(secs) if secs is not None else r.addSpacing(64)
                r.addWidget(test)
                _apply(ec["on"])
                el.addWidget(card)
                self.rows[name] = {"sw": sw, "col": col, "mode": mode, "secs": secs}
        lay.addWidget(ebox)
        lay.addStretch(1)
        self._building = False
        self._status({"connected": False, "phase": None, "scene": None, "track": ""})

    def to_config(self) -> dict:
        ev = {}
        for name, r in self.rows.items():
            c = r["col"].color()
            ev[name] = {"on": r["sw"].isChecked(), "color": [c.red(), c.green(), c.blue()],
                        "mode": r["mode"].currentData()}
            if r["secs"] is not None:
                ev[name]["seconds"] = r["secs"].value()
        return {"enabled": self.enabled.isChecked(), "rig": self.t_rig.isChecked(),
                "pc": self.t_pc.isChecked(), "ambient": self.ambient.currentData(),
                "contact_threshold": self.threshold.value(), "events": ev}

    def _changed(self, *_):
        if self._building:
            return
        self.race.configure(self.to_config())
        self.save_timer.start(600)

    def _save(self):
        self.win.cfg["race"] = self.to_config()

    def _test(self, name):
        self.race.configure(self.to_config())
        self.race.test(name, 4.0)

    def _status(self, st: dict):
        if not self.race.available:
            text, col = tr("Lecture de LMU impossible sur ce système."), MUTED
        elif st.get("connected"):
            phase = self.PHASES.get(st.get("phase"), "")
            text = f"{tr('LMU connecté')} · {st.get('track') or '—'} · {tr(phase)}"
            col = "#5BE49B"
        elif st.get("opened"):
            text, col = tr("LMU détecté, en attente d'une session (menus, chargement ou pause)."), MUTED
        else:
            text, col = tr("LMU non détecté : lance le jeu, la lecture démarre toute seule."), MUTED
        scene = st.get("scene")
        if scene:
            text += f"  ·  {tr('scène')} : {tr(self.NAMES.get(scene, scene))}"
        self.state_label.setText(text)
        self.state_label.setStyleSheet(f"color: {col}; background: transparent;")


class RcBrowser(QWidget):
    """Barre d'outils et vue web de RaceControl : même composant dans la page SpaceRace et
    dans la fenêtre séparée (adresse modifiable, zoom, plein espace, progression)."""

    def __init__(self, owner, parent=None, window: bool = False):
        super().__init__(parent)
        self.owner = owner
        self.view = None
        self.opening = False
        self.is_window = window
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.btns = {}
        for key, kind, tip, slot in (
                ("back", "back", "Précédent (Alt+←)", self.back),
                ("fwd", "fwd", "Suivant (Alt+→)", self.forward),
                ("reload", "reload", "Recharger (F5)", self.reload),
                ("home", "home", "Accueil RaceControl", self.home)):
            b = IconButton(kind, tr(tip))
            b.clicked.connect(lambda _=False, s=slot: s())
            bar.addWidget(b)
            self.btns[key] = b
        self.url = QLineEdit(owner.HOME)
        self.url.setToolTip(tr("Adresse (Entrée pour y aller, Ctrl+L pour la sélectionner)"))
        self.url.returnPressed.connect(self.go)
        bar.addWidget(self.url, 1)
        for key, kind, tip, slot in (
                ("zout", "minus", "Zoom arrière (Ctrl+−)", self.zoom_out),
                ("zval", None, "Zoom à 100 % (Ctrl+0)", self.zoom_reset),
                ("zin", "plus", "Zoom avant (Ctrl++)", self.zoom_in)):
            if kind is None:                        # le niveau de zoom reste un bouton à texte
                b = QPushButton("100 %")
                b.setObjectName("flatBtn")
                b.setFixedSize(64, 36)
                b.setToolTip(tr(tip))
            else:
                b = IconButton(kind, tr(tip))
            b.clicked.connect(lambda _=False, s=slot: s())
            bar.addWidget(b)
            self.btns[key] = b
        extra = [("ext", "ext", "Ouvrir dans ton navigateur", self.external)]
        if not window:
            extra += [("win", "win", "Fenêtre séparée : même session, grande fenêtre normale",
                       owner.separate),
                      ("focus", "focus", "Plein espace : cache le menu (Échap pour revenir)",
                       owner.toggle_focus)]
        for key, kind, tip, slot in extra:
            b = IconButton(kind, tr(tip))
            b.clicked.connect(lambda _=False, s=slot: s())
            bar.addWidget(b)
            self.btns[key] = b
        lay.addLayout(bar)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet(
            "QProgressBar { min-height: 3px; max-height: 3px; border: none; border-radius: 1px;"
            " background: transparent; }"
            f" QProgressBar::chunk {{ background: {TEAL}; border-radius: 1px; }}")
        self.progress.hide()
        lay.addWidget(self.progress)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet(f"color: {WARN}; background: transparent;")
        self.banner.hide()
        lay.addWidget(self.banner)
        self.holder = QVBoxLayout()
        self.holder.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self.holder, 1)
        if not HAVE_WEB:
            self.banner.setText(tr("Le navigateur intégré n'est pas disponible (module QtWebEngine "
                                   "de PySide6 absent). Le bouton « Ouvrir dans ton navigateur » "
                                   "ouvre le site."))
            self.banner.show()
            for k in ("back", "fwd", "reload", "zout", "zval", "zin", "win", "focus"):
                if k in self.btns:
                    self.btns[k].setEnabled(False)
            self.url.setEnabled(False)
        for seq, slot in (("F5", self.reload), ("Ctrl+R", self.reload), ("Alt+Left", self.back),
                          ("Alt+Right", self.forward), ("Ctrl+L", self.focus_url),
                          ("Ctrl+=", self.zoom_in), ("Ctrl++", self.zoom_in),
                          ("Ctrl+-", self.zoom_out), ("Ctrl+0", self.zoom_reset)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)
        if not window:
            esc = QShortcut(QKeySequence("Esc"), self)
            esc.setContext(Qt.WidgetWithChildrenShortcut)
            esc.activated.connect(lambda: self.owner.toggle_focus(False))
        self._show_zoom()

    # --- vue ---
    def attach(self, url=None):
        """Crée la vue web (à la première ouverture seulement : mémoire et démarrage)."""
        if self.view is not None or self.opening or not HAVE_WEB:
            return
        self.opening = True                # voir TracePage.attach : un seul navigateur, même si la page réapparaît
        try:
            view = self.owner.new_view(self)
        finally:
            self.opening = False
        self.view = view
        view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.holder.addWidget(view, 1)
        view.urlChanged.connect(self._url_changed)
        view.loadStarted.connect(self._load_started)
        view.loadProgress.connect(self.progress.setValue)
        view.loadFinished.connect(self._load_finished)
        view.page().renderProcessTerminated.connect(self._crashed)
        view.setZoomFactor(self.owner.zoom)
        view.setUrl(url if url is not None else QUrl(self.owner.HOME))

    def _url_changed(self, u):
        if not self.url.hasFocus():
            self.url.setText(u.toString())
            self.url.setCursorPosition(0)

    def _load_started(self):
        self.banner.hide()
        self.progress.setValue(0)
        self.progress.show()
        self.btns["reload"].set_kind("stop")
        self.btns["reload"].setToolTip(tr("Arrêter le chargement"))

    def _load_finished(self, ok):
        self.progress.hide()
        self.btns["reload"].set_kind("reload")
        self.btns["reload"].setToolTip(tr("Recharger (F5)"))
        if not ok:
            self.banner.setText(tr("La page n'a pas pu se charger. Vérifie ta connexion, puis "
                                   "clique sur Recharger (ou ouvre-la avec « Ouvrir dans ton "
                                   "navigateur »)."))
            self.banner.show()

    def _crashed(self, *_a):
        LOG.warning("RaceControl : le moteur web s'est arrêté, rechargement")
        self.banner.setText(tr("Le moteur web s'est arrêté : rechargement…"))
        self.banner.show()
        QTimer.singleShot(700, self.reload)

    # --- commandes ---
    def back(self):
        if self.view:
            self.view.back()

    def forward(self):
        if self.view:
            self.view.forward()

    def reload(self):
        if not self.view:
            return
        if self.progress.isVisible():
            self.view.stop()
        else:
            self.view.reload()

    def home(self):
        if self.view:
            self.view.setUrl(QUrl(self.owner.HOME))
        else:
            self.external()

    def go(self):
        text = self.url.text().strip()
        if not text:
            return
        u = QUrl.fromUserInput(text)
        if u.scheme() not in ("http", "https"):
            self.banner.setText(tr("Seules les adresses http et https sont ouvertes ici."))
            self.banner.show()
            return
        if self.view:
            self.view.setUrl(u)
            self.view.setFocus()

    def focus_url(self):
        self.url.setFocus()
        self.url.selectAll()

    def external(self):
        url = self.view.url().toString() if self.view else ""
        QDesktopServices.openUrl(QUrl(url or self.owner.HOME))

    def current_url(self):
        return self.view.url() if self.view else QUrl(self.owner.HOME)

    # --- zoom ---
    def zoom_in(self):
        self.owner.set_zoom(self.owner.zoom + 0.1)

    def zoom_out(self):
        self.owner.set_zoom(self.owner.zoom - 0.1)

    def zoom_reset(self):
        self.owner.set_zoom(1.0)

    def _show_zoom(self):
        self.btns["zval"].setText(f"{round(self.owner.zoom * 100)} %")

    def apply_zoom(self):
        if self.view:
            self.view.setZoomFactor(self.owner.zoom)
        self._show_zoom()


class RaceControlPage(QWidget):
    """RaceControl (racecontrol.gg) dans SpaceRace : navigateur intégré, session conservée.

    Aucun appel automatique : c'est le site, utilisé comme dans un navigateur, avec ta propre
    connexion. La vue prend toute la place (menu masquable avec « plein espace ») et la même
    session s'ouvre aussi dans une fenêtre séparée. Le navigateur n'est créé qu'à la première
    ouverture (mémoire, démarrage)."""
    no_fade = True            # un fondu (effet graphique) abîme l'affichage d'un navigateur intégré
    HOME = "https://racecontrol.gg/"

    def __init__(self, win):
        super().__init__()
        self.setObjectName("rcPage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("#rcPage { background: rgba(8, 8, 12, 0.96); }")
        self.win = win
        self.profile = None
        self.extra = []
        self.browsers = []
        self.focus_on = False
        try:
            self.zoom = max(0.5, min(2.5, float(win.cfg.data.get("rc_zoom", 1.0))))
        except (TypeError, ValueError):
            self.zoom = 1.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 12)
        lay.setSpacing(8)
        self.head = QWidget()
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(12)
        hl.addWidget(mono_label(tr("05 — en ligne"), TEAL, 8.5))
        title = QLabel("RaceControl")
        title.setFont(display_font(16))
        title.setStyleSheet(f"color: {uh('white')}; background: transparent;")
        hl.addWidget(title)
        self.hint = QLabel(tr("Événements, inscriptions, stats et livrées du site officiel. "
                              "Tu te connectes une fois : la session est conservée."))
        self.hint.setStyleSheet(f"color: {MUTED}; background: transparent;")
        self.hint.setWordWrap(True)
        hl.addWidget(self.hint, 1)
        lay.addWidget(self.head)
        self.dl_label = QLabel("")
        self.dl_label.setStyleSheet(f"color: {OK}; background: transparent;")
        self.dl_label.setFont(mono_font(8.5))
        self.dl_label.setWordWrap(True)
        self.dl_label.hide()
        lay.addWidget(self.dl_label)
        self.browser = RcBrowser(self)
        self.browsers.append(self.browser)
        lay.addWidget(self.browser, 1)

    # --- navigateur ---
    def make_profile(self):
        if self.profile is None:
            path = CONFIG_DIR / "webview"
            path.mkdir(parents=True, exist_ok=True)
            self.profile = QWebEngineProfile("luminescent-racecontrol", self)
            self.profile.setPersistentStoragePath(str(path / "data"))
            self.profile.setCachePath(str(path / "cache"))
            self.profile.setPersistentCookiesPolicy(
                QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
            self.profile.downloadRequested.connect(self._download)
        return self.profile

    def new_view(self, parent=None):
        view = QWebEngineView(parent)
        page = _RcPage(self.make_profile(), view)
        page.setBackgroundColor(QColor("#08080C"))
        try:
            page.settings().setAttribute(
                QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)
        except Exception:
            pass
        view.setPage(page)
        view.setMinimumHeight(200)
        view.setStyleSheet("background: #08080C;")
        return view

    def showEvent(self, e):
        super().showEvent(e)
        if HAVE_WEB:
            self.browser.attach()

    def hideEvent(self, e):
        if self.focus_on:
            self.toggle_focus(False)
        super().hideEvent(e)

    def set_zoom(self, z: float):
        self.zoom = max(0.5, min(2.5, round(z, 2)))
        self.win.cfg["rc_zoom"] = self.zoom
        for b in self.browsers:
            b.apply_zoom()

    def toggle_focus(self, on=None):
        """Plein espace : la vue web prend toute la fenêtre (menu et en-tête masqués)."""
        self.focus_on = (not self.focus_on) if on is None else bool(on)
        self.head.setVisible(not self.focus_on)
        self.win.set_sim_chrome(not self.focus_on)

    def separate(self):
        """Même session dans une fenêtre normale et opaque, grande : repli si l'affichage
        intégré pose problème, ou simplement pour plus de place."""
        if not HAVE_WEB:
            return
        w = QWidget()
        w.setObjectName("rcWindow")
        w.setAttribute(Qt.WA_StyledBackground, True)
        w.setStyleSheet("#rcWindow { background: #0C0C12; }")
        w.setWindowTitle("RaceControl")
        w.resize(1360, 900)
        v = QVBoxLayout(w)
        v.setContentsMargins(10, 10, 10, 10)
        br = RcBrowser(self, w, window=True)
        v.addWidget(br, 1)
        self.browsers.append(br)
        br.attach(self.browser.current_url())
        w.setAttribute(Qt.WA_DeleteOnClose)
        w.destroyed.connect(lambda _o=None, b=br: self.browsers.remove(b)
                            if b in self.browsers else None)
        self.extra = [x for x in self.extra if x.isVisible()] + [w]
        w.show()

    # --- téléchargements : les livrées partent directement dans le jeu ---
    def _download(self, item):
        tmp = CONFIG_DIR / "webview" / "downloads"
        tmp.mkdir(parents=True, exist_ok=True)
        name = item.downloadFileName() or "racecontrol.download"
        item.setDownloadDirectory(str(tmp))
        item.setDownloadFileName(name)
        item.isFinishedChanged.connect(lambda it=item, n=name: self._download_done(it, tmp / n))
        item.accept()
        self._say(f"{tr('Téléchargement')} : {name}…")

    def _say(self, text: str, ok: bool = True):
        self.dl_label.setText(text)
        self.dl_label.setStyleSheet(f"color: {OK if ok else WARN}; background: transparent;")
        self.dl_label.setWordWrap(True)
        self.dl_label.show()

    def _download_done(self, item, tmp_file: Path):
        try:
            done = item.state() == type(item).DownloadState.DownloadCompleted
        except Exception:
            done = tmp_file.exists()
        if not done or not tmp_file.exists():
            self._say(f"{tr('Téléchargement interrompu')} : {tmp_file.name}", False)
            return
        ext = tmp_file.suffix.lower()
        if liveries is None or ext not in (".zip", ".tga", ".dds"):
            self._to_downloads(tmp_file, "ce n'est pas une livrée (.zip ou .tga)"
                               if ext not in (".zip", ".tga", ".dds") else "module livrées absent")
            return
        dest = liveries.find_liveries_dir(self.win.cfg.data.get("lmu_dir"))
        if dest is None:
            folder = QFileDialog.getExistingDirectory(
                self, tr("Où est Le Mans Ultimate ? (dossier « Le Mans Ultimate » de Steam)"))
            dest = liveries.find_liveries_dir(folder) if folder else None
            if dest is not None:
                self.win.cfg["lmu_dir"] = str(dest.parent.parent)
        if dest is None:
            self._to_downloads(tmp_file, "dossier du jeu introuvable")
            return
        res = liveries.install(tmp_file, dest)
        if res["ok"]:
            where = f" {tr('dans le sous-dossier')} « {res['subdir']} »" if res["subdir"] else ""
            note = f" ({tr('un fichier de même nom existait : rien n' + chr(39) + 'a été écrasé')})" \
                if res["subdir"] else ""
            self._say(f"{tr('Livrée installée')}{where} : {len(res['files'])} {tr('fichier(s)')}"
                      f"{note}. {tr('Dans le jeu, ouvre le showroom et appuie sur RELOAD.')}")
            LOG.info("RaceControl : livrée installée %s -> %s", tmp_file.name, res["files"])
            try:
                tmp_file.unlink()
            except OSError:
                pass
        else:
            err = res["error"] or "installation impossible"
            self._to_downloads(tmp_file, tr(err.split(" (")[0]) + (" (" + err.split(" (", 1)[1]
                                                                     if " (" in err else ""))

    def _to_downloads(self, tmp_file: Path, why: str):
        import shutil
        folder = Path.home() / "Downloads"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / tmp_file.name
        n = 1
        while target.exists():
            target = folder / f"{tmp_file.stem} ({n}){tmp_file.suffix}"
            n += 1
        try:
            shutil.move(str(tmp_file), str(target))
        except OSError:
            target = tmp_file
        self._say(f"{tr('Pas installé dans le jeu')} ({tr(why)}) : {tr('fichier rangé dans')} {target}",
                  False)
        LOG.info("RaceControl : %s -> %s (%s)", tmp_file.name, target, why)

if HAVE_WEB:
    class _RcPage(QWebEnginePage):
        """Garde la navigation dans la même vue (liens target=_blank, fenêtres de connexion)."""

        def createWindow(self, _type):
            helper = QWebEnginePage(self.profile(), self)
            helper.urlChanged.connect(lambda u, h=helper: self._follow(u, h))
            return helper

        def _follow(self, url, helper):
            if not url.isEmpty() and url.toString() != "about:blank":
                self.setUrl(url)
                helper.deleteLater()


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
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)
        lay.addLayout(page_header(
            tr("02 — écran"), tr("Écran LCD"),
            tr("Prépare une image ou un GIF au format exact de l'écran de la carte graphique, "
               "puis envoie-le sans conflit avec l'éclairage.")))

        if Image is None:
            warn = QLabel("Le module Pillow manque. Relance installer.bat pour l'ajouter.")
            warn.setStyleSheet(f"color: {ERR};")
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
        self.preview.setStyleSheet("background: rgba(8, 6, 14, 0.75); color: #8E89A8;"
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
            miss.setStyleSheet(f"color: {ERR};")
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
            "Luminescent envoie les valeurs une fois par seconde : Orbit doit rester ouvert "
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
        self.stat_color = ColorButton(cfg.get("overlay_color", "#ECEAF5"))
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


def setting_row(title: str, control: QWidget, hint: str = "", stacked: bool = False) -> QWidget:
    """Ligne de Réglages : titre (et explication) d'un côté, commande de l'autre ; « stacked »
    met la commande sous le titre, sur toute la largeur (champs de saisie)."""
    row = QWidget()
    head = QVBoxLayout()
    head.setSpacing(2)
    t = QLabel(tr(title))
    t.setStyleSheet(f"color: {uh('white')}; background: transparent; font-size: 10pt;")
    head.addWidget(t)
    if hint:
        h = QLabel(tr(hint))
        h.setObjectName("hint")
        h.setWordWrap(True)
        head.addWidget(h)
    if stacked:
        lay = QVBoxLayout(row)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.setSpacing(8)
        lay.addLayout(head)
        lay.addWidget(control)
    else:
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(16)
        lay.addLayout(head, 1)
        lay.addWidget(control, 0, Qt.AlignVCenter)
    return row


def setting_rule() -> QFrame:
    """Filet très fin entre deux lignes de Réglages."""
    f = QFrame()
    f.setObjectName("sideSep")
    f.setFixedHeight(1)
    return f


class SettingsDialog(QDialog):
    """Réglages : des rubriques en cartes, un interrupteur par option, des champs sans
    contour. Les noms des commandes (self.auto, self.opacity…) sont ceux d'avant."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Réglages")
        self.setMinimumSize(560, 520)
        self.resize(680, 780)
        self._initial_opacity = int(win.cfg.data.get("glass_opacity", 100))

        def switch(checked: bool) -> ToggleSwitch:
            sw = ToggleSwitch()
            sw.setChecked(bool(checked))
            return sw

        self.path = QLineEdit(win.cfg["openrgb_path"])
        browse = QPushButton(tr("Parcourir…"))
        browse.clicked.connect(self._browse)
        prow = QWidget()
        pl = QHBoxLayout(prow)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(8)
        pl.addWidget(self.path, 1)
        pl.addWidget(browse)
        self.auto = switch(win.cfg["auto_launch"])
        self.conn_pill = StatusPill()       # l'état d'OpenRGB, qui n'est plus dans la barre de titre
        self.conn_pill.setText(win.conn_label.raw or tr("Connexion…"), win.conn_label.state)
        win.conn_label.mirror = self.conn_pill
        self.export_dir = QLineEdit(win.cfg["lcd_export_dir"])
        self.repo = QLineEdit(win.cfg["update_repo"])
        self.repo.setPlaceholderText("ton-pseudo/orbit")
        self.branch = QLineEdit(win.cfg["update_branch"])
        self.glass_box = switch(win.cfg.data.get("glass", True))
        self.opacity = PercentSlider("Transparent", "Opaque",
                                     int(win.cfg.data.get("glass_opacity", 100)))
        self.opacity.slider.setRange(25, 100)
        self.opacity.valueChanged.connect(self._preview_opacity)
        self.cursor_box = switch(win.cfg.data.get("cursor_fx", True))
        self.anim_box = switch(win.cfg.data.get("animations", True))
        self.tabfx_box = switch(win.cfg.data.get("tab_fx", True))
        self.tray_box = switch(win.cfg.data.get("tray", True))
        self.autostart_box = switch(autostart_on())
        self.off_box = switch(win.cfg.data.get("off_on_shutdown", True))
        self.check_start = switch(win.cfg["update_check"])
        self.fps = QSpinBox()
        self.fps.setRange(5, 40)
        self.fps.setSuffix(" images/s")
        self.fps.setValue(win.cfg["fps"])
        self.fps.setFixedWidth(130)
        self.hw_box = switch(win.cfg.data.get("hw_effects", True))
        self.gpu = switch(win.cfg["gpu_in_effects"])
        logbtn = QPushButton(tr("Ouvrir le journal"))
        logbtn.setToolTip(str(LOG_FILE))
        logbtn.clicked.connect(lambda: LOG_FILE.exists() and os.startfile(str(LOG_FILE)))

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(26, 22, 26, 22)
        lay.setSpacing(16)
        lay.addWidget(mono_label(tr("// réglages"), TEAL, 8.5))
        title = QLabel(tr("Réglages"))
        title.setFont(display_font(22))
        title.setStyleSheet(f"color: {uh('white')}; background: transparent;")
        lay.addWidget(title)

        def card(name, rows):
            box, bl = section(name)
            bl.setSpacing(0)
            for i, w in enumerate(rows):
                if i:
                    bl.addWidget(setting_rule())
                bl.addWidget(w)
            lay.addWidget(box)

        card("OpenRGB", [
            setting_row("État de la connexion", self.conn_pill),
            setting_row("OpenRGB.exe", prow, stacked=True),
            setting_row("Lancer OpenRGB en arrière-plan", self.auto,
                        "S'il n'est pas déjà ouvert."),
            setting_row("Dossier des médias LCD", self.export_dir, stacked=True)])
        card("Apparence", [
            setting_row("Effet verre flouté", self.glass_box,
                        "Désactive-le si la fenêtre rame quand tu la déplaces. "
                        "Pris en compte au prochain lancement."),
            setting_row("Opacité du fond", self.opacity, "Identique pour Luminescent et "
                        "SpaceRace. Plus c'est transparent, plus on voit le bureau flouté.",
                        stacked=True),
            setting_row("Halo lumineux qui suit le curseur", self.cursor_box),
            setting_row("Fond animé", self.anim_box,
                        "Étoiles qui scintillent, orbites, lueurs et liseré."),
            setting_row("Transition douce entre les apps", self.tabfx_box,
                        "Un court fondu entre les apps, et un zoom quand tu entres dans une app depuis Orbit.")])
        card("Comportement", [
            setting_row("Fermer dans la zone de notification", self.tray_box,
                        "Au lieu de quitter l'appli."),
            setting_row("Lancer avec Windows", self.autostart_box,
                        "Réduit dans la zone de notification."),
            setting_row("Éteindre les LEDs à l'arrêt du PC", self.off_box,
                        "Aussi à la mise en veille.")])
        card("Performances", [
            setting_row("Fluidité des effets", self.fps),
            setting_row("Modes intégrés du matériel", self.hw_box,
                        "Pour les effets animés, quand le matériel en a : plus fluide, "
                        "sans scintillement."),
            setting_row("Inclure le GPU dans les effets animés", self.gpu,
                        "Le GPU partage son bus interne avec l'écran LCD : Luminescent met "
                        "les effets en pause pendant chaque envoi vers l'écran.")])
        card("Mises à jour", [
            setting_row("Dépôt GitHub", self.repo, stacked=True),
            setting_row("Branche", self.branch, stacked=True),
            setting_row("Chercher une mise à jour au lancement", self.check_start),
            setting_row("Journal", logbtn, "Fichier de suivi, utile en cas de problème.")])
        lay.addStretch(1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(scroll_page(inner), 1)
        foot = QWidget()
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(26, 12, 26, 16)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        save_btn = bb.button(QDialogButtonBox.Save)
        save_btn.setText(tr("Enregistrer"))
        save_btn.setObjectName("primary")
        bb.button(QDialogButtonBox.Cancel).setText(tr("Annuler"))
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        fl.addStretch(1)
        fl.addWidget(bb)
        outer.addWidget(foot)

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
        if self.autostart_box.isChecked() != autostart_on():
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
            "tab_fx": self.tabfx_box.isChecked(),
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

    def done(self, r):
        self.win.conn_label.mirror = None
        super().done(r)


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
<meta name="theme-color" content="#08080C">
<link rel="manifest" href="/manifest.webmanifest?k=__TOKEN__">
<link rel="icon" href="/icon.png">
<link rel="apple-touch-icon" href="/icon.png">
<title>Orbit</title>
<style>
@font-face{font-family:"LSG";src:url(/fonts/SpaceGrotesk-500.ttf);font-weight:500}
@font-face{font-family:"LSG";src:url(/fonts/SpaceGrotesk-600.ttf);font-weight:600}
@font-face{font-family:"LSG";src:url(/fonts/SpaceGrotesk-700.ttf);font-weight:700}
@font-face{font-family:"LJM";src:url(/fonts/JetBrainsMono-400.ttf);font-weight:400}
@font-face{font-family:"LJM";src:url(/fonts/JetBrainsMono-500.ttf);font-weight:500}
@font-face{font-family:"LJM";src:url(/fonts/JetBrainsMono-600.ttf);font-weight:600}
:root{--teal:#C3A0F5;--peri:#A98CF5;--lav:#E79AD3;--text:#ECEAF5;--muted:#8E89A8;--err:#F29AAE;--ok:#5BE49B;
  --line:rgba(255,255,255,.08);--panel:rgba(9,9,14,.82);
  --disp:"LSG","Space Grotesk",system-ui,sans-serif;--mono:"LJM","JetBrains Mono",ui-monospace,Consolas,monospace}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;background:#07070A;color:var(--text);
  font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;min-height:100%}
body{min-height:100vh;overflow-x:hidden}
button{font:inherit;color:inherit}
.bg{position:fixed;inset:0;z-index:0;pointer-events:none;background-color:#09090E;
  background-image:
   radial-gradient(70% 45% at 0% 0%,rgba(195,160,245,.13),transparent 70%),
   radial-gradient(70% 50% at 100% 100%,rgba(231,154,211,.12),transparent 70%),
   linear-gradient(rgba(255,255,255,.028) 1px,transparent 1px),
   linear-gradient(90deg,rgba(255,255,255,.028) 1px,transparent 1px);
  background-size:auto,auto,32px 32px,32px 32px}
.lbl,.mono{font-family:var(--mono);letter-spacing:.14em;text-transform:uppercase}
.lbl{font-size:10px;color:var(--muted)}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
@property --a{syntax:'<angle>';inherits:false;initial-value:0deg}
@keyframes rot{to{--a:360deg}}
.wrap{position:relative;z-index:1;max-width:460px;margin:0 auto;
  padding:calc(env(safe-area-inset-top) + 18px) 16px calc(env(safe-area-inset-bottom) + 28px)}
header{display:flex;align-items:center;gap:10px}
header svg{width:36px;height:24px;flex:none}
h1{font:600 17px/1 var(--disp);letter-spacing:.01em;margin:0}
.ver{color:var(--muted);font:10px var(--mono);letter-spacing:.08em;margin-top:3px;text-transform:uppercase}
.pill{margin-left:auto;display:flex;align-items:center;gap:7px;font:500 10px var(--mono);letter-spacing:.12em;
  text-transform:uppercase;color:#B9B4D0;white-space:nowrap;padding:6px 10px;border:1px solid var(--line);
  border-radius:8px;background:rgba(255,255,255,.02)}
.pill b{width:7px;height:7px;border-radius:50%;background:var(--muted)}
.pill.on b{background:var(--ok);box-shadow:0 0 10px var(--ok);animation:pulse 2.4s infinite}
.pill.off b{background:var(--err)}
.lang{display:flex;padding:2px;border:1px solid rgba(255,255,255,.1);border-radius:8px;background:rgba(0,0,0,.3)}
.lang button{border:0;background:none;padding:4px 7px;border-radius:6px;color:var(--muted);
  font:600 10px var(--mono);letter-spacing:.1em;cursor:pointer}
.lang button.on{background:rgba(195,160,245,.16);color:var(--teal);box-shadow:inset 0 0 0 1px rgba(195,160,245,.45)}
.tabs{display:grid;grid-template-columns:repeat(4,1fr);gap:4px;margin:18px 0 6px;padding:4px;border-radius:10px;
  border:1px solid var(--line);background:rgba(9,9,14,.6)}
.tabs button{border:1px solid transparent;background:none;padding:10px;border-radius:7px;font:600 11px var(--mono);
  letter-spacing:.14em;text-transform:uppercase;color:var(--muted);cursor:pointer;display:flex;align-items:center;
  justify-content:center;gap:8px;transition:.2s}
.tabs button svg{width:15px;height:15px}
.tabs button .n{color:var(--teal)}
.tabs button .hot{font:500 9px var(--mono);letter-spacing:.04em;color:var(--lav);border:1px solid rgba(231,154,211,.35);border-radius:999px;padding:2px 6px}
.tabs button .hot:empty{display:none}
.card:hover,.stat:hover,.lb:hover{border-color:rgba(195,160,245,.28);box-shadow:0 0 28px -14px rgba(195,160,245,.6)}
@media(max-width:420px){.tabs button{padding:10px 3px;letter-spacing:.04em;gap:4px;font-size:10px}.tabs button .hot{padding:1px 4px}}
.rstrip{display:flex;align-items:center;gap:10px;padding:6px 0;font:500 13px var(--mono)}
.rstrip i{width:9px;height:9px;border-radius:50%;background:#6F6A88;flex:none}
.rstrip.ok i{background:#5BE49B;box-shadow:0 0 8px #5BE49B}
.rstrip.connecting i,.rstrip.lost i,.rstrip.busy i{background:#F3C27B}
.rstrip small{margin-left:auto;color:var(--muted);font-size:11px;text-align:right}
.lb{border:1px solid var(--line);border-radius:12px;background:rgba(255,255,255,.02);padding:12px 14px;margin-top:10px}
.lb.off .lt b{color:var(--muted)}
.lh{display:flex;align-items:center;gap:12px;cursor:pointer;min-height:34px}
.lt{flex:1;min-width:0}
.lt b{display:block;font:600 13px var(--mono);color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lt small{color:var(--muted);font:500 10px var(--mono)}
.lnone{color:var(--muted)}
button.sw{padding:0;cursor:pointer;background:rgba(255,255,255,.04)}
.lbody{display:none;margin-top:10px}.lb.open .lbody{display:block}
.lsl{display:flex;align-items:center;gap:12px;margin-top:6px}
.lsl b{font:500 11px var(--mono);color:var(--teal);min-width:38px;text-align:right}
.lb.st-ok .lt small{color:#5BE49B}.lb.st-busy .lt small,.lb.st-lost .lt small,.lb.st-connecting .lt small{color:#F3C27B}
.rmodes{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin:14px 0 4px}
.rmodes button{padding:11px 6px;border-radius:8px;border:1px solid var(--line);background:none;transition:border-color .15s,color .15s,box-shadow .2s;
  color:var(--muted);font:600 11px var(--mono);letter-spacing:.08em;text-transform:uppercase;cursor:pointer}
.rmodes button.on{color:var(--lav);border-color:rgba(231,154,211,.55);box-shadow:inset 0 0 14px rgba(231,154,211,.14)}
.rmodes button:not(.on):active{border-color:var(--line2);color:var(--text)}
.rsec{margin-top:16px;position:relative}
.rsec>span{font:600 10px var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.rsec>b{position:absolute;right:0;top:0;font:500 11px var(--mono);color:var(--teal)}
.rcols{display:flex;flex-wrap:wrap;gap:10px;margin-top:10px}
.rcols button,.rcols label{width:38px;height:38px;border-radius:50%;border:2px solid rgba(255,255,255,.18);padding:0;cursor:pointer;position:relative;overflow:hidden}
.rcols button.on{border-color:#fff;box-shadow:0 0 0 3px rgba(195,160,245,.35)}
.rcols label{background:conic-gradient(red,yellow,lime,cyan,blue,magenta,red)}
.rcols input{position:absolute;inset:0;opacity:0;width:100%;height:100%;cursor:pointer}
.tabs button.on{color:#fff;border-color:transparent;
  background:linear-gradient(#0E1418,#0E1418) padding-box,conic-gradient(from var(--a),var(--teal),var(--peri) 30%,var(--lav) 55%,rgba(195,160,245,.15) 75%,var(--teal)) border-box;
  animation:rot 4s linear infinite;box-shadow:0 0 22px rgba(195,160,245,.14)}
.tabs button.on svg{color:var(--teal)}
.page{display:none}.page.on{display:block;animation:fade .25s ease}
@keyframes fade{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.kick{margin:22px 2px 10px;display:flex;justify-content:space-between;align-items:center}
.kick .lbl{color:var(--teal)}
.power{width:178px;height:178px;border-radius:50%;margin:20px auto 6px;display:grid;place-items:center;
  position:relative;border:0;color:var(--text);cursor:pointer;background:radial-gradient(circle at 50% 35%,#15151C,#0A0A0F 70%);
  box-shadow:0 0 60px rgba(195,160,245,.12),inset 0 0 0 1px rgba(255,255,255,.06);transition:box-shadow .3s,transform .15s}
.power:active{transform:scale(.97)}
.power::before{content:"";position:absolute;inset:0;border-radius:50%;padding:1.5px;
  background:conic-gradient(from var(--a),var(--teal),var(--peri) 30%,var(--lav) 55%,rgba(195,160,245,.1) 78%,var(--teal));
  -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);
  -webkit-mask-composite:xor;mask-composite:exclude;animation:rot 6s linear infinite}
.power::after{content:"";position:absolute;inset:18px;border-radius:50%;border:1px dashed rgba(255,255,255,.07)}
.power svg{width:56px;height:56px;color:#fff;filter:drop-shadow(0 0 12px rgba(195,160,245,.5))}
.power.armed{box-shadow:0 0 80px rgba(243,139,160,.35),inset 0 0 0 1px rgba(243,139,160,.3)}
.power.armed::before{background:conic-gradient(from var(--a),var(--err),var(--lav),var(--err))}
.power.armed svg{color:var(--err);filter:drop-shadow(0 0 12px rgba(243,139,160,.6))}
.plabel{text-align:center;font:500 10px var(--mono);letter-spacing:.16em;text-transform:uppercase;color:var(--muted);min-height:18px;margin-top:6px}
.force{display:flex;justify-content:center;align-items:center;gap:10px;margin:12px 0 22px;font-size:13px;color:#B9B4D0}
.force input{appearance:none;-webkit-appearance:none;margin:0;width:40px;height:22px;border-radius:11px;position:relative;
  border:1px solid rgba(255,255,255,.16);background:rgba(255,255,255,.04);box-shadow:inset 0 2px 5px rgba(0,0,0,.6);transition:.25s}
.force input::after{content:"";position:absolute;top:3px;left:3px;width:14px;height:14px;border-radius:50%;
  background:radial-gradient(circle at 35% 30%,#9C97B5,#4D4866);transition:left .28s cubic-bezier(.3,1.5,.5,1),background .25s}
.force input:checked{border-color:rgba(195,160,245,.65);background:linear-gradient(90deg,rgba(195,160,245,.3),rgba(231,154,211,.22));
  box-shadow:inset 0 0 8px rgba(195,160,245,.25),0 0 14px rgba(195,160,245,.2)}
.force input:checked::after{left:21px;background:radial-gradient(circle at 35% 30%,#fff,#E6D3FF);box-shadow:0 0 10px var(--teal)}
.card{border:1px solid var(--line);border-radius:12px;background:var(--panel);padding:16px}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:10px;padding:0;border:0;background:none}
.stat{padding:14px 16px;border:1px solid var(--line);border-radius:10px;background:var(--panel);transition:border-color .2s,box-shadow .25s}
.stat span{display:block;font:500 10px var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--muted);margin-bottom:6px}
.stat b{font:600 28px var(--disp);letter-spacing:-.03em;font-variant-numeric:tabular-nums}
.stat small{color:var(--muted);font:11px var(--mono);margin-left:3px}
.tap{cursor:pointer}
.cost{margin-top:12px;display:flex;align-items:center;gap:14px;overflow:hidden;
  max-height:0;padding-top:0;padding-bottom:0;opacity:0;border-width:0;
  transition:max-height .35s ease,opacity .3s ease,padding .35s ease,margin .35s ease}
.cost.open{max-height:140px;padding:16px;opacity:1;border-width:1px}
.cost:not(.open){margin-top:0}
.cost .big{font:700 30px var(--disp);letter-spacing:-.02em;color:var(--teal);text-shadow:0 0 18px rgba(195,160,245,.35)}
.cost span{display:block;font:500 10px var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--teal);margin-bottom:4px}
.cost small{display:block;color:var(--muted);font:11px var(--mono);margin-top:4px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
.act{position:relative;overflow:hidden;display:flex;flex-direction:column;align-items:flex-start;gap:12px;text-align:left;
  border:1px solid var(--line);border-radius:10px;padding:14px;cursor:pointer;
  color:var(--text);background:var(--panel);font-size:15px;font-weight:600;
  transition:border-color .2s,background .2s,transform .12s}
.act::after{content:"";position:absolute;top:0;bottom:0;left:-60%;width:40%;background:linear-gradient(100deg,transparent,rgba(255,255,255,.10),transparent);transform:skewX(-18deg);transition:left .5s cubic-bezier(.2,.7,.2,1);pointer-events:none}
.act:active{transform:scale(.97);border-color:rgba(195,160,245,.5);box-shadow:0 0 22px -8px rgba(195,160,245,.55)}
.act:active::after{left:120%}
.ic{width:36px;height:36px;border-radius:8px;display:grid;place-items:center;flex:none;
  border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.02)}
.ic svg{width:18px;height:18px;stroke:var(--teal)}
.act small{display:block;font:500 9.5px var(--mono);letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin-top:4px}
.act.armed{border-color:rgba(243,139,160,.6);background:rgba(243,139,160,.07);box-shadow:0 0 0 3px rgba(243,139,160,.08)}
.act.armed .ic{border-color:rgba(243,139,160,.5)}
.act.armed .ic svg{stroke:var(--err)}
.act.wide{grid-column:1 / -1;flex-direction:row;align-items:center}
.act.wide .grow{flex:1}
.act.locked{border-color:rgba(231,154,211,.45);background:rgba(231,154,211,.06)}
.sw{width:54px;height:28px;border-radius:14px;position:relative;flex:none;border:1px solid rgba(255,255,255,.14);
  background:rgba(255,255,255,.035);box-shadow:inset 0 2px 6px rgba(0,0,0,.6);transition:.25s}
.sw i{position:absolute;top:3px;left:3px;width:20px;height:20px;border-radius:50%;
  background:radial-gradient(circle at 35% 30%,#9C97B5,#4D4866);transition:left .3s cubic-bezier(.3,1.5,.5,1),background .25s,box-shadow .25s}
.sw em{position:absolute;top:8px;right:8px;font:600 8px var(--mono);letter-spacing:.1em;color:#6F6A88;font-style:normal}
.sw.on{border-color:rgba(195,160,245,.65);background:linear-gradient(90deg,rgba(195,160,245,.3),rgba(231,154,211,.22));
  box-shadow:inset 0 0 10px rgba(195,160,245,.25),0 0 18px rgba(195,160,245,.22)}
.sw.on i{left:29px;background:radial-gradient(circle at 35% 30%,#fff,#E6D3FF);box-shadow:0 0 0 3px rgba(195,160,245,.25),0 0 14px var(--teal)}
.sw.on em{right:auto;left:9px;color:#F3E9FF}
.wol{margin-top:12px;font-size:13px;color:var(--muted);line-height:1.55}
.wol b{color:var(--text);font-weight:600}
.wol .mac{color:var(--text);font:12px var(--mono);filter:blur(5px);transition:filter .3s;cursor:pointer;
  padding:1px 4px;border-radius:4px;background:rgba(255,255,255,.05)}
.wol .mac.show{filter:none}
/* --- musique --- */
.mus{position:relative;overflow:hidden;padding:16px;isolation:isolate}
.mus::before{content:"";position:absolute;inset:-40px;background-image:var(--art,none);background-size:cover;
  background-position:center;filter:blur(42px) saturate(1.3);opacity:.22;transition:opacity .6s;z-index:-1}
.mtop{display:flex;align-items:center;gap:14px}
.art{width:80px;height:80px;border-radius:8px;flex:none;background:linear-gradient(135deg,#2A1460,#5B2DD1 55%,#C3A0F5);
  background-size:cover;background-position:center;box-shadow:0 0 0 1px rgba(255,255,255,.1),0 10px 28px rgba(0,0,0,.5)}
.minfo{flex:1;min-width:0}
.msrc{display:flex;align-items:center;gap:6px;font:500 10px var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.msrc i{width:6px;height:6px;border-radius:50%;background:var(--ok);box-shadow:0 0 8px var(--ok);flex:none;animation:pulse 2.4s infinite}
.mtitle{font:600 17px var(--disp);letter-spacing:-.01em;margin:7px 0 3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.martist{font-size:13px;color:#C9C5DD;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mplay{width:56px;height:56px;border-radius:50%;flex:none;cursor:pointer;display:grid;place-items:center;
  border:1px solid rgba(195,160,245,.55);background:rgba(195,160,245,.1);color:var(--teal);
  box-shadow:0 0 22px rgba(195,160,245,.18);transition:transform .12s,background .2s}
.mplay:active{transform:scale(.93);background:rgba(195,160,245,.2)}
.mplay svg{width:22px;height:22px;fill:currentColor}
.mbar{display:flex;align-items:center;gap:6px;margin-top:14px}
.mic{width:40px;height:40px;border:0;border-radius:8px;background:none;cursor:pointer;display:grid;place-items:center;
  color:#D8D6E6;flex:none;transition:background .2s}
.mic:active{background:rgba(255,255,255,.08)}
.mic svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.mic.fill svg{fill:currentColor;stroke:none}
.mic:disabled{opacity:.35}
.mic.find{border:1px solid var(--line);border-radius:8px}
.mic.find:active{border-color:rgba(195,160,245,.45)}
.mic.find svg{stroke:var(--teal)}
.mseek{flex:1;min-width:0}
.mtimes{display:flex;justify-content:space-between;font:10px var(--mono);color:var(--muted);margin-top:2px}
input[type=range]{-webkit-appearance:none;appearance:none;width:100%;height:24px;background:transparent;margin:0;--p:0%;--fill:var(--teal)}
input[type=range]::-webkit-slider-runnable-track{height:2px;
  background:linear-gradient(90deg,var(--fill) 0 var(--p),rgba(255,255,255,.14) var(--p))}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:4px;height:16px;border-radius:2px;background:#fff;margin-top:-7px;
  box-shadow:0 0 12px var(--fill)}
input[type=range]::-moz-range-track{height:2px;background:rgba(255,255,255,.14)}
input[type=range]::-moz-range-progress{height:2px;background:var(--fill)}
input[type=range]::-moz-range-thumb{width:4px;height:16px;border:0;border-radius:2px;background:#fff}
input[type=range]:disabled{opacity:.4}
.mnote{font-size:12px;color:var(--muted);margin-top:8px;display:none;line-height:1.45}
/* --- Voicemeeter --- */
.vm{margin-top:12px}
.vhead{display:flex;align-items:center;gap:12px}
.vhead .tt{flex:1;min-width:0}
.vhead b{display:block;font:600 15px var(--disp)}
.vhead small{display:block;font:10px var(--mono);letter-spacing:.1em;text-transform:uppercase;color:var(--muted);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:3px}
.vk{font:600 10px var(--mono);letter-spacing:.12em;color:var(--teal);border:1px solid rgba(195,160,245,.35);border-radius:6px;padding:3px 7px}
.vdb{text-align:center;margin:18px 0 8px;font:11px var(--mono);letter-spacing:.12em;color:var(--muted)}
.vdb b{font:600 40px var(--disp);color:#fff;letter-spacing:-.03em;font-variant-numeric:tabular-nums;margin-right:4px}
.vrow{display:flex;align-items:center;gap:12px}
.vbtn{width:46px;height:46px;border-radius:8px;border:1px solid var(--line);background:none;
  font:500 22px var(--disp);line-height:1;cursor:pointer;flex:none;transition:transform .12s,border-color .2s}
.vbtn:active{transform:scale(.94);border-color:var(--teal);color:var(--teal)}
input.vgain{flex:1;--fill:var(--teal)}
input.vgain::-webkit-slider-runnable-track{background:
  linear-gradient(90deg,var(--fill) 0 var(--p),rgba(255,255,255,.14) var(--p)),
  repeating-linear-gradient(90deg,rgba(255,255,255,.25) 0 1px,transparent 1px 8.333%)}
.vticks{position:relative;height:14px;font:9.5px var(--mono);color:#6F6A88;margin:2px 60px 0}
.vticks span{position:absolute;transform:translateX(-50%)}
.vmute{width:100%;margin-top:14px;padding:12px 14px;border-radius:10px;border:1px solid var(--line);background:rgba(255,255,255,.02);
  font-size:14px;font-weight:600;cursor:pointer;display:flex;align-items:center;gap:12px;text-align:left}
.vmute .grow{flex:1}
.vmute svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;flex:none}
.vmute.on{border-color:rgba(243,139,160,.5);background:rgba(243,139,160,.06);color:var(--err)}
.vm.off .vrow,.vm.off .vticks,.vm.off .vmute,.vm.off .vdb{opacity:.35;pointer-events:none}
/* --- recherche YouTube Music --- */
.scrim{position:fixed;inset:0;z-index:6;background:rgba(5,4,10,.6);opacity:0;pointer-events:none;transition:opacity .25s}
.scrim.on{opacity:1;pointer-events:auto}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:7;max-width:520px;margin:0 auto;max-height:84vh;overflow:auto;
  padding:10px 16px calc(env(safe-area-inset-bottom) + 20px);border-radius:16px 16px 0 0;
  background:#0C0C12;border:1px solid rgba(195,160,245,.22);border-bottom:0;
  box-shadow:0 -20px 60px rgba(0,0,0,.6);transform:translateY(105%);transition:transform .32s cubic-bezier(.2,.9,.3,1)}
.sheet.on{transform:none}
.shandle{width:40px;height:4px;border-radius:2px;background:rgba(255,255,255,.2);margin:0 auto 12px}
.sbar{display:flex;align-items:center;gap:10px;padding:0 6px 0 14px;height:48px;border-radius:10px;
  border:1px solid rgba(195,160,245,.45);background:rgba(0,0,0,.35);box-shadow:0 0 0 3px rgba(195,160,245,.08)}
.sbar svg{width:18px;height:18px;flex:none;fill:none;stroke:var(--teal);stroke-width:2;stroke-linecap:round}
.sbar input{flex:1;min-width:0;border:0;outline:0;background:none;color:var(--text);font-size:16px}
.sbar input::-webkit-search-cancel-button{display:none}
.sx{width:36px;height:36px;border:1px solid var(--line);border-radius:8px;background:none;color:var(--muted);cursor:pointer}
.sx:active{border-color:rgba(195,160,245,.45);color:var(--text)}
.slabel{font:500 10px var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--muted);margin:16px 2px 8px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{border:1px solid var(--line);background:transparent;border-radius:999px;padding:8px 13px;
  font:500 11px var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--muted);cursor:pointer;transition:border-color .2s,background .2s,transform .12s;display:inline-flex;align-items:center;gap:8px}
.chip::before{content:"";width:5px;height:5px;border-radius:50%;border:1px solid #6F6A88}
.chip:active{transform:translateY(-2px);border-color:var(--line2);color:var(--text)}
.chip.busy{color:#fff;border-color:transparent;
  background:linear-gradient(#0E1418,#0E1418) padding-box,conic-gradient(from var(--a),var(--teal),var(--peri) 30%,var(--lav) 55%,rgba(195,160,245,.15) 75%,var(--teal)) border-box;
  animation:rot 1.6s linear infinite}
.chip.busy::before{border-color:var(--teal);background:var(--teal);box-shadow:0 0 8px var(--teal)}
.chip.recent{color:var(--muted);border-style:dashed}
.results{display:flex;flex-direction:column;gap:2px}
.res{display:flex;align-items:center;gap:12px;padding:8px;border-radius:8px;border:0;background:none;text-align:left;cursor:pointer;width:100%}
.res:active{background:rgba(195,160,245,.06)}
.res .th{width:48px;height:48px;border-radius:6px;flex:none;background:#15151C center/cover;position:relative;box-shadow:0 0 0 1px rgba(255,255,255,.08)}
.res .th.pl::after{content:"♫";position:absolute;right:-4px;bottom:-4px;width:18px;height:18px;border-radius:5px;
  display:grid;place-items:center;font-size:11px;color:#160B22;background:var(--teal);box-shadow:0 0 0 2px #0C0C12}
.res .tx{flex:1;min-width:0}
.res b{display:block;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.res small{display:block;font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.res .kd{font:600 9px var(--mono);letter-spacing:.12em;color:var(--teal);flex:none}
.sempty{color:var(--muted);font-size:13px;padding:10px 4px}
.toast{position:fixed;left:50%;bottom:calc(env(safe-area-inset-bottom) + 22px);transform:translateX(-50%) translateY(20px);
  opacity:0;transition:.25s;background:#0E0E15;border:1px solid rgba(195,160,245,.35);
  padding:10px 14px;border-radius:8px;font:500 11px var(--mono);letter-spacing:.06em;z-index:9;max-width:90vw}
.toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
.veil{position:fixed;inset:0;z-index:4;display:none;place-items:center;text-align:center;
  background:rgba(7,7,10,.9);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);padding:30px}
.veil.show{display:grid}
.veil h2{margin:0 0 8px;font:600 22px var(--disp)}
.veil p{color:var(--muted);margin:0;line-height:1.5}
.spin{width:40px;height:40px;margin:0 auto 18px;border-radius:50%;border:2px solid rgba(255,255,255,.08);
  border-top-color:var(--teal);animation:spin 1s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
/* --- écran et contrôle --- */
.scr{padding:0;overflow:hidden;position:relative}
.view{position:relative;background:#000;height:min(70vh,560px);min-height:260px;overflow:hidden;touch-action:none;
  user-select:none;-webkit-user-select:none}
.view img{position:absolute;left:0;top:0;display:block;max-width:none;transform-origin:0 0;will-change:transform;
  -webkit-user-drag:none;pointer-events:none}
.view .cur{position:absolute;left:0;top:0;width:16px;height:16px;margin:-8px 0 0 -8px;border-radius:50%;pointer-events:none;
  border:2px solid #fff;box-shadow:0 0 0 2px rgba(0,0,0,.6),0 0 12px var(--teal);display:none;will-change:transform}
.view .off{position:absolute;inset:0;z-index:3;display:none;place-items:center;text-align:center;padding:20px;color:var(--muted);
  font-size:13px;line-height:1.5;background:rgba(9,9,14,.92)}
.view.blocked .off{display:grid}
.view.fs{position:fixed;inset:0;z-index:8;height:auto !important;max-height:none;min-height:0;border-radius:0}
.zbar{position:absolute;z-index:2;top:10px;right:10px;display:flex;gap:6px}
.view.pad::after{content:"";position:absolute;inset:0;pointer-events:none;border:2px solid rgba(195,160,245,.55);border-radius:0;z-index:2}
.view.fs .vhint{right:230px}
.view.fs .zbar{top:calc(env(safe-area-inset-top) + 10px);right:calc(env(safe-area-inset-right) + 12px)}
.zbar button{min-width:46px;height:46px;padding:0 10px;border-radius:12px;border:1px solid rgba(195,160,245,.42);
  background:rgba(9,9,14,.74);color:var(--teal);font:600 15px var(--mono);cursor:pointer;
  backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px)}
.zbar #z_l{min-width:64px;font-size:12px;letter-spacing:.08em;color:#E9E6F5}
.zbar{gap:8px}
.zbar button:active{background:rgba(195,160,245,.18)}
.vhint{position:absolute;z-index:2;left:10px;right:10px;bottom:10px;padding:8px 10px;border-radius:9px;
  background:rgba(9,9,14,.78);color:#C9C5DD;font:500 10px var(--mono);letter-spacing:.06em;line-height:1.6;
  text-align:center;pointer-events:none;transition:opacity .5s}
.vhint.gone{opacity:0}
.tapfx{position:absolute;z-index:1;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;
  border:2px solid var(--teal);pointer-events:none;animation:tapfx .45s ease-out forwards}
@keyframes tapfx{from{transform:scale(.35);opacity:1}to{transform:scale(1.35);opacity:0}}
.fsbar{position:fixed;z-index:9;right:12px;bottom:calc(env(safe-area-inset-bottom) + 12px);display:none;gap:8px}
.fsbar.on{display:flex}
.fsbar button.on{background:rgba(195,160,245,.2);border-color:var(--teal)}
.fsbar button{width:50px;height:50px;border-radius:10px;border:1px solid rgba(195,160,245,.45);background:rgba(9,9,14,.75);
  color:var(--teal);font:600 15px var(--mono);cursor:pointer;backdrop-filter:blur(6px)}
.pad{height:170px;border-radius:12px;border:1px dashed rgba(195,160,245,.28);touch-action:none;position:relative;
  background:radial-gradient(60% 70% at 50% 50%,rgba(195,160,245,.06),transparent 70%),
   linear-gradient(rgba(255,255,255,.025) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.025) 1px,transparent 1px);
  background-size:auto,16px 16px,16px 16px;display:grid;place-items:center;user-select:none;-webkit-user-select:none}
.pad span{font:500 10px var(--mono);letter-spacing:.14em;text-transform:uppercase;color:#5E5A75;pointer-events:none;text-align:center;line-height:1.8}
.pad.active{border-color:rgba(195,160,245,.7);box-shadow:0 0 0 3px rgba(195,160,245,.08),inset 0 0 30px rgba(195,160,245,.08)}
.keys{display:grid;grid-template-columns:1.5fr 1fr 1fr 54px;gap:8px;margin-top:10px}
.keys button{min-height:50px}
.keys button,.kbar button{border:1px solid var(--line);background:var(--panel);border-radius:10px;padding:12px 6px;color:#C9C5DD;
  font:600 10px var(--mono);letter-spacing:.12em;text-transform:uppercase;cursor:pointer;transition:border-color .2s,background .2s}
.keys button:active,.kbar button:active{border-color:var(--teal);background:rgba(195,160,245,.1);color:#fff}
.keys button.on,.kbar button.on{border-color:rgba(195,160,245,.7);background:rgba(195,160,245,.12);color:var(--teal)}
.kbar{display:none;flex-wrap:wrap;gap:6px;margin-top:10px}
.kbar.on{display:flex}
.kbar button{padding:10px 11px;flex:1 0 auto;min-width:46px}
#kb{position:fixed;left:-1000px;top:0;width:10px;height:10px;opacity:0;font-size:16px}
</style>
</head>
<body>
<div class="bg"></div>
<div class="wrap">
  <header>
    <svg viewBox="10 48 236 160"><defs><linearGradient id="o" x1="60" y1="40" x2="196" y2="216" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#FFFFFF"/><stop offset=".45" stop-color="#CDBBFF"/><stop offset="1" stop-color="#8E6BF2"/></linearGradient><linearGradient id="r" x1="20" y1="170" x2="236" y2="86" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="#7C9BFF"/><stop offset=".55" stop-color="#E9DEFF"/><stop offset="1" stop-color="#FFFFFF"/></linearGradient></defs><mask id="m" maskUnits="userSpaceOnUse" x="0" y="0" width="256" height="256"><rect width="256" height="256" fill="#fff"/><path d="M228.93 86.87A110 25 -24 0 1 29.90 175.48" fill="none" stroke="#000" stroke-width="22.5"/></mask><path d="M27.51 172.74A110 25 -24 0 1 228.49 83.26" fill="none" stroke="url(#r)" stroke-width="6.8" opacity=".42"/><path d="M117.64 62.00L161.64 62.00L189.64 96.00L178.36 160.00L138.36 194.00L94.36 194.00L66.36 160.00L77.64 96.00Z" fill="none" stroke="url(#o)" stroke-width="23" stroke-linejoin="miter" mask="url(#m)" /><path d="M223.05 79.06A110 25 -24 1 1 27.51 172.74" fill="none" stroke="url(#r)" stroke-width="8.5" stroke-linecap="round"/><circle cx="223.05" cy="79.06" r="12" fill="#FFFFFF"/></svg>
    <div style="min-width:0"><h1>orbit</h1><div class="ver" id="host">__HOST__</div></div>
    <div class="pill" id="pill"><b></b><span id="pilltxt"></span></div>
    <div class="lang"><button id="l_fr">FR</button><button id="l_en">EN</button></div>
  </header>

  <nav class="tabs">
    <button id="t_pc" data-tab="pc"><span class="n">01</span><span data-i="tab_pc"></span></button>
    <button id="t_rig" data-tab="rig"><span class="n">02</span><span data-i="tab_rig"></span><span class="hot" id="b_rig"></span></button>
    <button id="t_son" data-tab="son"><span class="n">03</span><span data-i="tab_son"></span></button>
    <button id="t_scr" data-tab="scr"><span class="n">04</span><span data-i="tab_scr"></span></button>
  </nav>

  <section class="page" id="p_pc">
  <div class="kick"><span class="lbl">01 — <span data-i="k_power"></span></span></div>
  <button class="power" id="power" aria-label="Power">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 3v8"/><path d="M6.3 6.6a8 8 0 1 0 11.4 0"/></svg>
  </button>
  <div class="plabel" id="plabel"></div>
  <label class="force"><input type="checkbox" id="force" checked> <span data-i="force"></span></label>

  <div class="card stats">
    <div class="stat"><span>GPU</span><b id="s_temp">—</b><small>°C</small></div>
    <div class="stat tap" id="tgp"><span>TGP</span><b id="s_power">—</b><small>W</small></div>
    <div class="stat"><span data-i="st_up"></span><b id="s_up" style="font-size:18px">—</b></div>
    <div class="stat"><span data-i="st_leds"></span><b id="s_leds" style="font-size:18px">—</b></div>
  </div>

  <div class="card cost" id="cost">
    <div style="flex:1"><span id="c_title"></span>
      <div class="big" id="c_cost">—</div>
      <small id="c_detail">—</small></div>
  </div>

  <div class="kick"><span class="lbl">02 — <span data-i="k_actions"></span></span></div>
  <div class="grid" style="margin-top:0">
    <button class="act" data-a="restart" data-confirm="1"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/></svg></span><span><span data-i="a_restart"></span><small data-i="dbl"></small></span></button>
    <button class="act" data-a="bios" data-confirm="1"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/></svg></span><span><span data-i="a_bios"></span><small data-i="dbl"></small></span></button>
    <button class="act" data-a="sleep" data-confirm="1"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"/></svg></span><span><span data-i="a_sleep"></span><small data-i="dbl"></small></span></button>
    <button class="act" data-a="lock" id="lockbtn"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg></span><span id="locklbl"></span></button>
  </div>

  <div class="wol card" id="wol"></div>
  </section>

  <section class="page" id="p_rig">
    <div class="kick"><span class="lbl">01 — <span data-i="k_all"></span></span></div>
    <div id="l_all"></div>
    <div class="kick"><span class="lbl">02 — <span data-i="k_pcleds"></span></span></div>
    <div id="l_pc"></div>
    <div class="kick"><span class="lbl">03 — <span data-i="k_rig"></span></span><span class="lbl" id="r_count"></span></div>
    <div id="l_rig"></div>
  </section>

  <section class="page" id="p_son">
    <div class="kick"><span class="lbl">01 — <span data-i="k_music"></span></span><span class="lbl" id="k_app"></span></div>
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
        <button class="mic find" id="m_find" aria-label="Search"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg></button>
      </div>
      <div class="mnote" id="m_note"></div>
    </div>

    <div class="kick"><span class="lbl">02 — <span data-i="k_speakers"></span></span></div>
    <div class="card vm off" id="vm" style="margin-top:0">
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

  <section class="page" id="p_scr">
    <div class="card scr"><div class="view" id="view"><img id="shot" alt=""><i class="cur" id="cur"></i>
      <div class="zbar"><button id="z_out" aria-label="Zoom -">−</button><button id="z_l"></button><button id="z_in" aria-label="Zoom +">+</button></div>
      <div class="vhint" id="vhint"></div>
      <div class="off" id="scr_off"></div></div></div>
    <span id="k_fps" hidden></span>
    <div class="keys" id="keys">
      <button id="m_btn"></button>
      <button data-btn="right" data-i="click_r"></button>
      <button id="kb_btn" data-i="kbd"></button>
      <button id="fs_btn" aria-label="Fullscreen">⛶</button>
    </div>
    <div class="kbar" id="kbar">
      <button data-mod="ctrl">ctrl</button><button data-mod="alt">alt</button><button data-mod="win">win</button>
      <button data-key="esc">esc</button><button data-key="tab">tab</button><button data-key="backspace">⌫</button>
      <button data-key="enter">⏎</button><button data-key="left">←</button><button data-key="up">↑</button>
      <button data-key="down">↓</button><button data-key="right">→</button><button data-key="delete">del</button>
    </div>
  </section>
</div>
<div class="fsbar" id="fsbar"><button id="fs_pad" aria-label="Touchpad"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="6" y="3" width="12" height="18" rx="6"/><path d="M12 7v4"/></svg></button><button id="fs_kb">⌨</button><button id="fs_r">R</button><button id="fs_x">✕</button></div>
<input id="kb" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" enterkeyhint="send">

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
 fr: {
  k_all: "ensemble", k_pcleds: "PC", l_all: "Tout allumer / régler", l_all_s: "PC + rig", l_pcall: "Tout le PC", l_comp: "composants",
  l_riggrp: "Tout le rig", l_strips: "rubans", l_nopc: "Aucun composant RGB détecté (OpenRGB).",
  tab_rig: "LEDs", k_rig: "rig", r_on: "Rubans allumés", r_color: "couleur", r_bright: "luminosité", r_speed: "vitesse",
  r_fx: "effet", r_none: "Aucun ruban configuré.", r_retry: "Reconnecter les rubans", r_retrying: "Reconnexion…",
  rs_idle: "en attente", rs_connecting: "connexion…", rs_ok: "connecté", rs_busy: "occupé (ferme Lotus Lantern)",
  rs_lost: "hors de portée", rs_disabled: "désactivé", rm_static: "Fixe", rm_breathe: "Respiration",
  rm_rainbow: "Arc-en-ciel", rm_builtin: "Effets ruban",
  tab_pc: "PC", tab_son: "Son", tab_scr: "Écran", k_screen: "écran", k_pad: "pavé tactile", z_fit: "tout",
  v_hint: "mode toucher : toucher = clic · glisser = se déplacer<br>pincer = zoom · appui long = clic droit",
  pad_hint: "mode souris : 1 doigt = souris · toucher = clic<br>2 doigts = défiler · appui long = glisser",
  m_touch: "☝ toucher", m_pad: "◎ souris",
  click_l: "clic", click_r: "clic droit", kbd: "clavier",
  scr_off: "Écran et contrôle à distance désactivés. Active-les dans Orbit, onglet Téléphone.",
  k_power: "alimentation", k_actions: "actions",
  k_music: "musique", k_speakers: "enceintes", connecting: "connexion…", online: "en ligne", offline: "hors ligne",
  badcode: "code refusé", p_off: "Éteindre le PC", p_again: "Appuie encore pour éteindre",
  force: "Forcer la fermeture des applis", st_up: "Allumé depuis", st_leds: "Éclairage",
  tgp_show: "touche pour le coût", tgp_hide: "touche pour masquer", on: "allumé", off: "éteint",
  no_rgb: "OpenRGB absent", cost_boot: "Coût du GPU depuis l'allumage",
  cost_launch: "Coût du GPU depuis le lancement d'Orbit", avg: "moyenne",
  a_restart: "Redémarrer", a_bios: "Vers le BIOS", a_sleep: "Veille", dbl: "double appui",
  lock: "Verrouiller", lock_s: "écran de connexion", locked: "Verrouillé", locked_s: "déverrouille sur le PC",
  leds_on: "LEDs allumées", leds_on_s: "touche pour éteindre", leds_off: "LEDs éteintes", leds_off_s: "touche pour rallumer",
  wol: "Pour <b>rallumer</b> le PC ou le <b>sortir de veille</b> : ton raccourci Wake-on-LAN, avec l'adresse <code>MAC</code>.",
  mac_na: "voir Orbit",
  shut_t: "Extinction…", shut_p: "Les LEDs s'éteignent, puis le PC s'arrête.",
  off_t: "PC éteint", off_p: "Pour le rallumer, utilise ton raccourci Wake-on-LAN.",
  zz_t: "PC en veille", zz_p: "Pour le réveiller, utilise ton raccourci Wake-on-LAN.",
  inbios_t: "Dans le BIOS", inbios_p: "Le PC est dans le BIOS : la télécommande reviendra au prochain démarrage de Windows.",
  restart_t: "Redémarrage…", restart_p: "Le PC revient dans un instant.",
  bios_t: "Vers le BIOS…", bios_p: "Le PC redémarre directement dans le BIOS.",
  sleep_t: "Mise en veille…", sleep_p: "Les LEDs s'éteignent, puis le PC se met en veille.",
  unreachable: "PC injoignable", refused: "Refusé",
  bios_needed: "Active d'abord « Redémarrage vers le BIOS » dans Orbit, onglet Téléphone.",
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
 en: {
  k_all: "all", k_pcleds: "PC", l_all: "Everything", l_all_s: "PC + rig", l_pcall: "Whole PC", l_comp: "components",
  l_riggrp: "Whole rig", l_strips: "strips", l_nopc: "No RGB component detected (OpenRGB).",
  tab_rig: "LEDs", k_rig: "rig", r_on: "Strips on", r_color: "colour", r_bright: "brightness", r_speed: "speed",
  r_fx: "effect", r_none: "No strip set up.", r_retry: "Reconnect strips", r_retrying: "Reconnecting…",
  rs_idle: "waiting", rs_connecting: "connecting…", rs_ok: "connected", rs_busy: "busy (close Lotus Lantern)",
  rs_lost: "out of range", rs_disabled: "disabled", rm_static: "Solid", rm_breathe: "Breathe",
  rm_rainbow: "Rainbow", rm_builtin: "Strip effects",
  tab_pc: "PC", tab_son: "Sound", tab_scr: "Screen", k_screen: "screen", k_pad: "touchpad", z_fit: "fit",
  v_hint: "touch mode: tap = click · drag = move around<br>pinch = zoom · long press = right click",
  pad_hint: "mouse mode: 1 finger = mouse · tap = click<br>2 fingers = scroll · long press = drag",
  m_touch: "☝ touch", m_pad: "◎ mouse",
  click_l: "click", click_r: "right click", kbd: "keyboard",
  scr_off: "Screen and remote control are off. Turn them on in Orbit, Phone tab.",
  k_power: "power", k_actions: "actions",
  k_music: "music", k_speakers: "speakers", connecting: "connecting…", online: "online", offline: "offline",
  badcode: "code rejected", p_off: "Shut down the PC", p_again: "Tap again to shut down",
  force: "Force-close apps", st_up: "Up for", st_leds: "Lighting",
  tgp_show: "tap for cost", tgp_hide: "tap to hide", on: "on", off: "off",
  no_rgb: "OpenRGB missing", cost_boot: "GPU cost since boot",
  cost_launch: "GPU cost since Orbit started", avg: "average",
  a_restart: "Restart", a_bios: "To BIOS", a_sleep: "Sleep", dbl: "double tap",
  lock: "Lock", lock_s: "sign-in screen", locked: "Locked", locked_s: "unlock on the PC",
  leds_on: "LEDs on", leds_on_s: "tap to turn off", leds_off: "LEDs off", leds_off_s: "tap to turn on",
  wol: "To <b>turn the PC on</b> or <b>wake it</b>: your Wake-on-LAN shortcut, with the address <code>MAC</code>.",
  mac_na: "see Orbit",
  shut_t: "Shutting down…", shut_p: "The LEDs go off, then the PC shuts down.",
  off_t: "PC is off", off_p: "Use your Wake-on-LAN shortcut to turn it back on.",
  zz_t: "PC is asleep", zz_p: "Use your Wake-on-LAN shortcut to wake it.",
  inbios_t: "In the BIOS", inbios_p: "The PC is in the BIOS: the remote comes back when Windows starts.",
  restart_t: "Restarting…", restart_p: "The PC will be back in a moment.",
  bios_t: "Going to the BIOS…", bios_p: "The PC restarts straight into the BIOS.",
  sleep_t: "Going to sleep…", sleep_p: "The LEDs go off, then the PC goes to sleep.",
  unreachable: "PC unreachable", refused: "Refused",
  bios_needed: "First turn on “Restart to BIOS” in Orbit, Phone tab.",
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
  $("wol").innerHTML = t("wol").replace("MAC", "<span id='mac' class='mac' title='tap'></span>");
  $("mac").textContent = mac || t("mac_na");
  $("v_name").textContent = t("v_name");
  if (typeof setMode === "function") setMode(padOn, true); if (typeof layout === "function") layout(); $("scr_off").textContent = t("scr_off");
  renderStatus(); renderMedia(); renderVm();
  if ($("sheet").classList.contains("on")) renderChips();
}
function setLang(l) { lang = l; store.set("lum_lang", l); applyLang(); }
$("l_fr").onclick = () => setLang("fr"); $("l_en").onclick = () => setLang("en");

function setTab(name) {
  tab = name; store.set("lum_tab", name);
  for (const n of ["pc", "rig", "son", "scr"]) {
    $("t_" + n).classList.toggle("on", name === n); $("p_" + n).classList.toggle("on", name === n);
  }
  if (name === "son") { media(); audio(); }
  if (name === "rig") ledsLoad();
  if (name === "scr") { window.scrollTo(0, 0); fitView(); setMode(padOn, true); showHint(); shotLoop(); orient(); }
}
$("t_rig").onclick = () => setTab("rig");
$("t_pc").onclick = () => setTab("pc"); $("t_son").onclick = () => setTab("son"); $("t_scr").onclick = () => setTab("scr");

function renderStatus() {
  const s = last; if (!s) return;
  $("s_temp").textContent = s.gpu_temp ?? "—";
  $("s_power").textContent = s.gpu_power ?? "—";
  $("s_up").textContent = fmtUp(s.uptime);
  $("lockbtn").classList.toggle("locked", locked);
  $("locklbl").innerHTML = locked ? t("locked") + "<small>" + t("locked_s") + "</small>"
                                  : t("lock") + "<small>" + t("lock_s") + "</small>";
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
    if (last.rig) $("b_rig").textContent = last.rig[1] ? last.rig[0] + "/" + last.rig[1] : "";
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
  if (a === "lights_toggle") {
    a = ledsOn ? "lights_off" : "lights_on";
    ledsOn = !ledsOn; if (last) { last.leds_on = ledsOn; renderStatus(); }
  }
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

$("tgp").onclick = () => { $("cost").classList.toggle("open"); };
document.addEventListener("click", e => { if (e.target && e.target.id === "mac") e.target.classList.toggle("show"); });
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
  $("k_app").textContent = has && s.playing ? "● live" : "";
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
let V = null, vSending = 0, vTimer = null, vDrag = false, vHold = 0;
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
  vm.innerHTML = "<svg viewBox='0 0 24 24'>" + (ok && s.mute ? ICON_MUTED : ICON_VOL) + "</svg><span class='grow'>" +
    t(ok && s.mute ? "v_unmute" : "v_mute") + "</span><span class='sw" + (ok && !s.mute ? " on" : "") + "'><em>" +
    (ok && !s.mute ? "ON" : "OFF") + "</em><i></i></span>";
}
async function audio() {
  try { const r = await api("/api/audio"); if (!r.ok || Date.now() < vHold) return; V = await r.json(); renderVm(); } catch (e) {}
}
async function vcmd(cmd, value) {
  vSending++;
  try {
    const r = await api("/api/audio", {cmd, value}); const s = await r.json();
    if (!r.ok) toast(s.error || t("refused"));
    if (s.audio && Date.now() > vHold) { V = s.audio; if (!vDrag) renderVm(); }
  } catch (e) { toast(t("unreachable")); }
  vSending--;
}
$("v_gain").oninput = e => { vDrag = true; paintGain(+e.target.value);
  clearTimeout(vTimer); vTimer = setTimeout(() => vcmd("gain", +e.target.value), 120); };
$("v_gain").onchange = e => { clearTimeout(vTimer); vDrag = false; vcmd("gain", +e.target.value); };
$("v_minus").onclick = () => { if (V && V.gain != null) paintGain(V.gain = Math.max(-60, V.gain - 2)); vcmd("step", -2); };
$("v_plus").onclick = () => { if (V && V.gain != null) paintGain(V.gain = Math.min(12, V.gain + 2)); vcmd("step", 2); };
$("v_mute").onclick = () => { if (V && V.available) { V.mute = !V.mute; renderVm(); } vHold = Date.now() + 1500; vcmd("mute"); };

/* ---------------- LEDs : ensemble, PC, rig ---------------- */
let LD = null, lHold = 0, lDrag = false;
const lTimers = {}, lOpen = new Set(["all", "pc", "rig"]);
const R_MODES = ["static", "breathe", "rainbow", "builtin"];
const R_COLORS = [[255,255,255],[255,40,40],[255,120,0],[255,210,0],[40,220,80],[0,220,220],[40,90,255],[91,45,209],[220,40,200]];
const hex = c => "#" + c.map(v => v.toString(16).padStart(2, "0")).join("");
const rgbOf = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
function lBlock(key, name, sub, st, extra) {
  const cur = hex(st.color);
  return "<div class='lb" + (lOpen.has(key) ? " open" : "") + (st.on ? "" : " off") + "' data-k='" + key + "'>" +
    "<div class='lh'><div class='lt'><b>" + name + "</b><small>" + (sub || "") + "</small></div>" +
    "<button class='sw lsw" + (st.on ? " on" : "") + "' data-pw='" + key + "' aria-label='power'><em>" + (st.on ? "ON" : "OFF") + "</em><i></i></button></div>" +
    "<div class='lbody'><div class='rcols'>" + R_COLORS.map(c => "<button data-c='" + c.join(",") + "' style='background:" + hex(c) + "' class='" +
      (hex(c) === cur ? "on" : "") + "'></button>").join("") +
    "<label><input type='color' data-pk='" + key + "' value='" + cur + "'></label></div>" +
    "<div class='lsl'><input type='range' min='0' max='100' value='" + st.brightness + "' data-br='" + key + "'><b>" + st.brightness + "%</b></div>" +
    (extra || "") + "</div></div>";
}
function lAvg(list) {   // état de groupe quand un module ne le donne pas
  return list.length ? list[0] : {on: false, color: [255, 255, 255], brightness: 100};
}
function renderLeds() {
  const s = LD; if (!s) return;
  $("l_all").innerHTML = lBlock("all", t("l_all"), t("l_all_s"), s.all);
  const pcs = s.pc.devices;
  $("l_pc").innerHTML = (pcs.length ? lBlock("pc", t("l_pcall"), pcs.length + " " + t("l_comp"), s.pc) +
    pcs.map(d => lBlock(d.key, d.name, d.leds + " LED", d)).join("") : "<div class='lb'><small class='lnone'>" + t("l_nopc") + "</small></div>");
  const rg = s.rig, L = rg.look;
  $("r_count").textContent = rg.strips.filter(x => x.state === "ok").length + "/" + rg.strips.length;
  const extra = "<div class='rmodes' id='r_modes'>" + R_MODES.map(m => "<button data-m='" + m + "' class='" + (L.mode === m ? "on" : "") + "'>" + t("rm_" + m) + "</button>").join("") + "</div>" +
    (L.mode !== "static" ? "<div class='rsec'><span>" + t("r_speed") + "</span><b id='r_sv'>" + L.speed + "%</b><input type='range' id='r_speed' min='0' max='100' value='" + L.speed + "'></div>" : "") +
    (L.mode === "builtin" ? "<div class='rsec'><span>" + t("r_fx") + "</span><b id='r_fv'>" + L.builtin + "</b><input type='range' id='r_fx' min='1' max='22' value='" + L.builtin + "'></div>" : "");
  $("l_rig").innerHTML = lBlock("rig", t("l_riggrp"), rg.strips.length + " " + t("l_strips"), {on: L.power, color: L.color, brightness: L.brightness}, extra) +
    rg.strips.map(x => lBlock(x.key, x.name, t("rs_" + x.state), x)).join("") +
    (rg.strips.some(x => x.enabled && x.state !== "ok") ? "<button class='vmute' id='r_retry'>" + t("r_retry") + "</button>" : "");
  document.querySelectorAll("#p_rig .lb").forEach(b => {
    const st = (rg.strips.find(x => x.key === b.dataset.k) || {}).state;
    if (st) b.classList.add("st-" + st);
  });
}
function lEach(target, fn) {   // applique un réglage aux données locales, comme le fera le PC
  const s = LD, rg = s.rig;
  if (target === "all") { fn(s.all); fn(s.pc); s.pc.devices.forEach(fn); fn(rg.look, true); rg.strips.forEach(fn); }
  else if (target === "pc") { fn(s.pc); s.pc.devices.forEach(fn); }
  else if (target === "rig") { fn(rg.look, true); rg.strips.forEach(fn); }
  else { const o = s.pc.devices.find(d => d.key === target) || rg.strips.find(d => d.key === target); if (o) fn(o); }
}
function lApply(target, cmd, value) {
  lEach(target, (o, isLook) => {
    if (cmd === "power") { if (isLook) o.power = value; else o.on = value; }
    else if (cmd === "color") { o.color = value; if (isLook) { o.power = true; if (!["static", "breathe"].includes(o.mode)) o.mode = "static"; } else o.on = true; }
    else o.brightness = value;
  });
  if (cmd === "color" && (target === "all" || target === "rig")) LD.rig.strips.forEach(x => x.on = true);
}
async function ledSend(target, cmd, value, redraw = true) {
  lApply(target, cmd, value); lHold = Date.now() + 1200;
  if (redraw) renderLeds();
  try {
    const r = await api("/api/leds", {target, cmd, value}); const s = await r.json();
    if (!r.ok) toast(s.error || t("refused"));
    if (s.leds && !lDrag && Date.now() > lHold) { LD = s.leds; renderLeds(); }
  } catch (e) { toast(t("unreachable")); }
}
async function ledsLoad() {
  try { const r = await api("/api/leds"); if (!r.ok || lDrag || Date.now() < lHold) return; LD = await r.json(); renderLeds(); } catch (e) {}
}
async function rigSend(look) {
  if (!LD) return;
  Object.assign(LD.rig.look, look); lHold = Date.now() + 1500;
  try { const r = await api("/api/rig", {cmd: "set", look}); const s = await r.json(); if (!r.ok) toast(s.error || t("refused")); } catch (e) { toast(t("unreachable")); }
  lHold = 0; ledsLoad();
}
function lState(key) {
  if (key === "all") return LD.all; if (key === "pc") return LD.pc;
  if (key === "rig") return {on: LD.rig.look.power};
  return LD.pc.devices.find(d => d.key === key) || LD.rig.strips.find(d => d.key === key);
}
const lRoot = $("p_rig");
lRoot.addEventListener("click", e => {
  if (!LD) return;
  const pw = e.target.closest("[data-pw]");
  if (pw) { e.stopPropagation(); const k = pw.dataset.pw; ledSend(k, "power", !lState(k).on); return; }
  const c = e.target.closest(".rcols button[data-c]");
  if (c) { ledSend(c.closest(".lb").dataset.k, "color", c.dataset.c.split(",").map(Number)); return; }
  const m = e.target.closest("#r_modes button");
  if (m) { rigSend({mode: m.dataset.m}); return; }
  if (e.target.closest("#r_retry")) { api("/api/rig", {cmd: "reconnect"}); toast(t("r_retrying")); setTimeout(ledsLoad, 2500); return; }
  const h = e.target.closest(".lh");
  if (h) { const k = h.parentElement.dataset.k; lOpen.has(k) ? lOpen.delete(k) : lOpen.add(k); h.parentElement.classList.toggle("open"); }
});
lRoot.addEventListener("input", e => {
  const el = e.target;
  if (el.dataset.br) {
    lDrag = true; lHold = Date.now() + 1500; el.nextElementSibling.textContent = el.value + "%";
    const k = el.dataset.br, v = +el.value; lApply(k, "brightness", v);
    clearTimeout(lTimers[k]); lTimers[k] = setTimeout(() => ledSend(k, "brightness", v, false), 120);
  } else if (el.dataset.pk) {
    const k = el.dataset.pk, v = rgbOf(el.value); clearTimeout(lTimers["c" + k]); lTimers["c" + k] = setTimeout(() => ledSend(k, "color", v, false), 150);
  } else if (el.id === "r_speed" || el.id === "r_fx") {
    lDrag = true; lHold = Date.now() + 1500;
    const key = el.id === "r_speed" ? "speed" : "builtin"; el.previousElementSibling.textContent = el.value + (key === "speed" ? "%" : "");
    clearTimeout(lTimers[key]); lTimers[key] = setTimeout(() => rigSend({[key]: +el.value}), 120);
  }
});
lRoot.addEventListener("change", e => { if (e.target.type === "range") { lDrag = false; lHold = Date.now() + 600; setTimeout(ledsLoad, 700); } else if (e.target.dataset.pk) { renderLeds(); } });
setInterval(() => { if (tab === "rig" && !document.hidden) ledsLoad(); }, 3000);

/* ---------------- écran et contrôle à distance ---------------- */
/* L'aperçu est une fenêtre sur l'écran du PC : pincer pour zoomer, glisser pour se déplacer.
   Le PC n'envoie que la zone visible, à pleine netteté. */
let shotBusy = false, shotW = 1280, shotUrl = "", fsMode = false, padOn = store.get("lum_pad", "") === "1", frames = 0, fpsAt = Date.now(), autoFs = false;
let S = null, shown = null, curPx = null, padAt = 0, zPrev = 0, tw = null;
const cam = {cx: 0, cy: 0, z: 1};
const SMAX = 2.5;                  /* zoom maxi : 1 pixel du PC = 2,5 pixels du téléphone */
const sleep = ms => new Promise(r => setTimeout(r, ms));
const viewEl = $("view"), shotEl = $("shot");
function vsize() { return {w: viewEl.clientWidth, h: viewEl.clientHeight}; }
function zKey() { return fsMode ? "lum_zfs" : "lum_z"; }
function fitS() { const v = vsize(); return Math.min(v.w / S.w, v.h / S.h); }
function zmax() { return S && viewEl.clientWidth ? Math.max(4, SMAX / fitS()) : 8; }
function zDefault() {               /* texte lisible : environ 70 % de la taille réelle */
  return S && viewEl.clientWidth ? Math.max(1, Math.min(zmax(), (fsMode ? 0.6 : 0.7) / fitS())) : 3;
}
function loadZ() { const v = parseFloat(store.get(zKey(), "")); return v >= 1 && v <= zmax() ? v : zDefault(); }
function saveZ() { store.set(zKey(), String(Math.round(cam.z * 100) / 100)); }
function scale() { return fitS() * cam.z; }
function clampCam() {
  if (!S || !viewEl.clientWidth) return;
  cam.z = Math.max(1, Math.min(zmax(), cam.z || 1));
  const v = vsize(), s = scale(), vw = v.w / s, vh = v.h / s;
  cam.cx = vw >= S.w ? S.w / 2 : Math.max(vw / 2, Math.min(S.w - vw / 2, cam.cx));
  cam.cy = vh >= S.h ? S.h / 2 : Math.max(vh / 2, Math.min(S.h - vh / 2, cam.cy));
}
function visible() {               /* zone de l'écran du PC visible dans l'aperçu (pixels du PC) */
  const v = vsize(), s = scale();
  return {x: cam.cx - v.w / s / 2, y: cam.cy - v.h / s / 2, w: v.w / s, h: v.h / s, s: s};
}
function toScreen(clientX, clientY) {
  const r = viewEl.getBoundingClientRect(), vis = visible();
  return {x: vis.x + (clientX - r.left) / vis.s, y: vis.y + (clientY - r.top) / vis.s};
}
function layout() {
  if (!S || !viewEl.clientWidth) { $("z_l").textContent = t("z_fit"); return; }
  $("z_l").textContent = cam.z < 1.05 ? t("z_fit") : Math.round(scale() * 100) + " %";
  const vis = visible(), c = $("cur");
  if (shown) {
    shotEl.style.width = (shown.w * vis.s) + "px"; shotEl.style.height = (shown.h * vis.s) + "px";
    shotEl.style.transform = "translate(" + ((shown.x - vis.x) * vis.s) + "px," + ((shown.y - vis.y) * vis.s) + "px)";
  }
  if (curPx) {
    c.style.display = "block";
    c.style.transform = "translate(" + ((curPx.x - vis.x) * vis.s) + "px," + ((curPx.y - vis.y) * vis.s) + "px)";
  } else c.style.display = "none";
}
function zoomAt(clientX, clientY, f) {
  if (!S) return;
  zPending = false;
  const p = toScreen(clientX, clientY), r = viewEl.getBoundingClientRect(), v = vsize();
  cam.z = Math.max(1, Math.min(zmax(), cam.z * f));
  const s = scale();
  cam.cx = p.x + (v.w / 2 - (clientX - r.left)) / s;
  cam.cy = p.y + (v.h / 2 - (clientY - r.top)) / s;
  clampCam(); layout();
}
function zoomBy(f) {
  if (!S) return;
  tw = null;
  const r = viewEl.getBoundingClientRect();
  let x = r.left + r.width / 2, y = r.top + r.height / 2;
  if (curPx && f > 1) {             /* on zoome vers le curseur s'il est dans l'aperçu */
    const vis = visible(), cx = r.left + (curPx.x - vis.x) * vis.s, cy = r.top + (curPx.y - vis.y) * vis.s;
    if (cx >= r.left && cx <= r.right && cy >= r.top && cy <= r.bottom) { x = cx; y = cy; }
  }
  zoomAt(x, y, f); saveZ(); hideHint();
}
function panBy(dx, dy) { if (!S) return; const s = scale(); cam.cx -= dx / s; cam.cy -= dy / s; clampCam(); layout(); }
function glideTo(x, y) {
  tw = {x: x, y: y};
  if (glideTo.on) return;
  glideTo.on = true;
  const step = () => {
    if (!tw) { glideTo.on = false; return; }
    const ox = cam.cx, oy = cam.cy;
    cam.cx += (tw.x - cam.cx) * 0.3; cam.cy += (tw.y - cam.cy) * 0.3; clampCam(); layout();
    if (Math.abs(cam.cx - ox) < 0.4 && Math.abs(cam.cy - oy) < 0.4) { tw = null; glideTo.on = false; return; }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function follow() {                /* le pavé tactile emmène l'aperçu avec le curseur */
  if (!curPx || !S || cam.z < 1.02 || Date.now() - padAt > 1500) return;
  const vis = visible(), m = 0.2;
  let x = cam.cx, y = cam.cy;
  if (curPx.x < vis.x + vis.w * m) x -= vis.x + vis.w * m - curPx.x;
  else if (curPx.x > vis.x + vis.w * (1 - m)) x += curPx.x - (vis.x + vis.w * (1 - m));
  if (curPx.y < vis.y + vis.h * m) y -= vis.y + vis.h * m - curPx.y;
  else if (curPx.y > vis.y + vis.h * (1 - m)) y += curPx.y - (vis.y + vis.h * (1 - m));
  if (x !== cam.cx || y !== cam.cy) glideTo(x, y);
}
let hintT = null;
function hideHint() { clearTimeout(hintT); $("vhint").classList.add("gone"); }
function showHint() { clearTimeout(hintT); $("vhint").classList.remove("gone"); hintT = setTimeout(hideHint, 5000); }
function setMode(on, quiet) {       /* toucher : on navigue et on clique là où on touche ; souris : l'écran est un pavé tactile */
  padOn = !!on; store.set("lum_pad", padOn ? "1" : "0");
  $("m_btn").textContent = t(padOn ? "m_pad" : "m_touch"); $("m_btn").classList.toggle("on", padOn);
  viewEl.classList.toggle("pad", padOn);
  $("fs_pad").classList.toggle("on", padOn);
  $("vhint").innerHTML = t(padOn ? "pad_hint" : "v_hint");
  if (!quiet) { vib(); showHint(); }
}
function fitView() {                /* la vue prend toute la hauteur libre, sous les onglets et au-dessus des boutons */
  if (fsMode || tab !== "scr") return;
  const top = viewEl.getBoundingClientRect().top;
  const h = Math.max(260, Math.round(window.innerHeight - top - $("keys").offsetHeight - 30));
  viewEl.style.height = h + "px";
}
function orient() {                 /* téléphone tourné : plein écran tout seul ; redressé : on revient */
  if (tab !== "scr") return;
  const land = window.innerWidth > window.innerHeight;
  if (land && !fsMode) { autoFs = true; setFs(true); }
  else if (!land && fsMode && autoFs) { autoFs = false; setFs(false); }
  fitView();
}
window.addEventListener("resize", orient);
window.addEventListener("orientationchange", () => setTimeout(orient, 150));
$("z_in").onclick = () => zoomBy(1.5);
$("z_out").onclick = () => zoomBy(1 / 1.5);
$("z_l").onclick = () => {          /* écran entier, puis retour au zoom précédent autour du curseur */
  if (!S) return;
  tw = null;
  if (cam.z > 1.05) { zPrev = cam.z; cam.z = 1; }
  else { cam.z = zPrev || zDefault(); if (curPx) { cam.cx = curPx.x; cam.cy = curPx.y; } }
  clampCam(); layout(); saveZ();
};
let zPending = false;               /* au tout début, la taille de la vue bouge encore : on recalcule le zoom par défaut */
function settleZoom() { zPending = true; setTimeout(() => { zPending = false; }, 1500); }
if (window.ResizeObserver) new ResizeObserver(() => {
  if (zPending && S) { cam.z = loadZ(); if (curPx) { cam.cx = curPx.x; cam.cy = curPx.y; } }
  clampCam(); layout();
}).observe(viewEl);
$("m_btn").onclick = () => setMode(!padOn);

async function shotLoop() {
  if (shotBusy) return;
  shotBusy = true;
  while (tab === "scr" && !document.hidden) {
    const t0 = performance.now();
    try {
      const v = vsize(), dpr = Math.min(3, devicePixelRatio || 1);
      let q = "/api/screen?w=";
      if (S && v.w) {
        clampCam();
        const vis = visible();
        const x = Math.max(0, Math.floor(vis.x)), y = Math.max(0, Math.floor(vis.y));
        const cw = Math.min(S.w - x, Math.ceil(vis.w) + 1), ch = Math.min(S.h - y, Math.ceil(vis.h) + 1);
        const ow = Math.min(cw, Math.round(cw * vis.s * dpr), shotW);
        q += Math.max(160, ow) + "&x=" + x + "&y=" + y + "&cw=" + cw + "&ch=" + ch;
      } else q += Math.min(shotW, Math.round(Math.max(320, v.w) * dpr));
      const r = await fetch(q, {headers: {"X-Token": K}, cache: "no-store"});
      if (!r.ok) { viewEl.classList.add("blocked"); await sleep(3000); continue; }
      viewEl.classList.remove("blocked");
      const num = h => (r.headers.get(h) || "").split(",").map(Number);
      const sz = num("X-Screen"), vv = num("X-View"), cur = num("X-Cursor");
      const u = URL.createObjectURL(await r.blob());
      const im = new Image(); im.src = u;
      try { await im.decode(); } catch (e) {}
      shotEl.src = u;                /* image déjà décodée : l'échange et le placement arrivent ensemble */
      if (shotUrl) URL.revokeObjectURL(shotUrl);
      shotUrl = u;
      if (sz.length === 2 && sz[0] > 0) {
        const first = !S;
        S = {w: sz[0], h: sz[1]};
        shown = vv.length === 4 && vv[2] > 0 ? {x: vv[0], y: vv[1], w: vv[2], h: vv[3]} : {x: 0, y: 0, w: S.w, h: S.h};
        curPx = cur.length === 2 && !isNaN(cur[0]) ? {x: cur[0] * S.w, y: cur[1] * S.h} : null;
        if (first) { cam.z = loadZ(); cam.cx = curPx ? curPx.x : S.w / 2; cam.cy = curPx ? curPx.y : S.h / 2; clampCam(); settleZoom(); }
        follow(); layout();
      }
      frames++;
      if (Date.now() - fpsAt > 2000) { $("k_fps").textContent = Math.round(frames * 1000 / (Date.now() - fpsAt)) + " fps"; frames = 0; fpsAt = Date.now(); }
    } catch (e) { await sleep(1000); }
    const dt = performance.now() - t0;
    if (dt > 380) shotW = Math.max(480, Math.round(shotW * 0.8));          // réseau lent : image plus petite
    else if (dt < 140) shotW = Math.min(1920, Math.round(shotW * 1.1));
    if (dt < 90) await sleep(90 - dt);
  }
  shotBusy = false;
}

/* gestes envoyés par paquets toutes les 25 ms */
let evq = [], mdx = 0, mdy = 0, wheel = 0, inflight = false;
const sens = 1.7;
function queue(ev) { evq.push(ev); }
setInterval(async () => {
  if (inflight) return;
  const evs = [];
  const ix = Math.trunc(mdx), iy = Math.trunc(mdy);
  if (ix || iy) { evs.push({type: "move", dx: ix, dy: iy}); mdx -= ix; mdy -= iy; }
  const iw = Math.trunc(wheel);
  if (iw) { evs.push({type: "scroll", dy: iw}); wheel -= iw; }
  if (evq.length) evs.push(...evq.splice(0));
  if (!evs.length) return;
  inflight = true;
  try {
    const r = await api("/api/input", {events: evs});
    if (r.status === 403) $("view").classList.add("blocked");
  } catch (e) {}
  inflight = false;
}, 25);
const vib = () => { if (navigator.vibrate) navigator.vibrate(12); };

function bindPad(el, when) {
  let last = null, moved = false, t0 = 0, maxF = 0, hold = null, dragging = false, sumX = 0, sumY = 0;
  el.addEventListener("touchstart", e => {
    if ((when && !when()) || e.target.closest("button")) return;
    e.preventDefault();
    if (e.touches.length === 1) { maxF = 1; moved = false; t0 = Date.now(); sumX = sumY = 0; }
    maxF = Math.max(maxF, e.touches.length);
    const p = e.touches[0]; last = {x: p.clientX, y: p.clientY};
    el.classList.add("active");
    clearTimeout(hold);
    if (e.touches.length === 1) hold = setTimeout(() => {
      if (!moved) { dragging = true; queue({type: "button", button: "left", action: "down"}); vib(); }
    }, 450);
  }, {passive: false});
  el.addEventListener("touchmove", e => {
    if (when && !when()) return;
    e.preventDefault();
    padAt = Date.now();
    const p = e.touches[0]; if (!last) { last = {x: p.clientX, y: p.clientY}; return; }
    const dx = p.clientX - last.x, dy = p.clientY - last.y; last = {x: p.clientX, y: p.clientY};
    sumX += Math.abs(dx); sumY += Math.abs(dy);
    if (sumX + sumY > 6) { moved = true; clearTimeout(hold); }
    if (e.touches.length >= 2) { wheel += dy * 4; return; }
    const k = sens * (1 + Math.min(2.2, Math.hypot(dx, dy) / 14));        // accélération douce
    mdx += dx * k; mdy += dy * k;
  }, {passive: false});
  el.addEventListener("touchend", e => {
    if (when && !when()) return;
    e.preventDefault();
    clearTimeout(hold);
    if (e.touches.length) { last = {x: e.touches[0].clientX, y: e.touches[0].clientY}; return; }
    el.classList.remove("active");
    if (dragging) { dragging = false; queue({type: "button", button: "left", action: "up"}); }
    else if (!moved && Date.now() - t0 < 300) queue({type: "button", button: maxF >= 2 ? "right" : "left", action: "click"});
    last = null;
  }, {passive: false});
}

/* gestes sur l'aperçu : toucher = clic à cet endroit, appui long = clic droit,
   glisser = se déplacer, pincer = zoomer (en plein écran, le bouton souris en fait un pavé tactile) */
function padMode() { return padOn; }
function ripple(clientX, clientY) {
  const r = viewEl.getBoundingClientRect(), d = document.createElement("i");
  d.className = "tapfx"; d.style.left = (clientX - r.left) + "px"; d.style.top = (clientY - r.top) + "px";
  viewEl.appendChild(d); setTimeout(() => d.remove(), 500);
}
function clickAt(clientX, clientY, button) {
  if (!S) return;
  const p = toScreen(clientX, clientY);
  if (p.x < 0 || p.y < 0 || p.x > S.w || p.y > S.h) return;
  curPx = p; layout(); ripple(clientX, clientY);
  queue({type: "abs", x: p.x / S.w, y: p.y / S.h, click: button});
}
(function () {
  let g = null;
  const two = ts => ({d: Math.hypot(ts[0].clientX - ts[1].clientX, ts[0].clientY - ts[1].clientY) || 1,
    mx: (ts[0].clientX + ts[1].clientX) / 2, my: (ts[0].clientY + ts[1].clientY) / 2});
  const one = (p, moved) => ({n: 1, x0: p.clientX, y0: p.clientY, lx: p.clientX, ly: p.clientY, moved: moved, done: moved});
  viewEl.addEventListener("touchstart", e => {
    if (padMode() || e.target.closest("button")) return;
    e.preventDefault(); tw = null; hideHint();
    if (e.touches.length === 1) {
      g = one(e.touches[0], false);
      const mine = g;
      g.long = setTimeout(() => { if (g === mine && !g.moved) { g.done = true; vib(); clickAt(g.x0, g.y0, "right"); } }, 500);
    } else {
      if (g) clearTimeout(g.long);
      g = Object.assign({n: 2}, two(e.touches));
    }
  }, {passive: false});
  viewEl.addEventListener("touchmove", e => {
    if (padMode() || !g) return;
    e.preventDefault();
    if (g.n === 1) {
      const p = e.touches[0];
      if (!g.moved && Math.hypot(p.clientX - g.x0, p.clientY - g.y0) > 8) { g.moved = true; clearTimeout(g.long); }
      if (g.moved) panBy(p.clientX - g.lx, p.clientY - g.ly);
      g.lx = p.clientX; g.ly = p.clientY;
    } else if (e.touches.length >= 2) {
      const m = two(e.touches);
      zoomAt(m.mx, m.my, m.d / g.d);
      panBy(m.mx - g.mx, m.my - g.my);
      g.d = m.d; g.mx = m.mx; g.my = m.my;
    }
  }, {passive: false});
  const end = e => {
    if (padMode() || !g) return;
    e.preventDefault();
    if (g.n === 1) {
      clearTimeout(g.long);
      if (!g.moved && !g.done && !e.touches.length) clickAt(g.x0, g.y0, "left");
    }
    if (!e.touches.length) { if (g.n === 2) saveZ(); g = null; }
    else if (g.n === 2 && e.touches.length === 1) { saveZ(); g = one(e.touches[0], true); }
  };
  viewEl.addEventListener("touchend", end, {passive: false});
  viewEl.addEventListener("touchcancel", end, {passive: false});
})();

document.querySelectorAll("[data-btn]").forEach(b => b.onclick = () => { vib(); queue({type: "button", button: b.dataset.btn, action: "click"}); });

/* plein écran : l'aperçu remplit le téléphone, avec son propre zoom */
bindPad(viewEl, padMode);
function setFs(on) {
  if (on === fsMode) return;
  if (S) saveZ();
  fsMode = on;
  viewEl.classList.toggle("fs", on); $("fsbar").classList.toggle("on", on);
  if (S) cam.z = loadZ();
  if (on) {
    (document.documentElement.requestFullscreen ? document.documentElement.requestFullscreen() : Promise.resolve())
      .then(() => screen.orientation && screen.orientation.lock && screen.orientation.lock("landscape").catch(() => {}))
      .catch(() => {});
  } else if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {});
  }
  if (!on) viewEl.style.height = "";
  clampCam(); layout(); fitView();
  setTimeout(() => { fitView(); clampCam(); layout(); }, 350);
}
$("fs_btn").onclick = () => { autoFs = false; setFs(true); };
$("fs_x").onclick = () => { autoFs = false; setFs(false); };
$("fs_r").onclick = () => { vib(); queue({type: "button", button: "right", action: "click"}); };
$("fs_pad").onclick = () => setMode(!padOn);
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && fsMode) setFs(false); });

/* clavier du téléphone : chaque lettre part tout de suite, l'autocorrection est suivie */
const kb = $("kb"), ZW = String.fromCharCode(0x200b), SENT = ZW + ZW;
let composing = false, sentComp = "";
const mods = new Set();
function resetKb() { kb.value = SENT; try { kb.setSelectionRange(SENT.length, SENT.length); } catch (e) {} sentComp = ""; }
function typeText(txt) {
  if (!txt) return;
  if (mods.size && txt.length === 1 && /[a-z0-9]/i.test(txt)) {
    queue({type: "key", key: txt.toLowerCase(), mods: [...mods]}); clearMods(); return;
  }
  queue({type: "text", text: txt});
}
function clearMods() { mods.clear(); document.querySelectorAll("[data-mod]").forEach(b => b.classList.remove("on")); }
function syncKb(commit) {
  const v = kb.value;
  if (!v.startsWith(SENT)) {
    const lost = SENT.length - (v.split(ZW).length - 1);
    for (let i = 0; i < lost; i++) queue({type: "key", key: "backspace"});
    typeText(v.split(ZW).join("").slice(sentComp.length));
    resetKb(); return;
  }
  const cur = v.slice(SENT.length);
  let p = 0;
  while (p < cur.length && p < sentComp.length && cur[p] === sentComp[p]) p++;
  for (let i = 0; i < sentComp.length - p; i++) queue({type: "key", key: "backspace"});
  typeText(cur.slice(p));
  sentComp = cur;
  if (commit) resetKb();
}
kb.addEventListener("compositionstart", () => { composing = true; });
kb.addEventListener("compositionend", () => { composing = false; syncKb(true); });
kb.addEventListener("input", () => syncKb(!composing));
kb.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); syncKb(true); queue({type: "key", key: "enter", mods: [...mods]}); clearMods(); }
});
resetKb();
function openKb() { $("kbar").classList.add("on"); resetKb(); kb.focus(); }
$("kb_btn").onclick = openKb; $("fs_kb").onclick = openKb;
document.querySelectorAll("[data-key]").forEach(b => b.onclick = () => {
  vib(); queue({type: "key", key: b.dataset.key, mods: [...mods]}); clearMods(); kb.focus();
});
document.querySelectorAll("[data-mod]").forEach(b => b.onclick = () => {
  const m = b.dataset.mod;
  if (mods.has(m)) mods.delete(m); else mods.add(m);
  b.classList.toggle("on", mods.has(m));
  if (m === "win" && mods.size === 1) { queue({type: "key", key: "win"}); clearMods(); }
  kb.focus();
});

/* ---------------- démarrage ---------------- */
applyLang(); setTab(["son", "scr"].indexOf(tab) >= 0 ? tab : "pc"); setPill("", "connecting");
status();
setInterval(() => { if (!document.hidden) status(); }, 5000);
setInterval(() => { if (!document.hidden && tab === "son") media(); }, 2000);
setInterval(() => { if (!document.hidden && tab === "son" && !vSending && !vDrag) audio(); }, 4000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { status(); if (tab === "son") { media(); audio(); } if (tab === "scr") shotLoop(); } });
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
        self._pending = {}          # réglage envoyé : sa valeur, le temps que Voicemeeter l'applique
        self._names = (0.0, None)   # noms des sorties, relus toutes les 20 s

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
        held = self._pending.get(name)
        if held and time.monotonic() < held[1]:
            return held[0]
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
        at, cached = self._names
        if cached is not None and time.monotonic() - at < 20 and len(cached) == len(
                self.BUS_NAMES.get(kind, [])):
            return cached
        out = []
        for i, label in enumerate(self.BUS_NAMES.get(kind, [])):
            out.append({"index": i, "label": label,
                        "device": self._text(f"Bus[{i}].device.name")})
        self._names = (time.monotonic(), out)
        return out

    def _set(self, name: str, value: float) -> int:
        rc = self.dll.VBVMR_SetParameterFloat(name.encode(), float(value))
        if rc == 0:
            self._pending[name] = (float(value), time.monotonic() + 0.8)
        return rc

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
                rc = self._set(f"Bus[{i}].Mute", 0.0 if cur else 1.0)
            elif cmd in ("gain", "step"):
                try:
                    v = float(value)
                except (TypeError, ValueError):
                    return False, "Valeur illisible."
                if cmd == "step":
                    v += self._get(f"Bus[{i}].Gain") or 0.0
                v = max(-60.0, min(12.0, v))
                rc = self._set(f"Bus[{i}].Gain", round(v, 1))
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


# ---------------------------------------------------------------------------
# Écran et contrôle à distance : aperçu de l'écran, souris et clavier du téléphone
# ---------------------------------------------------------------------------

VK_NAMES = {
    "enter": (0x0D, False), "backspace": (0x08, False), "tab": (0x09, False),
    "esc": (0x1B, False), "space": (0x20, False), "delete": (0x2E, True),
    "left": (0x25, True), "up": (0x26, True), "right": (0x27, True), "down": (0x28, True),
    "home": (0x24, True), "end": (0x23, True), "pageup": (0x21, True), "pagedown": (0x22, True),
    "win": (0x5B, True), "ctrl": (0x11, False), "alt": (0x12, False), "shift": (0x10, False),
    "volup": (0xAF, True), "voldown": (0xAE, True), "mute": (0xAD, True),
}
VK_NAMES.update({f"f{i}": (0x6F + i, False) for i in range(1, 13)})


class InputInjector:
    """Souris et clavier simulés avec SendInput. Windows refuse ces gestes vers une
    fenêtre administrateur si Luminescent n'est pas lui-même lancé en administrateur,
    ainsi que sur l'écran de verrouillage."""

    def __init__(self):
        self.ok = sys.platform == "win32"
        if not self.ok:
            return
        import ctypes
        from ctypes import wintypes
        ulong_ptr = ctypes.c_size_t

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ulong_ptr)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ulong_ptr)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                        ("wParamH", wintypes.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self.ctypes = ctypes
        self.INPUT, self.MOUSEINPUT, self.KEYBDINPUT = INPUT, MOUSEINPUT, KEYBDINPUT
        self.user32 = ctypes.windll.user32
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT
        self.lock = threading.Lock()

    def _send(self, items):
        if not items:
            return
        arr = (self.INPUT * len(items))(*items)
        with self.lock:
            self.user32.SendInput(len(items), arr, self.ctypes.sizeof(self.INPUT))

    def _mouse(self, flags, dx=0, dy=0, data=0):
        i = self.INPUT(type=0)
        i.u.mi = self.MOUSEINPUT(int(dx), int(dy), int(data) & 0xFFFFFFFF, flags, 0, 0)
        return i

    def _key(self, vk=0, scan=0, flags=0):
        i = self.INPUT(type=1)
        i.u.ki = self.KEYBDINPUT(vk, scan, flags, 0, 0)
        return i

    BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}

    def move(self, dx, dy):
        self._send([self._mouse(0x1, dx, dy)])

    def move_to(self, x, y):
        self.user32.SetCursorPos(int(x), int(y))

    def button(self, name="left", action="click"):
        down, up = self.BUTTONS.get(name, self.BUTTONS["left"])
        seq = {"down": [down], "up": [up], "click": [down, up],
               "double": [down, up, down, up]}.get(action, [down, up])
        self._send([self._mouse(f) for f in seq])

    def scroll(self, dy=0, dx=0):
        items = []
        if dy:
            items.append(self._mouse(0x800, data=int(dy)))
        if dx:
            items.append(self._mouse(0x1000, data=int(dx)))
        self._send(items)

    def text(self, s: str):
        items = []
        raw = s.replace("\r\n", "\n")
        for ch in raw:
            if ch == "\n":
                items += [self._key(0x0D), self._key(0x0D, flags=0x2)]
                continue
            data = ch.encode("utf-16-le")
            for k in range(0, len(data), 2):
                unit = int.from_bytes(data[k:k + 2], "little")
                items += [self._key(0, unit, 0x4), self._key(0, unit, 0x4 | 0x2)]
        self._send(items)

    def key(self, name: str, mods=()):
        if name not in VK_NAMES and not (len(name) == 1 and name.isalnum()):
            return False
        downs, ups = [], []
        for m in mods:
            if m in ("ctrl", "alt", "shift", "win"):
                vk, ext = VK_NAMES[m]
                downs.append(self._key(vk, flags=0x1 if ext else 0))
                ups.insert(0, self._key(vk, flags=(0x1 if ext else 0) | 0x2))
        if len(name) == 1:
            vk, ext = ord(name.upper()), False
        else:
            vk, ext = VK_NAMES[name]
        f = 0x1 if ext else 0
        self._send(downs + [self._key(vk, flags=f), self._key(vk, flags=f | 0x2)] + ups)
        return True


def crop_area(sw: int, sh: int, mode: str = "center"):
    """Zone de l'écran montrée au téléphone : (x, y, l, h) en pixels de l'écran. Un écran
    ultra-large est ramené à un 16:9 (centré, à gauche ou à droite) ; sinon tout l'écran."""
    if mode == "off" or sw * 9 <= sh * 16 * 1.02:
        return 0, 0, sw, sh
    aw = round(sh * 16 / 9)
    x = {"left": 0, "right": sw - aw}.get(mode, (sw - aw) // 2)
    return x, 0, aw, sh


class ScreenFeed:
    """Captures de l'écran principal en JPEG, réduites pour le téléphone. Une même
    image sert à plusieurs demandes rapprochées."""

    def __init__(self):
        self.lock = threading.Lock()
        self.last = (0.0, None)                # instant, capture entière de l'écran
        self.mode = "center"                   # zone envoyée : voir crop_area

    def cursor(self):
        if sys.platform != "win32":
            return None
        import ctypes
        from ctypes import wintypes
        pt = wintypes.POINT()
        return (pt.x, pt.y) if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)) else None

    def frame(self, width: int = 1280, region=None, quality: int = 65):
        """(JPEG, (largeur, hauteur) de l'écran, (x, y, l, h) de la zone envoyée).
        region = (x, y, l, h) en pixels de l'écran : seule cette zone est envoyée,
        sans être réduite plus que nécessaire (zoom net sur le téléphone)."""
        import io
        width = max(160, min(int(width), 2560))
        with self.lock:
            at, shot = self.last
            if shot is None or time.monotonic() - at > 0.07:
                from PIL import ImageGrab
                shot = ImageGrab.grab()
                if shot.mode != "RGB":
                    shot = shot.convert("RGB")
                self.last = (time.monotonic(), shot)
        fw, fh = shot.size
        ax, ay, sw, sh = crop_area(fw, fh, self.mode)       # le « écran » du téléphone
        if (ax, ay, sw, sh) != (0, 0, fw, fh):
            shot = shot.crop((ax, ay, ax + sw, ay + sh))
        self.origin = (ax, ay)
        x, y, w, h = 0, 0, sw, sh
        if region:
            rx, ry, rw, rh = (int(round(float(v))) for v in region)
            w, h = max(16, min(rw, sw)), max(16, min(rh, sh))
            x, y = max(0, min(rx, sw - w)), max(0, min(ry, sh - h))
        img = shot if (x, y, w, h) == (0, 0, sw, sh) else shot.crop((x, y, x + w, y + h))
        if img.width > width:
            img = img.resize((width, max(1, round(img.height * width / img.width))),
                             Image.Resampling.BILINEAR, reducing_gap=2.0)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=int(quality))
        return out.getvalue(), (sw, sh), (x, y, w, h)

    def to_screen(self, nx: float, ny: float, full_w: int, full_h: int):
        """Position normalisée dans la zone du téléphone -> pixels de l'écran entier."""
        ax, ay, aw, ah = crop_area(full_w, full_h, self.mode)
        return ax + nx * (aw - 1), ay + ny * (ah - 1)


class RemoteBridge(QObject):
    """Fait passer les ordres reçus par le serveur au fil principal de l'appli."""
    action = Signal(str, bool)
    rig = Signal()
    leds = Signal(str, str, object)


class RemoteServer:
    """Petit serveur HTTP sur le réseau local : une page pour le téléphone et deux
    routes (/api/status, /api/action). Protégé par un code d'accès, et seules les
    adresses du réseau local sont acceptées."""

    def __init__(self, win):
        self.win = win
        self.bridge = RemoteBridge()
        self.bridge.action.connect(win.remote_action)
        self.bridge.rig.connect(win.rig_synced)
        self.bridge.leds.connect(win.remote_leds)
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
        self.screen = ScreenFeed()
        self.inject = None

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

    def rig_state(self) -> dict:
        rig = self.win.rig
        return {"available": bool(rig.available),
                "strips": [{"addr": x.addr, "name": x.name, "state": x.state,
                            "enabled": x.enabled} for x in rig.strips],
                "look": rig.look.to_dict()}

    def rig_command(self, body: dict) -> tuple[bool, str]:
        rig = self.win.rig
        if not rig.available:
            return False, "Bluetooth indisponible (module bleak manquant)."
        cmd = str(body.get("cmd", "set"))
        if cmd == "reconnect":
            rig.reconnect()
            return True, ""
        if cmd != "set" or not isinstance(body.get("look"), dict):
            return False, "Requête illisible."
        raw = body["look"]
        try:
            kw = {}
            if "power" in raw:
                kw["power"] = bool(raw["power"])
            if raw.get("mode") in rubans.MODES:
                kw["mode"] = raw["mode"]
            if isinstance(raw.get("color"), (list, tuple)) and len(raw["color"]) == 3:
                kw["color"] = tuple(int(v) for v in raw["color"])
            for k in ("brightness", "speed", "builtin"):
                if k in raw:
                    kw[k] = int(raw[k])
        except (TypeError, ValueError):
            return False, "Valeurs invalides."
        if "power" in kw:
            self.win.rig_user_power = kw["power"]
        rig.set_look(**kw)
        self.bridge.rig.emit()
        return True, ""

    def leds_state(self) -> dict:
        win = self.win
        pl = win.phone_leds
        off = bool(getattr(win, "lights_are_off", False))

        def entry(key):
            e = pl.get(key) or {}
            return {"on": bool(e.get("on", not off)),
                    "color": list(e.get("color", win.rig.look.color)),
                    "brightness": int(e.get("brightness", 100))}
        pc = [dict(key="pc:" + d.name, name=short_name(d.name), leds=len(d.leds),
                   **entry("pc:" + d.name))
              for d in win.backend.devices if len(d.leds)]
        rig = self.rig_state()
        for st in rig["strips"]:
            look = win.rig.look_of(win.rig.find(st["addr"])).to_dict()
            st.update(key="rig:" + st["addr"], on=look["power"], color=look["color"],
                      brightness=look["brightness"])
        return {"all": entry("all"), "pc": dict(devices=pc, **entry("pc")), "rig": rig}

    def leds_command(self, body: dict) -> tuple[bool, str]:
        win = self.win
        target = str(body.get("target", "all"))
        cmd = str(body.get("cmd", ""))
        value = body.get("value")
        if not (target in ("all", "pc", "rig") or target.startswith(("pc:", "rig:"))):
            return False, "Cible inconnue."
        try:
            if cmd == "power":
                value = bool(value)
            elif cmd == "color":
                value = [max(0, min(255, int(v))) for v in value][:3]
                if len(value) != 3:
                    raise ValueError
            elif cmd == "brightness":
                value = max(0, min(100, int(value)))
            else:
                return False, "Commande inconnue."
        except (TypeError, ValueError):
            return False, "Valeurs invalides."
        # mémoire du réglage côté PC (couleur, luminosité, état) : mise à jour tout de suite
        pc_keys = []
        if target in ("all", "pc"):
            pc_keys = ["pc"] + ["pc:" + d.name for d in win.backend.devices if len(d.leds)]
            if target == "all":
                pc_keys.append("all")
        elif target.startswith("pc:"):
            pc_keys = [target]
        for k in pc_keys:
            win.phone_leds.setdefault(k, {})[cmd == "power" and "on" or cmd] = value
        if pc_keys:
            win.phone_leds.setdefault("all", {})
            self.bridge.leds.emit("pc" if target == "all" else target, cmd, value)
        # rubans : le contrôleur Bluetooth accepte les appels de n'importe quel fil
        if target in ("all", "rig") or target.startswith("rig:"):
            addr = target[4:] if target.startswith("rig:") else None
            if not win.rig.available:
                if target.startswith("rig"):
                    return False, "Bluetooth indisponible (module bleak manquant)."
            else:
                kw = {}
                if cmd == "power":
                    kw["power"] = value
                    if addr is None:
                        win.rig_user_power = value
                elif cmd == "color":
                    kw["color"] = tuple(value)
                    strip = win.rig.find(addr) if addr else None
                    cur = win.rig.look_of(strip) if strip else win.rig.look
                    if cur.mode not in ("static", "breathe"):
                        kw["mode"] = "static"
                    kw["power"] = True
                else:
                    kw["brightness"] = value
                win.rig.set_look(addr=addr, **kw)
                self.bridge.rig.emit()
        return True, ""

    def control_on(self) -> bool:
        return bool(self.win.cfg.data.get("remote_control"))

    def handle_input(self, events) -> int:
        """Gestes du téléphone : déplacements, clics, molette, texte et touches."""
        if self.inject is None:
            self.inject = InputInjector()
        inj = self.inject
        if not inj.ok:
            return 0
        done = 0
        for ev in events[:200]:
            if not isinstance(ev, dict):
                continue
            kind = ev.get("type")
            try:
                if kind == "move":
                    inj.move(max(-4000, min(4000, int(ev.get("dx", 0)))),
                             max(-4000, min(4000, int(ev.get("dy", 0)))))
                elif kind == "abs":
                    import ctypes
                    w = ctypes.windll.user32.GetSystemMetrics(0)
                    h = ctypes.windll.user32.GetSystemMetrics(1)
                    x = min(1.0, max(0.0, float(ev.get("x", 0))))
                    y = min(1.0, max(0.0, float(ev.get("y", 0))))
                    self.screen.mode = self.win.cfg.data.get("remote_crop", "center")
                    px, py = self.screen.to_screen(x, y, w, h)
                    inj.move_to(px, py)
                    if ev.get("click") in ("left", "right"):
                        inj.button(ev["click"], "click")
                elif kind == "button":
                    inj.button(str(ev.get("button", "left")), str(ev.get("action", "click")))
                elif kind == "scroll":
                    inj.scroll(max(-2400, min(2400, int(ev.get("dy", 0)))),
                               max(-2400, min(2400, int(ev.get("dx", 0)))))
                elif kind == "text":
                    inj.text(str(ev.get("text", ""))[:500])
                elif kind == "key":
                    mods = [m for m in ev.get("mods", []) if m in ("ctrl", "alt", "shift", "win")]
                    inj.key(str(ev.get("key", "")), mods)
                else:
                    continue
                done += 1
            except (TypeError, ValueError, OSError) as exc:
                LOG.debug("Geste ignoré : %s", exc)
        return done

    def vm_bus(self):
        v = self.win.cfg.data.get("vm_bus")
        return v if isinstance(v, int) else None

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def url(self) -> str:
        cfg = self.win.cfg.data
        port = int(cfg.get("remote_port", REMOTE_DEFAULT_PORT))
        host = local_ip() + ("" if port == 80 else f":{port}")
        return f"http://{host}/?k={cfg.get('remote_token', '')}"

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
                "control": bool(win.cfg.data.get("remote_control")),
                "gpu_temp": temp, "gpu_power": power, "mac": self.mac,
                "rig": [sum(1 for x in win.rig.strips if x.state == "ok"), len(win.rig.strips)]}

    def _handler(self):
        import hmac
        import http.server
        import ipaddress
        from urllib.parse import parse_qs, urlparse
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            server_version = "Orbit"
            protocol_version = "HTTP/1.1"      # connexion gardée ouverte : gestes plus réactifs

            def log_message(self, fmt, *args):   # pas de bruit dans la console
                pass

            def _local(self) -> bool:
                """Réseau local, ou réseau privé Tailscale (100.64.0.0/10) pour l'extérieur."""
                try:
                    ip = ipaddress.ip_address(self.client_address[0])
                    if getattr(ip, "ipv4_mapped", None):
                        ip = ip.ipv4_mapped
                    return (ip.is_private or ip.is_loopback or ip.is_link_local or
                            (ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")))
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
                qtoken = (parse_qs(url.query).get("k") or [""])[0]
                ctoken = ""
                for part in (self.headers.get("Cookie") or "").split(";"):
                    key, _, val = part.strip().partition("=")
                    if key == "lum":
                        ctoken = val
                token = qtoken or self.headers.get("X-Token", "") or ctoken
                if url.path.startswith("/fonts/"):
                    name = url.path[len("/fonts/"):]
                    font = FONTS_DIR / name
                    if (name.endswith(".ttf") and ".." not in name
                            and all(c.isalnum() or c in "-." for c in name) and font.is_file()):
                        return self._send(200, font.read_bytes(), "font/ttf")
                    return self._send(404, "")
                if url.path == "/icon.png":
                    icon = ASSETS / "orbit-icon-256.png"
                    if icon.exists():
                        return self._send(200, icon.read_bytes(), "image/png")
                    return self._send(404, "")
                if not self._authorized(token):
                    return self._send(403, "<h1 style='font-family:sans-serif'>Code d'accès "
                                      "invalide</h1><p>Rescanne le QR code affiché dans "
                                      "Orbit, onglet Téléphone.</p>",
                                      "text/html; charset=utf-8")
                if url.path == "/" and qtoken:
                    # mémorise le code dans un cookie puis affiche une adresse propre
                    self.send_response(302)
                    self.send_header("Set-Cookie", f"lum={token}; Path=/; Max-Age=31536000; "
                                                   "SameSite=Strict; HttpOnly")
                    self.send_header("Location", "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if url.path == "/":
                    page = (REMOTE_PAGE.replace("__TOKEN__", token)
                            .replace("__HOST__", socket.gethostname())
                            .replace("__MAC__", server.mac or ""))
                    return self._send(200, page, "text/html; charset=utf-8")
                if url.path == "/manifest.webmanifest":
                    return self._json(200, {
                        "name": "Orbit", "short_name": "Orbit",
                        "start_url": "/", "display": "standalone",
                        "background_color": "#08080C", "theme_color": "#08080C",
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
                if url.path == "/api/rig":
                    return self._json(200, server.rig_state())
                if url.path == "/api/leds":
                    return self._json(200, server.leds_state())
                if url.path == "/api/screen":
                    if not server.control_on():
                        return self._json(403, {"error": "Contrôle à distance désactivé."})
                    try:
                        q = parse_qs(url.query)
                        width = int(float((q.get("w") or ["960"])[0]))
                        region = None
                        if all(k in q for k in ("x", "y", "cw", "ch")):
                            region = tuple(float(q[k][0]) for k in ("x", "y", "cw", "ch"))
                        server.screen.mode = server.win.cfg.data.get("remote_crop", "center")
                        data, (sw, sh), view = server.screen.frame(width, region)
                    except ValueError:
                        return self._json(400, {"error": "Zone invalide."})
                    except Exception as exc:
                        return self._json(500, {"error": f"Capture impossible : {exc}"})
                    cur = server.screen.cursor()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Screen", f"{sw},{sh}")
                    self.send_header("X-View", ",".join(str(int(v)) for v in view))
                    if cur and sw and sh:
                        ox, oy = getattr(server.screen, "origin", (0, 0))
                        nx, ny = (cur[0] - ox) / sw, (cur[1] - oy) / sh
                        if 0 <= nx <= 1 and 0 <= ny <= 1:      # curseur hors de la zone : masqué
                            self.send_header("X-Cursor", f"{nx:.4f},{ny:.4f}")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                return self._send(404, "")

            def do_POST(self):
                if not self._local():
                    return self._json(403, {"error": "Réseau local uniquement."})
                if not self._authorized(self.headers.get("X-Token", "")):
                    return self._json(403, {"error": "Code d'accès invalide."})
                path = urlparse(self.path).path
                if path not in ("/api/action", "/api/media", "/api/audio", "/api/music/play",
                                "/api/input", "/api/rig", "/api/leds"):
                    return self._json(404, {"error": "Inconnu."})
                try:
                    n = min(int(self.headers.get("Content-Length", 0)), 16384)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    if not isinstance(body, dict):
                        raise ValueError
                except Exception:
                    return self._json(400, {"error": "Requête illisible."})
                if path == "/api/input":
                    if not server.control_on():
                        return self._json(403, {"error": "Contrôle à distance désactivé."})
                    events = body.get("events")
                    if not isinstance(events, list):
                        return self._json(400, {"error": "Requête illisible."})
                    return self._json(200, {"ok": True, "done": server.handle_input(events)})
                if path == "/api/leds":
                    ok, msg = server.leds_command(body)
                    if not ok:
                        return self._json(409, {"error": msg, "leds": server.leds_state()})
                    return self._json(200, {"ok": True, "leds": server.leds_state()})
                if path == "/api/rig":
                    ok, msg = server.rig_command(body)
                    if not ok:
                        return self._json(409, {"error": msg, "rig": server.rig_state()})
                    return self._json(200, {"ok": True, "rig": server.rig_state()})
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
                                                     "BIOS » dans Orbit, onglet Téléphone."})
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
                          "Orbit doit être lancé (il peut rester réduit près de l'horloge).")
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
        self.control = QCheckBox("Écran et contrôle à distance : voir l'écran, souris et clavier "
                                 "depuis le téléphone")
        self.control.setChecked(bool(cfg.get("remote_control")))
        self.control.setToolTip("Toute personne qui a le QR code pourra voir ton écran et utiliser "
                                "ta souris et ton clavier. Les fenêtres lancées en administrateur et "
                                "l'écran de verrouillage restent hors d'atteinte.")
        self.control.toggled.connect(lambda on: self.win.cfg.__setitem__("remote_control", on))
        bl.addWidget(self.control)
        crow = QHBoxLayout()
        crow.addWidget(QLabel(tr("Zone de l'écran envoyée au téléphone")))
        self.crop = QComboBox()
        for label, key in (("16:9 centré", "center"), ("16:9 à gauche", "left"),
                           ("16:9 à droite", "right"), ("Écran entier", "off")):
            self.crop.addItem(tr(label), key)
        self.crop.setCurrentIndex(max(0, self.crop.findData(cfg.get("remote_crop", "center"))))
        self.crop.currentIndexChanged.connect(
            lambda _i: self.win.cfg.__setitem__("remote_crop", self.crop.currentData()))
        crow.addWidget(self.crop)
        ctip = QLabel(tr("pour un écran ultra-large"))
        ctip.setObjectName("hint")
        crow.addWidget(ctip, 1)
        bl.addLayout(crow)
        self.short_url = QCheckBox("Adresse courte, sans « :8765 » (port 80)")
        self.short_url.setChecked(int(cfg.get("remote_port", REMOTE_DEFAULT_PORT)) == 80)
        self.short_url.setToolTip("Ensuite, reclique sur « Autoriser dans le pare-feu Windows » "
                                  "et rescanne le QR code")
        self.short_url.toggled.connect(self._short_toggled)
        bl.addWidget(self.short_url)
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

    def _short_toggled(self, on):
        cfg = self.win.cfg
        old = int(cfg.data.get("remote_port", REMOTE_DEFAULT_PORT))
        cfg["remote_port"] = 80 if on else REMOTE_DEFAULT_PORT
        if self.win.remote.running:
            err = self.win.remote.start()
            if err:
                cfg["remote_port"] = old
                self.win.remote.start()
                self.short_url.blockSignals(True)
                self.short_url.setChecked(old == 80)
                self.short_url.blockSignals(False)
                self.win.notify(f"Port {80 if on else REMOTE_DEFAULT_PORT} indisponible : {err}",
                                error=True)
        self._refresh()
        self.win.notify("Adresse changée : reclique sur « Autoriser dans le pare-feu Windows », "
                        "puis rescanne le QR code.")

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
                self.qr.setStyleSheet(f"background: {uq(255,255,255,0.06)}; border-radius: 12px;"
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
APP_ICON = ASSETS / "orbit.ico"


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


# --------------------------------------------------------------------------
# Orbit : le hub (cosmos, nom au centre, apps en orbite) et ses logos dessinés en vectoriel
# --------------------------------------------------------------------------
ORBIT_NAME = "Orbit"
ORBIT_TILT = math.radians(-11.0)        # inclinaison du système d'orbites
ORBIT_Q = 0.44                          # aplatissement des ellipses (ry / rx)
ORBIT_PERIODS = (64.0, 96.0, 140.0)     # secondes par tour, de l'anneau intérieur à l'extérieur
ORBIT_RINGS = (0.56, 0.79, 1.0)         # rayons des anneaux, en part du plus grand
ORBIT_MAX_APPS = 10
ORBIT_PALETTE = ((120, 140, 255), (90, 220, 150), (240, 190, 90), (110, 170, 220),
                 (231, 120, 190), (150, 150, 170))        # couleurs des apps ajoutées
TAB_ACCENTS = {0: (110, 168, 255), 1: (167, 108, 240), 2: (200, 184, 255)}   # Luminescent, SpaceRace, Orbit
ORBIT_TAGLINE = "Your apps, in orbit"


def orbit_slots(n: int):
    """(anneau, phase de départ) de chacune des n apps : réparties à tour de rôle sur 1 à 3 anneaux."""
    rings = max(1, min(3, n))
    ring_of = [i % rings for i in range(n)]
    counts = [ring_of.count(k) for k in range(rings)]
    seen = [0] * rings
    out = []
    for k in ring_of:
        j = seen[k]
        seen[k] += 1
        out.append((k, 2 * math.pi * j / counts[k] + 0.55 + 1.9 * k))
    return out


def orbit_geometry(w: float, h: float) -> dict:
    unit = min(w * 0.46, (h * 0.46) / ORBIT_Q)
    return {"cx": w / 2, "cy": h * 0.47, "rx": [unit * k for k in ORBIT_RINGS]}


def orbit_place(geo: dict, ring: int, ang: float):
    """Position (x, y) et profondeur (-1 derrière … +1 devant) d'un point d'un anneau."""
    rx = geo["rx"][ring]
    u, v = rx * math.cos(ang), rx * ORBIT_Q * math.sin(ang)
    c, s = math.cos(ORBIT_TILT), math.sin(ORBIT_TILT)
    return geo["cx"] + u * c - v * s, geo["cy"] + u * s + v * c, math.sin(ang)


def orbit_positions(n: int, geo: dict, t: float):
    """[(x, y, profondeur, anneau)] pour n apps à l'instant t."""
    out = []
    for ring, ph in orbit_slots(n):
        x, y, d = orbit_place(geo, ring, ph + 2 * math.pi * t / ORBIT_PERIODS[ring])
        out.append((x, y, d, ring))
    return out


def star_field(n: int = 170, seed: int = 7):
    """Étoiles du fond (positions en part de la fenêtre) :
    (x, y, rayon, alpha, scintille, phase, vitesse, teinte, croix, vive)."""
    import random
    rnd = random.Random(seed)
    out, live = [], 0
    for _ in range(n):
        big, tint = rnd.random(), rnd.random()
        r = 1.5 if big > 0.94 else 1.0 if big > 0.72 else 0.6
        a = 0.75 if big > 0.94 else 0.42 if big > 0.72 else 0.24 + rnd.random() * 0.12
        tw = rnd.random() < 0.34
        x, y = rnd.random(), rnd.random()
        ph, sp = rnd.random() * 6.2832, 0.5 + rnd.random() * 1.1
        col = (255, 255, 255) if tint < 0.72 else (214, 196, 255) if tint < 0.92 else (190, 214, 255)
        vive = tw and live < 18                  # seules ces étoiles bougent sur les pages ordinaires
        live += 1 if vive else 0
        out.append((x, y, r, a, tw, ph, sp, col, big > 0.94, vive))
    return out


STARS = star_field()


def star_alpha(s, t: float, animate: bool = True, all_tw: bool = False) -> float:
    a = s[3]
    if animate and s[4] and (all_tw or s[9]):
        a *= 0.62 + 0.38 * math.sin(t * s[6] + s[5])
    return a


def draw_stars(qp, er, w: float, h: float, col, t: float = 0.0, animate: bool = False,
               all_tw: bool = False, part: str = "all", zoom=None):
    """Étoiles du fond, seulement celles qui tombent dans la zone à redessiner (er).
    part : « fixed » (celles qui ne scintillent pas : on les met en cache), « twinkle » (les autres)
    ou « all ». zoom = (x, y, z) : l'espace file vers l'avant autour de ce point (entrée dans une app)."""
    qp.setPen(Qt.NoPen)
    zx = zy = 0.0
    z = 1.0
    if zoom is not None:
        zx, zy, z = zoom
    for s in STARS:
        if part == "fixed" and s[4]:
            continue
        if part == "twinkle" and not s[4]:
            continue
        x, y = s[0] * w, s[1] * h
        if z != 1.0:
            x, y = zx + (x - zx) * z, zy + (y - zy) * z
        if x < er.left() - 7 or x > er.right() + 7 or y < er.top() - 7 or y > er.bottom() + 7:
            continue
        a = star_alpha(s, t, animate, all_tw)
        rad = s[2]
        if z != 1.0:
            a = min(1.0, a * (1.0 + 0.6 * (z - 1.0)))
            rad = rad * (1.0 + 0.4 * (z - 1.0))
        qp.setBrush(col(*s[7], int(255 * a)))
        qp.drawEllipse(QPointF(x, y), rad, rad)
        if s[8]:                                  # les plus brillantes ont une petite croix
            qp.setPen(QPen(col(*s[7], int(255 * a * 0.45)), 0.8))
            qp.drawLine(QPointF(x - 5, y), QPointF(x + 5, y))
            qp.drawLine(QPointF(x, y - 5), QPointF(x, y + 5))
            qp.setPen(Qt.NoPen)


SHOOT_EVERY, SHOOT_DUR = 21.0, 1.15


def shooting_star(w: float, h: float, t: float):
    """None, ou (x, y, avancement 0..1) de la tête d'une étoile filante (rare)."""
    ph = (t % SHOOT_EVERY) / SHOOT_DUR
    if ph >= 1.0:
        return None
    n = int(t // SHOOT_EVERY)
    x0 = w * (0.18 + 0.5 * ((n * 0.37) % 1.0))
    return x0 + 150 * ph + 20, h * 0.10 + 60 * ph + 8, ph


def shooting_rect(st):
    """Rectangle (x, y, l, h) qui contient l'étoile filante et sa traîne, ou None."""
    if st is None:
        return None
    x, y, _k = st
    return (int(x) - 96, int(y) - 42, 108, 52)


def draw_shooting(qp, st):
    x, y, k = st
    sg = QLinearGradient(QPointF(x, y), QPointF(x - 90, y - 36))
    sg.setColorAt(0.0, QColor(255, 255, 255, int(190 * (1 - k))))
    sg.setColorAt(1.0, QColor(200, 180, 255, 0))
    qp.setPen(QPen(QBrush(sg), 1.4, Qt.SolidLine, Qt.RoundCap))
    qp.drawLine(QPointF(x, y), QPointF(x - 90, y - 36))


def draw_orbit_rings(qp, geo, n: int, color):
    """Les anneaux d'Orbit (1 à 3 selon le nombre d'apps), inclinés."""
    qp.save()
    qp.translate(geo["cx"], geo["cy"])
    qp.rotate(math.degrees(ORBIT_TILT))
    qp.setBrush(Qt.NoBrush)
    for k in range(max(1, min(3, n))):
        rp = QPen(color, 1)
        if k == 1:
            rp.setStyle(Qt.DotLine)
        qp.setPen(rp)
        qp.drawEllipse(QPointF(0.0, 0.0), geo["rx"][k], geo["rx"][k] * ORBIT_Q)
    qp.restore()


def draw_sat(qp, x: float, y: float, depth: float, acc, selected: bool):
    """Une petite app en orbite dans le fond des pages : un point lumineux à sa couleur."""
    k = 0.55 + 0.45 * (depth + 1) / 2
    r = 3.0 * (1.45 if selected else 1.0) * (0.8 + 0.2 * (depth + 1) / 2)
    g = QRadialGradient(QPointF(x, y), r * 4.6)
    g.setColorAt(0.0, QColor(*acc, int(150 * k * (1.0 if selected else 0.7))))
    g.setColorAt(1.0, QColor(*acc, 0))
    qp.setPen(Qt.NoPen)
    qp.setBrush(g)
    qp.drawEllipse(QPointF(x, y), r * 4.6, r * 4.6)
    qp.setBrush(QColor(255, 255, 255, int(225 * k)))
    qp.drawEllipse(QPointF(x, y), r, r)


SAT_RECT = 44                         # côté du carré à redessiner autour d'un point en orbite
# deux petits anneaux autour du nom : (rayon, secondes par tour, départ, alpha)
ELECTRONS = ((150.0, 14.0, 0.4, 66), (196.0, 23.0, 2.3, 41))
ELECTRON_FLAT = 0.36
ELECTRON_TILT = ORBIT_TILT * 1.6


def orbit_electrons(geo: dict, t: float):
    """Positions (x, y), dans la page, des deux petites lumières qui tournent autour du nom."""
    c, s = math.cos(ELECTRON_TILT), math.sin(ELECTRON_TILT)
    out = []
    for rx, per, off, _a in ELECTRONS:
        ang = off + 2 * math.pi * t / per
        ex, ey = rx * math.cos(ang), rx * ELECTRON_FLAT * math.sin(ang)
        out.append((geo["cx"] + ex * c - ey * s, geo["cy"] + ex * s + ey * c))
    return out


def planet_rect(x: float, y: float, base: float):
    """Rectangle (x, y, l, h) à redessiner pour une app : halo, anneau de sélection, nom et phrase."""
    half = max(2.9 * base, 150.0)
    top, bottom = 2.9 * base, max(2.9 * base, base + 60.0)
    return (x - half, y - top, 2 * half, top + bottom)


# --- entrée dans une app : le zoom d'Orbit, puis la page qui arrive (0 -> 1 sur ORBIT_ENTER_MS) ---
ORBIT_ENTER_MS = 640


def enter_zoom(k: float) -> float:
    """Grossissement de la scène d'Orbit autour de l'app cliquée (k : 0 -> 1)."""
    k = max(0.0, min(1.0, k))
    return 1.0 + 1.7 * k * k


def enter_fade(k: float) -> float:
    """Opacité de la scène d'Orbit pendant le zoom."""
    k = max(0.0, min(1.0, k))
    return max(0.0, 1.0 - k ** 1.4)


def warp_zoom(v: float) -> float:
    """L'espace file vers l'avant puis se réinstalle : 1 -> ~1,8 -> 1 (v : 0 -> 1)."""
    v = max(0.0, min(1.0, v))
    return 1.0 + 0.8 * math.sin(math.pi * v) ** 1.6


def warp_flash(v: float) -> float:
    """Intensité de l'éclat de couleur de l'app, maximale à l'arrivée sur la page."""
    v = max(0.0, min(1.0, v))
    return 0.42 * math.sin(math.pi * v) ** 2


WORD_SHEAR = math.tan(math.radians(10.0))     # inclinaison commune au monogramme et au lettrage

# --- monogramme SpaceRace : lignes droites et coupes à 45°, penché de 10° (carré de 200) ---
SR_PATHS = (
    ((82, 36), (44, 36), (26, 54), (26, 82), (44, 100), (84, 100), (102, 118), (102, 146),
     (84, 164), (26, 164)),
    ((102, 118), (102, 36), (136, 36), (154, 54), (154, 82), (136, 100), (102, 100)),
    ((124, 100), (158, 164)),
)
SR_WIDTH = 18.0
SR_CAR_SPEED = 62.0                     # unités du monogramme par seconde
SR_ICON_SCALE = 0.72                    # taille du monogramme dans son rond (1 = plein)
SR_ICON_DASHES = True                   # fins traits en pointillé au centre des lettres


def sr_sheared(p):
    return [(x + (100 - y) * WORD_SHEAR, y) for x, y in p]


def _plen(p) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(p, p[1:]))


def lap_schedule(paths=SR_PATHS, v: float = SR_CAR_SPEED):
    """Tour de piste de la voiture : ([(chemin, début, fin)], durée totale en secondes)."""
    out, t = [], 0.4
    for p in paths:
        d = _plen(p) / v
        out.append((p, t, t + d))
        t += d + 0.45
    return out, t + 1.0


SR_LAP, SR_LAP_T = lap_schedule()


def car_state(t: float, lap=None, total=None):
    """(x, y, cap en radians, opacité) de la voiture à l'instant t dans le repère non incliné, ou None."""
    lap = SR_LAP if lap is None else lap
    total = SR_LAP_T if total is None else total
    tt = t % total
    for p, s, e in lap:
        if tt < s or tt > e:
            continue
        d = (tt - s) / (e - s) * _plen(p)
        for a, b in zip(p, p[1:]):
            seg = math.hypot(b[0] - a[0], b[1] - a[1])
            if d <= seg:
                f = d / seg if seg else 0.0
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f,
                        math.atan2(b[1] - a[1], b[0] - a[0]),
                        max(0.0, min(1.0, (tt - s) / 0.22, (e - tt) / 0.22)))
            d -= seg
    return None


# --- silhouette GT3 vue de dessus (nez vers +x, ~32 de long), générique : aucune marque ---
# Les contours sont des polygones de contrôle lissés : la courbe part du milieu de chaque côté et
# prend chaque sommet comme point de contrôle.
CAR_BODY_HALF = ((15.8, 0.0), (15.2, 3.2), (12.8, 5.8), (10.2, 7.4), (6.8, 7.0), (4.0, 5.5),
                 (1.0, 5.2), (-2.0, 5.9), (-4.8, 8.1), (-8.6, 8.3), (-12.2, 7.5), (-14.4, 5.3),
                 (-15.0, 0.0))                       # moitié droite, du nez à la queue
CAR_GLASS_HALF = ((6.3, 0.0), (5.2, 3.3), (1.0, 3.9), (-3.0, 3.8), (-5.6, 2.8), (-6.4, 0.0))
CAR_ROOF_HALF = ((4.1, 0.0), (3.1, 2.4), (0.0, 2.7), (-3.4, 2.4), (-4.4, 0.0))
CAR_DECK_HALF = ((-6.2, 0.0), (-6.2, 3.2), (-12.6, 3.9), (-12.8, 0.0))     # capot moteur
CAR_WHEELS = ((9.3, 6.9, 4.8, 2.4), (9.3, -6.9, 4.8, 2.4),                  # x, y, long., larg.
              (-8.2, 7.6, 5.6, 3.2), (-8.2, -7.6, 5.6, 3.2))
CAR_WING = (-16.6, -14.1, 8.2)           # x arrière, x avant, demi-envergure
CAR_MOUNT = (-14.2, -12.6, 3.3)          # patins de l'aileron : x0, x1, |y|
CAR_SPLITTER = (15.0, 16.8, 6.2)         # x0, x1, demi-largeur
CAR_VENT = (9.2, 12.6, 1.0, 1.8)         # x0, x1, y0, y1 (des deux côtés du capot)
CAR_MIRROR = (3.0, 5.9, 1.5, 1.0)        # x, |y|, long., larg.


def car_outline(half):
    """Contour fermé complet à partir de la moitié droite (y > 0), du nez vers la queue."""
    return list(half) + [(x, -y) for x, y in reversed(half[1:-1])]


def smooth_path(pts):
    from PySide6.QtGui import QPainterPath
    n = len(pts)
    mid = lambda a, b: QPointF((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    path = QPainterPath()
    path.moveTo(mid(pts[-1], pts[0]))
    for i in range(n):
        path.quadTo(QPointF(*pts[i]), mid(pts[i], pts[(i + 1) % n]))
    path.closeSubpath()
    return path


_CAR_PARTS = None


def _car_parts():
    """Formes de la voiture, construites une fois."""
    global _CAR_PARTS
    if _CAR_PARTS is None:
        from PySide6.QtGui import QPolygonF
        _CAR_PARTS = {
            "body": smooth_path(car_outline(CAR_BODY_HALF)),
            "glass": smooth_path(car_outline(CAR_GLASS_HALF)),
            "roof": smooth_path(car_outline(CAR_ROOF_HALF)),
            "deck": QPolygonF([QPointF(x, y) for x, y in car_outline(CAR_DECK_HALF)]),
        }
    return _CAR_PARTS


def draw_car(qp, alpha: float = 1.0, accent=(139, 70, 214)):
    parts = _car_parts()
    dark, body = QColor(20, 18, 31), QColor(230, 218, 255)
    qp.save()
    qp.setOpacity(qp.opacity() * alpha)
    qp.setPen(Qt.NoPen)
    qp.setBrush(QColor(7, 7, 12))
    for cx, cy, ln, wd in CAR_WHEELS:
        qp.drawRoundedRect(QRectF(cx - ln / 2, cy - wd / 2, ln, wd), 0.6, 0.6)
    xb, xf, hw = CAR_WING
    qp.setBrush(dark)
    for s in (1, -1):
        qp.drawRect(QRectF(CAR_MOUNT[0], s * CAR_MOUNT[2] - 0.4, CAR_MOUNT[1] - CAR_MOUNT[0], 0.8))
    qp.setBrush(QColor(*accent))
    qp.drawRect(QRectF(xb, -hw, xf - xb, 2 * hw))
    qp.setBrush(dark)
    for s in (1, -1):
        qp.drawRect(QRectF(xb - 0.4, s * hw - 0.5, xf - xb + 0.8, 1.0))
    sx0, sx1, sh = CAR_SPLITTER
    qp.drawRoundedRect(QRectF(sx0, -sh, sx1 - sx0, 2 * sh), 0.4, 0.4)
    qp.setBrush(body)
    qp.drawPath(parts["body"])
    qp.setBrush(QColor(199, 180, 240))
    qp.drawPolygon(parts["deck"])
    qp.setBrush(QColor(42, 36, 64))
    x0, x1, y0, y1 = CAR_VENT
    for s in (1, -1):
        qp.drawRect(QRectF(x0, min(s * y0, s * y1), x1 - x0, abs(y1 - y0)))
    qp.setBrush(dark)
    qp.drawPath(parts["glass"])
    qp.setBrush(body)
    qp.drawPath(parts["roof"])
    qp.setBrush(QColor(*accent))
    qp.drawRect(QRectF(-14.6, -0.55, 29.6, 1.1))
    mx, my, ml, mw = CAR_MIRROR
    for s in (1, -1):
        qp.setBrush(body)
        qp.drawRect(QRectF(mx - ml / 2, s * my - mw / 2, ml, mw))
        qp.setBrush(QColor(255, 255, 255))
        qp.drawEllipse(QPointF(13.4, s * 3.3), 1.2, 0.6)
        qp.setBrush(QColor(255, 90, 120))
        qp.drawRect(QRectF(-14.6, s * 4.2 - 0.7, 0.8, 1.4))
    qp.restore()


_SR_QPATHS = None


def _sr_qpaths():
    """Les trois tracés du monogramme (penchés), construits une fois."""
    global _SR_QPATHS
    if _SR_QPATHS is None:
        from PySide6.QtGui import QPainterPath
        out = []
        for p in SR_PATHS:
            pts = sr_sheared(p)
            path = QPainterPath()
            path.moveTo(QPointF(*pts[0]))
            for x, y in pts[1:]:
                path.lineTo(QPointF(x, y))
            out.append(path)
        _SR_QPATHS = out
    return _SR_QPATHS


def draw_sr_mark(qp, cx: float, cy: float, scale: float, t: float = 0.0, animate: bool = False,
                 dashes: bool = False):
    """Monogramme SR, violet de la base. Option : la voiture GT3 qui roule sur les lettres."""
    qp.save()
    qp.translate(cx, cy)
    qp.scale(scale, scale)
    qp.translate(-90.0, -100.0)
    g = QLinearGradient(20.0, 30.0, 170.0, 170.0)
    g.setColorAt(0, QColor(176, 125, 244))
    g.setColorAt(1, QColor(107, 47, 186))
    pen = QPen(QBrush(g), SR_WIDTH, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin)
    pen.setMiterLimit(4)
    dpen = QPen(QColor(12, 12, 18, 140), 2.3, Qt.CustomDashLine)
    dpen.setDashPattern([5.0 / 2.3, 8.5 / 2.3])
    dpen.setJoinStyle(Qt.MiterJoin)
    qp.setBrush(Qt.NoBrush)
    for path in _sr_qpaths():
        qp.setPen(pen)
        qp.drawPath(path)
        if dashes:
            qp.setPen(dpen)
            qp.drawPath(path)
    if animate:
        car = car_state(t)
        if car is not None:
            x, y, ang, a = car
            qp.translate(x + (100 - y) * WORD_SHEAR, y)
            qp.rotate(math.degrees(math.atan2(math.sin(ang), math.cos(ang) - WORD_SHEAR * math.sin(ang))))
            qp.scale(0.9, 0.9)
            draw_car(qp, a)
    qp.restore()


# --- Luminescent : une impulsion de lumière descend le « L », puis son point s'allume ---
def _lum_polyline():
    pts = [(40.0, 24.0), (40.0, 88.0)]
    for i in range(1, 9):                      # le coin arrondi (Bézier quadratique 40,88 -> 56,104)
        u = i / 8.0
        pts.append(((1 - u) ** 2 * 40 + 2 * (1 - u) * u * 40 + u * u * 56,
                    (1 - u) ** 2 * 88 + 2 * (1 - u) * u * 104 + u * u * 104))
    pts.append((96.0, 104.0))
    return pts


LUM_POLY = _lum_polyline()
LUM_CUM = [0.0]
for _a, _b in zip(LUM_POLY, LUM_POLY[1:]):
    LUM_CUM.append(LUM_CUM[-1] + math.hypot(_b[0] - _a[0], _b[1] - _a[1]))
LUM_LEN = LUM_CUM[-1]
LUM_CYCLE = 6.4                                # secondes entre deux impulsions
LUM_RUN_AT, LUM_RUN_DUR, LUM_FLASH_DUR = 0.7, 1.5, 0.9
LUM_GLOW = ((110, 168, 255), (64, 208, 190), (150, 140, 255))      # azur, turquoise, violet doux


def lum_point_at(d: float):
    """Point du « L » à la distance d du haut (bornée au tracé)."""
    d = max(0.0, min(LUM_LEN, d))
    for i in range(1, len(LUM_CUM)):
        if d <= LUM_CUM[i]:
            seg = LUM_CUM[i] - LUM_CUM[i - 1]
            f = (d - LUM_CUM[i - 1]) / seg if seg else 0.0
            a, b = LUM_POLY[i - 1], LUM_POLY[i]
            return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
    return LUM_POLY[-1]


def lum_light(t: float):
    """(avancement 0..1 de l'impulsion ou None, éclat du point 1..0) à l'instant t."""
    tt = t % LUM_CYCLE
    prog = None
    flash = 0.0
    if LUM_RUN_AT <= tt <= LUM_RUN_AT + LUM_RUN_DUR:
        prog = 0.5 - 0.5 * math.cos(math.pi * (tt - LUM_RUN_AT) / LUM_RUN_DUR)
    t_flash = LUM_RUN_AT + LUM_RUN_DUR + 0.12
    if t_flash <= tt <= t_flash + LUM_FLASH_DUR:
        flash = 1.0 - (tt - t_flash) / LUM_FLASH_DUR
    return prog, flash


def lum_glow_color(t: float, period: float = 18.0):
    """Teinte de la lueur de Luminescent : elle glisse doucement d'azur à turquoise puis violet."""
    k = (t % period) / period * len(LUM_GLOW)
    i = int(k) % len(LUM_GLOW)
    f = k - int(k)
    f = f * f * (3 - 2 * f)
    a, b = LUM_GLOW[i], LUM_GLOW[(i + 1) % len(LUM_GLOW)]
    return tuple(int(round(a[j] + (b[j] - a[j]) * f)) for j in range(3))


def draw_lum_mark(qp, cx: float, cy: float, scale: float, t: float = 0.0, animate: bool = False):
    """Le « L » de Luminescent : un ruban et son point. Animé : une impulsion de lumière descend
    le ruban, puis le point s'allume ; entre deux, il respire comme une LED."""
    from PySide6.QtGui import QPainterPath
    qp.save()
    qp.translate(cx, cy)
    qp.scale(scale, scale)
    qp.translate(-68.0, -64.0)
    g = QLinearGradient(32.0, 112.0, 104.0, 16.0)
    g.setColorAt(0.0, QColor("#8FE3DA"))
    g.setColorAt(0.55, QColor("#7F8BEA"))
    g.setColorAt(1.0, QColor("#C3A6F0"))
    path = QPainterPath()
    path.moveTo(40.0, 24.0)
    path.lineTo(40.0, 88.0)
    path.quadTo(40.0, 104.0, 56.0, 104.0)
    path.lineTo(96.0, 104.0)
    qp.setBrush(Qt.NoBrush)
    qp.setPen(QPen(QBrush(g), 16.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    qp.drawPath(path)
    dot = QPointF(92.0, 40.0)
    if animate:                                # le point respire (halo doux)
        breath = 0.5 + 0.5 * math.sin(t * 1.9)
        hr = 16.0 + 3.0 * breath
        hg = QRadialGradient(dot, hr)
        hg.setColorAt(0.0, QColor(195, 166, 240, int(95 + 40 * breath)))
        hg.setColorAt(1.0, QColor(195, 166, 240, 0))
        qp.setPen(Qt.NoPen)
        qp.setBrush(hg)
        qp.drawEllipse(dot, hr, hr)
    qp.setPen(Qt.NoPen)
    qp.setBrush(QBrush(g))
    qp.drawEllipse(dot, 10.0, 10.0)
    if animate:
        prog, flash = lum_light(t)
        if prog is not None:                   # l'impulsion : une tête blanche et sa traîne
            env = max(0.0, min(1.0, prog / 0.1, (1.0 - prog) / 0.12))
            d = prog * LUM_LEN
            pts = [lum_point_at(d - i * 3.4) for i in range(11)]
            qp.setBrush(Qt.NoBrush)
            for i in range(10):
                a = (1.0 - i / 10.0) ** 1.5 * env
                qp.setPen(QPen(QColor(232, 255, 252, int(210 * a)), 9.0 * (1.0 - i / 22.0),
                               Qt.SolidLine, Qt.RoundCap))
                qp.drawLine(QPointF(*pts[i + 1]), QPointF(*pts[i]))
            head = QPointF(*pts[0])
            hg = QRadialGradient(head, 22.0)
            hg.setColorAt(0.0, QColor(255, 255, 255, int(205 * env)))
            hg.setColorAt(0.4, QColor(150, 230, 255, int(80 * env)))
            hg.setColorAt(1.0, QColor(150, 230, 255, 0))
            qp.setPen(Qt.NoPen)
            qp.setBrush(hg)
            qp.drawEllipse(head, 22.0, 22.0)
        if flash > 0.0:                        # le point s'allume : un éclat et une onde
            rr = 10.0 + 20.0 * (1.0 - flash)
            qp.setBrush(Qt.NoBrush)
            qp.setPen(QPen(QColor(200, 235, 255, int(200 * flash)), 2.4))
            qp.drawEllipse(dot, rr, rr)
            qp.setPen(Qt.NoPen)
            qp.setBrush(QColor(255, 255, 255, int(150 * flash)))
            qp.drawEllipse(dot, 10.0, 10.0)
    qp.restore()


# --- lettrage tracé d'Orbit : mêmes coupes à 45° que le monogramme (cases de 6 x 10) ---
def _g(*strokes):
    return tuple(strokes)


GLYPHS = {
    "O": _g((((1.5, 0), (4.5, 0), (6, 1.5), (6, 8.5), (4.5, 10), (1.5, 10), (0, 8.5), (0, 1.5)), True)),
    "R": _g((((0, 10), (0, 0), (4.5, 0), (6, 1.5), (6, 3.5), (4.5, 5), (0, 5)), False),
            (((3, 5), (6, 10)), False)),
    "B": _g((((0, 10), (0, 0), (4.5, 0), (6, 1.5), (6, 3.5), (4.5, 5), (0, 5)), False),
            (((4.5, 5), (6, 6.5), (6, 8.5), (4.5, 10), (0, 10)), False)),
    "I": _g((((0, 0), (0, 10)), False)),
    "T": _g((((0, 0), (6, 0)), False), (((3, 0), (3, 10)), False)),
    "S": _g((((6, 0), (1.5, 0), (0, 1.5), (0, 3.5), (1.5, 5), (4.5, 5), (6, 6.5), (6, 8.5),
              (4.5, 10), (0, 10)), False)),
    "P": _g((((0, 10), (0, 0), (4.5, 0), (6, 1.5), (6, 3.5), (4.5, 5), (0, 5)), False)),
    "A": _g((((0, 10), (0, 2), (2, 0), (4, 0), (6, 2), (6, 10)), False), (((0, 6), (6, 6)), False)),
    "C": _g((((6, 0), (1.5, 0), (0, 1.5), (0, 8.5), (1.5, 10), (6, 10)), False)),
    "E": _g((((6, 0), (0, 0), (0, 10), (6, 10)), False), (((0, 5), (4.5, 5)), False)),
    "L": _g((((0, 0), (0, 10), (6, 10)), False)),
    "U": _g((((0, 0), (0, 8.5), (1.5, 10), (4.5, 10), (6, 8.5), (6, 0)), False)),
    "M": _g((((0, 10), (0, 0), (3, 4), (6, 0), (6, 10)), False)),
    "N": _g((((0, 10), (0, 0), (6, 10), (6, 0)), False)),
}
GLYPH_ADV = {"I": 0.0}                    # « I » n'est qu'un trait ; les autres lettres font 6
GLYPH_GAP = 4.2


def word_width(text: str, gap: float = GLYPH_GAP) -> float:
    """Largeur du mot en cases (hauteur 10), inclinaison comprise."""
    ch = [c for c in text.upper() if c in GLYPHS]
    return sum(GLYPH_ADV.get(c, 6.0) + gap for c in ch) - gap + 10 * WORD_SHEAR if ch else 0.0


def draw_word(qp, text: str, cx: float, cy: float, h: float, brush, glow=None,
              gap: float = GLYPH_GAP):
    """Mot en lettres tracées, centré sur (cx, cy), de hauteur h. glow = (r, g, b) pour un halo."""
    from PySide6.QtGui import QPainterPath
    s = h / 10.0
    x = cx - word_width(text, gap) * s / 2
    paths = []
    for ch in text.upper():
        if ch not in GLYPHS:
            continue
        for pts, closed in GLYPHS[ch]:
            path = QPainterPath()
            for i, (px, py) in enumerate(pts):
                X, Y = x + (px + (10 - py) * WORD_SHEAR) * s, cy - h / 2 + py * s
                if i == 0:
                    path.moveTo(X, Y)
                else:
                    path.lineTo(X, Y)
            if closed:
                path.closeSubpath()
            paths.append(path)
        x += (GLYPH_ADV.get(ch, 6.0) + gap) * s
    qp.save()
    qp.setBrush(Qt.NoBrush)
    if glow is not None:                      # halo : trois passes de plus en plus larges et diffuses
        for extra, a in ((16.0, 22), (9.0, 38), (4.0, 60)):
            qp.setPen(QPen(QColor(*glow, a), 1.9 * s + extra, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            for p in paths:
                qp.drawPath(p)
    pen = QPen(brush, 1.9 * s, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin)
    pen.setMiterLimit(4)
    qp.setPen(pen)
    for p in paths:
        qp.drawPath(p)
    qp.restore()


_GT_FONTS = {}


def gt_font(px: float, weight=QFont.Weight.DemiBold, spacing: float = 2.0) -> QFont:
    """Police des libellés d'Orbit : Bahnschrift (la DIN de Windows), à défaut Segoe UI.
    Mise en cache : on la redemande à chaque image."""
    key = (int(round(px)), str(weight), spacing)
    f = _GT_FONTS.get(key)
    if f is None:
        f = QFont("Bahnschrift")
        f.setFamilies(["Bahnschrift", "Segoe UI Semibold", "Segoe UI"])
        f.setPixelSize(key[0])
        f.setWeight(weight)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
        if len(_GT_FONTS) < 64:
            _GT_FONTS[key] = f
    return f


def launch_target(target: str) -> bool:
    """Ouvre un programme, un raccourci ou un lien web avec les moyens du système."""
    t = (target or "").strip().strip('"')
    if not t:
        return False
    if t.lower().startswith(("http://", "https://")):
        return bool(QDesktopServices.openUrl(QUrl(t)))
    if sys.platform == "win32":
        os.startfile(t)
        return True
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(t)))


class ZoomInEffect(QGraphicsEffect):
    """Arrivée d'une page « en zoom » : elle grossit de 90 % à 100 % en s'éclaircissant.
    En cas de souci d'affichage, elle se dessine normalement (jamais de page vide)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.k = 0.0                    # 0 -> 1
        self.failed = False

    def set_progress(self, k):
        self.k = max(0.0, min(1.0, float(k)))
        self.update()

    def draw(self, painter):
        if self.failed:
            self.drawSource(painter)
            return
        saved = False
        try:
            pm, off = self.sourcePixmap(Qt.LogicalCoordinates)
            if pm.isNull():
                return
            size = pm.deviceIndependentSize()
            w, h = size.width(), size.height()
            s = 0.9 + 0.1 * self.k
            painter.save()
            saved = True
            painter.setOpacity(painter.opacity() * self.k)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.translate(off.x() + w / 2, off.y() + h / 2)
            painter.scale(s, s)
            painter.drawPixmap(QPointF(-w / 2, -h / 2), pm)
            painter.restore()
            saved = False
        except Exception as exc:
            if saved:
                painter.restore()
            self.failed = True
            LOG.warning("Zoom d'arrivée : dessin impossible (%s), fondu simple", exc)
            self.drawSource(painter)


class AppTab(QPushButton):
    """Onglet d'une app de la barre de titre : l'onglet choisi a un halo qui respire et un
    liseré lumineux dans la couleur de son app."""

    def __init__(self, text, accent, parent=None):
        super().__init__(text, parent)
        self.accent = accent
        Ambient.get().add(self, lambda w: w.rect() if w.isChecked() else QRect())

    def paintEvent(self, ev):
        on = self.isChecked()
        if on:
            k = (0.7 + 0.3 * math.sin(Ambient.now() * 1.7)) if Ambient.get().enabled else 0.85
            r = QRectF(self.rect())
            qp = QPainter(self)
            qp.setRenderHint(QPainter.Antialiasing)
            g = QRadialGradient(QPointF(r.center().x(), r.bottom() + r.height() * 0.3), r.width() * 0.62)
            g.setColorAt(0, QColor(*self.accent, int(125 * k)))
            g.setColorAt(1, QColor(*self.accent, 0))
            qp.setPen(Qt.NoPen)
            qp.setBrush(g)
            qp.drawRoundedRect(r, 10, 10)
            qp.end()
        super().paintEvent(ev)
        if on:
            r = QRectF(self.rect())
            qp = QPainter(self)
            qp.setRenderHint(QPainter.Antialiasing)
            ln = QLinearGradient(r.left() + r.width() * 0.2, 0, r.right() - r.width() * 0.2, 0)
            ln.setColorAt(0, QColor(*self.accent, 0))
            ln.setColorAt(0.5, QColor(*self.accent, 235))
            ln.setColorAt(1, QColor(*self.accent, 0))
            qp.setPen(Qt.NoPen)
            qp.setBrush(ln)
            qp.drawRoundedRect(QRectF(r.left() + r.width() * 0.2, r.bottom() - 4, r.width() * 0.6, 2), 1, 1)
            qp.end()


class TagEdit(QLineEdit):
    """Champ de la phrase d'accroche : Échap annule, Entrée valide."""
    cancelled = Signal()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        super().keyPressEvent(e)


class AddAppDialog(QDialog):
    """Ajoute une app à Orbit : un nom et un programme, un raccourci ou un lien."""

    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle(tr("Ajouter une app à Orbit"))
        self.setMinimumWidth(540)
        self.result_app = None
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Discord")
        self.target = QLineEdit()
        self.target.setPlaceholderText(tr("Programme (.exe), raccourci ou lien https://…"))
        browse = QPushButton(tr("Parcourir…"))
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.target, 1)
        row.addWidget(browse)
        form.addRow(tr("Nom"), self.name)
        form.addRow(tr("Programme ou lien"), row)
        lay.addLayout(form)
        self.msg = QLabel("")
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        win.themed(self)

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Choisir un programme"), "",
                                              "Programmes (*.exe *.lnk *.bat *.cmd);;*")
        if path:
            self.target.setText(path)
            if not self.name.text().strip():
                self.name.setText(Path(path).stem)

    def _ok(self):
        name, target = self.name.text().strip(), self.target.text().strip().strip('"')
        if not name or not target:
            self.msg.setText(tr("Il faut un nom et un programme ou un lien."))
            return
        self.result_app = {"name": name[:22], "target": target}
        self.accept()


class OrbitPage(QWidget):
    """La page Orbit : le nom au centre, tes apps qui gravitent autour. Clic sur une app = y entrer
    (clic droit sur une app ajoutée = la retirer) ; clic sur la phrase sous le nom = la modifier.

    Pour rester fluide : tout ce qui ne bouge pas (anneaux, lueur, nom) est dessiné une fois dans
    une image ; à chaque pas d'animation on ne redessine que les petits rectangles qui bougent
    (apps, deux lumières autour du nom, étoile filante)."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("orbitView")
        self.setMouseTracking(True)
        self.hover = None             # id de l'app survolée
        self.hover_tag = False
        self.pulses = {}              # id -> instant du clic (onde qui s'étend)
        self._items = []              # (entrée, x, y, rayon) du dernier dessin
        self._tag_rect = QRectF()
        self._icons = {}
        self._editing = False
        self._static = None           # (clé, image) des éléments fixes
        self._prev_star = None
        self.zoom_pt = None           # entrée dans une app : point cliqué, avancement et app
        self.zoom_k = 0.0
        self.zoom_id = None
        self._tag_font = mono_font(8.2, QFont.Weight.DemiBold, 3.6)
        self.add_btn = QPushButton(tr("+ Ajouter une app"), self)
        self.add_btn.setObjectName("flatBtn")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.setFocusPolicy(Qt.NoFocus)
        self.add_btn.clicked.connect(self.add_app)
        self.tag_edit = TagEdit(self)
        self.tag_edit.setMaxLength(48)
        self.tag_edit.setAlignment(Qt.AlignCenter)
        self.tag_edit.setFont(mono_font(9.0, QFont.Weight.Medium, 2.0))
        self.tag_edit.setStyleSheet("QLineEdit { background: rgba(255,255,255,0.08); border: none; "
                                    "border-radius: 8px; color: #ECEAF5; padding: 3px 12px; }")
        self.tag_edit.hide()
        self.tag_edit.editingFinished.connect(self._tag_done)
        self.tag_edit.cancelled.connect(self._tag_cancel)
        Ambient.get().add(self, self._ambient_region)   # fenêtre active seulement

    # --- données ---
    def tagline(self) -> str:
        t = str(self.win.cfg.data.get("orbit_tagline") or "").strip()
        return t or ORBIT_TAGLINE

    def entries(self):
        return self.win.orbit_entries()

    def base_radius(self, w: float, h: float) -> float:
        return 34.0 * min(1.0, max(0.75, min(w / 1100.0, h / 640.0)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.add_btn.adjustSize()
        self.add_btn.move(int((self.width() - self.add_btn.width()) / 2),
                          self.height() - self.add_btn.height() - 16)

    # --- animation : seulement les zones qui bougent ---
    def _ambient_region(self, _w):
        """À chaque pas (~30 images/s) : on signale les carrés autour de chaque app, des deux
        petites lumières et de l'étoile filante. Rien d'autre n'est redessiné."""
        if self.zoom_pt is not None:
            return QRect()               # l'entrée dans une app redessine tout elle-même
        t = Ambient.now()
        w, h = float(self.width()), float(self.height())
        geo = orbit_geometry(w, h)
        base = self.base_radius(w, h)
        ents = self.entries()
        for x, y, _d, _ring in orbit_positions(len(ents), geo, t):
            px, py, pw, ph = planet_rect(x, y, base)
            self.update(QRect(int(px) - 8, int(py) - 8, int(pw) + 16, int(ph) + 16))
        for ex, ey in orbit_electrons(geo, t):
            self.update(QRect(int(ex) - 26, int(ey) - 26, 52, 52))
        rc = shooting_rect(shooting_star(w, h, t))
        if self._prev_star is not None:
            self.update(QRect(*self._prev_star))
        if rc is not None:
            self.update(QRect(*rc))
        self._prev_star = rc
        return QRect()

    def set_zoom(self, pt, k: float, app_id=None):
        """Entrée dans une app : grossit la scène autour de pt (k : 0 -> 1). pt=None : normal."""
        self.zoom_pt = pt
        self.zoom_k = float(k)
        self.zoom_id = app_id
        self.update()

    # --- phrase d'accroche modifiable ---
    def edit_tagline(self):
        r = self._tag_rect
        cur = str(self.win.cfg.data.get("orbit_tagline") or "").strip() or ORBIT_TAGLINE
        self.tag_edit.setText(cur)
        w = int(max(300.0, r.width() + 70))
        self.tag_edit.setGeometry(int(r.center().x() - w / 2), int(r.center().y() - 16), w, 32)
        self._editing = True
        self.tag_edit.show()
        self.tag_edit.setFocus()
        self.tag_edit.selectAll()
        self.update()

    def _tag_done(self):
        if not self._editing:
            return
        self._editing = False
        txt = self.tag_edit.text().strip()[:48]
        self.tag_edit.hide()
        same = txt.lower() == ORBIT_TAGLINE.lower()
        self.win.cfg["orbit_tagline"] = "" if same or not txt else txt
        self.update()

    def _tag_cancel(self):
        self._editing = False
        self.tag_edit.hide()
        self.update()

    # --- actions ---
    def add_app(self):
        dlg = AddAppDialog(self.win)
        if dlg.exec() and dlg.result_app:
            self.win.orbit_add(dlg.result_app["name"], dlg.result_app["target"])
            self.update()

    def activate(self, entry, pos=None):
        self.pulses[entry["id"]] = Ambient.now()
        self.win.orbit_open(entry, pos)

    def _hit(self, x, y):
        """(entrée, x, y) de l'app sous la souris, ou None."""
        best, bd = None, 1e9
        for e, px, py, r in self._items:
            d = math.hypot(px - x, py - y)
            if d <= r * 1.3 and d < bd:
                best, bd = (e, px, py), d
        return best

    def mouseMoveEvent(self, ev):
        p = ev.position()
        hit = self._hit(p.x(), p.y())
        tag = hit is None and self._tag_rect.contains(p) and not self._editing
        hid = hit[0]["id"] if hit else None
        if hid != self.hover or tag != self.hover_tag:
            self.hover, self.hover_tag = hid, tag
            self.setCursor(Qt.PointingHandCursor if (hit or tag) else Qt.ArrowCursor)
            self.setToolTip(tr("Clique pour modifier la phrase") if tag else "")
            self.update()
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev):
        self.hover, self.hover_tag = None, False
        self.update()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev):
        if self.zoom_pt is not None:         # une entrée est en cours
            return
        p = ev.position()
        hit = self._hit(p.x(), p.y())
        if ev.button() == Qt.LeftButton:
            if hit is not None:
                self.activate(hit[0], QPointF(hit[1], hit[2]))
            elif self._tag_rect.contains(p) and not self._editing:
                self.edit_tagline()
        elif ev.button() == Qt.RightButton and hit is not None and "index" in hit[0]:
            from PySide6.QtWidgets import QMenu
            menu = QMenu(self)
            remove = menu.addAction(tr("Retirer d'Orbit"))
            if menu.exec(ev.globalPosition().toPoint()) is remove:
                self.win.orbit_remove(hit[0]["index"])
                self.update()
        super().mousePressEvent(ev)

    # --- dessin ---
    def _ext_pixmap(self, target: str, size: int):
        key = (target, size)
        if key not in self._icons:
            pm = None
            try:
                from PySide6.QtCore import QFileInfo
                from PySide6.QtWidgets import QFileIconProvider
                if not target.lower().startswith(("http://", "https://")) and Path(target).exists():
                    ic = QFileIconProvider().icon(QFileInfo(target))
                    if not ic.isNull():
                        pm = ic.pixmap(size, size)
            except Exception:
                pm = None
            self._icons[key] = pm
        return self._icons[key]

    def _static_layer(self, w: float, h: float, dpr: float, nrings: int):
        """Ce qui ne bouge pas, dessiné une seule fois : anneaux, lueur, petits anneaux, nom."""
        key = (int(w), int(h), dpr, nrings)
        if self._static is not None and self._static[0] == key:
            return self._static[1]
        pm = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        qp = QPainter(pm)
        qp.setRenderHint(QPainter.Antialiasing)
        geo = orbit_geometry(w, h)
        draw_orbit_rings(qp, geo, nrings, QColor(190, 170, 255, 33))
        self._draw_center_static(qp, geo)
        qp.end()
        self._static = (key, pm)
        return pm

    def _draw_center_static(self, qp, geo):
        cx, cy = geo["cx"], geo["cy"]
        g = QRadialGradient(QPointF(cx, cy), 230.0)
        g.setColorAt(0.0, QColor(170, 130, 255, 86))
        g.setColorAt(0.5, QColor(120, 80, 220, 26))
        g.setColorAt(1.0, QColor(120, 80, 220, 0))
        qp.setPen(Qt.NoPen)
        qp.setBrush(g)
        qp.drawEllipse(QPointF(cx, cy), 230.0, 230.0)
        for rx, _per, _off, a in ELECTRONS:            # les deux petits anneaux
            qp.save()
            qp.translate(cx, cy)
            qp.rotate(math.degrees(ELECTRON_TILT))
            qp.setBrush(Qt.NoBrush)
            qp.setPen(QPen(QColor(200, 180, 255, a), 1))
            qp.drawEllipse(QPointF(0.0, 0.0), rx, rx * ELECTRON_FLAT)
            qp.restore()
        tg = QLinearGradient(cx - 100, 0, cx + 100, 0)
        tg.setColorAt(0, QColor(255, 255, 255))
        tg.setColorAt(1, QColor(201, 184, 255))
        draw_word(qp, ORBIT_NAME, cx, cy - 8, 50.0, QBrush(tg), glow=(170, 130, 255))

    def _draw_electrons(self, qp, geo, t):
        qp.setPen(Qt.NoPen)
        for ex, ey in orbit_electrons(geo, t):
            eg = QRadialGradient(QPointF(ex, ey), 11.0)
            eg.setColorAt(0.0, QColor(255, 255, 255, 240))
            eg.setColorAt(0.35, QColor(190, 160, 255, 140))
            eg.setColorAt(1.0, QColor(190, 160, 255, 0))
            qp.setBrush(eg)
            qp.drawEllipse(QPointF(ex, ey), 11.0, 11.0)

    def _draw_tagline(self, qp, geo, draw: bool):
        """La phrase d'accroche (sa zone de clic se calcule même quand on ne la redessine pas)."""
        qp.setFont(self._tag_font)
        txt = self.tagline().upper()
        tw = qp.fontMetrics().horizontalAdvance(txt)
        rect = QRectF(geo["cx"] - tw / 2 - 14, geo["cy"] + 28, tw + 28, 22)
        self._tag_rect = rect
        if draw and not self._editing:
            if self.hover_tag:
                qp.setPen(Qt.NoPen)
                qp.setBrush(QColor(255, 255, 255, 20))
                qp.drawRoundedRect(rect, 8, 8)
            qp.setPen(QColor(185, 180, 208, 215 if self.hover_tag else 190))
            qp.drawText(rect, Qt.AlignCenter, txt)

    def _draw_planet(self, qp, e, x, y, depth, t, anim, base):
        s = 0.86 + 0.14 * (depth + 1) / 2
        r = base * s
        acc = e["accent"]
        sel = e["id"] == self.win.orbit_selected
        hov = e["id"] == self.hover
        qp.save()
        qp.translate(x, y)
        qp.setOpacity(qp.opacity() * (1.0 if (sel or hov) else 0.72 + 0.28 * (depth + 1) / 2))
        breath = (0.5 + 0.5 * math.sin(t * 1.6 + x * 0.01)) if anim else 0.5
        glow_a = (0.40 + 0.18 * breath) if sel else 0.34 if hov else 0.13
        rad = r * (2.9 if sel else 2.3)
        gacc = lum_glow_color(t) if (e["icon"] == "lum" and anim) else acc   # Luminescent : lueur qui change de teinte
        g = QRadialGradient(QPointF(0.0, 0.0), rad)
        g.setColorAt(0.0, QColor(*gacc, int(255 * glow_a)))
        g.setColorAt(1.0, QColor(*gacc, 0))
        qp.setPen(Qt.NoPen)
        qp.setBrush(g)
        qp.drawEllipse(QPointF(0.0, 0.0), rad, rad)
        body = QRadialGradient(QPointF(-r * 0.3, -r * 0.35), r * 1.5)
        body.setColorAt(0.0, QColor(34, 30, 58, 245))
        body.setColorAt(1.0, QColor(12, 11, 22, 245))
        qp.setBrush(body)
        qp.setPen(QPen(QColor(*acc, 242 if sel else 204 if hov else 107), 2.0 if sel else 1.4))
        qp.drawEllipse(QPointF(0.0, 0.0), r, r)
        qp.setBrush(Qt.NoBrush)
        if sel:                                   # sélection : anneau en pointillés qui tourne, et une lune
            dp = QPen(QColor(*acc, 140), 1.2, Qt.CustomDashLine)
            dp.setDashPattern([2.5, 5.0])
            dp.setDashOffset(-(t * 6.0 / 1.2) if anim else 0.0)
            qp.setPen(dp)
            qp.drawEllipse(QPointF(0.0, 0.0), r * 1.38, r * 1.38)
            ma = (t * 1.7) if anim else 0.8
            mx, my = r * 1.38 * math.cos(ma), r * 1.38 * math.sin(ma)
            mg = QRadialGradient(QPointF(mx, my), 9.0)
            mg.setColorAt(0.0, QColor(255, 255, 255, 240))
            mg.setColorAt(0.4, QColor(*acc, 150))
            mg.setColorAt(1.0, QColor(*acc, 0))
            qp.setPen(Qt.NoPen)
            qp.setBrush(mg)
            qp.drawEllipse(QPointF(mx, my), 9.0, 9.0)
        p0 = self.pulses.get(e["id"])
        if p0 is not None:                        # clic : une onde qui s'étend
            k = (Ambient.now() - p0) / 0.7
            if k > 1.0 or not anim:
                self.pulses.pop(e["id"], None)
            else:
                qp.setBrush(Qt.NoBrush)
                qp.setPen(QPen(QColor(*acc, int(178 * (1 - k))), 2.0))
                qp.drawEllipse(QPointF(0.0, 0.0), r * (1 + 1.3 * k), r * (1 + 1.3 * k))
        if e["icon"] == "lum":
            draw_lum_mark(qp, 0.0, 0.0, r / 76.0, t, animate=anim)
        elif e["icon"] == "sr":
            draw_sr_mark(qp, 0.0, 0.0, r / 100.0 * SR_ICON_SCALE, t, animate=anim, dashes=SR_ICON_DASHES)
        else:
            size = int(r * 1.15)
            pm = self._ext_pixmap(e.get("target", ""), size)
            if pm is not None:
                qp.drawPixmap(QPointF(-size / 2, -size / 2), pm)
            else:
                qp.setPen(QColor(*acc))
                qp.setFont(gt_font(r * 0.95, QFont.Weight.Bold, 0.0))
                qp.drawText(QRectF(-r, -r, 2 * r, 2 * r), Qt.AlignCenter, (e["name"][:1] or "?").upper())
        qp.restore()
        qp.save()                                 # le nom, sous l'app
        qp.setFont(gt_font(11.5 if sel else 11.0, QFont.Weight.Bold, 2.4))
        qp.setPen(QColor(255, 255, 255) if (sel or hov) else QColor(220, 214, 240, 210))
        qp.drawText(QRectF(x - 120, y + r + 10, 240, 18), Qt.AlignHCenter | Qt.AlignTop, e["name"].upper())
        if sel:
            qp.setPen(Qt.NoPen)
            qp.setBrush(QColor(*acc, 210))
            qp.drawRoundedRect(QRectF(x - 14, y + r + 31, 28, 2), 1, 1)
        if hov:
            qp.setFont(gt_font(10.5, QFont.Weight.Medium, 0.4))
            qp.setPen(QColor(185, 180, 208, 218))
            qp.drawText(QRectF(x - 150, y + r + 34, 300, 16), Qt.AlignHCenter | Qt.AlignTop, e["tag"])
        qp.restore()

    def paintEvent(self, ev):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        qp.setRenderHint(QPainter.TextAntialiasing)
        w, h = float(self.width()), float(self.height())
        anim = bool(Ambient.get().enabled)
        t = Ambient.now() if anim else 0.0
        geo = orbit_geometry(w, h)
        ents = self.entries()
        zoom = self.zoom_pt is not None
        zk = self.zoom_k
        rg = ev.region()
        if zoom:                                  # entrée dans une app : tout grossit autour du point cliqué
            qp.setRenderHint(QPainter.SmoothPixmapTransform)
            qp.translate(self.zoom_pt)
            z = enter_zoom(zk)
            qp.scale(z, z)
            qp.translate(-self.zoom_pt.x(), -self.zoom_pt.y())
            qp.setOpacity(enter_fade(zk))
            need = lambda x, y, rw, rh: True
        else:
            need = lambda x, y, rw, rh: rg.intersects(QRect(int(x), int(y), int(rw) + 1, int(rh) + 1))
        dpr = float(self.devicePixelRatioF() or 1.0)
        qp.drawPixmap(0, 0, self._static_layer(w, h, dpr, max(1, min(3, len(ents)))))
        if anim:
            st = shooting_star(w, h, t)
            if st is not None and need(*shooting_rect(st)):
                draw_shooting(qp, st)
        ex = orbit_electrons(geo, t)
        if any(need(x - 14, y - 14, 28, 28) for x, y in ex):
            self._draw_electrons(qp, geo, t)
        self._draw_tagline(qp, geo, need(self._tag_rect.x(), self._tag_rect.y(),
                                         self._tag_rect.width(), self._tag_rect.height()))
        base = self.base_radius(w, h)
        pos = orbit_positions(len(ents), geo, t)
        order = sorted(range(len(ents)), key=lambda i: pos[i][2])
        self._items = []
        for i in order:                           # du fond vers l'avant
            x, y, d, _ring = pos[i]
            r = base * (0.86 + 0.14 * (d + 1) / 2)
            self._items.append((ents[i], x, y, r))
            if not need(*planet_rect(x, y, base)):
                continue
            if zoom and ents[i]["id"] == self.zoom_id:
                qp.setOpacity(enter_fade(zk * 0.7))      # l'app cliquée reste visible un peu plus longtemps
            elif zoom:
                qp.setOpacity(enter_fade(zk))
            self._draw_planet(qp, ents[i], x, y, d, t, anim, base)
        qp.end()


class GlassRoot(QWidget):
    """Fond de la fenêtre : verre sombre, lueurs d'ambiance, champ d'étoiles (cosmos) et halo qui
    suit le curseur. Sur les pages des apps, le fond d'Orbit continue : anneaux, petites apps en
    orbite, étoiles qui scintillent, étoile filante rare.

    Pour rester fluide, le verre + les lueurs (+ anneaux) et les étoiles fixes sont dessinés une
    fois dans des images ; ensuite on ne redessine que les petits carrés qui bougent."""

    GLOW_R = 340

    def __init__(self, parent=None):
        super().__init__(parent)
        self.alpha = 255
        self.animated = True
        self.theme_from = None      # thème quitté pendant le fondu entre deux apps
        self.blend = 1.0            # avancement du fondu (1 = terminé)
        self.t0 = time.monotonic()
        self.cursor = None
        self.halo = True            # halo du curseur (coupé sur la page Orbit)
        self.all_twinkle = False    # page Orbit : toutes les étoiles scintillantes
        self.show_orbit = False     # pages des apps : anneaux et petites apps en orbite derrière
        self.sats = []              # [(couleur, sélectionnée)] : une petite app en orbite chacune
        self.warp = None            # entrée dans une app : {"c": (x, y), "acc": couleur, "v": 0..1}
        self._layers = {}
        self._sat_rects = []
        self._prev_star = None
        self._n = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        Ambient.get().add(self, self._ambient_region)

    def set_running(self, on: bool):
        if on and Ambient.get().enabled:
            if not self.timer.isActive():
                self.timer.start(125)
        else:
            self.timer.stop()

    def _ambient_region(self, w):
        """Le reflet sous la barre de titre, et (pages des apps) l'étoile filante quand il y en a une."""
        if self.show_orbit and self.warp is None:
            t = Ambient.now()
            rc = shooting_rect(shooting_star(float(w.width()), float(w.height()), t))
            if self._prev_star is not None:
                w.update(QRect(*self._prev_star))
            if rc is not None:
                w.update(QRect(*rc))
            self._prev_star = rc
        return QRect(0, 44, w.width(), 5)

    def _tick(self):
        """8 images/s : petites apps en orbite ; une fois sur deux, les étoiles qui scintillent."""
        if not Ambient.get().enabled or not self.isVisible() or self.warp is not None:
            return
        w, h = self.width(), self.height()
        if self.show_orbit and self.sats:
            pos = orbit_positions(len(self.sats), orbit_geometry(float(w), float(h)), Ambient.now())
            new = [QRect(int(x) - SAT_RECT // 2, int(y) - SAT_RECT // 2, SAT_RECT, SAT_RECT)
                   for x, y, _d, _r in pos]
            for rc in self._sat_rects + new:
                self.update(rc)
            self._sat_rects = new
        self._n += 1
        if self._n % 2 == 0:
            for s in STARS:
                if s[9] or (self.all_twinkle and s[4]):
                    self.update(QRect(int(s[0] * w) - 6, int(s[1] * h) - 6, 12, 12))

    def _glow_rect(self, p):
        from PySide6.QtCore import QRect
        r = self.GLOW_R
        return QRect(int(p.x() - r), int(p.y() - r), 2 * r, 2 * r)

    def set_cursor(self, pos):
        old = self.cursor
        self.cursor = pos
        if not self.halo:
            return
        if old is not None:
            self.update(self._glow_rect(old))
        if pos is not None:
            self.update(self._glow_rect(pos))

    def _layer(self, key, build):
        """Image mise en cache (quelques-unes au plus : changer de taille ou de thème les remplace)."""
        pm = self._layers.get(key)
        if pm is None:
            if len(self._layers) >= 6:
                self._layers.clear()
            pm = self._layers[key] = build()
        return pm

    def _new_pixmap(self, w, h, dpr):
        pm = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        return pm

    def _paint_glass(self, qp, er, r, radius, col, bg, rings: int):
        """Verre, deux lueurs et (pages des apps) anneaux d'Orbit, dans le rectangle arrondi."""
        from PySide6.QtGui import QPainterPath
        clip = QPainterPath()
        clip.addRoundedRect(r, radius, radius)
        qp.save()
        qp.setClipPath(clip)
        qp.setClipRect(er, Qt.IntersectClip)
        qp.setPen(Qt.NoPen)
        qp.fillRect(r, QColor(*bg))
        w, h = r.width(), r.height()
        for (cx, cy, c3, a, kk) in ((0.0, 0.0, (195, 160, 245), 30, 0.62),
                                    (1.0, 1.0, (120, 100, 235), 26, 0.70)):
            g = QRadialGradient(QPointF(w * cx, h * cy), max(w, h) * kk)
            g.setColorAt(0, col(*c3, a))
            g.setColorAt(1, col(*c3, 0))
            qp.setBrush(g)
            qp.drawRect(r)
        if rings:
            draw_orbit_rings(qp, orbit_geometry(w, h), rings, col(195, 160, 245, 22))
        qp.restore()

    def paintEvent(self, ev):
        from PySide6.QtGui import QPainterPath
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        new, old, k = THEME, self.theme_from, self.blend
        fade = old is not None and old is not new and k < 1.0

        def col(r, g, b, a=255):
            """Couleur d'interface ; pendant un changement d'app, mélange des deux thèmes."""
            c = new.rgba(r, g, b, a)
            if fade:
                c = mix_rgba(old.rgba(r, g, b, a), c, k)
            return QColor(*c)

        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 0 if self.window().isMaximized() else 12
        w, h = r.width(), r.height()
        er, rg = ev.rect(), ev.region()
        anim = bool(Ambient.get().enabled)
        t = Ambient.now()
        rings = max(1, min(3, len(self.sats))) if self.show_orbit else 0
        warp = self.warp
        zoom = None
        if warp is not None:
            zoom = (warp["c"][0], warp["c"][1], warp_zoom(warp["v"]))
        if fade:                                   # fondu entre deux apps : dessin direct (240 ms)
            bg = mix_rgba((*old.bg, self.alpha), (*new.bg, self.alpha), k)
            self._paint_glass(qp, er, r, radius, col, bg, rings)
            qp.setClipRect(er)
            qp.setPen(Qt.NoPen)
            draw_stars(qp, er, w, h, col, t, anim, self.all_twinkle, "all", zoom)
        else:
            dpr = float(self.devicePixelRatioF() or 1.0)
            size = (int(w), int(h), dpr)

            def build_glass():
                pm = self._new_pixmap(w, h, dpr)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing)
                self._paint_glass(p, QRect(0, 0, int(w) + 1, int(h) + 1), r, radius, col,
                                  (*new.bg, self.alpha), rings)
                p.end()
                return pm
            qp.setClipRegion(rg)
            qp.drawPixmap(0, 0, self._layer(("glass", size, new.name, self.alpha, radius, rings),
                                            build_glass))
            qp.setPen(Qt.NoPen)
            if zoom is None:
                def build_stars():
                    pm = self._new_pixmap(w, h, dpr)
                    p = QPainter(pm)
                    p.setRenderHint(QPainter.Antialiasing)
                    draw_stars(p, QRect(0, 0, int(w) + 1, int(h) + 1), w, h, col, 0.0, False,
                               False, "fixed")
                    p.end()
                    return pm
                qp.drawPixmap(0, 0, self._layer(("stars", size, new.name), build_stars))
                draw_stars(qp, er, w, h, col, t, anim, self.all_twinkle, "twinkle")
            else:
                draw_stars(qp, er, w, h, col, t, anim, self.all_twinkle, "all", zoom)
        if self.show_orbit and self.sats:          # les petites apps en orbite
            n = len(self.sats)
            for (acc, sel), (x, y, d, _ring) in zip(self.sats, orbit_positions(n, orbit_geometry(w, h), t)):
                if rg.intersects(QRect(int(x) - SAT_RECT // 2, int(y) - SAT_RECT // 2, SAT_RECT, SAT_RECT)):
                    draw_sat(qp, x, y, d, acc, sel)
            if anim and warp is None:
                st = shooting_star(w, h, t)
                if st is not None and rg.intersects(QRect(*shooting_rect(st))):
                    draw_shooting(qp, st)
        clip = QPainterPath()
        clip.addRoundedRect(r, radius, radius)
        if warp is not None:                       # entrée dans une app : un éclat de sa couleur
            a = warp_flash(warp["v"])
            if a > 0.004:
                qp.setClipPath(clip, Qt.IntersectClip)
                cx, cy = warp["c"]
                acc = warp["acc"]
                lite = tuple(min(255, c + 70) for c in acc)
                g = QRadialGradient(QPointF(cx, cy), max(w, h) * (0.30 + 0.75 * warp["v"]))
                g.setColorAt(0.0, QColor(*lite, int(255 * a)))
                g.setColorAt(0.35, QColor(*acc, int(150 * a)))
                g.setColorAt(1.0, QColor(*acc, 0))
                qp.setPen(Qt.NoPen)
                qp.setBrush(g)
                qp.drawRect(r)
        if self.cursor is not None and self.halo and warp is None:
            qp.setClipPath(clip, Qt.IntersectClip)
            g = QRadialGradient(QPointF(self.cursor), self.GLOW_R)
            g.setColorAt(0, col(195, 160, 245, 22))
            g.setColorAt(0.5, col(195, 160, 245, 7))
            g.setColorAt(1, col(195, 160, 245, 0))
            qp.setPen(Qt.NoPen)
            qp.setBrush(g)
            qp.drawEllipse(QPointF(self.cursor), self.GLOW_R, self.GLOW_R)
        qp.fillRect(QRectF(0, 46, w, 1), col(255, 255, 255, 16))
        sweep_line(qp, 0, w, 46.5, 10.0, 0.0, 170)
        qp.setClipping(False)
        qp.setBrush(Qt.NoBrush)
        qp.setPen(QPen(col(255, 255, 255, 26), 1))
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


def clear_box(layout):
    """Vide une disposition en supprimant ses widgets."""
    while layout.count():
        it = layout.takeAt(0)
        w = it.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()


class SimProbe(QThread):
    """Relève l'état des logiciels de la session (processus, OpenXR, VoiceRace) hors du fil de
    l'interface, toutes les 2 secondes tant que l'onglet SpaceRace est affiché."""
    snapshot = Signal(object)

    def __init__(self, get_cfg, parent=None):
        super().__init__(parent)
        import threading
        self.get_cfg = get_cfg
        self._halt = False
        self._wake = threading.Event()
        self._cache = {}

    def run(self):
        while not self._halt:
            try:
                self.snapshot.emit(simr.take_snapshot(self.get_cfg(), self._cache))
            except Exception as exc:
                LOG.warning("SpaceRace : relevé impossible : %s", exc)
            self._wake.wait(2.0)
            self._wake.clear()

    def refresh(self):
        self._wake.set()

    def halt(self):
        self._halt = True
        self._wake.set()


class StepDialog(QDialog):
    """Réglages d'un logiciel de la session : emplacement, arguments, attente."""

    def __init__(self, win, key, parent=None):
        super().__init__(parent or win)
        self.win, self.key = win, key
        entry, st = simr.entry_for(win.sim_cfg, key)
        self.entry, self.removed = entry, False
        self.custom = key not in simr.BY_KEY
        self.setWindowTitle(entry.name)
        self.setMinimumWidth(580)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = self.path = self.args = self.mini = self.lmu_args = None
        if self.custom:
            self.name = QLineEdit(entry.name)
            form.addRow(tr("Nom"), self.name)
        if entry.kind == "app":
            prow = QHBoxLayout()
            self.path = QLineEdit(st["path"])
            self.path.setPlaceholderText(tr("Détecté tout seul s'il est installé"))
            browse = QPushButton(tr("Parcourir…"))
            browse.clicked.connect(self._browse)
            prow.addWidget(self.path, 1)
            prow.addWidget(browse)
            form.addRow(tr("Emplacement"), prow)
            self.args = QLineEdit(st["args"])
            form.addRow(tr("Arguments"), self.args)
            self.mini = QCheckBox(tr("Lancer réduit (arrière-plan)"))
            self.mini.setChecked(bool(st["minimized"]))
            form.addRow("", self.mini)
        elif entry.kind == "steam":
            self.lmu_args = QLineEdit(win.sim_cfg["lmu_args"])
            self.lmu_args.setPlaceholderText(tr("vide : les options déjà réglées dans Steam"))
            form.addRow(tr("Options de lancement"), self.lmu_args)
        else:
            note = QLabel(tr("VoiceRace s'installe et se règle depuis son onglet."))
            note.setObjectName("hint")
            form.addRow("", note)
        if entry.kind != "steam":
            self.delay = QDoubleSpinBox()
            self.delay.setRange(0.0, 120.0)
            self.delay.setSingleStep(0.5)
            self.delay.setSuffix(" s")
            self.delay.setValue(float(st["delay"]))
            form.addRow(tr("Attente avant le suivant"), self.delay)
        lay.addLayout(form)
        if entry.kind == "steam":
            h = QLabel(tr(
                "Le jeu est lancé par Steam (comme un double-clic dans ta bibliothèque), en "
                "dernier. Pour le mode VR / OpenXR, le plus sûr est de régler les options de "
                "lancement dans Steam (clic droit sur le jeu, Propriétés) : Orbit les "
                "réutilise telles quelles. Tu peux aussi les écrire ici, elles sont alors "
                "transmises à Steam."))
            h.setObjectName("hint")
            h.setWordWrap(True)
            lay.addWidget(h)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setText(tr("Enregistrer"))
        bb.button(QDialogButtonBox.Cancel).setText(tr("Annuler"))
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        if self.custom:
            rm = QPushButton(tr("Retirer de la liste"))
            rm.setObjectName("danger")
            rm.clicked.connect(self._remove)
            bb.addButton(rm, QDialogButtonBox.ActionRole)
        lay.addWidget(bb)

    def _browse(self):
        start = self.path.text().strip() or ""
        f, _ = QFileDialog.getOpenFileName(
            self, tr("Choisir le programme"), start,
            "Programmes (*.exe *.lnk *.bat *.cmd);;" + tr("Tous les fichiers") + " (*)")
        if f:
            self.path.setText(f)

    def _remove(self):
        self.removed = True
        self.accept()

    def _accept(self):
        if self.custom and self.path is not None and not self.path.text().strip():
            QMessageBox.warning(self, APP_NAME, tr("Choisis le programme à lancer."))
            return
        self.accept()

    def apply(self):
        """Enregistre les réglages (ou retire l'entrée)."""
        if self.removed:
            self.win.sim_remove(self.key)
            return
        fields = {}
        if self.name is not None:
            fields["name"] = self.name.text().strip()[:40] or self.entry.name
        if self.path is not None:
            fields["path"] = self.path.text().strip()
            fields["args"] = self.args.text().strip()
            fields["minimized"] = self.mini.isChecked()
        if self.entry.kind != "steam":
            fields["delay"] = float(self.delay.value())
        self.win.sim_set(self.key, **fields)
        if self.lmu_args is not None:
            self.win.sim_cfg["lmu_args"] = self.lmu_args.text().strip()
            self.win.save_sim_cfg()


class SessionPage(QWidget):
    """Lanceur de session : le casque sans fil, les outils du rig, puis Le Mans Ultimate."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.rows = {}
        self.snap = None
        self._queue = []
        self._busy = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)
        lay.addLayout(page_header(
            tr("01 — session"), tr("Lancer la session"),
            tr("Un clic démarre, dans l'ordre, le casque sans fil, VNM SimCenter, GoFast, "
               "VoiceRace… puis Le Mans Ultimate par Steam. Ce sont de simples lancements, comme "
               "un double-clic : rien n'est lu ni modifié dans le jeu.")))
        box, bl = section("Session")
        top = QHBoxLayout()
        top.setSpacing(16)
        self.go = QPushButton(tr("▶  Tout lancer"))
        self.go.setObjectName("primary")
        self.go.setCursor(Qt.PointingHandCursor)
        self.go.clicked.connect(self.launch_all)
        top.addWidget(self.go, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(5)
        self.status = QLabel(tr("Coche les logiciels voulus, puis lance."))
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        self.xr = QLabel("")
        self.xr.setWordWrap(True)
        col.addWidget(self.xr)
        top.addLayout(col, 1)
        bl.addLayout(top)
        lay.addWidget(box)
        sbox, sl = section(
            "Logiciels de la session",
            "Les cases cochées démarrent avec « Tout lancer », dans l'ordre de la liste ; Le Mans "
            "Ultimate part toujours en dernier. Un logiciel déjà ouvert est laissé tranquille.")
        sl.setSpacing(8)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(8)
        sl.addLayout(self.rows_box)
        add = QPushButton(tr("Ajouter un logiciel…"))
        add.setObjectName("linkBtn")
        add.setCursor(Qt.PointingHandCursor)
        add.clicked.connect(self.add_custom)
        sl.addWidget(add, 0, Qt.AlignLeft)
        lay.addWidget(sbox)
        lay.addStretch(1)
        self.rebuild()

    # --- liste ---
    def rebuild(self):
        clear_box(self.rows_box)
        self.rows = {}
        cfg = self.win.sim_cfg
        keys = simr.ordered_keys(cfg)
        for key in keys:
            self.rows_box.addWidget(self._row(key, key == "lmu", key == keys[0], key == keys[-2]))
        if self.snap is not None:
            self.apply(self.snap)

    def _row(self, key, is_last, is_first, is_before_last):
        entry, st = simr.entry_for(self.win.sim_cfg, key)
        row = QFrame()
        row.setObjectName("stepRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(14, 10, 12, 10)
        h.setSpacing(12)
        sw = ToggleSwitch()
        sw.setChecked(bool(st["enabled"]))
        sw.clicked.connect(lambda _=False, k=key, w=sw: self.win.sim_set(k, enabled=w.isChecked()))
        h.addWidget(sw)
        dot = StatusDot()
        h.addWidget(dot)
        col = QVBoxLayout()
        col.setSpacing(1)
        name = QLabel(entry.name)
        name.setStyleSheet(f"color: {uh('white')}; background: transparent; font-weight: 600;")
        col.addWidget(name)
        note = QLabel(tr(entry.note) if key in simr.BY_KEY else entry.note)
        note.setObjectName("hint")
        note.setWordWrap(True)
        col.addWidget(note)
        h.addLayout(col, 1)
        state = mono_label("", MUTED, 7.8, upper=False)
        state.setMinimumWidth(96)
        h.addWidget(state)
        for kind, tip, d, hidden in (("up", "Plus haut dans l'ordre", -1, is_last or is_first),
                                     ("down", "Plus bas dans l'ordre", 1, is_last or is_before_last)):
            b = IconButton(kind, tr(tip))
            b.clicked.connect(lambda _=False, k=key, dd=d: self._move(k, dd))
            b.setVisible(not hidden)
            h.addWidget(b)
        launch = QPushButton(tr("Lancer"))
        launch.clicked.connect(lambda _=False, k=key: self.launch_one(k))
        h.addWidget(launch)
        gear = IconButton("gear", tr("Réglages de ce logiciel"))
        gear.clicked.connect(lambda _=False, k=key: self.edit(k))
        h.addWidget(gear)
        self.rows[key] = {"dot": dot, "state": state, "launch": launch}
        return row

    def _move(self, key, d):
        self.win.sim_move(key, d)
        self.rebuild()

    def edit(self, key):
        dlg = StepDialog(self.win, key)
        self.win.themed(dlg)
        if dlg.exec():
            dlg.apply()
            self.rebuild()
            self.win.sim_refresh()

    def add_custom(self):
        f, _ = QFileDialog.getOpenFileName(
            self, tr("Choisir le programme"), "",
            "Programmes (*.exe *.lnk *.bat *.cmd);;" + tr("Tous les fichiers") + " (*)")
        if f:
            self.win.sim_add(f)
            self.rebuild()
            self.win.sim_refresh()

    # --- état ---
    def apply(self, snap):
        self.snap = snap
        for key, w in self.rows.items():
            info = snap.steps.get(key)
            if info is None:
                continue
            if info.running:
                txt, dot = "en cours", "ok"
            elif info.found:
                txt, dot = "prêt", "wait"
            else:
                txt, dot = ("non installé" if key == "voicerace" else "introuvable"), "err"
            w["dot"].set_state(dot)
            w["state"].setText(tr(txt).upper())
            w["launch"].setEnabled(info.found and not info.running and not self._busy)
            w["state"].setToolTip(f"{info.path} ({info.origin})" if info.path else info.origin)
        name, path = snap.openxr
        if name:
            self.xr.setText(f"{tr('Runtime OpenXR actif')} : {name}")
            col = OK
        else:
            self.xr.setText(tr("Runtime OpenXR : non détecté. Active celui de ton casque "
                               "(Virtual Desktop Streamer, Meta Quest Link ou SteamVR)."))
            col = WARN
        self.xr.setToolTip(path)
        self.xr.setStyleSheet(f"color: {col}; background: transparent;")

    # --- lancement ---
    def launch_all(self):
        if self._busy:
            return
        self.say(tr("Relevé de l'état…"))
        self.win.sim_refresh(lambda snap: self._start(snap, None))

    def launch_one(self, key):
        if self._busy:
            return
        self.win.sim_refresh(lambda snap: self._start(snap, key))

    def say(self, text, ok=True):
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {OK if ok else WARN}; background: transparent;")

    def _start(self, snap, only):
        todo, skipped = simr.build_plan(self.win.sim_cfg, snap, only)
        self._skipped = skipped
        self._done = []
        if not todo:
            why = ", ".join(f"{n} ({tr(r)})" for n, r in skipped)
            self.say(tr("Rien à lancer") + (f" : {why}." if why else "."), False)
            return
        self._queue = list(todo)
        self._busy = True
        self.go.setEnabled(False)
        for w in self.rows.values():
            w["launch"].setEnabled(False)
        self._step()

    def _step(self):
        if not self._queue:
            self._finish()
            return
        item = self._queue.pop(0)
        try:
            ok = simr.run_item(item)
        except Exception as exc:
            LOG.warning("SpaceRace : lancement de %s impossible : %s", item.name, exc)
            ok = False
        LOG.info("SpaceRace : %s %s", item.name, "lancé" if ok else "échec")
        if ok:
            self._done.append(item.name)
        else:
            self._skipped.append((item.name, "lancement refusé"))
        self.say(f"{tr('Lancement')} : {item.name}…")
        self.win.sim_refresh()
        wait = item.wait_after if self._queue else 0.0
        QTimer.singleShot(int(max(0.0, wait) * 1000), self._step)

    def _finish(self):
        self._busy = False
        self.go.setEnabled(True)
        text = tr("Lancé") + " : " + (", ".join(self._done) or "—") + "."
        if self._skipped:
            text += " " + tr("Ignoré") + " : " + ", ".join(
                f"{n} ({tr(r)})" for n, r in self._skipped) + "."
        self.say(text, not self._skipped or bool(self._done))
        self.win.sim_refresh()


class VoicePage(QWidget):
    """VoiceRace : la dictée vocale (FR ou EN, texte anglais prêt à coller dans le chat du jeu).
    Le programme tourne à part ; cette page le démarre, l'arrête et montre ce qu'il fait."""
    LABELS = {"loading": "chargement du modèle", "idle": "prêt", "recording": "écoute",
              "transcribing": "traduction", "done": "texte copié", "error": "erreur"}
    DOTS = {"loading": "wait", "idle": "ok", "recording": "ok", "transcribing": "wait",
            "done": "ok", "error": "err"}

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.snap = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)
        lay.addLayout(page_header(
            tr("04 — voix"), "VoiceRace",
            tr("Tu parles en français ou en anglais, VoiceRace écrit le texte en anglais et le "
               "met dans le presse-papiers : tu colles (Ctrl+V) dans le chat du jeu et tu valides "
               "toi-même. Rien n'est envoyé tout seul. Tout reste sur ton PC. Si Ctrl+V ne colle "
               "pas en piste : « Outils » puis 7 fait taper le texte dans le chat à ta place.")))
        box, bl = section("État")
        row = QHBoxLayout()
        row.setSpacing(10)
        self.dot = StatusDot()
        row.addWidget(self.dot)
        self.state = QLabel(tr("Relevé…"))
        self.state.setFont(display_font(15))
        self.state.setStyleSheet(f"color: {uh('white')}; background: transparent;")
        row.addWidget(self.state)
        row.addStretch(1)
        bl.addLayout(row)
        self.msg = QLabel("")
        self.msg.setObjectName("hint")
        self.msg.setWordWrap(True)
        bl.addWidget(self.msg)
        self.last = QLabel("")
        self.last.setWordWrap(True)
        self.last.setFont(display_font(14))
        self.last.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.last.setStyleSheet(f"color: {TEXT}; background: transparent;")
        bl.addWidget(self.last)
        self.hist = QLabel("")
        self.hist.setWordWrap(True)
        self.hist.setFont(mono_font(8.5))
        self.hist.setStyleSheet(f"color: {MUTED}; background: transparent;")
        bl.addWidget(self.hist)
        lay.addWidget(box)

        ibox, il = section("L'ingé", "Même bouton que la dictée. Commence ta phrase par « ok ingé » : elle ne va pas dans le chat, elle part à l'ingénieur de RaceTrace, qui te répond à voix haute. Orbit doit être ouvert.")
        ex = QLabel(tr("« Ok ingé, débrief »   « Ok ingé, je perds où ? »   « Ok ingé, virage 8 »   « Ok ingé, je change quoi ? »   « Ok ingé, il me reste combien de tours ? »   « Ok ingé, je suis combien ? »"))
        ex.setWordWrap(True)
        ex.setStyleSheet(f"color: {TEXT}; background: transparent;")
        il.addWidget(ex)
        self.old = QLabel(tr("VoiceRace tourne encore avec l'ancienne version : redémarre-le pour pouvoir appeler l'ingé."))
        self.old.setWordWrap(True)
        self.old.setStyleSheet(f"color: {WARN}; background: transparent;")
        il.addWidget(self.old)
        self.again_btn = QPushButton(tr("Redémarrer VoiceRace"))
        self.again_btn.setObjectName("primary")
        self.again_btn.clicked.connect(self.restart)
        r0 = QHBoxLayout()
        r0.addWidget(self.again_btn)
        r0.addStretch(1)
        il.addLayout(r0)
        lay.addWidget(ibox)

        cbox, cl = section("Commandes")
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.start_btn = QPushButton(tr("Démarrer"))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton(tr("Arrêter"))
        self.stop_btn.clicked.connect(self.stop)
        r1.addWidget(self.start_btn)
        r1.addWidget(self.stop_btn)
        r1.addStretch(1)
        cl.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.page_btn = QPushButton(tr("Ouvrir la page d'affichage"))
        self.page_btn.setToolTip(tr("Page web locale : à mettre dans GoFast ou OpenKneeboard pour "
                                    "voir le texte dans le casque."))
        self.page_btn.clicked.connect(self.open_page)
        self.copy_btn = QPushButton(tr("Copier l'adresse"))
        self.copy_btn.clicked.connect(self.copy_url)
        self.tools_btn = QPushButton(tr("Outils : micro, bouton du volant…"))
        self.tools_btn.clicked.connect(self.open_tools)
        self.install_btn = QPushButton(tr("Installer / mettre à jour"))
        self.install_btn.clicked.connect(self.install)
        for b in (self.page_btn, self.copy_btn, self.tools_btn, self.install_btn):
            r2.addWidget(b)
        r2.addStretch(1)
        cl.addLayout(r2)
        lay.addWidget(cbox)

        rbox, rl = section("Réglages en cours",
                           "Lus dans le fichier config.json de VoiceRace. Le bouton du volant "
                           "se choisit avec « Outils » (détection automatique).")
        self.cfg_label = QLabel("")
        self.cfg_label.setFont(mono_font(8.8))
        self.cfg_label.setWordWrap(True)
        self.cfg_label.setStyleSheet(f"color: {TEXT}; background: transparent;")
        rl.addWidget(self.cfg_label)
        self.warn = QLabel("")
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet(f"color: {WARN}; background: transparent;")
        self.warn.hide()
        rl.addWidget(self.warn)
        lay.addWidget(rbox)
        lay.addStretch(1)
        self.apply(None)

    # --- état ---
    def _port(self):
        return simr.voicerace_port(simr.voicerace_config())

    def apply(self, snap):
        self.snap = snap
        installed = snap.voicerace_installed if snap is not None else simr.voicerace_installed()
        st = snap.voicerace if snap is not None else None
        if not installed:
            self.dot.set_state("err")
            self.state.setText(tr("Non installé"))
            self.msg.setText(tr("Clique sur « Installer / mettre à jour » : une fenêtre "
                                "d'installation s'ouvre (environ 1 Go, une seule fois)."))
            self.last.setText("")
            self.hist.setText("")
        elif st is None:
            self.dot.set_state("wait")
            self.state.setText(tr("Arrêté"))
            self.msg.setText(tr("Clique sur « Démarrer » (ou « Tout lancer » dans Session). "
                                "Le premier chargement du modèle prend quelques secondes."))
            self.last.setText("")
            self.hist.setText("")
        else:
            key = str(st.get("status", ""))
            self.dot.set_state(self.DOTS.get(key, "wait"))
            inge = st.get("lang") == "inge" and key in ("transcribing", "done")
            self.state.setText(tr("l'ingé" if inge else self.LABELS.get(key, key or "—")).capitalize())
            self.msg.setText(str(st.get("message") or ""))
            self.last.setText(str(st.get("text") or ""))
            hist = [str(h.get("text", "")) for h in (st.get("history") or [])[:5]
                    if isinstance(h, dict)]
            self.hist.setText("\n".join("· " + t for t in hist))
        running = st is not None
        old = running and simr.voicerace_outdated(st)
        self.old.setVisible(old)
        self.again_btn.setVisible(old)
        self.start_btn.setEnabled(installed and not running)
        self.stop_btn.setEnabled(running)
        self.page_btn.setEnabled(running)
        self.copy_btn.setEnabled(installed)
        self.tools_btn.setEnabled(simr.voicerace_tools() is not None)
        cfg = simr.voicerace_config() if installed else {}
        if installed:
            mode = tr("maintenu") if cfg.get("mode", "hold") == "hold" else tr("bascule")
            page = tr("Page d'affichage")
            self.cfg_label.setText(
                f"{tr('Parler')} : {simr.ptt_summary(cfg)} ({mode})\n"
                f"{tr('Modèle')} : {cfg.get('model', 'small')}\n"
                f"{page} : http://127.0.0.1:{simr.voicerace_port(cfg)}/")
        else:
            self.cfg_label.setText("—")
        if cfg.get("auto_type"):
            key = str(cfg.get("chat_key") or "").strip()
            if not key:
                text = tr("L'écriture dans le chat est activée mais la touche du chat n'est pas "
                          "définie : « Outils » puis 7. Rien n'est tapé tant qu'elle manque.")
            elif cfg.get("auto_send"):
                text = tr("L'envoi automatique dans le chat est activé (touches simulées, Entrée "
                          "comprise). Ne l'utilise pas en course en ligne tant que Studio 397 n'a "
                          "pas confirmé qu'elle est acceptée.")
            else:
                text = tr("Écriture dans le chat activée : VoiceRace tape le texte, tu valides avec "
                          "Entrée. Ce sont des touches simulées : teste hors ligne, et pas en "
                          "course en ligne tant que Studio 397 n'a pas confirmé qu'elles sont "
                          "acceptées.")
            self.warn.setText(text)
            self.warn.show()
        else:
            self.warn.hide()

    # --- commandes ---
    def start(self):
        if simr.voicerace_start():
            self.msg.setText(tr("Démarrage…"))
            self.win.sim_refresh()
        else:
            self.msg.setText(tr("VoiceRace n'est pas installé."))

    def stop(self):
        import threading

        def work():
            simr.voicerace_stop()
            self.win.sim_probe_refresh()
        self.msg.setText(tr("Arrêt…"))
        threading.Thread(target=work, daemon=True).start()

    def restart(self):
        import threading

        def work():
            simr.voicerace_stop()
            simr.voicerace_start()
            self.win.sim_probe_refresh()
        self.again_btn.setEnabled(False)
        QTimer.singleShot(6000, lambda: self.again_btn.setEnabled(True))
        self.msg.setText(tr("Redémarrage…"))
        threading.Thread(target=work, daemon=True).start()

    def open_page(self):
        QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{self._port()}/"))

    def copy_url(self):
        QApplication.clipboard().setText(f"http://127.0.0.1:{self._port()}/")
        self.win.notify(tr("Adresse copiée."))

    def open_tools(self):
        tools = simr.voicerace_tools()
        if tools is not None and sys.platform == "win32":
            os.startfile(str(tools))

    def install(self):
        script = ASSETS / "voicerace" / "Installer-Dictee-LMU.ps1"
        if not script.is_file() or sys.platform != "win32":
            self.msg.setText(tr("Installeur introuvable dans le dossier d'Orbit."))
            return
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-NoExit",
                          "-File", str(script)], creationflags=0x00000010)    # nouvelle console
        self.msg.setText(tr("L'installeur s'est ouvert dans une fenêtre : suis-la jusqu'au bout."))


def _fmt_s(v: float) -> str:
    sign = "-" if v < 0 else ""
    v = abs(v)
    return f"{sign}{int(v // 60)}:{v % 60:06.3f}"


class RushAnalyzeJob(QThread):
    """Calcule les décalages audio d'une liste de rushs par rapport au premier (pivot)."""
    progress = Signal(int, int, str)
    done = Signal(object, str)     # OffsetResult ou None, message d'erreur ("" si ok)

    def __init__(self, ffmpeg: str, files: list, window_s: float):
        super().__init__()
        self.ffmpeg = ffmpeg
        self.files = files
        self.window_s = window_s

    def run(self):
        try:
            res = rushsync.compute_offsets(
                self.ffmpeg, self.files, window_s=self.window_s,
                progress_cb=lambda i, n, name: self.progress.emit(i, n, name))
            self.done.emit(res, "")
        except rushsync.RushSyncError as exc:
            self.done.emit(None, str(exc))
        except Exception as exc:                       # filet : jamais de crash silencieux
            self.done.emit(None, f"{exc.__class__.__name__} : {exc}")


class RushExportJob(QThread):
    """Écrit les copies synchronisées (jamais les originaux) dans le dossier choisi."""
    progress = Signal(int, int, str)
    done = Signal(object, str)     # liste de chemins ou None, message d'erreur ("" si ok)

    def __init__(self, ffmpeg: str, files: list, trims: list, out_dir: Path, use_nvenc: bool):
        super().__init__()
        self.ffmpeg = ffmpeg
        self.files = files
        self.trims = trims
        self.out_dir = out_dir
        self.use_nvenc = use_nvenc

    def run(self):
        try:
            outs = rushsync.export_synced(
                self.ffmpeg, self.files, self.trims, self.out_dir, use_nvenc=self.use_nvenc,
                progress_cb=lambda i, n, name: self.progress.emit(i, n, name))
            self.done.emit(outs, "")
        except rushsync.RushSyncError as exc:
            self.done.emit(None, str(exc))
        except Exception as exc:
            self.done.emit(None, f"{exc.__class__.__name__} : {exc}")


class RushSyncPage(QWidget):
    """RushSync : déposer les rushs d'une séance (casque VR, téléphone, webcam...) et
    obtenir des copies recoupées pour qu'ils démarrent tous au même instant réel, à
    partir d'un son commun (un clap, ou n'importe quel bruit que toutes les caméras ont
    capté). Rien n'est jamais écrit dans les fichiers d'origine : les copies vont dans un
    dossier de sortie séparé. Ni LMU ni aucun autre logiciel de course n'est touché ici."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.files: list[Path] = []
        self.result = None          # rushsync.OffsetResult une fois l'analyse faite
        self.job = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 26, 30, 30)
        lay.setSpacing(18)
        lay.addLayout(page_header(
            tr("06 — montage"), "RushSync",
            tr("Dépose les rushs d'une même séance (casque, téléphone, webcam…) : à "
               "partir d'un son commun (un clap au début suffit), RushSync calcule le "
               "décalage de chacun et écrit des copies recoupées, prêtes à monter "
               "ensemble. Les fichiers d'origine ne sont jamais modifiés.")))

        self.ffmpeg_warn = QLabel("")
        self.ffmpeg_warn.setWordWrap(True)
        self.ffmpeg_warn.setStyleSheet(f"color: {WARN}; background: transparent;")
        self.ffmpeg_warn.hide()
        lay.addWidget(self.ffmpeg_warn)
        ff_row = QHBoxLayout()
        self.ffmpeg_cmd = QLabel("")
        self.ffmpeg_cmd.setFont(mono_font(8.8))
        self.ffmpeg_cmd.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.ffmpeg_cmd.setStyleSheet(f"color: {TEXT}; background: transparent;")
        self.ffmpeg_cmd.hide()
        ff_row.addWidget(self.ffmpeg_cmd)
        self.ffmpeg_copy_btn = QPushButton(tr("Copier la commande"))
        self.ffmpeg_copy_btn.clicked.connect(self._copy_ffmpeg_cmd)
        self.ffmpeg_copy_btn.hide()
        ff_row.addWidget(self.ffmpeg_copy_btn)
        ff_row.addStretch(1)
        lay.addLayout(ff_row)

        fbox, fl = section(
            "Rushs",
            "Ajoute au moins 2 vidéos de la même séance. L'ordre n'a pas d'importance : "
            "le premier ajouté sert juste de repère de calcul.")
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setMinimumHeight(120)
        fl.addWidget(self.list)
        frow = QHBoxLayout()
        frow.setSpacing(8)
        self.add_btn = QPushButton(tr("Ajouter des rushs…"))
        self.add_btn.setObjectName("primary")
        self.add_btn.clicked.connect(self.add_files)
        self.remove_btn = QPushButton(tr("Retirer la sélection"))
        self.remove_btn.clicked.connect(self.remove_selected)
        self.clear_btn = QPushButton(tr("Tout vider"))
        self.clear_btn.clicked.connect(self.clear_files)
        for b in (self.add_btn, self.remove_btn, self.clear_btn):
            frow.addWidget(b)
        frow.addStretch(1)
        fl.addLayout(frow)
        lay.addWidget(fbox)

        abox, al = section(
            "Analyse",
            "Compare les premières secondes de chaque rush pour trouver le son commun. "
            "Plus ce son est net (un vrai clap plutôt qu'un simple bruit de fond), plus "
            "le résultat est fiable.")
        wrow = QHBoxLayout()
        wrow.setSpacing(8)
        wlabel = QLabel(tr("Fenêtre d'analyse (secondes depuis le début de chaque rush) :"))
        wlabel.setStyleSheet(f"color: {MUTED}; background: transparent;")
        wrow.addWidget(wlabel)
        self.window_spin = QSpinBox()
        self.window_spin.setRange(10, 600)
        self.window_spin.setSingleStep(10)
        self.window_spin.setSuffix(" s")
        self.window_spin.setValue(
            int(win.cfg.data.setdefault("rushsync", {}).get("window_s", 60) or 60))
        self.window_spin.valueChanged.connect(self._save_window_s)
        wrow.addWidget(self.window_spin)
        wrow.addStretch(1)
        al.addLayout(wrow)
        whint = QLabel(tr(
            "Si le résultat sort avec une confiance basse, augmente cette valeur : le son "
            "commun (clap, klaxon…) est peut-être arrivé après la fin de la fenêtre dans "
            "l'un des rushs, par exemple si les enregistrements n'ont pas tous démarré en "
            "même temps."))
        whint.setWordWrap(True)
        whint.setObjectName("hint")
        al.addWidget(whint)
        arow = QHBoxLayout()
        arow.setSpacing(10)
        self.a_dot = StatusDot()
        arow.addWidget(self.a_dot)
        self.a_state = QLabel(tr("Pas encore analysé"))
        self.a_state.setFont(display_font(15))
        self.a_state.setStyleSheet(f"color: {TEXT}; background: transparent;")
        arow.addWidget(self.a_state)
        arow.addStretch(1)
        self.analyze_btn = QPushButton(tr("Analyser"))
        self.analyze_btn.setObjectName("primary")
        self.analyze_btn.clicked.connect(self.analyze)
        arow.addWidget(self.analyze_btn)
        al.addLayout(arow)
        self.a_bar = QProgressBar()
        self.a_bar.setTextVisible(False)
        self.a_bar.setStyleSheet(
            "QProgressBar { min-height: 3px; max-height: 3px; border: none; border-radius: 1px;"
            " background: rgba(255,255,255,18); }"
            f" QProgressBar::chunk {{ background: {TEAL}; border-radius: 1px; }}")
        self.a_bar.hide()
        al.addWidget(self.a_bar)
        self.a_msg = QLabel("")
        self.a_msg.setWordWrap(True)
        self.a_msg.setStyleSheet(f"color: {ERR}; background: transparent;")
        self.a_msg.hide()
        al.addWidget(self.a_msg)
        self.a_results = QLabel("")
        self.a_results.setWordWrap(True)
        self.a_results.setFont(mono_font(8.8))
        self.a_results.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.a_results.setStyleSheet(f"color: {TEXT}; background: transparent;")
        al.addWidget(self.a_results)
        lay.addWidget(abox)

        ebox, el = section(
            "Export",
            "Écrit une copie de chaque rush, recoupée en tête pour que le repère sonore "
            "tombe au même instant partout. Les originaux restent intacts.")
        out_row = QHBoxLayout()
        out_row.setSpacing(8)
        self.out_edit = QLineEdit()
        self.out_edit.setReadOnly(True)
        self.out_edit.setPlaceholderText(tr("Choisis un dossier de sortie…"))
        out_row.addWidget(self.out_edit, 1)
        self.out_btn = QPushButton(tr("Choisir…"))
        self.out_btn.clicked.connect(self.choose_out_dir)
        out_row.addWidget(self.out_btn)
        el.addLayout(out_row)
        self.gpu_check = QCheckBox(tr("Utiliser le GPU (NVENC) quand c'est possible — plus rapide"))
        self.gpu_check.setChecked(True)
        el.addWidget(self.gpu_check)
        erow = QHBoxLayout()
        erow.setSpacing(10)
        self.e_dot = StatusDot()
        erow.addWidget(self.e_dot)
        self.e_state = QLabel(tr("—"))
        self.e_state.setFont(display_font(15))
        self.e_state.setStyleSheet(f"color: {TEXT}; background: transparent;")
        erow.addWidget(self.e_state)
        erow.addStretch(1)
        self.export_btn = QPushButton(tr("Exporter synchronisé"))
        self.export_btn.setObjectName("primary")
        self.export_btn.clicked.connect(self.export)
        erow.addWidget(self.export_btn)
        el.addLayout(erow)
        self.e_bar = QProgressBar()
        self.e_bar.setTextVisible(False)
        self.e_bar.setStyleSheet(
            "QProgressBar { min-height: 3px; max-height: 3px; border: none; border-radius: 1px;"
            " background: rgba(255,255,255,18); }"
            f" QProgressBar::chunk {{ background: {TEAL}; border-radius: 1px; }}")
        self.e_bar.hide()
        el.addWidget(self.e_bar)
        self.e_msg = QLabel("")
        self.e_msg.setWordWrap(True)
        self.e_msg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.e_msg.setStyleSheet(f"color: {TEXT}; background: transparent;")
        el.addWidget(self.e_msg)
        lay.addWidget(ebox)
        lay.addStretch(1)

        out_dir = ""
        if rushsync is not None:
            out_dir = str(win.cfg.data.setdefault("rushsync", {}).get("out_dir", ""))
        if out_dir:
            self.out_edit.setText(out_dir)
        self._refresh_ffmpeg()
        self._refresh_buttons()

    # --- ffmpeg ---
    def _refresh_ffmpeg(self):
        if rushsync is None:
            self.ffmpeg_warn.setText(tr(
                "numpy n'est pas installé : RushSync ne peut pas démarrer. Réinstalle "
                "Orbit (son installeur pose numpy avec le reste)."))
            self.ffmpeg_warn.show()
            self.ffmpeg = None
            self.ffprobe = None
            return
        self.ffmpeg = rushsync.find_ffmpeg(ASSETS / "rushsync")
        self.ffprobe = rushsync.find_ffprobe(self.ffmpeg)
        if not self.ffmpeg or not self.ffprobe:
            self.ffmpeg_warn.setText(tr(
                "ffmpeg n'est pas trouvé sur ce PC : RushSync en a besoin pour lire et "
                "recouper les vidéos. Installe-le une fois avec cette commande (PowerShell, "
                "pas besoin de droits admin particuliers), puis reviens sur cette page :"))
            self.ffmpeg_warn.show()
            self.ffmpeg_cmd.setText("winget install Gyan.FFmpeg")
            self.ffmpeg_cmd.show()
            self.ffmpeg_copy_btn.show()
        else:
            self.ffmpeg_warn.hide()
            self.ffmpeg_cmd.hide()
            self.ffmpeg_copy_btn.hide()

    def _copy_ffmpeg_cmd(self):
        QApplication.clipboard().setText("winget install Gyan.FFmpeg")
        self.win.notify(tr("Commande copiée."))

    def showEvent(self, e):
        super().showEvent(e)
        self._refresh_ffmpeg()
        self._refresh_buttons()

    # --- liste des rushs ---
    def add_files(self):
        if rushsync is None:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Ajouter des rushs"), "",
            tr("Vidéos (*.mp4 *.mkv *.mov *.avi *.m4v);;Tous les fichiers (*)"))
        if not paths:
            return
        existing = {p.path for p in self.files}
        for p in paths:
            path = Path(p)
            if path in existing:
                continue
            self.files.append(rushsync.RushFile(path=path) if rushsync else None)
            it = QListWidgetItem(path.name)
            it.setToolTip(str(path))
            self.list.addItem(it)
        self.result = None
        self.a_results.setText("")
        self._refresh_buttons()

    def remove_selected(self):
        rows = sorted({i.row() for i in self.list.selectedIndexes()}, reverse=True)
        for r in rows:
            self.list.takeItem(r)
            del self.files[r]
        self.result = None
        self.a_results.setText("")
        self._refresh_buttons()

    def clear_files(self):
        self.list.clear()
        self.files = []
        self.result = None
        self.a_results.setText("")
        self._refresh_buttons()

    def _refresh_buttons(self):
        ready = bool(self.ffmpeg) and len(self.files) >= 2 and self.job is None
        self.add_btn.setEnabled(self.job is None)
        self.remove_btn.setEnabled(self.job is None and len(self.files) > 0)
        self.clear_btn.setEnabled(self.job is None and len(self.files) > 0)
        self.analyze_btn.setEnabled(ready)
        can_export = (ready and self.result is not None and bool(self.out_edit.text().strip()))
        self.export_btn.setEnabled(can_export)

    # --- dossier de sortie ---
    def choose_out_dir(self):
        start = self.out_edit.text().strip() or str(Path.home() / "Videos")
        d = QFileDialog.getExistingDirectory(self, tr("Dossier de sortie"), start)
        if d:
            self.out_edit.setText(d)
            self.win.cfg.data.setdefault("rushsync", {})["out_dir"] = d
            self.win.cfg.save()
            self._refresh_buttons()

    def _save_window_s(self, v):
        self.win.cfg.data.setdefault("rushsync", {})["window_s"] = int(v)
        self.win.cfg.save()

    # --- analyse ---
    def analyze(self):
        if not self.ffmpeg or len(self.files) < 2:
            return
        self.job = RushAnalyzeJob(self.ffmpeg, [f.path for f in self.files],
                                  float(self.window_spin.value()))
        self.job.progress.connect(self._on_analyze_progress)
        self.job.done.connect(self._on_analyze_done)
        self.a_dot.set_state("wait")
        self.a_state.setText(tr("Analyse…"))
        self.a_msg.hide()
        self.a_bar.setRange(0, len(self.files))
        self.a_bar.setValue(0)
        self.a_bar.show()
        self._refresh_buttons()
        self.job.start()

    def _on_analyze_progress(self, i, n, name):
        self.a_bar.setValue(i)
        self.a_state.setText(tr("Analyse de") + f" {name}…")

    def _on_analyze_done(self, res, err):
        self.job = None
        self.a_bar.hide()
        if err:
            self.a_dot.set_state("err")
            self.a_state.setText(tr("Échec de l'analyse"))
            self.a_msg.setText(err)
            self.a_msg.show()
            self.result = None
        else:
            self.result = res
            for f, trim in zip(self.files, res.trims_s):
                f.trim_s = trim
            low_conf = any(c < 0.15 for c in res.confidence[1:])
            self.a_dot.set_state("wait" if low_conf else "ok")
            self.a_state.setText(tr("Analyse terminée"))
            lines = []
            for i, (f, off, trim, conf) in enumerate(
                    zip(self.files, res.offsets_s, res.trims_s, res.confidence)):
                if i == 0:
                    tail = f"({tr('repère de référence, comparé aux autres')})"
                else:
                    flag = ("  " + tr("(son commun incertain, vérifie le résultat)")
                            if conf < 0.15 else "")
                    tail = f"({tr('confiance')} {int(conf * 100)} %){flag}"
                lines.append(f"{f.path.name} : {tr('décalage')} {_fmt_s(off)}  "
                              f"-> {tr('couper')} {_fmt_s(trim)}  {tail}")
            self.a_results.setText("\n".join(lines))
        self._refresh_buttons()

    # --- export ---
    def export(self):
        if self.result is None or not self.ffmpeg:
            return
        out_dir = Path(self.out_edit.text().strip())
        self.job = RushExportJob(self.ffmpeg, [f.path for f in self.files], self.result.trims_s,
                                  out_dir, self.gpu_check.isChecked())
        self.job.progress.connect(self._on_export_progress)
        self.job.done.connect(self._on_export_done)
        self.e_dot.set_state("wait")
        self.e_state.setText(tr("Export…"))
        self.e_msg.setText("")
        self.e_bar.setRange(0, len(self.files))
        self.e_bar.setValue(0)
        self.e_bar.show()
        self._refresh_buttons()
        self.job.start()

    def _on_export_progress(self, i, n, name):
        self.e_bar.setValue(i)
        self.e_state.setText(tr("Export de") + f" {name}…")

    def _on_export_done(self, outs, err):
        self.job = None
        self.e_bar.hide()
        if err:
            self.e_dot.set_state("err")
            self.e_state.setText(tr("Échec de l'export"))
            self.e_msg.setStyleSheet(f"color: {ERR}; background: transparent;")
            self.e_msg.setText(err)
        else:
            self.e_dot.set_state("ok")
            self.e_state.setText(tr("Export terminé"))
            self.e_msg.setStyleSheet(f"color: {TEXT}; background: transparent;")
            self.e_msg.setText(tr("Écrit dans") + f" {self.out_edit.text()} :\n" +
                                "\n".join(p.name for p in outs))
        self._refresh_buttons()


class TracePage(QWidget):
    """RaceTrace : la télémétrie de Le Mans Ultimate, enregistrée et analysée virage par virage.

    L'enregistreur lit la mémoire partagée du jeu (lecture seule) dans un fil à part, page ouverte
    ou non. L'analyse est une page web locale (127.0.0.1), créée à la première ouverture et rendue
    à la mémoire quand on quitte la page : rien de lourd ne tourne pendant que tu roules."""
    no_fade = True            # navigateur intégré : pas d'effet graphique par-dessus
    KEEP_MS = 90_000          # page quittée depuis ce délai : le navigateur intégré est libéré
    DEFAULTS = {"record": True, "rivals": True, "voice": False, "voice_online": False, "inge_voice": True}
    voice = Signal(str, bool)     # texte à dire, et s'il coupe la phrase en cours (émis depuis n'importe quel fil)

    def __init__(self, win):
        super().__init__()
        self.setObjectName("tracePage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("#tracePage { background: #0A0A10; }")
        self.win = win
        self.view = None
        self.focus_on = False
        self.extra = []
        self.server = self.rec = self.store = None
        self.opening = False
        self.tts = None
        self.tts_bad = False
        self.voice.connect(self._say_now)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.head = QWidget()
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(20, 12, 14, 8)
        hl.setSpacing(12)
        hl.addWidget(mono_label(tr("07 — télémétrie"), TEAL, 8.5))
        title = QLabel("RaceTrace")
        title.setFont(display_font(16))
        title.setStyleSheet(f"color: {uh('white')}; background: transparent;")
        hl.addWidget(title)
        hint = QLabel(tr("Roule, Orbit enregistre. Ici : où tu perds du temps, et pourquoi."))
        hint.setStyleSheet(f"color: {MUTED}; background: transparent;")
        hl.addWidget(hint, 1)
        self.btns = {}
        for key, kind, tip, slot in (
                ("reload", "reload", "Recharger (F5)", self.reload),
                ("ext", "ext", "Ouvrir dans ton navigateur", self.external),
                ("win", "win", "Ouvrir dans une grande fenêtre", self.separate),
                ("focus", "focus", "Plein espace : cache le menu (Échap pour revenir)",
                 self.toggle_focus)):
            b = IconButton(kind, tr(tip))
            b.clicked.connect(lambda _=False, f=slot: f())
            hl.addWidget(b)
            self.btns[key] = b
        lay.addWidget(self.head)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setContentsMargins(20, 6, 20, 12)
        self.banner.setStyleSheet(f"color: {WARN}; background: transparent;")
        self.banner.hide()
        lay.addWidget(self.banner)
        self.holder = QVBoxLayout()
        self.holder.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self.holder, 1)
        self.drop_timer = QTimer(self)
        self.drop_timer.setSingleShot(True)
        self.drop_timer.timeout.connect(self.drop_view)
        for seq, slot in (("F5", self.reload), ("Esc", lambda: self.toggle_focus(False))):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)
            if seq == "Esc":                  # hors plein espace, Échap reste à la page (fermer un volet)
                sc.setEnabled(False)
                self.esc = sc
        self._build()

    # --- moteur ---
    def option(self, name: str) -> bool:
        return bool(self.win.cfg.data.setdefault("racetrace", {}).get(name, self.DEFAULTS[name]))

    def options(self) -> dict:
        return {k: self.option(k) for k in self.DEFAULTS}

    def set_option(self, name: str, value):
        if name not in self.DEFAULTS:
            raise KeyError(name)
        self.win.cfg.data.setdefault("racetrace", {})[name] = bool(value)
        self.win.cfg.save()
        if self.rec is not None:
            self.rec.enabled = self.option("record")
            self.rec.want_rivals = self.option("rivals")

    def _build(self):
        if rt_store is None:
            self.banner.setText(tr("RaceTrace a besoin de numpy. Relance installer.bat dans le dossier "
                                   "de l'appli, puis rouvre Orbit."))
            self.banner.show()
            for b in self.btns.values():
                b.setEnabled(False)
            return
        try:
            assets = ASSETS / "racetrace"
            self.store = rt_store.Store(CONFIG_DIR / "racetrace", assets, log=LOG.info)
            self.store.game_dir = rt_server.find_game(self.win.cfg.data.get("lmu_dir") or None)
            self.rec = rt_rec.Recorder(self.store.sess, on_event=self._rec_event, log=LOG.info,
                                       rivals=self.option("rivals"))
            self.rec.enabled = self.option("record")
            reader = rt_setup.Reader(lambda: self.store.game_dir, LOG.info)
            self.rec.setup_hook = rt_setup.attach(reader)
            self.server = rt_server.CoachServer(
                self.store, assets, self.rec, FONTS_DIR, APP_VERSION, LOG.info,
                {"options": self.options, "set_option": self.set_option, "setup": reader, "say": self.say_inge})
        except Exception as exc:              # un disque plein ne doit pas empêcher Orbit d'ouvrir
            LOG.error("RaceTrace : %s", exc)
            self.server = self.rec = None
            self.banner.setText(f"{tr('RaceTrace ne peut pas démarrer')} : {exc}")
            self.banner.show()

    def start(self):
        if self.rec is not None and self.rec.available:
            self.rec.start()
        if self.server is not None:
            try:                              # « ok ingé » dans VoiceRace trouve RaceTrace par ce petit fichier
                self.server.write_link(CONFIG_DIR / "racetrace" / "inge.json")
            except OSError as exc:
                LOG.info("RaceTrace, ingé : %s", exc)

    def shutdown(self):
        if self.rec is not None:
            self.rec.stop()
        if self.server is not None:
            self.server.stop()

    def _rec_event(self, kind: str, data: dict):
        """Appelé depuis les fils de l'enregistreur : ne touche à aucun widget."""
        if kind == "status" or self.server is None:
            return
        self.server.bump()
        if kind != "lap":
            LOG.info("RaceTrace : séance enregistrée (%s, %d tours)", data.get("track"), len(data.get("laps", [])))
        elif self.option("voice") and (not data.get("online") or self.option("voice_online")):
            import threading
            threading.Thread(target=self._speak, args=(data["session"], data["lap"]["n"]),
                             name="racetrace-voix", daemon=True).start()

    def _speak(self, sid: str, n: int):
        try:
            text = rt_voice.phrase(self.store.report(sid), n)
            if text:
                self.voice.emit(text, False)
        except Exception as exc:
            LOG.info("RaceTrace, voix : %s", exc)

    # --- voix ---
    def say_inge(self, text: str) -> bool:
        """Réponse de l'ingé à voix haute. Texte vide : il se tait. Appelé depuis le serveur, pas depuis l'interface."""
        if text and not self.option("inge_voice"):
            return False
        self.voice.emit(text, True)
        return sys.platform == "win32"

    def _speaker(self):
        """Voix de Windows par Qt : réponse immédiate, et on peut la couper. None : voix française absente."""
        if self.tts is None and not self.tts_bad:
            try:
                from PySide6.QtCore import QLocale
                from PySide6.QtTextToSpeech import QTextToSpeech
                t = QTextToSpeech(self)
                fr = [q for q in t.availableLocales() if q.language() == QLocale.Language.French]
                if not fr or t.state() == QTextToSpeech.State.Error:
                    raise RuntimeError("pas de voix française")
                t.setLocale(next((q for q in fr if q.territory() == QLocale.Country.France), fr[0]))
                t.setRate(0.1)
                self.tts = t
            except Exception as exc:          # module absent, aucune voix : l'ancienne méthode prend le relais
                self.tts_bad = True
                LOG.info("RaceTrace, voix de Qt : %s", exc)
        return self.tts

    def _say_now(self, text: str, cut: bool):
        t = self._speaker()
        if t is None:
            if text:
                rt_voice.say(text)
            return
        busy = t.state().name in ("Speaking", "Synthesizing")
        if cut:
            t.stop()
        if text and (cut or not busy):
            t.say(text)
        elif text and hasattr(t, "enqueue"):  # la phrase du tour attend que l'ingé ait fini
            t.enqueue(text)

    # --- affichage ---
    def url(self) -> str:
        return self.server.start() if self.server is not None else ""

    def new_view(self, parent=None):
        view = QWebEngineView(parent)
        view.page().setBackgroundColor(QColor("#0A0A10"))
        view.setMinimumHeight(200)
        view.page().renderProcessTerminated.connect(
            lambda *_a, v=view: QTimer.singleShot(700, v.reload))
        view.setUrl(QUrl(self.url()))
        return view

    def attach(self):
        if self.view is not None or self.opening or self.server is None:
            return
        if not HAVE_WEB:
            self.banner.setText(tr("Le navigateur intégré n'est pas disponible : clique sur « Ouvrir "
                                   "dans ton navigateur », en haut à droite."))
            self.banner.show()
            return
        # Le tout premier navigateur intégré oblige Qt à refaire la fenêtre : la page est cachée puis montrée
        # pendant sa création, ce qui rappelait attach() et affichait l'analyse deux fois.
        self.opening = True
        try:
            self.view = self.new_view(self)
        finally:
            self.opening = False
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.holder.addWidget(self.view, 1)

    def drop_view(self):
        v, self.view = self.view, None
        if v is not None:
            self.holder.removeWidget(v)
            v.setParent(None)
            v.deleteLater()
        if self.store is not None and not self.extra:
            self.store.forget()

    def showEvent(self, e):
        super().showEvent(e)
        self.drop_timer.stop()
        self.attach()

    def hideEvent(self, e):
        if self.focus_on:
            self.toggle_focus(False)
        self.drop_timer.start(self.KEEP_MS)
        super().hideEvent(e)

    def reload(self):
        if self.view is not None:
            self.view.setUrl(QUrl(self.url()))
        else:
            self.attach()

    def external(self):
        if self.server is not None:
            QDesktopServices.openUrl(QUrl(self.url()))

    def toggle_focus(self, on=None):
        self.focus_on = (not self.focus_on) if on is None else bool(on)
        self.head.setVisible(not self.focus_on)
        self.esc.setEnabled(self.focus_on)
        self.win.set_sim_chrome(not self.focus_on)

    def separate(self):
        """La même page dans une grande fenêtre normale."""
        if self.server is None:
            return
        if not HAVE_WEB:
            self.external()
            return
        w = QWidget()
        w.setObjectName("traceWindow")
        w.setAttribute(Qt.WA_StyledBackground, True)
        w.setStyleSheet("#traceWindow { background: #0A0A10; }")
        w.setWindowTitle("RaceTrace")
        w.resize(1500, 950)
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.new_view(w), 1)
        w.setAttribute(Qt.WA_DeleteOnClose)
        w.destroyed.connect(lambda _o=None, x=w: self.extra.remove(x) if x in self.extra else None)
        self.extra.append(w)
        w.show()


class TitleBar(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setFixedHeight(46)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(4)
        # En haut à gauche : les apps elles-mêmes (plus de logo, de nom ni de version ici ;
        # la version reste en bas du menu, sur « Mettre à jour »).
        # Rangés par numéro d'onglet (0 Luminescent, 1 SpaceRace, 2 Orbit) ; Orbit s'affiche en premier.
        self.tab_btns = [None, None, None]
        for i, label in ((2, ORBIT_NAME), (0, "Luminescent"), (1, win.sim_tab_name)):
            b = AppTab(label.upper(), TAB_ACCENTS[i])
            b.setObjectName("tabBtn")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"Ctrl+{i + 1}" if i < 2 else "Ctrl+0")
            b.clicked.connect(lambda _=False, i=i: win.set_tab(i))
            lay.addWidget(b)
            self.tab_btns[i] = b
        lay.addSpacing(12)
        self.crumb = mono_label("", MUTED, 7.6)
        lay.addWidget(self.crumb)
        lay.addStretch(1)
        # L'état d'OpenRGB n'est plus affiché ici : il est dans les Réglages (cette pastille
        # reste seulement pour garder le dernier état).
        win.conn_label = StatusPill()
        win.conn_label.setText(tr("Connexion…"))
        lay.addWidget(LangToggle(win))
        lay.addSpacing(6)
        for text, tip, obj, slot in (("–", tr("Réduire"), "winBtn", win.showMinimized),
                                     ("▢", tr("Agrandir"), "winBtn", self.toggle_max),
                                     ("✕", tr("Fermer"), "winClose", win.close)):
            b = QPushButton(text)
            b.setObjectName(obj)
            b.setToolTip(tip)
            b.setFixedSize(36, 28)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            lay.addWidget(b)

    def set_crumb(self, text: str):
        self.crumb.setText(("/ " + text).upper() if text else "")

    def set_tab(self, i: int):
        for j, b in enumerate(self.tab_btns):
            b.setChecked(j == i)

    def apply_theme(self, t):
        """Couleurs de la barre de titre selon l'onglet affiché."""
        self.setStyleSheet(self.win.qss_for(t))
        self.crumb.setStyleSheet(f"color: {t.muted}; background: transparent;")
        self.win.conn_label.label.setStyleSheet(
            f"color: {t.h('#B9B4D0')}; background: transparent;")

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
        global LANG
        LANG = self.cfg.data.get("lang") if self.cfg.data.get("lang") in ("fr", "en") else "fr"
        if not self.cfg.data.get("opaque_bg_v2"):      # fond plein, comme sur le téléphone
            self.cfg.data["glass_opacity"] = 100
            self.cfg["opaque_bg_v2"] = True
        if not self.cfg.data.get("glass_v3"):          # 2.9.0 : fond translucide, réglable
            self.cfg.data["glass_opacity"] = GLASS_DEFAULT_OPACITY
            self.cfg["glass_v3"] = True
        self.backend = Backend(self.cfg)
        self.engine = EffectEngine(lambda msg: self.notify(msg, error=True))
        self.device_signature = None
        self.pages = {}
        self._connect_tries = 0
        self.bus_free = False
        self._qss_cache = {}
        self._sim_then = None
        self.sim_snap = None
        self.sim_probe = None
        self.tab = 0                    # 0 Luminescent, 1 SpaceRace, 2 Orbit
        self._tab_anim = None           # fondu de teinte du fond en cours entre deux apps
        self._tab_token = 0
        self._enter_anim = None         # entrée dans une app depuis Orbit (zoom) en cours
        self.orbit_selected = "lum"     # l'app « sélectionnée » dans Orbit : la dernière ouverte
        self.sim_tab_name = str(self.cfg.data.get("sim_tab_name") or "SpaceRace")[:20]
        self._sim_cfg = simr.normalize_config(self.cfg.data.get("simr"))

        self.setWindowTitle(f"{ORBIT_NAME} {APP_VERSION}")
        self.resize(1120, 740)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if (APP_ICON).exists():
            self.setWindowIcon(QIcon(str(APP_ICON)))

        self.glass = GlassRoot()
        self.glass.setObjectName("root")
        self.setCentralWidget(self.glass)
        shell = QVBoxLayout(self.glass)
        shell.setContentsMargins(1, 1, 1, 1)
        shell.setSpacing(0)
        set_theme(LUM_THEME)            # l'onglet Luminescent est celui du démarrage
        self.titlebar = TitleBar(self)
        shell.addWidget(self.titlebar)
        self.views = QStackedWidget()
        shell.addWidget(self.views, 1)
        body = QWidget()
        body.setObjectName("lumView")
        body.setStyleSheet(self.qss_for(LUM_THEME))
        self.views.addWidget(body)
        outer = QHBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(256)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 12, 10, 12)
        sl.setSpacing(2)
        self.nav = QListWidget()
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setObjectName("nav")
        self.nav.setItemDelegate(NavDelegate(self.nav))
        Ambient.get().add(self.nav.viewport(), lambda w: (
            self.nav.visualItemRect(self.nav.currentItem()) if self.nav.currentItem() else QRect()))
        self.nav.setMouseTracking(True)
        self.nav.setUniformItemSizes(False)
        self.nav.currentRowChanged.connect(self._nav_changed)
        sl.addWidget(self.nav, 1)
        sep = QFrame()
        sep.setObjectName("sideSep")
        sep.setFixedHeight(1)
        sl.addWidget(sep)
        sl.addSpacing(6)
        self.side_rows = {}
        for key, text, hint, slot, danger in (
            ("profiles", tr("Profils"), "CTRL P", self.open_profiles, False),
            ("phone", tr("Téléphone"), "", self.open_remote, False),
            ("rescan", tr("Redétecter"), "F5", self.rescan, False),
            ("settings", tr("Réglages"), "", self.open_settings, False),
            ("update", tr("Mettre à jour"), f"v{APP_VERSION}", self.check_update, False),
            ("off", tr("Tout éteindre"), "", self.all_off, True),
        ):
            b = SideRow(text, hint, danger=danger)
            b.clicked.connect(slot)
            sl.addWidget(b)
            self.side_rows[key] = b
        self.lum_shortcuts = []
        for seq, slot in (("F5", self.rescan), ("Ctrl+P", self.open_profiles)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(slot)
            self.lum_shortcuts.append(sc)
        for seq, tab in (("Ctrl+1", 0), ("Ctrl+2", 1), ("Ctrl+0", 2)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(lambda t=tab: self.set_tab(t))
        outer.addWidget(side)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        self.global_page = GlobalPage(self)
        self.global_scroll = scroll_page(self.global_page)
        self.lcd_page = LcdPage(self)
        self.lcd_scroll = scroll_page(self.lcd_page)
        set_theme(SPACERACE_THEME)      # les pages simracing sont construites en noir et violet
        self.phone_leds = {}            # couleur, luminosité et état réglés depuis le téléphone
        self.rig = rubans.RigController(
            self.cfg["rig_leds"], rubans.Look.from_dict(self.cfg.data.get("rig_look")),
            on_change=lambda: self.rig_page.changed.emit(), log=LOG.info)
        self.rig_user_power = self.rig.look.power
        g = self.cfg.data.get("rig_gain") or [1.0, 1.0, 1.0]
        self.rig.set_gain(*g)
        self.rig_page = RigPage(self)
        self.rig_scroll = scroll_page(self.rig_page)
        self.race = raceevents.RaceLights(
            self.cfg.data.get("race"), self.race_apply,
            on_status=lambda st: self.race_page.status.emit(st), log=LOG.info)
        self.race_page = RacePage(self)
        self.race_scroll = scroll_page(self.race_page)
        self.race_page.pc_scene.connect(self.race_pc)
        self.rc_page = RaceControlPage(self)
        self._build_sim_view()
        self.orbit_page = OrbitPage(self)          # onglet 2 : le hub
        self.orbit_page.setStyleSheet(self.qss_for(SPACERACE_THEME))
        self.views.addWidget(self.orbit_page)
        set_theme(LUM_THEME)

        footer = self.footer = QFrame()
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
        self.apply_theme(LUM_THEME)
        self.reload_ui()
        self.rig.start()
        if self.race.available:
            self.race.start()
        self.trace_page.start()         # enregistreur de télémétrie : dort tant que le jeu est fermé
        import threading
        threading.Thread(target=simr.voicerace_update, name="voicerace-maj", daemon=True).start()
        if not self.cfg.data.get("orbit_links") and rename_shortcuts():
            self.cfg["orbit_links"] = True        # fait une fois ; un raccourci recréé ensuite n'est plus touché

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
        LOG.info("Démarrage d'Orbit %s %s", APP_VERSION, " ".join(sys.argv[1:]))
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
        if self.tab == 1:
            self.start_probe()

    def apply_opacity(self):
        """Opacité du fond : réglable avec le flou, presque opaque sans."""
        pct = int(self.cfg.data.get("glass_opacity", 100))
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
        Ambient.get().enabled = self.glass.animated
        self.glass.set_running(visible and self.isActiveWindow())

    def hideEvent(self, e):
        self.glass.set_running(False)
        self.stop_probe()
        super().hideEvent(e)

    # --- apparence ---
    def set_accent(self, color: QColor):
        """La palette reste fixe ; seule la pastille de la navigation suit la couleur."""
        return

    def notify(self, msg, error=False):
        self.message.setStyleSheet(f"color: {ERR if error else GRAPHITE};")
        self.message.setText(msg)

    # --- connexion ---
    def _make_empty_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(40, 40, 40, 40)
        lay.addLayout(page_header("01 — OpenRGB", tr("En attente d'OpenRGB")))
        self.empty_text = QLabel(tr(
            "L'appli pilote l'éclairage à travers le serveur d'OpenRGB. Ouvre OpenRGB, "
            "onglet « SDK Server », puis clique sur « Start Server ». Tu peux aussi "
            "indiquer l'emplacement d'OpenRGB.exe dans Réglages pour qu'il soit lancé "
            "automatiquement."))
        self.empty_text.setWordWrap(True)
        lay.addWidget(self.empty_text)
        retry = QPushButton(tr("Réessayer la connexion"))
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
                self.conn_label.setText(tr("Attente du service OpenRGB…"))
            elif self.backend.launch_openrgb():
                self.conn_label.setText(tr("Démarrage d'OpenRGB…"))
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
                self.conn_label.setText(f"{tr('Connexion refusée')} : {exc}")
        # Au démarrage de Windows, le service OpenRGB peut mettre une à deux minutes :
        # on réessaie toutes les 1,5 s pendant 90 s, puis toutes les 10 s, sans fin.
        if self._connect_tries == 1:
            LOG.info("Serveur OpenRGB pas encore prêt, attente…")
        delay = 1500 if self._connect_tries < 60 else 10000
        if self._connect_tries == 60:
            self.reload_ui()
            LOG.warning("OpenRGB toujours absent après 90 s, nouvel essai toutes les 10 s")
        self.conn_label.setText(f"{tr('Attente du serveur OpenRGB…')} ({self._connect_tries})")
        QTimer.singleShot(delay, self._try_connect)

    def _on_connected(self):
        LOG.info("Connecté à OpenRGB, attente de la fin de la détection du matériel")
        self.conn_label.setText(tr("Connecté, détection du matériel…"))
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
        self.conn_label.setText(tr("Connecté à OpenRGB"))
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
            self.conn_label.setText(tr("Connexion perdue. Nouvelle tentative…"))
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
        with theme_scope(LUM_THEME):          # les pages d'appareils suivent l'onglet Luminescent
            self._reload_ui(keep)

    def _reload_ui(self, keep: str | None = None):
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

        def add(widget, label, key, num=None, meta=None, head=None, on=True):
            self.stack.addWidget(widget)
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, key)
            it.setData(NavDelegate.META, meta)
            it.setData(NavDelegate.NUM, num)
            it.setData(NavDelegate.HEAD, head)
            it.setData(NavDelegate.ON, on)
            self.nav.addItem(it)
            return self.nav.count() - 1

        select_row = 0
        if devices:
            self.global_page.rebuild_targets(devices)
            add(self.global_scroll, tr("Tout l'éclairage"), "__global__", num="01",
                head=tr("// vue"))
        else:
            self.global_page.rebuild_targets([])
            label = tr("Bus libéré pour l'écran") if self.bus_free else tr("Aucun appareil")
            add(self.empty_page, label, None, num="01", head=tr("// vue"))

        self.global_page.refresh_tiles()
        row = add(self.lcd_scroll, tr("Écran LCD"), "__lcd__", num="02")
        if current == "__lcd__":
            select_row = row

        for i, d in enumerate(devices):
            n = len(d.leds)
            meta = (f"{tr(TYPE_LABELS.get(type_name(d), 'Appareil'))} · "
                    f"{n} LED{'S' if n > 1 else ''}")
            row = add(scroll_page(DevicePage(self, d)), short_name(d.name), d.name,
                      meta=meta, head=tr("// appareils") if i == 0 else None, on=bool(n))
            if d.name == current:
                select_row = row
        if devices and self.backend.client:
            leds = sum(len(d.leds) for d in devices)
            self.conn_label.setText(f"OpenRGB · {leds} LEDs", "ok")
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
            page = self.stack.currentWidget()
            if page is not None and Ambient.get().enabled and not getattr(page, "no_fade", False):
                self._fade_in(page)
            it = self.nav.item(row)
            if it is not None and hasattr(self, "titlebar") and self.tab == 0:
                self.titlebar.set_crumb(it.text())

    def _fade_in(self, page, zoom=False):
        """La page qui s'affiche apparaît en fondu (220 ms) ; avec zoom=True elle arrive aussi en
        grossissant (360 ms), comme si on entrait dedans."""
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        old = getattr(self, "_fade_anim", None)
        if old is not None:
            try:
                old.stop()
                self._fade_page.setGraphicsEffect(None)
            except (RuntimeError, AttributeError):
                pass
        self._fade_page = page
        eff = None
        if zoom:
            try:
                eff = ZoomInEffect(page)
                eff.set_progress(0.0)
            except Exception as exc:
                LOG.warning("Zoom d'arrivée indisponible : %s", exc)
                eff = None
        if eff is None:
            zoom = False
            eff = QGraphicsOpacityEffect(page)
            eff.setOpacity(0.0)
        page.setGraphicsEffect(eff)

        def step(v):
            try:
                if zoom:
                    eff.set_progress(float(v))
                else:
                    eff.setOpacity(float(v))
            except RuntimeError:
                pass

        def done():
            try:
                page.setGraphicsEffect(None)
            except RuntimeError:
                pass
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(360 if zoom else 220)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(step)
        anim.finished.connect(done)
        self._fade_anim = anim
        anim.start()

    # --- onglets : Luminescent (clair) et SpaceRace (noir et violet) ---
    def qss_for(self, t):
        q = self._qss_cache.get(t.name)
        if q is None:
            q = self._qss_cache[t.name] = build_qss(t)
        return q

    def themed(self, dlg):
        """Boîte de dialogue au thème de l'onglet affiché (sinon elle prendrait celui de l'appli)."""
        dlg.setStyleSheet(self.qss_for(THEME))
        return dlg

    def apply_theme(self, t):
        """Palette de la fenêtre : fond, barre de titre, pied de page."""
        set_theme(t)
        self.titlebar.apply_theme(t)
        self.footer.setStyleSheet(self.qss_for(t))
        self.glass.update()

    def _rc_shown(self) -> bool:
        """Vrai si la page affichée dans SpaceRace est un navigateur intégré (RaceControl, RaceTrace)."""
        return self.tab == 1 and self.sim_stack.currentWidget() in (self.rc_page, self.trace_page)

    def _end_tab_fade(self, token=None):
        """Termine (ou abandonne) le fondu de teinte du fond entre deux apps."""
        if token is not None and token != self._tab_token:
            return                      # un fondu plus récent a pris la suite
        anim = self._tab_anim
        self._tab_anim = None
        if anim is not None:
            try:
                anim.stop()
                anim.deleteLater()
            except RuntimeError:
                pass
        self.glass.theme_from = None
        self.glass.blend = 1.0
        self.glass.update()

    def _start_tab_fade(self):
        """Fond : de la teinte de l'app quittée à celle de la nouvelle, en douceur. Le contenu
        de la nouvelle app apparaît en fondu (plus d'image de l'ancienne par-dessus)."""
        self._tab_token += 1
        token = self._tab_token
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(TAB_FADE_MS)
        anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        anim.valueChanged.connect(lambda v, tok=token: self._tab_fade_step(v, tok))
        anim.finished.connect(lambda tok=token: self._end_tab_fade(tok))
        self._tab_anim = anim
        anim.start()

    def _tab_fade_step(self, v, token):
        """Un pas du fondu : le fond avance vers la nouvelle teinte."""
        if token != self._tab_token:
            return
        try:
            self.glass.blend = max(0.0, min(1.0, float(v)))
            self.glass.update()
        except RuntimeError:
            pass

    def set_tab(self, i: int, enter: bool = False):
        i = i if i in (0, 1, 2) else (1 if i else 0)
        if not enter:
            self._cancel_enter()                 # un changement d'onglet interrompt l'entrée en cours
        if i == self.tab and self.views.currentIndex() == i:
            return
        self._end_tab_fade()
        fade = bool(self.cfg.data.get("tab_fx", True) and Ambient.get().enabled
                    and self.isVisible() and not self.isMinimized())
        if fade:
            self.glass.theme_from, self.glass.blend = THEME, 0.0
        self.tab = i
        if i < 2:                                # l'app ouverte est celle qui est « sélectionnée » dans Orbit
            self.orbit_selected = "lum" if i == 0 else "sr"
        self.apply_theme(LUM_THEME if i == 0 else SPACERACE_THEME)
        self.views.setCurrentIndex(i)
        self.titlebar.set_tab(i)
        self.glass.all_twinkle = (i == 2)
        self.glass.halo = (i != 2)               # pas de halo du curseur sur Orbit (fluidité)
        self.glass.show_orbit = (i != 2)         # sur les apps : anneaux et petites apps en orbite derrière
        self._sync_sats()
        for sc in self.lum_shortcuts:        # F5 et Ctrl+P appartiennent à l'onglet Luminescent
            sc.setEnabled(i == 0)
        if i == 2:
            self.titlebar.set_crumb("")
        else:
            nav = self.sim_nav if i else self.nav
            it = nav.currentItem()
            self.titlebar.set_crumb(it.text() if it is not None else "")
        if i == 1:
            self.start_probe()
        else:
            self.stop_probe()
            self.set_sim_chrome(True)
        if fade:
            self._start_tab_fade()
            if not self._rc_shown():            # un navigateur intégré ne supporte pas l'opacité
                if enter:
                    self._fade_in(self.views.currentWidget(), zoom=True)
                else:
                    self._fade_in(self.views.currentWidget())

    # --- Orbit : les apps qui gravitent ---
    def orbit_entries(self):
        """Les apps d'Orbit : Luminescent, SpaceRace, puis celles que tu as ajoutées."""
        out = [
            {"id": "lum", "name": "Luminescent", "tag": tr("LEDs, écrans, effets"),
             "accent": TAB_ACCENTS[0], "icon": "lum", "tab": 0},
            {"id": "sr", "name": self.sim_tab_name, "tag": tr("Simracing : rig, course, dictée"),
             "accent": TAB_ACCENTS[1], "icon": "sr", "tab": 1},
        ]
        for i, a in enumerate(self.cfg.data.get("orbit_apps") or []):
            if len(out) >= ORBIT_MAX_APPS:
                break
            if not isinstance(a, dict) or not a.get("name") or not a.get("target"):
                continue
            out.append({"id": f"x{i}:{a['name']}", "name": str(a["name"]), "target": str(a["target"]),
                        "tag": str(a["target"]), "accent": ORBIT_PALETTE[i % len(ORBIT_PALETTE)],
                        "icon": "ext", "index": i})
        return out

    def orbit_add(self, name: str, target: str):
        apps = [a for a in (self.cfg.data.get("orbit_apps") or []) if isinstance(a, dict)]
        if len(apps) + 2 >= ORBIT_MAX_APPS:
            self.notify(tr("Orbit est plein."), error=True)
            return
        apps.append({"name": str(name)[:22], "target": str(target)})
        self.cfg["orbit_apps"] = apps
        self._sync_sats()

    def orbit_remove(self, index: int):
        apps = list(self.cfg.data.get("orbit_apps") or [])
        if 0 <= index < len(apps):
            del apps[index]
            self.cfg["orbit_apps"] = apps
            self._sync_sats()

    def _sync_sats(self):
        """Les petites apps qui orbitent dans le fond des pages : une par app d'Orbit, à sa couleur."""
        self.glass.sats = [(tuple(e["accent"]), e["id"] == self.orbit_selected)
                           for e in self.orbit_entries()]
        self.glass.update()

    def orbit_open(self, entry, pos=None):
        """Clic sur une app d'Orbit : SpaceRace et Luminescent s'ouvrent ici (en zoom), les autres
        se lancent. pos : où on a cliqué dans la page Orbit (point d'où part le zoom)."""
        if "tab" in entry:
            if pos is not None:
                self.orbit_enter(entry, pos)
            else:
                self.set_tab(entry["tab"])
            return
        try:
            ok = launch_target(entry.get("target", ""))
        except Exception as exc:
            LOG.warning("Orbit : lancement impossible (%s) : %s", entry.get("target"), exc)
            ok = False
        if ok:
            self.orbit_selected = entry["id"]
            self._sync_sats()
            self.orbit_page.update()
        else:
            self.notify(tr("Impossible d'ouvrir") + " " + str(entry.get("name", "")), error=True)

    def orbit_enter(self, entry, pos):
        """On entre dans l'app : la scène d'Orbit grossit autour d'elle et s'efface, l'espace file
        vers l'avant avec un éclat de sa couleur, puis sa page arrive en zoom (640 ms en tout)."""
        if self._enter_anim is not None:
            return                               # une entrée est déjà en cours
        fx = bool(self.cfg.data.get("tab_fx", True) and Ambient.get().enabled
                  and self.isVisible() and not self.isMinimized())
        if not fx:
            self.set_tab(entry["tab"])
            return
        c = self.orbit_page.mapTo(self.glass, pos.toPoint())
        self.orbit_selected = entry["id"]
        self.glass.warp = {"c": (float(c.x()), float(c.y())), "acc": tuple(entry["accent"]), "v": 0.0}
        state = {"swapped": False}

        def step(v):
            try:
                v = float(v)
                if self.glass.warp is None:
                    return
                self.glass.warp["v"] = v
                if not state["swapped"]:
                    if v >= 0.5:
                        state["swapped"] = True
                        self.orbit_page.set_zoom(None, 0.0)
                        self.set_tab(entry["tab"], enter=True)
                    else:
                        self.orbit_page.set_zoom(pos, v / 0.5, entry["id"])
                self.glass.update()
            except RuntimeError:
                pass
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(ORBIT_ENTER_MS)
        anim.setEasingCurve(QEasingCurve.Type.Linear)
        anim.valueChanged.connect(step)
        anim.finished.connect(lambda: self._enter_done(entry["tab"]))
        self._enter_anim = anim
        self.orbit_page.set_zoom(pos, 0.0, entry["id"])
        anim.start()

    def _enter_done(self, tab: int):
        """Fin de l'entrée : on s'assure que l'app est bien affichée, plus d'effet de fond."""
        self._enter_anim = None
        self.glass.warp = None
        self.orbit_page.set_zoom(None, 0.0)
        if self.tab != tab:
            self.set_tab(tab, enter=True)
        self.glass.update()

    def _cancel_enter(self):
        """Interrompt l'entrée en cours (on a changé d'onglet autrement) : le fond redevient normal."""
        a, self._enter_anim = self._enter_anim, None
        if a is not None:
            try:
                a.stop()
                a.deleteLater()
            except RuntimeError:
                pass
        if self.glass.warp is not None:
            self.glass.warp = None
            self.orbit_page.set_zoom(None, 0.0)
            self.glass.update()

    def set_sim_chrome(self, visible: bool):
        """Menu latéral de SpaceRace (masqué par le mode « plein espace » de RaceControl)."""
        self.sim_side.setVisible(visible)

    def _build_sim_view(self):
        """Onglet SpaceRace : navigation propre et pages simracing, en noir et violet."""
        body = QWidget()
        body.setObjectName("simView")
        body.setStyleSheet(self.qss_for(SPACERACE_THEME))
        self.views.addWidget(body)
        outer = QHBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        side = self.sim_side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(256)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 12, 10, 12)
        sl.setSpacing(2)
        self.sim_nav = QListWidget()
        self.sim_nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sim_nav.setObjectName("nav")
        self.sim_nav.setItemDelegate(NavDelegate(self.sim_nav))
        Ambient.get().add(self.sim_nav.viewport(), lambda w: (
            self.sim_nav.visualItemRect(self.sim_nav.currentItem())
            if self.sim_nav.currentItem() else QRect()))
        self.sim_nav.setMouseTracking(True)
        self.sim_nav.setUniformItemSizes(False)
        self.sim_nav.currentRowChanged.connect(self._sim_nav_changed)
        sl.addWidget(self.sim_nav, 1)
        sep = QFrame()
        sep.setObjectName("sideSep")
        sep.setFixedHeight(1)
        sl.addWidget(sep)
        sl.addSpacing(6)
        for text, hint, slot in ((tr("Tout lancer"), "", self.sim_launch_all),
                                 (tr("Réglages"), "", self.open_settings)):
            b = SideRow(text, hint)
            b.clicked.connect(slot)
            sl.addWidget(b)
        outer.addWidget(side)
        self.sim_stack = QStackedWidget()
        outer.addWidget(self.sim_stack, 1)

        self.session_page = SessionPage(self)
        self.voice_page = VoicePage(self)
        self.rushsync_page = RushSyncPage(self)
        self.trace_page = TracePage(self)
        pages = (
            (scroll_page(self.session_page), tr("Session"), "__session__", "01", tr("lancement"),
             tr("// séance")),
            (self.rig_scroll, tr("Rubans du rig"), "__rig__", "02", tr("Bluetooth"),
             tr("// éclairage")),
            (self.race_scroll, tr("Lumières de course"), "__race__", "03", tr("LMU"), None),
            (scroll_page(self.voice_page), "VoiceRace", "__voice__", "04", tr("voix"),
             tr("// outils")),
            (self.rc_page, "RaceControl", "__rc__", "05", tr("en ligne"), None),
            (scroll_page(self.rushsync_page), "RushSync", "__rushsync__", "06", tr("montage"),
             None),
            (self.trace_page, "RaceTrace", "__racetrace__", "07", tr("télémétrie"), None),
        )
        self.sim_nav.blockSignals(True)
        for widget, label, key, num, meta, head in pages:
            self.sim_stack.addWidget(widget)
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, key)
            it.setData(NavDelegate.META, meta)
            it.setData(NavDelegate.NUM, num)
            it.setData(NavDelegate.HEAD, head)
            it.setData(NavDelegate.ON, True)
            self.sim_nav.addItem(it)
        self.sim_nav.blockSignals(False)
        self.sim_nav.setCurrentRow(0)
        self.sim_stack.setCurrentIndex(0)

    def _sim_nav_changed(self, row):
        if 0 <= row < self.sim_stack.count():
            self.sim_stack.setCurrentIndex(row)
            page = self.sim_stack.currentWidget()
            if page is not None and Ambient.get().enabled and not getattr(page, "no_fade", False):
                self._fade_in(page)
            it = self.sim_nav.item(row)
            if it is not None and self.tab == 1:
                self.titlebar.set_crumb(it.text())

    def sim_launch_all(self):
        self.sim_nav.setCurrentRow(0)
        self.session_page.launch_all()

    # --- SpaceRace : réglages enregistrés et état des logiciels ---
    @property
    def sim_cfg(self):
        return self._sim_cfg

    def save_sim_cfg(self):
        self.cfg["simr"] = self._sim_cfg

    def sim_set(self, key, **fields):
        cfg = self._sim_cfg
        if key in cfg["steps"]:
            cfg["steps"][key].update(fields)
        else:
            for c in cfg["custom"]:
                if c["key"] == key:
                    c.update(fields)
        self.save_sim_cfg()

    def sim_move(self, key, d):
        cfg = self._sim_cfg
        keys = [k for k in simr.ordered_keys(cfg) if k != "lmu"]
        if key not in keys:
            return
        i = keys.index(key)
        j = i + d
        if 0 <= j < len(keys):
            keys[i], keys[j] = keys[j], keys[i]
            cfg["order"] = keys
            self.save_sim_cfg()

    def sim_add(self, path: str):
        cfg = self._sim_cfg
        taken = set(simr.BY_KEY) | {c["key"] for c in cfg["custom"]}
        cfg["custom"].append({"key": simr.next_custom_key(taken), "name": Path(path).stem[:40],
                              "path": path, "args": "", "delay": 0.0, "minimized": True,
                              "enabled": False})
        self.save_sim_cfg()

    def sim_remove(self, key):
        cfg = self._sim_cfg
        cfg["custom"] = [c for c in cfg["custom"] if c["key"] != key]
        cfg["order"] = [k for k in cfg["order"] if k != key]
        self.save_sim_cfg()

    def start_probe(self):
        p = getattr(self, "sim_probe", None)
        if p is not None and p.isRunning():
            p.refresh()
            return
        p = self.sim_probe = SimProbe(lambda: json.loads(json.dumps(self._sim_cfg)), self)
        p.snapshot.connect(self._on_sim_snapshot)
        p.finished.connect(p.deleteLater)
        p.start()

    def stop_probe(self):
        p = getattr(self, "sim_probe", None)
        if p is not None:
            self.sim_probe = None
            p.halt()
            p.wait(300)

    def sim_probe_refresh(self):
        """Demande un relevé tout de suite (utilisable depuis un autre fil)."""
        p = getattr(self, "sim_probe", None)
        if p is not None:
            p.refresh()

    def sim_refresh(self, then=None):
        """Relevé immédiat ; `then(snapshot)` est appelé avec un état postérieur à la demande."""
        if then is not None:
            self._sim_then = (then, time.time())
        if getattr(self, "sim_probe", None) is None:
            self.start_probe()
        self.sim_probe_refresh()

    def _on_sim_snapshot(self, snap):
        self.sim_snap = snap
        self.session_page.apply(snap)
        self.voice_page.apply(snap)
        wanted = self._sim_then
        if wanted is not None and snap.at >= wanted[1]:
            self._sim_then = None
            wanted[0](snap)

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
        """Propose le zip d'Orbit le plus récent des Téléchargements."""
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
                f"Orbit {ver} est dans tes Téléchargements ({path.name}).\n\n"
                "L'installer maintenant ? Orbit sauvegarde la version actuelle, installe "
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
        self.trace_page.shutdown()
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
                    "Orbit le repère dans tes Téléchargements et te propose de "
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
                self.notify(f"Orbit est à jour ({APP_VERSION}).")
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
                                "Redémarrer Orbit maintenant ?") == QMessageBox.Yes:
            self._restart_app()

    # --- actions ---
    def open_profiles(self):
        if not self.backend.client:
            self.notify("Connecte-toi à OpenRGB d'abord.", error=True)
            return
        self.themed(ProfilesDialog(self)).exec()

    def open_settings(self):
        if self.themed(SettingsDialog(self)).exec():
            self.apply_opacity()
            self._update_activity()
            self.global_page.rebuild_targets(self.backend.devices)
            self.notify("Réglages enregistrés. L'effet verre change au prochain lancement.")

    # --- télécommande depuis le téléphone ---
    def apply_remote(self) -> str:
        err = ""
        if self.cfg.data.get("remote_enabled") and self.cfg.data.get("remote_token"):
            if not self.remote.running:
                err = self.remote.start()
        else:
            self.remote.stop()
        row = getattr(self, "side_rows", {}).get("phone")
        if row is not None:
            on = self.remote.running
            row.set_hint("● " + tr("actif") if on else "off", OK if on else MUTED)
        return err

    def set_language(self, code: str):
        """FR / EN : enregistre le choix et relance l'appli pour tout redessiner."""
        if code == LANG or code not in ("fr", "en"):
            return
        self.cfg["lang"] = code
        self.notify(tr("Redémarrage pour changer de langue…"))
        QTimer.singleShot(500, self._restart_app)

    def open_remote(self):
        self.themed(RemoteDialog(self)).exec()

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
            self.rig_power(True)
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

    # --- LEDs depuis le téléphone (fil principal) ---
    def remote_leds(self, target, cmd, value):
        """Commande de l'onglet LEDs du téléphone pour les composants du PC."""
        if self.writes_blocked():
            return
        pl = self.phone_leds
        every = [d for d in self.backend.devices if len(d.leds)]
        devs = every if target in ("all", "pc") else [d for d in every
                                                      if d.name == target[3:]]
        if not devs:
            return
        group = target in ("all", "pc")
        if group and cmd != "power":
            self.engine.stop()
        elif cmd != "power":
            try:
                if any(d in self.global_page.selected_devices() for d in devs):
                    self.engine.stop()
            except Exception:
                pass
        for d in devs:
            e = pl.get("pc:" + d.name) or {}
            col = e.get("color")
            bright = e.get("brightness", 100) / 100.0
            try:
                if cmd == "power" and not value:
                    d.set_custom_mode()
                    d.set_colors([RGBColor(0, 0, 0)] * len(d.leds))
                elif cmd == "power" and not col:
                    state = self.cfg.data.get("last_state") or \
                        self.cfg["profiles"].get(self.cfg["startup_profile"])
                    st = (state or {}).get("devices", {}).get(d.name)
                    if st:
                        apply_state(self, {"_partial": True, "devices": {d.name: st}})
                    else:
                        d.set_custom_mode()
                        d.set_colors([qcolor_to_rgb(QColor(*self.rig.look.color))] * len(d.leds))
                else:
                    c = tuple(col or self.rig.look.color)
                    d.set_custom_mode()
                    d.set_colors([RGBColor(*(int(v * bright) for v in c))] * len(d.leds))
            except Exception as exc:
                self.notify(f"{d.name} : {exc}", error=True)
        if group and cmd == "power":
            self.lights_are_off = not value

    # --- lumières de course (appelé depuis le fil de lecture de LMU) ---
    def race_apply(self, scene):
        cfg = self.race.cfg
        if cfg["rig"] and self.rig.available:
            if scene is None:
                self.rig.set_override(None)
            elif scene["name"] == "ambient":
                self.rig.set_override("pulse", None, 25)
            else:
                self.rig.set_override(scene["mode"], scene["color"],
                                      100 if scene["mode"] == "pulse" else 70)
        else:
            self.rig.set_override(None)
        self.race_page.pc_scene.emit(scene if cfg["pc"] else None)

    def race_pc(self, scene):
        """Composants du PC (fil principal) : couleur fixe pendant une scène, puis retour à
        l'éclairage d'avant."""
        if self.writes_blocked() or getattr(self, "lights_are_off", False):
            return
        devs = [d for d in self.backend.devices if len(d.leds)]
        if scene is None or scene.get("color") is None:
            if getattr(self, "_race_pc_on", False):
                self._race_pc_on = False
                state = self.cfg.data.get("last_state") or \
                    self.cfg["profiles"].get(self.cfg["startup_profile"])
                if state:
                    try:
                        apply_state(self, state)
                    except Exception as exc:
                        LOG.warning("Course : retour de l'éclairage PC impossible : %s", exc)
            return
        if not getattr(self, "_race_pc_on", False):
            try:
                self.cfg.data["last_state"] = capture_state(self)
            except Exception:
                pass
        self._race_pc_on = True
        self.engine.stop()
        c = scene["color"]
        for d in devs:
            try:
                d.set_custom_mode()
                d.set_colors([RGBColor(*c)] * len(d.leds))
            except Exception as exc:
                LOG.warning("Course : %s : %s", d.name, exc)

    def show_test_color(self, rgb):
        """Même couleur sur le PC et sur les rubans, pour comparer les teintes."""
        for k in ["pc", "all"] + ["pc:" + d.name for d in self.backend.devices]:
            e = self.phone_leds.setdefault(k, {})
            e["color"], e["brightness"], e["on"] = list(rgb), 100, True
        self.remote_leds("pc", "color", list(rgb))
        self.rig.set_look(color=tuple(rgb), mode="static", power=True, brightness=100)
        self.rig_page.sync()

    def rig_synced(self):
        """Un réglage vient du téléphone : met la page à jour et l'enregistre."""
        self.rig_page.sync()
        self.rig_page.save_timer.start(500)

    def save_rig(self):
        self.cfg.data["rig_leds"] = self.rig.strips_config()
        look = self.rig.look.to_dict()
        look["power"] = getattr(self, "rig_user_power", True)    # pas l'extinction automatique
        self.cfg.data["rig_look"] = look
        self.cfg.data["rig_gain"] = list(self.rig.gain)
        self.cfg.save()

    def rig_power(self, on: bool):
        """Allume ou éteint les rubans sans toucher à leur réglage enregistré."""
        try:
            self.rig.set_look(power=on)
            self.rig_page.sync()
        except Exception as exc:
            LOG.warning("Rubans : %s", exc)

    def all_off(self):
        self.lights_are_off = True
        self.rig_power(False)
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
        self.race.stop()                # avant l'extinction : sinon une scène rallumerait le PC
        self.rig_power(False)
        try:                            # attend la confirmation d'envoi aux rubans (Bluetooth)
            self.rig.flush_off(2.5)
        except Exception as exc:
            LOG.warning("Rubans : %s", exc)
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
        if getattr(self, "rig_user_power", True):
            self.rig_power(True)
        self.rig.reconnect()
        if self.race.available:
            self.race.start()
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
        icon = QIcon(str(APP_ICON)) if (APP_ICON).exists() \
            else self.windowIcon()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        menu.addAction("Ouvrir Orbit", self.restore_from_tray)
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
                self.tray.showMessage(APP_NAME, "Orbit continue en arrière-plan "
                                      "(animations et écran LCD). Clic droit sur l'icône "
                                      "pour quitter.", self.tray.icon(), 4000)
                self.cfg["tray_told"] = True
            return
        self.engine.stop()
        self.stop_stats()
        self.stop_probe()
        self.save_rig()
        self.race.stop()
        self.trace_page.shutdown()
        self.rig.stop()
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

def build_qss(theme: Theme | None = None, accent: str | None = None,
              accent_text: str | None = None) -> str:
    """Feuille de style « Signal » : filets fins, une couleur d'accent, selon le thème."""
    th = theme or SPACERACE_THEME
    uq, uh = th.q, th.h
    TEXT, MUTED, TEAL, PERI = th.text, th.muted, th.teal, th.peri
    ERR = th.err
    accent = accent or th.peri
    accent_text = accent_text or th.accent_text
    mono = MONO_STACK
    disp = DISPLAY_STACK
    return f"""
    QWidget {{ color: {TEXT}; }}
    QMainWindow, #root, QScrollArea, QScrollArea > QWidget > QWidget,
    QStackedWidget, QStatusBar {{ background: transparent; }}
    QDialog, QMessageBox, QInputDialog, QFileDialog {{ background: {uh('#0C0C12')}; }}
    QToolTip {{ background: {uh('#111118')}; color: {TEXT}; border: 1px solid {uq(195, 160, 245, 0.35)};
                padding: 6px 9px; border-radius: 6px; }}
    #mono, #toast {{ font-family: {mono}; font-size: 8.5pt; }}
    #monoHint {{ font-family: {mono}; font-size: 8pt; color: {MUTED}; }}
    #statusPill {{ border: none; border-radius: 12px; background: {uq(255, 255, 255, 0.05)}; }}
    #langToggle {{ border: none; border-radius: 9px; background: {uq(255, 255, 255, 0.05)}; }}
    QPushButton#langBtn {{ background: transparent; border: none; border-radius: 7px;
                   padding: 3px 9px; color: {MUTED}; min-height: 0; }}
    QPushButton#langBtn:hover {{ color: {uh('white')}; background: transparent; border: none; }}
    QPushButton#langBtn:checked {{ background: {uq(195, 160, 245, 0.18)}; color: {TEAL};
                   border: none; }}
    QPushButton#tabBtn {{ background: transparent; border: none;
                  border-radius: 10px; padding: 5px 16px; min-height: 18px; color: {MUTED};
                  font-family: {disp}; font-size: 10pt; font-weight: 600; }}
    QPushButton#tabBtn:hover {{ color: {TEXT}; background: {uq(255, 255, 255, 0.06)};
                  border: none; }}
    QPushButton#tabBtn:checked {{ color: {TEAL}; background: {uq(195, 160, 245, 0.15)};
                  border: none; }}
    QFrame#stepRow {{ background: {uq(255, 255, 255, 0.035)}; border: none; border-radius: 12px; }}
    QPushButton#winBtn, QPushButton#winClose {{ background: transparent; border: none;
                  border-radius: 6px; padding: 0; color: {MUTED}; font-size: 10pt; }}
    QPushButton#winBtn:hover {{ background: {uq(255, 255, 255, 0.07)}; color: {TEXT}; }}
    QPushButton#winClose:hover {{ background: {uq(240, 98, 126, 0.85)}; color: {uh('white')}; }}
    #side {{ background: {uq(255, 255, 255, 0.012)};
             border-right: 1px solid {uq(255, 255, 255, 0.07)}; }}
    #sideSep {{ background: {uq(255, 255, 255, 0.07)}; border: none; }}
    #pageTitle {{ font-family: {disp}; font-size: 28pt; font-weight: 600; color: {uh('white')}; }}
    #subtitle {{ color: {uh('#A7A2BF')}; font-size: 10.5pt; }}
    #card {{ background: transparent; border: none; }}
    #hint {{ color: {MUTED}; }}
    #popupCard {{ background: {uq(12, 12, 18, 0.98)}; border: 1px solid {uq(195, 160, 245, 0.30)};
                  border-radius: 12px; }}
    #nav {{ background: transparent; border: none; outline: none; }}
    #nav::item {{ background: transparent; border: none; }}
    QPushButton#sideRow {{ background: transparent; border: none; border-radius: 8px;
                   padding: 0; text-align: left; }}
    QPushButton#sideRow:hover {{ background: {uq(255, 255, 255, 0.045)}; border: none; }}
    QPushButton#sideRow:pressed {{ background: {uq(195, 160, 245, 0.08)}; }}
    QPushButton {{ background: {uq(255, 255, 255, 0.06)}; border: none;
                   border-radius: 10px; padding: 8px 16px; min-height: 22px; color: {MUTED};
                   font-family: {mono}; font-size: 8.5pt; }}
    QPushButton:focus {{ background: {uq(195, 160, 245, 0.10)}; border: none; }}
    QPushButton:hover {{ background: {uq(195, 160, 245, 0.15)}; border: none; color: {TEXT}; }}
    QPushButton:pressed {{ background: {uq(195, 160, 245, 0.24)}; }}
    QPushButton:disabled {{ color: {uq(236, 234, 245, 0.30)}; background: {uq(255, 255, 255, 0.025)};
                            border: none; }}
    QPushButton#flatBtn {{ padding: 0 8px; min-height: 30px; }}
    QPushButton#primary {{ background: {TEAL}; color: {accent_text}; font-family: {disp};
                           font-size: 9.5pt; font-weight: 600; border: none;
                           border-radius: 10px; padding: 9px 20px; min-height: 24px; }}
    QPushButton#primary:hover {{ background: {uh('#D4B8F8')}; border: none; }}
    QPushButton#primary:pressed {{ background: {uh('#AB86EA')}; border: none; }}
    QPushButton#primary:disabled {{ background: {uq(195, 160, 245, 0.12)};
                                    color: {uq(236, 234, 245, 0.38)}; border: none; }}
    QPushButton#danger {{ background: {uq(255, 255, 255, 0.06)}; color: {MUTED}; border: none; }}
    QPushButton#danger:hover {{ color: {ERR}; border: none;
                                background: {uq(242, 154, 174, 0.14)}; }}
    QPushButton#addSwatch {{ background: {uq(255, 255, 255, 0.06)}; border: none;
                             border-radius: 14px; color: {MUTED}; font-size: 15pt; padding: 0; }}
    QPushButton#addSwatch:hover {{ border: none; color: {TEAL};
                                   background: {uq(195, 160, 245, 0.15)}; }}
    QPushButton#linkBtn {{ background: transparent; border: none; padding: 2px 0;
                           color: {MUTED}; font-family: {mono}; font-size: 8pt; text-align: left; }}
    QPushButton#linkBtn:hover {{ color: {TEAL}; background: transparent; border: none; }}
    QPushButton#pill {{ border-radius: 999px; padding: 5px 11px; font-size: 8.5pt; min-height: 18px; }}
    QPushButton#pill:checked {{ background: {uq(195, 160, 245, 0.18)}; color: {TEAL};
                                border: none; }}
    QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{ background: {uq(255, 255, 255, 0.05)};
                   border: 1px solid transparent; border-radius: 10px;
                   padding: 5px 10px; min-height: 20px; font-family: {mono}; font-size: 9pt;
                   selection-background-color: {PERI}; }}
    QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{
                   border: 1px solid transparent; background: {uq(255, 255, 255, 0.08)}; }}
    QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{
                   border: 1px solid {uq(195, 160, 245, 0.55)}; background: {uq(195, 160, 245, 0.05)}; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox QAbstractItemView {{ background: {uh('#111118')}; border: 1px solid {uq(195, 160, 245, 0.30)};
                   border-radius: 8px; selection-background-color: {uq(195, 160, 245, 0.18)};
                   outline: none; padding: 4px; }}
    QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button,
    QDoubleSpinBox::down-button {{ width: 18px; border: none; background: transparent; }}
    QSlider::groove:horizontal {{ height: 2px; background: {uq(255, 255, 255, 0.10)}; }}
    QSlider::sub-page:horizontal {{ background: {TEAL}; }}
    QSlider::handle:horizontal {{ background: {uh('white')}; width: 4px; height: 14px; margin: -6px 0;
                                  border-radius: 2px; }}
    QCheckBox {{ spacing: 9px; padding: 2px 0; }}
    QCheckBox:hover {{ color: {uh('white')}; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px;
                            border: 1px solid {uq(255, 255, 255, 0.24)}; background: {uq(0, 0, 0, 0.35)}; }}
    QCheckBox::indicator:hover {{ border: 1px solid {TEAL}; }}
    QCheckBox::indicator:checked {{ background: {TEAL}; border: 1px solid {uq(195, 160, 245, 0.8)}; }}
    QProgressBar {{ background: {uq(255, 255, 255, 0.04)}; border: 1px solid {uq(255, 255, 255, 0.08)};
                    border-radius: 6px; min-height: 16px; text-align: center; color: {TEXT};
                    font-family: {mono}; font-size: 8pt; }}
    QProgressBar::chunk {{ background: {TEAL}; border-radius: 5px; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 6px 2px; }}
    QScrollBar::handle:vertical {{ background: {uq(255, 255, 255, 0.12)}; border-radius: 3px;
                                   min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: {uq(195, 160, 245, 0.45)}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QMenu {{ background: {uh('#111118')}; border: 1px solid {uq(195, 160, 245, 0.28)}; border-radius: 8px;
             padding: 5px; }}
    QMenu::item {{ padding: 7px 18px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {uq(195, 160, 245, 0.16)}; }}
    #toast {{ padding: 2px 0; color: {MUTED}; }}
    #footer {{ background: transparent; border-top: 1px solid {uq(255, 255, 255, 0.06)}; }}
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
    if (APP_ICON).exists():
        app.setWindowIcon(QIcon(str(APP_ICON)))
    if sys.platform == "win32":  # icône propre dans la barre des tâches
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Orbit.App")
        except Exception:
            pass
    load_fonts()
    base = QFont("Segoe UI Variable Text")
    base.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    base.setPointSizeF(10)
    app.setFont(base)        # police de base ; la feuille de style n'impose pas de police globale
    app.setStyleSheet(build_qss())
    app.setQuitOnLastWindowClosed(False)
    font_job = None
    if fonts_missing():           # Space Grotesk et JetBrains Mono, une seule fois
        font_job = FontJob()
        font_job.done.connect(lambda ok: ok and (load_fonts(), app.setStyleSheet(build_qss())))
        font_job.start()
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
