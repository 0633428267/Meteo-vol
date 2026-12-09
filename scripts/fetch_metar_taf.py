#!/usr/bin/env python3
"""
METAR (3 dernières heures), TAF et SIGMET depuis l'API publique de
l'Aviation Weather Center (aviationweather.gov), sans compte.
Écrit metar_taf.json (texte brut + heure de récupération) dans OUT_DIR.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

OUT = Path(os.environ.get("OUT_DIR", "out"))
API = "https://aviationweather.gov/api/data"
STATIONS = os.environ.get("STATIONS", "LFPN,LFPO,LFLP,LSGG,LFLB,LFLS,LFLL,LFLY,LFGJ,LFLM").split(",")
FIRS = ("LFFF", "LFMM", "LFEE", "LFBB", "LFRR", "LSAS")


def stations_vol(route=None, base=None):
    """Stations habituelles + terrains de la route + jusqu'à 3 aérodromes proches du départ et de
    l'arrivée (vol « autre », 9/12/2026 : Tours, etc.). La liste ne s'affiche pas (route masquée)."""
    base = list(base or STATIONS)
    route = route if route is not None else os.environ.get("ROUTE", "")
    jetons = [j.strip().upper() for j in route.split(",") if j.strip()]
    out = [c.strip().upper() for c in base]
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
        import aerodromes as AD
        bouts = [j for j in (jetons[:1] + jetons[-1:]) if AD.aerodrome(j)]
        for j in jetons:
            if len(j) == 4 and j.isalpha() and j not in out:
                out.append(j)
        for j in bouts:
            a = AD.aerodrome(j)
            for c in AD.proches(a["lat"], a["lon"], rayon_km=40, n=3, exclure=tuple(out)):
                out.append(c)
    except Exception:  # noqa: BLE001
        out += [j for j in jetons if len(j) == 4 and j.isalpha() and j not in out]
    return out


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "meteo-vol (usage personnel)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace").strip()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = {"fetched_utc": now, "source": "aviationweather.gov (NOAA AWC)", "stations": {}, "sigmet": [],
            "errors": []}
    stations = stations_vol()
    for code in stations:
        code = code.strip().upper()
        st = {}
        try:
            st["metar"] = [l for l in get(f"{API}/metar?ids={code}&format=raw&hours=3").splitlines() if l.strip()]
        except Exception as e:  # noqa: BLE001
            data["errors"].append(f"METAR {code}: {str(e)[:150]}")
        try:
            st["taf"] = get(f"{API}/taf?ids={code}&format=raw") or None
        except Exception as e:  # noqa: BLE001
            data["errors"].append(f"TAF {code}: {str(e)[:150]}")
        data["stations"][code] = st
        time.sleep(0.7)
    try:
        raw = get(f"{API}/isigmet?format=raw")
        blocks = [b.strip() for b in raw.split("\n\n") if b.strip()]
        data["sigmet"] = [b for b in blocks if any(f in b for f in FIRS)]
    except Exception as e:  # noqa: BLE001
        data["errors"].append(f"SIGMET: {str(e)[:150]}")
    (OUT / "metar_taf.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
    man = OUT / "manifest.json"
    m = json.loads(man.read_text()) if man.exists() else {}
    m["metar_taf"] = {"fetched_utc": now, "file": "metar_taf.json", "stations": len(data["stations"]),
                      "errors": len(data["errors"])}
    man.write_text(json.dumps(m, indent=1))
    print(json.dumps({k: v for k, v in data.items() if k != "stations"}, indent=1)[:1500])
    sys.exit(0 if not data["errors"] or len(data["errors"]) < len(STATIONS) else 1)


if __name__ == "__main__":
    main()
