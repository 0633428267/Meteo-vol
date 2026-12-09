"""
Aérodromes et balises pour n'importe quelle route (9/12/2026).

Jusqu'ici la chaîne ne connaissait qu'une dizaine de terrains (Toussus, Annecy, Courchevel…). Pour un vol
« autre » (vers Tours, par exemple) ou un plan de vol collé, il faut les coordonnées de tout aérodrome
OACI et des balises VOR/NDB citées dans la route.

Source : OurAirports (domaine public), extrait pour l'Europe de l'Ouest. Le fichier aerodromes.json est
construit à la première utilisation à partir des CSV publiés sur GitHub, puis gardé en cache à côté de ce
module (ou dans AERODROMES_CACHE). Sans réseau et sans cache, la base est vide : les codes inconnus sont
alors signalés, jamais inventés.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import unicodedata
import urllib.request

SOURCE = "https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/"
PAYS = {"FR", "CH", "BE", "LU", "DE", "IT", "ES", "GB", "NL", "AT", "MC", "AD", "GG", "JE", "IM", "IE", "PT",
        "DK", "CZ", "SI", "HR", "LI"}
TYPES = {"large_airport": "L", "medium_airport": "M", "small_airport": "S"}
BALISES = ("VOR", "VOR-DME", "VORTAC", "NDB", "NDB-DME", "DME", "TACAN")
_ICI = os.path.dirname(os.path.abspath(__file__))
_BASE: dict | None = None


def _cache():
    return os.environ.get("AERODROMES_CACHE") or os.path.join(_ICI, "aerodromes.json")


def _csv(nom, timeout=60):
    req = urllib.request.Request(SOURCE + nom, headers={"User-Agent": "meteo-vol (usage personnel)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return csv.DictReader(io.StringIO(r.read().decode("utf-8", "replace")))


def construire(airports=None, navaids=None):
    """Construit la base à partir des CSV OurAirports (itérables de dict) ou en les téléchargeant."""
    airports = airports if airports is not None else _csv("airports.csv")
    navaids = navaids if navaids is not None else _csv("navaids.csv")
    ap, nv = {}, {}
    for r in airports:
        if r.get("iso_country") not in PAYS or r.get("type") not in TYPES:
            continue
        code = (r.get("icao_code") or r.get("gps_code") or r.get("ident") or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{4}", code):
            continue
        try:
            el = float(r["elevation_ft"]) if r.get("elevation_ft") else None
        except ValueError:
            el = None
        ap[code] = [round(float(r["latitude_deg"]), 4), round(float(r["longitude_deg"]), 4), el, r.get("name", ""),
                    r.get("municipality", ""), TYPES[r["type"]], r["iso_country"]]
    for r in navaids:
        if r.get("iso_country") not in PAYS or r.get("type") not in BALISES:
            continue
        i = (r.get("ident") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,3}", i):
            continue
        nv.setdefault(i, []).append([round(float(r["latitude_deg"]), 4), round(float(r["longitude_deg"]), 4),
                                     r.get("name", ""), r["type"], r["iso_country"]])
    return {"_source": "OurAirports (domaine public) : aérodromes OACI et balises VOR/NDB/DME d'Europe de l'Ouest",
            "aerodromes": ap, "balises": nv}


def base():
    """Base en mémoire ; la construit et la met en cache si besoin. Vide si rien n'est accessible."""
    global _BASE
    if _BASE is not None:
        return _BASE
    chemin = _cache()
    try:
        with open(chemin, encoding="utf-8") as f:
            _BASE = json.load(f)
            return _BASE
    except (OSError, ValueError):
        pass
    try:
        _BASE = construire()
        try:
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump(_BASE, f, ensure_ascii=False, separators=(",", ":"))
        except OSError:
            pass
    except Exception:  # noqa: BLE001 - pas de réseau : base vide, les codes inconnus seront signalés
        _BASE = {"aerodromes": {}, "balises": {}}
    return _BASE


def aerodrome(code):
    """{"code", "lat", "lon", "elev_ft", "nom", "ville", "type", "pays"} ou None."""
    v = base()["aerodromes"].get((code or "").strip().upper())
    if not v:
        return None
    return {"code": code.strip().upper(), "lat": v[0], "lon": v[1], "elev_ft": v[2], "nom": v[3],
            "ville": v[4], "type": v[5], "pays": v[6]}


