"""Tests sur maquette uniquement : aucun appel réel à Autorouter."""
import datetime as dt
import json
import urllib.error

import pytest

import autorouter as A

PNG = A.PNG_SIG + b"fake"


class Fake:
    def __init__(self, gramet_body=PNG, gramet_type="image/png", token_code=200):
        self.calls, self.gramet_body, self.gramet_type, self.token_code = [], gramet_body, gramet_type, token_code

    def __call__(self, method, url, data=None, headers=None, timeout=120):
        self.calls.append((method, url))
        if url.endswith("/oauth2/token"):
            if self.token_code != 200:
                raise urllib.error.HTTPError(url, self.token_code, "refus", {}, None)
            return 200, {}, json.dumps({"access_token": "tok", "expires_in": 3600}).encode()
        if "/met/gramet" in url:
            assert headers["Authorization"] == "Bearer tok"
            return 200, {"Content-Type": self.gramet_type}, self.gramet_body
        if url.endswith("/met/modeldate"):
            assert not headers  # public
            return 200, {}, b'{"gfs": "2026120612"}'
        raise AssertionError(url)


def test_jeton_mis_en_cache():
    f = Fake()
    c = A.Client("jc@x", "secret", http=f, clock=lambda: 1000)
    c.token()
    c.token()
    assert sum(1 for m, u in f.calls if u.endswith("/oauth2/token")) == 1


def test_gramet_png_verifie_et_archive():
    c = A.Client("jc@x", "secret", http=Fake())
    raw, meta = c.gramet(["LFPN", "LFLP", "LFLJ"], dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.timezone.utc),
                         6480, 10000)
    assert meta["statut"] == "reçu" and len(meta["sha256"]) == 64
    assert meta["parametres"]["departuretime"] == 1796635800 and meta["parametres"]["waypoints"] == "LFPN LFLP LFLJ"


def test_page_html_jamais_enregistree_comme_image():
    c = A.Client("jc@x", "secret", http=Fake(gramet_body=b"<html>erreur</html>", gramet_type="text/html"))
    with pytest.raises(A.AutorouterError, match="invalide"):
        c.gramet(["LFPN", "LFLP"], dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.timezone.utc), 6000, 8000)


def test_refus_d_authentification_visible_et_secret_masque():
    c = A.Client("jc@x", "secret", http=Fake(token_code=401))
    with pytest.raises(A.AutorouterError, match="401"):
        c.token()
    assert all("secret" not in j for j in c.journal)


def test_sans_identifiants_erreur_explicite():
    with pytest.raises(A.AutorouterError, match="identifiants absents"):
        A.Client(http=Fake()).token()


def test_modeldate_public_sans_jeton():
    assert A.Client(http=Fake()).modeldate()["gfs"] == "2026120612"


def test_matrice_des_produits():
    m = A.product_matrix(["GRAMET", "Skew-T", "TEMSI"],
                         {"GRAMET": {"statut": "reçu", "format": "png"}, "Skew-T": A.AutorouterError("HTTP 404")})
    assert [x["statut"] for x in m] == ["reçu", "non disponible", "demandé, sans réponse"]
