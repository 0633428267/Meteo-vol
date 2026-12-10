"""Verdict par secteur et indice de confiance (demande de JC, 8/12/2026)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import scoring as SC  # noqa: E402

CODES = ["LFPN", "LFLP", "LFLJ"]
OBS = {"source": "METAR LFPN", "niveau": "surface", "couverture": "direct"}
MOD = {"source": "ICON-D2 profil", "niveau": "profil", "couverture": "direct"}


def brut(res):
    return sum(v for _, v in res[1])


def ph(nom, statut, preuves=(MOD,), **kw):
    return dict(phase=nom, statut=statut, preuves=list(preuves), **kw)


def test_mots_cles_des_secteurs():
    assert SC.secteur_de({"phase": "Montée Toussus (traversée du stratus)"}, CODES) == "depart"
    assert SC.secteur_de({"phase": "Croisière 10 000 ft"}, CODES) == "route"
    assert SC.secteur_de({"phase": "Courchevel (météo)"}, CODES) == "arrivee"
    assert SC.secteur_de({"phase": "Survol Annecy (dégagement en route)"}, CODES) == "vallee"
    assert SC.secteur_de({"phase": "Croisière", "secteur": "vallee"}, CODES) == "vallee"


def test_verdict_secteur():
    assert SC.verdict_secteur(["no-go", SC.FAVORABLE]) == "NO-GO"
    assert SC.verdict_secteur(["limite", SC.FAVORABLE]) == "GO CONDITIONNEL"
    assert SC.verdict_secteur([SC.NON_EVALUE, SC.FAVORABLE]) == "INCERTAIN"
    assert SC.verdict_secteur(["incertain", "limite"]) == "INCERTAIN"     # test montagne du 10/12/2026
    assert SC.verdict_secteur([SC.FAVORABLE], horizon_jours=0) == "GO"
    assert SC.verdict_secteur([SC.FAVORABLE], horizon_jours=1) == "GO CONDITIONNEL"   # règle 1 : la veille


def test_observation_plus_sure_qu_un_modele_seul():
    c_obs = brut(SC.confiance_secteur([ph("Montée", "no-go", (OBS, MOD))], "NO-GO", 1))
    c_mod = brut(SC.confiance_secteur([ph("Montée", "no-go", (MOD,))], "NO-GO", 1))
    assert c_obs - c_mod == 15


def test_desaccord_marge_echeance():
    base = brut(SC.confiance_secteur([ph("Montée", "no-go", (OBS, MOD))], "NO-GO", 1))
    c, f = SC.confiance_secteur([ph("Montée", "no-go", (OBS, MOD), accord=[4, 6], marge="faible")], "NO-GO", 30)
    assert c == base - 10 - 15 - 20 - 15 == 40    # -15 : à 30 h, l'observation n'est que du contexte
    assert any("4 sur 6" in m for m, _ in f)


def test_source_manquante_pese_moins_sur_un_nogo():
    srcs = [{"nom": "TEMSI", "statut": "non consulté", "critique": True}]
    go = brut(SC.confiance_secteur([ph("Croisière", SC.FAVORABLE, (OBS,))], "GO", 1, srcs))
    nogo = brut(SC.confiance_secteur([ph("Montée", "no-go", (OBS,))], "NO-GO", 1, srcs))
    assert 100 - go == 5 and 100 - nogo in (2, 3)


def test_jamais_100_ni_0():
    c, _ = SC.confiance_secteur([ph("x", SC.FAVORABLE, (OBS,))], "GO", 0)
    assert c == 95
    c, _ = SC.confiance_secteur([ph("x", SC.NON_EVALUE, ())] * 8, "INCERTAIN", 100)
    assert c == 5


def test_secteurs_et_confiance_globale():
    phases = [ph("Départ Toussus", "limite", (OBS,)), ph("Montée Toussus", "no-go", (OBS, MOD), accord=[4, 6]),
              ph("Croisière 10 000 ft", SC.FAVORABLE), ph("Courchevel (météo)", SC.FAVORABLE, (OBS,))]
    secs = SC.secteurs(phases, CODES, 0, 1)
    assert [s["cle"] for s in secs] == ["depart", "route", "arrivee"]
    assert [s["verdict"] for s in secs] == ["NO-GO", "GO", "GO"]
    assert secs[0]["secteur"] == "Départ Toussus" and secs[2]["secteur"] == "Arrivée Courchevel"
    c, s = SC.confiance_globale("NO-GO", secs)
    assert s["cle"] == "depart" and c == secs[0]["confiance"]
    c2, s2 = SC.confiance_globale("GO CONDITIONNEL", secs)
    assert c2 == min(x["confiance"] for x in secs)


def test_ajustement_manuel_par_secteur():
    phases = [ph("Croisière", SC.FAVORABLE, (OBS,)), ph("Courchevel (météo)", SC.FAVORABLE, (OBS,))]
    secs = SC.secteurs(phases, CODES, 0, 1, ajustements=[{"secteur": "arrivee", "motif": "foehn", "points": -20}])
    assert secs[0]["confiance"] == 95 and secs[1]["confiance"] == 80


def test_observation_de_la_veille_n_est_que_du_contexte():
    # 9/12/2026 : à 17 h du décollage, METAR et webcams ne prouvent rien de l'heure du vol
    veille = brut(SC.confiance_secteur([ph("Montée", "no-go", (OBS, MOD))], "NO-GO", 17))
    modele = brut(SC.confiance_secteur([ph("Montée", "no-go", (MOD,))], "NO-GO", 17))
    jour_j = brut(SC.confiance_secteur([ph("Montée", "no-go", (OBS, MOD))], "NO-GO", 2))
    modele_j = brut(SC.confiance_secteur([ph("Montée", "no-go", (MOD,))], "NO-GO", 2))
    assert veille == modele and jour_j - modele_j == 15
