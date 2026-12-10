"""Vols « autres » que la montagne : aérodromes, plan de vol, agenda, METAR, webcams (9/12/2026)."""
import datetime as dt
import json
import os

import aerodromes as AD
import plan_vol as PV

UTC = dt.timezone.utc
FPL = """(FPL-FHIJC-IG
-P32R/L-SDFGRY/S
-LFPN1030
-N0150F070 DCT RBT DCT CHW/N0150F090 DCT AMB
-LFOT0055 LFOJ
-PBN/B2 DOF/261210)"""


def test_base_de_test_et_noms():
    assert AD.aerodrome("LFOT")["lat"] == 47.4322
    assert AD.nom_court("LFOT") == "Tours" and AD.nom_court("ZZZZ") == "ZZZZ"
    assert AD.par_ville("Tours")[0] == "LFOT" and AD.par_ville("Deauville") == ["LFRG"]
    assert "LFOT" in AD.AvecBase({}) and "ZZZZ" not in AD.AvecBase({})


def test_boite_de_route_quelconque():
    (la0, la1), (lo0, lo1) = AD.boite(["LFPN", "LFOT"])
    assert la0 < 47.43 < la1 and lo0 < 0.73 and lo1 > 2.1
    assert AD.boite(["47.5:1.0", "LFOT"]) is not None and AD.boite(["ZZZZ"]) is None


def test_plan_de_vol_oaci_en_troncons():
    r = PV.analyser(FPL)
    p = r["plan"]
    assert (p["depart"], p["destination"], p["degagements"], p["eobt"], p["date"]) == (
        "LFPN", "LFOT", ["LFOJ"], "1030", "2026-12-10")
    assert p["vitesse_kt"] == 150 and r["decollage_utc"] == "2026-12-10T10:40Z"
    assert [t["niveau_ft"] for t in r["troncons"]] == [7000, 7000, 9000, 9000]   # CHW/N0150F090
    assert r["route"].startswith("LFPN,48.6539:1.9942:0") and r["route"].endswith(",LFOT")
    assert len(r["commandes_coupe"]) == 4 and "--alt 9000" in r["commandes_coupe"][-1]


def test_route_simple_et_points_inconnus():
    r = PV.analyser("LFPN DCT RBT DCT XAVIR DCT 4730N00100E DCT LFOT", niveau="A045", date="2026-12-10")
    assert any("XAVIR" in a for a in r["alertes"])
    assert [p["nom"] for p in r["points"]] == ["LFPN", "RBT", "4730N00100E", "LFOT"]
    assert all(t["niveau_ft"] == 4500 for t in r["troncons"])


def test_niveaux_et_vitesses():
    assert PV.niveau_ft("F070") == 7000 and PV.niveau_ft("A045") == 4500 and PV.niveau_ft("VFR") is None
    assert PV.vitesse_kt("N0150") == 150 and PV.vitesse_kt("K0280") == 151.2
    assert PV.coord("4620N00305E") == (46 + 20 / 60, 3 + 5 / 60)


def test_agenda_ville_et_plan_en_description():
    import agenda as A
    ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:VOL Tours\nDTSTART:20261210T093000Z\nDTEND:20261210T123000Z\n"
           "END:VEVENT\nBEGIN:VEVENT\nSUMMARY:VOL LFPN-LFOT\nDESCRIPTION:" + FPL.replace("\n", "\\n")
           + "\nDTSTART:20261210T103000Z\nDTEND:20261210T123000Z\nEND:VEVENT\nEND:VCALENDAR")
    vs = A.vols(A.evenements(ics), dt.datetime(2026, 12, 9, 15, tzinfo=UTC))
    connus = A._codes_connus(os.path.join(os.path.dirname(A.__file__), "points.py"))
    assert A.route_de(vs[0], connus) == ("LFPN,LFOT", None)
    assert A.route_de(vs[1], connus)[0].startswith("LFPN,48.6539:1.9942:0")
    assert A.route_de({"titre": "VOL Nice", "codes": ["NICE"]}, connus) == ("LFPN,LFMN", None)


def test_masquage_des_points_de_la_route(tmp_path, monkeypatch, capsys):
    import agenda as A
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "env"))
    A.ecrire_env({"debut": dt.datetime(2026, 12, 10, 9, 30, tzinfo=UTC), "duree_h": 2.0, "titre": "VOL Tours"},
                 "LFPN,LFOT", "cle")
    out = capsys.readouterr().out
    assert "::add-mask::LFOT" in out and "::add-mask::VOL Tours" in out


def test_stations_metar_du_vol():
    import fetch_metar_taf as M
    st = M.stations_vol("LFPN,48.6539:1.9942:0,LFOT", base=["LFPN", "LFLP"])
    assert st[:2] == ["LFPN", "LFLP"] and "LFOT" in st and "48.6539:1.9942:0" not in st


def test_webcams_du_vol():
    import fetch_webcams as W
    conf = {"zones": [{"id": "toussus", "lat": 48.75, "lon": 2.11, "radius_km": 12, "max": 6}]}
    z = W.zones_vol(conf, "LFPN,LFOT")
    assert z[0]["id"] == "vol_arrivee" and abs(z[0]["lat"] - 47.43) < 0.01
    assert not any(x["id"] == "vol_depart" for x in z)        # Toussus déjà couvert
    assert all(x["id"].startswith("vol_") for x in z) and len(z) <= 5
    assert W.zones_vol(conf, "") == []


def test_webcams_aller_retour_couvre_la_destination():
    # 10/12/2026 : Toussus -> Melun -> Toussus, la destination est l'étape du milieu
    import fetch_webcams as W
    conf = {"zones": [{"id": "toussus", "lat": 48.75, "lon": 2.11, "radius_km": 12, "max": 6}]}
    z = W.zones_vol(conf, "LFPN,48.6106:2.6717:0,LFPN")
    assert [x["id"] for x in z] == ["vol_etape_1"] and abs(z[0]["lat"] - 48.61) < 0.01


def test_secteurs_d_un_aller_retour():
    import scoring as SC
    lib = SC.libelles_secteurs(["LFPN", "LFOT", "LFPN"], montagne=False)
    assert lib["depart"] == "Départ et retour Toussus" and lib["arrivee"] == "Arrivée Tours"
    assert lib["vallee"] == "Alentours de Tours" and SC.destination(["LFPN", "LFOT", "LFPN"]) == "LFOT"
    assert SC.destination(["LFPN", "LFLP", "LFLJ"]) == "LFLJ"


def test_points_et_terrains_route():
    import points as P
    pts = P.points_route("LFPN,47.5:1.0:0,LFOT")
    assert [p[3] for p in pts] == ["LFPN", "47.5:1.0:0", "LFOT"]
    t = P.terrains_route("LFPN,LFOT")
    assert "LFOT" in t and "LFLJ" not in t and "LFPN" in t


def test_route_du_brief_accepte_balises_et_coordonnees():
    import route as R
    pts = R.parse_route("LFPN,RBT,47.5:1.0:0,LFOT")
    assert [p.code for p in pts] == ["LFPN", "RBT", "47.5:1.0:0", "LFOT"]


def test_secteurs_mode_autre():
    import scoring as SC
    lib = SC.libelles_secteurs(["LFPN", "LFOT"], montagne=False)
    assert lib["arrivee"] == "Arrivée Tours" and lib["vallee"] == "Alentours de Tours"
    assert SC.libelles_secteurs(["LFPN", "LFLP", "LFLJ"])["vallee"].startswith("Vallée et alentours (Annecy")
    assert json.dumps(lib)
