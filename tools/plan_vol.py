"""
Lecture d'un plan de vol pour le briefing (9/12/2026).

Accepte un plan de vol OACI standard collé tel quel, par exemple :
    (FPL-FHIJC-IG -P32R/L-SDFGRY/S -LFPN1030 -N0150F070 DCT RBT DCT CHW/N0150F090 DCT AMB
     -LFOT0055 LFOJ -PBN/B2 DOF/261210)
ou une route simple : « LFPN DCT RBT DCT CHW DCT LFOT » avec --niveau F070.

Il en tire le départ, l'heure, la date, la destination, les dégagements, la vitesse, et la route découpée
en tronçons, chacun avec son niveau (les changements « POINT/N0150F090 » sont pris en compte). Les points
sont placés grâce à la base d'aérodromes et de balises (tools/aerodromes.py) ou à leurs coordonnées
(4620N00305E). Un point introuvable (point RNAV à 5 lettres, voie aérienne) est signalé : la route est
alors tracée en ligne droite entre les points connus, et c'est écrit.

    python3 tools/plan_vol.py --fpl "(FPL-...)"            # tableau des tronçons
    python3 tools/plan_vol.py --fpl fichier.txt --json      # pour un script
La sortie donne aussi la valeur ROUTE à utiliser pour les téléchargements et les commandes coupe.py
par tronçon (altitude du tronçon, heure de passage).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aerodromes as AD  # noqa: E402

TAXI_MIN = 10
RE_VITESSE_NIVEAU = re.compile(r"^([NKM])(\d{3,4})(F\d{3}|A\d{3}|S\d{4}|M\d{4}|VFR)$")
RE_COORD = re.compile(r"^(\d{2})(\d{2})?([NS])(\d{3})(\d{2})?([EW])$")
RE_VOIE = re.compile(r"^[A-Z]{1,2}\d{1,4}[A-Z]?$")
RE_PROCEDURE = re.compile(r"^[A-Z]{2,5}\d[A-Z]$")


class PlanError(ValueError):
    pass


def niveau_ft(code):
    """F070 -> 7000 (niveau de vol), A045 -> 4500, S0150 -> 4921, M0610 -> 20013, VFR -> None."""
    if not code or code == "VFR":
        return None
    t, v = code[0], int(code[1:])
    return {"F": v * 100, "A": v * 100, "S": round(v * 10 * 3.28084), "M": round(v * 10 * 3.28084)}[t]


def vitesse_kt(code):
    t, v = code[0], int(code[1:])
    return {"N": float(v), "K": round(v / 1.852, 1), "M": None}[t]


def coord(jeton):
    m = RE_COORD.match(jeton)
    if not m:
        return None
    la = int(m[1]) + int(m[2] or 0) / 60
    lo = int(m[4]) + int(m[5] or 0) / 60
    return (-la if m[3] == "S" else la, -lo if m[6] == "W" else lo)


def _champs(texte):
    t = texte.strip().strip("()").replace("\r", " ")
    t = re.sub(r"\s+", " ", t)
    # les champs commencent par « - » ; on garde les tirets internes (FPL-FHIJC-IG)
    return [c.strip() for c in re.split(r"(?:^|\s)-(?=[A-Z0-9])", " " + t) if c.strip()]


def lire(texte, niveau_defaut=None, vitesse_defaut=None):
    """Plan de vol OACI ou route simple -> dict (voir module)."""
    plan = {"indicatif": None, "regles": None, "type": None, "depart": None, "eobt": None, "date": None,
            "destination": None, "eet": None, "degagements": [], "vitesse_kt": vitesse_defaut,
            "niveau_initial": niveau_defaut, "jetons": [], "brut": texte.strip()}
    if "FPL" in texte.upper():
        for c in _champs(texte.upper()):
            if c.startswith("FPL"):
                parts = c.split("-")
                plan["indicatif"] = parts[1] if len(parts) > 1 else None
                plan["regles"] = parts[2][:1] if len(parts) > 2 and parts[2] else None
            elif m := re.fullmatch(r"([A-Z]{4})(\d{4})", c):
                if plan["depart"] is None:
                    plan["depart"], plan["eobt"] = m[1], m[2]
            elif RE_VITESSE_NIVEAU.match(c.split(" ")[0]):
                m = RE_VITESSE_NIVEAU.match(c.split(" ")[0])
                plan["vitesse_kt"] = vitesse_kt(m[1] + m[2])
                plan["niveau_initial"] = m[3]
                plan["jetons"] = c.split(" ")[1:]
            elif m := re.fullmatch(r"([A-Z]{4})(\d{4})((?: [A-Z]{4}){0,2})", c):
                plan["destination"], plan["eet"] = m[1], m[2]
                plan["degagements"] = m[3].split()
            elif "/" in c and re.match(r"[A-Z]{2,4}/", c):
                if m := re.search(r"\bDOF/(\d{6})", c):
                    plan["date"] = dt.datetime.strptime(m[1], "%y%m%d").date().isoformat()
            elif re.fullmatch(r"[A-Z0-9]{2,4}/[LMHJ]", c):
                plan["type"] = c.split("/")[0]
        if not plan["depart"] or not plan["destination"]:
            raise PlanError("plan de vol incomplet : départ (champ 13) ou destination (champ 16) introuvable")
    else:
        mots = re.sub(r"[,;]", " ", texte.upper()).split()
        if len(mots) < 2:
            raise PlanError("route trop courte : il faut au moins un départ et une arrivée")
        plan["depart"], plan["destination"] = mots[0], mots[-1]
        plan["jetons"] = mots[1:-1]
    return plan


def points(plan):
    """Points ordonnés avec position et niveau en vigueur à partir de ce point."""
    dep = AD.aerodrome(plan["depart"])
    if not dep:
        raise PlanError(f"aérodrome de départ inconnu : {plan['depart']}")
    pts = [{"nom": plan["depart"], "lat": dep["lat"], "lon": dep["lon"], "genre": "aérodrome",
            "niveau": plan["niveau_initial"], "elev_ft": dep["elev_ft"]}]
    alertes, niveau = [], plan["niveau_initial"]
    for j in plan["jetons"]:
        if j in ("DCT", "IFR", "VFR", "OAT", "GAT", "IFPSTOP", "IFPSTART"):
            if j == "VFR":
                niveau = "VFR"
            continue
        nom, _, chg = j.partition("/")
        if chg:
            m = RE_VITESSE_NIVEAU.match(chg)
            if m:
                niveau = m[3]
        if RE_PROCEDURE.match(nom):
            alertes.append(f"{nom} : procédure de départ ou d'arrivée ignorée")
            continue
        prec = (pts[-1]["lat"], pts[-1]["lon"])
        c = coord(nom)
        if c:
            pts.append({"nom": nom, "lat": c[0], "lon": c[1], "genre": "coordonnées", "niveau": niveau})
            continue
        if RE_VOIE.match(nom) and not AD.balise(nom):
            alertes.append(f"{nom} : voie aérienne non suivie, ligne droite entre ses extrémités")
            continue
        b = AD.balise(nom, prec) if len(nom) <= 3 else None
        a = AD.aerodrome(nom) if len(nom) == 4 else None
        if b and AD.km(prec[0], prec[1], b["lat"], b["lon"]) < 600:
            pts.append({"nom": nom, "lat": b["lat"], "lon": b["lon"], "genre": b["type"], "niveau": niveau})
        elif a:
            pts.append({"nom": nom, "lat": a["lat"], "lon": a["lon"], "genre": "aérodrome", "niveau": niveau,
                        "elev_ft": a["elev_ft"]})
        else:
            alertes.append(f"{nom} : point introuvable dans la base (point RNAV ?), ligne droite à sa place")
            if chg and pts:
                pts[-1]["niveau"] = niveau
    arr = AD.aerodrome(plan["destination"])
    if not arr:
        raise PlanError(f"aérodrome de destination inconnu : {plan['destination']}")
    pts.append({"nom": plan["destination"], "lat": arr["lat"], "lon": arr["lon"], "genre": "aérodrome",
                "niveau": niveau, "elev_ft": arr["elev_ft"]})
    return pts, alertes


def _nm(a, b):
    return AD.km(a["lat"], a["lon"], b["lat"], b["lon"]) / 1.852


def _cap(a, b):
    la1, la2 = math.radians(a["lat"]), math.radians(b["lat"])
    dl = math.radians(b["lon"] - a["lon"])
    y = math.sin(dl) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dl)
    return round((math.degrees(math.atan2(y, x)) + 360) % 360)


def troncons(plan, pts, gs_kt=None, decollage_utc=None):
    """Un tronçon par paire de points : distance, route vraie, niveau, heures (vitesse sans vent)."""
    gs = gs_kt or plan["vitesse_kt"] or 130.0
    out, t, cum = [], decollage_utc, 0.0
    for a, b in zip(pts[:-1], pts[1:]):
        d = _nm(a, b)
        cum += d
        dur = dt.timedelta(hours=d / gs)
        out.append({"de": a["nom"], "a": b["nom"], "nm": round(d, 1), "cumul_nm": round(cum, 1),
                    "route_vraie": _cap(a, b), "niveau": a["niveau"], "niveau_ft": niveau_ft(a["niveau"]),
                    "debut_utc": t.strftime("%Y-%m-%dT%H:%MZ") if t else None,
                    "fin_utc": (t + dur).strftime("%Y-%m-%dT%H:%MZ") if t else None})
        if t:
            t = t + dur
    return out


def decollage(plan, date=None):
    """EOBT + roulage de 10 min (règle du brief) ; None si l'heure ou la date manquent."""
    j = plan.get("date") or date
    if not plan.get("eobt") or not j:
        return None
    t = dt.datetime.strptime(f"{j} {plan['eobt']}", "%Y-%m-%d %H%M")
    return t + dt.timedelta(minutes=TAXI_MIN)


