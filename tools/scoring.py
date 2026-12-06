"""
Verdict, indice heuristique météo, complétude des sources, validité motivée, enveloppe montée /
descente (backlog B5, audit 3.2, 3.6, 3.8, 3.11, 3.16).

Principes :
- L'indice n'est PAS une probabilité : c'est un barème publié, non calibré.
- Asymétrie : une donnée manquante ne peut jamais rendre un vol plus faisable. Un critère no-go établi
  par des données disponibles reste NO-GO même si d'autres données manquent ; sans critère no-go, une
  donnée critique manquante rend l'indice N/D et le verdict INDÉTERMINÉ.
- Aucune absence (pas de PIREP, pas de SIGMET, pas de précipitation) n'améliore l'indice : la fonction
  n'a tout simplement pas d'entrée pour cela.
"""
from __future__ import annotations

import datetime as dt

STATUTS = {  # valeur pour la complétude (barème publié dans le PDF)
    "complet": 1.0,
    "supersédé": 0.5,          # texte brut complet, mais une émission plus récente existe (audit 2, 2.6)
    "partiel": 0.5,            # texte brut tronqué
    "résumé seul": 0.25,       # contenu connu seulement par un résumé de l'outil de récupération
    "récupéré mais obsolète": 0.0,
    "inexploitable": 0.0,      # récupéré et à jour, mais sans information (webcam de nuit)
    "échec": 0.0, "non accessible": 0.0, "non consulté": 0.0, "hors domaine": 0.0, "absent": 0.0,
    "trop ancien": 0.0,        # ancien nom de « récupéré mais obsolète »
}

# Statuts de phase (audit 2, 2.7) : « ok » n'existe plus. Une phase favorable s'écrit « aucun signal
# défavorable (sources consultées) » et doit citer au moins une preuve directe et du bon niveau.
FAVORABLE = "aucun signal défavorable (sources consultées)"
NON_EVALUE = "non évalué (couverture insuffisante)"
RISQUE = "risque possible (inféré)"
PHASE_STATUTS = ("no-go", "limite", RISQUE, NON_EVALUE, FAVORABLE)
NIVEAUX_ALTITUDE = ("profil", "altitude", "produit spécialisé")
MOTS_ALTITUDE = ("croisière", "montée", "descente", "traversée", "altitude")


def phase_status(phase):
    """Statut d'une phase après contrôle des preuves (audit 2 : 2.1, 2.3, 2.7).

    phase : {phase, statut, besoin?, preuves?: [{source, niveau: surface|altitude|profil|produit spécialisé,
             couverture: direct|transfert|hors domaine}]}
    Une phase notée favorable (« ok » ou FAVORABLE) n'est retenue comme telle que si une preuve est DIRECTE
    (pas un transfert depuis une autre région) et, pour une phase en altitude, d'un niveau atmosphérique
    (profil, référence en altitude ou produit spécialisé). Sinon elle devient NON_EVALUE, avec la raison.
    Renvoie (statut, raison ou None)."""
    st = phase.get("statut", "")
    if st in ("incertain", "inconnu"):
        return NON_EVALUE, None
    if st not in ("ok", FAVORABLE):
        return st, None
    besoin = phase.get("besoin") or ("altitude" if any(m in phase.get("phase", "").lower() for m in MOTS_ALTITUDE)
                                     else "surface")
    preuves = phase.get("preuves") or []
    if not preuves:
        return NON_EVALUE, "aucune preuve citée pour un statut favorable"
    directes = [p for p in preuves if p.get("couverture", "direct") == "direct"]
    if not directes:
        return NON_EVALUE, ("preuves seulement transférées depuis un autre domaine : "
                            + ", ".join(p["source"] for p in preuves))
    if besoin == "altitude" and not [p for p in directes if p.get("niveau") in NIVEAUX_ALTITUDE]:
        return NON_EVALUE, ("phase en altitude sans profil ni référence en altitude : "
                            + ", ".join(f"{p['source']} ({p.get('niveau', 'surface')})" for p in directes)
                            + " ne décrit que la surface")
    return FAVORABLE, None


