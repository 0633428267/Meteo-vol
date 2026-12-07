"""Jeton Météo-France (7/12/2026) : diagnostic précis, variante OAuth2 standard, aucune fuite de secret."""
import pytest

import mf_token as MT

SECRET = "QUJDREVGOkdISUpLTA=="


class R:
    def __init__(self, status, ctype, text):
        self.status_code, self.headers, self.text = status, {"Content-Type": ctype}, text
        self.content = text.encode()

    def json(self):
        import json
        return json.loads(self.text)


def test_html_puis_jeton_avec_grant_type():
    calls = []

    def post(url, headers, data, timeout):
        calls.append(data)
        if data is None:
            return R(503, "text/html", "<html>Service indisponible</html>")
        return R(200, "application/json", '{"access_token": "jwt-xyz", "expires_in": 3600}')

    j = []
    assert MT.get_token(SECRET, post=post, journal=j, sleep=lambda s: None) == "jwt-xyz"
    assert calls[0] == {"grant_type": "client_credentials"} and j[0]["resultat"] == "jeton reçu"


def test_echec_complet_donne_un_diagnostic_lisible_sans_secret():
    def post(url, headers, data, timeout):
        return R(403, "text/html", f"<html>Forbidden {SECRET}</html>")

    j = []
    with pytest.raises(RuntimeError) as e:
        MT.get_token(SECRET, post=post, journal=j, tries=2, sleep=lambda s: None)
    msg = str(e.value)
    assert "HTTP 403 text/html" in msg and "Forbidden" in msg and SECRET not in msg
    assert len(j) == 4 and all(SECRET not in str(x) for x in j)


def test_pare_feu_secret_masque_et_arret():
    def post(url, headers, data, timeout):
        return R(200, "text/html", f"<html>Request Rejected {SECRET} Your support ID is 42</html>")

    j = []
    with pytest.raises(MT.PortailBloque) as e:
        MT.get_token(SECRET, post=post, journal=j, sleep=lambda s: None)
    assert len(j) == 1 and SECRET not in str(e.value) and "support ID is 42" in str(e.value)


def test_secret_absent():
    with pytest.raises(RuntimeError, match="vide ou absent"):
        MT.get_token("", post=lambda **k: None)


def test_reponse_vide_signalee():
    def post(url, headers, data, timeout):
        return R(200, "", "")

    with pytest.raises(RuntimeError) as e:
        MT.get_token(SECRET, post=post, tries=1, sleep=lambda s: None)
    assert "HTTP 200" in str(e.value) and "0 octets" in str(e.value)
