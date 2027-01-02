# -*- coding: utf-8 -*-
"""La voix naturelle de l'ingé. Programme à part, lancé par Orbit dans son propre environnement Python
(%LOCALAPPDATA%\\OrbitVoix) : le calcul de la voix ne ralentit ni l'interface ni l'enregistrement des tours.

Orbit lui écrit une commande JSON par ligne, il répond de la même façon. Il s'arrête tout seul si Orbit se ferme.
Tout est calculé sur ce PC, par le processeur : ni la carte graphique ni Internet ne servent pendant la course.

  Estelle     : Pocket TTS, de Kyutai (code MIT, modèle CC BY 4.0), la voix française du catalogue
  Homme 1 à 5 : Supertonic 3, de Supertone (code MIT, modèle OpenRAIL-M)
"""
from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time

WINDOWS = sys.platform == "win32"


def sentences(text: str) -> list:
    """Découpe aux fins de phrase ; une phrase de un ou deux mots rejoint sa voisine (seule, elle est mal dite)."""
    out = []
    for s in re.split(r"(?<=[.!?])\s+", text.strip()):
        if out and (len(s.split()) < 3 or len(out[-1].split()) < 3):
            out[-1] += " " + s
        elif s:
            out.append(s)
    return out


class Estelle:
    def __init__(self):
        from pocket_tts import TTSModel
        self.model = TTSModel.load_model(language="french")
        self.rate = int(self.model.sample_rate)
        self.voice = self.model.get_state_for_audio_prompt("estelle")

    def stream(self, text, stop):
        for chunk in self.model.generate_audio_stream(self.voice, text, stop=stop):
            yield chunk.detach().cpu().numpy()


class Homme:
    def __init__(self, n: str):
        from supertonic import TTS
        try:
            self.tts = TTS(auto_download=True, intra_op_num_threads=2, inter_op_num_threads=1)
        except TypeError:
            self.tts = TTS(auto_download=True)
        self.style = self.tts.get_voice_style(voice_name="M" + n)
        self.rate = int(getattr(self.tts, "sample_rate", 44100))

    def stream(self, text, stop):
        import numpy as np
        for s in sentences(text):
            if stop.is_set():
                return
            wav, dur = self.tts.synthesize(s, voice_style=self.style, lang="fr", total_steps=10, speed=1.02)
            wav = np.asarray(wav, "float32").reshape(-1)
            n = int(float(np.asarray(dur).reshape(-1)[0]) * self.rate)
            yield wav[:n] if 0 < n < len(wav) else wav
            yield np.zeros(int(self.rate * 0.16), "float32")


def load(voice: str):
    return Estelle() if voice == "estelle" else Homme(voice[1:])


