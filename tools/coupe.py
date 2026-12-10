#!/usr/bin/env python3
"""
Coupe verticale le long d'une route à l'heure de passage, à partir des grilles
AROME / ARPEGE publiées sur la branche `data` du dépôt.

Exemple :
  python tools/coupe.py --repo jcalbou/meteo-vol --depart 2026-12-12T08:30Z \
      --route LFPN,LFLP --gs 130 --alt 7000 --png coupe.png

Le diagnostic givrage est INDICATIF (température + humidité du modèle) :
il ne remplace ni les cartes de givrage officielles ni le GRAMET.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import math
import os
import sys
import urllib.request

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from aerodromes import AvecBase  # noqa: E402

AIRFIELDS = AvecBase({  # lat, lon, altitude ft ; autres codes OACI : base OurAirports
    "LFPN": (48.7519, 2.1061, 538),
    "LFLP": (45.9308, 6.1064, 1521),
    "LFLJ": (45.3967, 6.6347, 6588),
    "LFLB": (45.6381, 5.8803, 779),
    "LSGG": (46.2381, 6.1089, 1411),
    "LFLS": (45.3629, 5.3294, 1302),
    "LFGJ": (47.0390, 5.4272, 645),
    "LFLM": (46.2953, 4.7956, 728),
})

FT = 3.28084


def z_to_m(z):
    """Géopotentiel (m²/s²) -> altitude (m). Les niveaux 1000-700 hPa sont sous ~3 300 m : une valeur
    au-delà de 6 000 ne peut être qu'un géopotentiel non converti (cas des fichiers du 6/12/2026, où
    l'ancien seuil sur la moyenne avait laissé passer z en m²/s² par haute pression)."""
    z = np.asarray(z, dtype="float64")
    return z / 9.80665 if np.nanmax(z) > 6000 else z


def load(src: str, name: str) -> dict:
    import os
    if src.startswith("http") or not os.path.isdir(src):
        url = src if src.startswith("http") else f"https://raw.githubusercontent.com/{src}/data/{name}"
        data = urllib.request.urlopen(url, timeout=60).read()
        z = np.load(io.BytesIO(data), allow_pickle=False)
    else:
        z = np.load(f"{src}/{name}", allow_pickle=False)
    return {k: z[k] for k in z.files}


def gc_dist_nm(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2
                                + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    return d * 3440.065


def route_points(wps, step_nm=5.0):
    pts, dist = [], []
    total = 0.0
    for a, b in zip(wps[:-1], wps[1:]):
        d = gc_dist_nm(a, b)
        n = max(2, int(d / step_nm) + 1)
        for i in range(n if b is wps[-1] else n - 1):
            f = i / (n - 1)
            pts.append((a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])))
            dist.append(total + f * d)
        total += d
    return np.array(pts), np.array(dist), total


def bilinear(field2d, lats, lons, la, lo):
    i = np.clip(np.searchsorted(lats, la) - 1, 0, len(lats) - 2)
    j = np.clip(np.searchsorted(lons, lo) - 1, 0, len(lons) - 2)
    fy = (la - lats[i]) / (lats[i + 1] - lats[i])
    fx = (lo - lons[j]) / (lons[j + 1] - lons[j])
    f = field2d
    return ((1 - fy) * (1 - fx) * f[i, j] + (1 - fy) * fx * f[i, j + 1]
            + fy * (1 - fx) * f[i + 1, j] + fy * fx * f[i + 1, j + 1])


def std_alt_m(p_hpa):
    return 44330.77 * (1 - (np.asarray(p_hpa, float) / 1013.25) ** 0.190263)


# 10/12/2026 (revue) : « bas / moyen / HAUT », jamais « faible / modéré / fort », pour ne pas confondre
# cet indice heuristique avec les intensités officielles de givrage ni avec un taux d'accrétion.
ICE = {-1: "inconnu", 0: "non propice", 1: "propice bas", 2: "propice moyen", 3: "propice HAUT"}
ICE_NOTE = ("Environnement propice au givrage INFÉRÉ du modèle (T, humidité, eau liquide nuageuse si fournie) : "
            "ce n'est ni une prévision spécialisée de givrage ni une observation. « inconnu » = données absentes, "
            "jamais « pas de givrage ».")


