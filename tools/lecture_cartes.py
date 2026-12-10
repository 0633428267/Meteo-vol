#!/usr/bin/env python3
"""Lecture détaillée des cartes (TEMSI France, TEMSI EUROC, SIGWX WAFC, GRAMET autorouter) – 10/12/2026.

Pourquoi : le 10/12/2026, une zone de givrage modéré (« Ψ XXX/SFC-055 ») de la TEMSI France de 18Z n'a pas été
signalée, parce que la carte avait été regardée en entier, en vue réduite, où les symboles sont minuscules. Cet
outil impose une lecture zoomée et repérée :

  temsi   : TEMSI France basse altitude (SFC-FL150), calée sur 23 aérodromes (écart 1,5 px ≈ 1,3 km).
  euroc   : TEMSI EUROC (FL100-FL450), calée sur 32 aérodromes (écart 3,7 px ≈ 9 km).
  sigwx   : SIGWX WAFC Londres, zone EUR (FL100-FL450), calée sur 20 villes (écart 1,4 px ≈ 5 km).
            Pour ces trois cartes : route et couloir tracés, contrôle automatique du calage sur les repères
            imprimés de la carte, une tuile zoomée CENTRÉE SUR CHAQUE TERRAIN (départ, escales, destination,
            dégagements) avec cercles de distance, tuiles le long de la route, grille 3 × 3 et cartouches.
  gramet  : GRAMET autorouter (GFS ou DWD ICON-EU) : axe des altitudes calé (linéaire en pression), croisière par
            tronçon, altitude de chaque terrain, tranches de 50 NM et tuile par terrain, mesure automatique de
            l'isotherme 0 °C (pointillés rouge foncé) tous les 10 NM.
  tuiles  : découpe générique d'une carte non calée.

Chaque commande écrit les images et « fiche_lecture.md » : la légende de la carte à appliquer, les tuiles à
ouvrir une par une, le tableau « repérage par terrain » et le tableau d'inventaire. L'outil prépare et mesure ;
la lecture des symboles reste à faire, tuile par tuile.

Exemples :
  python3 lecture_cartes.py temsi  --image TEMSIFRANCE.jpg --route LFPN,LFLP,LFLJ --terrains LFLB,LSGG --out lecture/temsi
  python3 lecture_cartes.py euroc  --image TEMSI.jpg --route LFPN,LFLP,LFLJ --out lecture/euroc
  python3 lecture_cartes.py sigwx  --image SIGWX.jpg --route LFPN,LFLP,LFLJ --out lecture/sigwx
  python3 lecture_cartes.py gramet --image GRAMET.jpg --route LFPN,LFLP,LFLJ --alt 10000,8500 --out lecture/gramet
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

COULOIR_KM = 50          # demi-largeur du couloir de route

# --- Cartes calées -------------------------------------------------------------------------------------------
# Projection conique conforme (paramètre pp = parallèle de tangence, méridien central) puis transformation affine
# vers les pixels, ajustée par moindres carrés sur les repères imprimés de la carte (anneaux des aérodromes,
# points des villes), avec rejet des repères aberrants. Refaire le calage si le gabarit change (le contrôle
# automatique le signale).
CARTES = {
    "temsi": {
        "nom": "TEMSI France basse altitude (SFC à 15 000 ft)",
        "taille": (2560, 1809),
        "pp": (84.5, -3.5),
        "sx": [6424.0315949286605, 379.67259631462514, 902.481463019824],
        "sy": [389.48198737786583, -6407.834270445089, -4385.779167888928],
        "calage": "23 aérodromes (anneaux lettrés : Caen, Rennes, Tours, Lille, Bordeaux, Toulouse, Lyon, Chambéry, "
                  "Grenoble, Marseille, Nice…), écart quadratique 1,5 px ≈ 1,3 km (10/12/2026)",
        "precision_km": 5,
        "carte": (150, 80, 1945, 1290),
        "cartouches": {"validite": (1640, 690, 1945, 995), "legende_droite": (1940, 80, 2420, 860),
                       "legende_bas": (150, 1280, 1945, 1700), "ligne_donnees": (0, 1690, 1400, 1770)},
        "repere": "anneau",
        "controle": {"LFBO": (43.629, 1.364), "LFBD": (44.829, -0.715), "LFRN": (48.070, -1.733),
                     "LFRK": (49.173, -0.450), "LFOT": (47.432, 0.728), "LFBI": (46.588, 0.307),
                     "LFQQ": (50.562, 3.087), "LFLC": (45.786, 3.169), "LFLB": (45.639, 5.880),
                     "LFLS": (45.363, 5.329), "LFLQ": (44.581, 4.742), "LFSB": (47.590, 7.529),
                     "LFBP": (43.380, -0.419), "LFLW": (44.891, 2.421)},
        "rayon_terrain_km": 180, "zoom_terrain": 2.5, "cercles_km": (25, 50),
        "zoom_grille": 1.6, "zoom_couloir": 2.0,
    },
    "euroc": {
        "nom": "TEMSI EUROC (FL100 à FL450)",
        "taille": (2560, 1809),
        "pp": (89.5, 38.0),
        "sx": [1792.6926094531818, -1400.662145942626, 687.5548630308717],
        "sy": [-1395.7197818568543, -1775.1404897128584, -839.5263196993578],
        "calage": "32 aérodromes (anneaux des codes OACI), écart quadratique 3,7 px ≈ 9 km (10/12/2026)",
        "precision_km": 15,
        "carte": (243, 82, 2314, 1692),
        "cartouches": {"titre": (1317, 85, 2320, 325), "legende_droite": (1630, 320, 2320, 910),
                       "ligne_donnees": (0, 1690, 1400, 1770)},
        "repere": "anneau_petit", "seuil": 0.5,
        "controle": {"LFPO": (48.723, 2.379), "LFBO": (43.629, 1.364), "LFML": (43.436, 5.215),
                     "LFRN": (48.070, -1.733), "LSZH": (47.458, 8.548), "LEMD": (40.472, -3.561),
                     "LPPT": (38.781, -9.136), "EBBR": (50.901, 4.484), "EDDK": (50.866, 7.143),
                     "EGPH": (55.950, -3.373), "LEBL": (41.297, 2.078)},
        "rayon_terrain_km": 450, "zoom_terrain": 2.5, "cercles_km": (50, 100),
        "zoom_grille": 1.6, "zoom_couloir": 2.5,
    },
    "sigwx": {
        "nom": "SIGWX WAFC Londres, zone EUR (FL100 à FL450)",
        "taille": (1800, 1376),
        "pp": (81.5, 37.0),
        "sx": [1377.460653245583, -659.4270029408258, 1092.4709369354318],
        "sy": [-657.9206851925705, -1374.9838961776131, -467.88280547084935],
        "calage": "20 villes (points lettrés P, L, M, T, F, Z, R…), écart quadratique 1,4 px ≈ 5 km (10/12/2026)",
        "precision_km": 10,
        "carte": (0, 0, 1800, 1258),
        "cartouches": {"entete": (0, 0, 460, 385), "legende_bas": (0, 1255, 1800, 1376)},
        "repere": "point",
        "controle": {"P": (49.010, 2.550), "L": (51.470, -0.450), "M": (40.470, -3.560), "T": (43.630, 1.370),
                     "F": (50.030, 8.560), "Z": (47.460, 8.550), "R": (41.800, 12.240), "W": (52.170, 20.970),
                     "V": (48.110, 16.570)},
        "rayon_terrain_km": 550, "zoom_terrain": 3.0, "cercles_km": (50, 100),
        "zoom_grille": 1.8, "zoom_couloir": 2.5,
    },
}

# Légende à appliquer, par carte (Guide aviation Météo-France 2024 ; guide d'interprétation SIGWX de l'OACI,
# style en vigueur depuis le 23/01/2025 ; légendes imprimées sur les cartes, vérifiées au zoom le 10/12/2026).
LEGENDES = {
    "temsi": [
        "Validité : une carte toutes les 3 h de 06 à 00 UTC, disponible 2 h avant. Elle décrit l'heure indiquée ; entre "
        "deux cartes, extrapoler le déplacement des fronts. Écrire la date en toutes lettres (10/12 = 10 décembre).",
        "Hauteurs en centaines de ft AMSL (altitude QNH) : 055 = 5 500 ft ; XXX = au-dessus de 15 000 ft (haut de la "
        "carte) ; SFC = sol. Notation sommet/base : « XXX/SFC-055 » = sommet au-dessus de 15 000 ft, base du sol à "
        "5 500 ft selon le relief.",
        "Toutes les masses nuageuses : FEW 1-2/8, SCT 3-4/8, BKN 5-7/8, OVC 8/8, LYR = couches étagées. CB/TCU : ISOL "
        "< 50 %, OCNL 50-75 %, FRQ > 75 %, EMBD = noyés. Qualificatifs : LOC localement, MON sur le relief, VAL dans "
        "les vallées, COT côte, MAR mer, LAN intérieur des terres.",
        "Givrage Ψ (rouge bordeaux) : U à 2 barres intérieures = modéré, 3 barres = fort ; « Ψ LOC Ψ̂ » = modéré, "
        "localement fort. Turbulence : Λ = modérée, Λ̂ (chevron) = forte. L'eau surfondue est la plus probable entre "
        "0 et −10 °C.",
        "Temps : /// pluie, point à queue bruine, ✱ neige, ▽ averse, = brume, ≡ brouillard, ≡ barré brouillard "
        "givrant, pluie/bruine se congelant (symbole barré). Visibilité : V0 < 1,5 km, V1,5 1,5-5 km, V5 5-8 km, "
        "V8 ≥ 8 km. Double pointe violette = relief masqué ; ovale violet = ondes orographiques ; losange avec un "
        "nombre = vent de surface fort (kt).",
        "Isothermes : cartouches « 0° » et « −10° » en centaines de ft AMSL, placés près de la région concernée et "
        "non liés à une zone festonnée : prendre le cartouche le plus proche du point, et les deux voisins pour "
        "encadrer. Deux valeurs pour 0° = isotherme double (inversion) : les deux passages les plus bas, SFC compris.",
        "Ligne festonnée = limite de zone : ses éléments valent pour toute la zone, sauf ceux précédés de LOC, MON, "
        "VAL, COT… Tirets fins = sous-zone. Tirets bleus épais = zone de turbulence ou de vent > 30 kt, décrite par le "
        "numéro encadré dans le cartouche de droite. Lettre encadrée = conditions propres à une sous-zone, EN PLUS de "
        "celles de la zone. Les limites sont indicatives : un terrain à moins de 25 km d'une limite est lu des deux côtés.",
        "Fronts (C froid, W chaud, occlusion, stationnaire) : un front porté est actif, avec turbulence modérée à forte "
        "le long de la surface frontale ; flèche = déplacement (kt), SLW = lent. La TEMSI France intègre les phénomènes "
        "AIRMET (non codés en France). La valeur portée est la plus probable : recouper avec TAF, SIGMET, WINTEM.",
    ],
    "euroc": [
        "Validité : une carte toutes les 3 h à partir de 00 UTC, disponible 4 h avant ; heure en UTC dans le titre.",
        "Niveaux en FL (altitude-pression 1013 hPa), en centaines de ft : « Ψ 150/<100 » = givrage du dessous du FL100 "
        "au FL150, donc jusqu'aux niveaux de JC ; XXX = au-delà des limites de la carte (sous FL100 ou au-dessus de FL450).",
        "Seules les masses nuageuses BKN et OVC sont décrites. « TCU or CB mention implies mod to sev turbulence, icing "
        "and hail » (cartouche du titre). ISOL/OCNL/FRQ/EMBD comme sur la TEMSI France.",
        "Givrage Ψ : 2 barres = modéré, 3 = fort. Turbulence Λ = modérée, Λ̂ = forte ; ovale violet = ondes. Carré bleu "
        "numéroté (tirets bleus épais) = zone de turbulence décrite dans le cartouche de droite (Λ, sommet/base, LOC). "
        "Lettre encadrée (A, B…) = sous-zone décrite dans le cartouche de droite.",
        "Jets en vert (vent ≥ 80 kt) avec le FL du cœur ; cartouches rouges L = tropopause basse (température/FL), "
        "noirs = tropopause ; H/L = centres d'action ; fronts comme sur la TEMSI France.",
    ],
    "sigwx": [
        "Prévision à 24 h (T+24) pour une heure fixe (00, 06, 12, 18 UTC), utilisable de 3 h avant à 3 h après ; "
        "jamais amendée. Zone EUR, FL100 à FL450, niveaux en FL. Lire l'en-tête : heure d'émission et de validité.",
        "Givrage (style 2025) : ligne violette à dents avec fond violet, plus foncé = fort ; cartouche avec le symbole "
        "(2 barres = modéré, 3 = fort) et sommet/base ; XXX = base sous le FL100, donc la zone peut descendre aux "
        "niveaux de JC (le plancher réel n'est pas donné par cette carte).",
        "Turbulence : tirets noirs épais et fond gris (plus foncé = forte), numéro renvoyant à la légende du bas (Λ "
        "modérée, Λ̂ forte, sommet/base). Seules modérée et forte sont dessinées ; la turbulence des CB n'y est pas.",
        "CB : festons rouges avec ISOL/OCNL/FRQ et base/sommet ; « CB implies TS, GR, MOD OR SEV TURB AND ICE ». Les "
        "CB isolés non noyés ne sont pas dessinés.",
        "Jets : trait noir épais, barbules côté basses pressions (demi = 5 kt, plume = 10 kt, fanion = 50 kt), FL du "
        "cœur et épaisseur ≥ 80 kt ; double barre = changement de 20 kt ou 3 000 ft. Tropopause : pointillés bleus "
        "cotés en FL. Pas de fronts sur cette carte.",
        "L'absence de zone ne veut pas dire absence de nuages, de givrage léger ou de CB isolés.",
    ],
    "gramet": [
        "Ligne du bas : route, heure de départ et d'arrivée calculées par autorouter, MODÈLE (GFS ou DWD Icon EU) et "
        "RefTime (run), graduations tous les 50 NM avec l'heure de passage. Comparer à l'heure réelle du vol.",
        "Axe vertical en FL (centaines de ft, atmosphère standard), linéaire en pression : lire les altitudes sur les "
        "traits gris calés tous les 2 000 ft, jamais à l'œil.",
        "Pointillés rouge foncé = isotherme 0 °C ; pointillés verts = −10 °C, −20 °C… Symboles en grille : cercle = "
        "nébulosité en octas (vide 0, plein 8), barbules de vent, flèche magenta = mouvement de l'avion (vent de face, "
        "arrière, travers), chiffre rouge = température. Nuages gris (foncé = couvert, clair = 25 %) ; zone verte = "
        "givrage calculé (indice Ogimet : 30-80 modéré, > 80 fort) ; tiret-point brun = isotache (1 point 25 kt, 2 points "
        "50 kt) ; deux tirets bruns = turbulence modérée, deux tirets et un point = forte, fond ombré si E > 80 ; relief : "
        "brun foncé sous la route, brun clair = point le plus haut à moins de 5 NM.",
        "Limites connues : le GRAMET GFS rate souvent les couches basses fines (stratus) ; les sommets de nuages "
        "peuvent être décalés de 1 000 à 2 000 ft ; le 0 °C et le vent sont en général plus fiables. Pas de zone verte "
        "ne veut pas dire pas de givrage (règle 11).",
    ],
}


def _lcc(la, lo, p1, l0):
    f1 = math.radians(p1)
    n = math.sin(f1)
    F = math.cos(f1) * math.tan(math.pi / 4 + f1 / 2) ** n / n
    r = F / math.tan(math.pi / 4 + math.radians(la) / 2) ** n
    t = n * math.radians(lo - l0)
    return r * math.sin(t), -r * math.cos(t)


def carte_px(nom, la, lo):
    """Latitude/longitude -> pixel sur une carte calée (temsi, euroc, sigwx)."""
    c = CARTES[nom]
    u, v = _lcc(la, lo, *c["pp"])
    sx, sy = c["sx"], c["sy"]
    return sx[0] * u + sx[1] * v + sx[2], sy[0] * u + sy[1] * v + sy[2]


def temsi_px(la, lo):
    return carte_px("temsi", la, lo)


def px_par_km(nom="temsi", la=47.0, lo=3.0):
    a, b = carte_px(nom, la - 0.5, lo), carte_px(nom, la + 0.5, lo)
    return math.hypot(a[0] - b[0], a[1] - b[1]) / 111.2


# --- Contrôle du calage sur les repères imprimés ------------------------------------------------------------
def _gabarit(repere):
    yy, xx = np.mgrid[-6:7, -6:7]
    rr = np.hypot(xx, yy)
    if repere == "anneau":
        t = np.where((rr >= 2.5) & (rr <= 4.2), 1.0, 0.0) - np.where(rr < 2, 0.6, 0.0) - np.where(rr > 5.2, 0.25, 0.0)
    elif repere == "anneau_petit":
        t = np.where((rr >= 1.8) & (rr <= 3.3), 1.0, 0.0) - np.where(rr < 1.5, 0.6, 0.0) - np.where(rr > 4.5, 0.25, 0.0)
    else:
        t = np.where(rr <= 2.6, 1.0, -0.35)
    return t - t.mean()


def _ncc_max(sombre, x, y, gab, rayon=6):
    h = gab.shape[0] // 2
    best, off = -1.0, None
    g = gab / (np.linalg.norm(gab) or 1)
    for dy in range(-rayon, rayon + 1):
        for dx in range(-rayon, rayon + 1):
            cx, cy = int(round(x)) + dx, int(round(y)) + dy
            if cy - h < 0 or cx - h < 0 or cy + h + 1 > sombre.shape[0] or cx + h + 1 > sombre.shape[1]:
                continue
            w = sombre[cy - h:cy + h + 1, cx - h:cx + h + 1]
            w = w - w.mean()
            n = np.linalg.norm(w)
            if n == 0:
                continue
            s = float((w * g).sum() / n)
            if s > best:
                best, off = s, (dx, dy)
    return best, off


def controle_calage(im, nom):
    """Cherche le repère imprimé (anneau ou point) près de la position calculée de chaque point de contrôle."""
    c = CARTES[nom]
    sombre = 255.0 - np.asarray(im.convert("L"), dtype=float)
    gab = _gabarit(c["repere"])
    det = {}
    for code, (la, lo) in c["controle"].items():
        x, y = carte_px(nom, la, lo)
        s, off = _ncc_max(sombre, x, y, gab)
        det[code] = {"score": round(s, 2), "ecart_px": None if off is None else round(math.hypot(*off), 1)}
    seuil = c.get("seuil", 0.45)
    bons = [d for d in det.values() if d["score"] >= seuil and d["ecart_px"] is not None and d["ecart_px"] <= 6]
    ok = len(bons) >= max(3, int(0.6 * len(det)))
    return {"ok": ok, "trouves": len(bons), "points": len(det), "detail": det}


# --- outils communs ------------------------------------------------------------------------------------------
_POLICES = {}


def _police(taille=15):
    """Police avec accents (DejaVu si présente, sinon police par défaut de Pillow)."""
    if taille not in _POLICES:
        from PIL import ImageFont
        for chemin in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf"):
            try:
                _POLICES[taille] = ImageFont.truetype(chemin, taille)
                break
            except OSError:
                continue
        else:
            try:
                _POLICES[taille] = ImageFont.load_default(size=taille)
            except TypeError:
                _POLICES[taille] = ImageFont.load_default()
    return _POLICES[taille]


def _tuile(im, box, zoom, nom, out, titre):
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(im.width, x1), min(im.height, y1)
    t = im.crop((x0, y0, x1, y1))
    if zoom != 1:
        t = t.resize((int(t.width * zoom), int(t.height * zoom)), Image.LANCZOS)
    cadre = Image.new("RGB", (t.width, t.height + 26), "white")
    cadre.paste(t, (0, 26))
    d = ImageDraw.Draw(cadre)
    d.text((6, 4), f"{titre}  [pixels {x0},{y0} – {x1},{y1} ; zoom ×{zoom:g}]", fill=(0, 0, 0), font=_police(15))
    chemin = os.path.join(out, nom)
    cadre.save(chemin)
    return {"fichier": chemin, "titre": titre, "box": [x0, y0, x1, y1], "zoom": zoom}


def _grille(boite, ncol, nlig, recouvrement):
    x0, y0, x1, y1 = boite
    w, h = (x1 - x0) / ncol, (y1 - y0) / nlig
    for j in range(nlig):
        for i in range(ncol):
            yield (i, j, (x0 + i * w - recouvrement, y0 + j * h - recouvrement,
                          x0 + (i + 1) * w + recouvrement, y0 + (j + 1) * h + recouvrement))


def _fiche(out, entete, legende, tuiles, consignes, tableaux, mesures=None):
    lignes = [f"# {entete}", "", "## Légende à appliquer (comparer chaque symbole à la légende imprimée, zoomée)", ""]
    lignes += [f"- {x}" for x in legende]
    lignes += ["", "## Consignes", ""] + [f"- {c}" for c in consignes]
    if mesures:
        lignes += ["", "## Mesures automatiques (aide : à confirmer sur les tuiles)", ""] + mesures
    lignes += ["", "## Tuiles à ouvrir, une par une", ""]
    lignes += [f"- [ ] `{os.path.basename(t['fichier'])}` : {t['titre']}" for t in tuiles]
    for titre, colonnes, lignes_pre in tableaux:
        lignes += ["", f"## {titre}", "", "| " + " | ".join(colonnes) + " |", "|" + "---|" * len(colonnes)]
        lignes += lignes_pre or [""]
    with open(os.path.join(out, "fiche_lecture.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lignes) + "\n")
    with open(os.path.join(out, "tuiles.json"), "w", encoding="utf-8") as f:
        json.dump(tuiles, f, ensure_ascii=False, indent=1)


def _points(codes, escales=None):
    import route as R
    if not codes:
        return []
    pts = R.parse_route(codes.replace(" ", ","), escales or {})
    return [(p.code, p.lat, p.lon) for p in pts]


def _nom_fichier(code):
    return "".join(ch if ch.isalnum() else "_" for ch in code)


def _dans(box, x, y):
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _croix(d, x, y, k, cercles, couleur=(255, 0, 255)):
    """Repère du terrain : croix ouverte au centre (le symbole dessous reste visible) et cercles pointillés."""
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        d.line([(x + dx * 6, y + dy * 6), (x + dx * 22, y + dy * 22)], fill=couleur, width=2)
    for km in cercles:
        r = km * k
        n = max(24, int(2 * math.pi * r / 10))
        for i in range(0, n, 2):
            a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
            d.line([(x + r * math.cos(a0), y + r * math.sin(a0)), (x + r * math.cos(a1), y + r * math.sin(a1))],
                   fill=couleur, width=1)
        d.text((x + r * 0.71 + 3, y - r * 0.71 - 12), f"{km} km", fill=couleur, font=_police(12))


# --- Cartes calées : TEMSI France, TEMSI EUROC, SIGWX ---------------------------------------------------------
def lire_carte(nom, image, route, out, terrains="", couloir_km=COULOIR_KM):
    c = CARTES[nom]
    os.makedirs(out, exist_ok=True)
    im = Image.open(image).convert("RGB")
    ctrl = {"ok": False, "trouves": 0, "points": 0, "detail": {}}
    if im.size == c["taille"]:
        ctrl = controle_calage(im, nom)
    cale = ctrl["ok"]
    if not cale:
        print(f"ATTENTION : calage {nom} NON vérifié (taille {im.size}, repères trouvés {ctrl['trouves']}/"
              f"{ctrl['points']}) : route et terrains non tracés, lecture par tuiles seulement.", file=sys.stderr)
    pts = _points(route) if (route and cale) else []
    extra = [p for p in _points(terrains) if p[0] not in {q[0] for q in pts}] if (terrains and cale) else []
    k = px_par_km(nom)
    brut = im.copy()                      # sans tracé, pour les tuiles de terrain
    d = ImageDraw.Draw(im)
    xy = [carte_px(nom, la, lo) for _, la, lo in pts]
    if len(xy) >= 2:
        for (xa, ya), (xb, yb) in zip(xy, xy[1:]):
            L = math.hypot(xb - xa, yb - ya) or 1
            nx, ny = -(yb - ya) / L * couloir_km * k, (xb - xa) / L * couloir_km * k
            for s in (-1, 1):
                n_ = max(2, int(L // 12))
                for i in range(0, n_, 2):
                    p0 = (xa + (xb - xa) * i / n_ + s * nx, ya + (yb - ya) * i / n_ + s * ny)
                    p1 = (xa + (xb - xa) * (i + 1) / n_ + s * nx, ya + (yb - ya) * (i + 1) / n_ + s * ny)
                    d.line([p0, p1], fill=(255, 0, 255), width=1)
        d.line(xy, fill=(255, 0, 255), width=2)
    for code, la, lo in pts + extra:
        x, y = carte_px(nom, la, lo)
        d.ellipse([x - 6, y - 6, x + 6, y + 6], outline=(255, 0, 255), width=2)
        d.text((x + 9, y - 17), code, fill=(255, 0, 255), font=_police(14))
    tuiles = []
    apercu = im.resize((im.width // 2, im.height // 2), Image.LANCZOS)
    p = os.path.join(out, "00_apercu_route.png")
    apercu.save(p)
    tuiles.append({"fichier": p, "titre": "Aperçu (orientation seulement : ne rien lire à cette échelle)"})
    for nc, box in c["cartouches"].items():
        tuiles.append(_tuile(im, box, 1.5 if (box[2] - box[0]) < 1000 else 1.0, f"01_{nc}.png", out,
                             f"Cartouche : {nc} (validité, légende)"))
    # une tuile centrée sur chaque terrain, sur l'image sans tracé de route (repère ouvert au centre)
    reperage = []
    R = c["rayon_terrain_km"] * k
    for i, (code, la, lo) in enumerate(pts + extra):
        x, y = carte_px(nom, la, lo)
        role = "route" if i < len(pts) else "terrain ajouté"
        if not _dans(c["carte"], x, y):
            reperage.append((code, role, "HORS CARTE", None))
            continue
        masque = [nc for nc, b in c["cartouches"].items() if _dans(b, x, y)]
        t = brut.copy()
        _croix(ImageDraw.Draw(t), x, y, k, c["cercles_km"])
        tl = _tuile(t, (x - R, y - R, x + R, y + R), c["zoom_terrain"], f"05_terrain_{i + 1:02d}_{_nom_fichier(code)}.png", out,
                    f"Terrain {code} ({role}) : croix au terrain, cercles {' et '.join(str(v) for v in c['cercles_km'])} km")
        tuiles.append(tl)
        reperage.append((code, role, "SOUS UN CARTOUCHE (" + ", ".join(masque) + ")" if masque else "sur la carte",
                         tl["fichier"]))
    for i, j, box in _grille(c["carte"], 3, 3, 60):
        tuiles.append(_tuile(im, box, c["zoom_grille"], f"10_grille_{j}{i}.png", out, f"Grille ligne {j + 1} colonne {i + 1}"))
    n = 0
    pas = 220
    for (xa, ya), (xb, yb) in zip(xy, xy[1:]):
        L = math.hypot(xb - xa, yb - ya)
        m = max(1, int(L // pas) + 1)
        for s in range(m):
            f = (s + 0.5) / m
            cx, cy = xa + (xb - xa) * f, ya + (yb - ya) * f
            n += 1
            tuiles.append(_tuile(im, (cx - 260, cy - 190, cx + 260, cy + 190), c["zoom_couloir"],
                                 f"20_couloir_{n:02d}.png", out, f"Couloir de route n°{n} (±{couloir_km} km en pointillés)"))
    consignes = [
        f"Calage : {c['calage']} ; contrôle sur cette image : {ctrl['trouves']}/{ctrl['points']} repères retrouvés "
        f"({'calage vérifié' if cale else 'CALAGE NON VÉRIFIÉ : ne pas utiliser les positions tracées'}). Précision "
        f"annoncée ±{c['precision_km']} km.",
        "Lire d'abord les cartouches (validité en toutes lettres, légende), puis CHAQUE tuile de terrain, puis la grille "
        "et le couloir. Pour chaque terrain : remplir une ligne du tableau « Repérage par terrain ».",
        "Repérage d'un terrain : 1) dans quelle zone festonnée est la croix (suivre le feston jusqu'à fermer la zone, "
        "au besoin sur les tuiles voisines) ; 2) lire TOUS les éléments de cette zone, et de la sous-zone lettrée si la "
        "croix y est ; 3) zone numérotée (tirets bleus) qui couvre la croix ; 4) cartouche d'isothermes le plus proche "
        "(TEMSI France) ; 5) ce qui se trouve dans le premier cercle et dans le second, et de quel côté ; 6) si une "
        "limite de zone passe dans le premier cercle : lire les deux zones et retenir la plus défavorable.",
        "Un terrain HORS CARTE ou SOUS UN CARTOUCHE n'est pas couvert par cette carte : le dire et prendre une autre "
        "carte (EUROC ou SIGWX au-dessus du FL100, sources du skill en dessous).",
        "Deuxième passe par type de symbole (tous les Ψ, puis les Λ, les isothermes, les zones numérotées, les fronts) "
        "sur toutes les tuiles. Un symbole illisible même zoomé : « illisible », jamais interprété.",
    ]
    tableaux = [
        ("Repérage par terrain (une ligne par terrain)",
         ["Terrain", "Statut", "Zone qui le contient (et sous-zone)", "Éléments de la zone (nuages, Ψ, Λ, temps, visi)",
          "Zone numérotée", "Isothermes 0 °C / −10 °C", "Dans les cercles (côté)", "Limite à moins de 25 km ?"],
         [f"| {code} ({role}) | {statut} |  |  |  |  |  |  |" for code, role, statut, _ in reperage]),
        ("Inventaire de la carte (tout ce qui est vu, même hors route)",
         ["Tuile", "Élément (tel qu'écrit)", "Signification", "Niveaux", "Zone", "Position / route"], None),
    ]
    _fiche(out, f"Lecture {c['nom']} – {os.path.basename(image)}", LEGENDES[nom], tuiles, consignes, tableaux)
    res = {"carte": nom, "tuiles": len(tuiles), "dossier": out, "calage_verifie": cale,
           "controle": f"{ctrl['trouves']}/{ctrl['points']}", "px_par_km": round(k, 3),
           "terrains": {code: statut for code, _, statut, _ in reperage},
           "points": {code: [round(v) for v in carte_px(nom, la, lo)] for code, la, lo in pts + extra}}
    print(json.dumps(res, ensure_ascii=False))
    return res


def lire_temsi(image, route, out, couloir_km=COULOIR_KM, terrains=""):
    return lire_carte("temsi", image, route, out, terrains, couloir_km)


# --- GRAMET autorouter (gabarit 2560 x 1810) -----------------------------------------------------------------
# Axe vertical identique d'une image à l'autre (vérifié sur 3 GRAMET le 10/12/2026), linéaire en pression :
# étiquettes 0 (1013 hPa) y=1594,5 ; 50 (843) 1313,5 ; 100 (697) 1072 ; 200 (466) 690,5 ; 300 (301) 418,5 ;
# 400 (188) 231,5 ; 600 (72) 40,5. Axe horizontal linéaire en NM : départ x=137, arrivée x=2497 (graduations
# « 50 », « 100 »… de la ligne du bas). Contrôle du 10/12/2026 : le 0 °C mesuré sur les GRAMET GFS et ICON
# s'écarte de 0 à 600 ft des profils ICON-EU et ECMWF du dépôt aux mêmes points et heures.
_GR_PTS = [(1013.25, 1594.5), (843.0, 1313.5), (697.0, 1072.0), (466.0, 690.5), (301.0, 418.5), (188.0, 231.5),
           (72.0, 40.5)]
GR_X0, GR_X1 = 137, 2497


def _reg_lin(pts):
    n = len(pts)
    mx = sum(p for p, _ in pts) / n
    my = sum(y for _, y in pts) / n
    a = sum((p - mx) * (y - my) for p, y in pts) / sum((p - mx) ** 2 for p, _ in pts)
    return a, my - a * mx


_GR_A, _GR_B = _reg_lin(_GR_PTS)


def pression_isa(ft):
    return 1013.25 * (1 - 2.25577e-5 * ft * 0.3048) ** 5.25588


def gramet_y(ft):
    """Altitude (ft, atmosphère standard) -> ordonnée sur le GRAMET autorouter."""
    return _GR_A * pression_isa(ft) + _GR_B


def gramet_ft(y):
    """Ordonnée sur le GRAMET -> altitude (ft, atmosphère standard)."""
    p = (y - _GR_B) / _GR_A
    return (1 - (p / 1013.25) ** (1 / 5.25588)) / 2.25577e-5 / 0.3048


def gramet_x(nm, total_nm, x0=GR_X0, x1=GR_X1):
    return x0 + (x1 - x0) * nm / total_nm


def mesure_isotherme_0(im, total_nm, pas_nm=10.0, plafond_ft=16000):
    """Mesure l'isotherme 0 °C (pointillés rouge foncé) : altitudes trouvées tous les pas_nm.

    Ne retient que les tirets (composantes d'au plus 4 px de haut et d'au moins 5 px de long) : les étiquettes de
    température et le relief sont écartés. Résultat indicatif, à confirmer sur la tuile.
    """
    from scipy import ndimage
    a = np.asarray(im.convert("RGB"), dtype=int)
    R, G, B = a[..., 0], a[..., 1], a[..., 2]
    ytop = int(gramet_y(plafond_ft))
    masque = ((R > 70) & (R < 175) & (G < 45) & (B < 55))[ytop:1600, GR_X0:GR_X1 + 1]
    lab, n = ndimage.label(masque)
    garde = np.zeros(n + 1, bool)
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        garde[i] = h <= 4 and w >= 5
    tirets = garde[lab]
    res = []
    nm = 0.0
    while nm <= total_nm + 0.01:
        x = int(round(gramet_x(nm, total_nm))) - GR_X0
        ys = np.where(tirets[:, max(0, x - 14):x + 15].any(axis=1))[0] + ytop
        groupes = []
        for y in ys:
            if groupes and y - groupes[-1][-1] <= 3:
                groupes[-1].append(y)
            else:
                groupes.append([y])
        res.append((round(nm), sorted({int(round(gramet_ft(float(np.mean(g))), -2)) for g in groupes})))
        nm += pas_nm
    return res


def lire_gramet(image, route, alts, out, escales=None):
    import route as R
    os.makedirs(out, exist_ok=True)
    im = Image.open(image).convert("RGB")
    gabarit_ok = im.size == (2560, 1810)
    if not gabarit_ok:
        print(f"ATTENTION : taille {im.size}, gabarit attendu (2560, 1810) : calage non garanti.", file=sys.stderr)
    brut = im.copy()
    d = ImageDraw.Draw(im)
    pts = R.parse_route(route.replace(" ", ","), escales or {})
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + R.gc_nm(a, b))
    total = cum[-1] or 1.0
    for ft in (2000, 4000, 6000, 8000, 10000, 12000):
        y = gramet_y(ft)
        d.line([(GR_X0, y), (GR_X1, y)], fill=(120, 120, 120), width=1)
        d.text((GR_X0 + 4, y - 16), f"{ft} ft", fill=(60, 60, 60), font=_police(14))
    for p, c in zip(pts, cum):
        x = gramet_x(c, total)
        d.line([(x, 60), (x, 1612)], fill=(255, 0, 255), width=1)
        d.text((x + 4, 64), f"{p.code} {c:.0f} NM", fill=(255, 0, 255), font=_police(16))
        elev = getattr(p, "elev_ft", None)
        if elev is not None:                         # altitude du terrain : petit trait magenta épais
            y = gramet_y(elev)
            d.line([(x - 30, y), (x + 30, y)], fill=(255, 0, 255), width=4)
            d.text((x + 34, y - 9), f"{p.code} {elev:.0f} ft", fill=(255, 0, 255), font=_police(14))
    alts = alts or []
    for i, ft in enumerate(alts):     # croisière : un trait rouge par tronçon
        xa, xb = (gramet_x(cum[i], total), gramet_x(cum[i + 1], total)) if i + 1 < len(cum) else (GR_X0, GR_X1)
        y = gramet_y(ft)
        d.line([(xa, y), (xb, y)], fill=(230, 0, 0), width=2)
        d.text((xa + 6, y + 4), f"croisière {ft} ft", fill=(230, 0, 0), font=_police(14))
    tuiles = [_tuile(im, (0, 1630, 2560, 1810), 1.0, "01_legende_bas.png", out,
                     "Ligne du bas : route, heures, MODÈLE, RefTime, graduations NM (à lire en premier)")]
    apercu = im.resize((im.width // 2, im.height // 2), Image.LANCZOS)
    p = os.path.join(out, "00_apercu.png")
    apercu.save(p)
    tuiles.append({"fichier": p, "titre": "Aperçu (orientation seulement)"})
    yhaut = gramet_y(16000) - 20
    for i, (pt, c) in enumerate(zip(pts, cum)):        # une tuile par terrain : ±25 NM, sol à 12 000 ft
        x = gramet_x(c, total)
        dx = 25 / total * (GR_X1 - GR_X0)
        tuiles.append(_tuile(im, (x - dx, gramet_y(12000) - 20, x + dx, 1625), 2.0,
                             f"05_terrain_{i + 1:02d}_{_nom_fichier(pt.code)}.png", out,
                             f"Terrain {pt.code} ({c:.0f} NM) ±25 NM, sol à 12 000 ft : le terrain est-il dans un nuage ?"))
    pas = 50.0
    n = int(math.ceil(total / pas))
    for s in range(n):
        a, b = s * pas, min(total, (s + 1) * pas)
        xa, xb = gramet_x(a, total) - 40, gramet_x(b, total) + 40
        tuiles.append(_tuile(im, (xa, yhaut, xb, 1625), 1.6, f"10_tranche_{s + 1:02d}.png", out,
                             f"Tranche {a:.0f}-{b:.0f} NM, sol à 16 000 ft"))
    tuiles.append(_tuile(im, (GR_X0 - 10, 40, GR_X1 + 10, yhaut + 40), 0.8, "20_haute_altitude.png", out,
                         "Au-dessus de 16 000 ft (contexte : tropopause, jet)"))
    iso = mesure_isotherme_0(brut, total) if gabarit_ok else []
    mesures = [f"- Graduations attendues (route de {total:.1f} NM) : " +
               ", ".join(f"{v} NM à x={gramet_x(v, total):.0f}" for v in range(50, int(total) + 1, 50)) +
               ". Si les graduations de la ligne du bas tombent ailleurs, la distance d'autorouter diffère : "
               "repositionner les terrains d'après les graduations."]
    if iso:
        mesures.append("- Isotherme 0 °C mesuré (pointillés rouge foncé), en ft : " +
                       " ; ".join(f"{nm} NM : {'/'.join(str(v) for v in al) if al else '—'}" for nm, al in iso) +
                       ". Plusieurs valeurs = inversion (plusieurs passages) ou bruit : vérifier sur la tranche.")
    consignes = [
        "Lire d'abord la ligne du bas : modèle, RefTime, heures calculées par autorouter (escale non comptée).",
        "Puis CHAQUE tuile de terrain : le trait magenta épais est l'altitude du terrain. Le terrain est-il dans une "
        "couche nuageuse, sous une base, au-dessus d'un sommet ? À quelle température (0 °C au-dessus ou au-dessous) ?",
        "Puis CHAQUE tranche de 50 NM : base et sommet de chaque couche (lus sur les traits gris), 0 °C et autres "
        "isothermes, zones vertes, zones de turbulence (tirets bruns fermés, fond ombré) et isotaches, précipitations, "
        "convection, vent à la croisière, relief. Comparer chaque élément à la croisière (trait rouge) : dans, au-dessus "
        "ou au-dessous, et à quelle distance verticale (une turbulence 600 ft au-dessus de la croisière se signale).",
        "Confronter la lecture aux mesures automatiques ci-dessus ; un écart de plus de 500 ft se relit au zoom.",
        "Pas de zone verte ne veut pas dire pas de givrage (règle 11). Un symbole illisible : « illisible ».",
    ]
    tableaux = [
        ("Repérage par terrain", ["Terrain (NM)", "Altitude terrain", "Nuages au terrain (base-sommet)", "0 °C",
                                  "Terrain dans un nuage ?", "Précip./turbulence"],
         [f"| {p.code} ({c:.0f}) | {getattr(p, 'elev_ft', '?')} ft |  |  |  |  |" for p, c in zip(pts, cum)]),
        ("Inventaire par tranche", ["Tranche (NM)", "Nuages (base-sommet ft)", "0 °C / −10 °C (ft)", "Givrage dessiné",
                                    "Turbulence / isotaches", "Précip./convection", "Croisière : dans / au-dessus / sous"],
         None),
    ]
    _fiche(out, f"Lecture GRAMET – {os.path.basename(image)}", LEGENDES["gramet"], tuiles, consignes, tableaux, mesures)
    res = {"tuiles": len(tuiles), "dossier": out, "total_nm": round(total, 1),
           "points": {p.code: round(c, 1) for p, c in zip(pts, cum)},
           "y_croisiere": {ft: round(gramet_y(ft)) for ft in alts},
           "isotherme_0": iso}
    print(json.dumps(res, ensure_ascii=False))
    return res


def lire_generique(image, out, ncol=3, nlig=3, zoom=1.6):
    os.makedirs(out, exist_ok=True)
    im = Image.open(image).convert("RGB")
    tuiles = []
    apercu = im.resize((im.width // 2, im.height // 2), Image.LANCZOS)
    p = os.path.join(out, "00_apercu.png")
    apercu.save(p)
    tuiles.append({"fichier": p, "titre": "Aperçu (orientation seulement)"})
    for i, j, box in _grille((0, 0, im.width, im.height), ncol, nlig, 60):
        tuiles.append(_tuile(im, box, zoom, f"10_grille_{j}{i}.png", out, f"Grille ligne {j + 1} colonne {i + 1}"))
    _fiche(out, f"Lecture – {os.path.basename(image)}", ["Lire la légende imprimée sur la carte."], tuiles,
           ["Carte non calée : repérer les terrains d'après les repères imprimés (codes OACI, lettres des villes, "
            "quadrillage). Ouvrir chaque tuile ; « illisible » si besoin."],
           [("Inventaire", ["Tuile", "Élément (tel qu'écrit)", "Signification", "Niveaux", "Position / route"], None)])
    print(json.dumps({"tuiles": len(tuiles), "dossier": out}, ensure_ascii=False))
    return tuiles


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for nom in ("temsi", "euroc", "sigwx"):
        t = sub.add_parser(nom)
        t.add_argument("--image", required=True)
        t.add_argument("--route", default="")
        t.add_argument("--terrains", default="", help="terrains à repérer en plus (dégagements, voisins), ex. LFLB,LSGG")
        t.add_argument("--couloir-km", type=float, default=COULOIR_KM)
        t.add_argument("--out", required=True)
    g = sub.add_parser("gramet")
    g.add_argument("--image", required=True)
    g.add_argument("--route", required=True)
    g.add_argument("--alt", default="", help="altitudes de croisière par tronçon, ex. 10000,8500")
    g.add_argument("--out", required=True)
    u = sub.add_parser("tuiles")
    u.add_argument("--image", required=True)
    u.add_argument("--out", required=True)
    u.add_argument("--colonnes", type=int, default=3)
    u.add_argument("--lignes", type=int, default=3)
    a = ap.parse_args(argv)
    if a.cmd in CARTES:
        lire_carte(a.cmd, a.image, a.route, a.out, a.terrains, a.couloir_km)
    elif a.cmd == "gramet":
        lire_gramet(a.image, a.route, [int(x) for x in a.alt.split(",") if x.strip()], a.out)
    else:
        lire_generique(a.image, a.out, a.colonnes, a.lignes)


if __name__ == "__main__":
    main()
