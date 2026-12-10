#!/usr/bin/env python3
"""
Client Telegram de JC pour interroger @autorouter_bot (GRAMET, TEMSI…) depuis GitHub Actions (8/12/2026).

Un bot Telegram ne peut pas parler à un autre bot : ce script se connecte donc avec le compte Telegram
de JC (bibliothèque Telethon), avec son accord.

Trois modes :
  code   : demande à Telegram un code de connexion (reçu dans l'appli Telegram ou par SMS).
  login  : termine la connexion avec ce code (et le mot de passe à deux étapes s'il existe).
  fetch  : envoie les commandes à @autorouter_bot et récupère les réponses (images, PDF, texte). Sans
           commandes imposées : TEMSI, SIGWX, SIGMET, GRAMET du vol (agenda ou saisie : ROUTE et VOL_DEPART
           fixés et masqués par agenda.py --env), METAR/TAF et webcams des terrains. Le journal public ne
           montre que des libellés génériques (GRAMET, METAR_TAF_depart…), jamais la route ni l'heure.

Secrets GitHub (jamais écrits dans le journal) :
  TELEGRAM_API_ID, TELEGRAM_API_HASH  (my.telegram.org → API development tools)
  TELEGRAM_PHONE                      numéro au format international, ex. +33612345678
  TELEGRAM_SESSION_KEY                phrase secrète longue choisie par JC : chiffre la session
  TELEGRAM_PASSWORD                   facultatif : mot de passe de la validation en deux étapes
La session (qui donne accès au compte) n'est stockée que chiffrée (Fernet / AES-128 + HMAC), dans le
fichier session.enc de la branche « telegram ». Le dépôt étant public, rien d'autre n'en sort.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import json
import os
import re
import sys
import zoneinfo

BOT = os.environ.get("AUTOROUTER_BOT", "autorouter_bot")
OUT = os.environ.get("TG_DIR", "tg")
SESSION_FILE = os.path.join(OUT, "session.enc")
JOURNAL = os.path.join(OUT, "journal.json")
PARIS = zoneinfo.ZoneInfo("Europe/Paris")
UTC = dt.timezone.utc


# ------------------------------------------------------------------ chiffrement de la session
def _fernet(passphrase: str):
    from cryptography.fernet import Fernet
    if not passphrase or len(passphrase) < 12:
        raise SystemExit("TELEGRAM_SESSION_KEY absente ou trop courte (12 caractères minimum)")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(passphrase.encode()).digest()))


def chiffrer(data: dict, passphrase: str) -> bytes:
    return _fernet(passphrase).encrypt(json.dumps(data).encode())


def dechiffrer(blob: bytes, passphrase: str) -> dict:
    return json.loads(_fernet(passphrase).decrypt(blob).decode())


def _lire_session(passphrase):
    if not os.path.exists(SESSION_FILE):
        return {}
    with open(SESSION_FILE, "rb") as f:
        return dechiffrer(f.read(), passphrase)


def _ecrire_session(data, passphrase):
    os.makedirs(OUT, exist_ok=True)
    with open(SESSION_FILE, "wb") as f:
        f.write(chiffrer(data, passphrase))


# ------------------------------------------------------------------ commandes autorouter
def commande_gramet(route: str, depart_local: str | None, duree_min: int, now: dt.datetime | None = None):
    """GRAMET DEPn EETm LFPN LFLP LFLJ : options AVANT les points (aide du bot, 9/12/2026 :
    « GRAMET [option1] [option2] waypoint1 [waypoint2] ») ; départ en heures à partir de maintenant,
    durée en minutes (60 par défaut). Placées après les points, elles sont ignorées sans message d'erreur."""
    pts = " ".join(re.findall(r"[A-Z]{4}", route.upper()))
    opts = []
    if depart_local:
        now = now or dt.datetime.now(UTC)
        t = dt.datetime.strptime(depart_local.strip()[:16].replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=PARIS)
        opts.append(f"DEP{max(0, round((t - now).total_seconds() / 3600))}")
    if duree_min:
        opts.append(f"EET{int(duree_min)}")
    return " ".join(["GRAMET", *opts, pts])


