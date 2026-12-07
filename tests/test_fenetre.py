"""Téléchargement à la demande, limité au vol (correctif du 7/12/2026, après le blocage Météo-France)."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_grids as FG  # noqa: E402
import grid_align as GA  # noqa: E402
import mf_token as MT  # noqa: E402

import pytest  # noqa: E402


def test_fenetre_heure_de_paris_vers_utc():
    d, f = FG.fenetre_vol("2026-12-08 10:30", 3)
    assert d == dt.datetime(2026, 12, 8, 8, 30) and f == dt.datetime(2026, 12, 8, 13, 30)


def test_fenetre_obligatoire():
    with pytest.raises(ValueError):
        FG.fenetre_vol("", 3)


def test_seules_les_echeances_du_vol():
    run = dt.datetime(2026, 12, 8, 3)
    hz = [dt.timedelta(hours=h) for h in range(0, 52)]
    gardees = FG.dans_fenetre(run, hz, FG.fenetre_vol("2026-12-08 10:30", 3), 60)
    assert [run + h for h in gardees][0] == dt.datetime(2026, 12, 8, 9)
    assert len(gardees) == 5        # 9h, 10h, 11h, 12h, 13h UTC au lieu de 17 à 52 échéances


def test_modeles_auto():
    now = dt.datetime(2026, 12, 7, 9, 45)
    assert FG.modeles_auto(*FG.fenetre_vol("2026-12-07 10:30", 3), now=now) == ["arome", "aromepi"]
    assert FG.modeles_auto(*FG.fenetre_vol("2026-12-08 10:30", 3), now=now) == ["arome"]
    assert FG.modeles_auto(*FG.fenetre_vol("2026-12-10 10:30", 3), now=now) == ["arpege"]


class _R:
    status_code = 200
    headers = {"Content-Type": "text/html"}
    text = "<html><head><title>Request Rejected</title></head><body>Your support ID is 123</body></html>"
    content = text.encode()

    def json(self):
        raise ValueError


def test_pare_feu_un_seul_essai():
    appels = []

    def post(*a, **k):
        appels.append(1)
        return _R()
    with pytest.raises(MT.PortailBloque):
        MT.get_token("cle", post=post, sleep=lambda s: None)
    assert len(appels) == 1


def test_with_retry_ne_reessaie_pas_un_refus():
    n = []

    def f():
        n.append(1)
        raise MT.PortailBloque("refus")
    with pytest.raises(MT.PortailBloque):
        GA.with_retry(f, tries=3, sleep=lambda s: None)
    assert len(n) == 1
