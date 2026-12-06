import vertical as V

REF_2000M = {"alt_ft": 6562, "t_c": 3.0, "source": "bulletin MétéoSuisse (prévision texte)", "nature": "altitude"}


def test_exemple_de_l_audit_moins_4():
    e = V.estimate(10000, ref=REF_2000M)
    assert e["niveau"] == "B" and e["label"] == "estimation ISA simplifiée"
    assert abs(e["valeur"] - (-3.9)) < 0.05
    assert e["bas"] == -7.3 and e["haut"] == 3.0            # enveloppe 3 à 0 °C/1 000 ft
    assert any("pas une mesure" in w for w in e["avertissements"])


def test_profil_avec_inversion_supplante_le_gradient():
    prof = [(1500, 1.0), (3000, -1.5), (4000, 4.0), (10000, -6.0)]   # inversion au sommet du stratus
    e = V.estimate(3500, profile=prof, ref=REF_2000M)
    assert e["niveau"] == "A" and e["inversions"] == [(3000, 4000)]
    assert e["valeur"] == 1.2


def test_metno_refuse_comme_temperature_a_10000ft():
    e = V.estimate(10000, ref={"alt_ft": 1521, "t_c": 3.0, "source": "met.no Locationforecast"})
    assert e["niveau"] == "C" and e["valeur"] is None          # pas de valeur centrale à 8 500 ft du sol
    assert e["bas"] < e["haut"]


def test_surface_proche_donne_une_valeur_marquee():
    e = V.estimate(3000, ref={"alt_ft": 1521, "t_c": 2.0, "source": "METAR LFLP", "nature": "surface"})
    assert e["niveau"] == "C" and e["valeur"] is not None and "SURFACE" in e["avertissements"][0]


def test_sans_reference_pas_d_estimation():
    assert V.estimate(10000)["valeur"] is None


def test_audit2_plage_nommee_scenarios_pas_intervalle():
    r = V.estimate(10000, ref={"alt_ft": 6562, "t_c": 3.0, "source": "bulletin MétéoSuisse", "nature": "altitude"})
    assert r["niveau"] == "B" and "scénarios de sensibilité" in r["plage"] and "pas un intervalle" in r["plage"]
    assert "enveloppe" not in r["methode"]


def test_audit2_altitude_metno_est_le_terrain_pas_un_niveau():
    """met.no à 1 956 m : altitude du terrain ; même déclarée « altitude », la référence reste de surface."""
    r = V.estimate(10000, ref={"alt_ft": 6417, "t_c": 3.2, "source": "met.no Locationforecast Courchevel",
                               "nature": "altitude"})
    assert r["niveau"] == "C" and r["valeur"] is None