# Cartes demandées à chaque briefing (commandes du bot autorouter, 9/12/2026) : TEMSI France et Europe,
# temps significatif, SIGMET ; puis le GRAMET de la route, les METAR/TAF des terrains de la route (le bot
# répond à un code OACI seul par le METAR et le TAF) et leurs webcams. Si le bot n'a pas de webcam (erreur ou
# rien), le brief prend celles de la branche « webcams » (méthode Windy), qui tournent de toute façon.
CARTES_DEFAUT = ["TEMSIFRANCE", "TEMSI", "SIGWX", "SIGMET"]
GS_DEFAUT_KT = 130
CONNUS = {"LFPN": (48.751, 2.106), "LFLP": (45.931, 6.106), "LFLJ": (45.397, 6.635), "LFPO": (48.723, 2.379)}


def route_du_vol(env) -> str:
    """Route du vol : ROUTE (agenda ou saisie, fixée et masquée par agenda.py --env), sinon TG_ROUTE."""
    return (env.get("ROUTE") or env.get("TG_ROUTE") or "LFPN LFLP LFLJ").replace(",", " ")


def _coord(code):
    if code in CONNUS:
        return CONNUS[code]
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
        import aerodromes as AD
        p = AD.point(code)
        return (p[0], p[1]) if p else None
    except Exception:  # noqa: BLE001
        return None


def eet_min(route: str, gs_kt: float = GS_DEFAUT_KT):
    """Durée estimée du vol en minutes : distance orthodromique des points OACI / vitesse sol (130 kt par
    défaut, hypothèse de planification). None si un point est inconnu."""
    import math
    pts = [_coord(c) for c in re.findall(r"\b[A-Z]{4}\b", route.upper())]
    if len(pts) < 2 or any(p is None for p in pts):
        return None
    nm = 0.0
    for (la1, lo1), (la2, lo2) in zip(pts[:-1], pts[1:]):
        a, b, c, d = map(math.radians, (la1, lo1, la2, lo2))
        nm += 2 * math.asin(math.sqrt(math.sin((c - a) / 2) ** 2 + math.cos(a) * math.cos(c)
                                      * math.sin((d - b) / 2) ** 2)) * 3440.065
    return max(10, round(nm / gs_kt * 60))


def liste_commandes(env) -> list[str]:
    brut = (env.get("TG_COMMANDES") or "").strip()
    if brut:
        return [c.strip() for c in brut.split(";") if c.strip()]
    cmds = list(CARTES_DEFAUT)
    route = route_du_vol(env)
    duree = (env.get("TG_DUREE_MIN") or "").strip()
    duree = int(float(duree)) if duree else (eet_min(route) or 60)
    # GRAMET ICON (DWD ICON-EU, ICON Global hors domaine) : « icon » en DERNIER mot de la commande. Vérifié le
    # 10/12/2026 : « GRAMET DEP18 EET60 LFPN LFPM LFPN icon » -> « DWD Icon EU RefTime 2026-12-10 12:00Z » ; placé en
    # premier (« GRAMET icon DEP18 ... »), le bot ignore tout et rend un GRAMET GFS pour l'heure actuelle, sans erreur.
    gramet = commande_gramet(route, env.get("VOL_DEPART") or env.get("TG_DEPART") or None, duree)
    cmds += [gramet, gramet + " icon"]                # GFS puis DWD ICON (« icon » en DERNIER mot)
    codes = re.findall(r"\b[A-Z]{4}\b", route.upper())
    terrains = list(dict.fromkeys(codes))[:4]          # départ, escales, arrivée (4 au plus)
    cmds += terrains + [f"WEBCAM {c}" for c in terrains]
    return cmds


