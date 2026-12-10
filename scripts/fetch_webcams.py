#!/usr/bin/env python3
"""
Webcams autour d'Annecy, Courchevel, Genève, Chambéry et Toussus.

- Source principale : API officielle Windy Webcams v3 (clé gratuite, secret WINDY_WEBCAMS_API_KEY).
  Les URL d'image renvoyées expirent au bout de 10 min : on les télécharge tout de suite.
- Source facultative : JPEG publics directs listés dans webcams.json (direct_urls).

Pour chaque image, on garde TOUS les indices d'heure disponibles, car aucun n'est sûr à lui seul :
  heure de capture annoncée par Windy (lastUpdatedOn), en-tête HTTP Last-Modified, EXIF,
  heure de téléchargement, empreinte de l'image et depuis quand elle n'a pas changé (webcam figée).
L'heure incrustée dans l'image est lue ensuite par Claude, visuellement.

On calcule aussi des mesures objectives simples (luminosité, contraste, part de ciel bleu ou gris,
netteté, soleil au-dessus de l'horizon). Elles orientent la lecture, elles ne la remplacent pas.

Sortie dans OUT_DIR (branche « webcams ») : index.json + img/<id>.jpg (dernière image seulement).
Attribution exigée : « Webcams provided by Windy.com ».
"""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import io
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

OUT = Path(os.environ.get("OUT_DIR", "out_webcams"))
CONF = Path(os.environ.get("WEBCAMS_CONF", "webcams.json"))
KEY = os.environ.get("WINDY_WEBCAMS_API_KEY", "").strip()
API = "https://api.windy.com/webcams/api/v3/webcams"
UA = {"User-Agent": "meteo-vol (usage personnel, briefing aviation)"}
UTC = dt.timezone.utc

log = {"started_utc": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "errors": [], "requests": 0}


# ---------------------------------------------------------------- réseau (remplaçable en test)
def http_get(url, headers=None, timeout=60):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), dict(r.headers)


def api(params):
    log["requests"] += 1
    body, _ = http_get(API + "?" + urllib.parse.urlencode(params, safe=","), {"x-windy-api-key": KEY})
    return json.loads(body)


def elevation(lats, lons):
    """Altitude du sol (m) aux webcams, via Open-Meteo (gratuit, sans clé)."""
    try:
        body, _ = http_get("https://api.open-meteo.com/v1/elevation?latitude=" + ",".join(f"{x:.4f}" for x in lats)
                           + "&longitude=" + ",".join(f"{x:.4f}" for x in lons), timeout=30)
        return json.loads(body).get("elevation", [None] * len(lats))
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"altitude : {str(e)[:120]}")
        return [None] * len(lats)


# ---------------------------------------------------------------- heure et soleil
def sun_elevation(lat, lon, t):
    """Hauteur du soleil en degrés (formule approchée, ±1°)."""
    n = t.timetuple().tm_yday
    hour = t.hour + t.minute / 60
    g = 2 * math.pi / 365 * (n - 1 + (hour - 12) / 24)
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g)
                    - 0.040849 * math.sin(2 * g))
    tst = hour * 60 + eqt + 4 * lon
    ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return math.degrees(math.asin(max(-1, min(1, cz))))


def exif_time(img):
    try:
        ex = img.getexif()
        raw = ex.get(36867) or ex.get(306)
        if raw:
            return dt.datetime.strptime(str(raw).strip(), "%Y:%m:%d %H:%M:%S").strftime("%Y-%m-%dT%H:%M:%S")
    except Exception:  # noqa: BLE001
        pass
    return None


