"""
Client Autorouter (backlog B6, audit 3.12) : jeton, date des modèles, METAR/TAF, GRAMET.

ÉTAT : testé uniquement sur maquette (tests/test_autorouter.py). Aucun appel réel authentifié n'a été
exécuté : l'accès API doit d'abord être activé par le support Autorouter, et les identifiants vont dans
les secrets GitHub AUTOROUTER_EMAIL / AUTOROUTER_PASSWORD, jamais dans le code ni les journaux.
Seul /met/modeldate a répondu sans compte (6/12/2026, via WebFetch).

Conforme à la spécification OpenAPI 3.1 « autorouter API 1.0 » (fournie le 7/12/2026) :
  - POST /oauth2/token (formulaire) : grant_type, client_id, client_secret, expires_in optionnel ;
    erreurs au format OAuth2 : 401 invalid_client ; 403 ratelimited, validated, activated, privileges
    (pas d'accès API), toomanytokens, invalid_access_pattern, « unknown auth method » (compte connecté
    via un fournisseur externe) ;
  - GET /met/gramet : fpl OU waypoints + departuretime + totaleet + altitude ; distanceperpage ;
    format pdf|png ; 401 = jeton manquant/expiré -> un nouveau jeton ; 503 ROUTER_BUSY réessayable.
  La page wiki (plus ancienne) dit qu'un jeton invalide renvoie 403 : on renouvelle donc une seule fois
  sur 401 comme sur 403, jamais en boucle (limite de jetons valides par compte).

Le « briefing pack » par routeid cité dans l'audit n'est pas implémenté : son point d'accès n'a pas été
vérifié dans la documentation consultée.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://api.autorouter.aero/v1.0"
PDF_SIG, PNG_SIG = b"%PDF", b"\x89PNG\r\n\x1a\n"


class AutorouterError(RuntimeError):
    pass


# Erreurs du jeton (spécification OAuth2Error) -> message utile au pilote
TOKEN_ERRORS = {
    "invalid_client": "email ou mot de passe Autorouter refusé",
    "privileges": "le compte n'a pas l'accès API : il faut le demander par ticket au support Autorouter",
    "toomanytokens": "trop de jetons actifs sur le compte : attendre leur expiration (1 h au plus)",
    "ratelimited": "trop de tentatives de connexion échouées : attendre avant de réessayer",
    "validated": "compte Autorouter pas encore validé",
    "activated": "compte Autorouter pas encore activé par un administrateur",
    "unknown auth method": ("le compte se connecte via un fournisseur externe (Google, Apple…) : il n'a pas de "
                            "mot de passe Autorouter utilisable ; en définir un, ou passer par le flux "
                            "« authorization code »"),
    "invalid_access_pattern": "mode d'accès refusé par Autorouter",
}


def _error_code(e):
    """Code d'erreur OAuth2 ou de l'enveloppe standard, lu dans le corps d'une HTTPError (peut être vide)."""
    try:
        body = e.read() if getattr(e, "fp", None) is not None else b""
        j = json.loads(body or b"{}")
        return j.get("code") or j.get("error")
    except (ValueError, OSError, AttributeError):
        return None


def _http(method, url, data=None, headers=None, timeout=120):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, dict(r.headers), r.read()


