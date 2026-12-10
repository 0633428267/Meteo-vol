"""Outil de lecture détaillée des cartes (10/12/2026)."""
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
os.environ.setdefault("AERODROMES_CACHE", os.path.join(os.path.dirname(__file__), "..", "tools", "aerodromes.json"))
import lecture_cartes as L  # noqa: E402

# Repères mesurés sur les cartes du bot du 10/12/2026 (centre des anneaux ou des points imprimés).
REPERES = {
    "temsi": {(43.629, 1.364): (1041, 1069), (48.070, -1.733): (764, 497), (50.562, 3.087): (1159, 177),
              (45.639, 5.880): (1443, 781), (45.363, 5.329): (1397, 823), (44.829, -0.715): (848, 914)},
    "euroc": {(48.723, 2.379): (758, 862), (43.629, 1.364): (733, 1094), (40.472, -3.561): (556, 1240),
              (50.901, 4.484): (812, 760)},
    "sigwx": {(49.010, 2.550): (926, 644), (40.470, -3.560): (744, 873), (47.460, 8.550): (1040, 702)},
}
TOLERANCE_PX = {"temsi": 5, "euroc": 9, "sigwx": 5}


def test_calages_sur_les_reperes_imprimes():
    for nom, pts in REPERES.items():
        for (la, lo), (x, y) in pts.items():
            px, py = L.carte_px(nom, la, lo)
            assert abs(px - x) <= TOLERANCE_PX[nom] and abs(py - y) <= TOLERANCE_PX[nom], (nom, la, lo, px, py)
    assert 1.1 < L.px_par_km("temsi") < 1.2
    assert 0.38 < L.px_par_km("euroc") < 0.44 and 0.25 < L.px_par_km("sigwx") < 0.29


def _carte_synthetique(nom, chemin, avec_reperes=True):
    c = L.CARTES[nom]
    im = Image.new("RGB", c["taille"], "white")
    d = ImageDraw.Draw(im)
    if avec_reperes:
        for la, lo in c["controle"].values():
            x, y = L.carte_px(nom, la, lo)
            if c["repere"] == "point":
                d.ellipse([x - 2.5, y - 2.5, x + 2.5, y + 2.5], fill="black")
            else:
                r = 3.5 if c["repere"] == "anneau" else 2.6
                d.ellipse([x - r, y - r, x + r, y + r], outline="black", width=1)
    im.save(chemin)


def test_controle_du_calage(tmp_path):
    for nom in L.CARTES:
        p = tmp_path / f"{nom}.png"
        _carte_synthetique(nom, p)
        assert L.controle_calage(Image.open(p), nom)["ok"], nom
        _carte_synthetique(nom, p, avec_reperes=False)
        assert not L.controle_calage(Image.open(p), nom)["ok"], nom


def test_tuile_par_terrain_et_hors_carte(tmp_path):
    p = tmp_path / "temsi.png"
    _carte_synthetique("temsi", p)
    res = L.lire_carte("temsi", str(p), "LFPN,LFLP,LFLJ", str(tmp_path / "out"), terrains="LFLB,LSGG,40.47:-3.56")
    assert res["calage_verifie"]
    assert res["terrains"]["LFLJ"] == "sur la carte" and res["terrains"]["40.47:-3.56"] == "HORS CARTE"
    for code in ("LFPN", "LFLP", "LFLJ", "LFLB", "LSGG"):
        assert any(code in f for f in os.listdir(tmp_path / "out")), code
    fiche = (tmp_path / "out" / "fiche_lecture.md").read_text(encoding="utf-8")
    assert "Repérage par terrain" in fiche and "| LFLJ (route) | sur la carte |" in fiche
    assert "2 barres intérieures = modéré" in fiche          # légende appliquée


def test_carte_non_calee_pas_de_trace(tmp_path):
    p = tmp_path / "x.png"
    _carte_synthetique("euroc", p, avec_reperes=False)
    res = L.lire_carte("euroc", str(p), "LFPN,LFLP", str(tmp_path / "out"))
    assert not res["calage_verifie"] and res["terrains"] == {} and res["points"] == {}


def test_axe_gramet_cale_sur_les_etiquettes():
    assert abs(L.gramet_y(0) - 1594.5) < 3          # étiquette « 0 »
    assert abs(L.gramet_y(5000) - 1313.5) < 6       # « 50 »
    assert abs(L.gramet_y(10000) - 1072) < 6        # « 100 »
    assert abs(L.gramet_ft(L.gramet_y(6588)) - 6588) < 1
    assert L.gramet_x(0, 274) == L.GR_X0 and abs(L.gramet_x(274, 274) - L.GR_X1) < 1e-6


def test_mesure_isotherme_0_ignore_les_etiquettes(tmp_path):
    import pytest
    pytest.importorskip("scipy")                      # la mesure utilise scipy (présent dans l'environnement de Claude)
    im = Image.new("RGB", (2560, 1810), (96, 128, 224))
    d = ImageDraw.Draw(im)
    y = L.gramet_y(2300)
    for x in range(L.GR_X0, L.GR_X1, 14):            # pointillés rouge foncé à 2 300 ft
        d.rectangle([x, y - 1, x + 7, y + 1], fill=(120, 0, 0))
    ye = L.gramet_y(5600)                             # étiquette (bloc haut) rouge foncé à 5 600 ft
    d.rectangle([400, ye - 8, 404, ye + 8], fill=(120, 0, 0))
    mes = dict(L.mesure_isotherme_0(im, 274.0))
    assert all(abs(v - 2300) <= 100 for nm, al in mes.items() for v in al) and mes[10] and mes[270]


def test_tuiles_generiques(tmp_path):
    img = tmp_path / "carte.png"
    Image.new("RGB", (900, 600), "white").save(img)
    t = L.lire_generique(str(img), str(tmp_path / "out"))
    assert len(t) == 10 and all(os.path.exists(x["fichier"]) for x in t)
    assert (tmp_path / "out" / "fiche_lecture.md").exists()
