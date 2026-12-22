"""
AROME et ARPEGE en données ouvertes (meteo.data.gouv.fr), sans clé ni portail API (8/12/2026).

Pourquoi : le portail API de Météo-France bloque nos requêtes (pare-feu « Request Rejected »). Les mêmes
modèles sont publiés en libre accès, par paquets GRIB2, sur le stockage de Météo-France :
  https://meteofrance-pnt.s3.rbx.io.cloud.ovh.net/pnt/{run}:00:00Z/arome/0025/{paquet}/
      arome__0025__{paquet}__{groupe}__{run}:00:00Z.grib2
Pas de quota par minute : on télécharge seulement les fichiers (groupes de 6 h pour AROME, 12 h pour
ARPEGE) qui couvrent la fenêtre du vol, puis on découpe la route et les Alpes.

Sortie : mêmes fichiers que fetch_grids.py (arome_route.npz, arome_alpes.npz, arome_surface_route.npz,
arpege_route.npz) pour que coupe.py, terrains.py, sources.py et brief_pdf.py marchent sans changement,
plus log_aromeod.json : run choisi, fichiers, tailles, et l'inventaire complet des variables trouvées
dans chaque paquet (pour savoir où sont la visibilité, l'eau nuageuse, etc.).

Variables d'environnement : VOL_DEPART, VOL_DUREE_H (comme fetch_grids), FENETRE_EMPREINTE (facultatif),
AROMEOD_PAQUETS_PROFIL (défaut IP1,IP2), AROMEOD_PAQUETS_SURFACE (défaut SP1,SP2,SP3),
ARPEGEOD_PAQUETS (défaut IP1), OUT_DIR, MF_OPENDATA_BASE.
Le journal public ne montre ni l'heure du vol ni la route.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))

UTC = dt.timezone.utc
OUT = Path(os.environ.get("OUT_DIR", "out"))
BASE = os.environ.get("MF_OPENDATA_BASE", "https://meteofrance-pnt.s3.rbx.io.cloud.ovh.net/pnt").rstrip("/")
LEVELS = [1000, 950, 925, 900, 850, 800, 750, 700]
BOXES = {
    "route": ((45.0, 49.2), (1.5, 7.2)),
    "alpes": ((45.2, 46.4), (5.7, 7.1)),
}
MARGE = dt.timedelta(hours=1)

MODELES = {
    # n_runs : runs essayés en remontant (la publication ouverte a parfois des trous de plus d'un jour)
    "arome": {"chemin": "arome/0025", "prefixe": "arome__0025", "pas_run": 3, "retard_h": 2, "max_h": 51, "n_runs": 16,
              "groupes": [(0, 6), (7, 12), (13, 18), (19, 24), (25, 30), (31, 36), (37, 42), (43, 48), (49, 51)],
              "format": "{a:02d}H{b:02d}H", "pas_grille": 2, "tronquer": True,
              "profil": os.environ.get("AROMEOD_PAQUETS_PROFIL", "IP1,IP2"),
              "surface": os.environ.get("AROMEOD_PAQUETS_SURFACE", "SP1,SP2,SP3")},
    "arpege": {"chemin": "arpege/01", "prefixe": "arpege__01", "pas_run": 6, "retard_h": 3, "max_h": 102, "n_runs": 8,
               "groupes": [(0, 12), (13, 24), (25, 36), (37, 48), (49, 60), (61, 72), (73, 84), (85, 96), (97, 102)],
               "format": "{a:03d}H{b:03d}H", "pas_grille": 1,
               "profil": os.environ.get("ARPEGEOD_PAQUETS", "IP1"), "surface": ""},
}

# (shortName, typeOfLevel) -> clé du fichier de sortie. Les niveaux isobares sont filtrés sur LEVELS.
PROFIL = {"t": "t", "r": "rh", "u": "u", "v": "v", "z": "z", "gh": "gh", "clwc": "clw", "clwmr": "clw",
          "ciwc": "ciw"}
SURFACE = {"lcc": "lcc", "vis": "vis", "ptype": "ptype", "2t": "t2m", "2r": "rh2m", "2d": "d2m",
           "10u": "u10", "10v": "v10", "10fg": "gust", "fg10": "gust", "i10fg": "gust", "tp": "tp",
           "cape": "cape", "mucape": "cape", "tcc": "tcc", "mcc": "mcc", "hcc": "hcc"}

log: dict = {"started_utc": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "source":
             "meteo.data.gouv.fr – paquets AROME 0,025° et ARPEGE 0,1° (licence ouverte, Météo-France)",
             "modeles": {}, "erreurs": [], "octets": 0}


# ------------------------------------------------------------------ calculs purs (testés)
def fenetre_vol(depart_local: str, duree_h: float = 3.0):
    """Même calcul que fetch_grids.fenetre_vol : (début, fin) en UTC naïf, marge de 1 h comprise."""
    import zoneinfo
    if not depart_local or not depart_local.strip():
        raise ValueError("VOL_DEPART manquant")
    t = dt.datetime.strptime(depart_local.strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    t = t.replace(tzinfo=zoneinfo.ZoneInfo("Europe/Paris")).astimezone(UTC).replace(tzinfo=None)
    return t - MARGE, t + dt.timedelta(hours=float(duree_h)) + MARGE


def runs_candidats(now, pas_h, retard_h, n=6):
    """Runs du plus récent au plus ancien, en tenant compte du délai de publication."""
    t = now - dt.timedelta(hours=retard_h)
    t = t.replace(minute=0, second=0, microsecond=0)
    t -= dt.timedelta(hours=t.hour % pas_h)
    return [t - dt.timedelta(hours=pas_h * k) for k in range(n)]


def groupes_utiles(run, fenetre, groupes, tronquer=False):
    """Groupes d'échéances (a, b) qui recouvrent la fenêtre, ou None si le run ne va pas assez loin.
    tronquer=True (AROME, 22/12/2026) : une fenêtre qui dépasse la portée du run est coupée à sa dernière
    échéance, pour avoir AROME sur le début d'un vol de plusieurs jours (ARPEGE prend la suite)."""
    debut, fin = fenetre
    h0 = (debut - run).total_seconds() / 3600
    h1 = (fin - run).total_seconds() / 3600
    if tronquer and h1 > groupes[-1][1] + 0.999 and h0 <= groupes[-1][1]:
        h1 = groupes[-1][1]
    if h1 < 0 or h1 > groupes[-1][1] + 0.999:
        return None
    return [(a, b) for a, b in groupes if b + 0.999 >= max(h0, 0) and a <= h1]


