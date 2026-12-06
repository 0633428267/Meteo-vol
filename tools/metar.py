"""
METAR : heure d'observation, âge à l'édition ET à l'heure de passage, usage, trous de série
(backlog B3, audit 3.10).
"""
from __future__ import annotations

import datetime as dt
import re

from taf import _ddhh, decode

UTC = dt.timezone.utc


def parse(raw: str, ref: dt.datetime):
    toks = [t for t in raw.split() if t not in ("METAR", "SPECI", "AUTO", "COR")]
    st = toks[0]
    obs_tok = next(t for t in toks if re.fullmatch(r"\d{6}Z", t))
    obs = _ddhh(obs_tok[:4], ref) + dt.timedelta(minutes=int(obs_tok[4:6]))
    body = []
    for t in toks[2:]:
        if t in ("BECMG", "TEMPO", "NOSIG"):  # tendance : pas l'observation
            break
        body.append(t)
    c = decode(body)
    tm = next((re.fullmatch(r"(M?\d{2})/(M?\d{2})", t) for t in body if re.fullmatch(r"M?\d{2}/M?\d{2}", t)), None)
    if tm:
        c["t"] = int(tm.group(1).replace("M", "-"))
        c["td"] = int(tm.group(2).replace("M", "-"))
    return {"station": st, "obs": obs, "raw": raw, "cond": c}


def usage(obs: dt.datetime, edited: dt.datetime, eta: dt.datetime):
    """Ce qu'une observation peut dire de l'heure de passage."""
    age_ed = (edited - obs).total_seconds() / 60
    age_eta = (eta - obs).total_seconds() / 60
    if age_ed <= 60 and age_eta <= 120:
        u = "observation actuelle"
    elif age_eta <= 180:
        u = "tendance récente"
    else:
        u = "trop ancienne pour l'heure de passage : persistance seulement"
    return {"age_edition_min": round(age_ed), "age_eta_min": round(age_eta), "usage": u}


def gaps(obs_times, expected_min=30):
    """Intervalles sans observation récupérée (au-delà de 1,5 fois la cadence attendue)."""
    ts = sorted(obs_times)
    return [(a, b) for a, b in zip(ts, ts[1:]) if (b - a).total_seconds() / 60 > expected_min * 1.5]
