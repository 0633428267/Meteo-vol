#!/usr/bin/env python3
"""
Lecture « façon GRAMET » à partir de nos propres profils de modèles (7/12/2026).

Formules reprises de la page « GRAMET interpretation » du wiki autorouter (formules d'Ogimet) :
  - indice de givrage stratiforme : 100 × (−t) × (t + 14) / 49, pour −14 ≤ t ≤ 0 °C, sinon 0
    (maximum 100 à −7 °C) ;
  - indice combiné : (% couverture stratiforme × indice stratiforme + % convective × indice convectif) / 200 ;
    30 à 80 = modéré, au-delà de 80 = fort ;
  - turbulence : E = (5 × cisaillement horizontal + cisaillement vertical² + 42) / 4,
    horizontal en m/s par 100 km, vertical en m/s par km ; 80 à 160 = modérée, au-delà = forte ;
  - orages, indice de soulèvement (LI) : ≥ −0,5 peu probable, ≥ −3,5 possible, ≥ −5,5 probable,
    ≥ −6,5 fort, < −6,5 violent.

Limites, à recopier dans le brief :
  - la formule de l'indice convectif est tronquée dans la page du wiki : on ne calcule que la part stratiforme,
    en supposant toute la couverture stratiforme. Avec ces seules données, l'indice ne dépasse jamais 50
    (100 % de couverture à −7 °C) : « modéré » est le maximum atteignable, jamais une preuve d'absence
    de givrage fort ;
  - la couverture nuageuse par niveau d'Open-Meteo est un diagnostic du fournisseur, pas forcément celle
    qu'utilise autorouter : c'est un « équivalent GRAMET », pas le GRAMET officiel ;
  - comme tout modèle global, GFS ignore les stratus de vallée sous inversion (règle 2 du skill).

Usage :
  python3 gramet.py --repo utilisateur/meteo-vol --model om_gfs --heure 2026-12-08T10:00Z --route LFPN,LFLP,LFLJ
  python3 gramet.py --npz om_gfs.npz --heure 2026-12-08T10:00Z
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import urllib.request

import numpy as np

FT_PAR_M = 3.28084


def indice_stratiforme(t):
    """t en °C ; 0 en dehors de [−14, 0]."""
    t = np.asarray(t, float)
    out = 100.0 * (-t) * (t + 14.0) / 49.0
    return np.where((t >= -14.0) & (t <= 0.0), out, 0.0)


def indice_givrage(cc_strat_pct, t, cc_conv_pct=0.0, indice_conv=0.0):
    return (np.asarray(cc_strat_pct, float) * indice_stratiforme(t)
            + np.asarray(cc_conv_pct, float) * np.asarray(indice_conv, float)) / 200.0


def classe_givrage(ix) -> str:
    if ix is None or (isinstance(ix, float) and math.isnan(ix)):
        return "inconnu"
    if ix > 80:
        return "fort"
    if ix >= 30:
        return "modéré"
    if ix > 0:
        return "sous le seuil modéré"
    return "non signalé par la formule"


def turbulence_E(cis_h_ms_100km, cis_v_ms_km):
    return (5.0 * np.asarray(cis_h_ms_100km, float) + np.asarray(cis_v_ms_km, float) ** 2 + 42.0) / 4.0


def classe_turbulence(e) -> str:
    if e is None or (isinstance(e, float) and math.isnan(e)):
        return "inconnu"
    return "forte" if e > 160 else ("modérée" if e >= 80 else "non signalée")


def classe_orage(li) -> str:
    if li >= -0.5:
        return "orage peu probable"
    if li >= -3.5:
        return "orage possible"
    if li >= -5.5:
        return "orage probable"
    if li >= -6.5:
        return "orage fort"
    return "orage violent"


def couches_negatives(lev, col_t, alt_max_ft=10000):
    """Tranches où T < 0 °C (bornes interpolées, arrondies à 100 ft), du sol à alt_max_ft.
    Renvoie (texte, inversion) : inversion = une couche positive au-dessus d'une couche négative,
    signal de pluie verglaçante s'il pleut (page GRAMET d'autorouter)."""
    ok = ~np.isnan(col_t)
    if not ok.any():
        return "inconnu", False
    z, t = np.asarray(lev, float)[ok], np.asarray(col_t, float)[ok]
    tranches, debut = [], (z[0] if t[0] < 0 else None)
    for k in range(len(t) - 1):
        if (t[k] < 0) != (t[k + 1] < 0):
            zc = z[k] + (z[k + 1] - z[k]) * t[k] / (t[k] - t[k + 1])
            zc = int(round(zc, -2))
            if t[k + 1] < 0:
                debut = zc
            else:
                tranches.append((debut, zc))
                debut = None
    if debut is not None:
        tranches.append((debut, None))
    inversion = any(fin is not None for _, fin in tranches) and any(
        t[k] < 0 <= t[k + 1] for k in range(len(t) - 1))
    if not tranches:
        return f"aucune jusqu'à {alt_max_ft} ft", False
    txt = []
    for a, b in tranches:
        a_txt = "sol" if a == z[0] else f"{int(a)}"
        txt.append(f"{a_txt}–{int(b)} ft" if b is not None else f"au-dessus de {a_txt} ft")
    return ", ".join(txt), inversion


def _gc_km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2
                                + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    return d * 6371.0


def _nb_points_route(route: str | None):
    """Les profils Open-Meteo stockent d'abord les points de la route, puis les terrains isolés."""
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
        import points as P  # noqa: WPS433
        codes = (route or "LFPN,LFLP,LFLJ").split(",")
        wps = [P.AIRFIELDS[c.strip().upper()] for c in codes]
        pts = []
        for a, b in zip(wps[:-1], wps[1:]):
            n = max(2, int(P.gc_nm(a, b) / float(os.environ.get("ROUTE_STEP_NM", 10))) + 1)
            for i in range(n):
                f = i / (n - 1)
                p = (round(a[0] + f * (b[0] - a[0]), 4), round(a[1] + f * (b[1] - a[1]), 4))
                if all(abs(p[0] - q[0]) > 1e-3 or abs(p[1] - q[1]) > 1e-3 for q in pts):
                    pts.append(p)
        return len(pts)
    except Exception:  # noqa: BLE001
        return None


