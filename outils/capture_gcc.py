#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Capture des commandes envoyées par Gigabyte Control Center (GCC) aux contrôleurs
de la carte graphique (LEDs RGB en 0x75, écran LCD en 0x61…), pour que Luminescent
puisse les reproduire exactement, sans rien deviner.

L'outil OBSERVE seulement : il intercepte les appels I2C de NVAPI faits par GCC et
les écrit dans un fichier. Il n'envoie rien au matériel.

Utilisation (dans un terminal administrateur) :
    py -m pip install frida
    py capture_gcc.py
Puis suis les instructions affichées. Ctrl+C pour terminer.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

try:
    import frida
except ImportError:
    print("Le module « frida » manque. Installe-le avec :  py -m pip install frida")
    sys.exit(1)

# Mots qui identifient les processus de Gigabyte susceptibles de piloter la carte
CANDIDATES = ("gigabyte", "gcc", "aorus", "lighting", "light", "rgbfusion", "fusion",
              "gvdisplay", "graphicscard", "vga", "gbt", "led", "rgb", "gv")

AGENT = r"""
'use strict';
const IDS = {
  0x283AC65A: 'I2CWriteEx', 0x4D7B0709: 'I2CReadEx',
  0xE812EB07: 'I2CWrite',   0x2FDE12C5: 'I2CRead',
};
const hooked = {};

function hex(buf) {
  if (buf === null) return '';
  const u = new Uint8Array(buf);
  let s = '';
  for (let i = 0; i < u.length; i++) s += (u[i] < 16 ? '0' : '') + u[i].toString(16) + ' ';
  return s.trim();
}

// NV_I2C_INFO_V3 : décalages en 64 bits / en 32 bits (pointeurs de 8 ou 4 octets)
const X64 = Process.pointerSize === 8;
const OFF = X64
  ? { reg: 16, regSize: 24, data: 32, size: 40, khz: 48, port: 52, portSet: 56, len: 64 }
  : { reg: 12, regSize: 16, data: 20, size: 24, khz: 32, port: 36, portSet: 40, len: 44 };
function parse(p, withData) {
  const o = {};
  try {
    const v = p.readU32();
    o.ver = v >>> 16;
    o.addr = '0x' + (p.add(9).readU8() >> 1).toString(16);
    o.ddc = p.add(8).readU8();
    if (o.ver === 3) {
      o.port = p.add(OFF.port).readU8();
      o.portSet = p.add(OFF.portSet).readU32();
      o.khz = p.add(OFF.khz).readU32();
    } else {
      o.raw = hex(p.readByteArray(OFF.len));
    }
    const regSize = p.add(OFF.regSize).readU32();
    const regPtr = p.add(OFF.reg).readPointer();
    if (regSize > 0 && regSize < 16 && !regPtr.isNull()) o.reg = hex(regPtr.readByteArray(regSize));
    const size = p.add(OFF.size).readU32();
    const dptr = p.add(OFF.data).readPointer();
    o.size = size;
    if (withData && size > 0 && size <= 4096 && !dptr.isNull()) o.data = hex(dptr.readByteArray(size));
  } catch (e) {
    o.error = String(e);
  }
  return o;
}

function hookFn(name, ptr) {
  const key = ptr.toString();
  if (hooked[key]) return;
  hooked[key] = true;
  Interceptor.attach(ptr, {
    onEnter(args) {
      this.name = name;
      this.info = args[1];
      if (name.indexOf('Write') >= 0) send({ fn: name, t: Date.now(), ...parse(this.info, true) });
    },
    onLeave(ret) {
      if (this.name.indexOf('Read') >= 0)
        send({ fn: this.name, t: Date.now(), status: ret.toInt32(), ...parse(this.info, true) });
      else if (ret.toInt32() !== 0)
        send({ fn: this.name, t: Date.now(), status: ret.toInt32(), note: 'erreur NVAPI' });
    },
  });
}

function findExport(mod, name) {
  try { return mod.getExportByName(name); } catch (e) {}
  try { return Module.getExportByName(mod.name, name); } catch (e) {}
  return null;
}

function setup() {
  const mod = Process.findModuleByName('nvapi64.dll') || Process.findModuleByName('nvapi.dll');
  if (mod === null) return false;
  const qiPtr = findExport(mod, 'nvapi_QueryInterface');
  if (qiPtr === null) { send({ fn: 'setup', note: 'nvapi_QueryInterface introuvable' }); return true; }
  const qi = new NativeFunction(qiPtr, 'pointer', ['uint32']);
  // fonctions déjà demandées par GCC avant la capture : on les récupère directement
  for (const id in IDS) {
    const p = qi(parseInt(id));
    if (!p.isNull()) hookFn(IDS[id], p);
  }
  // et celles qu'il demandera plus tard
  Interceptor.attach(qiPtr, {
    onEnter(args) { this.id = args[0].toUInt32(); },
    onLeave(ret) { const n = IDS[this.id]; if (n && !ret.isNull()) hookFn(n, ret); },
  });
  send({ fn: 'setup', note: 'NVAPI surveillé (' + mod.name + ', ' + (X64 ? '64' : '32') + ' bits)' });
  return true;
}

if (!setup()) {
  // NVAPI pas encore chargée : on réessaie chaque seconde
  send({ fn: 'setup', note: 'NVAPI pas encore chargée, attente…' });
  const timer = setInterval(() => { if (setup()) clearInterval(timer); }, 1000);
}
"""


