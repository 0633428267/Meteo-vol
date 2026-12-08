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
    assert T.commande_gramet("LFPN-LFLP-LFLJ", "2026-12-08 10:30", 130, now) == "GRAMET LFPN LFLP LFLJ DEP2 EET130"
    assert T.commande_gramet("LFPN LFLJ", None, 0) == "GRAMET LFPN LFLJ"


def test_commandes_par_defaut_et_imposees():
    c = T.liste_commandes({"TG_ROUTE": "LFPN LFLP LFLJ", "TG_DUREE_MIN": "130"})
    assert c[0] == "TEMSIFRANCE" and c[1].startswith("GRAMET LFPN LFLP LFLJ")
    assert T.liste_commandes({"TG_COMMANDES": "WX LFPN; TEMSI"}) == ["WX LFPN", "TEMSI"]
