# -*- coding: utf-8 -*-
"""RaceTrace, partie 7 : « l'ingé ». Une question en français -> une réponse courte, tirée de tes mesures.

Tout se passe sur ce PC : des règles et tes propres données, pas d'IA en ligne. Quand une donnée manque,
la réponse le dit ; quand la question n'est pas comprise, elle répète ce qui a été entendu."""
from __future__ import annotations

import re
import threading
import time
import unicodedata

import rt_core as C
import rt_setup as P
import rt_voice as V

_UNITS = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
          "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16, "premier": 1, "premiere": 1, "second": 2}
WHEELS = ("avant gauche", "avant droit", "arrière gauche", "arrière droit")
HELP = ("Tu peux me demander un débrief, où tu perds du temps, un virage précis, ton dernier tour, quoi changer sur la voiture, "
        "les pneus, l'essence, le temps restant, ta position ou les dégâts.")
FAULT = {"us": ("sous-virage", "sous-virages"), "os": ("glisse de l'arrière", "glisses de l'arrière"), "lock": ("blocage de roue", "blocages de roue"),
         "wspin": ("patinage", "patinages"), "spin": ("tête-à-queue", "tête-à-queue"), "loss": ("perte de contrôle", "pertes de contrôle"),
         "off": ("sortie de piste", "sorties de piste"), "hit": ("contact", "contacts"), "tl": ("tour invalidé", "tours invalidés")}


def plain(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s).lower().replace("œ", "oe"))
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip()


def numbers(s: str) -> str:
    """« virage vingt et un » -> « virage 21 », seulement là où un nombre est attendu."""
    def val(words):
        n, got = 0, False
        for w in words:
            if w in _UNITS:
                n, got = n + _UNITS[w], True
            elif w == "vingt":
                n, got = n + 20, True
            elif w == "trente":
                n, got = n + 30, True
            elif w != "et":
                break
        return n if got else None
    num = "|".join(sorted(list(_UNITS) + ["vingt", "trente", "et"], key=len, reverse=True))

    def sub(m):
        v = val(m.group(2).split())
        return f"{m.group(1)} {v}" if v else m.group(0)
    s = re.sub(rf"\b(virage|virages|courbe|numero|tour)((?: (?:{num})\b)+)", sub, s)
    return re.sub(r"\b(premier|deuxieme|troisieme|quatrieme|cinquieme|sixieme|septieme|huitieme|neuvieme|dixieme) virage\b",
                  lambda m: "virage " + str(("premier deuxieme troisieme quatrieme cinquieme sixieme septieme huitieme neuvieme dixieme").split().index(m.group(1)) + 1), s)


def fr(x: float, d: int = 1) -> str:
    return f"{x:.{d}f}".replace(".", ",")


