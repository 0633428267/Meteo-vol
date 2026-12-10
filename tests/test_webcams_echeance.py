"""Webcams et échéance du vol (9/12/2026, JC) : la veille, une image récente n'est que du contexte."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import webcams as W  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 9, 15, 40, tzinfo=UTC)
CAM = {"capture_annoncee": "2026-12-09T15:30:00Z", "http_last_modified_utc": "2026-12-09T15:30:00Z",
       "telecharge_utc": "2026-12-09T15:35:00Z", "soleil_hauteur_deg": 5}


def test_veille_du_vol_contexte_seulement():
    a = W.assess(dict(CAM), NOW, 30, decollage=dt.datetime(2026, 12, 10, 9, 30, tzinfo=UTC))
    assert a["statut"] == "contexte" and any("hors verdict" in x for x in a["alertes"])


def test_jour_j_moins_de_3_h_avant():
    assert W.assess(dict(CAM), NOW, 30, decollage=NOW + dt.timedelta(hours=2))["statut"] == "utilisable"


def test_sans_decollage_inchange():
    assert W.assess(dict(CAM), NOW, 30)["statut"] == "utilisable"


def test_teinte_bleue_de_l_aube_n_est_pas_du_ciel_bleu():
    # 10/12/2026 : altiport et Saulire dans le nuage à 8:45 AM, marqués « ciel bleu » par l'ancienne règle
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
    import fetch_webcams as F
    m = {"luminosite": 0.4, "contraste": 0.2, "saturation": 0.6, "ciel_bleu_haut": 1.0, "ciel_bleu_bas": 0.9,
         "gris_haut": 0.0, "nettete": 3.0}
    assert "non fiable" in F.heuristic(m, 6.3)                              # aube et bleu partout
    assert "non fiable" in F.heuristic(dict(m, ciel_bleu_bas=0.0), 6.3)     # soleil bas
    assert "non fiable" in F.heuristic(m, 20)                               # bleu jusqu'au sol
    assert F.heuristic(dict(m, ciel_bleu_bas=0.0), 20) == "ciel bleu dominant en haut de l'image"
