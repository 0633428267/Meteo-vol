#!/usr/bin/env python3
"""
Open-Meteo (gratuit, sans compte ni clé, usage non commercial) : profils
1000 -> 600 hPa de plusieurs modèles le long de la route, ramenés sur des
altitudes 0-10 000 ft, + surface aux terrains (dont MétéoSuisse ICON-CH1).

Fichiers écrits dans OUT_DIR : om_<modèle>.npz, et la clé "openmeteo" du manifest.
Les identifiants de modèle sont essayés dans l'ordre ; le premier accepté est
noté dans log_openmeteo.json.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from points import ALT_FT, route_points, save_points, terrains_route, to_altitudes  # noqa: E402

OUT = Path(os.environ.get("OUT_DIR", "out"))
API = os.environ.get("OM_API", "https://api.open-meteo.com/v1/forecast")
LEVELS = [1000, 975, 950, 925, 900, 850, 800, 700, 600]
PVARS = ["temperature", "relative_humidity", "cloud_cover", "wind_speed", "wind_direction", "geopotential_height"]
SVARS = ["temperature_2m", "relative_humidity_2m", "dew_point_2m", "visibility", "cloud_cover_low",
         "weather_code", "freezing_level_height"]
# nom court -> identifiants possibles chez Open-Meteo, profils (True) ou surface seule (False)
MODELS = {
    "icon_d2": (["dwd_icon_d2", "icon_d2"], True),
    "icon_eu": (["dwd_icon_eu", "icon_eu"], True),
    "ecmwf": (["ecmwf_ifs025", "ecmwf_ifs"], True),
    "gfs": (["gfs_seamless", "ncep_gfs013", "gfs013"], True),
    "icon_ch1": (["meteoswiss_icon_ch1"], False),
    "icon_ch2": (["meteoswiss_icon_ch2"], False),
}
PAUSE_S = float(os.environ.get("OM_PAUSE_S", 30))  # reste sous 600 appels pondérés / minute
FORECAST_DAYS = int(os.environ.get("OM_DAYS", 3))

log = {"started_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "models": {}, "errors": []}


def get(params):
    url = API + "?" + urllib.parse.urlencode(params, safe=",")
    req = urllib.request.Request(url, headers={"User-Agent": "meteo-vol (usage personnel)"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def fetch(short, ids, profiles, pts):
    if profiles:
        hourly = [f"{v}_{p}hPa" for p in LEVELS for v in PVARS] + SVARS
        lat, lon = pts[:, 0], pts[:, 1]
    else:
        hourly = SVARS
        ap = np.array([(a[0], a[1]) for a in terrains_route().values()])
        lat, lon = ap[:, 0], ap[:, 1]
    base = {"latitude": ",".join(f"{x:.4f}" for x in lat), "longitude": ",".join(f"{x:.4f}" for x in lon),
            "hourly": ",".join(hourly), "wind_speed_unit": "ms", "forecast_days": FORECAST_DAYS,
            "timezone": "GMT"}
    last = None
    for mid in ids:
        try:
            res = get({**base, "models": mid})
            res = res if isinstance(res, list) else [res]
            if not any(any(v is not None for v in r["hourly"].get(hourly[0], [])) for r in res):
                last = f"{mid}: réponse vide"
                continue
            log["models"][short] = {"id": mid, "points": len(res), "variables": len(hourly)}
            return mid, res, lat, lon
        except Exception as e:  # noqa: BLE001
            last = f"{mid}: {str(e)[:200]}"
    raise RuntimeError(last)


def model_run(mid):
    """Heure du dernier run du modèle chez Open-Meteo (métadonnées publiques), si disponible."""
    try:
        url = f"https://api.open-meteo.com/data/{mid}/static/meta.json"
        req = urllib.request.Request(url, headers={"User-Agent": "meteo-vol (usage personnel)"})
        meta = json.loads(urllib.request.urlopen(req, timeout=30).read())
        t = meta.get("last_run_initialisation_time")
        if t:
            return dt.datetime.fromtimestamp(int(t), dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"meta {mid}: {str(e)[:120]}")
    return None


def arr(res, key):
    return np.array([[np.nan if x is None else x for x in r["hourly"].get(key, [None] * len(r["hourly"]["time"]))]
                     for r in res], float).T  # [temps, points]


def build(short, mid, res, lat, lon, profiles):
    times = res[0]["hourly"]["time"]
    valid = [t + "Z" if len(t) == 16 else t for t in times]
    nt, npts = len(times), len(res)
    ground = np.array([r.get("elevation", np.nan) for r in res], float)
    prof = {}
    if profiles:
        cube = {v: np.stack([arr(res, f"{v}_{p}hPa") for p in LEVELS], 1) for v in PVARS}  # [t, lev, pts]
        z = cube["geopotential_height"]
        ws, wd = cube["wind_speed"], np.radians(cube["wind_direction"])
        u, v = -ws * np.sin(wd), -ws * np.cos(wd)
        for key, src in (("t", cube["temperature"]), ("rh", cube["relative_humidity"]),
                         ("cc", cube["cloud_cover"]), ("u", u), ("v", v)):
            out = np.full((nt, len(ALT_FT), npts), np.nan)
            for ti in range(nt):
                for k in range(npts):
                    out[ti, :, k] = to_altitudes(z[ti, :, k], src[ti, :, k], ground[k])
            prof[key] = out
    sfc = {}
    for key, name in (("t2m", "temperature_2m"), ("rh2m", "relative_humidity_2m"), ("td2m", "dew_point_2m"),
                      ("vis", "visibility"), ("lcc", "cloud_cover_low"), ("wcode", "weather_code"),
                      ("fzl", "freezing_level_height")):
        a = arr(res, name)
        if not np.all(np.isnan(a)):
            sfc[key] = a
    init = model_run(mid)
    run = init or f"inconnu (récupéré {log['started_utc']})"
    fname = f"om_{short}.npz"
    save_points(OUT / fname, lat, lon, valid, run, prof, sfc, ground)
    return {"file": fname, "model_id": mid, "run": init, "valid": [valid[0], valid[-1]],
            "fetched_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "profiles": sorted(prof), "surface": sorted(sfc)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pts = route_points()
    wanted = [m.strip() for m in os.environ.get("OM_MODELS", ",".join(MODELS)).split(",") if m.strip() in MODELS]
    man_path = OUT / "manifest.json"
    manifest = json.loads(man_path.read_text()) if man_path.exists() else {}
    om = {}
    for i, short in enumerate(wanted):
        ids, profiles = MODELS[short]
        try:
            mid, res, lat, lon = fetch(short, ids, profiles, pts)
            om[short] = build(short, mid, res, lat, lon, profiles)
        except Exception as e:  # noqa: BLE001
            log["errors"].append(f"{short}: {e}")
        if i < len(wanted) - 1:
            time.sleep(PAUSE_S)
    manifest["openmeteo"] = {"updated_utc": log["started_utc"], "models": om,
                             "attribution": "Weather data by Open-Meteo.com (CC BY 4.0)"}
    man_path.write_text(json.dumps(manifest, indent=1))
    (OUT / "log_openmeteo.json").write_text(json.dumps(log, indent=1))
    print(json.dumps(log, indent=1)[:3000])
    sys.exit(0 if om else 1)


if __name__ == "__main__":
    main()