def nom_court(code):
    """« Tours » pour LFOT : la ville sans le département, sinon le code."""
    a = aerodrome(code)
    if not a:
        return code
    ville = (a["ville"] or a["nom"]).split(",")[0].strip()
    ville = re.sub(r"\s*\(.*\)$", "", ville)
    return ville or code


def km(a_lat, a_lon, b_lat, b_lon):
    la1, lo1, la2, lo2 = map(math.radians, (a_lat, a_lon, b_lat, b_lon))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2
                                + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    return d * 6371.0


def balise(ident, pres_de=None):
    """Balise VOR/NDB la plus proche de `pres_de` (lat, lon) parmi celles qui portent cet indicatif."""
    cands = base()["balises"].get((ident or "").strip().upper()) or []
    if not cands:
        return None
    if pres_de:
        cands = sorted(cands, key=lambda c: km(c[0], c[1], *pres_de))
    c = cands[0]
    return {"code": ident.upper(), "lat": c[0], "lon": c[1], "nom": c[2], "type": c[3]}


def proches(lat, lon, rayon_km=30, types=("L", "M"), n=4, exclure=()):
    """Aérodromes les plus proches d'un point (par défaut ceux qui ont le plus de chances d'avoir un METAR)."""
    out = []
    for code, v in base()["aerodromes"].items():
        if v[5] not in types or code in exclure:
            continue
        d = km(lat, lon, v[0], v[1])
        if d <= rayon_km:
            out.append((d, code))
    return [c for _, c in sorted(out)[:n]]


def _sans_accent(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def par_ville(texte, n=5):
    """Aérodromes dont la ville ou le nom contient le texte (« Tours » -> LFOT d'abord)."""
    t = _sans_accent(texte).strip()
    if not t:
        return []
    rang = {"L": 0, "M": 1, "S": 2}
    out = []
    for code, v in base()["aerodromes"].items():
        ville, nom = _sans_accent(v[4] or ""), _sans_accent(v[3] or "")
        premier = ville.split(",")[0].strip()
        if premier == t:
            score = 0
        elif re.search(rf"\b{re.escape(t)}\b", ville) or re.search(rf"\b{re.escape(t)}\b", nom):
            score = 1
        else:
            continue
        out.append((score, rang.get(v[5], 3), code))
    return [c for *_, c in sorted(out)[:n]]


class AvecBase(dict):
    """Dictionnaire de terrains (lat, lon, alt ft) qui complète les terrains connus par la base OurAirports."""

    def __missing__(self, code):
        a = aerodrome(code)
        if not a:
            raise KeyError(code)
        v = (a["lat"], a["lon"], a["elev_ft"] or 0.0)
        self[a["code"]] = v
        return v

    def __contains__(self, code):
        return dict.__contains__(self, code) or (isinstance(code, str) and aerodrome(code) is not None)

    def get(self, code, defaut=None):
        try:
            return self[code]
        except KeyError:
            return defaut


def point(jeton, terrains=None):
    """« LFOT », « 47.43:0.73 » ou « 47.43:0.73:357 » -> (lat, lon, alt_ft, nom) ou None."""
    j = jeton.strip()
    if ":" in j:
        parts = [float(x) for x in j.split(":")]
        return (parts[0], parts[1], parts[2] if len(parts) > 2 else 0.0, j)
    code = j.upper()
    if terrains is not None and dict.__contains__(terrains, code):
        la, lo, el = terrains[code]
        return (la, lo, el, code)
    a = aerodrome(code)
    return (a["lat"], a["lon"], a["elev_ft"] or 0.0, code) if a else None


def boite(jetons, marge=0.7, terrains=None):
    """((lat min, lat max), (lon min, lon max)) autour des points de la route, marge en degrés."""
    pts = [p for p in (point(j, terrains) for j in jetons if j.strip()) if p]
    if not pts:
        return None
    la = [p[0] for p in pts]
    lo = [p[1] for p in pts]
    return ((round(min(la) - marge, 2), round(max(la) + marge, 2)),
            (round(min(lo) - marge, 2), round(max(lo) + marge, 2)))
