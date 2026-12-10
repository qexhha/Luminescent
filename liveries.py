"""Installation des livrées de Le Mans Ultimate (sans Qt, testable).

LMU lit les livrées dans <jeu>\\UserData\\Liveries : fichiers .tga (customskin et customskin_region).
Ce module trouve le dossier du jeu, puis installe un .zip ou un .tga SANS jamais écraser un
fichier existant : en cas de collision, les fichiers vont dans un sous-dossier portant le nom de
l'archive. Le contenu d'un zip n'est jamais écrit hors du dossier cible."""
from __future__ import annotations

import os
import re
import shutil
import sys
import zipfile
from pathlib import Path, PurePosixPath

GAME = "Le Mans Ultimate"
WANTED = (".tga", ".dds")


def _steam_libraries() -> list[Path]:
    libs: list[Path] = []
    roots: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg
            for hive, sub, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                   (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam",
                                    "InstallPath")):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        roots.append(Path(winreg.QueryValueEx(k, val)[0]))
                except OSError:
                    pass
        except ImportError:
            pass
        for env in ("ProgramFiles(x86)", "ProgramFiles"):
            if os.environ.get(env):
                roots.append(Path(os.environ[env]) / "Steam")
    else:
        roots.append(Path.home() / ".steam" / "steam")
    for root in roots:
        libs.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        try:
            for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                libs.append(Path(m.group(1).replace("\\\\", "\\")))
        except OSError:
            pass
    seen, out = set(), []
    for p in libs:
        if str(p).lower() not in seen:
            seen.add(str(p).lower())
            out.append(p)
    return out


def find_liveries_dir(saved: str | None = None) -> Path | None:
    """Dossier UserData\\Liveries (créé s'il manque, si le jeu est trouvé). `saved` : choix déjà fait."""
    cands: list[Path] = []
    if saved:
        cands.append(Path(saved))
    cands += [lib / "steamapps" / "common" / GAME for lib in _steam_libraries()]
    for game in cands:
        if (game / "UserData").is_dir():
            d = game / "UserData" / "Liveries"
            d.mkdir(parents=True, exist_ok=True)
            return d
        if game.name.lower() == "liveries" and game.is_dir():
            return game
    return None


def _safe_parts(name: str) -> list[str] | None:
    p = PurePosixPath(name.replace("\\", "/"))
    if p.is_absolute() or any(part in ("..", "") for part in p.parts) or ":" in name:
        return None
    return list(p.parts)


def install(src: Path, dest: Path) -> dict:
    """Installe `src` (.zip ou .tga/.dds) dans `dest`. Retourne {ok, files, subdir, skipped, error}."""
    res = {"ok": False, "files": [], "subdir": None, "skipped": 0, "error": None}
    ext = src.suffix.lower()
    stem = re.sub(r"[^\w .()-]", "_", src.stem).strip() or "livery"
    if ext in WANTED:
        items = [([src.name], lambda s=src: s.read_bytes())]
    elif ext == ".zip":
        try:
            zf = zipfile.ZipFile(src)
        except zipfile.BadZipFile:
            res["error"] = "archive illisible"
            return res
        items = []
        for info in zf.infolist():
            if info.is_dir() or not info.filename.lower().endswith(WANTED):
                if not info.is_dir():
                    res["skipped"] += 1
                continue
            parts = _safe_parts(info.filename)
            if parts is None:
                res["skipped"] += 1
                continue
            items.append((parts, lambda i=info, z=zf: z.read(i)))
    else:
        res["error"] = f"format non géré ({ext or 'sans extension'})"
        return res
    if not items:
        res["error"] = "aucun fichier de livrée (.tga) dans l'archive"
        return res
    base = dest
    if any((dest.joinpath(*parts)).exists() for parts, _ in items):
        base = dest / stem                      # jamais d'écrasement
        res["subdir"] = stem
        n = 1
        while base.exists() and any((base.joinpath(*parts)).exists() for parts, _ in items):
            base = dest / f"{stem} ({n})"
            res["subdir"] = base.name
            n += 1
    for parts, read in items:
        target = base.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(read())
        res["files"].append(str(target.relative_to(dest)))
    res["ok"] = True
    return res
