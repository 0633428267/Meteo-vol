"""
Jeton Météo-France robuste et diagnostiqué (correctif du 7/12/2026).

Constat : depuis le 7/12 au matin, chaque demande de jeton faite par meteole échoue avec
« Expecting value: line 1 column 1 » : le portail renvoie autre chose que du JSON (page HTML, réponse
vide…). meteole ne regarde ni le code HTTP ni le contenu, et n'envoie pas « grant_type=client_credentials »,
pourtant prévu par la norme OAuth2 (ligne commentée dans meteole 0.2.8).

Ce module :
  1. essaie la demande standard (avec grant_type), puis celle de meteole (sans) ;
  2. réessaie avec une attente croissante ;
  3. note pour chaque essai le code HTTP, le type de contenu, la taille et le début de la réponse,
     sans jamais écrire la clé ni le jeton ;
  4. remplace _get_token de meteole pour que les renouvellements suivent la même voie.
"""
from __future__ import annotations

import time

TOKEN_URL = "https://portail-api.meteofrance.fr/token"


class PortailBloque(RuntimeError):
    """Le pare-feu de Météo-France rejette nos demandes (« Request Rejected »).
    On s'arrête tout de suite : réessayer ne ferait qu'aggraver le blocage (correctif du 7/12, 10h45)."""
    fatal = True


VARIANTES = (("avec grant_type=client_credentials", {"grant_type": "client_credentials"}),
             ("sans grant_type (méthode meteole)", None))


def _excerpt(text: str, secret: str) -> str:
    t = (text or "")[:420]   # assez long pour garder le « support ID » du pare-feu Météo-France
    if secret:
        t = t.replace(secret, "***")
    return " ".join(t.split())


def get_token(app_id: str, post=None, tries: int = 3, wait_s: float = 20.0, sleep=time.sleep, journal=None):
    """Renvoie le jeton ; lève RuntimeError avec un diagnostic lisible si tout échoue.
    journal : liste où ajouter un dict par essai (code HTTP, type, taille, début de réponse)."""
    if post is None:
        import requests
        post = requests.post
    journal = journal if journal is not None else []
    if not app_id:
        journal.append({"essai": "—", "erreur": "secret METEOFRANCE_APPLICATION_ID vide ou absent"})
        raise RuntimeError("secret METEOFRANCE_APPLICATION_ID vide ou absent")
    for k in range(1, tries + 1):
        for label, data in VARIANTES:
            entry = {"tentative": k, "essai": label}
            try:
                r = post(TOKEN_URL, headers={"Authorization": "Basic " + app_id}, data=data, timeout=20)
                entry.update(http=r.status_code, type=r.headers.get("Content-Type", ""), taille=len(r.content or b""))
                try:
                    tok = r.json().get("access_token")
                except ValueError:
                    tok = None
                if tok:
                    entry["resultat"] = "jeton reçu"
                    journal.append(entry)
                    return tok
                entry["debut_reponse"] = _excerpt(getattr(r, "text", ""), app_id)
                if "Request Rejected" in (getattr(r, "text", "") or ""):
                    entry["resultat"] = "pare-feu : arrêt immédiat, aucun autre essai"
                    journal.append(entry)
                    raise PortailBloque("pare-feu Météo-France (Request Rejected) : " + entry["debut_reponse"])
            except PortailBloque:
                raise
            except Exception as e:  # noqa: BLE001 – réseau, délai, TLS : on note et on continue
                entry["erreur"] = f"{type(e).__name__}: {str(e)[:200]}"
            journal.append(entry)
        if k < tries:
            sleep(wait_s * k)
    raise RuntimeError("jeton Météo-France refusé : " + resume(journal))


def resume(journal) -> str:
    """Une ligne lisible par essai, pour le journal et pour le brief."""
    out = []
    for e in journal:
        if "erreur" in e:
            out.append(f"{e.get('essai')} : {e['erreur']}")
        else:
            out.append(f"{e.get('essai')} : HTTP {e.get('http')} {e.get('type', '')} {e.get('taille', 0)} octets"
                       + (f" « {e['debut_reponse']} »" if e.get("debut_reponse") else ""))
    return " | ".join(out[-4:])


def patch_meteole(app_id: str, journal: list):
    """Fait passer les demandes de jeton de meteole par get_token (y compris les renouvellements)."""
    import meteole.clients as mc

    def _get_token(self):
        if self._token_expired is False and self._token is not None:
            return self._token
        return get_token(app_id, journal=journal)

    mc.MeteoFranceClient._get_token = _get_token
