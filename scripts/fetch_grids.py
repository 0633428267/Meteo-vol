#!/usr/bin/env python3
"""
Télécharge les grilles Météo-France utiles au vol à basse altitude et les écrit
en fichiers .npz compacts dans OUT_DIR (publiés ensuite sur la branche `data`).

- AROME 0,025° et ARPEGE 0,1° : profils isobares 1000 -> 700 hPa (~0-10 000 ft)
  sur le couloir Paris -> Alpes (température, humidité, vent, géopotentiel,
  eau liquide nuageuse si disponible).
- AROME 0,025° et AROME-PI 0,01° : champs de surface pour le brouillard et les
  phénomènes verglaçants (visibilité, diagnostic brouillard, type de
  précipitation, nébulosité basse, T et HR à 2 m) s'ils existent dans l'API.

Les noms des variables sont cherchés dans les capabilities ; la liste complète
est enregistrée dans capabilities_<modèle>.json et chaque choix dans log.json.
Une variable absente n'arrête jamais le run.

Secret requis : METEOFRANCE_APPLICATION_ID (la chaîne après "Basic").

Depuis le 7/12/2026 : téléchargement À LA DEMANDE seulement, limité à la fenêtre du vol.
  VOL_DEPART     décollage en heure de Paris, « AAAA-MM-JJ HH:MM » (obligatoire)
  VOL_DUREE_H    durée couverte après le décollage, en heures (défaut 3)
  MODELS         « auto » (défaut) : AROME si le vol est à moins de 48 h, ARPEGE au-delà de 42 h,
                 AROME-PI si le décollage est dans moins de 6 h ; ou une liste explicite.
  MAX_REQUETES   plafond de requêtes par passage (défaut 700) ; au-delà, arrêt.
On ne garde que les échéances comprises entre (décollage − 1 h) et (fin + 1 h).
À la première page « Request Rejected » du pare-feu Météo-France, tout s'arrête.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grid_align as GA  # noqa: E402
import mf_token as MT  # noqa: E402

OUT = Path(os.environ.get("OUT_DIR", "out"))
APP_ID = os.environ.get("METEOFRANCE_APPLICATION_ID", "").strip()
if APP_ID.lower().startswith("basic "):
    APP_ID = APP_ID[6:].strip()
PAUSE_S = float(os.environ.get("PAUSE_S", 1.3))  # limite Météo-France ~50 requêtes/min
MAX_REQUETES = int(os.environ.get("MAX_REQUETES", 700))
MARGE = dt.timedelta(hours=1)


class PlafondAtteint(RuntimeError):
    fatal = True


def fenetre_vol(depart_local: str, duree_h: float = 3.0):
    """« 2026-12-08 10:30 » (heure de Paris) -> (début, fin) en UTC naïf, marge de 1 h comprise."""
    import zoneinfo
    if not depart_local or not depart_local.strip():
        raise ValueError("VOL_DEPART manquant : le téléchargement Météo-France ne se fait que pour un vol donné")
    t = dt.datetime.strptime(depart_local.strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    t = t.replace(tzinfo=zoneinfo.ZoneInfo("Europe/Paris")).astimezone(dt.timezone.utc).replace(tzinfo=None)
    return t - MARGE, t + dt.timedelta(hours=float(duree_h)) + MARGE


def modeles_auto(debut, fin, now=None):
    """Seulement les modèles utiles à cette échéance (évite ARPEGE et AROME-PI pour rien)."""
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    out = []
    if fin - now <= dt.timedelta(hours=48):
        out.append("arome")
    if fin - now > dt.timedelta(hours=42):
        out.append("arpege")
    if debut - now <= dt.timedelta(hours=6) and fin > now:
        out.append("aromepi")
    return out


def dans_fenetre(run_dt, horizons, fenetre, step_min):
    """Échéances dont l'heure de validité tombe dans la fenêtre, au pas demandé."""
    debut, fin = fenetre
    return [h for h in horizons
            if h.total_seconds() % (step_min * 60) == 0 and debut <= run_dt + h <= fin]


FENETRE = None   # fixée dans main()

BOXES = {
    "route": ((45.0, 49.2), (1.5, 7.2)),   # Toussus -> Annecy -> Courchevel
    "alpes": ((45.2, 46.4), (5.7, 7.1)),   # Annecy, Genève, Chambéry, Tarentaise
    "paris": ((48.5, 49.0), (1.7, 2.6)),   # Toussus, Orly
}
LEVELS = [1000, 950, 925, 900, 850, 800, 750, 700]