PORTEE_AROME = dt.timedelta(hours=46)   # dernier run publié (~2-5 h d'âge) + 51 h d'échéances


def plan_modeles(fenetre, now):
    """AROME dès que le DÉBUT de la fenêtre est à sa portée (~46 h) ; ARPEGE toujours en suite ou en secours.
    Avant le 22/12/2026, AROME n'était demandé que si la FIN de la fenêtre tombait à moins de 48 h : une
    demande aller-retour sur 2-3 jours sautait AROME même pour un vol le lendemain (rien depuis le 18/12)."""
    plan = []
    if fenetre[0] - now <= PORTEE_AROME:
        plan.append("arome")
    plan.append("arpege")
    return plan


def fin_couverte(run, conf):
    """Dernière heure de validité (UTC naïf) couverte par un run."""
    return run + dt.timedelta(hours=conf["groupes"][-1][1])


def url_de(conf, run, paquet, groupe):
    d = f"{run:%Y-%m-%dT%H}"
    g = conf["format"].format(a=groupe[0], b=groupe[1])
    return f"{BASE}/{d}:00:00Z/{conf['chemin']}/{paquet}/{conf['prefixe']}__{paquet}__{g}__{d}:00:00Z.grib2"


def grille(lat_first, lat_last, nj, lon_first, di, ni):
    lats = np.linspace(lat_first, lat_last, nj)
    lons = lon_first + di * np.arange(ni)
    lons = np.where(lons > 180, lons - 360, lons)
    return lats, lons


def decoupe(lats, lons, champ, boite):
    """Découpe une boîte ; renvoie (lat croissantes, lon croissantes, champ[lat, lon])."""
    (la0, la1), (lo0, lo1) = boite
    mla = (lats >= la0 - 1e-6) & (lats <= la1 + 1e-6)
    mlo = (lons >= lo0 - 1e-6) & (lons <= lo1 + 1e-6)
    sub = champ[np.ix_(mla, mlo)]
    la, lo = lats[mla], lons[mlo]
    oi, oj = np.argsort(la), np.argsort(lo)
    return la[oi], lo[oj], sub[np.ix_(oi, oj)]


