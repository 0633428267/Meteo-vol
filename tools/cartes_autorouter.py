#!/usr/bin/env python3
"""
Cartes du bot autorouter pour le brief (9/12/2026) : lit le dernier lancement publié sur la branche
« telegram » du dépôt (journal.json + images) et télécharge les fichiers reçus.

    python3 cartes_autorouter.py --repo 0633428267/Meteo-vol --dest cartes      -> cartes/cartes.json + images

Chaque carte : libelle (GRAMET, TEMSIFRANCE, METAR_TAF_depart, WEBCAM_arrivee…), fichier local ou texte,
heure de réception UTC. Une réponse sans fichier pour une webcam (erreur, « no webcam ») signifie qu'il faut
prendre les webcams de la branche « webcams » (méthode Windy), qui tournent de toute façon.
Ce module ne décrit aucune image : le brief n'en parle que si elle a été ouverte et lue.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request

RAW = "https://raw.githubusercontent.com/{repo}/telegram/{chemin}"


def _get(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def lancement(journal, indice=0):
    """Le lancement voulu du journal (0 = le plus récent)."""
    return journal[indice] if journal and len(journal) > indice else None


def cartes(lanc):
    """Liste à plat des réponses d'un lancement : une entrée par fichier ou par texte."""
    out = []
    for e in (lanc or {}).get("commandes", []):
        lib = e.get("libelle") or e.get("commande", "?")
        for r in e.get("reponses", []):
            out.append({"libelle": lib, "recu_utc": r.get("recu_utc"), "fichier": r.get("fichier"),
                        "texte": r.get("texte", "")})
        if not e.get("reponses"):
            out.append({"libelle": lib, "recu_utc": None, "fichier": None, "texte": "aucune réponse du bot"})
    return out


def webcams_bot_utiles(liste):
    """True si le bot a renvoyé au moins une image de webcam ; sinon, prendre la branche « webcams »."""
    return any(c["libelle"].startswith("WEBCAM") and c.get("fichier") for c in liste)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--dest", default="cartes")
    ap.add_argument("--indice", type=int, default=0, help="0 = dernier lancement")
    a = ap.parse_args(argv)
    os.makedirs(a.dest, exist_ok=True)
    journal = json.loads(_get(RAW.format(repo=a.repo, chemin="journal.json")))
    lanc = lancement(journal, a.indice)
    liste = cartes(lanc)
    for c in liste:
        if c.get("fichier"):
            local = os.path.join(a.dest, os.path.basename(c["fichier"]))
            try:
                with open(local, "wb") as f:
                    f.write(_get(RAW.format(repo=a.repo, chemin=urllib.parse.quote(c["fichier"]))))
                c["local"] = local
            except Exception as e:  # noqa: BLE001
                c["erreur"] = type(e).__name__
    res = {"lancement_utc": (lanc or {}).get("lancement_utc"), "vol": (lanc or {}).get("vol"),
           "webcams_bot_utiles": webcams_bot_utiles(liste), "cartes": liste}
    json.dump(res, open(os.path.join(a.dest, "cartes.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Lancement {res['lancement_utc']} : {len(liste)} réponses, "
          f"{sum(1 for c in liste if c.get('local'))} fichiers téléchargés ; webcams du bot "
          f"{'utilisables' if res['webcams_bot_utiles'] else 'absentes : prendre la branche webcams'}.")
    for c in liste:
        print(f"  {c['libelle']:<20} {c.get('recu_utc') or '':<26} {c.get('local') or c['texte'][:70]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
