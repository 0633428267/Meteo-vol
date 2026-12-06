import datetime as dt

import pytest
from route import RouteError, parse_route, timeline

T0 = dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.timezone.utc)


def test_via_annecy_est_un_point_de_passage():
    rows = timeline(parse_route("LFPN,LFLP,LFLJ"), T0, 130)
    assert [r["type"] for r in rows] == ["départ", "point de passage", "arrivée"]
    assert rows[1]["etd_utc"] is None  # pas d'escale inventée
    # ETA continue : Courchevel = décollage + distance totale / GS
    total_h = rows[-1]["cum_nm"] / 130
    assert abs((rows[-1]["eta_utc"] - T0).total_seconds() / 3600 - total_h) < 0.01


def test_escale_seulement_si_demandee_avec_duree():
    rows = timeline(parse_route("LFPN,LFLP,LFLJ", {"LFLP": 60}), T0, 130)
    assert rows[1]["type"] == "escale" and rows[1]["escale_min"] == 60
    sans = timeline(parse_route("LFPN,LFLP,LFLJ"), T0, 130)
    assert (rows[-1]["eta_utc"] - sans[-1]["eta_utc"]) == dt.timedelta(minutes=60)


def test_escale_sans_duree_refusee():
    with pytest.raises(RouteError, match="durée"):
        parse_route("LFPN,LFLP,LFLJ", {"LFLP": None})


def test_escale_au_depart_refusee():
    with pytest.raises(RouteError):
        parse_route("LFPN,LFLP,LFLJ", {"LFPN": 30})
