"""
Client Autorouter (backlog B6, audit 3.12) : jeton, date des modèles, METAR/TAF, GRAMET.

ÉTAT : testé uniquement sur maquette (tests/test_autorouter.py). Aucun appel réel authentifié n'a été
exécuté : l'accès API doit d'abord être activé par le support Autorouter, et les identifiants vont dans
les secrets GitHub AUTOROUTER_EMAIL / AUTOROUTER_PASSWORD, jamais dans le code ni les journaux.
Seul /met/modeldate a répondu sans compte (6/12/2026, via WebFetch).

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
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": self._email,
                                       "client_secret": self._password}).encode()
        try:
            st, _, raw = self._http("POST", f"{BASE}/oauth2/token", body,
                                    {"Content-Type": "application/x-www-form-urlencoded"})
        except urllib.error.HTTPError as e:
            self._log(f"jeton refusé : HTTP {e.code}")
            raise AutorouterError(f"authentification refusée (HTTP {e.code})") from None
        j = json.loads(raw)
        self._token, self._exp = j["access_token"], self._clock() + int(j.get("expires_in", 3600))
        self._log("jeton obtenu")
        return self._token

    def _get(self, path, params=None, auth=True):
        url = f"{BASE}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
        h = {"Authorization": f"Bearer {self.token()}"} if auth else {}
        try:
            return self._http("GET", url, None, h)
        except urllib.error.HTTPError as e:
            self._log(f"GET {path} : HTTP {e.code}")
            raise AutorouterError(f"{path} : HTTP {e.code}") from None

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
