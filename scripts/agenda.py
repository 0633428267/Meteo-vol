#!/usr/bin/env python3
"""
Déclenchement par l'agenda Google de JC (7/12/2026).

Toutes les 15 minutes, le workflow « agenda » lit l'agenda (adresse secrète iCal, secret GitHub
AGENDA_ICS_URL) et cherche les événements dont le titre commence par « VOL » :
    VOL LFPN-LFLP-LFLJ        début = décollage (heure de Paris), fin = fin de la période à couvrir
Il ne lance le téléchargement que si un vol tombe dans les HORIZON_H prochaines heures, et seulement :
  - si les données en place ne couvrent pas ce vol (fenêtre de log.json) ;
  - ou si le dernier téléchargement a plus de REFRESH_H heures (y compris après un refus du pare-feu) ;
  - et tant que le plafond de PLAFOND_24H requêtes Météo-France sur 24 h n'est pas atteint.
Aucune requête Météo-France ici : seulement la lecture de l'agenda et des journaux de la branche data.
Seuls les événements « VOL » sont affichés dans le journal ; le reste de l'agenda n'est jamais écrit.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sys
import urllib.request
import zoneinfo

PARIS = zoneinfo.ZoneInfo("Europe/Paris")
UTC = dt.timezone.utc
HORIZON_H = float(os.environ.get("HORIZON_H", 36))
REFRESH_H = float(os.environ.get("REFRESH_H", 6))
PLAFOND_24H = int(os.environ.get("PLAFOND_24H", 1500))
ROUTE_DEFAUT = "LFPN,LFLP,LFLJ"


# ------------------------------------------------------------------ lecture iCal (sans dépendance)
def _deplier(texte: str):
    lignes = []
    for ligne in texte.replace("\r\n", "\n").split("\n"):
        if ligne[:1] in (" ", "\t") and lignes:
            lignes[-1] += ligne[1:]
        else:
            lignes.append(ligne)
    return lignes


def _date(valeur: str, params: str):
    """Renvoie un datetime UTC, ou None pour un événement « journée entière »."""
    if "VALUE=DATE" in params.upper() and "T" not in valeur:
        return None
    v = valeur.strip()
    if v.endswith("Z"):
        return dt.datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    m = re.search(r"TZID=([^;:]+)", params)
    tz = zoneinfo.ZoneInfo(m.group(1)) if m else PARIS
    return dt.datetime.strptime(v[:15], "%Y%m%dT%H%M%S").replace(tzinfo=tz).astimezone(UTC)


def evenements(texte: str):
    evts, cur = [], None
    for ligne in _deplier(texte):
        if ligne == "BEGIN:VEVENT":
            cur = {}
        elif ligne == "END:VEVENT":
            if cur is not None:
                evts.append(cur)
            cur = None
        elif cur is not None and ":" in ligne:
            tete, valeur = ligne.split(":", 1)
            nom, _, params = tete.partition(";")
            nom = nom.upper()
            if nom in ("DTSTART", "DTEND"):
                cur[nom] = _date(valeur, params)
            elif nom in ("SUMMARY", "UID", "STATUS", "RRULE"):
                cur[nom] = valeur.replace("\\,", ",").replace("\\;", ";").strip()
    return evts


def vols(evts, now, horizon_h=HORIZON_H):
    """Événements « VOL … » à venir dans l'horizon (début > maintenant − 30 min), triés."""
    out = []
    for e in evts:
        titre = e.get("SUMMARY", "")
        if not titre.upper().startswith("VOL"):
            continue
        if e.get("STATUS", "").upper() == "CANCELLED" or "RRULE" in e:
            continue
        debut, fin = e.get("DTSTART"), e.get("DTEND")
        if debut is None:
            continue
        if not (now - dt.timedelta(minutes=30) <= debut <= now + dt.timedelta(hours=horizon_h)):
            continue
        duree = ((fin - debut).total_seconds() / 3600) if fin else 3.0
        codes = re.findall(r"\b[A-Z]{4}\b", titre.upper().replace("VOL", " ", 1))
        out.append({"titre": titre, "debut": debut, "duree_h": max(2.0, min(10.0, round(duree, 1))),
                    "codes": codes})
    return sorted(out, key=lambda v: v["debut"])


# ------------------------------------------------------------------ décision
def _codes_connus(chemin_points: str):
    try:
        return set(re.findall(r'"([A-Z]{4})"\s*:', open(chemin_points, encoding="utf-8").read()))
    except OSError:
        return set()


def route_de(vol, connus):
    codes = vol["codes"]
    if len(codes) >= 2 and (not connus or all(c in connus for c in codes)):
        return ",".join(codes), None
    note = (f"route « {'-'.join(codes) or '—'} » non reconnue : route par défaut {ROUTE_DEFAUT}"
            if codes else f"pas de route dans le titre : route par défaut {ROUTE_DEFAUT}")
    return ROUTE_DEFAUT, note


