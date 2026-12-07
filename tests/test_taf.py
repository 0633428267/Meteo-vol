import datetime as dt

import taf as T

UTC = dt.timezone.utc
REF = dt.datetime(2026, 12, 6, 16, 22, tzinfo=UTC)
LFLP = "TAF LFLP 061400Z 0615/0715 06004KT 9999 OVC011 BECMG 0615/0617 OVC008 PROB30 0700/0710 4000 BR OVC003 " \
       "PROB40 0713/0715 SCT010"
LFPO = ("TAF LFPO 061100Z 0612/0718 04008KT 9999 OVC016 PROB40 TEMPO 0612/0615 OVC014 BECMG 0615/0617 OVC014 "
        "BECMG 0620/0622 BKN009 PROB40 TEMPO 0704/0709 4000 BR BKN002 PROB30 TEMPO 0705/0708 0800 FG VV///")
ETA = dt.datetime(2026, 12, 7, 11, 18, tzinfo=UTC)


def etat(res, debut_h):
    return next(g["etat"] for g in res["groupes"] if g["debut"].hour == debut_h and g["debut"].day == 7)


def test_prob30_expire_n_est_pas_actif_a_l_eta():
    res = T.at(T.parse(LFLP, REF), ETA, 60)
    assert etat(res, 0) == "expiré"            # PROB30 0700/0710 finit à 10Z
    assert etat(res, 13) == "à venir"          # PROB40 0713/0715 commence après ETA+1h


def test_becmg_termine_devient_la_base():
    res = T.at(T.parse(LFLP, REF), ETA)
    assert res["base"]["ceiling_ft"] == 800    # OVC011 -> OVC008 après 17Z le 6
    assert res["retenu"]["ceiling_ft"] == 800


def test_groupe_actif_dans_la_fenetre_mais_pas_a_l_heure():
    eta = dt.datetime(2026, 12, 7, 10, 30, tzinfo=UTC)  # PROB30 finit à 10Z : dans ETA-1h
    res = T.at(T.parse(LFLP, REF), eta, 60)
    assert etat(res, 0) == "pas actif à l'heure prévue ; recoupe la fenêtre ±60 min sur 30 min"
    assert res["retenu"]["ceiling_ft"] == 300  # lecture prudente (règle 9)
    assert res["a_eta"]["ceiling_ft"] == 800   # mais pas la condition annoncée à l'heure exacte


def test_audit2_lfpo_tempo_hors_eta_separe_de_la_lecture_prudente():
    """Audit 2, 2.5 : PROB40 TEMPO 0704/0709 n'est pas actif à 09h30Z ; il recoupe la fenêtre sur 30 min."""
    eta = dt.datetime(2026, 12, 7, 9, 30, tzinfo=UTC)
    res = T.at(T.parse(LFPO, REF), eta, 60)
    g = next(x for x in res["groupes"] if x["type"] == "PROB TEMPO" and x["prob"] == 40 and x["debut"].day == 7)
    assert g["actif_eta"] is False and g["recouvrement_min"] == 30
    assert res["a_eta"]["ceiling_ft"] == 900                 # BECMG BKN009 en vigueur : rien de pire à 09h30Z
    assert res["retenu"]["ceiling_ft"] == 200 and g in res["fenetre_seule"]


def test_prob_tempo_et_vv_decodes():
    res = T.at(T.parse(LFPO, REF), dt.datetime(2026, 12, 7, 6, 0, tzinfo=UTC))
    fg = next(g for g in res["groupes"] if g["type"] == "PROB TEMPO" and g["prob"] == 30)
    assert fg["etat"] == "actif à l'heure prévue" and "FG" in fg["cond"]["wx"]
    assert res["retenu"]["ceiling_ft"] == 0 and res["retenu"]["vis_m"] == 800


def test_taf_partiel_jamais_complet_ni_reconstruit():
    raw = "TAF LFLB 061400Z 0615/0715 03004KT 9999 OVC016 … (suite non récupérée en clair : PROB30 OVC012)"
    t = T.parse(raw, REF, "complete")
    assert t.status == "partial"
    assert all("OVC012" not in g.text for g in t.groups)   # rien de deviné
    assert any("incomplet" in n for n in T.at(t, ETA)["notes"])


def test_couverture_et_fin_de_mois():
    t = T.parse("TAF LFLP 301400Z 3015/0115 VRB02KT 9999 SCT020", dt.datetime(2026, 11, 30, 15, tzinfo=UTC))
    assert t.valid_to == dt.datetime(2026, 12, 1, 15, tzinfo=UTC)
    assert not T.at(t, dt.datetime(2026, 12, 1, 18, tzinfo=UTC))["couvre"]


def test_entete_illisible_echec():
    assert T.parse("TAF", REF).status == "failed"


LFPN_0705 = ("TAF LFPN 070500Z 0706/0715 07005KT 6000 OVC006 TEMPO 0706/0710 4000 BR OVC003 "
             "BECMG 0710/0713 VRB03KT CAVOK")


def test_becmg_favorable_hors_lecture_prudente():
    """7/12 : le BECMG CAVOK en transition dans la fenêtre n'est pas listé comme groupe défavorable."""
    res = T.at(T.parse(LFPN_0705, dt.datetime(2026, 12, 7, 6, 59, tzinfo=UTC)),
               dt.datetime(2026, 12, 7, 9, 30, tzinfo=UTC), 60)
    assert all("CAVOK" not in g["texte"] for g in res["fenetre_seule"])
    assert res["a_eta"]["ceiling_ft"] == 300 and res["a_eta"]["vis_m"] == 4000
