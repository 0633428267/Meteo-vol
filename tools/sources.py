#!/usr/bin/env python3
"""
Fraîcheur et validité des données du dépôt pour un brief donné.

Pour chaque source : run (initialisation), heure de récupération, âge au moment
du brief, période couverte, couverture de l'heure du vol, prochaine mise à jour
attendue. La validité du brief = la plus proche mise à jour attendue des modèles
décisifs (AROME, ICON-CH1, AROME-PI le jour J).

Exemple :
  python tools/sources.py --repo UTILISATEUR/meteo-vol --vol 2026-12-12T09:30Z,2026-12-12T13:30Z
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.request

UTC = dt.timezone.utc

# Calendrier du dépôt (cron GitHub, UTC) et durée de traitement typique : à ajuster si le workflow change.
CRON_MF = ([h for h in range(0, 24, 3)], 17)
CRON_PI = (list(range(5, 21)), 47)
CRON_CH = ([2, 8, 14, 20], 40)

SOURCES = [
    # clé manifest, sous-clé, libellé, âge normal max du run (h), crons qui le rafraîchissent, traitement (min), décisif
    # L'âge normal max tient compte du cycle du modèle, de son délai de publication et du calendrier du dépôt.
    ("arome", None, "AROME 0,025° – Météo-France", 8, [CRON_MF], 60, True),
    ("aromepi", None, "AROME-PI 0,01° – Météo-France (0-6 h)", 3, [CRON_MF, CRON_PI], 20, "jourJ"),
    ("arpege", None, "ARPEGE 0,1° – Météo-France", 14, [CRON_MF], 60, "tendance"),
    ("icon_ch1", None, "ICON-CH1 1 km – MétéoSuisse", 10, [CRON_CH], 90, True),
    ("openmeteo", "icon_d2", "ICON-D2 2 km – DWD via Open-Meteo", 10, [CRON_CH], 10, False),
    ("openmeteo", "icon_eu", "ICON-EU 7 km – DWD via Open-Meteo", 10, [CRON_CH], 10, False),
    ("openmeteo", "ecmwf", "ECMWF IFS 0,25° via Open-Meteo", 14, [CRON_CH], 10, "tendance"),
    ("openmeteo", "gfs", "GFS – NOAA via Open-Meteo", 14, [CRON_CH], 10, False),
    ("openmeteo", "icon_ch1", "ICON-CH1 surface via Open-Meteo", 10, [CRON_CH], 10, False),
    ("metar_taf", None, "METAR / TAF / SIGMET – aviationweather.gov", 2, [CRON_MF, CRON_PI, CRON_CH], 5, False),
]


def parse_t(x):
    if not x:
        return None
    x = str(x).strip()
    for f in ("%Y-%m-%dT%H.%M.%SZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M"):
        try:
            return dt.datetime.strptime(x[:len(dt.datetime(2000, 1, 1).strftime(f))], f).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def next_cron(now, crons, delay_min):
    best = None
    for hours, minute in crons:
        for add in range(0, 3):
            day = (now + dt.timedelta(days=add)).date()
            for h in hours:
                t = dt.datetime(day.year, day.month, day.day, h, minute, tzinfo=UTC)
                if t > now and (best is None or t < best):
                    best = t
    return best + dt.timedelta(minutes=delay_min) if best else None


def load_manifest(repo):
    if os.path.isdir(repo):
        return json.load(open(os.path.join(repo, "manifest.json")))
    url = f"https://raw.githubusercontent.com/{repo}/data/manifest.json"
    return json.loads(urllib.request.urlopen(url, timeout=60).read())


def fmt_age(td):
    if td is None:
        return "n/d"
    m = int(td.total_seconds() // 60)
    return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"


def freshness(manifest, now=None, flight_times=()):
    now = now or dt.datetime.now(UTC)
    flights = [t for t in flight_times if t]
    rows = []
    for key, sub, label, max_age_h, crons, delay, decisive in SOURCES:
        m = manifest.get(key)
        if m and sub:
            m = (m.get("models") or {}).get(sub)
        if not m:
            rows.append({"source": label, "statut": "absente", "run": None, "recupere": None, "age_run": None,
                         "periode": None, "couvre_vol": False, "prochaine_maj": None, "decisif": decisive})
            continue
        run = parse_t(m.get("run"))
        fetched = parse_t(m.get("fetched_utc") or m.get("updated_utc") or manifest.get("updated_utc"))
        valid = m.get("valid")
        if isinstance(valid, dict):  # Météo-France : une période par fichier
            spans = [v for v in valid.values() if v]
            valid = [min(v[0] for v in spans), max(v[1] for v in spans)] if spans else None
        v0, v1 = (parse_t(valid[0]), parse_t(valid[1])) if valid else (None, None)
        covers = bool(flights) and v0 is not None and all(v0 <= t <= v1 for t in flights)
        if key == "metar_taf":
            covers = None
        ref = run or fetched
        age = now - ref if ref else None
        stale = age is not None and age > dt.timedelta(hours=max_age_h)
        statut = "ancienne" if stale else "à jour"
        if flights and key != "metar_taf" and not covers:
            statut += ", ne couvre pas tout le vol"
        rows.append({"source": label, "statut": statut, "run": run, "recupere": fetched, "age_run": age,
                     "periode": (v0, v1) if v0 else None, "couvre_vol": covers,
                     "prochaine_maj": next_cron(now, crons, delay), "decisif": decisive,
                     "run_inconnu": run is None and key != "metar_taf"})
    return rows


def brief_validity(rows, now=None, flight_times=()):
    """Le brief reste la meilleure information jusqu'à la prochaine mise à jour d'un modèle décisif."""
    now = now or dt.datetime.now(UTC)
    first_flight = min([t for t in flight_times if t and t > now], default=None)  # prochain passage à venir
    jour_j = first_flight is not None and first_flight - now < dt.timedelta(hours=12)
    usable = [r for r in rows if r["prochaine_maj"] and r["statut"] != "absente"]
    main = [r for r in usable if r["decisif"] is True or (r["decisif"] == "jourJ" and jour_j)]
    covering = [r for r in main if r["couvre_vol"]] or [r for r in usable if r["decisif"] == "tendance"
                                                          and r["couvre_vol"]] or main
    cands = [r["prochaine_maj"] for r in covering]
    until = min(cands) if cands else None
    if first_flight and until and until > first_flight:
        until = first_flight
    note = ("Le jour J, les observations (METAR, webcams) priment : refaire le point à l'heure de décision, "
            "quel que soit ce délai.")
    return until, note


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--vol", default="", help="heures UTC du vol séparées par des virgules (2026-12-12T09:30Z,...)")
    a = ap.parse_args()
    now = dt.datetime.now(UTC)
    flights = [parse_t(x) for x in a.vol.split(",") if x]
    rows = freshness(load_manifest(a.repo), now, flights)
    print(f"Brief calculé le {now:%d/%m/%Y %H:%MZ}")
    for r in rows:
        per = f"{r['periode'][0]:%d/%m %H:%MZ} → {r['periode'][1]:%d/%m %H:%MZ}" if r["periode"] else "n/d"
        run = f"{r['run']:%d/%m %H:%MZ}" if r["run"] else "inconnu"
        rec = f"{r['recupere']:%d/%m %H:%MZ}" if r["recupere"] else "n/d"
        nx = f"{r['prochaine_maj']:%d/%m %H:%MZ}" if r["prochaine_maj"] else "n/d"
        print(f"- {r['source']}: {r['statut']} | run {run} | récupéré {rec} | âge {fmt_age(r['age_run'])} | "
              f"période {per} | prochaine mise à jour ~{nx}")
    until, note = brief_validity(rows, now, flights)
    print(f"\nBrief valable jusqu'à ~{until:%d/%m %H:%MZ}" if until else "\nValidité : indéterminée")
    print(note)


if __name__ == "__main__":
    sys.exit(main())