def main():
    out = Path(__file__).with_name(f"capture_gcc_{datetime.now():%Y%m%d_%H%M%S}.jsonl")
    log = out.open("w", encoding="utf-8")
    lock = threading.Lock()
    counts = {}

    def write(obj):
        with lock:
            log.write(json.dumps(obj, ensure_ascii=False) + "\n")
            log.flush()

    device = frida.get_local_device()
    procs = [p for p in device.enumerate_processes()
             if any(k in p.name.lower() for k in CANDIDATES)]
    extra = [int(a) for a in sys.argv[1:] if a.isdigit()]
    procs += [p for p in device.enumerate_processes() if p.pid in extra]
    if not procs:
        print("Aucun processus Gigabyte trouvé. Lance GCC, puis relance ce script.")
        print("Tu peux aussi donner un numéro de processus : py capture_gcc.py 1234")
        return

    print("Processus trouvés :")
    for p in procs:
        print(f"  - {p.name} (pid {p.pid})")
    print()
    sessions = []
    for p in procs:
        try:
            session = device.attach(p.pid)
            script = session.create_script(AGENT)

            def on_message(msg, _data, name=p.name, pid=p.pid):
                if msg.get("type") == "send":
                    payload = dict(msg["payload"], proc=name, pid=pid)
                    write(payload)
                    if payload.get("fn") == "setup":
                        print(f"  [{name}] {payload.get('note')}")
                    elif "Write" in payload.get("fn", ""):
                        key = (name, payload.get("addr"))
                        counts[key] = counts.get(key, 0) + 1
                elif msg.get("type") == "error":
                    write({"fn": "agent-error", "proc": name, "error": msg.get("description")})

            script.on("message", on_message)
            script.load()
            sessions.append(session)
            print(f"Surveillance de {p.name} (pid {p.pid})")
        except Exception as exc:
            print(f"Impossible de surveiller {p.name} (pid {p.pid}) : {exc}")

    if not sessions:
        print("Rien à surveiller. Lance ce terminal en administrateur.")
        return

    print()
    print(f"Capture en cours → {out}")
    print("Avant chaque action dans GCC, écris une courte description puis Entrée")
    print("(ex. « tout rouge », « ventilateur 1 LED 1 en vert »). Ctrl+C pour finir.")
    print()
    try:
        while True:
            note = input("> ").strip()
            write({"marker": note, "t": int(time.time() * 1000)})
            seen = ", ".join(f"{k[0]} → {k[1]} : {v}" for k, v in sorted(counts.items()))
            print(f"  repère enregistré. Écritures vues jusqu'ici : {seen or 'aucune'}")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        for s in sessions:
            try:
                s.detach()
            except Exception:
                pass
        log.close()
        print(f"\nCapture terminée : {out}")


if __name__ == "__main__":
    main()
