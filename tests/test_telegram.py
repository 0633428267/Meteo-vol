"""Client Telegram autorouter : chiffrement de la session et commandes (sans réseau)."""
import datetime as dt
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import telegram_autorouter as T  # noqa: E402


def test_chiffrement_aller_retour():
    pytest.importorskip("cryptography")
    blob = T.chiffrer({"session": "abc"}, "une phrase assez longue")
    assert b"abc" not in blob
    assert T.dechiffrer(blob, "une phrase assez longue") == {"session": "abc"}
    with pytest.raises(Exception):
        T.dechiffrer(blob, "une autre phrase longue")


def test_cle_trop_courte():
    pytest.importorskip("cryptography")
    with pytest.raises(SystemExit):
        T.chiffrer({}, "court")


def test_commande_gramet():
    now = dt.datetime(2026, 12, 8, 7, 0, tzinfo=dt.timezone.utc)
    assert T.commande_gramet("LFPN-LFLP-LFLJ", "2026-12-08 10:30", 130, now) == "GRAMET DEP2 EET130 LFPN LFLP LFLJ"
    assert T.commande_gramet("LFPN LFLJ", None, 0) == "GRAMET LFPN LFLJ"


def test_commandes_par_defaut_et_imposees():
    c = T.liste_commandes({"TG_ROUTE": "LFPN LFLP LFLJ", "TG_DUREE_MIN": "130"})
    assert c[:4] == ["TEMSIFRANCE", "TEMSI", "SIGWX", "SIGMET"] and c[4] == "GRAMET EET130 LFPN LFLP LFLJ"
    assert c[5] == "GRAMET EET130 LFPN LFLP LFLJ icon"                  # ICON : « icon » en dernier mot
    assert c[6:] == ["LFPN", "LFLP", "LFLJ", "WEBCAM LFPN", "WEBCAM LFLP", "WEBCAM LFLJ"]
    assert T.liste_commandes({"TG_COMMANDES": "WX LFPN; TEMSI"}) == ["WX LFPN", "TEMSI"]


def test_vol_de_l_agenda_et_duree_calculee():
    # ROUTE et VOL_DEPART viennent de agenda.py --env (agenda ou saisie) et priment sur TG_ROUTE
    env = {"ROUTE": "LFPN,LFLP,LFLJ", "VOL_DEPART": "2026-12-10 10:30", "TG_ROUTE": "LFPN LFOT"}
    c = T.liste_commandes(env)
    g = [x for x in c if x.startswith("GRAMET")][0]
    assert g.endswith("EET126 LFPN LFLP LFLJ") and " DEP" in g          # 126 min à 130 kt
    assert T.eet_min("LFPN LFLP LFLJ") == 126 and T.eet_min("LFPN ZZZZ") is None


def test_libelles_sans_route_ni_heure():
    r = "LFPN LFLP LFLJ"
    libs = [T.libelle(x, r) for x in T.liste_commandes({"ROUTE": "LFPN,LFLP,LFLJ", "VOL_DEPART": "2026-12-10 10:30"})]
    assert libs == ["TEMSIFRANCE", "TEMSI", "SIGWX", "SIGMET", "GRAMET", "GRAMET_ICON", "METAR_TAF_depart", "METAR_TAF_etape",
                    "METAR_TAF_arrivee", "WEBCAM_depart", "WEBCAM_etape", "WEBCAM_arrivee"]
    assert not any(code in "".join(libs) for code in ("LFPN", "LFLP", "LFLJ", "DEP", "EET"))
    assert T.libelle("HELP", r) == "HELP" and T.libelle("LFOT", r) == "METAR_TAF_terrain"


def test_decrire_envoi_sans_secret():
    import telegram_autorouter as T

    class SentCodeTypeApp:
        length = 5

    class SentCodeTypeSms:
        pass

    class SentCode:
        type = SentCodeTypeApp()
        next_type = SentCodeTypeSms()
        timeout = 60
        phone_code_hash = "secret-hash"

    d = T.decrire_envoi(SentCode())
    assert d["canal"] == "SentCodeTypeApp" and "Telegram" in d["canal_texte"] and d["longueur_code"] == 5
    assert d["canal_suivant"] == "SentCodeTypeSms" and d["renvoi_possible_apres_s"] == 60
    assert "secret-hash" not in str(d)


def test_menage_des_vieilles_images(tmp_path):
    import datetime as dt
    import telegram_autorouter as T
    (tmp_path / "20261201T1000Z_01_TEMSI_1.png").write_bytes(b"x")
    (tmp_path / "20261209T1500Z_01_TEMSI_1.png").write_bytes(b"x")
    (tmp_path / "journal.json").write_text("[]")
    T.menage(str(tmp_path), now=dt.datetime(2026, 12, 9, 16, tzinfo=dt.timezone.utc))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["20261209T1500Z_01_TEMSI_1.png", "journal.json"]


def test_cartes_autorouter_pour_le_brief():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
    import cartes_autorouter as A
    journal = [{"lancement_utc": "2026-12-09T17:00:00+00:00", "vol": "abc",
                "commandes": [{"libelle": "TEMSIFRANCE", "reponses": [{"recu_utc": "t", "fichier": "x_1.jpg",
                                                                       "texte": ""}]},
                              {"libelle": "WEBCAM_depart", "reponses": [{"recu_utc": "t", "texte": "error"}]},
                              {"libelle": "SIGMET", "reponses": []}]}]
    liste = A.cartes(A.lancement(journal))
    assert [c["libelle"] for c in liste] == ["TEMSIFRANCE", "WEBCAM_depart", "SIGMET"]
    assert liste[2]["texte"] == "aucune réponse du bot"
    assert A.webcams_bot_utiles(liste) is False          # -> webcams de la branche « webcams »


def test_libelle_destination_d_un_aller_retour():
    assert T.libelle("LFPM", "LFPN LFPM LFPN") == "METAR_TAF_destination"
    assert T.libelle("WEBCAM LFPM", "LFPN LFPM LFPN") == "WEBCAM_destination"
    assert T.libelle("LFPN", "LFPN LFPM LFPN") == "METAR_TAF_depart"
