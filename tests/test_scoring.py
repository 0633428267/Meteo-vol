import datetime as dt
import inspect

import scoring as S

UTC = dt.timezone.utc
PHASES = [{"phase": "Départ", "statut": "limite"}, {"phase": "Croisière", "statut": "ok"},
          {"phase": "Arrivée", "statut": "ok"}]


def test_indice_n_est_jamais_une_probabilite():
    r = S.index(PHASES, horizon_jours=1)
    assert "pas une probabilité" in r["note"] and r["affichage"] == "75/100"
    assert sum(v for _, v in r["facteurs"]) == 75          # formule visible et exacte


def test_donnee_critique_manquante_donne_nd():
    r = S.index(PHASES, critiques_manquantes=["profil vertical"])
    assert r["indice"] is None and r["affichage"] == "N/D" and r["verdict"] == "INDÉTERMINÉ"


def test_nogo_tient_malgre_les_donnees_manquantes():
    ph = PHASES + [{"phase": "Arrivée Annecy", "statut": "no-go"}]
    r = S.index(ph, critiques_manquantes=["TEMSI"])
    assert r["verdict"] == "NO-GO" and r["indice"] <= 10


def test_aucun_bonus_pour_une_absence():
    params = inspect.signature(S.index).parameters
    assert not any(k in params for k in ("pirep", "sigmet", "absence_pirep", "absence_sigmet"))
    base = S.index(PHASES)["indice"]
    assert S.index(PHASES, nb_signaux_voisins=0)["indice"] == base   # ne peut que baisser


def test_completude_et_critiques():
    score, miss = S.completeness([
        {"nom": "TAF LFLP", "statut": "complet", "critique": True, "poids": 3},
        {"nom": "TAF LFLB", "statut": "partiel", "critique": False, "poids": 1},
        {"nom": "profil vertical", "statut": "non accessible", "critique": True, "poids": 3},
        {"nom": "PIREP", "statut": "non consulté", "critique": False, "poids": 1}])
    assert score == 44 and miss == ["profil vertical"]


def test_validite_motivee():
    now = dt.datetime(2026, 12, 6, 16, 26, tzinfo=UTC)
    nxt = S.next_taf_issue(dt.datetime(2026, 12, 6, 14, tzinfo=UTC), dt.datetime(2026, 12, 6, 15, tzinfo=UTC),
                           dt.datetime(2026, 12, 7, 15, tzinfo=UTC))
    h, motif, _ = S.validity(now, [{"heure": nxt, "motif": "nouveau TAF LFLP"},
                                   {"heure": dt.datetime(2026, 12, 7, 4, 30, tzinfo=UTC),
                                    "motif": "bulletin MétéoSuisse"},
                                   {"heure": dt.datetime(2026, 12, 6, 12, tzinfo=UTC), "motif": "passé"}])
    assert h == dt.datetime(2026, 12, 6, 20, tzinfo=UTC) and motif == "nouveau TAF LFLP"


def test_enveloppe_montee_descente():
    toussus = [{"bas_ft": 538, "haut_ft": 1500, "nom": "brouillard"}, {"bas_ft": 12000, "haut_ft": 14000, "nom": "cirrus"}]
    annecy = [{"bas_ft": 1521, "haut_ft": 2300, "nom": "sous la couche"}, {"bas_ft": 2300, "haut_ft": 3600, "nom": "stratus"}]
    m = S.envelope(toussus, 538, 10000, "montée")
    d = S.envelope(annecy, 1521, 10000, "descente")
    assert [l["nom"] for l in m["couches"]] == ["brouillard"]           # couche au-dessus de la croisière exclue
    assert [l["nom"] for l in d["couches"]] == ["stratus", "sous la couche"]   # ordre de la descente
    assert "temps passé" in d["note"]


def test_seul_le_taf_couvrant_l_heure_de_passage_compte():
    # TAF court de Toussus (9 h) émis à 14Z : les TAF de 17Z, 20Z et 23Z ne couvrent pas 9h40Z le lendemain
    t = S.first_covering_taf(dt.datetime(2026, 12, 6, 14, tzinfo=UTC), dt.datetime(2026, 12, 6, 15, tzinfo=UTC),
                             dt.datetime(2026, 12, 7, 0, tzinfo=UTC), dt.datetime(2026, 12, 7, 9, 40, tzinfo=UTC))
    assert t == dt.datetime(2026, 12, 7, 2, tzinfo=UTC)
