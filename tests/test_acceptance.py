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
    assert side["verdict"] == "NO-GO" and side["valable_jusqu_utc"] == "2026-12-06T20:00Z"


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
