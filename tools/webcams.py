#!/usr/bin/env python3
"""
Lecture des webcams publiées par le dépôt (branche « webcams ») : contrôle des heures et planches
d'images légendées que Claude regarde ensuite avec son outil de lecture d'image.

Pour chaque webcam :
- âge de la capture annoncée (Windy lastUpdatedOn), de l'en-tête HTTP, de l'EXIF, du téléchargement ;
- incohérences entre ces heures ;
- webcam figée (même image depuis plus de 60 min de jour) ;
- nuit (soleil sous l'horizon) ;
- statut : utilisable / contexte / périmée / figée / nuit / erreur.
- avec --decollage : plus de 3 h avant le décollage, une image récente passe en « contexte » (9/12/2026, JC) :
  elle montre l'instant présent, pas l'heure du vol ; elle sert à contrôler les modèles, hors verdict.

Exemple :
  python tools/webcams.py --repo UTILISATEUR/meteo-vol --zone annecy --out planches/
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import urllib.request
import zoneinfo

UTC = dt.timezone.utc
PARIS = zoneinfo.ZoneInfo("Europe/Paris")


def get(repo, path):
    if os.path.isdir(repo):
        with open(os.path.join(repo, path), "rb") as f:
            return f.read()
    return urllib.request.urlopen(f"https://raw.githubusercontent.com/{repo}/webcams/{path}", timeout=60).read()


def t(x):
    if not x:
        return None
    try:
        v = dt.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    except ValueError:
        return None


def mins(td):
    return None if td is None else round(td.total_seconds() / 60)


OBS_VALABLE_H = 3   # même seuil que scoring.OBS_VALABLE_H : au-delà, une observation n'est que du contexte


def assess(c, now, max_age, decollage=None):
    cap, http_lm, dl = t(c.get("capture_annoncee")), t(c.get("http_last_modified_utc")), t(c.get("telecharge_utc"))
    same = t(c.get("inchangee_depuis_utc"))
    # l'heure de capture retenue : la plus ancienne des heures annoncées (prudence)
    known = [x for x in (cap, http_lm) if x]
    ref = min(known) if known else dl
    out = {"age_capture_min": mins(now - ref) if ref else None, "age_telechargement_min": mins(now - dl) if dl else None,
           "ecart_annonce_http_min": mins(abs(cap - http_lm)) if cap and http_lm else None,
           "figee_depuis_min": mins(dl - same) if dl and same and dl > same else 0, "alertes": []}
    if c.get("erreur"):
        out["statut"] = "erreur"
        out["alertes"].append(c["erreur"])
        return out
    sun = c.get("soleil_hauteur_deg")
    if sun is not None and sun < -3:
        out["statut"] = "nuit"
    elif out["age_capture_min"] is None:
        out["statut"] = "heure inconnue"
    elif out["age_capture_min"] > max_age:
        out["statut"] = "périmée"
    else:
        out["statut"] = "utilisable"
        if decollage and (decollage - now).total_seconds() > OBS_VALABLE_H * 3600:
            out["statut"] = "contexte"
            out["alertes"].append(f"décollage dans {round((decollage - now).total_seconds() / 3600)} h : situation "
                                  "actuelle, contrôle des modèles seulement, hors verdict et hors indice")
    if out["figee_depuis_min"] and out["figee_depuis_min"] >= 60 and (sun is None or sun > 0):
        out["statut"] = "figée"
        out["alertes"].append(f"image identique depuis {out['figee_depuis_min']} min")
    if out["ecart_annonce_http_min"] and out["ecart_annonce_http_min"] > 20:
        out["alertes"].append(f"heure annoncée et en-tête HTTP écartés de {out['ecart_annonce_http_min']} min")
    if not cap:
        out["alertes"].append("pas d'heure de capture annoncée")
    out["alertes"].append("lire l'heure incrustée dans l'image et la comparer")
    return out


def caption(c, a):
    cap = t(c.get("capture_annoncee")) or t(c.get("http_last_modified_utc"))
    alt = c.get("altitude_sol_m")
    lines = [f"{c.get('titre') or c['id']}"[:60],
             f"{c.get('zone', '')} · sol {alt:.0f} m ({alt * 3.281:.0f} ft)" if alt is not None else c.get("zone", ""),
             (f"capture {cap.astimezone(PARIS):%d/%m %H:%M} Paris ({cap:%H:%MZ}) · âge {a['age_capture_min']} min"
              if cap else "capture : heure inconnue"),
             f"{a['statut'].upper()} · {c.get('indication_auto', '')}"[:70]]
    return lines


def sheets(repo, cams, assessed, out_dir, per_sheet=6):
    from PIL import Image, ImageDraw, ImageFont
    os.makedirs(out_dir, exist_ok=True)
    font = None
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
        if os.path.exists(p):
            font = ImageFont.truetype(p, 15)
            break
    font = font or ImageFont.load_default()
    W, H, CAP = 640, 360, 84
    items = [(c, a) for c, a in zip(cams, assessed) if c.get("fichier")]
    files = []
    for s in range(0, len(items), per_sheet):
        chunk = items[s:s + per_sheet]
        cols = 2
        rows = (len(chunk) + 1) // 2
        sheet = Image.new("RGB", (cols * W, rows * (H + CAP)), "white")
        d = ImageDraw.Draw(sheet)
        for i, (c, a) in enumerate(chunk):
            x, y = (i % cols) * W, (i // cols) * (H + CAP)
            try:
                im = Image.open(io.BytesIO(get(repo, c["fichier"]))).convert("RGB")
                im.thumbnail((W, H))
                sheet.paste(im, (x + (W - im.width) // 2, y + (H - im.height) // 2))
            except Exception as e:  # noqa: BLE001
                d.text((x + 10, y + 10), f"image illisible : {e}", fill="red", font=font)
            colour = {"utilisable": (20, 110, 50), "contexte": (30, 80, 160), "périmée": (180, 90, 0),
                      "figée": (180, 90, 0), "nuit": (90, 90, 90)}.get(a["statut"], (170, 30, 30))
            for j, line in enumerate(caption(c, a)):
                d.text((x + 8, y + H + 4 + j * 19), line, fill=colour if j == 3 else (20, 20, 20), font=font)
        f = os.path.join(out_dir, f"webcams_{s // per_sheet + 1}.jpg")
        sheet.save(f, quality=85)
        files.append(f)
    return files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="utilisateur/depot (branche webcams) ou dossier local")
    ap.add_argument("--zone", default="all", help="annecy, courchevel, geneve, chambery, toussus ou all")
    ap.add_argument("--out", default="planches")
    ap.add_argument("--max-age", type=int, help="âge maxi en minutes (sinon celui de webcams.json)")
    ap.add_argument("--now", help="heure de référence ISO UTC (tests)")
    ap.add_argument("--decollage", help="heure de décollage ISO UTC (ex. 2026-12-10T09:30Z) : plus de 3 h avant, "
                                        "les images récentes sont du contexte, pas une observation du vol")
    a = ap.parse_args()
    idx = json.loads(get(a.repo, "index.json"))
    now = t(a.now) if a.now else dt.datetime.now(UTC)
    max_age = a.max_age or idx.get("max_age_min", 30)
    cams = [c for c in idx["webcams"] if a.zone == "all" or c.get("zone") == a.zone]
    zone_order = ["toussus", "annecy", "geneve", "chambery", "courchevel"]
    cams.sort(key=lambda c: (zone_order.index(c["zone"]) if c.get("zone") in zone_order else 9,
                             c.get("altitude_sol_m") or 0))
    dec = t(a.decollage) if a.decollage else None
    assessed = [assess(c, now, max_age, dec) for c in cams]
    gen = t(idx.get("genere_utc"))
    if dec is None:
        print("ATTENTION : --decollage absent. « utilisable » vaut pour l'instant présent seulement : la veille d'un "
              "vol, ces images ne disent rien de l'heure du vol.")
    elif (dec - now).total_seconds() > OBS_VALABLE_H * 3600:
        print(f"Décollage dans {round((dec - now).total_seconds() / 3600)} h : webcams = CONTEXTE (contrôle des "
              "modèles, mer de nuages, neige au sol), hors verdict et hors indice. À revoir le jour J.")
    print(f"Index généré {gen:%d/%m %H:%MZ} (il y a {mins(now - gen)} min) · seuil {max_age} min · "
          f"{idx.get('attribution', '')}")
    for c, s in zip(cams, assessed):
        alt = c.get("altitude_sol_m")
        print(f"- [{s['statut']}] {c.get('zone')} | {c.get('titre')} | sol {alt} m | âge capture "
              f"{s['age_capture_min']} min | {c.get('indication_auto', '')} | {'; '.join(s['alertes'])} | {c.get('page')}")
    if idx.get("images_stockees", True):
        for f in sheets(a.repo, cams, assessed, a.out):
            print("planche :", f)
    else:
        print("Images non stockées dans le dépôt (store_images=false) : seulement les mesures et les liens.")


if __name__ == "__main__":
    main()