# clé : (nom exact probable, mots-clés obligatoires, mots exclus)
PROFILE_VARS = {
    "t": ("TEMPERATURE__ISOBARIC_SURFACE", ["TEMPERATURE", "ISOBARIC"], ["WET", "POTENTIAL", "DEW"]),
    "rh": ("RELATIVE_HUMIDITY__ISOBARIC_SURFACE", ["RELATIVE_HUMIDITY", "ISOBARIC"], []),
    "u": ("U_COMPONENT_OF_WIND__ISOBARIC_SURFACE", ["U_COMPONENT_OF_WIND", "ISOBARIC"], ["GUST"]),
    "v": ("V_COMPONENT_OF_WIND__ISOBARIC_SURFACE", ["V_COMPONENT_OF_WIND", "ISOBARIC"], ["GUST"]),
    "z": ("GEOPOTENTIAL__ISOBARIC_SURFACE", ["GEOPOTENTIAL", "ISOBARIC"], []),
    "clw": (None, ["CLOUD", "WATER", "ISOBARIC"], ["ICE", "VAPOUR", "VAPOR", "RAIN", "SNOW", "GRAUPEL"]),
}
SURFACE_VARS = {
    "vis": (None, ["VISIBILITY"], ["HYDRO", "PRECIP"]),
    "vis_hydro": (None, ["VISIBILITY"], []),          # gardé seulement s'il diffère de vis
    "fog": (None, ["FOG"], []),
    "ptype": (None, ["PRECIPITATION_TYPE"], ["SEVER"]),
    "ptype_sev": (None, ["SEVER", "PRECIPITATION_TYPE"], []),
    "lcc": (None, ["LOW_CLOUD_COVER"], []),
    "t2m": (None, ["TEMPERATURE", "SPECIFIC_HEIGHT_LEVEL_ABOVE_GROUND"], ["WET", "DEW", "MAX", "MIN"]),
    "rh2m": (None, ["RELATIVE_HUMIDITY", "SPECIFIC_HEIGHT_LEVEL_ABOVE_GROUND"], []),
    "freezing": (None, ["FREEZING"], []),
}

MODELS = {
    # nom : classe meteole, kwargs, {type: (boîtes, pas en minutes, échéance max en h, sous-échantillonnage)}
    "arome": ("AromeForecast", {"territory": "FRANCE", "precision": 0.025}, {
        "profile": (["route"], 60 * int(os.environ.get("AROME_STEP_H", 3)), int(os.environ.get("AROME_MAX_H", 48)), 2),
        "surface": (["route"], 60 * int(os.environ.get("AROME_STEP_H", 3)), int(os.environ.get("AROME_MAX_H", 48)), 2),
    }),
    "arpege": ("ArpegeForecast", {"territory": "EUROPE"}, {
        "profile": (["route"], 60 * int(os.environ.get("ARPEGE_STEP_H", 6)), int(os.environ.get("ARPEGE_MAX_H", 96)), 1),
    }),
    "aromepi": ("AromePIForecast", {"territory": "FRANCE", "precision": 0.01}, {
        "surface": (["alpes", "paris"], int(os.environ.get("PI_STEP_MIN", 30)), 6, 1),
    }),
}

