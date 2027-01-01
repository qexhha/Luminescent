"""RushSync : synchronisation de plusieurs rushs vidéo (casque VR, téléphone, webcam...)
à partir d'un repère sonore commun (un clap, ou n'importe quel bruit que toutes les
caméras ont capté au même instant réel).

Ce module ne dépend que de numpy et de ffmpeg (exécutable externe) : aucun PySide6 ici,
pour qu'il reste testable seul et ne touche à rien d'autre dans Luminescent.

Rien n'écrase jamais un fichier d'origine : on ne fait que lire les rushs, et on écrit
les copies synchronisées dans un dossier de sortie séparé, choisi par l'utilisateur.

Exécuter ce fichier directement (`python rushsync_core.py --selftest`) rejoue le test
synthétique de la fonction de corrélation, sans ffmpeg ni fichier vidéo.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000          # fréquence d'analyse audio (largement suffisant pour un clap)
DEFAULT_WINDOW_S = 60.0       # on n'analyse que les N premières secondes de chaque rush


class RushSyncError(Exception):
    """Erreur attendue (ffmpeg manquant, fichier illisible, etc.), affichable telle quelle."""


@dataclass
class RushFile:
    path: Path
    duration_s: float | None = None   # rempli par probe_duration()
    offset_s: float | None = None     # rempli par compute_offsets() : décalage brut / pivot
    trim_s: float | None = None       # décalage final à couper en tête pour l'export


# --------------------------------------------------------------------------------------
# ffmpeg : détection (jamais de téléchargement automatique depuis ce module)
# --------------------------------------------------------------------------------------

def find_ffmpeg(extra_dir: Path | None = None) -> str | None:
    """Cherche ffmpeg : d'abord à côté de Luminescent (assets/rushsync/ffmpeg.exe, si Mat
    l'y a déposé), puis dans le PATH. Ne télécharge jamais rien tout seul."""
    if extra_dir is not None:
        candidate = extra_dir / "ffmpeg.exe"
        if candidate.is_file():
            return str(candidate)
        candidate = extra_dir / "ffmpeg"
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("ffmpeg")
    return found


def find_ffprobe(ffmpeg_path: str | None) -> str | None:
    if ffmpeg_path:
        p = Path(ffmpeg_path)
        sibling = p.with_name("ffprobe" + p.suffix)
        if sibling.is_file():
            return str(sibling)
    return shutil.which("ffprobe")


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    # creationflags masque la console ffmpeg/ffprobe, mais n'existe que sous Windows
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(cmd, capture_output=True, **kwargs)


# --------------------------------------------------------------------------------------
# Lecture des rushs
# --------------------------------------------------------------------------------------

def probe_duration(ffprobe: str, path: Path) -> float:
    r = _run([ffprobe, "-v", "error", "-show_entries", "format=duration",
              "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
    if r.returncode != 0:
        raise RushSyncError(f"ffprobe a échoué sur {path.name} : "
                             f"{r.stderr.decode('utf-8', 'replace').strip()[:300]}")
    try:
        return float(r.stdout.decode("utf-8", "replace").strip())
    except ValueError:
        raise RushSyncError(f"durée illisible pour {path.name}")


def _extract_audio_window(ffmpeg: str, path: Path, window_s: float, tmp_wav: Path) -> np.ndarray:
    """Extrait les `window_s` premières secondes de la piste audio en mono 16 kHz, et les
    retourne comme tableau numpy float32. Lève RushSyncError si le fichier n'a pas de son."""
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(path), "-t", str(window_s),
           "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "wav", str(tmp_wav)]
    r = _run(cmd)
    if r.returncode != 0 or not tmp_wav.is_file() or tmp_wav.stat().st_size < 100:
        raise RushSyncError(f"pas de son exploitable dans {path.name} (ffmpeg : "
                             f"{r.stderr.decode('utf-8', 'replace').strip()[:300]})")
    import wave
    with wave.open(str(tmp_wav), "rb") as w:
        n = w.getnframes()
        raw = w.readframes(n)
        sampwidth = w.getsampwidth()
    if sampwidth == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64)
    elif sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0)
    else:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64)
    if data.size == 0:
        raise RushSyncError(f"piste audio vide dans {path.name}")
    return data


# --------------------------------------------------------------------------------------
# Cœur mathématique : décalage entre deux pistes audio (testé isolément, voir self_test())
# --------------------------------------------------------------------------------------

