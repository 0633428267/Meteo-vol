"""
Alignement des variables d'un même modèle sur une grille commune (correctif du 6/12/2026).

Premier passage réel : Météo-France ne fournit pas toutes les variables aux mêmes échéances (ni
toujours exactement la même grille). L'ancien code ignorait toute variable dont la grille différait
de la première : ARPEGE n'avait plus que la température, AROME perdait T et HR à 2 m.

Règle : la grille de référence est celle de la température (ou de la première variable). Chaque autre
variable y est recalée par valeur d'échéance, de niveau et de coordonnées (arrondies au 1/1000 de
degré) ; ce qui manque devient NaN, jamais une valeur inventée. Une variable sans aucun recouvrement
est écartée, avec la raison.
"""
from __future__ import annotations

import numpy as np


def _index(ref, vals, nd=None):
    """Pour chaque valeur de ref, l'indice dans vals (ou -1)."""
    key = (lambda x: round(float(x), nd)) if nd is not None else (lambda x: x)
    pos = {key(v): i for i, v in enumerate(vals)}
    return np.array([pos.get(key(v), -1) for v in ref], dtype=int)


def align(ref, var):
    """ref, var : dict(lats, lons, hz, levs, arr) avec arr[t, niveau, lat, lon].
    Renvoie (arr recalé sur ref, note) ou (None, raison)."""
    it = _index(ref["hz"], var["hz"])
    il = _index(ref["levs"], var["levs"]) if ref["levs"] is not None else np.zeros(1, int)
    iy = _index(ref["lats"], var["lats"], 3)
    ix = _index(ref["lons"], var["lons"], 3)
    if (it < 0).all() or (iy < 0).all() or (ix < 0).all() or (il < 0).all():
        return None, "aucun recouvrement (échéances, niveaux ou grille) avec la variable de référence"
    out = np.full((len(it), len(il), len(iy), len(ix)), np.nan, dtype="float32")
    sel = np.ix_(np.where(it >= 0)[0], np.where(il >= 0)[0], np.where(iy >= 0)[0], np.where(ix >= 0)[0])
    src = np.ix_(it[it >= 0], il[il >= 0], iy[iy >= 0], ix[ix >= 0])
    out[sel] = var["arr"][src]
    manq = []
    if (it < 0).any():
        manq.append(f"{int((it < 0).sum())} échéance(s)")
    if (il < 0).any():
        manq.append(f"{int((il < 0).sum())} niveau(x)")
    if (iy < 0).any() or (ix < 0).any():
        manq.append("bords de grille")
    return out, ("recalée ; manquant en NaN : " + ", ".join(manq)) if manq else None


def with_retry(fn, tries=3, wait_s=30.0, sleep=None, note=None):
    """Appel réessayé (correctif du 7/12 : jeton Météo-France refusé à 6h59Z, réponse non JSON).
    Chaque échec est noté avec son type et son message, pour le diagnostic dans le journal."""
    import time as _t
    sleep = sleep or _t.sleep
    last = None
    for k in range(1, tries + 1):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 – on journalise tout, puis on relance la dernière erreur
            last = e
            if getattr(e, "fatal", False):      # pare-feu Météo-France : on ne réessaie jamais
                if note is not None:
                    note(f"essai {k}/{tries} : {type(e).__name__} : {str(e)[:200]} (arrêt, pas de nouvel essai)")
                raise
            if note is not None:
                note(f"essai {k}/{tries} : {type(e).__name__} : {str(e)[:200]}")
            if k < tries:
                sleep(wait_s * k)
    raise last