def boite_route(route, defaut=None):
    """Boîte de la route du vol (9/12/2026 : n'importe quelle destination). Défaut : boîte Paris-Alpes."""
    defaut = defaut or BOXES["route"]
    if not route:
        return defaut
    try:
        import aerodromes
        return aerodromes.boite(route.split(","), marge=0.7) or defaut
    except Exception:  # noqa: BLE001
        return defaut


def cle_de(short, type_niveau, niveau):
    if type_niveau == "isobaricInhPa":
        return PROFIL.get(short) if int(niveau) in LEVELS else None
    return SURFACE.get(short)


# ------------------------------------------------------------------ téléchargement
def existe(url, timeout=20):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "meteo-vol (donnees ouvertes)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200, int(r.headers.get("Content-Length") or 0)
    except urllib.error.HTTPError as e:
        return False, e.code
    except Exception:  # noqa: BLE001
        return False, 0


def telecharger(url, dest, essais=3):
    for k in range(essais):
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "meteo-vol (donnees ouvertes)"})
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                while True:
                    bloc = r.read(1 << 20)
                    if not bloc:
                        break
                    f.write(bloc)
            n = os.path.getsize(dest)
            log["octets"] += n
            return n, time.time() - t0
        except Exception as e:  # noqa: BLE001
            if k == essais - 1:
                raise
            print(f"  nouvel essai ({type(e).__name__})", flush=True)
            time.sleep(10 * (k + 1))
    return 0, 0


def lire_grib(path, inventaire, cubes, boites):
    """Parcourt un fichier GRIB2 message par message ; garde les champs utiles, découpés."""
    import eccodes as ec
    with open(path, "rb") as f:
        while True:
            gid = ec.codes_grib_new_from_file(f)
            if gid is None:
                break
            try:
                short = ec.codes_get(gid, "shortName")
                tl = ec.codes_get(gid, "typeOfLevel")
                lev = ec.codes_get(gid, "level")
                ident = short if short not in ("unknown", "") else (
                    f"{ec.codes_get(gid, 'discipline')}.{ec.codes_get(gid, 'parameterCategory')}."
                    f"{ec.codes_get(gid, 'parameterNumber')}")
                inv = inventaire.setdefault(f"{ident}/{tl}", {"nom": ec.codes_get(gid, "name"),
                                                             "unite": ec.codes_get(gid, "units"), "niveaux": []})
                if lev not in inv["niveaux"]:
                    inv["niveaux"].append(lev)
                cle = cle_de(short, tl, lev)
                if not cle:
                    continue
                vd, vt = ec.codes_get(gid, "validityDate"), ec.codes_get(gid, "validityTime")
                valid = dt.datetime.strptime(f"{vd}{vt:04d}", "%Y%m%d%H%M")
                nj, ni = ec.codes_get(gid, "Nj"), ec.codes_get(gid, "Ni")
                lats, lons = grille(ec.codes_get(gid, "latitudeOfFirstGridPointInDegrees"),
                                    ec.codes_get(gid, "latitudeOfLastGridPointInDegrees"), nj,
                                    ec.codes_get(gid, "longitudeOfFirstGridPointInDegrees"),
                                    ec.codes_get(gid, "iDirectionIncrementInDegrees"), ni)
                champ = ec.codes_get_values(gid).reshape(nj, ni)
                champ = np.where(champ == ec.codes_get(gid, "missingValue"), np.nan, champ) \
                    if ec.codes_get(gid, "bitmapPresent") else champ
                for nom_b in boites:
                    la, lo, sub = decoupe(lats, lons, champ, BOXES[nom_b])
                    cubes.setdefault(nom_b, {"lat": la, "lon": lo, "champs": {}})
                    niveau = int(lev) if tl == "isobaricInhPa" else None
                    cubes[nom_b]["champs"].setdefault(cle, {})[(valid, niveau)] = sub.astype("float32")
            finally:
                ec.codes_release(gid)


def assembler(champs, profil):
    """{clé: {(valid, niveau): 2D}} -> (valid triés, {clé: tableau}) ; seulement les heures complètes."""
    toutes = sorted({v for d in champs.values() for v, _ in d})
    out = {}
    for cle, d in champs.items():
        if profil:
            heures = [v for v in toutes if all((v, n) in d for n in LEVELS)]
            if len(heures) < len(toutes):
                continue          # variable incomplète : on ne la garde pas plutôt que de la trouer
            out[cle] = np.stack([np.stack([d[(v, n)] for n in LEVELS]) for v in toutes])
        else:
            if not all((v, None) in d for v in toutes):
                continue
            out[cle] = np.stack([d[(v, None)] for v in toutes])
    return toutes, out