def coupe(d, heure_utc: str, route: str | None = None, alt_max_ft: int = 10000):
    """Une ligne par point de route : 0 °C, indice de givrage max, turbulence max, entre le sol et alt_max_ft."""
    valid = [str(v) for v in d["valid"]]
    cible = heure_utc
    ti = min(range(len(valid)), key=lambda i: abs(np.datetime64(valid[i].rstrip("Z"))
                                                   - np.datetime64(cible.rstrip("Z"))))
    lev = np.asarray(d["levels"], float)
    k_max = int(np.searchsorted(lev, alt_max_ft, side="right"))
    n = _nb_points_route(route) or len(d["lat"])
    lat, lon = np.asarray(d["lat"], float)[:n], np.asarray(d["lon"], float)[:n]
    t = np.asarray(d["t"], float)[ti, :k_max, :n]
    cc = np.asarray(d["cc"], float)[ti, :k_max, :n] if "cc" in d.files else None
    u = np.asarray(d["u"], float)[ti, :k_max, :n]
    v = np.asarray(d["v"], float)[ti, :k_max, :n]
    dist = [0.0]
    for i in range(1, n):
        dist.append(dist[-1] + _gc_km((lat[i - 1], lon[i - 1]), (lat[i], lon[i])))
    rows = []
    for i in range(n):
        col_t = t[:, i]
        couches, inversion = couches_negatives(lev, col_t, alt_max_ft)
        ix = indice_givrage(cc[:, i], col_t) if cc is not None else np.full(len(col_t), np.nan)
        k_ix = int(np.nanargmax(ix)) if not np.all(np.isnan(ix)) else None
        if k_ix is not None and ix[k_ix] <= 0:
            k_ix_alt = None
        else:
            k_ix_alt = None if k_ix is None else int(lev[k_ix])
        # cisaillement vertical (m/s par km) entre niveaux voisins, horizontal (m/s par 100 km) avec le point voisin
        sp = np.hypot(u[:, i], v[:, i])
        dz_km = np.diff(lev) / FT_PAR_M / 1000.0
        cv = np.abs(np.hypot(np.diff(u[:, i]), np.diff(v[:, i]))) / dz_km
        j = i + 1 if i + 1 < n else i - 1
        dkm = max(_gc_km((lat[i], lon[i]), (lat[j], lon[j])), 1.0)
        ch = np.abs(np.hypot(u[:, j] - u[:, i], v[:, j] - v[:, i])) / dkm * 100.0
        e = turbulence_E(ch[:-1], cv)
        rows.append({
            "point": i, "distance_nm": round(dist[i] / 1.852), "lat": float(lat[i]), "lon": float(lon[i]),
            "sous_zero": couches, "couche_chaude_au_dessus": inversion,
            "givrage_max": None if k_ix is None else round(float(ix[k_ix]), 1),
            "givrage_alt_ft": k_ix_alt,
            "givrage_classe": "inconnu" if k_ix is None else classe_givrage(float(ix[k_ix])),
            "turbulence_E_max": None if np.all(np.isnan(e)) else round(float(np.nanmax(e))),
            "vent_max_kt": None if np.all(np.isnan(sp)) else round(float(np.nanmax(sp)) * 1.94384),
        })
    return {"echeance": valid[ti], "run": str(d["run"]), "lignes": rows,
            "limites": ["équivalent GRAMET calculé sur nos profils, pas le GRAMET autorouter",
                        "part stratiforme seule : indice plafonné à 50 (modéré), jamais une preuve d'absence",
                        "modèle global : ne voit pas les stratus de vallée"]}


def _charger(args):
    if args.npz:
        return np.load(args.npz, allow_pickle=False)
    url = f"https://raw.githubusercontent.com/{args.repo}/data/{args.model}.npz"
    path = f"/tmp/{args.model}.npz"
    urllib.request.urlretrieve(url, path)
    return np.load(path, allow_pickle=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo")
    ap.add_argument("--model", default="om_gfs")
    ap.add_argument("--npz")
    ap.add_argument("--heure", required=True, help="heure UTC, ex. 2026-12-08T10:00Z")
    ap.add_argument("--route", default=os.environ.get("ROUTE", "LFPN,LFLP,LFLJ"))
    ap.add_argument("--alt-max", type=int, default=10000)
    a = ap.parse_args()
    r = coupe(_charger(a), a.heure, a.route, a.alt_max)
    print(f"Échéance {r['echeance']} — run {r['run']}")
    print(f"{'NM':>4} {'sous 0 °C':<34} {'inv.':<4} {'givrage':>7} {'à (ft)':>7} {'classe':<22} {'E':>4} {'vent':>5}")
    for x in r["lignes"]:
        print(f"{x['distance_nm']:>4} {x['sous_zero']:<34} {'oui' if x['couche_chaude_au_dessus'] else '':<4} "
              f"{str(x['givrage_max']):>7} {str(x['givrage_alt_ft'] or '—'):>7} {x['givrage_classe']:<22} "
              f"{str(x['turbulence_E_max']):>4} {str(x['vent_max_kt']):>5}")
    for lim in r["limites"]:
        print("Limite :", lim)


if __name__ == "__main__":
    main()