def lap_time(t: float) -> str:
    m = int(t // 60)
    return f"{m}:{t - 60 * m:06.3f}".replace(".", ",")


def gap(d: float) -> str:
    return f"{fr(abs(d), 1 if abs(d) >= 0.95 else 2)} s"


def spoken(s: str) -> str:
    """Le même texte, écrit pour être entendu."""
    def dur(m):
        v = float(m.group(1).replace(",", "."))
        t = int(round(v * 10))
        if t == 0:
            return f"{int(round(v * 100))} centièmes"
        a, b = divmod(t, 10)
        return (f"{b} dixième{'s' if b > 1 else ''}" if not a else f"{a} seconde{'s' if a > 1 else ''}" + (f" {b}" if b else ""))
    def clock(m):
        t = round(60 * int(m[1]) + int(m[2]) + float("0." + m[3]), 1)
        a, b = int(t // 60), round(t % 60, 1)
        d = int(round(10 * (b % 1)))
        return f"{a} minute{'s' if a > 1 else ''}" + (f" {int(b)}" if int(b) or d else "") + (f" virgule {d}" if d else "")
    s = re.sub(r"\b(\d+):(\d\d),(\d+)", clock, s)
    s = re.sub(r"\bV(\d+)\b", r"virage \1", s)
    s = re.sub(r"\((?:±|valeur)[^)]*\)", "", s)
    s = re.sub(r"(\d+,\d+) s\b", dur, s)
    s = re.sub(r"\b(\d+) s\b", r"\1 secondes", s)
    s = re.sub(r"(\d),(\d)0\b", r"\1,\2", s)
    for a, b in ((r" %", " pour cent"), (r"(\d) °C|(\d)°C", None), (r"(\d)°", r"\1 degrés"), (r" km/h", " kilomètres heure"), (r"(\d) m\b", r"\1 mètres"),
                 (r"(\d) L\b", r"\1 litres"), (r"(\d) h (\d+)", r"\1 heure \2"), (r"(\d) min\b", r"\1 minutes"), (r" kPa", " kilopascals"), (r"\bP(\d+)\b", r"P \1")):
        s = re.sub(a, (lambda m: (m.group(1) or m.group(2)) + " degrés") if b is None else b, s)
    return re.sub(r"\s+([.,])", r"\1", re.sub(r"\s{2,}", " ", re.sub(r"[«»]", "", s))).strip()


# intention -> motif, du plus précis au plus général (texte sans accents ni ponctuation)
INTENTS = [
    ("stop", r"^(stop|tais toi|silence|chut|ta gueule|arrete( de parler)?|(ok )?merci|c est bon( merci)?)$"),
    ("repeat", r"\b(repete|repetes|redis|redit|reformule|pas compris|pas entendu)\b|^(pardon|quoi|comment|hein)$"),
    ("help", r"\b(que peux tu|tu peux (faire|repondre)|te demander|tu sais faire|aide moi a t utiliser|quelles questions)\b|^aide$"),
    ("corner", r"\b(?:virages?|courbe|v) ?(\d{1,2})\b"),
    ("verdict", r"\b((dernier|ce|mon) (changement|reglage|setup|set up)|ca|c est|nouveau (reglage|setup|set up)|la voiture (est|va))\b.*\b(mieux|marche|fonctionne|plus (vite|rapide|lent)|sert|change quelque chose|utile|efficace)\b"),
    ("which", r"\b(quel|quels|sur quel|c est quoi|nom d[eu])\b.*\b(setup|set up|reglages?)\b(?!.*\b(changer|change|conseill\w*|faire|essayer|tester|modifi\w*)\b)|\bje roule (avec quoi|sur quoi)\b"),
    ("setup", r"\b(setup|set up|reglages?|regler|je regle|on regle|carrossage|aileron|anti ?roulis|antiroulis|amortisseurs?|differentiel|ressorts?|antipatinage|repartition|pincement)\b"
              r"|\b(change|changer|modifie|modifier|toucher|touche) quoi\b|\b(quoi|qu est ce que|que) .*\b(changer|change|modifier|modifie|essayer|tester)\b"
              r"|\b(sous ?vir\w*|sur ?vir\w*|tire tout droit|pousse de l avant|l avant (pousse|glisse|decroche)|(l )?arriere (part|glisse|decroche|bouge|est instable)|(voiture|auto) (instable|glisse|tourne pas|ne tourne pas))\b"),
    ("fuel", r"\b(essence|carburant|fuel|energie|autonomie|litres?|plein|ravitail\w*)\b|\bcombien de tours\b(?!.*\b(fait|faits|boucle|roule)\b)|\bje (tiens|peux tenir|vais tenir|termine)\b"),
    ("time", r"\b(temps restant|reste (t il )?combien|combien (il )?reste|combien de temps|il reste|(avant la )?fin de (la )?(course|seance|session)|c est (bientot )?fini|dans combien)\b"),
    ("damage", r"\b(degats?|casse\w*|abim\w*|endommag\w*|dommages?|etat de (la|ma) (voiture|caisse|auto)|creve|crevaison)\b"),
    ("weather", r"\b(meteo|pluie|pleut|pleuvoir|mouill\w*|humide|quel temps|temperature (de |de la |sur la |du )?(piste|air|exterieure|dehors)|il fait (chaud|froid))\b"),
    ("brakes", r"\b(temperatures? (de |des )?freins?|freins? (chauds?|froids?|trop)|(etat|chauffe\w*) (de |des )?(mes |les )?freins?|mes freins)\b"),
    ("tyres", r"\b(pneus?|gommes?|pressions?|usure|train (avant|arriere))\b"),
    ("rivals", r"\b(par rapport (a|au|aux)|le plus rapide|la plus rapide|les? autres?|pole|concurrents?|adversaires?|qui (est|roule) le plus)\b"),
    ("position", r"\b(position|place|classement|classe|je suis combien|combien je suis|ecarts?|qui (est|j ai) (devant|derriere)|devant moi|derriere moi|celui (de )?(devant|derriere)|je suis ou)\b"),
    ("last", r"\b(dernier tour|tour precedent|tour d avant|ce tour|mon tour|tour que je viens)\b"),
    ("goal", r"\b(objectif|cible|mon but)\b"),
    ("best", r"\b(record|meilleur (tour|temps|chrono)|theorique|potentiel|mon (chrono|temps)|mes (chronos|temps))\b"),
    ("loss", r"\b(perds?|perdu\w*|perte de temps|gagner|gagne|ameliorer|travailler|progresser|priorites?|aller plus vite|plus vite|temps a prendre)\b"),
    ("faults", r"\b(fautes?|erreurs?|sorties?|tete a queue|blocages?|je bloque|bloque\w*|glisses?|patine\w*|penalites?|limites? de piste)\b"),
    ("pace", r"\b(rythme|regulier\w*|regularite|progres\w*|tendance|constant|constance)\b"),
    ("tip", r"\b(conseils?|astuces?|tuyau|un truc|tip)\b"),
    ("status", r"\b(situation|ou on en est|point course|fais le point|on en est ou)\b"),
    ("debrief", r"\b(debrief\w*|debrif\w*|de brief|bilan|resume\w*|recap\w*|analyse\w*|verdict|raconte|comment (je|j|c etait|ca)|ca (donne|dit) quoi|alors|t en (penses|dis) quoi|tu en penses quoi|qu en penses tu|la (seance|session))\b"),
]
_INT = [(n, re.compile(p)) for n, p in INTENTS]


class Inge:
    def __init__(self, store, rec=None, reader=None, log=None):
        self.store, self.rec, self.reader = store, rec, reader
        self.log = log or (lambda *a: None)
        self.last = ""
        self.past = []                           # dernières questions et réponses, pour la page
        self._lock = threading.Lock()

    # --- entrée ---
    def ask(self, q: str, sid: str | None = None) -> dict:
        with self._lock:
            q = re.sub(r"\s+", " ", str(q or "")).strip()[:300]
            t0 = time.monotonic()
            try:
                intent, text = self.answer(q, sid)
            except Exception as exc:
                import traceback
                self.log("RaceTrace, ingé : %s", traceback.format_exc()[-1200:])
                intent, text = "error", f"Je n'arrive pas à répondre, il y a un souci dans mes données ({type(exc).__name__})."
            if intent not in ("repeat", "stop"):
                self.last = text
            out = {"q": q, "text": text, "say": spoken(text), "intent": intent, "ms": int(1000 * (time.monotonic() - t0))}
            if intent != "stop":
                self.past = (self.past + [dict(out, at=time.strftime("%H:%M"))])[-12:]
            return out

    def intent(self, w: str):
        for name, rx in _INT:
            m = rx.search(w)
            if m:
                return name, m
        return "", None

    def answer(self, q: str, sid: str | None = None) -> tuple:
        w = numbers(plain(q))
        live = None
        try:
            live = self.rec.live() if self.rec is not None else None
        except Exception as exc:
            self.log("RaceTrace, ingé, direct : %s", exc)
        x = Ctx(self, sid, live)
        if not w:
            return "status", x.status()
        c = x.named_corner(w)
        name, m = self.intent(w)
        if c is not None and name not in ("stop", "repeat", "help"):
            return "corner", x.corner(c)
        if name == "stop":
            return "stop", ""
        if name == "repeat":
            return "repeat", self.last or "Je n'ai encore rien dit."
        if name == "help":
            return "help", HELP
        if name == "corner":
            return "corner", x.corner_number(int(m.group(1)))
        if name in ("rivals", "") or (name in ("loss", "best", "position") and len(w.split()) > 2):
            d = x.driver(w)
            if d:
                return "rivals", d
        if name:
            return name, getattr(x, name)(w) if name in ("setup", "position") else getattr(x, name)()
        return "unknown", f"J'ai entendu « {q} ». Je n'ai pas compris la demande : essaie un débrief, où je perds, ou je change quoi."


class Ctx:
    """Une question : la séance concernée et la course en direct, chargées seulement si la réponse en a besoin."""

    def __init__(self, inge: Inge, sid, live):
        self.g, self.store, self.live = inge, inge.store, live
        self._sid, self._rep = sid, None
        self.driving = bool(live and live["driving"])

    # --- données ---
    @property
    def sid(self) -> str | None:
        if self._sid is None:
            rows = [s for s in self.store.sessions() if not s["guest"]]
            real = [s for s in rows if s["source"] != "demo"]
            if self.live and self.live["track"]:
                here = [s for s in real if s["track"] == self.live["track"]]
                real = here or real
            pick = real or rows
            self._sid = pick[0]["id"] if pick else ""
        return self._sid or None

    @property
    def rep(self) -> dict | None:
        if self._rep is None:
            self._rep = self.store.report(self.sid) if self.sid else {"empty": "Je n'ai encore aucune séance de toi. Roule quelques tours avec Orbit ouvert, puis redemande-moi."}
        return None if self._rep.get("empty") else self._rep

    @property
    def nothing(self) -> str:
        return (self._rep or {}).get("empty") or "Je n'ai pas encore de tour complet à analyser."

    def need(self, fn):
        r = self.rep
        return fn(r) if r else self.nothing

    def me(self):
        return next((c for c in (self.live or {}).get("cars", []) if c["me"]), None)

    # --- réponses : analyse ---
    def debrief(self):
        def go(r):
            n = r["count"]
            if not n:
                return "Aucun tour complet dans cette séance : boucle un tour sans passer par les stands."
            out = [f"{n} tour{'s' if n > 1 else ''}, meilleur en {lap_time(r['best_time'])}."]
            pb = r.get("pb") or {}
            if pb.get("sid") == r["id"]:
                out.append("C'est ton record ici.")
            elif pb.get("time"):
                out.append(f"À {gap(r['best_time'] - pb['time'])} de ton record.")
            if r.get("theo") and r["best_time"] - r["theo"] > 0.05 and not self.driving:
                out.append(f"En mettant bout à bout tes meilleurs virages, tu vaux {lap_time(r['theo'])}.")
            for i, p in enumerate(r["priorities"][:1 if self.driving else 2]):
                out.append(f"Le plus gros gain : {p['label']}, {gap(p['gain'])}. {p['what']} {p['do']}" if not i
                           else f"Ensuite : {p['label']}, {gap(p['gain'])}. {p['what']}")
            if not self.driving:
                f = self._faults(r, 2)
                if f:
                    out.append(f"À surveiller : {f}.")
                t = self._next()
                if t:
                    out.append(t)
            return " ".join(out)
        return self.need(go)

    def _faults(self, r, k):
        by = sorted(((b["cost"] or 0, b["n"], x) for x, b in r["events"]["by"].items() if x != "tl"), reverse=True)[:k]
        t = [f"{n} {FAULT.get(x, (x, x))[n > 1]}" for _c, n, x in by]
        return ", ".join(t[:-1]) + " et " + t[-1] if len(t) > 1 else "".join(t)

    def loss(self):
        def go(r):
            pr = r["priorities"][:2 if self.driving else 3]
            if not pr:
                return "Rien de net : tu es au niveau de ta référence dans tous les virages. Il faut chercher un peu partout, ou rouler plus."
            s = ", ".join(f"{gap(p['gain'])} dans {self.where(p['label'])}" for p in pr)
            return f"Tu perds {s}. {pr[0]['label']} : {pr[0]['what']} {pr[0]['do']}"
        return self.need(go)

    @staticmethod
    def where(label):
        return f"le {label}" if re.fullmatch(r"V\d+", label) else label

    def tip(self):
        def go(r):
            p = (r["priorities"] or [None])[0]
            return f"Un seul truc pour les prochains tours, {p['label']} : {p['do']}" if p else "Garde le même rythme : rien ne sort du lot."
        return self.need(go)

    def last_lap(self):
        def go(r):
            row = next((q for q in reversed(r["laps"]) if q.get("ok") and q.get("time")), None)
            if not row:
                return "Je n'ai pas encore de tour complet."
            out = [f"Dernier tour en {lap_time(row['time'])}."]
            pb = (r.get("pb") or {}).get("time")
            if pb:
                out.append("Nouveau record." if row["time"] <= pb + 1e-3 else f"{gap(row['time'] - pb)} de plus que ton record.")
            if not row.get("valid"):
                out.append("Il est invalidé.")
            top = [t for t in row.get("top") or [] if t["loss"] >= 0.05][:2]
            if top:
                out.append(f"Le plus perdu : {top[0]['label']}, {gap(top[0]['loss'])}. {top[0]['why']}")
                if len(top) > 1:
                    out.append(f"Puis {top[1]['label']}, {gap(top[1]['loss'])}.")
            return " ".join(out)
        return self.need(go)
    last = last_lap

    def best(self):
        def go(r):
            if not r.get("best_time"):
                return "Pas encore de tour complet."
            out = [f"Ton meilleur tour de la séance : {lap_time(r['best_time'])}."]
            pb = r.get("pb") or {}
            if pb.get("time") and pb.get("sid") != r["id"]:
                out.append(f"Ton record ici : {lap_time(pb['time'])}.")
            if r.get("theo"):
                out.append(f"Théorique, avec tes meilleurs virages : {lap_time(r['theo'])}.")
            lv = r.get("level") or {}
            if lv.get("name"):
                out.append(f"Niveau actuel : {lv['name']}.")
            return " ".join(out)
        return self.need(go)

    def goal(self):
        def go(r):
            g = r.get("goal")
            if not g:
                return "Tu n'as pas fixé d'objectif. Tu peux en mettre un dans RaceTrace, page Progression."
            d = g.get("gap")
            if d is None or d <= 0:
                return f"Objectif {lap_time(g['time'])} atteint."
            p = ", ".join(f"{x['label']}" for x in (g.get("picks") or [])[:3])
            return f"Objectif {lap_time(g['time'])} : il te manque {gap(d)}." + (f" À prendre dans : {p}." if p else "")
        return self.need(go)

    def pace(self):
        def go(r):
            if not r.get("median"):
                return "Il me faut quelques tours propres de plus pour parler de ton rythme."
            out = [f"Rythme médian {lap_time(r['median'])}."]
            if r.get("std") is not None:
                out.append(f"Tu varies de {gap(r['std'])} d'un tour à l'autre" + (" : c'est régulier." if r["std"] < 0.35 else " : vise d'abord la régularité." if r["std"] > 0.8 else "."))
            t = r.get("trend")
            if t and abs(t["slope"]) >= 0.02:
                out.append(f"Tendance : {gap(t['slope'])} {'de mieux' if t['slope'] < 0 else 'de perdu'} par tour.")
            return " ".join(out)
        return self.need(go)

    def faults(self):
        def go(r):
            f = self._faults(r, 3)
            if not f:
                return "Aucune faute notable. Propre."
            s = next(iter(r["events"]["spots"]), None)
            return f"{f} en {r['events']['laps']} tours." + (f" Le point noir : {s['label']}." if s else "")
        return self.need(go)

    def named_corner(self, w):
        names = [] if not self.sid else [(i, plain(c["label"])) for i, c in enumerate((self.rep or {}).get("corners") or []) if not re.fullmatch(r"V\d+", c["label"])]
        for i, n in sorted(names, key=lambda x: -len(x[1])):
            if len(n) >= 3 and re.search(rf"\b{re.escape(n)}\b", w):
                return i
        return None

    def corner_number(self, n):
        def go(r):
            i = next((i for i, c in enumerate(r["track"]["corners"]) if c["n"] == n), None)
            return self.corner(i) if i is not None else f"Il n'y a pas de virage {n} ici : j'en compte {len(r['corners'])}."
        return self.need(go)

    def corner(self, i):
        def go(r):
            c = r["corners"][i]
            if not c["n"]:
                return f"{c['label']} : pas encore de passage propre."
            out = [f"{c['label']} : " + (f"{gap(c['gain'])} à prendre." if c["gain"] >= 0.02 else "tu es au niveau de ta référence.")]
            if c["why"]:
                out.append(f"{c['why'][0]['what']} {c['why'][0]['do']}")
            if not self.driving and (c.get("cur") or {}).get("vmin"):
                t = (c.get("tgt") or {}).get("vmin")
                out.append(f"Vitesse mini : {c['cur']['vmin']:.0f} km/h" + (f", référence {t:.0f}." if t else "."))
            return " ".join(out)
        return self.need(go)

    # --- réponses : réglages ---
    def _study(self):
        return self.store.setups(self.sid, self.g.reader) if self.sid else None

    @staticmethod
    def _try(t):
        now = f"passe de {t['now']} à {t['to']}, " if t["to"] else f"tu es à {t['now']}, mets " if t["now"] else ""
        return f"{t['name']} : {now}{t['move']}." + (f" {t['why'][0].upper()}{t['why'][1:]}." if t["why"] else "")

    def _next(self):
        """Le prochain essai, en une phrase (pour le débrief)."""
        try:
            s = self._study()
        except Exception:
            return ""
        f = next((f for f in (s or {}).get("findings", []) if f["kind"] == "car" and f["try"]), None)
        return f"Côté voiture, {f['what'][0].lower()}{f['what'][1:]} : essaie {f['try'][0]['name'].lower()}, {f['try'][0]['move']}." if f else ""

    def setup(self, w=""):
        s = self._study()
        if not s:
            return self.need(lambda r: "")
        if s["laps"] < 3:
            return f"Je n'ai que {s['laps']} tour{'s' if s['laps'] > 1 else ''} avec ce réglage. Fais-en au moins trois propres, et je te dis quoi changer."
        if s["current"]["fixed"]:
            return "Les réglages sont imposés dans cette séance. Tu peux seulement jouer sur la répartition de frein, l'antipatinage et l'ABS en roulant."
        f = s["findings"]
        want = "Sous-virage" if re.search(r"sous ?vir|tout droit|l avant|pas", w) else "L'arrière" if re.search(r"sur ?vir|arriere|instable|glisse", w) else ""
        if want:
            g = [q for q in f if q["what"].startswith(want)]
            if not g:
                kind = "de sous-virage" if want == "Sous-virage" else "de glisse de l'arrière"
                return f"Je ne mesure pas {kind} qui revient régulièrement, sur {s['laps']} tours. Si ça n'arrive que dans un virage, demande-moi ce virage."
            f = g
        if s["loaded"]:
            return f"Tu as déjà changé le réglage au garage, mais pas encore roulé avec : {s['loaded']['title']}. Fais cinq tours propres avant d'y retoucher."
        car = next((q for q in f if q["try"]), None)
        drv = next((q for q in f if q["kind"] == "driver"), None)
        if not car:
            if drv:
                return f"Ne touche à rien. {drv['what']}, mais pas dans tes tours les plus rapides : c'est ta façon de prendre le virage. {drv['tip']}"
            return f"Ne change rien : sur {s['laps']} tours, je ne vois pas de défaut qui revient. Le temps est à prendre au volant."
        t = car["try"][0]
        out = [f"{car['what']} : {car['proof']}", "Essaie une seule chose. " + self._try(t)]
        if t["memo"]:
            out.append(t["memo"])
        if t["side"]:
            out.append(t["side"])
        if car["mixed"] and not self.driving:
            out.append(f"Une partie vient aussi du pilotage. {car['tip']}")
        elif car["sure"] != "solide":
            out.append("À confirmer avec quelques tours de plus.")
        return " ".join(out)

    def which(self):
        s = self._study()
        if not s:
            return self.need(lambda r: "")
        c = s["current"]
        if not c["known"]:
            return "Je n'ai pas pu lire le réglage de ces tours-là. Il sera reconnu dès tes prochains tours, avec Orbit ouvert."
        g = next((g for g in s["groups"] if g["cur"]), None)
        out = [f"Tu roules sur {c['title']}."]
        if c["changes"]:
            out.append("Modifié : " + ", ".join(f"{q['name'].lower()} {q['from']} vers {q['to']}" for q in c["changes"][:3]) + ".")
        if g and g["best"]:
            out.append(f"{g['laps']} tours avec, meilleur en {lap_time(g['best'])}.")
        if s["best"] and g and s["best"] != g["fp"]:
            b = next(x for x in s["groups"] if x["fp"] == s["best"])
            out.append(f"Ton rythme était meilleur avec {b['title']}.")
        return " ".join(out)

    def verdict(self):
        s = self._study()
        if not s:
            return self.need(lambda r: "")
        h = next((h for h in s["history"] if h["fp"] == s["current"]["fp"]), None)
        if not h:
            return "Je n'ai pas de changement de réglage à comparer sur ce circuit."
        ch = ", ".join(f"{c['name'].lower()} {c['from']} vers {c['to']}" for c in h["changes"][:2])
        return f"{ch[0].upper()}{ch[1:]} : {h['v']['text'][0].lower()}{h['v']['text'][1:]}" + (f" J'ai mesuré {', '.join(h['feel'][:2])}." if h["feel"] else "")

    # --- réponses : en direct ---
    NO_LIVE = "Je n'ai pas le direct : il me faut le jeu ouvert et la séance lancée."

    def _per_lap(self):
        e = (self.rep or {}).get("energy") or {}
        return (e.get("fuel") or {}).get("per_lap"), (e.get("ve") or {}).get("per_lap")

    def _pace_now(self):
        m = self.me()
        r = self.rep
        return next((t for t in ((r or {}).get("median"), m and m["last"], m and m["best"]) if t and t > 20), None)

    def fuel(self):
        c = (self.live or {}).get("car")
        pf, pv = self._per_lap()
        if not c:
            if pf or pv:
                return "Tu consommes " + " et ".join(x for x in (pf and f"{fr(pf, 2)} L", pv and f"{fr(pv)} % d'énergie") if x) + " par tour. Pour ce qui reste, il me faut le jeu lancé."
            return self.NO_LIVE
        out, laps = [f"Il te reste {c['fuel']:.0f} L" + (f" et {100 * c['ve']:.0f} % d'énergie" if c["ve"] > 0.001 else "") + "."], []
        if pf and c["fuel"] > 0:
            laps.append((c["fuel"] / pf, "l'essence"))
        if pv and c["ve"] > 0.001:
            laps.append((100 * c["ve"] / pv, "l'énergie"))
        if not laps:
            return out[0] + " Il me faut un tour complet pour connaître ta consommation."
        k, what = min(laps)
        out.append(f"Ça fait {int(k)} tour{'s' if k >= 2 else ''}" + (f", limité par {what}." if len(laps) > 1 else "."))
        left, pace = self.live["left"], self._pace_now()
        if self.live["race"] and 0 < left < 90000 and pace:
            need = left / pace + 1
            out.append("Assez pour finir." if k >= need else f"Il reste environ {int(need)} tours à faire : il faudra repasser aux stands.")
        return " ".join(out)

    def time(self):
        if not self.live:
            return self.NO_LIVE
        left = self.live["left"]
        ml = self.live["max_laps"]
        m = self.me()
        if 0 < ml < 10000 and m:
            return f"Il reste {max(0, ml - m['laps'])} tours."
        if not 0 < left < 90000:
            return "Cette séance n'a pas de limite de temps."
        h, mn = int(left // 3600), int(left % 3600 // 60)
        t = f"{h} h {mn:02d}" if h else f"{mn} min" if mn else f"{int(left)} s"
        pace = self._pace_now()
        return f"Il reste {t}" + (f", soit environ {int(left / pace) + 1} tours." if pace else ".")

    def position(self, w=""):
        m = self.me()
        if not m:
            return self.NO_LIVE
        cls = sorted((c for c in self.live["cars"] if c["cls"] == m["cls"] and not (c["garage"] and self.live["race"] and c is not m)), key=lambda c: c["place"])
        i = cls.index(m)
        out = [f"Tu es {i + 1}{'er' if i == 0 else 'e'} sur {len(cls)} dans ta catégorie."]

        def far(a, b):
            if a["lead_laps"] != b["lead_laps"]:
                d = abs(a["lead_laps"] - b["lead_laps"])
                return f"{d} tour{'s' if d > 1 else ''}"
            return gap(a["lead"] - b["lead"])
        if not self.live["race"]:
            lead = next((c for c in sorted(cls, key=lambda c: c["best"] if c["best"] > 0 else 9e9) if c["best"] > 0), None)
            if lead and lead is not m and m["best"] > 0:
                out.append(f"{lead['name']} est le plus rapide, {gap(m['best'] - lead['best'])} devant toi.")
            return " ".join(out)
        if i > 0 and "derriere" not in w:
            out.append(f"Devant, {cls[i - 1]['name']} à {far(m, cls[i - 1])}" + (", il est aux stands." if cls[i - 1]["pit"] else "."))
        if i + 1 < len(cls) and "devant" not in w:
            out.append(f"Derrière, {cls[i + 1]['name']} à {far(cls[i + 1], m)}" + (", il est aux stands." if cls[i + 1]["pit"] else "."))
        if m["pen"]:
            out.append(f"Attention, {m['pen']} pénalité{'s' if m['pen'] > 1 else ''} à purger.")
        return " ".join(out)

    def damage(self):
        c = (self.live or {}).get("car")
        if not c:
            return self.NO_LIVE
        bad = [f"roue {WHEELS[i]} perdue" for i in range(4) if c["lost"][i]] + [f"pneu {WHEELS[i]} crevé" for i in range(4) if c["flat"][i] and not c["lost"][i]]
        if c["parts"]:
            bad.append("une pièce arrachée")
        hard, soft = sum(x >= 2 for x in c["dent"]), sum(x == 1 for x in c["dent"])
        if hard:
            bad.append("carrosserie très touchée" if hard > 2 else "carrosserie touchée par endroits")
        elif soft:
            bad.append("petites marques sur la carrosserie")
        if c["hot"]:
            bad.append("moteur en surchauffe")
        return ("Dégâts : " + ", ".join(bad) + ".") if bad else "Aucun dégât. La voiture est entière."

    def weather(self):
        if not self.live:
            return self.NO_LIVE
        L = self.live
        rain = "Il pleut fort." if L["rain"] > 0.5 else "Il pleut." if L["rain"] > 0.1 else "Quelques gouttes." if L["rain"] > 0.01 else "Pas de pluie."
        wet = "Piste détrempée." if L["wet"] > 0.4 else "Piste humide." if L["wet"] > 0.05 else "Piste sèche."
        return f"{rain} {wet} {L['road']:.0f} °C au sol, {L['air']:.0f} °C dans l'air. Je n'ai pas la prévision."

    def tyres(self):
        c = (self.live or {}).get("car")
        if c and any(t > 5 for t in c["tyre"]):
            f, b = sum(c["tyre"][:2]) / 2, sum(c["tyre"][2:]) / 2
            out = [f"Pneus avant {f:.0f} °C, arrière {b:.0f} °C."]
            o = c["opt"][0]
            o = o - 273.15 if o > 200 else o
            if o > 20:
                out.append("Encore froids." if (f + b) / 2 < o - 14 else "Trop chauds." if (f + b) / 2 > o + 12 else "Ils sont dans la bonne fenêtre.")
            i = min(range(4), key=lambda i: c["wear"][i])
            if 0 < c["wear"][i] < 1:
                out.append(f"Le plus usé : {WHEELS[i]}, il reste {100 * c['wear'][i]:.0f} %.")
            return " ".join(out)

        def go(r):
            t = r.get("tyres")
            if not t:
                return "Je n'ai pas de mesure de pneus dans cette séance."
            w = t["laps"][-1]["w"]
            i = min(range(4), key=lambda i: w[i]["wear"])
            m = [sum(x[k] for k in ("in", "mid", "out")) / 3 for x in w]
            return f"Au dernier tour : avant {(m[0] + m[1]) / 2:.0f} °C, arrière {(m[2] + m[3]) / 2:.0f} °C en moyenne. Le plus usé : {WHEELS[i]}, il reste {w[i]['wear']:.0f} %."
        return self.need(go)

    def brakes(self):
        c = (self.live or {}).get("car")
        if c and max(c["brake"]) > 5:
            b = c["brake"]
            return f"Freins avant {(b[0] + b[1]) / 2:.0f} °C, arrière {(b[2] + b[3]) / 2:.0f} °C."

        def go(r):
            t = r.get("tyres")
            if not t:
                return "Je n'ai pas de mesure de freins dans cette séance."
            w = t["laps"][-1]["w"]
            return f"Au dernier tour, freins avant jusqu'à {max(w[0]['bmax'], w[1]['bmax']):.0f} °C, arrière jusqu'à {max(w[2]['bmax'], w[3]['bmax']):.0f} °C."
        return self.need(go)

    def rivals(self):
        def go(r):
            v = self.store.rivals(self.sid)
            rows = [x for x in v["rows"] if x["cls"] == v["cls"] and not x["player"] and x["time"]]
            if not rows or not r.get("best_time"):
                return "Je n'ai pas encore de tour des autres à comparer."
            return self._versus(r, min(rows, key=lambda x: x["time"]), True)
        return self.need(go)

    def _versus(self, r, b, top=False):
        d = r["best_time"] - b["time"]
        out = [f"{b['name']}{' est le plus rapide de ta catégorie' if top and d > 0 else ''} : {lap_time(b['time'])}, {gap(d)} {'devant' if d > 0 else 'derrière'} toi."]
        if d > 0 and b.get("trace"):
            z = self.store.rival_trace(self.sid, b["i"])["z"]
            row = next(q for q in r["laps"] if q["n"] == r["best"])
            diff = sorted(((m - o, i) for i, (m, o) in enumerate(zip(row["z"], z)) if m is not None), reverse=True)[:2]
            s = ", ".join(f"{r['corners'][i]['label']} {gap(x)}" for x, i in diff if x > 0.05)
            if s:
                out.append(f"Il te les prend surtout dans : {s}.")
        return " ".join(out)

    def driver(self, w):
        """Un pilote nommé dans la question (nom de famille ou nom complet)."""
        r = self.rep
        if not r or not r.get("best_time"):
            return ""
        words = {x for x in w.split() if len(x) >= 4}
        rows = self.store.rivals(self.sid)["rows"] if words else []
        hit = [x for x in rows if x["time"] and not x["player"] and words & {p for p in plain(x["name"]).split() if len(p) >= 4}]
        return self._versus(r, min(hit, key=lambda x: x["time"])) if hit else ""

    def status(self):
        m = self.me()
        if self.driving and m:
            return " ".join(x for x in (self.position(), self.time() if self.live["race"] else "", self.last() if not self.live["race"] else "") if x)
        return self.debrief()