def completeness_detail(sources):
    """Calcul publié de la complétude (audit 2, 3.1) : une ligne par source."""
    rows = [{"nom": s["nom"], "statut": s["statut"], "poids": s.get("poids", 1),
             "valeur": STATUTS.get(s["statut"], 0.0),
             "contribution": s.get("poids", 1) * STATUTS.get(s["statut"], 0.0)} for s in sources]
    tot = sum(r["poids"] for r in rows) or 1
    return rows, sum(r["contribution"] for r in rows), tot
HORIZON_MALUS = {0: 0, 1: 10}  # J : 0, veille : 10, au-delà : 25


def completeness(sources):
    """sources : [{nom, statut, critique: bool, poids: float}] -> (score sur 100, critiques manquantes)."""
    tot = sum(s.get("poids", 1) for s in sources) or 1
    val = sum(s.get("poids", 1) * STATUTS.get(s["statut"], 0) for s in sources)
    missing = [s["nom"] for s in sources if s.get("critique") and STATUTS.get(s["statut"], 0) < 1]
    return round(100 * val / tot), missing


def index(phases, nb_sources_decisives_non_verifiees=0, nb_signaux_voisins=0, horizon_jours=1,
          critiques_manquantes=(), nogo=()):
    """phases : [{phase, statut}] avec les statuts de PHASE_STATUTS (anciens : ok, incertain, inconnu)."""
    lim = sum(1 for p in phases if p["statut"] in ("limite", RISQUE))
    inc = sum(1 for p in phases if p["statut"] in ("incertain", "inconnu", NON_EVALUE))
    nogo = list(nogo) + [p["phase"] for p in phases if p["statut"] == "no-go"]
    hz = HORIZON_MALUS.get(horizon_jours, 25)
    facteurs = [("départ", 100), ("phases limites ou à risque inféré", -15 * lim),
                ("phases non évaluées", -10 * inc),
                ("sources décisives non vérifiées", -10 * nb_sources_decisives_non_verifiees),
                ("signaux voisins défavorables", -5 * nb_signaux_voisins), ("échéance", -hz)]
    brut = max(0, min(95, sum(v for _, v in facteurs)))
    if nogo:
        return {"verdict": "NO-GO", "indice": min(brut, 10), "affichage": f"≤ 10 (critère no-go : {nogo[0]})",
                "facteurs": facteurs, "nogo": nogo,
                "note": "Critère no-go établi par des données disponibles : il tient même si d'autres manquent."}
    if critiques_manquantes:
        return {"verdict": "INDÉTERMINÉ", "indice": None, "affichage": "N/D", "facteurs": facteurs, "nogo": [],
                "note": "Données critiques manquantes : " + ", ".join(critiques_manquantes)
                        + ". Pas d'indice tant qu'elles ne sont pas consultées."}
    verdict = "GO CONDITIONNEL" if brut >= 50 else "INDÉTERMINÉ"
    return {"verdict": verdict, "indice": brut, "affichage": f"{brut}/100", "facteurs": facteurs, "nogo": [],
            "note": "Barème heuristique publié, non calibré : ce n'est pas une probabilité."}


def next_taf_issue(issued: dt.datetime, valid_from: dt.datetime, valid_to: dt.datetime):
    """Estimation : TAF long (≥ 24 h) toutes les 6 h, TAF court toutes les 3 h."""
    return issued + dt.timedelta(hours=6 if (valid_to - valid_from) >= dt.timedelta(hours=24) else 3)


def first_covering_taf(issued, valid_from, valid_to, t_point):
    """Prochain TAF (émis après celui-ci) dont la validité couvrira t_point (estimation)."""
    span = valid_to - valid_from
    nxt = next_taf_issue(issued, valid_from, valid_to)
    step = nxt - issued
    while nxt + dt.timedelta(hours=1) + span < t_point:
        nxt += step
    return nxt


