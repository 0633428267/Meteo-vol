"""ICON-CH1 (MétéoSuisse) : choix d'un cycle complet, 22/12/2026."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_icon_ch1 as CH1  # noqa: E402

HORIZONS = [dt.timedelta(hours=h) for h in range(0, 34, 3)]


def _publie(cycles_complets):
    def available(var, horizon, ref="latest"):
        return ref in cycles_complets or horizon == dt.timedelta(0)
    return available


def test_run_trop_recent_on_recule(monkeypatch):
    # cas du 21/12 22:18Z : le run de 21Z n'a que +0, celui de 18Z est complet
    monkeypatch.setattr(CH1, "available", _publie({"2026-12-21T18:00:00Z"}))
    essais = []
    ref, recul = CH1.choisir_cycle("2026-12-21T21:00Z", HORIZONS, essais)
    assert (ref, recul) == ("2026-12-21T18:00:00Z", 1)
    assert essais == [{"cycle": "2026-12-21T21:00:00Z", "derniere_echeance_publiee": False},
                      {"cycle": "2026-12-21T18:00:00Z", "derniere_echeance_publiee": True}]


def test_run_recent_complet_garde(monkeypatch):
    monkeypatch.setattr(CH1, "available", _publie({"2026-12-21T21:00:00Z", "2026-12-21T18:00:00Z"}))
    assert CH1.choisir_cycle("2026-12-21T21:00Z", HORIZONS) == ("2026-12-21T21:00:00Z", 0)


def test_aucun_cycle_complet_on_garde_le_plus_recent(monkeypatch):
    monkeypatch.setattr(CH1, "available", _publie(set()))
    assert CH1.choisir_cycle("2026-12-22T00:00Z", HORIZONS) == ("2026-12-22T00:00:00Z", 0)


def test_erreur_de_requete_comptee_comme_absente(monkeypatch):
    def available(var, horizon, ref="latest"):
        if ref.startswith("2026-12-21T21"):
            raise RuntimeError("STAC indisponible")
        return True
    monkeypatch.setattr(CH1, "available", available)
    assert CH1.choisir_cycle("2026-12-21T21:00Z", HORIZONS) == ("2026-12-21T18:00:00Z", 1)