def icing_class(t, rh, clw=None):
    """-1 inconnu (données absentes), 0 non propice, 1 bas, 2 moyen, 3 haut (inféré, non calibré : ni une
    intensité de givrage ni un taux d'accrétion).
    clw = eau liquide nuageuse (kg/kg) si le modèle la fournit : elle prime sur l'humidité.
    Formule publiée : avec clw, 0 à -20 °C : >= 0,01 g/kg bas, >= 0,05 moyen, >= 0,2 et T > -12 °C haut ;
    sans clw : HR >= 80 % bas, >= 90 % moyen (bas sous -12 °C), >= 95 % entre -2 et -12 °C haut."""
    c = _icing_core(t, rh, clw)
    missing = np.isnan(t) | np.isnan(rh)
    c[missing] = -1
    return c


def _icing_core(t, rh, clw=None):
    c = np.zeros_like(t, dtype=int)
    if clw is not None and not np.all(np.isnan(clw)):
        g = np.nan_to_num(clw) * 1000  # g/kg
        neg = (t <= 0) & (t >= -20)
        c[neg & (g >= 0.01)] = 1
        c[neg & (g >= 0.05)] = 2
        c[neg & (g >= 0.2) & (t > -12)] = 3
        c[neg & (g < 0.01) & (rh >= 95)] = np.maximum(c[neg & (g < 0.01) & (rh >= 95)], 1)
        return c
    neg = (t <= 0) & (t >= -20)
    c[neg & (rh >= 80)] = 1
    c[neg & (rh >= 90) & (t <= -12)] = 1
    c[neg & (rh >= 90) & (t > -12)] = 2
    c[neg & (rh >= 95) & (t > -12) & (t <= -2)] = 3
    c[(t > -2) & (t <= 0) & (rh >= 95)] = 2
    return c


def bracket(valid, e):
    """Échéances du modèle qui encadrent l'heure de passage (interpolation affichée comme telle)."""
    if not valid or e < valid[0] or e > valid[-1]:
        return None
    for a, b in zip(valid[:-1], valid[1:]):
        if a <= e <= b:
            return (a, b) if e not in (a, b) else (e, e)
    return (valid[-1], valid[-1])


def nearest_point(d, la, lo, max_nm=8.0):
    dl = np.radians(d["lat"].astype(float) - la)
    dn = np.radians(d["lon"].astype(float) - lo) * math.cos(math.radians(la))
    dist = np.hypot(dl, dn) * 3440.065
    k = int(np.argmin(dist))
    return k if dist[k] <= max_nm else None


def section_points(d, wps, depart, tas_kt):
    """Fichiers « points_alt » (Open-Meteo, ICON-CH1) : niveaux = altitudes en ft."""
    valid = [dt.datetime.strptime(str(v), "%Y-%m-%dT%H:%MZ") for v in d["valid"]]
    tsec = np.array([(v - valid[0]).total_seconds() for v in valid])
    levels = d["levels"].astype(int)
    pts, dist, total = route_points(wps)
    eta = [depart + dt.timedelta(hours=x / tas_kt) for x in dist]
    out = {"dist_nm": dist, "eta": eta, "levels": levels, "total_nm": total, "pts": pts,
           "tvalid": [bracket(valid, e) for e in eta]}
    near = [nearest_point(d, la, lo) for la, lo in pts]
    for key in ("t", "rh", "u", "v", "clw", "cc"):
        if key not in d:
            continue
        arr = d[key].astype("float32")
        res = np.full((len(levels), len(pts)), np.nan)
        for k, (j, e) in enumerate(zip(near, eta)):
            s = (e - valid[0]).total_seconds()
            if j is None or s < tsec[0] or s > tsec[-1]:
                continue
            ti = min(np.searchsorted(tsec, s), len(tsec) - 1)
            t0 = max(ti - 1, 0)
            w = 0 if ti == t0 else (s - tsec[t0]) / (tsec[ti] - tsec[t0])
            res[:, k] = (1 - w) * arr[t0, :, j] + w * arr[ti, :, j]
        out[key] = res
    out["alt_ft"] = np.repeat(levels[:, None].astype(float), len(pts), 1)
    if "t" in out and "rh" in out:
        out["ice"] = icing_class(out["t"], out["rh"], out.get("clw"))
    return out