def find_lag(ref: np.ndarray, sig: np.ndarray, sr: int = SAMPLE_RATE) -> float:
    """Retourne le décalage `lag` (en secondes) du repère commun (clap, etc.) entre les
    deux pistes : lag = instant du repère dans `sig` (mesuré depuis le début de sig)
    MOINS instant du repère dans `ref` (mesuré depuis le début de ref).

    - lag > 0 : le repère arrive plus tard dans `sig` que dans `ref` -> `sig` a commencé
      à enregistrer plus tôt (il a plus de rab en tête) -> pour aligner, couper `lag`
      secondes au début de `sig`.
    - lag < 0 : c'est l'inverse -> couper `-lag` secondes au début de `ref`.

    Validé par un test synthétique (voir self_test) : précision à la milliseconde près
    tant que les deux pistes contiennent bien le même évènement sonore.
    """
    ref = np.asarray(ref, dtype=np.float64)
    sig = np.asarray(sig, dtype=np.float64)
    # on retire la moyenne pour ne pas laisser un décalage DC polluer la corrélation
    ref = ref - ref.mean()
    sig = sig - sig.mean()
    n = len(ref) + len(sig)
    nfft = 1
    while nfft < n:
        nfft *= 2
    R = np.fft.rfft(ref, nfft)
    S = np.fft.rfft(sig, nfft)
    corr = np.fft.irfft(R * np.conj(S), nfft)
    idx = int(np.argmax(corr))
    if idx > nfft // 2:
        idx -= nfft
    return -idx / sr


@dataclass
class OffsetResult:
    offsets_s: list[float]      # décalage brut de chaque fichier par rapport au fichier 0
    trims_s: list[float]        # >= 0 : secondes à couper en tête de chaque fichier à l'export
    confidence: list[float]     # pic de corrélation normalisé (repère grossier de fiabilité)


def compute_offsets(ffmpeg: str, files: list[Path],
                     window_s: float = DEFAULT_WINDOW_S,
                     progress_cb=None) -> OffsetResult:
    """Calcule, pour chaque fichier de `files`, le décalage par rapport au premier
    (pivot), puis les coupes en tête (>= 0) à appliquer pour que le repère sonore
    commun tombe au même instant de sortie dans toutes les vidéos.

    `progress_cb(i, total, label)` est appelé pour chaque étape, si fourni.
    """
    if len(files) < 2:
        raise RushSyncError("il faut au moins 2 rushs pour synchroniser quelque chose")
    import tempfile
    tracks: list[np.ndarray] = []
    with tempfile.TemporaryDirectory(prefix="rushsync_") as tmp:
        tmp = Path(tmp)
        for i, f in enumerate(files):
            if progress_cb:
                progress_cb(i, len(files), f.name)
            tracks.append(_extract_audio_window(ffmpeg, f, window_s, tmp / f"a{i}.wav"))

    ref = tracks[0]
    offsets = [0.0]
    confidence = [1.0]
    for i in range(1, len(tracks)):
        lag = find_lag(ref, tracks[i])
        offsets.append(lag)
        # confiance grossière : corrélation normalisée au décalage trouvé, 0..1
        confidence.append(_peak_confidence(ref, tracks[i], lag))

    min_off = min(offsets)
    trims = [o - min_off for o in offsets]
    return OffsetResult(offsets_s=offsets, trims_s=trims, confidence=confidence)


def _peak_confidence(ref: np.ndarray, sig: np.ndarray, lag_s: float, sr: int = SAMPLE_RATE) -> float:
    """Indicateur 0..1 : à quel point le pic de corrélation domine le bruit de fond.
    Sert uniquement à prévenir Mat qu'un résultat est douteux (ex : pas de son commun) ;
    ce n'est pas une probabilité exacte."""
    shift = int(round(lag_s * sr))
    if shift >= 0:
        a, b = ref[shift:], sig[: len(ref) - shift if shift < len(ref) else 0]
    else:
        a, b = ref[: len(ref) + shift if -shift < len(ref) else 0], sig[-shift:]
    n = min(len(a), len(b))
    if n < sr // 4:       # moins de 0,25 s de recouvrement : rien de fiable
        return 0.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    denom = (np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-9:
        return 0.0
    return float(np.clip(abs(np.dot(a, b)) / denom, 0.0, 1.0))


# --------------------------------------------------------------------------------------
# Export : copies synchronisées, jamais les fichiers d'origine
# --------------------------------------------------------------------------------------

def has_nvenc(ffmpeg: str) -> bool:
    """Vérifie que h264_nvenc encode vraiment (pas juste listé : le GPU peut être pris,
    le pilote absent, etc.) avec un essai d'une image, avant de s'en servir pour l'export."""
    r = _run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=1:d=0.1",
              "-frames:v", "1", "-c:v", "h264_nvenc", "-f", "null", "-"])
    return r.returncode == 0


