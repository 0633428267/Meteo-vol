"""Déclenchement par l'agenda (événements « VOL … »)."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import agenda as A  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 7, 21, 0, tzinfo=UTC)

ICS = "\r\n".join([
    "BEGIN:VCALENDAR",
    "BEGIN:VEVENT", "UID:1", "SUMMARY:VOL LFPN-LFLP-LFLJ",
    "DTSTART;TZID=Europe/Paris:20261208T103000", "DTEND;TZID=Europe/Paris:20261208T133000", "END:VEVENT",
    "BEGIN:VEVENT", "UID:2", "SUMMARY:Dîner", "DTSTART:20261207T190000Z", "DTEND:20261207T210000Z", "END:VEVENT",
    "BEGIN:VEVENT", "UID:3", "SUMMARY:VOL journée entière", "DTSTART;VALUE=DATE:20261208", "END:VEVENT",
    "BEGIN:VEVENT", "UID:4", "SUMMARY:VOL LFPN-LFLP dans", " trois jours",
    "DTSTART:20261211T093000Z", "DTEND:20261211T123000Z", "END:VEVENT",
    "END:VCALENDAR", ""])


def test_lecture_et_filtre():
    v = A.vols(A.evenements(ICS), NOW)
    assert len(v) == 1
    assert v[0]["debut"] == dt.datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
    assert v[0]["duree_h"] == 3.0 and v[0]["codes"] == ["LFPN", "LFLP", "LFLJ"]


def test_ligne_pliee():
    e = [x for x in A.evenements(ICS) if x.get("UID") == "4"][0]
    assert e["SUMMARY"] == "VOL LFPN-LFLP danstrois jours"


def test_route():
    v = A.vols(A.evenements(ICS), NOW)[0]
    assert A.route_de(v, {"LFPN", "LFLP", "LFLJ"}) == ("LFPN,LFLP,LFLJ", None)
    r, note = A.route_de({"codes": ["LFPN", "XXXX"]}, {"LFPN"})
    assert r == A.ROUTE_DEFAUT and note


VOL = {"debut": dt.datetime(2026, 12, 8, 9, 30, tzinfo=UTC), "duree_h": 3.0}
COUVRE = ["2026-12-08T08:30Z", "2026-12-08T13:30Z"]


def test_premiere_fois():
    assert A.decision(VOL, None, [], NOW)[0] is True


def test_deja_couvert_et_recent():
    log = {"fenetre_utc": COUVRE, "started_utc": "2026-12-07T19:00:00Z"}
    assert A.decision(VOL, log, [], NOW)[0] is False


def test_rafraichi_apres_6_h():
    log = {"fenetre_utc": COUVRE, "started_utc": "2026-12-07T14:30:00Z"}
    assert A.decision(VOL, log, [], NOW)[0] is True


def test_autre_fenetre():
    log = {"fenetre_utc": ["2026-12-07T08:30Z", "2026-12-07T13:30Z"], "started_utc": "2026-12-07T19:00:00Z"}
    assert A.decision(VOL, log, [], NOW)[0] is True


def test_attend_un_lancement_en_cours():
    log = {"fenetre_utc": ["2026-12-07T08:30Z", "2026-12-07T13:30Z"], "started_utc": "2026-12-07T20:40:00Z"}
    assert A.decision(VOL, log, [], NOW)[0] is False


def test_plafond_24_h():
    hist = [{"debut": "2026-12-07T10:00:00Z", "total_requetes": 800},
            {"debut": "2026-12-07T16:00:00Z", "total_requetes": 750}]
    lancer, motif = A.decision(VOL, None, hist, NOW)
    assert lancer is False and "plafond" in motif


# ---- masquage dans les journaux publics (8/12/2026)
CLE = "https://exemple.invalid/agenda-secret.ics"


def test_empreinte_couvre_le_meme_vol():
    d, f = A.fenetre(VOL)
    log = {"fenetre_empreinte": A.empreinte(d, f, CLE), "fenetre_utc": None, "started_utc": "2026-12-07T19:00:00Z"}
    assert A.decision(VOL, log, [], NOW, CLE)[0] is False


def test_empreinte_autre_vol():
    autre = {"debut": dt.datetime(2026, 12, 8, 13, 0, tzinfo=UTC), "duree_h": 3.0}
    d, f = A.fenetre(autre)
    log = {"fenetre_empreinte": A.empreinte(d, f, CLE), "started_utc": "2026-12-07T19:00:00Z"}
    assert A.decision(VOL, log, [], NOW, CLE)[0] is True


def test_empreinte_ne_contient_pas_l_heure():
    d, f = A.fenetre(VOL)
    e = A.empreinte(d, f, CLE)
    assert len(e) == 20 and "2026" not in e and e != A.empreinte(d, f, "autre-cle")


def test_meme_fenetre_que_fetch_grids():
    import fetch_grids as FG
    d, f = FG.fenetre_vol("2026-12-08 10:30", 3)
    d2, f2 = A.fenetre(VOL)
    assert (d.replace(tzinfo=UTC), f.replace(tzinfo=UTC)) == (d2, f2)


def test_ecrire_env_masque_et_ne_publie_rien(tmp_path, monkeypatch, capsys):
    env = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ENV", str(env))
    vol = dict(VOL, titre="VOL LFPN-LFLP-LFLJ")
    A.ecrire_env(vol, "LFPN,LFLP,LFLJ", CLE)
    sortie = capsys.readouterr().out
    lignes_visibles = [l for l in sortie.splitlines() if not l.startswith("::add-mask::")]
    assert not any("10:30" in l or "LFLP" in l for l in lignes_visibles)
    assert "::add-mask::2026-12-08 10:30" in sortie and "::add-mask::LFPN,LFLP,LFLJ" in sortie
    assert "::add-mask::VOL LFPN-LFLP-LFLJ" in sortie
    contenu = env.read_text()
    assert "VOL_DEPART=2026-12-08 10:30" in contenu and "ROUTE=LFPN,LFLP,LFLJ" in contenu
    assert "FENETRE_EMPREINTE=" in contenu


def test_main_n_affiche_ni_titre_ni_heure(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("AGENDA_ICS_URL", CLE)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setattr(A, "_lire", lambda url, timeout=30: ICS)
    monkeypatch.setattr(A, "_json_data", lambda repo, nom: None)
    vrai_now = dt.datetime

    class FauxDT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(A.dt, "datetime", FauxDT)
    monkeypatch.setattr(sys, "argv", ["agenda.py"])
    assert A.main() == 0
    monkeypatch.setattr(A.dt, "datetime", vrai_now)
    sortie = capsys.readouterr().out
    assert "LFLP" not in sortie and "10:30" not in sortie and "09:30" not in sortie
    assert (tmp_path / "out").read_text().strip() == "lancer=true"
