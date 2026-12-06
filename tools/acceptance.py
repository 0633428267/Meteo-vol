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
    ("3.7", "TAF partiel signalé, aucun groupe reconstruit",
     lambda t: "partiel" in t and "ni reconstruits" in t and "OVC012" not in t and "suite non récupérée" not in t),
    ("3.9", "groupes TAF datés face à l'heure de passage (expiré / actif / à venir)",
     lambda t: "expiré" in t and ("à venir" in t or "actif" in t)),
    ("3.10", "âge des METAR à l'heure de passage et usage",
     lambda t: "à l'heure de passage" in t and "trop ancienne" in t),
    ("3.8", "proxy LFPO identifié comme tel",
     lambda t: re.search(r"PROXY|proxy de LFPN", t) is not None),
    ("3.3", "température en altitude étiquetée avec méthode et enveloppe",
     lambda t: "estimation ISA simplifiée" in t and "Enveloppe" in t),
    ("3.4", "référence de surface marquée très incertaine",
     lambda t: "SURFACE" in t and "très incertaine" in t),
    ("3.6", "PIREP : statut et couverture, sans effet rassurant",
     lambda t: "couverture" in t and "n'améliore pas l'indice" in t),
    ("3.2a", "aucun pourcentage présenté comme faisabilité ou probabilité",
     lambda t: re.search(r"[Ff]aisabilit[ée].{0,40}?\d+ ?%", t) is None),
    ("3.2b", "indice heuristique et complétude des sources séparés du verdict",
     lambda t: "Indice heuristique" in t and "Complétude des sources" in t),
    ("3.15", "contexte opérationnel séparé de la météo",
     lambda t: "Contexte opérationnel (hors météo" in t),
    ("3.16", "validité motivée par un produit nommé",
     lambda t: re.search(r"[Vv]alable jusqu'à.{0,200}?(TAF|run|bulletin|motif)", t) is not None),
    ("3.11", "enveloppe de montée et de descente",
     lambda t: "Enveloppes verticales de montée et de descente" in t),
    ("§7", "historique des versions",
     lambda t: "Historique des versions" in t),
]


def text_of(pdf):
    from pypdf import PdfReader
    return "\n".join(p.extract_text() or "" for p in PdfReader(pdf).pages)


def check(pdf):
    t = " ".join(text_of(pdf).split())           # espaces et retours à la ligne normalisés
    t = t.split("Historique des versions pour ce vol")[0] + (" Historique des versions"
                                                             if "Historique des versions" in t else "")
    return [(ref, lib, bool(fn(t))) for ref, lib, fn in CRITERES]


def main():
    res = [check(p) for p in sys.argv[1:]]
    head = "audit  critère" + "".join(f" | {i + 1}" for i in range(len(res)))
    print(head)
    for k, (ref, lib, _) in enumerate(CRITERES):
        print(f"{ref:6s} {lib[:62]:62s}" + "".join(f" | {'OK' if r[k][2] else '--'}" for r in res))
    for i, (p, r) in enumerate(zip(sys.argv[1:], res)):
        print(f"{i + 1}: {sum(x[2] for x in r)}/{len(r)}  {p}")


if __name__ == "__main__":
    main()
