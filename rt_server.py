# -*- coding: utf-8 -*-
"""RaceTrace, partie 4 : petit serveur local qui alimente la page d'analyse.

Il n'écoute que sur ce PC (127.0.0.1), sur un port choisi au hasard, et refuse toute demande sans
la clé tirée au démarrage. Il démarre avec Orbit, pour que « ok ingé » réponde page fermée. Utilisable aussi sans Orbit :
    py rt_server.py            (ouvre l'analyse dans le navigateur)
"""
from __future__ import annotations

import hmac
import http.server
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import rt_inge
import rt_store

MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".ttf": "font/ttf", ".json": "application/json"}
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class CoachServer:
    def __init__(self, store: rt_store.Store, assets: Path, recorder=None, fonts: Path | None = None,
                 version: str = "", log=None, hooks: dict | None = None):
        self.store, self.assets, self.rec = store, Path(assets), recorder
        self.fonts = Path(fonts) if fonts else None
        self.version = version
        self.log = log or (lambda *a: None)
        self.hooks = hooks or {}
        self.key = secrets.token_urlsafe(18)
        self.httpd = None
        self.rev = 0                          # change quand un tour ou une séance est ajouté
        self.job = {"state": "", "text": ""}  # import ou installation en cours
        self._job_lock = threading.Lock()
        self.inge = rt_inge.Inge(store, recorder, self.hooks.get("setup"), self.log)
        self.link = None

    # --- cycle de vie ---
    def start(self) -> str:
        if self.httpd is None:
            self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
            self.httpd.daemon_threads = True
            threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 1.0},
                             name="racetrace-web", daemon=True).start()
        return self.url

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/?k={self.key}" if self.httpd else ""

    def write_link(self, path: Path):
        """Adresse et clé du moment pour VoiceRace (« ok ingé »), dans le dossier de données de ton compte."""
        self.start()
        rt_store._write_json(Path(path), {"url": f"http://127.0.0.1:{self.httpd.server_address[1]}", "key": self.key})
        self.link = Path(path)

    def ask(self, q: str, sid: str | None = None, speak: bool = False) -> dict:
        r = self.inge.ask(q, sid)
        r["spoken"] = bool(speak and "say" in self.hooks and self.hooks["say"](r["say"]))
        return r

    def stop(self):
        k, self.link = self.link, None
        if k is not None:                     # seulement le nôtre : une autre fenêtre d'Orbit a pu prendre la suite
            if (rt_store._read_json(k) or {}).get("key") == self.key:
                k.unlink(missing_ok=True)
        h, self.httpd = self.httpd, None
        if h is not None:
            threading.Thread(target=lambda: (h.shutdown(), h.server_close()), daemon=True).start()

    def bump(self):
        self.rev += 1

    # --- commandes ---
    def api_get(self, path: str, q: dict):
        s = self.store

        def one(k, d=None):
            v = q.get(k)
            return v[0] if v else d
        if path == "state":
            return {"sessions": s.sessions(), "prefs": s.prefs(), "rec": self.rec_state(), "rev": self.rev, "version": self.version,
                    "demo": (self.assets / "demo.zip").is_file(), "game": str(s.game_dir or ""), "size": s.size(),
                    "options": self.hooks["options"]() if "options" in self.hooks else {}}
        if path == "live":
            return {"rec": self.rec_state(), "rev": self.rev, "job": dict(self.job)}
        if path == "report":
            return s.report(one("id"), one("ref"))
        if path == "map":
            return s.map(one("id"))
        if path == "trace":
            return s.traces(one("id"), int(one("n")), one("on"))
        if path == "rivals":
            return s.rivals(one("id"))
        if path == "rival":
            return s.rival_trace(one("id"), int(one("i")))
        if path == "progress":
            return s.progress(one("id"))
        if path == "inge":
            return {"past": self.inge.past}
        if path == "voix":
            return self.hooks["voix"].state() if self.hooks.get("voix") else {}
        if path == "setups":
            return s.setups(one("id"), self.hooks.get("setup"))
        if path == "drivers":
            return s.drivers(one("q", ""), one("track"))
        if path == "files":
            return s.game_files()
        raise KeyError(path)

    def api_post(self, path: str, d: dict):
        s = self.store
        if path == "rename":
            s.rename_corner(d["id"], int(d["i"]), str(d.get("name") or ""))
        elif path == "ask":                      # question à l'ingé (page ou « ok ingé »)
            return self.ask(str(d.get("q") or ""), d.get("id") or None, bool(d.get("speak")))
        elif path == "voix":                     # voix de l'ingé : choisir (installe au besoin) ou écouter
            v = self.hooks["voix"]
            if d.get("voice"):
                v.choose(str(d["voice"]))
            else:
                r = self.ask("virage 8" if self.store.sessions() else "aide", None, True)
                return dict(v.state(), said=r["spoken"])
            return v.state()
        elif path == "goal":
            t = d.get("t")
            s.set_goal(d["id"], float(t) if t else None)
        elif path == "level":
            s.set_level_row(d["id"], str(d["name"]))
        elif path == "delete":
            s.delete(d["id"])
            self.bump()
        elif path == "guest":
            self.rename_guest(d["id"], str(d.get("name") or ""))
        elif path == "import":
            self.start_import([str(n) for n in d["names"]], str(d.get("guest") or ""))
        elif path == "demo":
            return {"id": self.load_demo()}
        elif path == "channels":
            s.set_pref("ch", [str(x)[:8] for x in d["ch"]][:20])
        elif path == "fx":                       # effets animés de la page : oui ou non
            s.set_pref("fx", bool(d.get("value")))
        elif path == "option":
            if "set_option" in self.hooks:
                self.hooks["set_option"](str(d["name"]), d.get("value"))
        else:
            raise KeyError(path)
        return {"ok": True}

    def rename_guest(self, sid: str, name: str):
        d = self.store._path(sid)
        m = rt_store._read_json(d / "session.json")
        name = re.sub(r"[\x00-\x1f<>]", "", name).strip()[:40]
        if name:
            m["guest"] = name
        else:
            m.pop("guest", None)
        rt_store._write_json(d / "session.json", m, indent=1)
        (d / "report.json").unlink(missing_ok=True)
        self.bump()

    def rec_state(self) -> dict:
        r = self.rec
        if r is None:
            return {"state": "none"}
        return dict(r.state, enabled=r.enabled, available=r.available)

    # --- imports ---
    def _run_job(self, work):
        with self._job_lock:
            if self.job["state"] == "run":
                raise ValueError("Un import est déjà en cours.")
            self.job = {"state": "run", "text": "Préparation…"}

        def go():
            try:
                work()
            except Exception as exc:
                self.log("RaceTrace, import : %s: %s", type(exc).__name__, exc)
                self.job = {"state": "err", "text": str(exc) or type(exc).__name__}
            self.bump()
        threading.Thread(target=go, name="racetrace-import", daemon=True).start()

    def start_import(self, names: list, guest: str):
        base = self.store.telemetry_dir()
        if base is None:
            raise ValueError("Dossier du jeu introuvable.")
        ok = {f["name"] for f in self.store.game_files()["files"]}
        todo = [base / n for n in names if n in ok]
        if not todo:
            raise ValueError("Fichier introuvable.")
        self._run_job(lambda: self._import_all(todo, guest))

    def _import_all(self, paths: list, guest: str, cleanup=False):
        self._need_reader()
        done, bad, last = 0, [], None
        for i, p in enumerate(paths, 1):
            self.job = {"state": "run", "text": f"Lecture de {p.name} ({i} sur {len(paths)})…"}
            try:
                last = self.store.import_duckdb(p, guest)
                done += 1
            except Exception as exc:
                self.log("RaceTrace, import %s : %s", p.name, exc)
                bad.append(f"{p.name} : {exc}")
            finally:
                if cleanup:
                    p.unlink(missing_ok=True)
        if not done:
            raise ValueError(bad[0] if bad else "Rien à importer.")
        self.job = {"state": "ok", "id": last, "text": f"{done} séance(s) importée(s)."
                    + (f" {len(bad)} fichier(s) ignoré(s) : {bad[0]}" if bad else "")}

    def _need_reader(self):
        if rt_store.have_duckdb():
            return
        self.job = {"state": "run", "text": "Installation du lecteur de fichiers du jeu (une seule fois, environ 30 Mo)…"}
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            exe = exe.with_name("python.exe")
        r = subprocess.run([str(exe), "-m", "pip", "install", "--only-binary=:all:", "duckdb"], capture_output=True,
                           text=True, timeout=600, creationflags=NO_WINDOW)
        import importlib
        importlib.invalidate_caches()
        if r.returncode != 0 or not rt_store.have_duckdb():
            self.log("RaceTrace, pip duckdb : %s", (r.stderr or r.stdout)[-800:])
            raise ValueError("Le lecteur de fichiers du jeu n'a pas pu s'installer (connexion ou version de Python). "
                             "L'enregistrement par Orbit, lui, fonctionne sans.")

    def upload(self, stream, length: int, name: str, guest: str):
        if not name.lower().endswith(".duckdb"):
            raise ValueError("Choisis un fichier .duckdb (dossier UserData\\Telemetry du jeu).")
        if not 0 < length < 3_000_000_000:
            raise ValueError("Fichier trop volumineux.")
        tmpd = self.store.root / "tmp"
        tmpd.mkdir(exist_ok=True)
        p = tmpd / (re.sub(r"[^\w.\- ]", "_", Path(name).name)[-120:])
        left = length
        with open(p, "wb") as f:
            while left > 0:
                b = stream.read(min(1 << 20, left))
                if not b:
                    break
                f.write(b)
                left -= len(b)
        if left:
            p.unlink(missing_ok=True)
            raise ValueError("Envoi interrompu.")
        self._run_job(lambda: self._import_all([p], guest, cleanup=True))

    def load_demo(self) -> str:
        """Séance simulée, pour découvrir la page avant d'avoir roulé."""
        import zipfile
        with zipfile.ZipFile(self.assets / "demo.zip") as z:
            tops = {n.split("/", 1)[0] for n in z.namelist()}
            sid = sorted(tops)[-1]
            for n in z.namelist():
                parts = n.split("/")
                if len(parts) == 2 and all(re.fullmatch(r"[\w.\-]+", x) for x in parts) and ".." not in n:
                    dest = self.store.sess / parts[0] / parts[1]
                    if not dest.exists() or parts[1] in ("session.json", "setups.json"):
                        dest.parent.mkdir(exist_ok=True)
                        dest.write_bytes(z.read(n))
        for n in tops:                           # l'exemple a pu gagner des réglages depuis la version d'avant
            (self.store.sess / n / "report.json").unlink(missing_ok=True)
            self.store._mem.pop(n, None)
        self.bump()
        return sid

    # --- HTTP ---
    def _handler(server):
        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):
                pass

            def _send(self, code: int, body: bytes, ctype: str, cache: bool = False):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "max-age=3600" if cache else "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                if ctype.startswith("text/html"):
                    self.send_header("Content-Security-Policy",
                                     "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _json(self, code, data):
                self._send(code, json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=rt_store._plain).encode("utf-8"),
                           "application/json")

            def _host_ok(self) -> bool:
                h = (self.headers.get("Host") or "").rsplit(":", 1)[0]
                return h in ("127.0.0.1", "localhost")

            def _key_ok(self, q) -> bool:
                k = self.headers.get("X-Key") or (q.get("k") or [""])[0]
                return hmac.compare_digest(k, server.key)

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if not self._host_ok():
                    return self._json(403, {"error": "hôte refusé"})
                if u.path.startswith("/api/"):
                    if not self._key_ok(q):
                        return self._json(403, {"error": "clé absente"})
                    return self._call(lambda: server.api_get(u.path[5:], q))
                if u.path == "/":
                    if not self._key_ok(q):
                        return self._send(403, "Ouvre cette page depuis Orbit.".encode(), "text/plain; charset=utf-8")
                    return self._file(server.assets / "index.html")
                m = re.fullmatch(r"/(app\.js|charts\.js|fx\.js|hero\.js|app\.css)", u.path)
                if m:
                    return self._file(server.assets / m.group(1))
                m = re.fullmatch(r"/font/([A-Za-z]+-\d{3}\.ttf)", u.path)
                if m and server.fonts is not None:
                    return self._file(server.fonts / m.group(1), True)
                return self._send(404, b"", "text/plain")

            def _file(self, p: Path, cache=False):
                try:
                    return self._send(200, p.read_bytes(), MIME.get(p.suffix, "application/octet-stream"), cache)
                except OSError:
                    return self._send(404, b"", "text/plain")

            def _call(self, fn):
                try:
                    self._json(200, fn())
                except (ConnectionError, BrokenPipeError):
                    pass
                except (KeyError, IndexError) as exc:
                    self._json(404, {"error": f"Introuvable : {exc}"})
                except (ValueError, rt_store.DuckError) as exc:
                    self._json(400, {"error": str(exc)})
                except Exception as exc:
                    import traceback
                    server.log("RaceTrace, %s : %s", self.path.split("?")[0], traceback.format_exc()[-1500:])
                    self._json(500, {"error": f"{type(exc).__name__} : {exc}"})

            def do_POST(self):
                u = urlparse(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                if not self._host_ok() or not hmac.compare_digest(self.headers.get("X-Key") or "", server.key):
                    self.close_connection = True
                    return self._json(403, {"error": "clé absente"})
                if u.path == "/api/upload":
                    q = parse_qs(u.query)
                    return self._call(lambda: server.upload(self.rfile, n, (q.get("name") or [""])[0], (q.get("guest") or [""])[0]) or {"ok": True})
                if n > 200_000:
                    self.close_connection = True
                    return self._json(413, {"error": "trop long"})
                raw = self.rfile.read(n)

                def go():
                    d = json.loads(raw or b"{}")
                    if not isinstance(d, dict):
                        raise ValueError("demande invalide")
                    return server.api_post(u.path[5:], d)
                return self._call(go)
        return H


def default_root() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Luminescent" / "racetrace"


def find_game(saved: str | None = None) -> Path | None:
    """Dossier du jeu, sans rien créer dedans."""
    try:
        import liveries
        cands = ([Path(saved)] if saved else []) + [lib / "steamapps" / "common" / liveries.GAME for lib in liveries._steam_libraries()]
        for g in cands:
            if (g / "UserData").is_dir():
                return g
    except Exception:
        pass
    return None


def main():
    import webbrowser
    here = Path(__file__).resolve().parent
    st = rt_store.Store(default_root(), here / "assets" / "racetrace", log=lambda *a: print(a[0] % a[1:] if len(a) > 1 else a[0]))
    st.game_dir = find_game()
    srv = CoachServer(st, here / "assets" / "racetrace", None, default_root().parent / "fonts")
    url = srv.start()
    print("RaceTrace :", url, "\n(Ctrl+C pour quitter)")
    webbrowser.open(url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