class Player:
    """Sortie son par défaut de Windows, redemandée à chaque phrase : le casque a pu prendre la place des enceintes."""

    def __init__(self, sd, rate: int):
        self.sd, self.rate = sd, rate
        self.buf, self.left = [], 0
        self.lock = threading.Lock()
        self.over = threading.Event()
        self.ending = self.cut = False
        self.stream = None

    def feed(self, a):
        with self.lock:
            self.buf.append(a)
            self.left += len(a)

    def start(self):
        try:                                     # sans ça, PortAudio garde la sortie choisie au premier son
            self.sd._terminate()
            self.sd._initialize()
        except Exception:
            pass
        self.stream = self.sd.OutputStream(samplerate=self.rate, channels=1, dtype="float32", callback=self.fill,
                                           finished_callback=self.over.set)
        self.stream.start()

    def fill(self, out, frames, _time, _status):
        out[:] = 0
        k = 0
        with self.lock:
            while k < frames and self.buf:
                a = self.buf[0]
                n = min(frames - k, len(a))
                out[k:k + n, 0] = a[:n]
                k += n
                self.left -= n
                if n == len(a):
                    self.buf.pop(0)
                else:
                    self.buf[0] = a[n:]
            empty = not self.buf
        if self.cut:                             # on te coupe la parole : fondu très court, pas de claquement
            n = min(frames, self.rate // 60)
            out[:n, 0] *= [1 - i / n for i in range(n)]
            out[n:] = 0
            raise self.sd.CallbackStop
        if empty and self.ending:
            raise self.sd.CallbackStop

    def close(self):
        if self.stream is not None:
            self.stream.close()


class Service:
    def __init__(self, voice: str, send, sd=None, loader=load):
        self.name, self.send, self.loader = voice, send, loader
        self.sd = sd
        self.q = queue.Queue()
        self.stop = threading.Event()            # coupe la phrase en cours
        self.cut_at = 0                          # les phrases plus anciennes que celle-ci ne seront pas dites
        self.ratio = 0.5                         # temps de calcul / durée dite, mesuré au fil des phrases
        self.engine = None

    def command(self, d: dict):
        """Appelé par le fil qui lit les commandes : couper est immédiat, le reste attend son tour."""
        if d.get("cmd") == "stop" or d.get("cut"):
            self.cut_at = int(d.get("id") or 0)
            self.stop.set()
        self.q.put(d)

    def run(self):
        t0 = time.monotonic()
        try:
            if self.sd is None:
                import sounddevice
                self.sd = sounddevice
            self.engine = self.loader(self.name)
            for _ in self.engine.stream("Un, deux, trois, c'est prêt.", threading.Event()):
                pass                             # le premier calcul est toujours le plus lent : autant le faire à vide
        except Exception as exc:
            self.send({"ev": "error", "text": f"{type(exc).__name__} : {exc}"[:400]})
            return 1
        self.send({"ev": "ready", "voice": self.name, "s": round(time.monotonic() - t0, 1)})
        while True:
            d = self.q.get()
            c = d.get("cmd")
            if c == "quit":
                return 0
            if c == "say" and int(d.get("id") or 0) >= self.cut_at:
                try:
                    self.say(int(d.get("id") or 0), str(d.get("text") or ""))
                except Exception as exc:
                    self.send({"ev": "fail", "id": d.get("id"), "text": f"{type(exc).__name__} : {exc}"[:400]})

    def say(self, n: int, text: str):
        self.stop = stop = threading.Event()
        if n < self.cut_at or not text.strip():
            return
        if len(text.split()) < 3:                # un ou deux mots seuls sortent souvent mal : on les entoure
            text = "Alors, " + text[0].lower() + text[1:]
        p = Player(self.sd, self.engine.rate)
        t0, made, begun = time.monotonic(), 0, False
        ahead = 0.25 if self.ratio < 0.7 else 1.2 if self.ratio < 0.95 else 1e9      # calcul lent : on prend de l'avance
        try:
            for a in self.engine.stream(text, stop):
                if stop.is_set():
                    break
                p.feed(a)
                made += len(a)
                if not begun and made >= ahead * p.rate:
                    begun = True
                    p.start()
                    self.send({"ev": "start", "id": n, "ms": int(1000 * (time.monotonic() - t0))})
            spent = time.monotonic() - t0
            if made and not stop.is_set():
                self.ratio = 0.5 * self.ratio + 0.5 * spent / (made / p.rate)
                if not begun:
                    p.start()
                    self.send({"ev": "start", "id": n, "ms": int(1000 * spent)})
                p.ending = True
            while p.stream is not None and not p.over.wait(0.02):
                p.cut = p.cut or stop.is_set()
            self.send({"ev": "end", "id": n, "s": round(made / p.rate, 2), "ratio": round(self.ratio, 2), "cut": stop.is_set()})
        finally:
            p.close()


def polite():
    """Laisse la place au jeu : au plus les trois huitièmes des cœurs, pris à la fin de la liste."""
    if not WINDOWS:
        return
    import ctypes
    n = os.cpu_count() or 4
    keep = max(4, n * 3 // 8)
    if 4 < n <= 64:
        mask = sum(1 << i for i in range(n - keep, n))
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.SetProcessAffinityMask(k.GetCurrentProcess(), mask)


def main(argv) -> int:
    wire = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)                                # les bibliothèques bavardes écrivent dans le journal, pas dans la liaison
    lock = threading.Lock()

    def send(d):
        with lock:
            try:
                wire.write(json.dumps(d, ensure_ascii=False) + "\n")
                wire.flush()
            except (OSError, ValueError):
                pass
    try:
        polite()
    except Exception:
        pass
    sv = Service(argv[1] if len(argv) > 1 else "estelle", send)

    def read():
        for line in iter(sys.stdin.buffer.readline, b""):
            try:
                d = json.loads(line.decode("utf-8"))
                if isinstance(d, dict):
                    sv.command(d)
            except ValueError:
                continue
        sv.command({"cmd": "stop", "id": 1 << 60})       # Orbit est fermé
        sv.command({"cmd": "quit"})
        time.sleep(3)
        os._exit(0)
    threading.Thread(target=read, daemon=True).start()
    return sv.run()


if __name__ == "__main__":
    code = main(sys.argv)
    sys.stderr.flush()
    os._exit(code)                               # les fils de calcul ne doivent pas retenir la fermeture
