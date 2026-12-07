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