def unites(cube):
    """Mêmes unités que fetch_grids : °C, mètres, couverture nuageuse en %."""
    for k in ("t", "t2m", "d2m"):
        if k in cube and np.nanmean(cube[k]) > 100:
            cube[k] = cube[k] - 273.15
    if "z" in cube and np.nanmax(cube["z"]) > 6000:
        cube["z"] = cube["z"] / 9.80665
    if "z" not in cube and "gh" in cube:
        cube["z"] = cube.pop("gh")
    cube.pop("gh", None)
    for k in ("lcc", "tcc", "mcc", "hcc"):
        if k in cube and np.nanmax(cube[k]) <= 1.01:
            cube[k] = cube[k] * 100
    return cube


# ------------------------------------------------------------------ un modèle
def choisir_run(nom, conf, fenetre, now, sondes=None):
    """Run le plus récent dont tous les fichiers utiles sont publiés ; chaque essai est noté dans `sondes`."""
    paq0 = (conf["profil"] or conf["surface"]).split(",")[0].strip()
    for run in runs_candidats(now, conf["pas_run"], conf["retard_h"], conf.get("n_runs", 6)):
        gr = groupes_utiles(run, fenetre, conf["groupes"], conf.get("tronquer", False))
        if not gr:
            if sondes is not None:
                sondes.append({"run": f"{run:%d/%m %H}Z", "resultat": "ne couvre pas le vol"})
            continue
        res = [existe(url_de(conf, run, paq0, g)) for g in gr]
        if sondes is not None:
            sondes.append({"run": f"{run:%d/%m %H}Z", "resultat": [r[1] if not r[0] else "publié" for r in res]})
        if all(r[0] for r in res):
            return run, gr
    return None, None


def traiter(nom, conf, fenetre, now, tmp):
    mlog = log["modeles"].setdefault(nom, {"fichiers": [], "inventaire": {}, "sondes": []})
    run, groupes = choisir_run(nom, conf, fenetre, now, mlog["sondes"])
    if not run:
        raise RuntimeError(f"{nom} : aucun run publié ne couvre la fenêtre du vol")
    mlog["run"] = f"{run:%Y-%m-%dT%H}.00.00Z"
    print(f"=== {nom} : run {run:%d/%m %H}Z, {len(groupes)} groupe(s) d'échéances", flush=True)
    sorties = {}
    for genre, paquets in (("profil", conf["profil"]), ("surface", conf["surface"])):
        cubes = {}
        boites = ["route", "alpes"] if (genre == "profil" and nom == "arome") else ["route"]
        for paq in [p.strip() for p in paquets.split(",") if p.strip()]:
            inv = mlog["inventaire"].setdefault(paq, {})
            for g in groupes:
                url = url_de(conf, run, paq, g)
                dest = tmp / f"{nom}_{paq}_{g[0]}.grib2"
                try:
                    n, s = telecharger(url, dest)
                    print(f"  {paq} {conf['format'].format(a=g[0], b=g[1])} : {n / 1e6:.0f} Mo en {s:.0f} s",
                          flush=True)
                    mlog["fichiers"].append({"paquet": paq, "groupe": list(g), "octets": n, "secondes": round(s, 1)})
                    lire_grib(dest, inv, cubes, boites)
                except Exception as e:  # noqa: BLE001
                    log["erreurs"].append(f"{nom} {paq} {g}: {type(e).__name__}: {str(e)[:200]}")
                finally:
                    if dest.exists():
                        dest.unlink()
        sorties[genre] = cubes
    return run, sorties