# ---------------------------------------------------------------- mesures d'image
def metrics(img):
    """Mesures simples sur l'image entière et sur le tiers haut (ciel probable)."""
    im = img.convert("RGB")
    im.thumbnail((480, 480))
    a = np.asarray(im).astype("float32") / 255.0
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    v = a.max(axis=2)
    mn = a.min(axis=2)
    s = np.where(v > 0, (v - mn) / np.maximum(v, 1e-6), 0)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    top = slice(0, max(1, a.shape[0] * 35 // 100))
    blue = (b[top] > r[top] + 0.06) & (b[top] >= g[top]) & (v[top] > 0.35) & (s[top] > 0.15)
    bas = slice(a.shape[0] * 65 // 100, None)   # tiers bas (sol, neige) : témoin d'une dominante bleue
    blue_bas = (b[bas] > r[bas] + 0.06) & (b[bas] >= g[bas]) & (v[bas] > 0.35) & (s[bas] > 0.15)
    grey = (s[top] < 0.12) & (v[top] > 0.30) & (v[top] < 0.95)
    lap = (np.abs(np.diff(lum, 2, axis=0))[:, 1:-1].mean() + np.abs(np.diff(lum, 2, axis=1))[1:-1, :].mean()) / 2
    return {"luminosite": round(float(lum.mean()), 3), "contraste": round(float(lum.std()), 3),
            "saturation": round(float(s.mean()), 3), "ciel_bleu_haut": round(float(blue.mean()), 3),
            "ciel_bleu_bas": round(float(blue_bas.mean()), 3),
            "gris_haut": round(float(grey.mean()), 3), "nettete": round(float(lap) * 100, 2)}


def heuristic(m, sun_el):
    """Indication automatique, à confirmer par la lecture de l'image."""
    if sun_el is not None and sun_el < -3 or m["luminosite"] < 0.10:
        return "nuit : image inexploitable pour le ciel"
    if m["ciel_bleu_haut"] >= 0.30:
        # 10/12/2026 : à l'aube, dans le nuage ou sur la neige, la caméra teinte tout en bleu (Courchevel,
        # Saulire et Méribel marqués « ciel bleu » alors qu'ils étaient dans le nuage). Soleil sous 10° ou
        # bleu aussi dans le tiers bas : couleur non fiable.
        if m.get("ciel_bleu_bas", 0) >= 0.30 or (sun_el is not None and sun_el < 10):
            return "dominante bleue (aube, nuage ou réglage de la caméra) : couleur non fiable, lire l'image"
        return "ciel bleu dominant en haut de l'image"
    if m["contraste"] < 0.07 and m["nettete"] < 1.2:
        return "très faible contraste : brouillard ou brume probable"
    if m["gris_haut"] >= 0.55 and m["ciel_bleu_haut"] < 0.05:
        return "ciel gris uniforme : couvert ou stratus probable"
    return "mixte : à lire sur l'image"


# ---------------------------------------------------------------- collecte
def collect(conf):
    cams = {}
    for z in conf.get("zones", []):
        try:
            res = api({"nearby": f"{z['lat']},{z['lon']},{z['radius_km']}", "limit": z.get("max", 10),
                       "include": "images,location,urls", "lang": "fr"})
            for w in res.get("webcams", []):
                cams.setdefault(str(w.get("webcamId")), {"zone": z["id"], "w": w})
        except Exception as e:  # noqa: BLE001
            log["errors"].append(f"zone {z['id']} : {str(e)[:150]}")
        time.sleep(1)
    ids = [str(x["id"]) for x in conf.get("webcam_ids", [])]
    if ids:
        try:
            res = api({"webcamIds": ",".join(ids), "include": "images,location,urls", "lang": "fr"})
            notes = {str(x["id"]): x for x in conf["webcam_ids"]}
            for w in res.get("webcams", []):
                k = str(w.get("webcamId"))
                cams[k] = {"zone": notes.get(k, {}).get("zone", "autre"), "w": w,
                           "note": notes.get(k, {}).get("note")}
        except Exception as e:  # noqa: BLE001
            log["errors"].append(f"ids : {str(e)[:150]}")
    return cams


def _km(a_lat, a_lon, b_lat, b_lon):
    dlat = math.radians(b_lat - a_lat)
    dlon = math.radians(b_lon - a_lon) * math.cos(math.radians(a_lat))
    return 6371 * math.hypot(dlat, dlon)


def zones_vol(conf, route=None, pas_km=80, max_en_route=3):
    """Zones ajoutées pour le prochain vol de l'agenda (9/12/2026, vols « autres » : Tours, etc.) :
    départ et arrivée s'ils ne sont pas déjà couverts, chaque escale ou point tournant (10/12/2026 : sur un
    aller-retour LFPN-LFPM-LFPN, la destination est l'étape du milieu), et quelques points en route.
    Ne modifie pas conf."""
    route = route if route is not None else os.environ.get("ROUTE", "")
    if not route.strip():
        return []
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
        import aerodromes as AD
        pts = [p for p in (AD.point(j) for j in route.split(",") if j.strip()) if p]
    except Exception as e:  # noqa: BLE001
        log["errors"].append(f"route du vol illisible pour les webcams : {type(e).__name__}")
        return []
    if len(pts) < 2:
        return []
    existantes = conf.get("zones", [])

    def couvert(la, lo, extra):
        return any(_km(la, lo, z["lat"], z["lon"]) <= z["radius_km"] for z in existantes + extra)

    out = []
    etapes = [(p, f"vol_etape_{i}", f"Étape ou destination du vol ({i}) et alentours", 15, 10)
              for i, p in enumerate(pts[1:-1], 1)]
    for (la, lo, _, _), zid, label, r, n in ([(pts[-1], "vol_arrivee", "Arrivée du vol et alentours", 15, 10)]
                                              + etapes
                                              + [(pts[0], "vol_depart", "Départ du vol et alentours", 12, 6)]):
        if not couvert(la, lo, out):
            out.append({"id": zid, "label": label, "lat": round(la, 3), "lon": round(lo, 3), "radius_km": r,
                        "max": n})
    k = 0
    for a, b in zip(pts[:-1], pts[1:]):
        d = _km(a[0], a[1], b[0], b[1])
        for i in range(1, int(d // pas_km) + 1):
            if k >= max_en_route:
                break
            f = i * pas_km / d
            la, lo = a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])
            if not couvert(la, lo, out):
                k += 1
                out.append({"id": f"vol_route_{k}", "label": f"En route ({k})", "lat": round(la, 3),
                            "lon": round(lo, 3), "radius_km": 15, "max": 3})
    return out


def zone_of(lat, lon, conf, default):
    """Zone la plus proche contenant la webcam (une requête « nearby » peut déborder)."""
    best, bd = default, None
    for z in conf.get("zones", []):
        dlat = math.radians(lat - z["lat"])
        dlon = math.radians(lon - z["lon"]) * math.cos(math.radians(z["lat"]))
        d = 6371 * math.hypot(dlat, dlon)
        if d <= z["radius_km"] * 1.2 and (bd is None or d < bd):
            best, bd = z["id"], d
    return best


def main():
    from PIL import Image

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "img").mkdir(exist_ok=True)
    conf = json.loads(CONF.read_text())
    ajout = zones_vol(conf)
    if ajout:
        conf["zones"] = conf.get("zones", []) + ajout
        log["zones_du_vol"] = [z["id"] for z in ajout]   # identifiants génériques, pas de nom de lieu
    store = bool(conf.get("store_images", True))
    prev_path = OUT / "index.json"
    prev = {c["id"]: c for c in json.loads(prev_path.read_text()).get("webcams", [])} if prev_path.exists() else {}
    now = dt.datetime.now(UTC)
    entries = []

    sources = []
    if KEY:
        for k, c in collect(conf).items():
            w = c["w"]
            loc = w.get("location") or {}
            img_url = ((w.get("images") or {}).get("current") or {}).get("preview")
            zone = zone_of(loc["latitude"], loc["longitude"], conf, c["zone"]) if loc.get("latitude") is not None \
                else c["zone"]
            sources.append({"id": f"windy-{k}", "source": "Windy", "titre": w.get("title"), "zone": zone,
                            "note": c.get("note"), "lat": loc.get("latitude"), "lon": loc.get("longitude"),
                            "ville": loc.get("city"), "capture_annoncee": w.get("lastUpdatedOn"),
                            "statut_source": w.get("status"), "url_image": img_url,
                            "page": ((w.get("urls") or {}).get("detail")) or f"https://www.windy.com/webcams/{k}"})
    else:
        log["errors"].append("Secret WINDY_WEBCAMS_API_KEY absent : webcams Windy ignorées")
    for d in conf.get("direct_urls", []):
        sources.append({"id": f"direct-{d['id']}", "source": d.get("source", "direct"), "titre": d.get("titre"),
                        "zone": d.get("zone"), "note": d.get("note"), "lat": d.get("lat"), "lon": d.get("lon"),
                        "capture_annoncee": None, "url_image": d["url"], "page": d.get("page")})

    alts = elevation([s["lat"] or 0 for s in sources], [s["lon"] or 0 for s in sources]) if sources else []
    for s, alt in zip(sources, alts):
        e = {k: v for k, v in s.items() if k != "url_image"}
        e["altitude_sol_m"] = alt
        e["telecharge_utc"] = None
        if not s.get("url_image"):
            e["erreur"] = "pas d'image fournie"
            entries.append(e)
            continue
        try:
            data, hdr = http_get(s["url_image"])
            fetched = dt.datetime.now(UTC)
            e["telecharge_utc"] = fetched.strftime("%Y-%m-%dT%H:%M:%SZ")
            lm = hdr.get("Last-Modified") or hdr.get("last-modified")
            if lm:
                e["http_last_modified_utc"] = email.utils.parsedate_to_datetime(lm).astimezone(UTC) \
                    .strftime("%Y-%m-%dT%H:%M:%SZ")
            img = Image.open(io.BytesIO(data))
            e["taille_px"] = list(img.size)
            e["exif_heure_locale_camera"] = exif_time(img)
            sha = hashlib.sha256(data).hexdigest()[:16]
            e["empreinte"] = sha
            old = prev.get(e["id"])
            e["inchangee_depuis_utc"] = old["inchangee_depuis_utc"] if old and old.get("empreinte") == sha \
                and old.get("inchangee_depuis_utc") else e["telecharge_utc"]
            sun = sun_elevation(s["lat"], s["lon"], fetched) if s.get("lat") is not None else None
            e["soleil_hauteur_deg"] = None if sun is None else round(sun, 1)
            m = metrics(img)
            e["mesures"] = m
            e["indication_auto"] = heuristic(m, sun)
            if store:
                img.convert("RGB").save(OUT / "img" / f"{e['id']}.jpg", quality=88)  # taille d'origine ou moindre
                e["fichier"] = f"img/{e['id']}.jpg"
        except Exception as ex:  # noqa: BLE001
            e["erreur"] = str(ex)[:150]
        entries.append(e)
        time.sleep(0.3)

    index = {"genere_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "max_age_min": conf.get("max_age_min", 30),
             "images_stockees": store, "attribution": "Webcams provided by Windy.com",
             "webcams": entries, "journal": log}
    prev_path.write_text(json.dumps(index, indent=1, ensure_ascii=False))
    print(json.dumps({"webcams": len(entries), "erreurs": log["errors"][:5]}, ensure_ascii=False))
    sys.exit(0 if entries else 1)


if __name__ == "__main__":
    main()