def libelle(cmd: str, route: str = "") -> str:
    """Nom générique d'une commande pour le journal public et les fichiers : jamais la route ni l'heure."""
    codes = re.findall(r"\b[A-Z]{4}\b", route.upper())
    t = cmd.strip().upper().split()
    if not t:
        return "VIDE"

    def role(c):
        if codes and c == codes[0]:
            return "depart"
        if len(codes) >= 3 and codes[-1] == codes[0] and c == codes[len(codes) // 2]:
            return "destination"          # aller-retour (LFPN LFPM LFPN), 10/12/2026
        if codes and c == codes[-1]:
            return "arrivee"
        return "etape" if c in codes else "terrain"
    if len(t) == 1 and re.fullmatch(r"[A-Z]{4}", t[0]) and t[0] not in ("HELP", "NEAR"):
        return f"METAR_TAF_{role(t[0])}"
    if t[0] == "WEBCAM" and len(t) > 1:
        return f"WEBCAM_{role(t[1])}"
    if t[0] == "GRAMET" and t[-1] == "ICON":
        return "GRAMET_ICON"
    return re.sub(r"[^A-Z0-9]+", "_", t[0])[:20]


def menage(dossier, garder_h=48, now=None):
    """Supprime les images de plus de 48 h (nom « AAAAMMJJTHHMMZ_… ») pour que la branche ne grossisse pas."""
    now = now or dt.datetime.now(UTC)
    for nom in os.listdir(dossier) if os.path.isdir(dossier) else []:
        m = re.match(r"(\d{8}T\d{4}Z)_", nom)
        if m and now - dt.datetime.strptime(m[1], "%Y%m%dT%H%MZ").replace(tzinfo=UTC) > dt.timedelta(hours=garder_h):
            os.remove(os.path.join(dossier, nom))


# ------------------------------------------------------------------ Telegram
def _client(session_str=""):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    api_id = int(os.environ["TELEGRAM_API_ID"])
    return TelegramClient(StringSession(session_str), api_id, os.environ["TELEGRAM_API_HASH"])


CANAUX = {  # où Telegram dit avoir envoyé le code (auth.SentCode.type)
    "SentCodeTypeApp": "message dans l'appli Telegram, conversation « Telegram » (coche bleue)",
    "SentCodeTypeSms": "SMS",
    "SentCodeTypeSmsWord": "SMS (un mot à saisir)",
    "SentCodeTypeSmsPhrase": "SMS (une phrase à saisir)",
    "SentCodeTypeCall": "appel vocal",
    "SentCodeTypeFlashCall": "appel manqué (le code = fin du numéro appelant)",
    "SentCodeTypeMissedCall": "appel manqué (le code = fin du numéro appelant)",
    "SentCodeTypeEmailCode": "e-mail de connexion configuré dans Telegram",
    "SentCodeTypeSetUpEmailRequired": "rien : Telegram exige d'abord une adresse e-mail de connexion",
    "SentCodeTypeFragmentSms": "SMS via Fragment (numéro anonyme)",
    "SentCodeTypeFirebaseSms": "SMS vérifié par Google/Apple, réservé aux applis officielles",
}


def decrire_envoi(r) -> dict:
    """Ce que Telegram a répondu à la demande de code, sans le code ni le hash (pour etat.json)."""
    out = {"reponse": type(r).__name__}
    t = getattr(r, "type", None)
    if t is not None:
        out["canal"] = type(t).__name__
        out["canal_texte"] = CANAUX.get(type(t).__name__, type(t).__name__)
        if getattr(t, "length", None):
            out["longueur_code"] = t.length
        if getattr(t, "email_pattern", None):
            out["email_masque"] = t.email_pattern
    nt = getattr(r, "next_type", None)
    if nt is not None:
        out["canal_suivant"] = type(nt).__name__
    if getattr(r, "timeout", None):
        out["renvoi_possible_apres_s"] = r.timeout
    if type(r).__name__ == "SentCodePaymentRequired":
        out["canal_texte"] = "Telegram demande un paiement (Premium) pour envoyer le code par SMS"
    return out


async def mode_code(passphrase):
    c = _client()
    await c.connect()
    r = await c.send_code_request(os.environ["TELEGRAM_PHONE"])
    info = decrire_envoi(r)
    _ecrire_session({"session": c.session.save(), "phone_code_hash": r.phone_code_hash,
                     "etape": "code envoyé", "quand": dt.datetime.now(UTC).isoformat()}, passphrase)
    await c.disconnect()
    print(f"Code demandé ; Telegram dit l'avoir envoyé par : {info.get('canal_texte', '?')}.")
    return info


async def mode_renvoi(passphrase):
    """Comme « Je n'ai pas reçu le code » dans l'appli : Telegram renvoie le code par le canal suivant."""
    from telethon import functions
    st = _lire_session(passphrase)
    if not st.get("phone_code_hash"):
        raise SystemExit("Lance d'abord le mode « code ».")
    c = _client(st["session"])
    await c.connect()
    r = await c(functions.auth.ResendCodeRequest(os.environ["TELEGRAM_PHONE"], st["phone_code_hash"]))
    info = decrire_envoi(r)
    _ecrire_session(dict(st, phone_code_hash=r.phone_code_hash or st["phone_code_hash"], etape="code renvoyé",
                         quand=dt.datetime.now(UTC).isoformat()), passphrase)
    await c.disconnect()
    print(f"Code renvoyé ; Telegram dit l'avoir envoyé par : {info.get('canal_texte', '?')}.")
    return info


async def mode_login(passphrase, code):
    from telethon.errors import SessionPasswordNeededError
    st = _lire_session(passphrase)
    if not st.get("phone_code_hash"):
        raise SystemExit("Lance d'abord le mode « code ».")
    c = _client(st["session"])
    await c.connect()
    try:
        await c.sign_in(phone=os.environ["TELEGRAM_PHONE"], code=code.strip(), phone_code_hash=st["phone_code_hash"])
    except SessionPasswordNeededError:
        pw = os.environ.get("TELEGRAM_PASSWORD")
        if not pw:
            raise SystemExit("Ton compte a la validation en deux étapes : ajoute le secret TELEGRAM_PASSWORD, "
                             "puis refais « code » et « login ».")
        await c.sign_in(password=pw)
    moi = await c.get_me()
    _ecrire_session({"session": c.session.save(), "etape": "connecté",
                     "quand": dt.datetime.now(UTC).isoformat()}, passphrase)
    await c.disconnect()
    print(f"Connecté au compte Telegram de {moi.first_name or 'JC'}. Session chiffrée enregistrée.")


async def _reponses(c, apres_id, attente_max=150, silence=25):
    """Attend les messages du bot postérieurs à apres_id : s'arrête après « silence » secondes sans nouveau
    message, une fois au moins une réponse reçue."""
    vus, debut, dernier = {}, asyncio.get_event_loop().time(), None
    while True:
        async for m in c.iter_messages(BOT, min_id=apres_id, limit=20):
            if not m.out and m.id not in vus:
                vus[m.id] = m
                dernier = asyncio.get_event_loop().time()
        t = asyncio.get_event_loop().time()
        if vus and dernier and t - dernier > silence:
            break
        if t - debut > attente_max:
            break
        await asyncio.sleep(3)
    return [vus[k] for k in sorted(vus)]


async def mode_fetch(passphrase, commandes):
    st = _lire_session(passphrase)
    if st.get("etape") != "connecté":
        raise SystemExit("Pas de session connectée : fais d'abord les modes « code » puis « login ».")
    c = _client(st["session"])
    await c.connect()
    if not await c.is_user_authorized():
        raise SystemExit("Session refusée par Telegram (déconnectée ?) : refais « code » puis « login ».")
    journal = []
    menage(OUT)
    stamp = dt.datetime.now(UTC).strftime("%Y%m%dT%H%MZ")
    route = route_du_vol(os.environ)
    manuel = bool((os.environ.get("TG_COMMANDES") or "").strip())
    for i, cmd in enumerate(commandes, 1):
        lib = libelle(cmd, route)
        envoi = await c.send_message(BOT, cmd)
        print(f"→ {i}/{len(commandes)} {lib}", flush=True)     # jamais la commande : route et heure du vol
        msgs = await _reponses(c, envoi.id)
        entree = {"libelle": lib, "envoye_utc": envoi.date.astimezone(UTC).isoformat(), "reponses": []}
        if manuel:
            entree["commande"] = cmd
        for k, m in enumerate(msgs, 1):
            r = {"recu_utc": m.date.astimezone(UTC).isoformat(), "texte": (m.message or "")[:1500]}
            if m.media:
                base = os.path.join(OUT, f"{stamp}_{i:02d}_{lib}_{k}")
                chemin = await c.download_media(m, file=base)
                r["fichier"] = os.path.relpath(chemin, OUT) if chemin else None
            entree["reponses"].append(r)
            print(f"   ← {'fichier ' + os.path.splitext(r['fichier'])[1] if r.get('fichier') else 'texte'}"
                  f" ({len(r['texte'])} caractères)", flush=True)
        if not msgs:
            print("   ← aucune réponse du bot", flush=True)
        journal.append(entree)
    # session renouvelée (Telegram peut faire évoluer les clés)
    _ecrire_session({"session": c.session.save(), "etape": "connecté",
                     "quand": dt.datetime.now(UTC).isoformat()}, passphrase)
    await c.disconnect()
    ancien = []
    if os.path.exists(JOURNAL):
        try:
            ancien = json.load(open(JOURNAL, encoding="utf-8"))
        except ValueError:
            ancien = []
    ancien.insert(0, {"lancement_utc": dt.datetime.now(UTC).isoformat(), "vol": os.environ.get("FENETRE_EMPREINTE"),
                      "commandes": journal})
    json.dump(ancien[:30], open(JOURNAL, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def main():
    mode = (os.environ.get("TG_MODE") or "fetch").strip()
    passphrase = os.environ.get("TELEGRAM_SESSION_KEY", "")
    for nom in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_PHONE"):
        if not os.environ.get(nom):
            raise SystemExit(f"Secret GitHub {nom} absent")
    os.makedirs(OUT, exist_ok=True)
    etat = {"mode": mode, "quand": dt.datetime.now(UTC).isoformat(timespec="seconds")}
    try:
        if mode == "code":
            etat.update(asyncio.run(mode_code(passphrase)) or {})
        elif mode == "renvoi":
            etat.update(asyncio.run(mode_renvoi(passphrase)) or {})
        elif mode == "login":
            code = re.sub(r"\D", "", os.environ.get("TG_CODE", ""))   # « 12 345 » ou « 12-345 » -> 12345
            etat["code_recu"] = f"{len(code)} chiffres" if code else "vide"
            if not code:
                raise SystemExit("Indique le code reçu dans le champ « code ».")
            asyncio.run(mode_login(passphrase, code))
        else:
            asyncio.run(mode_fetch(passphrase, liste_commandes(os.environ)))
        etat["resultat"] = "ok"
    except BaseException as e:  # noqa: BLE001 - on note la cause (sans secret) pour Claude, puis on échoue
        etat.update(resultat="erreur", erreur=type(e).__name__, message=str(e)[:300])
        print(f"::error::{type(e).__name__}: {str(e)[:300]}", flush=True)
        raise
    finally:
        with open(os.path.join(OUT, "etat.json"), "w", encoding="utf-8") as f:   # publié sur la branche telegram
            json.dump(etat, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
