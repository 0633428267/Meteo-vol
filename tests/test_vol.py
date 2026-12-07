"""Temps de vol corrigé du vent (7/12/2026)."""
import math

import vol as V


def test_vent_de_face_arriere_et_travers():
    assert abs(V.gs_from_wind(130, 90, 90, 20)[0] - 110) < 1e-6      # plein face
    assert abs(V.gs_from_wind(130, 90, 270, 20)[0] - 150) < 1e-6     # plein arrière
    gs, head, cross = V.gs_from_wind(130, 0, 90, 20)                # plein travers : GS = √(130² − 20²)
    assert abs(head) < 1e-9 and abs(gs - math.sqrt(130 ** 2 - 20 ** 2)) < 1e-6


def test_route_vers_le_sud_est():
    assert 125 < V._track((48.75, 2.11), (45.93, 6.11)) < 140      # Toussus -> Annecy ≈ 132°
