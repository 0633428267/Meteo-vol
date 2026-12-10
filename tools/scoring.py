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


MODELES_FINS = ("AROME", "ICON-CH1", "ICON CH1")   # mailles assez fines pour les vallées alpines


def phase_status(phase, montagne=False):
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
    if montagne and phase.get("secteur") in ("vallee", "arrivee") and not any(
            k in p.get("source", "").upper() for p in directes for k in MODELES_FINS):
        # 10/12/2026 (revue) : ARPEGE, GFS ou ECMWF ne résolvent pas les stratus de vallée
        return NON_EVALUE, ("montagne évaluée sans AROME ni ICON-CH1 : modèles trop grossiers pour les vallées ("
                            + ", ".join(p["source"] for p in directes) + ")")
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


def base_verdict(sc, phases):
    """Le verdict en mots, sans note chiffrée (10/12/2026 : plus d'indice /100 affiché)."""
    if sc["verdict"] == "NO-GO":
        return f"critère no-go : {sc['nogo'][0]}"
    if sc.get("indice") is None:
        return sc["note"]
    lim = sum(1 for p in phases if p["statut"] in ("limite", RISQUE))
    inc = sum(1 for p in phases if p["statut"] in ("incertain", "inconnu", NON_EVALUE))
    return (f"{lim} phase(s) limite ou à risque inféré, {inc} non évaluée(s) : "
            + ("rien ne bloque, sous réserve des vérifications" if sc["verdict"] == "GO CONDITIONNEL"
               else "trop d'incertitude pour un GO conditionnel"))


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


# ---------------------------------------------------------------- verdict par secteur et confiance (8/12/2026)
# Demande de JC : garder le verdict global, ajouter dessous un indice de confiance en %, et dire secteur par
# secteur (départ, en route, arrivée, vallée) où se trouve le problème.
NOMS = {"LFPN": "Toussus", "LFPO": "Orly", "LFLP": "Annecy", "LFLJ": "Courchevel", "LSGG": "Genève",
        "LFLB": "Chambéry", "LFLS": "Grenoble", "LFLL": "Lyon St-Exupéry", "LFLY": "Lyon-Bron",
        "LFGJ": "Dole", "LFLM": "Mâcon", "LFPM": "Melun-Villaroche"}
SECTEURS = ("depart", "route", "arrivee", "vallee")
VERDICTS_SECTEUR = ("NO-GO", "INCERTAIN", "GO CONDITIONNEL", "GO")
_MOTS = {
    "vallee": ("vallée", "vallee", "alentours", "albertville", "moûtiers", "moutiers", "tarentaise", "transit",
               "circulation", "local", "survol annecy", "annecy"),
    "depart": ("départ", "depart", "montée", "montee", "décollage", "decollage"),
    "arrivee": ("arrivée", "arrivee", "altiport", "atterrissage", "finale", "approche"),
}


def nom_terrain(code):
    """Nom court d'un terrain : table locale, sinon la ville dans la base OurAirports (LFOT -> Tours)."""
    if code in NOMS:
        return NOMS[code]
    try:
        import aerodromes
        return aerodromes.nom_court(code)
    except Exception:  # noqa: BLE001
        return code


def boucle(codes):
    """Aller-retour (LFPN-LFPM-LFPN) : on revient au terrain de départ."""
    return len(codes) >= 3 and codes[-1] == codes[0]


