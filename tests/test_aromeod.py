"""Données ouvertes AROME / ARPEGE (meteo.data.gouv.fr), 8/12/2026."""
import datetime as dt
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_aromeod as OD  # noqa: E402

AROME = OD.MODELES["arome"]


def test_adresse_du_paquet():
    run = dt.datetime(2026, 12, 8, 6)
    assert OD.url_de(AROME, run, "IP1", (7, 12)) == (
        "https://meteofrance-pnt.s3.rbx.io.cloud.ovh.net/pnt/2026-12-08T06:00:00Z/arome/0025/IP1/"
        "arome__0025__IP1__07H12H__2026-12-08T06:00:00Z.grib2")
    assert OD.url_de(OD.MODELES["arpege"], run, "IP1", (13, 24)).endswith(
        "/arpege/01/IP1/arpege__01__IP1__013H024H__2026-12-08T06:00:00Z.grib2")


def test_runs_candidats_avec_delai():
    now = dt.datetime(2026, 12, 8, 11, 20)
    r = OD.runs_candidats(now, 3, 2, n=3)
    assert r == [dt.datetime(2026, 12, 8, 9), dt.datetime(2026, 12, 8, 6), dt.datetime(2026, 12, 8, 3)]


def test_groupes_qui_couvrent_la_fenetre():
    run = dt.datetime(2026, 12, 8, 6)
    fen = OD.fenetre_vol("2026-12-08 12:00", 3)           # 10h-15h UTC -> échéances 4 à 9
    assert OD.groupes_utiles(run, fen, AROME["groupes"]) == [(0, 6), (7, 12)]
    loin = OD.fenetre_vol("2026-12-11 12:00", 3)
    assert OD.groupes_utiles(run, loin, AROME["groupes"]) is None
    assert OD.groupes_utiles(run, loin, OD.MODELES["arpege"]["groupes"]) == [(73, 84)]


def test_plan_avec_secours_arpege():
    now = dt.datetime(2026, 12, 8, 11, 30)
    assert OD.plan_modeles(OD.fenetre_vol("2026-12-09 10:30", 3), now) == ["arome", "arpege"]
    assert OD.plan_modeles(OD.fenetre_vol("2026-12-11 10:30", 3), now) == ["arpege"]


def test_choisir_run_remonte_et_note_les_sondes(monkeypatch):
    publies = {dt.datetime(2026, 12, 8, 6)}
    monkeypatch.setattr(OD, "existe", lambda url: (any(f"{r:%Y-%m-%dT%H}:00:00Z/arpege" in url for r in publies), 404))
    sondes = []
    run, gr = OD.choisir_run("arpege", OD.MODELES["arpege"], OD.fenetre_vol("2026-12-09 10:30", 3),
                             dt.datetime(2026, 12, 8, 15, 0), sondes)
    assert run == dt.datetime(2026, 12, 8, 6) and gr == [(25, 36)]
    assert sondes[0]["resultat"] == [404, 404] and sondes[-1]["resultat"] == ["publié"]


def test_meme_fenetre_que_fetch_grids():
    import fetch_grids as FG
    assert OD.fenetre_vol("2026-12-08 10:30", 3) == FG.fenetre_vol("2026-12-08 10:30", 3)


def test_decoupe_lat_croissantes():
    lats, lons = OD.grille(50.0, 44.0, 21, 1.0, 0.2, 41)
    champ = np.add.outer(lats, lons)
    la, lo, sub = OD.decoupe(lats, lons, champ, OD.BOXES["route"])
    assert la[0] < la[-1] and la[0] >= 45.0 and la[-1] <= 49.2 and lo[0] >= 1.5 and lo[-1] <= 7.2 + 1e-6
    assert np.allclose(sub, np.add.outer(la, lo))


def _grib(path, ec):
    def msg(f, short, level, step, val, tl=None):
        g = ec.codes_grib_new_from_samples("regular_ll_pl_grib2" if level else "GRIB2")
        ec.codes_set(g, "dataDate", 20261208)
        ec.codes_set(g, "dataTime", 600)
        for k, v in (("Ni", 41), ("Nj", 21), ("latitudeOfFirstGridPointInDegrees", 50.0),
                     ("latitudeOfLastGridPointInDegrees", 44.0), ("longitudeOfFirstGridPointInDegrees", 1.0),
                     ("longitudeOfLastGridPointInDegrees", 9.0), ("iDirectionIncrementInDegrees", 0.2),
                     ("jDirectionIncrementInDegrees", 0.3)):
            ec.codes_set(g, k, v)
        if tl:
            ec.codes_set(g, "typeOfLevel", tl)
        ec.codes_set(g, "shortName", short)
        if level:
            ec.codes_set(g, "level", level)
        ec.codes_set(g, "stepRange", str(step))
        ec.codes_set_values(g, np.full(41 * 21, val, dtype=float))
        ec.codes_write(g, f)
        ec.codes_release(g)
    with open(path, "wb") as f:
        for step in (4, 5):
            for lev in OD.LEVELS:
                msg(f, "t", lev, step, 270.0)
                msg(f, "r", lev, step, 97.0)
                msg(f, "u", lev, step, 3.0)
                msg(f, "v", lev, step, -2.0)
                msg(f, "z", lev, step, 9.80665 * 1500)
            msg(f, "t", 500, step, 250.0)          # niveau non retenu
            msg(f, "lcc", None, step, 0.4, tl="surface")


def test_lecture_grib_et_fichiers_comme_fetch_grids(tmp_path, monkeypatch):
    ec = pytest.importorskip("eccodes")
    p = tmp_path / "x.grib2"
    _grib(p, ec)
    inv, cubes = {}, {}
    OD.lire_grib(p, inv, cubes, ["route"])
    assert "t/isobaricInhPa" in inv and 500 in inv["t/isobaricInhPa"]["niveaux"]
    monkeypatch.setattr(OD, "OUT", tmp_path)
    meta = OD.ecrire("arome", dict(AROME, pas_grille=1), dt.datetime(2026, 12, 8, 6),
                     {"profil": cubes, "surface": {"route": {"lat": cubes["route"]["lat"], "lon": cubes["route"]["lon"],
                                                             "champs": {"lcc": cubes["route"]["champs"]["lcc"]}}}})
    assert meta["files"] == ["arome_route.npz", "arome_surface_route.npz"]
    d = np.load(tmp_path / "arome_route.npz")
    assert list(d["valid"]) == ["2026-12-08T10:00Z", "2026-12-08T11:00Z"]
    assert d["t"].shape == (2, 8, len(d["lat"]), len(d["lon"])) and list(d["levels"]) == OD.LEVELS
    assert abs(float(d["t"][0, 0, 0, 0]) - (-3.15)) < 0.05 and abs(float(d["z"][0, 0, 0, 0]) - 1500) < 2
    assert str(d["run"]) == "2026-12-08T06.00.00Z" and "lcc" not in d.files
    s = np.load(tmp_path / "arome_surface_route.npz")
    assert abs(float(s["lcc"][0, 0, 0]) - 40) < 0.1          # converti en %


def test_variable_incomplete_ecartee():
    v1, v2 = dt.datetime(2026, 12, 8, 10), dt.datetime(2026, 12, 8, 11)
    a = np.zeros((2, 2), "float32")
    champs = {"t": {(v, n): a for v in (v1, v2) for n in OD.LEVELS},
              "rh": {(v1, n): a for n in OD.LEVELS}}
    valid, cube = OD.assembler(champs, True)
    assert valid == [v1, v2] and set(cube) == {"t"}
