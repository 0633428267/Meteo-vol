"""Correctif du premier passage réel (6/12/2026) : variables à échéances différentes recalées, pas jetées."""
import datetime as dt

import numpy as np

import grid_align as GA

H = [dt.timedelta(hours=h) for h in range(0, 48, 6)]


def var(hz, levs, lats, lons, val):
    return {"hz": hz, "levs": levs, "lats": np.array(lats), "lons": np.array(lons),
            "arr": np.full((len(hz), len(levs) if levs else 1, len(lats), len(lons)), val, "float32")}


def test_echeances_manquantes_deviennent_nan():
    ref = var(H, [850, 700], [45.0, 45.1], [6.0, 6.1], 1.0)
    rh = var(H[1:], [850, 700], [45.0, 45.1], [6.0, 6.1], 90.0)      # pas d'échéance +0 h (cas ARPEGE)
    out, note = GA.align(ref, rh)
    assert out.shape == ref["arr"].shape and np.isnan(out[0]).all() and (out[1:] == 90).all()
    assert "1 échéance" in note


def test_grille_decalee_recalee_par_coordonnees():
    ref = var(H[:2], None, [45.0, 45.025, 45.05], [6.0, 6.025], 1.0)
    t2m = var(H[:2], None, [45.025, 45.05, 45.075], [6.0, 6.025], 2.0)  # une ligne de décalage
    out, note = GA.align(ref, t2m)
    assert np.isnan(out[:, :, 0]).all() and (out[:, :, 1:] == 2).all() and "bords" in note


def test_aucun_recouvrement_ecarte_avec_raison():
    ref = var(H[:2], [850], [45.0], [6.0], 1.0)
    autre = var(H[:2], [850], [48.0], [2.0], 1.0)
    out, note = GA.align(ref, autre)
    assert out is None and "aucun recouvrement" in note


def test_identique_sans_note():
    ref = var(H, [850], [45.0], [6.0], 1.0)
    out, note = GA.align(ref, var(H, [850], [45.0], [6.0], 3.0))
    assert note is None and (out == 3).all()


def test_geopotentiel_converti_meme_par_haute_pression():
    """Bug du 6/12 : z en m²/s² (moyenne 15 500 < ancien seuil 20 000) lu comme des mètres."""
    import coupe
    z = np.array([2925.0, 7000.0, 15898.0, 31234.0])            # 1000, 950, 850, 700 hPa, QNH 1039
    m = coupe.z_to_m(z)
    assert abs(m[0] - 298) < 1 and abs(m[-1] - 3185) < 1
    assert (coupe.z_to_m(np.array([300.0, 1500.0, 3100.0])) == [300.0, 1500.0, 3100.0]).all()


def test_connexion_reessayee_et_journalisee():
    """7/12 6h59Z : jeton Météo-France refusé (réponse non JSON) -> 3 essais, chaque échec noté."""
    import json as _j
    appels, notes = [], []

    def fn():
        appels.append(1)
        if len(appels) < 3:
            raise _j.JSONDecodeError("Expecting value", "", 0)
        return "client"

    assert GA.with_retry(fn, tries=3, wait_s=0, sleep=lambda s: None, note=notes.append) == "client"
    assert len(appels) == 3 and len(notes) == 2 and "JSONDecodeError" in notes[0]