def section(d, wps, depart, tas_kt):
    if str(d.get("kind", "")) == "points_alt":
        return section_points(d, wps, depart, tas_kt)
    lats = d["lat"].astype(float)
    lons = d["lon"].astype(float)
    if lats[0] > lats[-1]:
        lats = lats[::-1]
        flip = True
    else:
        flip = False
    valid = [dt.datetime.strptime(str(v), "%Y-%m-%dT%H:%MZ") for v in d["valid"]]
    tsec = np.array([(v - valid[0]).total_seconds() for v in valid])
    levels = d["levels"].astype(int)

    pts, dist, total = route_points(wps)
    eta = [depart + dt.timedelta(hours=x / tas_kt) for x in dist]
    out = {"dist_nm": dist, "eta": eta, "levels": levels, "total_nm": total, "pts": pts,
           "tvalid": [bracket(valid, e) for e in eta]}
    for key in ("t", "rh", "u", "v", "z", "clw"):
        if key not in d:
            continue
        arr = d[key].astype("float32")
        if flip:
            arr = arr[:, :, ::-1, :]
        res = np.full((len(levels), len(pts)), np.nan)
        for k, ((la, lo), e) in enumerate(zip(pts, eta)):
            s = (e - valid[0]).total_seconds()
            if s < tsec[0] or s > tsec[-1]:
                continue
            ti = min(np.searchsorted(tsec, s), len(tsec) - 1)
            t0 = max(ti - 1, 0)
            w = 0 if ti == t0 else (s - tsec[t0]) / (tsec[ti] - tsec[t0])
            for li in range(len(levels)):
                a = bilinear(arr[t0, li], lats, lons, la, lo)
                b = bilinear(arr[ti, li], lats, lons, la, lo)
                res[li, k] = (1 - w) * a + w * b
        out[key] = res
    if "z" in out:
        out["z"] = z_to_m(out["z"])
    out["alt_ft"] = (out["z"] if "z" in out else
                     np.repeat(std_alt_m(levels)[:, None], len(pts), 1)) * FT
    if "t" in out and "rh" in out:
        out["ice"] = icing_class(out["t"], out["rh"], out.get("clw"))
    return out


def freezing_level_ft(s):
    t, alt = s["t"], s["alt_ft"]
    res = []
    for k in range(t.shape[1]):
        col, a = t[:, k], alt[:, k]
        fl = np.nan
        for i in range(len(col) - 1):  # niveaux du bas (1000) vers le haut (700)
            if col[i] > 0 >= col[i + 1]:
                fl = a[i] + (a[i + 1] - a[i]) * col[i] / (col[i] - col[i + 1])
                break
        if np.isnan(fl) and np.all(col <= 0):
            fl = 0.0  # tout est négatif : isotherme 0 au sol ou dessous
        res.append(fl)
    return np.array(res)


def worst_label(ice):
    known = ice[ice >= 0]
    if known.size == 0:
        return "inconnu"
    lab = ICE[int(known.max())]
    holes = ice.ndim == 2 and bool((ice < 0).all(axis=0).any())  # points de route sans aucune donnée
    return lab + (" (+trous)" if holes else "")


def summary(s, wps_names, model, run):
    lines = [f"Modèle {model.upper()} run {run} – route {'-'.join(wps_names)} "
             f"({s['total_nm']:.0f} NM)"]
    fl = freezing_level_ft(s)
    for frac, lab in ((0, "départ"), (0.5, "mi-route"), (1, "arrivée")):
        k = min(int(frac * (len(fl) - 1)), len(fl) - 1)
        e = s["eta"][k].strftime("%d/%m %H:%MZ")
        col = []
        for li, p in enumerate(s["levels"]):
            if np.isnan(s["t"][li, k]):
                continue
            w = ""
            if "u" in s and "v" in s:
                u, v = s["u"][li, k], s["v"][li, k]
                ff = math.hypot(u, v) * 1.94384
                dd = (math.degrees(math.atan2(-u, -v)) + 360) % 360
                w = f" {dd:03.0f}/{ff:02.0f}kt"
            lw = f" LW{s['clw'][li, k] * 1000:4.2f}g/kg" if "clw" in s else ""
            col.append(f"{s['alt_ft'][li, k]:5.0f}ft {s['t'][li, k]:+5.1f}°C HR{s['rh'][li, k]:3.0f}%"
                       f"{w}{lw} propice:{ICE[int(s['ice'][li, k])]}")
        iso = "n/d" if np.isnan(fl[k]) else f"{fl[k]:.0f} ft"
        lines.append(f"\n{lab} ({e}) iso 0°C ≈ {iso}")
        lines += ["  " + c for c in col]
    lines.append(f"\nEnvironnement propice au givrage, maximum sur la route : {worst_label(s['ice'])}")
    lines.append(ICE_NOTE)
    return "\n".join(lines)