def destination(codes):
    """Terrain de destination : le dernier, ou l'étape du milieu d'un aller-retour (10/12/2026)."""
    if not codes:
        return None
    return codes[len(codes) // 2] if boucle(codes) else codes[-1]


def libelles_secteurs(codes, montagne=True):
    dep = nom_terrain(codes[0]) if codes else "départ"
    arr = nom_terrain(destination(codes)) if codes else "arrivée"
    mid = nom_terrain(codes[-2]) if len(codes) >= 3 and not boucle(codes) else None
    return {"depart": f"{'Départ et retour' if boucle(codes) else 'Départ'} {dep}", "route": "En route",
            "arrivee": f"Arrivée {arr}",
            "vallee": (f"Vallée et alentours ({mid} ↔ {arr})" if mid else "Vallée et alentours") if montagne
            else f"Alentours de {arr}"}


def secteur_de(phase, codes=()):
    """Secteur d'une phase : clé « secteur » du brief, sinon par mots-clés du nom de la phase."""
    if phase.get("secteur") in SECTEURS:
        return phase["secteur"]
    n = phase.get("phase", "").lower()
    for sect in ("vallee", "depart", "arrivee"):
        if any(m in n for m in _MOTS[sect]):
            return sect
    if codes and nom_terrain(destination(codes)).lower() in n and "descente" not in n:
        return "arrivee"
    if codes and nom_terrain(codes[0]).lower() in n:
        return "depart"
    return "route"


def nature_preuve(p):
    """observation (METAR, webcam, PIREP…), produit (TAF, SIGMET, TEMSI…) ou modele."""
    if p.get("nature"):
        return p["nature"]
    s = p.get("source", "").upper()
    if "ÉQUIVALENT" in s or "EQUIVALENT" in s or "TOOLS/" in s or "GRAMET" in s:
        return "modele"   # 10/12/2026 : le GRAMET autorouter est une coupe de GFS, pas un produit spécialisé
    if any(k in s for k in ("METAR", "WEBCAM", "PIREP", "AIREP", "OBSERV", "SATELLITE", "SONDAGE")):
        return "observation"
    if any(k in s for k in ("TAF", "SIGMET", "AIRMET", "TEMSI", "SIGWX", "ADWICE", "WAFS")):
        return "produit"
    return "modele"


def verdict_secteur(statuts, horizon_jours=0):
    if not statuts:
        return "INCERTAIN"
    if "no-go" in statuts:
        return "NO-GO"
    if any(s in ("incertain", "inconnu", NON_EVALUE) for s in statuts):
        return "INCERTAIN"            # 10/12/2026 : l'incertitude l'emporte sur « limite » (ordre de VERDICTS_SECTEUR)
    if any(s in ("limite", RISQUE) for s in statuts):
        return "GO CONDITIONNEL"
    return "GO" if horizon_jours <= 0 else "GO CONDITIONNEL"   # jamais « faisable » la veille (règle 1)


def _echeance(heures):
    if heures is None:
        return 0
    for lim, pts in ((3, 0), (12, 5), (24, 10), (48, 20)):
        if heures <= lim:
            return pts
    return 30


OBS_VALABLE_H = 3   # une observation compte comme preuve directe 3 h au plus avant le décollage


def confiance_secteur(phases, verdict, heures_avant_vol=None, sources=(), ajustements=()):
    """Indice de confiance (5-95 %) du verdict d'un secteur. Barème publié, non calibré.

    Il mesure à quel point le verdict est sûr, pas si le vol est favorable : un NO-GO appuyé sur une
    observation directe est plus sûr qu'un NO-GO tiré d'un seul modèle. Renvoie (valeur, facteurs)."""
    nogo = verdict == "NO-GO"
    k = 0.5 if nogo else 1.0      # une source manquante fragilise surtout un GO
    pire = {"NO-GO": ("no-go",), "GO CONDITIONNEL": ("limite", RISQUE),
            "INCERTAIN": ("incertain", "inconnu", NON_EVALUE)}.get(verdict)
    decisives = [p for p in phases if pire and p["statut"] in pire] or list(phases)
    f = [("départ", 100)]
    natures = {nature_preuve(x) for p in decisives for x in (p.get("preuves") or [])
               if x.get("couverture", "direct") == "direct"}
    if "observation" in natures and heures_avant_vol is not None and heures_avant_vol > OBS_VALABLE_H:
        # 9/12/2026 (JC) : un METAR ou une webcam montre l'instant présent, pas l'heure du vol. Plus de
        # OBS_VALABLE_H heures avant le décollage, l'observation sert de contexte (contrôle des modèles).
        natures.discard("observation")
        f.append((f"observations du moment : contexte seulement (décollage dans {heures_avant_vol:.0f} h)", 0))
    if not natures:
        f.append(("aucune preuve valable à l'heure du vol" if any("contexte seulement" in m for m, _ in f)
                  else "aucune preuve directe citée", -30))
    elif "observation" not in natures:
        f.append(("sans observation directe (produits officiels)" if "produit" in natures
                  else "verdict tiré des modèles seuls, sans observation", -5 if "produit" in natures else -15))
    acc = [p["accord"] for p in decisives if isinstance(p.get("accord"), (list, tuple)) and p["accord"][1]]
    if acc:
        n, tot = min(acc, key=lambda a: a[0] / a[1])
        if n < tot:
            f.append((f"modèles d'accord : {n} sur {tot}", -round(30 * (1 - n / tot))))
    marges = {"faible": -15, "moyenne": -7}
    m = [marges[p["marge"]] for p in decisives if p.get("marge") in marges]
    if m:
        f.append(("près du seuil" if min(m) == -15 else "marge moyenne au seuil", min(m)))
    contra = [p for p in decisives if p.get("contradiction")]
    if contra:
        f.append(("observations et modèles se contredisent", -15))
    if not nogo:
        nev = sum(1 for p in phases if p["statut"] in ("incertain", "inconnu", NON_EVALUE))
        if nev:
            f.append((f"{nev} phase(s) non évaluée(s)", -15 * nev))
    e = _echeance(heures_avant_vol)
    if e:
        f.append((f"échéance : vol dans {heures_avant_vol:.0f} h", -e))
    crit = [s["nom"] for s in sources if s.get("critique") and STATUTS.get(s.get("statut"), 0) < 1
            and s.get("statut") != "supersédé"]
    if crit:
        f.append(("sources critiques non consultées : " + ", ".join(crit), -round(min(15, 5 * len(crit)) * k)))
    indir = [s["nom"] for s in sources
             if s.get("statut") in ("résumé seul", "supersédé", "non accessible", "partiel") or s.get("fournie_par")]
    if indir:
        f.append((f"{len(indir)} source(s) indirectes ou non récupérées par Claude", -round(min(10, 2 * len(indir)) * k)))
    for a in ajustements:
        f.append((a.get("motif", "ajustement"), int(a.get("points", 0))))
    return max(5, min(95, sum(v for _, v in f))), f


def niveau_confiance(v):
    return "élevée" if v >= 85 else "bonne" if v >= 70 else "moyenne" if v >= 50 else "faible"


def secteurs(phases, codes, horizon_jours=0, heures_avant_vol=None, sources=(), ajustements=(), resumes=None,
             montagne=True):
    """phases : statuts déjà contrôlés par phase_status. Renvoie la liste des secteurs présents, dans l'ordre.
    montagne=False (vol « autre », 9/12/2026) : le 4e secteur devient « Alentours de <arrivée> »."""
    lib = libelles_secteurs(codes, montagne)
    out = []
    for cle in SECTEURS:
        ph = [p for p in phases if secteur_de(p, codes) == cle]
        if not ph:
            continue
        v = verdict_secteur([p["statut"] for p in ph], horizon_jours)
        aj = [a for a in ajustements if a.get("secteur") in (None, cle)]
        c, fac = confiance_secteur(ph, v, heures_avant_vol, sources, aj)
        auto = " ; ".join(f"{p['phase']} : {p['statut']}" for p in ph)
        out.append({"cle": cle, "secteur": lib[cle], "verdict": v, "confiance": c, "facteurs": fac,
                    "phases": [p["phase"] for p in ph], "resume": (resumes or {}).get(cle) or auto})
    return out


def confiance_globale(verdict, secs):
    """Verdict global NO-GO : la raison no-go la plus solide suffit. Sinon : le maillon le plus faible."""
    if not secs:
        return None, None
    if verdict == "NO-GO":
        ng = [s for s in secs if s["verdict"] == "NO-GO"]
        if ng:
            s = max(ng, key=lambda x: x["confiance"])
            return s["confiance"], s
    s = min(secs, key=lambda x: x["confiance"])
    return s["confiance"], s
