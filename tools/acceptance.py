#!/usr/bin/env python3
"""
Contrôle d'acceptation d'un brief PDF (audit du 6/12/2026, §8) : vérifie sur le TEXTE du PDF que les
règles corrigées sont appliquées. Sert à comparer deux briefs faits sur les mêmes données (avant/après)
et à éviter qu'une version « plus jolie » régresse sur le fond.

  python tools/acceptance.py ancien.pdf nouveau.pdf
"""
from __future__ import annotations

import re
import sys

CRITERES = [
    # Critères CONDITIONNELS (corrigé le 7/12) : un brief sans TAF partiel, sans estimation ISA ou sans référence
    # de surface n'a pas à en parler ; il échoue seulement s'il en a une et ne l'étiquette pas.
    ("3.7", "TAF partiel signalé, aucun groupe reconstruit",
     lambda t: "suite non récupérée" not in t and ("TAF incomplet" not in t or "ni reconstruits" in t)
     and not re.search(r"(?<![a-zé])partiel(?!le)", t.split("Matrice des sources")[0]) or "ni reconstruits" in t),
    ("3.9", "groupes TAF datés face à l'heure de passage (expiré / actif / à venir)",
     lambda t: "expiré" in t and ("à venir" in t or "actif" in t)),
    ("3.10", "âge des METAR à l'heure de passage et usage",
     lambda t: "à l'heure de passage" in t
     and any(u in t for u in ("observation actuelle", "tendance récente", "trop ancienne"))),
    ("3.8", "proxy LFPO identifié comme tel",
     lambda t: re.search(r"PROXY|proxy de LFPN", t) is not None),
    ("3.3", "température en altitude étiquetée avec méthode et plage",
     lambda t: "Températures en altitude : estimations étiquetées" in t
     and ("profil (mesure ou modèle)" in t or "estimation ISA simplifiée" in t)
     and ("estimation ISA simplifiée" not in t or "Enveloppe" in t or "scénarios de sensibilité" in t)),
    ("3.4", "référence de surface marquée très incertaine",
     lambda t: "Températures en altitude : estimations étiquetées" in t
     and ("extrapolation depuis la surface" not in t or ("SURFACE" in t and "très incertaine" in t))),
    ("3.6", "PIREP : statut et couverture, sans effet rassurant",
     lambda t: "couverture" in t and "n'améliore pas l'indice" in t),
    ("3.2a", "aucun pourcentage présenté comme faisabilité ou probabilité",
     lambda t: re.search(r"[Ff]aisabilit[ée].{0,40}?\d+ ?%", t) is None),
    ("3.2b", "base du verdict en mots et complétude des sources, sans indice /100 (revue du 10/12/2026)",
     lambda t: "Base du verdict" in t and "Complétude des sources" in t and "/100" not in t),
    ("3.15", "contexte opérationnel séparé de la météo",
     lambda t: "Contexte opérationnel (hors météo" in t),
    ("3.16", "validité motivée par un produit nommé",
     lambda t: re.search(r"[Vv]alable jusqu'à.{0,200}?(TAF|run|bulletin|motif)", t) is not None),
    ("3.11", "enveloppe de montée et de descente",
     lambda t: "Enveloppes verticales de montée et de descente" in t),
    ("§7", "historique des versions",
     lambda t: "Historique des versions" in t),
    ("H.1", "toute heure AM/PM porte le nom du fuseau ; les autres sont en Z (demande de JC, 10/12/2026)",
     lambda t: re.search(r"\b\d{1,2}:\d{2} ?[AP]M\b(?!\s*(Paris|loc\.))", t) is None),
]


# Audit du brief 20261206-2314 (ChatGPT, 6/12/2026 23h34)
CRITERES_AUDIT2 = [
    ("A2.1", "met.no présenté comme conditions de surface, jamais comme air en altitude",
     lambda t: not any(not re.search(r"AROME|ICON|ECMWF|GFS|profil", t[max(0, m.start() - 25):m.end()])
                       for m in re.finditer(r"air (très )?sec[^.]{0,90}?met\.no", t))
     and re.search(r"met\.no[^.]{0,60}au-dessus de l'inversion", t) is None),
    ("A2.2", "base connue, sommet inconnu : pas d'épaisseur inventée",
     lambda t: re.search(r"\b1440-10000 ft", t) is None
     and (re.search(r"sommet inconnu(?! n'est jamais)", t) is None or "intersection non résolue" in t)),
    ("A2.4", "plage thermique nommée « scénarios de sensibilité », pas intervalle",
     lambda t: "scénarios de sensibilité" in t and "pas un intervalle de confiance" in t),
    ("A2.5", "groupe TAF hors heure prévue séparé de la lecture prudente",
     lambda t: "Annoncé à l'heure prévue" in t and "Lecture prudente" in t),
    ("A2.6", "TAF supersédé ou résumé seul nommé tel quel (pas « trop ancien »)",
     lambda t: re.search(r"trop ancien\b", t) is None),     # « trop ancienne » (usage d'un METAR) reste permis
    ("A2.7", "aucun statut de phase « ok » ; statuts probants",
     lambda t: re.search(r"(?<!« )\bok\b(?! »)", t.split("Météo par phase")[-1][:3000]) is None
     and ("aucun signal défavorable" in t or "non évalué" in t)),
    ("A3.1", "calcul de complétude publié",
     lambda t: "Calcul de la complétude des sources" in t),
    ("A3.2", "échéance estimée avec fenêtre et origine",
     lambda t: "heure d'émission estimée" not in t or ("ESTIMATION" in t and "hypothèse de cycle" in t)),
    ("A3.3", "âge de la consultation SIGMET",
     lambda t: "consulté il y a" in t and "reconsulter avant le vol" in t),
    ("A3.6", "temps de calcul et délai depuis la demande distingués",
     lambda t: "temps de calcul" in t and "délai depuis la demande" in t),
]


def text_of(pdf):
    from pypdf import PdfReader
    return "\n".join(p.extract_text() or "" for p in PdfReader(pdf).pages)


def check(pdf, criteres=None):
    t = " ".join(text_of(pdf).split())           # espaces et retours à la ligne normalisés
    t = t.split("Historique des versions pour ce vol")[0] + (" Historique des versions"
                                                             if "Historique des versions" in t else "")
    return [(ref, lib, bool(fn(t))) for ref, lib, fn in (CRITERES if criteres is None else criteres)]


def main():
    for titre, crit in (("Audit 1 (brief 1726)", CRITERES), ("Audit 2 (brief 2314)", CRITERES_AUDIT2)):
        res = [check(p, crit) for p in sys.argv[1:]]
        print(f"--- {titre}")
        print("audit  critère" + "".join(f" | {i + 1}" for i in range(len(res))))
        for k, (ref, lib, _) in enumerate(crit):
            print(f"{ref:6s} {lib[:62]:62s}" + "".join(f" | {'OK' if r[k][2] else '--'}" for r in res))
        for i, (p, r) in enumerate(zip(sys.argv[1:], res)):
            print(f"{i + 1}: {sum(x[2] for x in r)}/{len(r)}  {p}")


if __name__ == "__main__":
    main()