def export_synced(ffmpeg: str, files: list[Path], trims_s: list[float], out_dir: Path,
                   use_nvenc: bool = True, progress_cb=None) -> list[Path]:
    """Écrit, pour chaque fichier, une copie recoupée en tête (`trims_s[i]` secondes)
    dans `out_dir`, avec le suffixe `_sync`. Ne modifie ni ne supprime jamais l'original.
    Si un fichier de sortie existe déjà, un compteur est ajouté pour ne rien écraser."""
    if len(files) != len(trims_s):
        raise RushSyncError("nombre de fichiers et de décalages différent (bug interne)")
    out_dir.mkdir(parents=True, exist_ok=True)
    nvenc = use_nvenc and has_nvenc(ffmpeg)
    outputs: list[Path] = []
    for i, (f, trim) in enumerate(zip(files, trims_s)):
        if progress_cb:
            progress_cb(i, len(files), f.name)
        dest = out_dir / f"{f.stem}_sync{f.suffix or '.mp4'}"
        n = 1
        while dest.exists():
            dest = out_dir / f"{f.stem}_sync_{n}{f.suffix or '.mp4'}"
            n += 1
        if trim <= 0.02:          # rien à couper (déjà aligné / pivot) : simple copie propre
            cmd = [ffmpeg, "-y", "-v", "error", "-i", str(f),
                   "-c:v", "copy", "-c:a", "copy", str(dest)]
            r = _run(cmd)
        else:
            # coupe précise (ré-encodage : -ss après -i pour tomber pile sur la frame,
            # pas seulement sur la clé GOP la plus proche). Repli automatique sur le CPU
            # si le GPU refuse au moment même (occupé par le jeu/VR, pilote, etc.).
            def _encode(use_gpu: bool):
                video_codec = (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "18"] if use_gpu
                               else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"])
                c = [ffmpeg, "-y", "-v", "error", "-i", str(f), "-ss", f"{trim:.3f}",
                     *video_codec, "-c:a", "aac", "-b:a", "192k", str(dest)]
                return _run(c)
            r = _encode(nvenc)
            if (r.returncode != 0 or not dest.is_file()) and nvenc:
                r = _encode(False)     # repli CPU, une seule fois
        if r.returncode != 0 or not dest.is_file():
            raise RushSyncError(f"export échoué pour {f.name} : "
                                 f"{r.stderr.decode('utf-8', 'replace').strip()[:400]}")
        outputs.append(dest)
    return outputs


# --------------------------------------------------------------------------------------
# Auto-test (sans ffmpeg ni vidéo : uniquement la partie mathématique)
# --------------------------------------------------------------------------------------

def self_test() -> bool:
    rng = np.random.default_rng(7)
    sr = SAMPLE_RATE
    base = rng.standard_normal(sr * 30).astype(np.float64)
    ok = True
    for lag_true in (2.37, -1.10, 0.05, 9.999, -14.2, 0.0):
        shift = int(round(lag_true * sr))
        if shift >= 0:
            ref = base[shift: shift + sr * 15]
            sig = base[: sr * 15]
        else:
            ref = base[: sr * 15]
            sig = base[-shift: -shift + sr * 15]
        noisy = sig + rng.standard_normal(len(sig)) * 0.6
        est = find_lag(ref, noisy, sr)
        err_ms = abs(est - lag_true) * 1000
        status = "ok" if err_ms < 5 else "ECHEC"
        print(f"[{status}] vrai={lag_true:8.3f}s  estime={est:8.3f}s  ecart={err_ms:.1f} ms")
        if err_ms >= 5:
            ok = False
    return ok


if __name__ == "__main__":
    import sys as _sys
    if "--selftest" in _sys.argv:
        _sys.exit(0 if self_test() else 1)
    print(__doc__)