log: dict = {"started_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "models": {}, "errors": [], "total_requetes": 0}


def save_log():
    OUT.mkdir(parents=True, exist_ok=True)
    log["finished_utc"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (OUT / "log.json").write_text(json.dumps(log, indent=1, default=str))
    # historique des 30 derniers passages (le journal seul est écrasé à chaque passage)
    hist_f = OUT / "log_historique.json"
    try:
        hist = json.loads(hist_f.read_text()) if hist_f.exists() else []
    except ValueError:
        hist = []
    resume = {"debut": log.get("started_utc"), "fin": log.get("finished_utc"), "modeles_tentes": ",".join(log.get("models", {})),
              "fenetre_utc": log.get("fenetre_utc"), "fenetre_empreinte": log.get("fenetre_empreinte"),
              "total_requetes": log.get("total_requetes"),
              "modeles": {k: {"run": v.get("run"), "requetes": v.get("requests"), "echecs": v.get("failures"),
                              "connexion": v.get("connexion"),
                              "jeton": MT.resume(v.get("diagnostic_jeton", [])) or None}
                          for k, v in log.get("models", {}).items()},
              "erreurs": [e[:300] for e in log.get("errors", [])]}
    hist = [h for h in hist if h.get("debut") != resume["debut"]] + [resume]
    if resume.get("fenetre_empreinte"):
        # dépôt public : on efface aussi les fenêtres en clair des anciens passages (8/12/2026)
        for h in hist:
            h.pop("fenetre_utc", None)
    hist_f.write_text(json.dumps(hist[-30:], indent=1, default=str))


def find_indicator(indicators, exact, keywords, exclude):
    if exact and exact in indicators:
        return exact
    c = [i for i in indicators if all(k in i for k in keywords) and not any(x in i for x in exclude)]
    return sorted(c, key=len)[0] if c else None


def coverage_id(caps, ind, run):
    rows = caps[(caps["indicator"] == ind) & (caps["run"] == run)]
    if rows.empty:
        rows = caps[caps["indicator"] == ind]
        run = rows["run"].max()
        rows = rows[rows["run"] == run]
    intervals = [i for i in rows["interval"].unique().tolist() if i]
    if not intervals:
        return f"{ind}___{run}"
    pref = [i for i in intervals if i in ("PT1H", "PT15M")]
    return f"{ind}___{run}_{(pref or intervals)[0]}"


def value_column(df):
    known = {"latitude", "longitude", "run", "forecast_horizon", "number", "ensemble_number"}
    return [c for c in df.columns if c not in known][0]


def grid_from_df(df):
    piv = df.pivot_table(index="latitude", columns="longitude", values=value_column(df))
    return piv.index.values.astype("float32"), piv.columns.values.astype("float32"), piv.values


def fetch_cube(fc, mlog, tag, cid, box, step_min, max_h, levels, run_dt=None):
    """Renvoie (lats, lons, horizons, array[time, level, lat, lon]) ou None."""
    axis = fc.get_coverage_description(cid)
    hz = [h for h in axis["forecast_horizons"] if h.total_seconds() <= max_h * 3600]
    if FENETRE is not None and run_dt is not None:
        hz = dans_fenetre(run_dt, hz, FENETRE, step_min)
    else:
        hz = [h for h in hz if h.total_seconds() % (step_min * 60) == 0]
    if not hz:
        log.setdefault("notes", []).append(f"{tag} : aucune échéance dans la fenêtre du vol, rien demandé")
        return None
    if levels is None:  # champ de surface
        heights = [int(x) for x in axis["heights"]]
        lev_list = [("h", 2 if 2 in heights else heights[0])] if heights else [(None, None)]
    else:
        avail = [int(p) for p in axis["pressures"]]
        lev_list = [("p", p) for p in levels if p in avail]
    la, lo = fc._check_and_format_coords(*BOXES[box], axis)
    lats = lons = arr = None
    total = len(hz) * len(lev_list)
    t0 = time.time()
    print(f"[{tag}] {total} requêtes ({len(hz)} échéances x {len(lev_list)} niveaux)", flush=True)
    for ti, h in enumerate(hz):
        for li, (kind, val) in enumerate(lev_list):
            for attempt in range(2):
                if log["total_requetes"] >= MAX_REQUETES:
                    raise PlafondAtteint(f"plafond de {MAX_REQUETES} requêtes atteint, arrêt du passage")
                try:
                    mlog["requests"] += 1
                    log["total_requetes"] += 1
                    df = fc._get_data_single_forecast(
                        coverage_id=cid, forecast_horizon=h, ensemble_number=None,
                        pressure=val if kind == "p" else None,
                        height=val if kind == "h" else None, lat=la, lon=lo)
                    gl, go, g = grid_from_df(df)
                    if arr is None:
                        lats, lons = gl, go
                        arr = np.full((len(hz), len(lev_list), len(lats), len(lons)), np.nan, "float32")
                    if g.shape == arr.shape[2:]:
                        arr[ti, li] = g
                    break
                except Exception as e:  # noqa: BLE001
                    if getattr(e, "fatal", False):
                        raise
                    if attempt == 1:
                        mlog["failures"] += 1
                        log["errors"].append(f"{tag} {val} +{h}: {str(e)[:200]}")
                    time.sleep(5)
            time.sleep(PAUSE_S)
        done = (ti + 1) * len(lev_list)
        print(f"[{tag}] {done}/{total} requêtes, {time.time() - t0:.0f} s, échecs cumulés : {mlog['failures']}",
              flush=True)
    if arr is None:
        return None
    return lats, lons, hz, [v for _, v in lev_list], arr


def fetch_model(name, previous):
    import meteole

    cls_name, kwargs, plan = MODELS[name]
    mlog = log["models"].setdefault(name, {"variables": {}, "requests": 0, "failures": 0})
    print(f"=== {name} : début", flush=True)
    jt = mlog.setdefault("diagnostic_jeton", [])
    MT.patch_meteole(APP_ID, jt)          # jeton : grant_type, réessais, code HTTP et réponse notés (7/12)
    fc = GA.with_retry(lambda: getattr(meteole, cls_name)(application_id=APP_ID, **kwargs), tries=2, wait_s=60,
                       note=lambda m: mlog.setdefault("connexion", []).append(m))
    caps = fc.capabilities
    indicators = sorted(caps["indicator"].unique().tolist())
    (OUT / f"capabilities_{name}.json").write_text(json.dumps(indicators, indent=1))
    mlog["n_indicators"] = len(indicators)

    run = caps["run"].max()
    mlog["run"] = run
    prev = previous.get(name, {})
    fen_txt = [FENETRE[0].strftime("%Y-%m-%dT%H:%MZ"), FENETRE[1].strftime("%Y-%m-%dT%H:%MZ")] if FENETRE else None
    empr = os.environ.get("FENETRE_EMPREINTE", "").strip()
    if empr:   # dépôt public : on ne publie que l'empreinte de la fenêtre (8/12/2026)
        deja = prev.get("run") == run and prev.get("fenetre") == empr
        fen_txt = empr
    else:
        deja = prev.get("run") == run and (FENETRE is None or (isinstance(prev.get("fenetre"), list) and
                                                               prev["fenetre"][0] <= fen_txt[0] and
                                                               prev["fenetre"][1] >= fen_txt[1]))
    if deja and not os.environ.get("FORCE"):
        mlog["skipped"] = "run déjà téléchargé pour cette fenêtre : aucune requête de données"
        return prev
    run_dt = dt.datetime.strptime(run, "%Y-%m-%dT%H.%M.%SZ")
    meta = {"model": name, "run": run, "files": [], "variables": {}, "fenetre": fen_txt,
            "fetched_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}

    for kind, (boxes, step_min, max_h, stride) in plan.items():
        wanted = PROFILE_VARS if kind == "profile" else SURFACE_VARS
        chosen = {}
        for key, (exact, kws, excl) in wanted.items():
            if key == "vis_hydro":
                excl = [chosen.get("vis") or "§"]
                ind = next((i for i in sorted(indicators, key=len)
                            if "VISIBILITY" in i and i not in excl), None)
            else:
                ind = find_indicator(indicators, exact, kws, excl)
            mlog["variables"][f"{kind}:{key}"] = ind
            if ind:
                chosen[key] = ind
        if kind == "profile" and not {"t", "rh"} <= set(chosen):
            log["errors"].append(f"{name}: T ou HR isobare introuvable")
            continue
        for box in boxes:
            cube, grid, raw = {}, None, {}
            for key, ind in chosen.items():
                tag = f"{name}/{kind}/{box}/{key}"
                try:
                    res = fetch_cube(fc, mlog, tag, coverage_id(caps, ind, run), box, step_min, max_h,
                                     LEVELS if kind == "profile" else None, run_dt)
                except Exception as e:  # noqa: BLE001
                    if getattr(e, "fatal", False):
                        raise
                    log["errors"].append(f"{tag}: {str(e)[:300]}")
                    continue
                if res is None:
                    continue
                lats, lons, hz, levs, arr = res
                raw[key] = {"lats": lats, "lons": lons, "hz": hz, "levs": levs if kind == "profile" else None,
                            "arr": arr}
                save_log()
            if not raw:
                continue
            # grille de référence : la température, sinon la première variable (correctif du 6/12)
            ref_key = "t" if "t" in raw else ("t2m" if "t2m" in raw else next(iter(raw)))
            ref = raw[ref_key]
            for key, var in raw.items():
                if key == ref_key:
                    arr = var["arr"]
                else:
                    arr, note = GA.align(ref, var)
                    if arr is None:
                        log["errors"].append(f"{name}/{kind}/{box}/{key}: {note}, ignorée")
                        continue
                    if note:
                        log.setdefault("notes", []).append(f"{name}/{kind}/{box}/{key}: {note}")
                cube[key] = arr if kind == "profile" else arr[:, 0]
            grid = (ref["lats"], ref["lons"], ref["hz"], ref["levs"])
            lats, lons, hz, levs = grid
            if "t" in cube and np.nanmean(cube["t"]) > 100:
                cube["t"] -= 273.15
            if "t2m" in cube and np.nanmean(cube["t2m"]) > 100:
                cube["t2m"] -= 273.15
            if "z" in cube and np.nanmax(cube["z"]) > 6000:     # géopotentiel m²/s² -> m (700 hPa < 3 300 m)
                cube["z"] /= 9.80665
            valid = np.array([(run_dt + h).strftime("%Y-%m-%dT%H:%MZ") for h in hz])
            s = stride
            sl = (slice(None),) * (2 if kind == "profile" else 1) + (slice(None, None, s), slice(None, None, s))
            fname = f"{name}_{box}.npz" if kind == "profile" else f"{name}_surface_{box}.npz"
            extra = {"levels": np.array(levs)} if kind == "profile" else {}
            np.savez_compressed(OUT / fname, lat=lats[::s], lon=lons[::s], valid=valid, run=np.array(run),
                                **extra, **{k: v[sl].astype("float16") for k, v in cube.items()})
            meta["files"].append(fname)
            meta["variables"][fname] = sorted(cube)
            if name == "arome" and kind == "profile" and box == "route":
                lo_b, la_b = BOXES["alpes"][1], BOXES["alpes"][0]
                mla = (lats >= la_b[0]) & (lats <= la_b[1])
                mlo = (lons >= lo_b[0]) & (lons <= lo_b[1])
                np.savez_compressed(OUT / "arome_alpes.npz", lat=lats[mla], lon=lons[mlo], valid=valid,
                                    run=np.array(run), levels=np.array(levs),
                                    **{k: v[:, :, mla][:, :, :, mlo].astype("float16") for k, v in cube.items()})
                meta["files"].append("arome_alpes.npz")
            meta.setdefault("valid", {})[fname] = [valid[0], valid[-1]]
    if not meta["files"]:
        raise RuntimeError(f"{name}: aucune donnée récupérée")
    return meta


def main():
    global FENETRE
    OUT.mkdir(parents=True, exist_ok=True)
    if not APP_ID:
        log["errors"].append("Secret METEOFRANCE_APPLICATION_ID absent")
        save_log()
        sys.exit(1)
    try:   # boîte de la route du vol, quelle que soit la destination (9/12/2026)
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
        import aerodromes
        BOXES["route"] = aerodromes.boite(os.environ.get("ROUTE", "").split(","), marge=0.7) or BOXES["route"]
    except Exception:  # noqa: BLE001
        pass
    try:
        FENETRE = fenetre_vol(os.environ.get("VOL_DEPART", ""), float(os.environ.get("VOL_DUREE_H") or 3))
    except ValueError as e:
        log["errors"].append(str(e))
        save_log()
        print(e, flush=True)
        sys.exit(1)
    if os.environ.get("FENETRE_EMPREINTE", "").strip():
        log["fenetre_empreinte"] = os.environ["FENETRE_EMPREINTE"].strip()
        log["fenetre_utc"] = None
    else:
        log["fenetre_utc"] = [FENETRE[0].strftime("%Y-%m-%dT%H:%MZ"), FENETRE[1].strftime("%Y-%m-%dT%H:%MZ")]
    choix = os.environ.get("MODELS", "auto").strip() or "auto"
    noms = modeles_auto(*FENETRE) if choix == "auto" else [m.strip() for m in choix.split(",")]
    sautes = [m.strip() for m in os.environ.get("SAUTER_MODELES", "").split(",") if m.strip()]
    if sautes:   # déjà obtenus par les données ouvertes (fetch_aromeod.py) : pas de requête au portail
        log["modeles_par_donnees_ouvertes"] = [m for m in noms if m in sautes]
        noms = [m for m in noms if m not in sautes]
    log["modeles_demandes"] = noms
    print(f"Fenêtre du vol : {'masquée' if log.get('fenetre_empreinte') else log['fenetre_utc']} ; "
          f"modèles : {noms or 'aucun'}", flush=True)
    if not noms and not log.get("modeles_par_donnees_ouvertes"):
        log["errors"].append("aucun modèle Météo-France ne couvre cette fenêtre (vol passé ou trop lointain)")
    prev_path = OUT / "manifest.json"
    previous = json.loads(prev_path.read_text()) if prev_path.exists() else {}
    manifest = dict(previous)
    ok = False
    for name in noms:
        if name not in MODELS:
            continue
        try:
            manifest[name] = fetch_model(name, previous)
            ok = True
        except Exception as e:  # noqa: BLE001
            log["errors"].append(f"{name}: {e}")
            if getattr(e, "fatal", False):
                log["errors"].append("arrêt immédiat : aucun autre modèle tenté (on ne relance pas sur un refus)")
                save_log()
                break
            log["errors"].append(traceback.format_exc()[-1500:])
        save_log()
    print(f"Requêtes Météo-France pour ce passage : {log['total_requetes']}", flush=True)
    manifest["updated_utc"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    prev_path.write_text(json.dumps(manifest, indent=1, default=str))
    save_log()
    print(json.dumps(log, indent=1, default=str)[:4000])
    sys.exit(0 if ok or (not noms and log.get("modeles_par_donnees_ouvertes")) else 1)


if __name__ == "__main__":
    main()
