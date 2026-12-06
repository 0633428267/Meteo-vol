import datetime as dt

import metar as M

UTC = dt.timezone.utc
ED = dt.datetime(2026, 12, 6, 16, 26, tzinfo=UTC)
ETA = dt.datetime(2026, 12, 7, 11, 18, tzinfo=UTC)


def test_decodage_et_tendance_exclue():
    m = M.parse("METAR LFLP 061400Z AUTO 08003KT 050V130 9999 OVC011 03/01 Q1034 BECMG OVC008", ED)
    assert m["obs"] == dt.datetime(2026, 12, 6, 14, 0, tzinfo=UTC)
    assert m["cond"]["ceiling_ft"] == 1100       # la tendance BECMG OVC008 n'est pas l'observation
    assert (m["cond"]["t"], m["cond"]["td"]) == (3, 1)


def test_metar_de_la_veille_ancien_a_l_eta():
    m = M.parse("METAR LFLP 061600Z AUTO 07006KT 9999 OVC010 02/01 Q1035 NOSIG", ED)
    u = M.usage(m["obs"], ED, ETA)
    assert u["age_edition_min"] == 26                 # récent à l'édition…
    assert u["usage"].startswith("trop ancienne")      # …mais pas pour l'heure de passage
    assert u["age_eta_min"] == 19 * 60 + 18


def test_observation_actuelle_le_jour_j():
    obs = dt.datetime(2026, 12, 7, 8, 30, tzinfo=UTC)
    u = M.usage(obs, dt.datetime(2026, 12, 7, 8, 40, tzinfo=UTC), dt.datetime(2026, 12, 7, 10, 0, tzinfo=UTC))
    assert u["usage"] == "observation actuelle"


def test_trous_de_serie_visibles():
    t = [dt.datetime(2026, 12, 6, h, m, tzinfo=UTC) for h, m in ((2, 30), (3, 0), (5, 0), (14, 30), (15, 0))]
    g = M.gaps(t, 30)
    assert len(g) == 2 and g[1][0].hour == 5 and g[1][1].hour == 14


def test_fzfg_et_vv():
    m = M.parse("METAR LFLS 070600Z 00000KT 0200 FZFG VV001 M02/M02 Q1036", ED)
    assert "FZFG" in m["cond"]["wx"] and m["cond"]["ceiling_ft"] == 100 and m["cond"]["t"] == -2
