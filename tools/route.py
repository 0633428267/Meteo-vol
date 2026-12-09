"""
Route et heures de passage (backlog B1, audit 3.1).

Règle : un point cité dans la route (« via Annecy ») est un POINT DE PASSAGE. Une escale n'existe que
si elle est demandée explicitement, avec sa durée ; sans durée, elle est refusée (il faut la demander).
Les heures de passage sont continues sur toute la route, à vitesse sol constante (hypothèse de
planification), montée et descente non modélisées.
"""
from __future__ import annotations

import datetime as dt
import math
import os
import sys
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aerodromes import AvecBase, balise  # noqa: E402

AIRFIELDS = AvecBase({  # lat, lon, altitude ft ; autres codes OACI : base OurAirports
    "LFPN": (48.7519, 2.1061, 538), "LFPO": (48.7233, 2.3794, 291), "LFLP": (45.9308, 6.1064, 1521),
    "LFLJ": (45.3967, 6.6347, 6588), "LFLB": (45.6381, 5.8803, 779), "LSGG": (46.2381, 6.1089, 1411),
    "LFLS": (45.3629, 5.3294, 1302), "LFLL": (45.7256, 5.0811, 821), "LFLY": (45.7272, 4.9444, 659),
    "LFGJ": (47.0390, 5.4272, 645), "LFLM": (46.2953, 4.7956, 728),
})


class RouteError(ValueError):
    pass


@dataclass
class Point:
    code: str
    lat: float
    lon: float
    elev_ft: float
    stop_min: int | None = None  # None = point de passage


def gc_nm(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2
                                + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    return d * 3440.065


def parse_route(spec: str, stops: dict | None = None) -> list[Point]:
    """spec = « LFPN,LFLP,LFLJ » ; stops = {"LFLP": 60} seulement si l'escale est demandée.
    Une escale sans durée (valeur None) lève RouteError : demander la durée au pilote."""
    stops = stops or {}
    pts = []
    for code in [c.strip().upper() for c in spec.split(",") if c.strip()]:
        if code not in AIRFIELDS:
            # plan de vol (9/12/2026) : « lat:lon[:alt] » ou balise VOR/NDB, mémorisés comme points de passage
            if ":" in code:
                v = [float(x) for x in code.split(":")]
                AIRFIELDS[code] = (v[0], v[1], v[2] if len(v) > 2 else 0.0)
            elif (b := balise(code, (pts[-1].lat, pts[-1].lon) if pts else None)):
                AIRFIELDS[code] = (b["lat"], b["lon"], 0.0)
            else:
                raise RouteError(f"point inconnu : {code}")
        lat, lon, el = AIRFIELDS[code]
        pts.append(Point(code, lat, lon, el))
    if len(pts) < 2:
        raise RouteError("il faut au moins un départ et une arrivée")
    for code, dur in stops.items():
        idx = [i for i, p in enumerate(pts) if p.code == code.upper()]
        if not idx or idx[0] in (0, len(pts) - 1):
            raise RouteError(f"escale {code} : ce n'est pas un point intermédiaire de la route")
        if dur is None:
            raise RouteError(f"escale à {code} demandée sans durée : demander la durée au pilote")
        pts[idx[0]].stop_min = int(dur)
    return pts


def timeline(points: list[Point], takeoff_utc: dt.datetime, gs_kt: float = 130.0):
    """Une ligne par point : distance cumulée, heure d'arrivée, heure de départ (après escale)."""
    rows, t, cum = [], takeoff_utc, 0.0
    for i, p in enumerate(points):
        if i:
            leg = gc_nm(points[i - 1], p)
            cum += leg
            t = t + dt.timedelta(hours=leg / gs_kt)
        row = {"code": p.code, "cum_nm": round(cum, 1), "eta_utc": t if i else None,
               "etd_utc": None, "type": "départ" if i == 0 else ("arrivée" if i == len(points) - 1 else
                                                               ("escale" if p.stop_min else "point de passage"))}
        if i == 0:
            row["etd_utc"] = takeoff_utc
        elif p.stop_min:
            t = t + dt.timedelta(minutes=p.stop_min)
            row["etd_utc"] = t
            row["escale_min"] = p.stop_min
        rows.append(row)
    return rows
