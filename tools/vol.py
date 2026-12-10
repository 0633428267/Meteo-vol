"""
Temps de vol corrigé du vent (7/12/2026).

Vitesse propre (TAS) donnée par le pilote (130 kt par défaut) ; le vent à l'altitude de croisière est lu
dans un modèle du dépôt, le long de la route, à l'heure de passage. Pour chaque pas de 5 NM :
    composante de face  H = W·cos(direction du vent − route)
    vent traversier     X = W·sin(direction du vent − route)
    vitesse sol         GS = √(TAS² − X²) − H
Limites, dites dans le brief : montée et descente non modélisées (pas de manuel de vol ni de masse),
vent du modèle et non observé, vitesse propre supposée constante.
"""
from __future__ import annotations

import datetime as dt
import math

import numpy as np

import coupe as C


def _wind_at(s, k, alt_ft):
    u, v = C.at_altitude(s, "u", k, alt_ft), C.at_altitude(s, "v", k, alt_ft)
    if np.isnan(u) or np.isnan(v):
        return None
    return (math.degrees(math.atan2(-u, -v)) + 360) % 360, math.hypot(u, v) * 1.94384  # d'où il vient, kt


def _track(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def gs_from_wind(tas, track, wdir, wspd):
    rel = math.radians(wdir - track)
    head, cross = wspd * math.cos(rel), wspd * math.sin(rel)
    return math.sqrt(max(tas ** 2 - cross ** 2, 1.0)) - head, head, cross


def leg(repo, wp_a, wp_b, depart, tas, alt_ft, models):
    """Un tronçon : premier modèle qui fournit le vent à l'altitude sur tout le tronçon."""
    for m in models:
        try:
            d = C.load(repo, C.model_file(m, [wp_a, wp_b]))
        except Exception:  # noqa: BLE001 – fichier absent : modèle suivant
            continue
        s = C.section(d, [wp_a, wp_b], depart.replace(tzinfo=None), tas)  # coupe travaille en UTC naïf
        winds = [_wind_at(s, k, alt_ft) for k in range(len(s["pts"]))]
        if any(w is None for w in winds):
            continue
        t, heads, gss = 0.0, [], []
        for k in range(1, len(s["pts"])):
            a, b = s["pts"][k - 1], s["pts"][k]
            dnm = float(s["dist_nm"][k] - s["dist_nm"][k - 1])
            wd = winds[k - 1]
            gs, head, _ = gs_from_wind(tas, _track(a, b), wd[0], wd[1])
            t += dnm / gs
            heads.append(head)
            gss.append(gs)
        # vent moyen (vectoriel) pour l'affichage
        uu = np.mean([-w[1] * math.sin(math.radians(w[0])) for w in winds])
        vv = np.mean([-w[1] * math.cos(math.radians(w[0])) for w in winds])
        wmoy = ((math.degrees(math.atan2(-uu, -vv)) + 360) % 360, math.hypot(uu, vv))
        run = str(d["run"]) if "run" in d else "?"
        return {"modele": C.MODEL_LABEL.get(m, m), "run": run, "duree_h": t, "dist_nm": float(s["total_nm"]),
                "gs_moy": float(s["total_nm"]) / t, "face_moy": float(np.mean(heads)), "vent_moy": wmoy}
    return None


def temps_de_vol(repo, points, takeoff_utc, tas=130.0, alt_ft=10000, models_by_leg=None, tz="Europe/Paris"):
    """points : [(code, lat, lon)] ; renvoie une ligne par point avec heure sans vent et heure corrigée."""
    import zoneinfo
    zone = zoneinfo.ZoneInfo(tz)
    def loc(t):  # heure locale sur 12 h avec AM / PM
        lt = t.astimezone(zone)
        nom = tz.split("/")[-1].replace("_", " ")                # 10/12/2026 : toute heure dit son fuseau
        return f"{lt.hour % 12 or 12}:{lt:%M} {'AM' if lt.hour < 12 else 'PM'} {nom}"
    rows = [{"point": points[0][0], "sans_vent": loc(takeoff_utc), "corrige": loc(takeoff_utc),
             "ecart_min": 0, "detail": "décollage"}]
    t_nowind, t_wind = takeoff_utc, takeoff_utc
    for i in range(1, len(points)):
        a, b = points[i - 1][1:], points[i][1:]
        models = (models_by_leg or {}).get(i - 1) or ["om_icon_d2", "icon_ch1", "arome", "om_ecmwf"]
        r = leg(repo, a, b, t_wind, tas, alt_ft, models)
        dist = C.gc_dist_nm(a, b)
        t_nowind = t_nowind + dt.timedelta(hours=dist / tas)
        if r is None:
            t_wind = t_wind + dt.timedelta(hours=dist / tas)
            detail = "vent non disponible : 130 kt sans vent"
        else:
            t_wind = t_wind + dt.timedelta(hours=r["duree_h"])
            sens = "de face" if r["face_moy"] > 0 else "arrière"
            detail = (f"vent moyen {r['vent_moy'][0]:03.0f}°/{r['vent_moy'][1]:.0f} kt à {alt_ft} ft, "
                      f"{abs(r['face_moy']):.0f} kt {sens} en moyenne, vitesse sol {r['gs_moy']:.0f} kt "
                      f"({r['modele']} run {r['run']})")
        rows.append({"point": points[i][0], "sans_vent": loc(t_nowind), "corrige": loc(t_wind),
                     "ecart_min": round((t_wind - t_nowind).total_seconds() / 60), "detail": detail,
                     "eta_utc": t_wind.strftime("%H:%MZ")})
    return rows