def _t(s):
    """« 2026-12-08T08:30Z » ou « 2026-12-07T09:46:24Z » -> datetime UTC."""
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def fenetre(vol):
    """Fenêtre téléchargée pour un vol : décollage − 1 h, fin + 1 h (même calcul que fetch_grids.fenetre_vol)."""
    return (vol["debut"] - dt.timedelta(hours=1),
            vol["debut"] + dt.timedelta(hours=vol["duree_h"] + 1))


def empreinte(debut, fin, cle):
    """Empreinte HMAC de la fenêtre : le dépôt public ne montre pas l'heure du vol (8/12/2026)."""
    msg = f"{debut:%Y-%m-%dT%H:%MZ}|{fin:%Y-%m-%dT%H:%MZ}".encode()
    return hmac.new(cle.encode(), msg, hashlib.sha256).hexdigest()[:20]


def decision(vol, log, historique, now, cle=None):
    """(lancer: bool, motif: str)."""
    debut, fin = fenetre(vol)
    # plafond sur 24 h
    total = 0
    for h in historique or []:
        t = _t(h.get("debut"))
        if t and now - t <= dt.timedelta(hours=24):
            total += int(h.get("total_requetes") or 0)
    if total >= PLAFOND_24H:
        return False, f"plafond atteint : {total} requêtes Météo-France sur 24 h (maximum {PLAFOND_24H})"
    if not log:
        return True, "aucune donnée en place"
    fen = log.get("fenetre_utc") or []
    dernier = _t(log.get("started_utc"))
    age_h = (now - dernier).total_seconds() / 3600 if dernier else 1e9
    if log.get("fenetre_empreinte") and cle:
        couvre = hmac.compare_digest(log["fenetre_empreinte"],
                                     empreinte(debut.astimezone(UTC), fin.astimezone(UTC), cle))
    else:
        couvre = (len(fen) == 2 and None not in (_t(fen[0]), _t(fen[1]))
                  and _t(fen[0]) <= debut and _t(fen[1]) >= fin)
    if not couvre:
        if age_h < 0.75:
            return False, f"téléchargement lancé il y a {age_h * 60:.0f} min : on attend son résultat"
        return True, "les données en place ne couvrent pas ce vol"
    if age_h >= REFRESH_H:
        return True, f"données du vol vieilles de {age_h:.1f} h (rafraîchissement toutes les {REFRESH_H:.0f} h)"
    return False, f"données du vol à jour (il y a {age_h:.1f} h) ; prochain rafraîchissement dans {REFRESH_H - age_h:.1f} h"


# ------------------------------------------------------------------ exécution
def _lire(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "meteo-vol-agenda"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 – adresse fournie par le secret
        return r.read().decode("utf-8", "replace")


def _json_data(repo, nom):
    try:
        return json.loads(_lire(f"https://raw.githubusercontent.com/{repo}/data/{nom}", 20))
    except Exception:  # noqa: BLE001 – absent = première fois
        return None


def _sortie(**kw):
    chemin = os.environ.get("GITHUB_OUTPUT")
    lignes = [f"{k}={v}" for k, v in kw.items()]
    if chemin:
        with open(chemin, "a", encoding="utf-8") as f:
            f.write("\n".join(lignes) + "\n")
    print("\n".join(lignes))


def main():
    url = os.environ.get("AGENDA_ICS_URL", "").strip()
    if not url:
        print("Secret AGENDA_ICS_URL absent : rien à lire.")
        _sortie(lancer="false")
        return 0
    now = dt.datetime.now(UTC)
    try:
        ics = _lire(url)
    except Exception as e:  # noqa: BLE001
        print(f"Agenda illisible : {type(e).__name__}")   # jamais l'adresse elle-même
        _sortie(lancer="false")
        return 0
    prochains = vols(evenements(ics), now)
    print(f"{now:%Y-%m-%d %H:%M}Z – vols dans les {HORIZON_H:.0f} h : {len(prochains)}")
    for v in prochains:
        print(f"  {v['titre']} – décollage {v['debut'].astimezone(PARIS):%d/%m %H:%M} (Paris), {v['duree_h']} h")
    if not prochains:
        _sortie(lancer="false")
        return 0
    vol = prochains[0]
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    lancer, motif = decision(vol, _json_data(repo, "log.json"), _json_data(repo, "log_historique.json"), now)
    route, note = route_de(vol, _codes_connus(os.path.join(os.path.dirname(__file__), "points.py")))
    if note:
        print("Note :", note)
    print(("LANCEMENT : " if lancer else "Pas de lancement : ") + motif)
    _sortie(lancer="true" if lancer else "false",
            depart=vol["debut"].astimezone(PARIS).strftime("%Y-%m-%d %H:%M"),
            duree_h=str(vol["duree_h"]), route=route)
    return 0


if __name__ == "__main__":
    sys.exit(main())
