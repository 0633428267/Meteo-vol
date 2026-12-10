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


# ---------------------------------------------------------------- audit 2 (brief 20261206-2314)
def test_audit2_croisiere_sur_preuve_de_surface_n_est_pas_favorable():
    """2.1 / 2.7 : met.no à 1 956 m décrit la surface, pas l'air à 10 000 ft."""
    st, why = S.phase_status({"phase": "Croisière 10 000 ft", "statut": "ok",
                              "preuves": [{"source": "met.no Courchevel", "niveau": "surface", "couverture": "direct"}]})
    assert st == S.NON_EVALUE and "surface" in why


def test_audit2_transfert_regional_n_est_pas_une_preuve_directe():
    """2.3 : le bulletin Suisse romande ne couvre pas la Tarentaise."""
    st, why = S.phase_status({"phase": "Descente vers Courchevel", "statut": "ok",
                              "preuves": [{"source": "bulletin MétéoSuisse", "niveau": "altitude",
                                           "couverture": "transfert"}]})
    assert st == S.NON_EVALUE and "transférées" in why


def test_audit2_favorable_exige_une_preuve_et_ok_disparait():
    assert S.phase_status({"phase": "Courchevel (météo)", "statut": "ok"})[0] == S.NON_EVALUE
    st, _ = S.phase_status({"phase": "Courchevel (météo)", "statut": "ok",
                            "preuves": [{"source": "met.no Courchevel", "niveau": "surface", "couverture": "direct"}]})
    assert st == S.FAVORABLE and "ok" not in S.PHASE_STATUTS
    st, _ = S.phase_status({"phase": "Croisière", "statut": "ok",
                            "preuves": [{"source": "AROME", "niveau": "profil", "couverture": "direct"}]})
    assert st == S.FAVORABLE


def test_audit2_sommet_inconnu_n_est_pas_une_epaisseur():
    """2.2 : OVC009 donne une base, pas un sommet."""
    e = S.envelope([{"bas_ft": 1440, "haut_ft": None, "nom": "stratus"}], 538, 10000, "montée")
    (l,) = e["couches"]
    assert l["sommet_inconnu"] and "sommet inconnu" in l["tranche_txt"] and "1440-10000" not in l["tranche_txt"]


def test_audit2_completude_reproductible():
    """3.1 : le calcul publié redonne exactement le score."""
    src = [{"nom": "a", "statut": "complet", "poids": 3}, {"nom": "b", "statut": "supersédé", "poids": 2},
           {"nom": "c", "statut": "résumé seul", "poids": 1}, {"nom": "d", "statut": "non consulté", "poids": 3}]
    rows, val, tot = S.completeness_detail(src)
    assert round(100 * val / tot) == S.completeness(src)[0] == 47
    assert [r["valeur"] for r in rows] == [1.0, 0.5, 0.25, 0.0]


def test_audit2_validite_estimee_affiche_fenetre_et_borne_precoce():
    """3.2 : une heure d'émission estimée n'est pas présentée comme certaine."""
    now = dt.datetime(2026, 12, 6, 22, 14, tzinfo=UTC)
    est = {"heure": dt.datetime(2026, 12, 7, 2, tzinfo=UTC), "motif": "nouveau TAF LFPN", "estime": True,
           "marge_min": 60, "origine": S.CYCLE_TAF}
    h, motif, _ = S.validity(now, [est, {"heure": dt.datetime(2026, 12, 7, 7, 30, tzinfo=UTC), "motif": "revalidation"}])
    assert h == dt.datetime(2026, 12, 7, 1, tzinfo=UTC)
    assert "ESTIMATION" in motif and "entre 01:00Z et 03:00Z" in motif and "non vérifié" in motif


def test_montagne_sans_modele_fin_non_evaluee():
    # revue du 10/12/2026 : ARPEGE, GFS ou ECMWF ne résolvent pas les stratus de vallée
    p = {"phase": "Courchevel (météo)", "statut": "ok", "secteur": "arrivee",
         "preuves": [{"source": "ARPEGE 0,1° surface LFLJ", "niveau": "surface", "couverture": "direct"}]}
    assert S.phase_status(p, montagne=True)[0] == S.NON_EVALUE
    fin = dict(p, preuves=[{"source": "ICON-CH1 surface LFLJ", "niveau": "surface", "couverture": "direct"}])
    assert S.phase_status(fin, montagne=True)[0] == S.FAVORABLE
    assert S.phase_status(p, montagne=False)[0] == S.FAVORABLE


def test_gramet_est_une_coupe_de_modele_pas_un_produit():
    assert S.nature_preuve({"source": "GRAMET autorouter (GFS)"}) == "modele"
    assert S.nature_preuve({"source": "TEMSI France 09Z"}) == "produit"


def test_base_du_verdict_en_mots_sans_note():
    sc = S.index([{"phase": "Montée", "statut": "no-go"}])
    assert S.base_verdict(sc, []).startswith("critère no-go") and "/100" not in S.base_verdict(sc, [])
