#!/usr/bin/env python3
"""
MétéoSuisse ICON-CH1-EPS (maille ~1 km, 33 h, run toutes les 3 h), membre de
contrôle, données ouvertes sans compte (Source: MeteoSwiss).

Les fichiers GRIB2 sont sur la grille native ICON (triangles) et en niveaux
modèle (80 couches) : on télécharge chaque champ, on extrait les colonnes aux
points de la route, des terrains et d'une petite grille Alpes, on les ramène
sur des altitudes 0-10 000 ft, puis on jette le fichier (jusqu'à ~180 Mo pièce).

Sortie : icon_ch1.npz (format « points_alt ») et la clé "icon_ch1" du manifest.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import traceback
from functools import partial
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from points import ALT_FT, route_points, save_points, to_altitudes  # noqa: E402

OUT = Path(os.environ.get("OUT_DIR", "out"))
STEP_H = int(os.environ.get("CH1_STEP_H", 3))
MAX_H = int(os.environ.get("CH1_MAX_H", 33))
N_CYCLES = int(os.environ.get("CH1_N_CYCLES", 4))   # cycles essayés en reculant de 3 h (22/12/2026)
ALPES = ((45.2, 46.4), (5.7, 7.1), 0.05)  # petite grille autour d'Annecy-Courchevel
COLL = "ogd-forecasting-icon-ch1"
STAC_ID = "ch.meteoschweiz.ogd-forecasting-icon-ch1"

log = {"started_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
       "variables": {}, "files": 0, "errors": []}


# ---------- accès MétéoSuisse (remplaçables pour les tests) ----------
def ogd():
    from earthkit.data import config
    from meteodatalab import ogd_api
    config.set("cache-policy", "off")
    return ogd_api


def load_constants():
    """Renvoie lat, lon (degrés), hsurf (m), hhl [demi-niveaux, cellules] (m)."""
    from meteodatalab import data_source, grib_decoder
    api = ogd()
    h_url = api.get_collection_asset_url(STAC_ID, "horizontal_constants_icon-ch1-eps.grib2")
    v_url = api.get_collection_asset_url(STAC_ID, "vertical_constants_icon-ch1-eps.grib2")
    nocoords = lambda uuid: {}  # noqa: E731
    h = grib_decoder.load(data_source.URLDataSource(urls=[h_url]), {"param": ["CLAT", "CLON", "HSURF"]},
                          geo_coords=nocoords)
    v = grib_decoder.load(data_source.URLDataSource(urls=[v_url]), {"param": ["HHL"]}, geo_coords=nocoords)
    lat, lon = np.asarray(h["CLAT"].squeeze()), np.asarray(h["CLON"].squeeze())
    if np.nanmax(np.abs(lat)) < 3.2:  # radians
        lat, lon = np.degrees(lat), np.degrees(lon)
    return lat, lon, np.asarray(h["HSURF"].squeeze()), np.asarray(v["HHL"].squeeze())


def available(var, horizon, ref="latest"):
    api = ogd()
    req = api.Request(collection=COLL, variable=var, reference_datetime=ref, perturbed=False,
                      horizon=horizon)
    return len(api.get_asset_urls(req)) > 0


def get_field(var, horizon, ref="latest"):
    """Renvoie (run ISO, array [niveaux, cellules] ou [cellules]).
    ref = "latest" pour le premier champ, puis le cycle verrouillé (ISO 8601)."""
    api = ogd()
    req = api.Request(collection=COLL, variable=var, reference_datetime=ref, perturbed=False,
                      horizon=horizon)
    da = api.get_from_ogd(req)
    run = str(np.datetime_as_string(da["ref_time"].values.ravel()[0], unit="m")) + "Z"
    da = da.squeeze()
    dims = [d for d in da.dims if d != "cell"] + ["cell"]
    return run, np.asarray(da.transpose(*dims).values)


def choisir_cycle(run_latest, horizons, essais=None):
    """Cycle le plus récent dont la DERNIÈRE échéance voulue est déjà publiée (22/12/2026).

    « latest » chez MétéoSuisse désigne le run le plus récent, même s'il n'a encore publié que ses premières
    échéances : le 21/12 à 22:18Z, le run de 21Z n'avait que +0, et toutes les échéances suivantes ont
    échoué (« list index out of range »). On recule donc de 3 h en 3 h jusqu'à un run complet.
    Renvoie (ref ISO « AAAA-MM-JJTHH:MM:00Z », nombre de cycles reculés). Sans run complet : le plus récent."""
    t0 = dt.datetime.strptime(run_latest[:16], "%Y-%m-%dT%H:%M")
    for k in range(N_CYCLES):
        ref = (t0 - dt.timedelta(hours=3 * k)).strftime("%Y-%m-%dT%H:%M") + ":00Z"
        try:
            ok = available("T", horizons[-1], ref)
        except Exception as e:  # noqa: BLE001
            ok = False
            log["errors"].append(f"test du cycle {ref} : {str(e)[:150]}")
        if essais is not None:
            essais.append({"cycle": ref, "derniere_echeance_publiee": bool(ok)})
        if ok:
            return ref, k
    log["errors"].append(f"aucun des {N_CYCLES} derniers cycles n'a publié +{horizons[-1]} : run le plus récent, partiel")
    return run_latest[:16] + ":00Z", 0


def save_params_csv():
    """Liste officielle des paramètres (Overview of Parameters), archivée avec les données."""
    import urllib.request
    url = ogd().get_collection_asset_url(STAC_ID, "params_icon-ch1-eps.csv")
    (OUT / "params_icon_ch1.csv").write_bytes(urllib.request.urlopen(url, timeout=60).read())
# ----------------------------------------------------------------------


def target_points():
    pts = list(map(tuple, route_points()))
    (la0, la1), (lo0, lo1), s = ALPES
    for la in np.arange(la0, la1 + 1e-6, s):
        for lo in np.arange(lo0, lo1 + 1e-6, s):
            pts.append((round(la, 3), round(lo, 3)))
    return np.array(pts)


def nearest_cells(lat, lon, pts):
    from scipy.spatial import cKDTree

    def xyz(la, lo):
        la, lo = np.radians(la), np.radians(lo)
        return np.c_[np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)]

    d, idx = cKDTree(xyz(lat, lon)).query(xyz(pts[:, 0], pts[:, 1]))
    inside = d * 6371 < 3.0  # à plus de 3 km d'une cellule : hors domaine
    return idx, inside


def rh_from(qv, t, p):
    e = qv * p / (0.622 + 0.378 * qv) / 100.0
    tc = t - 273.15
    es = 6.112 * np.exp(17.62 * tc / (243.12 + tc))
    return np.clip(100 * e / es, 0, 100)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pts = target_points()
    try:
        lat, lon, hsurf, hhl = load_constants()
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"constantes : {e}")
        log["errors"].append(traceback.format_exc()[-1500:])
        (OUT / "log_icon_ch1.json").write_text(json.dumps(log, indent=1))
        sys.exit(1)
    idx, inside = nearest_cells(lat, lon, pts)
    ground = np.where(inside, hsurf[idx], np.nan)
    hhl_c = hhl[:, idx]
    hfl = 0.5 * (hhl_c[:-1] + hhl_c[1:])  # hauteur des niveaux pleins [80, points]

    horizons = [dt.timedelta(hours=h) for h in range(0, MAX_H + 1, STEP_H)]
    try:
        save_params_csv()
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"params csv : {str(e)[:200]}")
    # Verrouiller un seul cycle : le premier champ fixe le run, tous les autres le demandent explicitement
    run = None
    ref = "latest"
    first = None
    try:
        run0, first = get_field("T", horizons[0])
        ref, recul = choisir_cycle(run0, horizons, log.setdefault("cycles_essayes", []))
        run = ref[:16] + "Z"
        if recul:
            first = None          # le T +0 lu vient du run trop récent : on relit celui du cycle retenu
        log["cycle_verrouille"] = ref
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"T +0 (choix du cycle) : {str(e)[:200]}")
    use_relhum = False
    try:
        use_relhum = available("RELHUM", dt.timedelta(hours=STEP_H), ref)
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"test RELHUM : {e}")
    wanted = ["T", "U", "V", "QC"] + (["RELHUM"] if use_relhum else ["QV", "P"])
    log["variables"]["humidite"] = "RELHUM" if use_relhum else "calculée depuis QV, T, P"

    cols = {v: np.full((len(horizons), hfl.shape[0], len(pts)), np.nan) for v in wanted}
    for ti, h in enumerate(horizons):
        for var in wanted:
            try:
                if var == "T" and ti == 0 and first is not None:
                    r, a = run, first
                else:
                    r, a = get_field(var, h, ref)
                if run is not None and r[:16] != run[:16]:
                    log["errors"].append(f"{var} +{h}: cycle {r} différent de {run}, ignoré")
                    continue
                run = run or r
                log["files"] += 1
                if a.ndim == 2 and a.shape[0] == hfl.shape[0]:
                    cols[var][ti] = a[:, idx]
                elif a.ndim == 2 and a.shape[0] == hfl.shape[0] + 1:  # demi-niveaux
                    c = a[:, idx]
                    cols[var][ti] = 0.5 * (c[:-1] + c[1:])
                else:
                    log["errors"].append(f"{var} +{h}: forme {a.shape} inattendue")
                del a
            except Exception as e:  # noqa: BLE001
                log["errors"].append(f"{var} +{h}: {str(e)[:200]}")
        log["last_step"] = str(h)
        (OUT / "log_icon_ch1.json").write_text(json.dumps(log, indent=1))

    if run is None:
        log["errors"].append("aucun champ récupéré")
        (OUT / "log_icon_ch1.json").write_text(json.dumps(log, indent=1))
        sys.exit(1)

    t = cols["T"]
    rh = cols["RELHUM"] if use_relhum else rh_from(cols["QV"], t, cols["P"])
    fields = {"t": t - 273.15, "rh": rh, "u": cols["U"], "v": cols["V"], "clw": cols["QC"]}
    prof = {k: np.full((len(horizons), len(ALT_FT), len(pts)), np.nan) for k in fields}
    for ti in range(len(horizons)):
        for k in range(len(pts)):
            if not inside[k]:
                continue
            for key, src in fields.items():
                prof[key][ti, :, k] = to_altitudes(hfl[:, k], src[ti, :, k], ground[k])

    run_dt = dt.datetime.strptime(run[:16], "%Y-%m-%dT%H:%M")
    valid = [(run_dt + h).strftime("%Y-%m-%dT%H:%MZ") for h in horizons]
    save_points(OUT / "icon_ch1.npz", pts[:, 0], pts[:, 1], valid, run, prof, None, ground)

    man_path = OUT / "manifest.json"
    manifest = json.loads(man_path.read_text()) if man_path.exists() else {}
    manifest["icon_ch1"] = {"run": run, "file": "icon_ch1.npz", "valid": [valid[0], valid[-1]],
                            "fetched_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "points": int(inside.sum()), "attribution": "Source: MeteoSwiss"}
    man_path.write_text(json.dumps(manifest, indent=1))
    log["finished_utc"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (OUT / "log_icon_ch1.json").write_text(json.dumps(log, indent=1))
    print(json.dumps(log, indent=1)[:3000])


if __name__ == "__main__":
    main()
