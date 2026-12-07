"""Formules GRAMET (wiki autorouter, d'après Ogimet) et lecture des couches sous 0 °C."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import gramet as G  # noqa: E402


def test_indice_stratiforme():
    assert G.indice_stratiforme(-7) == 100
    assert G.indice_stratiforme(0) == 0 and G.indice_stratiforme(-14) == 0
    assert G.indice_stratiforme(-15) == 0 and G.indice_stratiforme(2) == 0


def test_stratiforme_seul_plafonne_a_modere():
    ix = float(G.indice_givrage(100, -7))
    assert ix == 50 and G.classe_givrage(ix) == "modéré"
    assert G.classe_givrage(85) == "fort" and G.classe_givrage(10) == "sous le seuil modéré"
    assert G.classe_givrage(0.0) == "non signalé par la formule"


def test_turbulence():
    assert float(G.turbulence_E(0, 0)) == 10.5
    assert G.classe_turbulence(float(G.turbulence_E(40, 10))) == "modérée"     # (200+100+42)/4 = 85.5
    assert G.classe_turbulence(170) == "forte" and G.classe_turbulence(50) == "non signalée"


def test_orages():
    assert G.classe_orage(0) == "orage peu probable"
    assert G.classe_orage(-2) == "orage possible"
    assert G.classe_orage(-7) == "orage violent"


def test_couches_negatives_avec_inversion():
    lev = np.array([0, 1000, 2000, 3000, 4000, 9000, 10000], float)
    t = np.array([-1, -1, 0.5, 2, 2, 0.5, -1.0])
    txt, inv = G.couches_negatives(lev, t)
    assert txt.startswith("sol–") and "au-dessus de" in txt and inv is True


def test_couches_negatives_aucune():
    lev = np.array([0, 5000, 10000], float)
    txt, inv = G.couches_negatives(lev, np.array([8, 4, 1.0]))
    assert txt == "aucune jusqu'à 10000 ft" and inv is False
