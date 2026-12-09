"""Outils communs aux sources « par points » (Open-Meteo, MétéoSuisse ICON-CH1).

Les données sont ramenées sur des points le long de la route et des terrains,
et sur des altitudes fixes de 0 à 10 000 ft (pas de 500 ft), pour que
tools/coupe.py les traite comme AROME.
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
from aerodromes import AvecBase, point, proches  # noqa: E402

# Terrains habituels ; tout autre code OACI est cherché dans la base OurAirports (tools/aerodromes.py).
AIRFIELDS = AvecBase({  # lat, lon, altitude ft
    "LFPN": (48.7519, 2.1061, 538),
    "LFLP": (45.9308, 6.1064, 1521),
    "LFLJ": (45.3967, 6.6347, 6588),
    "LFLB": (45.6381, 5.8803, 779),
    "LSGG": (46.2381, 6.1089, 1411),
    "LFLS": (45.3629, 5.3294, 1302),
    "LFGJ": (47.0390, 5.4272, 645),
    "LFLM": (46.2953, 4.7956, 728),
})
HABITUELS = tuple(dict.keys(AIRFIELDS))
ALT_FT = np.arange(0, 10001, 500)
FT = 3.28084


def gc_nm(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2
                                + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    return d * 3440.065


def route_points(codes: str | None = None, step_nm: float | None = None):
    """Points le long de la route (variable ROUTE, ex. LFPN,LFLP,LFLJ) + terrains."""
    codes = (codes or os.environ.get("ROUTE", "LFPN,LFLP,LFLJ")).split(",")
    step_nm = step_nm or float(os.environ.get("ROUTE_STEP_NM", 10))
    wps = [AIRFIELDS[c.strip().upper()] for c in codes]
    pts = []
    for a, b in zip(wps[:-1], wps[1:]):
        n = max(2, int(gc_nm(a, b) / step_nm) + 1)
        for i in range(n):
            f = i / (n - 1)
            pts.append((round(a[0] + f * (b[0] - a[0]), 4), round(a[1] + f * (b[1] - a[1]), 4)))
    for la, lo, _ in AIRFIELDS.values():
        pts.append((la, lo))
    uniq = []
    for p in pts:
        if all(abs(p[0] - q[0]) > 1e-3 or abs(p[1] - q[1]) > 1e-3 for q in uniq):
            uniq.append(p)
    return np.array(uniq)


def to_altitudes(z_m, values, ground_m=None):
    """z_m, values : [niveaux] -> valeurs aux altitudes ALT_FT (NaN sous le sol)."""
    z = np.asarray(z_m, float)
    v = np.asarray(values, float)
    ok = ~(np.isnan(z) | np.isnan(v))
    out = np.full(len(ALT_FT), np.nan)
    if ok.sum() < 2:
        return out
    o = np.argsort(z[ok])
    alt_m = ALT_FT / FT
    out = np.interp(alt_m, z[ok][o], v[ok][o], left=np.nan, right=np.nan)
    if ground_m is not None and not np.isnan(ground_m):
        out[alt_m < ground_m] = np.nan
    return out


def save_points(path, lat, lon, valid, run, profiles: dict, surface: dict | None = None, ground_m=None):
    """profiles : clé -> [temps, niveaux ALT_FT, points] ; surface : clé -> [temps, points]."""
    extra = {f"sfc_{k}": v.astype("float32") for k, v in (surface or {}).items()}
    np.savez_compressed(
        path, kind=np.array("points_alt"), lat=np.asarray(lat, "float32"), lon=np.asarray(lon, "float32"),
        levels=ALT_FT, valid=np.array(valid), run=np.array(run),
        ground_m=np.asarray(ground_m if ground_m is not None else np.full(len(lat), np.nan), "float32"),
        **{k: v.astype("float16") for k, v in profiles.items()}, **extra)