def at_altitude(s, key, k, alt_ft):
    if key not in s:
        return np.nan
    z, v = s["alt_ft"][:, k], s[key][:, k]
    ok = ~(np.isnan(z) | np.isnan(v))
    if ok.sum() < 2:
        return np.nan
    o = np.argsort(z[ok])
    return float(np.interp(alt_ft, z[ok][o], v[ok][o], left=np.nan, right=np.nan))


def segments(s, wps, names, alt_ft, step_nm=20.0, tz="Europe/Paris"):
    """Tableau segment par segment à l'altitude de croisière confirmée."""
    import zoneinfo
    zone = zoneinfo.ZoneInfo(tz)
    dist = s["dist_nm"]
    idx, nxt = [], 0.0
    for k, x in enumerate(dist):
        if x >= nxt - 1e-6:
            idx.append(k)
            nxt = x + step_nm
    if idx[-1] != len(dist) - 1:
        idx.append(len(dist) - 1)
    rows = []
    for k in idx:
        la, lo = s["pts"][k]
        name = next((n for w, n in zip(wps, names) if gc_dist_nm((la, lo), w) < 3), f"{la:.2f}N {lo:.2f}E")
        t, rh = at_altitude(s, "t", k, alt_ft), at_altitude(s, "rh", k, alt_ft)
        clw = at_altitude(s, "clw", k, alt_ft) if "clw" in s else None
        u, v = at_altitude(s, "u", k, alt_ft), at_altitude(s, "v", k, alt_ft)
        wind = "n/d"
        if not (np.isnan(u) or np.isnan(v)):
            wind = f"{(math.degrees(math.atan2(-u, -v)) + 360) % 360:03.0f}°/{math.hypot(u, v) * 1.94384:.0f} kt"
        ice = icing_class(np.array([t]), np.array([rh]), None if clw is None else np.array([clw]))[0]
        tv = s["tvalid"][k]
        if tv is None:
            ech = "hors période du modèle"
        elif tv[0] == tv[1]:
            ech = f"{tv[0]:%d/%m %H:%MZ} (échéance native)"
        else:
            ech = f"{tv[0]:%H:%M}Z-{tv[1]:%H:%M}Z (interpolé)"
        e = s["eta"][k]
        rows.append({"point": name, "nm": round(float(dist[k])), "eta_utc": f"{e:%H:%M}Z",
                     "eta_loc": e.replace(tzinfo=dt.timezone.utc).astimezone(zone).strftime("%H:%M"),
                     "t": None if np.isnan(t) else round(t, 1), "rh": None if np.isnan(rh) else round(rh),
                     "clw": None if clw is None or np.isnan(clw) else round(clw * 1000, 2),
                     "vent": wind, "propice": ICE[int(ice)], "echeances": ech})
    return rows