def ecrire(nom, conf, run, sorties):
    meta = {"model": nom, "run": f"{run:%Y-%m-%dT%H}.00.00Z", "files": [], "variables": {}, "valid": {},
            "source": "données ouvertes meteo.data.gouv.fr (sans clé)",
            "fetched_utc": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "fenetre": os.environ.get("FENETRE_EMPREINTE") or None}
    s = conf["pas_grille"]
    for genre, cubes in sorties.items():
        for boite, c in cubes.items():
            valid, cube = assembler(c["champs"], genre == "profil")
            cube = unites(cube)
            if not cube or not valid:
                continue
            if genre == "profil" and not {"t", "rh"} <= set(cube):
                log["erreurs"].append(f"{nom}/{boite} : température ou humidité isobare absente")
                continue
            vtxt = np.array([v.strftime("%Y-%m-%dT%H:%MZ") for v in valid])
            plein = boite == "alpes"
            sl = slice(None) if plein else slice(None, None, s)
            if genre == "profil":
                fname = f"{nom}_{boite}.npz"
                arr = {k: v[:, :, sl, sl].astype("float16") for k, v in cube.items()}
                extra = {"levels": np.array(LEVELS)}
            else:
                fname = f"{nom}_surface_{boite}.npz"
                arr = {k: v[:, sl, sl].astype("float16") for k, v in cube.items()}
                extra = {}
            np.savez_compressed(OUT / fname, lat=c["lat"][sl], lon=c["lon"][sl], valid=vtxt,
                                run=np.array(meta["run"]), **extra, **arr)
            meta["files"].append(fname)
            meta["variables"][fname] = sorted(arr)
            meta["valid"][fname] = [vtxt[0], vtxt[-1]]
    return meta


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "aromeod"
    tmp.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(UTC).replace(tzinfo=None)
    try:
        fen = fenetre_vol(os.environ.get("VOL_DEPART", ""), float(os.environ.get("VOL_DUREE_H") or 3))
    except ValueError as e:
        print(f"Pas de vol à préparer : {e}")
        return 0
    if fen[1] < now:
        print("Vol passé : rien à télécharger.")
        return 0
    BOXES["route"] = boite_route(os.environ.get("ROUTE", ""))
    log["boite_route"] = BOXES["route"]
    noms = plan_modeles(fen, now)
    print(f"Données ouvertes Météo-France – modèles à essayer pour ce vol : {', '.join(noms)}", flush=True)
    man_f = OUT / "manifest.json"
    manifest = json.loads(man_f.read_text()) if man_f.exists() else {}
    faits = []
    couvert = None                    # fin de la couverture AROME obtenue
    for nom in noms:
        if nom == "arpege" and "arome" in faits and couvert is not None and fen[1] <= couvert:
            break                     # AROME couvre toute la fenêtre : ARPEGE inutile
        try:
            run, sorties = traiter(nom, MODELES[nom], fen, now, tmp)
            if nom == "arome":
                couvert = fin_couverte(run, MODELES[nom])
                log["modeles"][nom]["couvre_jusqua"] = f"{couvert:%Y-%m-%dT%H}:00Z"
            meta = ecrire(nom, MODELES[nom], run, sorties)
            if meta["files"]:
                manifest[nom] = meta
                faits.append(nom)
                print(f"  -> {', '.join(meta['files'])}", flush=True)
                # manifest écrit après chaque modèle (22/12/2026) : si l'étape est coupée par son délai
                # pendant le modèle suivant, ce qui est déjà fait reste daté et utilisable
                manifest["updated_utc"] = dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                man_f.write_text(json.dumps(manifest, indent=1, default=str))
                log["faits"] = list(faits)
                (OUT / "log_aromeod.json").write_text(json.dumps(log, indent=1, default=str, ensure_ascii=False))
            else:
                log["erreurs"].append(f"{nom} : aucun fichier produit")
        except Exception as e:  # noqa: BLE001
            log["erreurs"].append(f"{nom}: {type(e).__name__}: {str(e)[:300]}")
            print(f"{nom} : échec ({type(e).__name__})", flush=True)
    if faits:
        manifest["updated_utc"] = dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        man_f.write_text(json.dumps(manifest, indent=1, default=str))
        if os.environ.get("GITHUB_ENV"):
            with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as f:
                f.write(f"SAUTER_MODELES={','.join(faits)}\n")   # inutile de les redemander au portail bloqué
    log["faits"] = faits
    log["finished_utc"] = dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    (OUT / "log_aromeod.json").write_text(json.dumps(log, indent=1, default=str, ensure_ascii=False))
    print(f"Téléchargé : {log['octets'] / 1e6:.0f} Mo ; erreurs : {len(log['erreurs'])}", flush=True)
    for e in log["erreurs"]:
        print("  -", e)
    return 0 if faits or not noms else 1


if __name__ == "__main__":
    sys.exit(main())