class Client:
    def __init__(self, email=None, password=None, http=_http, clock=time.time):
        self._email, self._password = email, password
        self._http, self._clock = http, clock
        self._token, self._exp = None, 0
        self.journal = []  # jamais de secret dedans

    def _log(self, msg):
        if self._password:
            msg = msg.replace(self._password, "***")
        self.journal.append(msg)

    def token(self):
        if self._token and self._clock() < self._exp - 60:
            return self._token
        if not (self._email and self._password):
            raise AutorouterError("identifiants absents (secrets AUTOROUTER_EMAIL / AUTOROUTER_PASSWORD)")
        # expires_in : jeton court (30 min), suffisant pour un passage, pour ne pas épuiser la limite de jetons
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": self._email,
                                       "client_secret": self._password, "expires_in": "1800"}).encode()
        try:
            st, _, raw = self._http("POST", f"{BASE}/oauth2/token", body,
                                    {"Content-Type": "application/x-www-form-urlencoded"})
        except urllib.error.HTTPError as e:
            code = _error_code(e)
            self._log(f"jeton refusé : HTTP {e.code} {code or ''}".strip())
            raise AutorouterError(f"authentification refusée (HTTP {e.code}"
                                  + (f", {code}" if code else "") + ")"
                                  + (f" : {TOKEN_ERRORS[code]}" if code in TOKEN_ERRORS else "")) from None
        j = json.loads(raw)
        self._token, self._exp = j["access_token"], self._clock() + int(j.get("expires_in", 3600))
        self._log("jeton obtenu")
        return self._token

    def _get(self, path, params=None, auth=True, _retry=True):
        url = f"{BASE}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
        h = {"Authorization": f"Bearer {self.token()}"} if auth else {}
        try:
            return self._http("GET", url, None, h)
        except urllib.error.HTTPError as e:
            self._log(f"GET {path} : HTTP {e.code}")
            # spécification : 401 = jeton manquant ou expiré ; wiki : jeton invalide = 403.
            # -> un seul nouveau jeton dans les deux cas, jamais en boucle (limite de jetons valides).
            if auth and e.code in (401, 403) and _retry:
                self._token, self._exp = None, 0
                self._log(f"HTTP {e.code} : nouveau jeton, une seule fois")
                return self._get(path, params, auth, _retry=False)
            code = _error_code(e)
            detail = {403: "accès refusé à cette opération (droits du compte ; répéter ne sert à rien)",
                      401: "jeton refusé même après renouvellement",
                      503: "routeur Autorouter occupé : réessayer plus tard (retryable)",
                      504: "calcul trop long côté Autorouter"}.get(e.code)
            raise AutorouterError(f"{path} : HTTP {e.code}" + (f" {code}" if code else "")
                                  + (f" – {detail}" if detail else "")) from None

    def modeldate(self):
        _, _, raw = self._get("/met/modeldate", auth=False)
        return json.loads(raw)

    def metartaf(self, icao):
        _, _, raw = self._get(f"/met/metartaf/{icao}")
        return json.loads(raw)

    def gramet(self, waypoints, departure_utc: dt.datetime, totaleet_s: int, altitude_ft: int, fmt="png"):
        """Renvoie (octets, métadonnées). Vérifie le type et la signature : jamais une page d'erreur
        HTML enregistrée sous une extension .png ou .pdf."""
        params = {"waypoints": " ".join(waypoints), "departuretime": int(departure_utc.timestamp()),
                  "totaleet": int(totaleet_s), "altitude": int(altitude_ft), "format": fmt}
        st, hdr, raw = self._get("/met/gramet", params)
        ctype = (hdr.get("Content-Type") or hdr.get("content-type") or "").lower()
        sig_ok = raw.startswith(PNG_SIG) if fmt == "png" else raw.startswith(PDF_SIG)
        if not sig_ok or "html" in ctype:
            raise AutorouterError(f"GRAMET invalide : type {ctype or '?'}, signature {'ok' if sig_ok else 'absente'}")
        meta = {"produit": "GRAMET", "statut": "reçu", "format": fmt, "parametres": params,
                "genere_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "sha256": hashlib.sha256(raw).hexdigest(), "taille": len(raw)}
        return raw, meta


def check_access(client):
    """Test d'accès en une minute, sans rien enregistrer : date des modèles (public), puis jeton.
    Renvoie des lignes lisibles ; ne contient jamais de secret."""
    out = []
    try:
        out.append(f"modeldate (public) : OK {client.modeldate()}")
    except Exception as e:  # noqa: BLE001
        out.append(f"modeldate (public) : échec {e}")
    try:
        client.token()
        out.append("jeton : OK – l'accès API est actif sur le compte")
    except AutorouterError as e:
        out.append(f"jeton : {e}")
    return out


def product_matrix(requested, results):
    """requested : noms de produits ; results : {nom: meta ou exception}. Statuts : reçu / échec /
    non disponible / demandé (sans réponse)."""
    out = []
    for p in requested:
        r = results.get(p)
        if r is None:
            out.append({"produit": p, "statut": "demandé, sans réponse"})
        elif isinstance(r, Exception):
            msg = str(r)
            out.append({"produit": p, "statut": "non disponible" if "404" in msg else "échec", "detail": msg})
        else:
            out.append({**r, "produit": p})
    return out


if __name__ == "__main__":
    import os
    import sys

    if "--test" in sys.argv:
        c = Client(os.environ.get("AUTOROUTER_EMAIL", "").strip(), os.environ.get("AUTOROUTER_PASSWORD", ""))
        lignes = check_access(c)
        for line in lignes:
            print(line)
        for line in c.journal:
            print("journal :", line)
        # croix rouge dans GitHub quand l'accès n'est pas actif (le verdict reste écrit ci-dessus)
        sys.exit(0 if any(line.startswith("jeton : OK") for line in lignes) else 1)
