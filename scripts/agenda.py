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
DEPART_DEFAUT = "LFPN"
_OUTILS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")


def _aerodromes():
    """Base OurAirports (tools/aerodromes.py, bibliothèque standard seulement) ou None."""
    try:
        sys.path.insert(0, _OUTILS)
        import aerodromes
        return aerodromes
    except Exception:  # noqa: BLE001
        return None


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
            elif nom in ("SUMMARY", "UID", "STATUS", "RRULE", "DESCRIPTION"):
                cur[nom] = (valeur.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
                            .replace("\\;", ";").strip())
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
        v = {"titre": titre, "debut": debut, "duree_h": max(2.0, min(10.0, round(duree, 1))), "codes": codes}
        desc = e.get("DESCRIPTION", "")
        if "FPL" in desc.upper():          # plan de vol collé dans la description (9/12/2026)
            v["plan"] = desc[desc.upper().index("(FPL") if "(FPL" in desc.upper() else desc.upper().index("FPL"):]
        out.append(v)
    return sorted(out, key=lambda v: v["debut"])


# ------------------------------------------------------------------ décision
class _Connus:
    """Codes connus : terrains habituels + tout aérodrome OACI de la base OurAirports (9/12/2026)."""

    def __init__(self, habituels, base=None):
        self.habituels, self.base = set(habituels), base

    def __contains__(self, code):
        return code in self.habituels or bool(self.base and self.base.aerodrome(code))

    def __bool__(self):
        return bool(self.habituels or self.base)


def _codes_connus(chemin_points: str):
    try:
        habituels = set(re.findall(r'"([A-Z]{4})"\s*:', open(chemin_points, encoding="utf-8").read()))
    except OSError:
        habituels = set()
    return _Connus(habituels, _aerodromes())


def _villes(titre, base):
    """« VOL Tours » ou « VOL Toussus-Tours » : villes reconnues -> codes OACI (premier aérodrome)."""
    if not base:
        return []
    mots = [m for m in re.split(r"[\s\-–>/,]+", titre) if len(m) >= 3 and m.upper() != "VOL"]
    codes = []
    for m in mots:
        c = base.par_ville(m, n=1)
        if c and c[0] not in codes:
            codes.append(c[0])
    return codes


def route_de(vol, connus):
    if vol.get("plan"):                    # plan de vol de la description : il prime sur le titre
        try:
            sys.path.insert(0, _OUTILS)
            import plan_vol
            return plan_vol.analyser(vol["plan"])["route"], None
        except Exception as e:  # noqa: BLE001
            vol = dict(vol, note_plan=f"plan de vol illisible ({type(e).__name__}), titre utilisé")
    codes = vol["codes"]
    if len(codes) < 2:
        villes = _villes(vol.get("titre", ""), getattr(connus, "base", None))
        codes = [c for c in codes if c not in villes and (not connus or c in connus)] + villes
        if len(codes) == 1:
            codes = [DEPART_DEFAUT] + codes  # « VOL Tours » : départ de Toussus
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
    """Écrit les sorties du job sans les afficher (le journal est public)."""
    chemin = os.environ.get("GITHUB_OUTPUT")
    if chemin:
        with open(chemin, "a", encoding="utf-8") as f:
            f.write("".join(f"{k}={v}\n" for k, v in kw.items()))


def _masquer(*valeurs):
    """Demande à GitHub de remplacer ces textes par *** dans tout le reste du journal du job."""
    for v in valeurs:
        if v:
            print(f"::add-mask::{v}", flush=True)


def prochain_vol(url, now=None):
    now = now or dt.datetime.now(UTC)
    vs = vols(evenements(_lire(url)), now)
    return vs[0] if vs else None


def ecrire_env(vol, route, cle=None):
    """Mode --env : fixe VOL_DEPART, VOL_DUREE_H et ROUTE pour les étapes suivantes du job, masqués."""
    depart = vol["debut"].astimezone(PARIS).strftime("%Y-%m-%d %H:%M")
    d, f = fenetre(vol)
    du, fu = d.astimezone(UTC), f.astimezone(UTC)
    _masquer(depart, route, route.replace(",", " "), route.replace(",", "-"), vol.get("titre"),
             *[j for j in route.split(",") if j not in ("LFPN", "LFLP", "LFLJ")],
             f"{du:%Y-%m-%dT%H:%MZ}", f"{fu:%Y-%m-%dT%H:%MZ}",
             vol["debut"].astimezone(PARIS).strftime("%H:%M"), vol["debut"].astimezone(UTC).strftime("%H:%MZ"))
    chemin = os.environ.get("GITHUB_ENV")
    lignes = [f"VOL_DEPART={depart}", f"VOL_DUREE_H={vol['duree_h']}", f"ROUTE={route}"]
    if cle:
        lignes.append(f"FENETRE_EMPREINTE={empreinte(du, fu, cle)}")
    if chemin:
        with open(chemin, "a", encoding="utf-8") as f_:
            f_.write("\n".join(lignes) + "\n")
    print("Fenêtre du vol fixée depuis l'agenda (détails masqués dans le journal public).")


def main():
    url = os.environ.get("AGENDA_ICS_URL", "").strip()
    cle = url or None                           # sert aussi de clé à l'empreinte de la fenêtre
    mode_env = "--env" in sys.argv
    if mode_env and os.environ.get("IN_DEPART", "").strip():
        # lancement manuel : on prend ce que JC a saisi
        dep = dt.datetime.strptime(os.environ["IN_DEPART"].strip()[:16].replace("T", " "), "%Y-%m-%d %H:%M")
        vol = {"debut": dep.replace(tzinfo=PARIS), "duree_h": float(os.environ.get("IN_DUREE_H") or 3),
               "codes": re.findall(r"[A-Z]{4}", (os.environ.get("IN_ROUTE") or ROUTE_DEFAUT).upper())}
        route, _ = route_de(vol, _codes_connus(os.path.join(os.path.dirname(__file__), "points.py")))
        ecrire_env(vol, route, cle)
        return 0
    if not url:
        print("Secret AGENDA_ICS_URL absent : rien à lire.")
        _sortie(lancer="false")
        return 0 if not mode_env else 1
    now = dt.datetime.now(UTC)
    try:
        prochains = vols(evenements(_lire(url)), now)
    except Exception as e:  # noqa: BLE001
        print(f"Agenda illisible : {type(e).__name__}")   # jamais l'adresse elle-même
        _sortie(lancer="false")
        return 0 if not mode_env else 1
    print(f"Vols dans les {HORIZON_H:.0f} prochaines heures : {len(prochains)}")
    if not prochains:
        _sortie(lancer="false")
        if mode_env:
            print("Aucun vol dans l'agenda : rien à télécharger pour un vol.")
            return 1
        return 0
    vol = prochains[0]
    route, note = route_de(vol, _codes_connus(os.path.join(os.path.dirname(__file__), "points.py")))
    if mode_env:
        ecrire_env(vol, route, cle)
        return 0
    if note:
        print("Note : route du titre non reconnue, route par défaut utilisée.")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    lancer, motif = decision(vol, _json_data(repo, "log.json"), _json_data(repo, "log_historique.json"), now, cle)
    print(("LANCEMENT : " if lancer else "Pas de lancement : ") + motif)
    _sortie(lancer="true" if lancer else "false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
