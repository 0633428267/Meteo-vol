"""Acceptation de bout en bout : le rejeu du brief du 6/12 (mêmes données) doit passer tous les critères."""
import datetime as dt
import json
import os

import acceptance
import brief_pdf

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "brief_rejeu.json")


def _build(tmp_path, brief):
    now = dt.datetime(2026, 12, 6, 19, 5, tzinfo=dt.timezone.utc)
    f, side = brief_pdf.build("", brief, str(tmp_path), now)
    return f, side


def test_rejeu_passe_tous_les_criteres(tmp_path):
    f, side = _build(tmp_path, json.load(open(FIX)))
    res = acceptance.check(f)
    assert all(ok for _, _, ok in res), [r for r in res if not r[2]]
    # TAF LFLP suivant estimé ≈ 20Z ± 60 min : la borne précoce 19Z est retenue (audit 2, 3.2)
    assert side["verdict"] == "NO-GO" and side["valable_jusqu_utc"] == "2026-12-06T19:00Z"
    assert "ESTIMATION" in side["motif_expiration"] and "entre 19:00Z et 21:00Z" in side["motif_expiration"]


def test_via_annecy_sans_escale_donne_un_point_de_passage(tmp_path):
    b = json.load(open(FIX))
    b["route"].pop("escales")
    f, _ = _build(tmp_path, b)
    t = acceptance.text_of(f)
    assert "LFLP point de passage" in " ".join(t.split()) and "escale (72" not in t


def test_versions_du_meme_jour_ne_s_ecrasent_pas(tmp_path):
    b = json.load(open(FIX))
    f1, s1 = brief_pdf.build("", b, str(tmp_path), dt.datetime(2026, 12, 6, 19, 5, tzinfo=dt.timezone.utc))
    f2, s2 = brief_pdf.build("", b, str(tmp_path), dt.datetime(2026, 12, 6, 19, 40, tzinfo=dt.timezone.utc))
    assert f1 != f2 and os.path.exists(f1) and s2["rang_du_jour"] == 2


FIX2 = os.path.join(os.path.dirname(__file__), "fixtures", "brief_rejeu_2314.json")


def test_rejeu_2314_passe_les_criteres_de_l_audit_2(tmp_path):
    """Audit du brief 20261206-2314 : mêmes données, règles corrigées -> tous les critères, sans régresser."""
    now = dt.datetime(2026, 12, 6, 22, 40, tzinfo=dt.timezone.utc)
    f, side = brief_pdf.build("", json.load(open(FIX2)), str(tmp_path), now)
    for crit in (acceptance.CRITERES, acceptance.CRITERES_AUDIT2):
        res = acceptance.check(f, crit)
        assert all(ok for _, _, ok in res), [r for r in res if not r[2]]
    assert side["verdict"] == "INDÉTERMINÉ" and side["indice"] == "N/D"
    t = " ".join(acceptance.text_of(f).split())
    assert "déclassé : phase en altitude sans profil" in t          # croisière : met.no = surface
    assert "déclassé : preuves seulement transférées" in t           # descente : bulletin suisse hors Tarentaise


FIX3 = os.path.join(os.path.dirname(__file__), "fixtures", "brief_reel_0019.json")


def test_criteres_conditionnels_brief_sans_taf_partiel_ni_estimation_isa(tmp_path):
    """Brief du 7/12 00h19 : TAF bruts complets, profils de niveau A. Les critères 3.7, 3.3 et 3.4 ne doivent
    pas exiger de parler d'un TAF partiel ou d'une estimation ISA qui n'existent pas (correctif du 7/12)."""
    now = dt.datetime(2026, 12, 6, 23, 19, tzinfo=dt.timezone.utc)
    f, side = brief_pdf.build("", json.load(open(FIX3)), str(tmp_path), now)
    for crit in (acceptance.CRITERES, acceptance.CRITERES_AUDIT2):
        res = acceptance.check(f, crit)
        assert all(ok for _, _, ok in res), [r for r in res if not r[2]]
    t = " ".join(acceptance.text_of(f).split())
    assert "profil (mesure ou modèle)" in t and side["verdict"] == "INDÉTERMINÉ"