def jeton_route(p):
    return p["nom"] if p["genre"] == "aérodrome" else f"{p['lat']:.4f}:{p['lon']:.4f}:0"


def analyser(texte, niveau=None, vitesse=None, date=None, gs=None):
    plan = lire(texte, niveau, vitesse)
    pts, alertes = points(plan)
    t0 = decollage(plan, date)
    tr = troncons(plan, pts, gs, t0)
    route = ",".join(jeton_route(p) for p in pts)
    cmds = []
    for x, a, b in zip(tr, pts[:-1], pts[1:]):
        if x["niveau_ft"] and x["debut_utc"]:
            cmds.append(f"python3 tools/coupe.py --repo $REPO --model arome --depart {x['debut_utc']} "
                        f"--route {jeton_route(a)},{jeton_route(b)} --gs {gs or plan['vitesse_kt'] or 130:.0f} "
                        f"--alt {x['niveau_ft']}")
    if any((x["niveau_ft"] or 0) > 10000 for x in tr):
        alertes.append("niveau au-dessus de 10 000 ft : les grilles du dépôt s'arrêtent vers 700 hPa (~10 000 ft)")
    return {"plan": {k: v for k, v in plan.items() if k not in ("jetons", "brut")}, "points": pts,
            "troncons": tr, "route": route, "decollage_utc": t0.strftime("%Y-%m-%dT%H:%MZ") if t0 else None,
            "alertes": alertes, "commandes_coupe": cmds}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fpl", required=True, help="plan de vol OACI ou route simple, ou chemin d'un fichier texte")
    ap.add_argument("--niveau", help="niveau si la route n'en donne pas (F070, A045)")
    ap.add_argument("--vitesse", type=float, help="vitesse en kt si la route n'en donne pas")
    ap.add_argument("--date", help="date du vol AAAA-MM-JJ si le plan n'a pas de DOF")
    ap.add_argument("--gs", type=float, help="vitesse sol de planification (sinon la vitesse du plan)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    texte = open(a.fpl, encoding="utf-8").read() if os.path.isfile(a.fpl) else a.fpl
    r = analyser(texte, a.niveau, a.vitesse, a.date, a.gs)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    p = r["plan"]
    print(f"{p['depart']} → {p['destination']} (dégagements : {', '.join(p['degagements']) or '—'}) ; "
          f"EOBT {p['eobt'] or '?'}Z le {p['date'] or '?'} ; décollage estimé {r['decollage_utc'] or '?'} ; "
          f"vitesse {p['vitesse_kt'] or '?'} kt ; règles {p['regles'] or '?'}")
    print("Tronçon | NM | cumul | Rv | niveau | début | fin")
    for x in r["troncons"]:
        print(f"{x['de']} → {x['a']} | {x['nm']} | {x['cumul_nm']} | {x['route_vraie']:03d}° | "
              f"{x['niveau'] or '?'} ({x['niveau_ft'] or '?'} ft) | {x['debut_utc'] or '?'} | {x['fin_utc'] or '?'}")
    print(f"ROUTE={r['route']}")
    for al in r["alertes"]:
        print("ALERTE :", al)
    for c in r["commandes_coupe"]:
        print(c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