CYCLE_TAF = ("hypothèse de cycle : TAF de 24 h ou plus toutes les 6 h, TAF court toutes les 3 h "
             "(non vérifié auprès de l'émetteur)")


def validity(now: dt.datetime, events):
    """events : [{heure, motif, estime?, marge_min?, origine?}] -> l'échéance la plus proche après maintenant.
    Une échéance estimée garde sa marge et son origine : elle s'affiche « ≈ … ± marge », jamais comme certaine."""
    def borne(e):  # échéance estimée : on retient la borne la plus précoce (prudence)
        return e["heure"] - dt.timedelta(minutes=e.get("marge_min", 0)) if e.get("estime") else e["heure"]

    def fin(e):
        return e["heure"] + dt.timedelta(minutes=e.get("marge_min", 0)) if e.get("estime") else e["heure"]

    fut = sorted([e for e in events if e.get("heure") and fin(e) > now], key=borne)
    if not fut:
        return None, "aucune échéance connue : revalider avant chaque décision", []
    e = fut[0]
    motif = e["motif"]
    if e.get("estime"):
        m = dt.timedelta(minutes=e.get("marge_min", 0))
        motif += (f" – ESTIMATION : ≈ {e['heure']:%d/%m %H:%M}Z, entre {e['heure'] - m:%H:%M}Z et "
                  f"{e['heure'] + m:%H:%M}Z ; {e.get('origine', 'origine non précisée')} ; borne précoce retenue")
        if borne(e) <= now:
            motif += " ; fenêtre d'émission déjà en cours : revérifier maintenant"
    return max(borne(e), now), motif, fut


def envelope(layers, ground_ft, cruise_ft, phase):
    """Couches traversées en montée (sol -> croisière) ou en descente (croisière -> sol).
    layers : [{bas_ft, haut_ft, ...}] ; haut_ft = None quand le sommet est inconnu (audit 2, 2.2) : la couche
    n'a alors pas d'épaisseur connue, seulement une base ; son intersection avec la trajectoire reste non
    résolue jusqu'à la croisière. Le temps passé dans chaque couche est inconnu."""
    lo, hi = sorted((ground_ft, cruise_ft))
    sel = []
    for l in layers:
        top = l.get("haut_ft")
        if l["bas_ft"] < hi and (top is None or top > lo):
            d = dict(l, phase=phase, sommet_inconnu=top is None)
            if top is None:
                d["tranche_txt"] = (f"base {l['bas_ft']:.0f} ft, sommet inconnu : intersection non résolue "
                                    f"jusqu'à {hi:.0f} ft (enveloppe d'incertitude, pas une épaisseur)")
            else:
                d["tranche_txt"] = f"{l['bas_ft']:.0f}-{top:.0f} ft"
            sel.append(d)
    sel.sort(key=lambda l: l["bas_ft"], reverse=(phase == "descente"))
    return {"phase": phase, "de_ft": ground_ft if phase == "montée" else cruise_ft,
            "a_ft": cruise_ft if phase == "montée" else ground_ft, "couches": sel,
            "note": "Enveloppe verticale complète ; le temps passé dans chaque couche n'est pas estimé "
                    "(pas de taux de montée ni de profil de descente fournis). Un sommet inconnu n'est jamais "
                    "présenté comme une épaisseur."}


def age_txt(t0, t1):
    """Âge lisible entre deux instants (pour l'âge d'une consultation, audit 2, 3.3)."""
    if not t0 or not t1:
        return "n/d"
    m = max(0, int(round((t1 - t0).total_seconds() / 60)))   # consultation après la référence : 0
    return f"{m} min" if abs(m) < 60 else f"{m // 60} h {m % 60:02d}"
