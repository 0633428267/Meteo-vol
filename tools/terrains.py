#!/usr/bin/env python3
"""
Module « brouillard givrant et basses couches » : série horaire aux terrains
(visibilité, brouillard, type de précipitation, nébulosité basse, T et HR 2 m)
depuis AROME (0-48 h) et AROME-PI (0-6 h), avec un diagnostic en 4 cas :

  1. brouillard (ou brume dense) à température positive ;
  2. brouillard à température négative : potentiellement givrant, À CONFIRMER
     par un METAR FZFG (ne jamais le tenir pour acquis) ;
  3. stratus bas à température négative (nébulosité basse ≥ 90 %, T ≤ 0) ;
  4. précipitation verglaçante diagnostiquée par le type de précipitation.

Exemple :
  python tools/terrains.py --repo UTILISATEUR/meteo-vol --terrains LFLP,LSGG,LFLB,LFPN
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from coupe import AIRFIELDS, load  # noqa: E402

for _c, _v in {"LFLM": (46.2953, 4.7956, 728)}.items():
    AIRFIELDS.setdefault(_c, _v)

# Codes OMM (table GRIB2 4.201) supposés pour le type de précipitation :
# à vérifier sur les premières données réelles.
PTYPE = {0: "aucune", 1: "pluie", 3: "PLUIE VERGLAÇANTE", 5: "neige", 6: "neige mouillée", 7: "pluie et neige",
         8: "granules de glace", 9: "grésil", 10: "grêle", 11: "bruine", 12: "BRUINE VERGLAÇANTE"}
FREEZING = {3, 12}
# Codes temps présent OMM 4677 simplifiés (Open-Meteo weather_code)
WCODE = {45: "brouillard", 48: "BROUILLARD GIVRANT", 51: "bruine", 53: "bruine", 55: "bruine",
         56: "BRUINE VERGLAÇANTE", 57: "BRUINE VERGLAÇANTE", 61: "pluie", 63: "pluie", 65: "pluie",
         66: "PLUIE VERGLAÇANTE", 67: "PLUIE VERGLAÇANTE", 71: "neige", 73: "neige", 75: "neige", 77: "grains"}


def nearest(d, la, lo):
    if str(d.get("kind", "")) == "points_alt":
        dist = np.hypot(d["lat"].astype(float) - la, (d["lon"].astype(float) - lo) * 0.7)
        k = int(dist.argmin())
        return ("pt", k) if dist[k] < 0.05 else None
    i = int(np.abs(d["lat"].astype(float) - la).argmin())
    j = int(np.abs(d["lon"].astype(float) - lo).argmin())
    ok = (abs(float(d["lat"][i]) - la) < 0.1) and (abs(float(d["lon"][j]) - lo) < 0.1)
    return (i, j) if ok else None


def diag(v):
    vis, t, lcc, pt, fog = v.get("vis"), v.get("t2m"), v.get("lcc"), v.get("ptype"), v.get("fog")
    wc = v.get("wcode")
    if wc is not None and not np.isnan(wc) and int(wc) in (48, 56, 57, 66, 67):
        return {48: "2 BROUILLARD GIVRANT prévu (code 48, à confirmer METAR FZFG)", 56: "4 BRUINE VERGLAÇANTE",
                57: "4 BRUINE VERGLAÇANTE", 66: "4 PLUIE VERGLAÇANTE", 67: "4 PLUIE VERGLAÇANTE"}[int(wc)]
    if wc is not None and not np.isnan(wc) and int(wc) == 45:
        fog = 1.0
    if vis is not None and vis > 100000:  # au cas où l'unité ne serait pas le mètre
        vis = None
    fogsig = (vis is not None and vis < 1000) or (fog is not None and fog > 0.5)
    out = []
    if pt is not None and int(round(pt)) in FREEZING:
        out.append("4 PRÉCIP. VERGLAÇANTE")
    if fogsig:
        out.append("2 BROUILLARD T≤0 (FZFG possible)" if t is not None and t <= 0 else "1 brouillard")
    elif vis is not None and vis < 5000:
        out.append("brume")
    if lcc is not None and lcc >= 90 and t is not None and t <= 0 and not fogsig:
        out.append("3 stratus bas T≤0")
    return ", ".join(out) or "-"


def fmt_cell(k, x):
    if np.isnan(x):
        return "n/d"
    if k.startswith("ptype"):
        return PTYPE.get(int(round(x)), str(int(round(x))))
    if k == "wcode":
        return WCODE.get(int(x), str(int(x)))
    return f"{x:.0f}" if abs(x) >= 10 else f"{x:.1f}"


def airfield_rows(d, code):
    """(clés, lignes) pour un terrain : chaque ligne = heure UTC, valeurs formatées, diagnostic."""
    p = nearest(d, *AIRFIELDS[code][:2])
    if p is None:
        return [], []
    pts = p[0] == "pt"
    names = ("vis", "vis_hydro", "fog", "ptype", "ptype_sev", "lcc", "t2m", "rh2m", "wcode")
    keys = [k for k in names if (f"sfc_{k}" if pts else k) in d]
    rows = []
    for ti, vt in enumerate(d["valid"]):
        if pts:
            v = {k: float(d[f"sfc_{k}"][ti, p[1]]) for k in keys}
        else:
            v = {k: float(d[k][ti, p[0], p[1]]) for k in keys}
        rows.append({"heure": str(vt), "valeurs": {k: fmt_cell(k, v[k]) for k in keys}, "diagnostic": diag(v)})
    return keys, rows


def table(d, code, label):
    keys, rows = airfield_rows(d, code)
    if not keys:
        return None
    out = [f"\n{code} – {label} – run {d['run']}",
           "  heure UTC  " + " ".join(f"{k:>9}" for k in keys) + "  diagnostic"]
    for r in rows:
        out.append(f"  {r['heure'][5:16]}  " + " ".join(f"{r['valeurs'][k][:9]:>9}" for k in keys)
                   + "  " + r["diagnostic"])
    return "\n".join(out)


SURFACE_SOURCES = [("aromepi_surface_alpes.npz", "AROME-PI 0-6 h"), ("aromepi_surface_paris.npz", "AROME-PI 0-6 h"),
                   ("arome_surface_route.npz", "AROME 0-48 h"),
                   ("om_icon_ch1.npz", "MétéoSuisse ICON-CH1 via Open-Meteo"),
                   ("om_icon_d2.npz", "ICON-D2 via Open-Meteo"), ("om_ecmwf.npz", "ECMWF via Open-Meteo")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--terrains", default="LFPN,LFLP,LSGG,LFLB,LFLS")
    a = ap.parse_args()
    sources = SURFACE_SOURCES
    data = []
    for f, lab in sources:
        try:
            data.append((load(a.repo, f), lab))
        except Exception as e:  # noqa: BLE001
            print(f"({f} indisponible : {e})")
    for code in a.terrains.split(","):
        code = code.strip().upper()
        for d, lab in data:
            t = table(d, code, lab)
            if t:
                print(t)
    print("\nRappel : un brouillard à T ≤ 0 n'est givrant que si le METAR le confirme (FZFG). "
          "Codes de type de précipitation et unités à valider sur les premières données réelles.")


if __name__ == "__main__":
    main()
