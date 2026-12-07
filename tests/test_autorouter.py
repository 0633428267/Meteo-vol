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


def test_403_jeton_invalide_redemande_une_seule_fois():
    """Documentation Autorouter : jeton invalide -> HTTP 403 ; on redemande un jeton, une seule fois."""
    f = Fake()
    n = {"gramet": 0}
    base = f.__call__

    def http(method, url, data=None, headers=None, timeout=120):
        if "/met/gramet" in url:
            n["gramet"] += 1
            if n["gramet"] == 1:
                raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)
        return base(method, url, data, headers, timeout)

    c = A.Client("jc@x", "secret", http=http, clock=lambda: 1000)
    raw, meta = c.gramet(["LFPN", "LFLP"], dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.timezone.utc), 6500, 10000)
    assert meta["statut"] == "reçu" and n["gramet"] == 2
    assert sum(1 for m, u in f.calls if u.endswith("/oauth2/token")) == 2


def test_403_persistant_ne_boucle_pas():
    def http(method, url, data=None, headers=None, timeout=120):
        if url.endswith("/oauth2/token"):
            return 200, {}, json.dumps({"access_token": "tok", "expires_in": 3600}).encode()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)

    c = A.Client("jc@x", "secret", http=http, clock=lambda: 1000)
    with pytest.raises(A.AutorouterError, match="403"):
        c.gramet(["LFPN"], dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.timezone.utc), 6500, 10000)


# ---------------------------------------------------------------- conformité OpenAPI (7/12/2026)
import io  # noqa: E402


def _token_refus(code, err):
    def http(method, url, data=None, headers=None, timeout=120):
        if url.endswith("/oauth2/token"):
            raise urllib.error.HTTPError(url, code, "refus", {}, io.BytesIO(json.dumps({"error": err}).encode()))
        if url.endswith("/met/modeldate"):
            return 200, {}, b'{"gfs": "2026120700"}'
        raise AssertionError(url)
    return http


@pytest.mark.parametrize("code,err,attendu", [
    (403, "privileges", "ticket"),
    (403, "unknown auth method", "fournisseur externe"),
    (403, "toomanytokens", "trop de jetons"),
    (401, "invalid_client", "mot de passe"),
])
def test_erreurs_du_jeton_traduites(code, err, attendu):
    c = A.Client("jc@x", "secret", http=_token_refus(code, err), clock=lambda: 1000)
    with pytest.raises(A.AutorouterError) as e:
        c.token()
    assert attendu in str(e.value) and err in str(e.value) and "secret" not in str(e.value)


def test_jeton_court_demande():
    vus = []

    def http(method, url, data=None, headers=None, timeout=120):
        vus.append(data)
        return 200, {}, json.dumps({"access_token": "tok", "expires_in": 1800}).encode()

    A.Client("jc@x", "secret", http=http, clock=lambda: 1000).token()
    assert b"expires_in=1800" in vus[0] and b"grant_type=client_credentials" in vus[0]


def test_401_sur_gramet_renouvelle_une_fois():
    f = Fake()
    n = {"g": 0}

    def http(method, url, data=None, headers=None, timeout=120):
        if "/met/gramet" in url:
            n["g"] += 1
            if n["g"] == 1:
                raise urllib.error.HTTPError(url, 401, "expired", {}, None)
        return f(method, url, data, headers, timeout)

    c = A.Client("jc@x", "secret", http=http, clock=lambda: 1000)
    c.gramet(["LFPN", "LFLP"], dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.timezone.utc), 6500, 10000)
    assert n["g"] == 2


def test_check_access_dit_si_l_acces_api_est_actif():
    lignes = A.check_access(A.Client("jc@x", "secret", http=_token_refus(403, "privileges"), clock=lambda: 1000))
    assert lignes[0].startswith("modeldate (public) : OK") and "ticket" in lignes[1]