def plot(s, wps, names, model, run, png, alt_ft=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    X = np.repeat(s["dist_nm"][None, :], len(s["levels"]), 0)
    Y = s["alt_ft"]
    fig, ax = plt.subplots(figsize=(12, 5.5))
    rh = np.ma.masked_invalid(s["rh"])
    cf = ax.contourf(X, Y, rh, levels=[0, 70, 80, 90, 95, 101],
                     colors=["#ffffff", "#e8eef5", "#c9d7e8", "#9fb7d6", "#6f8fbf"])
    fig.colorbar(cf, ax=ax, label="Humidité relative (%)", pad=0.01)
    ice = np.ma.masked_less(s["ice"], 2)
    ax.contourf(X, Y, ice, levels=[1.5, 2.5, 3.5], colors=["#f2a65a", "#d1495b"], alpha=0.55)
    cs = ax.contour(X, Y, np.ma.masked_invalid(s["t"]), levels=range(-30, 31, 2),
                    colors="#555", linewidths=0.6)
    ax.clabel(cs, fmt="%d°", fontsize=7)
    ax.contour(X, Y, np.ma.masked_invalid(s["t"]), levels=[0], colors="#1f5fbf", linewidths=2)
    if "u" in s and "v" in s:
        stp = max(1, len(s["dist_nm"]) // 20)
        ax.barbs(X[:, ::stp], Y[:, ::stp], s["u"][:, ::stp] * 1.94384, s["v"][:, ::stp] * 1.94384,
                 length=5, linewidth=0.6)
    cum = 0.0
    for i, (w, n) in enumerate(zip(wps, names)):
        if i:
            cum += gc_dist_nm(wps[i - 1], w)
        ax.plot([cum], [w[2]], "k^", ms=8)
        ax.annotate(n, (cum, w[2]), xytext=(0, -14), textcoords="offset points", ha="center", fontsize=8)
    for k in range(0, len(s["eta"]), max(1, len(s["eta"]) // 8)):
        ax.annotate(s["eta"][k].strftime("%H:%MZ"), (s["dist_nm"][k], 10300), ha="center", fontsize=7,
                    color="#444")
    nodata = np.isnan(s["t"]).astype(float)
    if nodata.any():
        ax.contourf(X, Y, nodata, levels=[0.5, 1.5], colors=["#bbbbbb"], alpha=0.5)
    if alt_ft:
        ax.axhline(alt_ft, color="#222", ls="--", lw=1.2)
        ax.annotate(f"croisière {alt_ft:.0f} ft", (s["dist_nm"][0], alt_ft), xytext=(4, 4),
                    textcoords="offset points", fontsize=8)
    ax.set_ylim(0, 10500)
    ax.set_xlabel("Distance (NM)")
    ax.set_ylabel("Altitude (ft AMSL)")
    ax.set_title(f"{model.upper()} run {run} – {'-'.join(names)} – environnement propice au givrage INFÉRÉ : "
                 f"orange propice moyen, rouge propice haut – bleu épais : 0 °C – gris : sans données", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(png, dpi=130)
    plt.close(fig)


def model_file(model, wps):
    if model == "arome" and all(45.2 <= w[0] <= 46.4 and 5.7 <= w[1] <= 7.1 for w in wps):
        return "arome_alpes.npz"
    if model in ("arome", "arpege"):
        return f"{model}_route.npz"
    return f"{model}.npz"  # icon_ch1, om_icon_d2, om_icon_eu, om_ecmwf, om_gfs


MODELS_ALL = ["arome", "icon_ch1", "om_icon_d2", "om_icon_eu", "om_ecmwf", "om_gfs", "arpege"]
MODEL_LABEL = {"arome": "AROME", "icon_ch1": "ICON-CH1", "om_icon_d2": "ICON-D2", "om_icon_eu": "ICON-EU",
               "om_ecmwf": "ECMWF", "om_gfs": "GFS", "arpege": "ARPEGE"}


def compare_rows(repo, wps, names, depart, gs, alt_ft=None, models=MODELS_ALL):
    """Une ligne par modèle : iso 0 °C, environnement propice au givrage, couches humides sous 0 °C."""
    rows = []
    for m in models:
        r = {"modele": MODEL_LABEL.get(m, m), "cle": m, "run": None}
        try:
            d = load(repo, model_file(m, wps))
            s = section(d, wps, depart, gs)
            r["run"] = str(d["run"])[:22]
        except Exception as e:  # noqa: BLE001
            r["statut"] = f"indisponible ({str(e)[:50]})"
            rows.append(r)
            continue
        if "t" not in s or "rh" not in s:
            r["statut"] = "données incomplètes (T ou HR absente du fichier)"
            rows.append(r)
            continue
        if np.all(np.isnan(s["t"])):
            r["statut"] = "heure du vol hors de la période couverte"
            rows.append(r)
            continue
        fl = freezing_level_ft(s)
        pick = [fl[min(int(f * (len(fl) - 1)), len(fl) - 1)] for f in (0, .5, 1)]
        r["iso0"] = "/".join("n/d" if np.isnan(x) else f"{x:.0f}" for x in pick)
        wet = (s["rh"] >= 90) & (s["t"] <= 0) & (s["t"] >= -20)
        alts = s["alt_ft"][wet]
        r["couches"] = f"{np.nanmin(alts):.0f}-{np.nanmax(alts):.0f} ft" if alts.size else "aucune"
        r["propice_max"] = worst_label(s["ice"])
        if alt_ft:
            labs = []
            for k in range(len(s["dist_nm"])):
                t, rh = at_altitude(s, "t", k, alt_ft), at_altitude(s, "rh", k, alt_ft)
                clw = at_altitude(s, "clw", k, alt_ft) if "clw" in s else None
                labs.append(icing_class(np.array([t]), np.array([rh]),
                                        None if clw is None else np.array([clw]))[0])
            r["propice_croisiere"] = worst_label(np.array(labs))
        r["statut"] = "ok"
        rows.append(r)
    return rows


def altitude_rows(s, altitudes):
    """Comparaison des altitudes demandées : T mini/maxi, HR maxi, environnement propice maximum."""
    out = []
    for a in altitudes:
        ts, rhs, labs = [], [], []
        for k in range(len(s["dist_nm"])):
            t, rh = at_altitude(s, "t", k, a), at_altitude(s, "rh", k, a)
            clw = at_altitude(s, "clw", k, a) if "clw" in s else None
            ts.append(t)
            rhs.append(rh)
            labs.append(icing_class(np.array([t]), np.array([rh]), None if clw is None else np.array([clw]))[0])
        ts, rhs = np.array(ts), np.array(rhs)
        out.append({"altitude": int(a),
                    "t": "n/d" if np.all(np.isnan(ts)) else f"{np.nanmin(ts):+.0f} à {np.nanmax(ts):+.0f} °C",
                    "rh_max": "n/d" if np.all(np.isnan(rhs)) else f"{np.nanmax(rhs):.0f} %",
                    "propice_max": worst_label(np.array(labs))})
    return out


def compare(repo, wps, names, depart, gs, alt_ft=None):
    lines = [f"Comparaison des modèles – {'-'.join(names)} – départ {depart:%d/%m %H:%MZ}",
             "modèle      run                    iso0 dép/mi/arr (ft)   propice max   " +
             ("à la croisière  " if alt_ft else "") + "couches HR≥90 % entre 0 et -20 °C"]
    for r in compare_rows(repo, wps, names, depart, gs, alt_ft):
        if r["statut"] != "ok":
            lines.append(f"{r['modele']:11s} {r['statut']}")
            continue
        cr = f"{r.get('propice_croisiere', ''):15s} " if alt_ft else ""
        lines.append(f"{r['modele']:11s} {r['run']:22s} {r['iso0']:22s} {r['propice_max']:13s} {cr}{r['couches']}")
    lines.append("Accord entre modèles = confiance ; désaccord = incertitude à signaler (et -10 % de faisabilité).")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="utilisateur/depot ou dossier local")
    ap.add_argument("--model", default="arome",
                    help="arome, arpege, icon_ch1, om_icon_d2, om_icon_eu, om_ecmwf, om_gfs")
    ap.add_argument("--compare", action="store_true", help="tableau comparatif de tous les modèles")
    ap.add_argument("--depart", required=True, help="2026-12-12T08:30Z")
    ap.add_argument("--route", default="LFPN,LFLP", help="OACI ou lat:lon:alt_ft séparés par virgules")
    ap.add_argument("--gs", "--tas", dest="gs", type=float, default=130,
                    help="vitesse sol de planification en kt (130 par défaut)")
    ap.add_argument("--alt", type=float, help="altitude de croisière confirmée (ft AMSL) : tableau segment par segment")
    ap.add_argument("--png", default="coupe.png")
    a = ap.parse_args()

    wps, names = [], []
    for w in a.route.split(","):
        if w.upper() in AIRFIELDS:
            wps.append(AIRFIELDS[w.upper()])
            names.append(w.upper())
        else:
            parts = [float(x) for x in w.split(":")]
            wps.append((parts[0], parts[1], parts[2] if len(parts) > 2 else 0.0))
            names.append(w)
    depart = dt.datetime.strptime(a.depart, "%Y-%m-%dT%H:%MZ")
    if a.compare:
        print(compare(a.repo, wps, names, depart, a.gs, a.alt))
        return
    d = load(a.repo, model_file(a.model, wps))
    s = section(d, wps, depart, a.gs)
    run = str(d["run"])
    print(summary(s, names, a.model, run))
    if a.alt:
        print(f"\nSegments à {a.alt:.0f} ft, GS {a.gs:.0f} kt :")
        for r in segments(s, wps, names, a.alt):
            print("  " + " | ".join(f"{v}" for v in r.values()))
    plot(s, wps, names, a.model, run, a.png, a.alt)
    print(f"\nImage : {a.png}")


if __name__ == "__main__":
    main()
