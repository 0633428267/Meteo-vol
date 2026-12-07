"""
Parseur TAF et intersection avec l'heure de passage (backlog B2, audit 3.7 et 3.9).

- Découpe un TAF en groupes : base, BECMG, TEMPO, PROB30/40 (seul ou avec TEMPO), FM.
- Date chaque groupe et dit, pour une heure donnée : en vigueur (base), actif à l'heure exacte,
  actif dans la fenêtre heure ± marge (incertitude sur l'heure d'arrivée), expiré ou à venir.
- Ne décode que le texte réellement récupéré. Un TAF « partial » reste partiel : aucun groupe n'est
  reconstruit ou deviné, et la conclusion le signale.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

UTC = dt.timezone.utc
WX = re.compile(r"^(?:[-+]|VC)?(?:MI|BC|PR|DR|BL|SH|TS|FZ)?(?:DZ|RA|SN|SG|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|PO|SQ|"
                r"FC|SS|DS)+$")
CLOUD = re.compile(r"^(FEW|SCT|BKN|OVC)(\d{3})(CB|TCU)?$")
VV = re.compile(r"^VV(\d{3}|///)$")
TRUNC_MARKS = ("…", "...", "(suite", "non récupéré")


@dataclass
class Group:
    kind: str                 # BASE, BECMG, TEMPO, PROB, PROB TEMPO, FM
    start: dt.datetime
    end: dt.datetime
    text: str
    prob: int | None = None
    cond: dict = field(default_factory=dict)


@dataclass
class Taf:
    station: str
    issued: dt.datetime
    valid_from: dt.datetime
    valid_to: dt.datetime
    groups: list
    raw: str
    status: str               # complete, partial, failed
    notes: list = field(default_factory=list)


def _ddhh(tok, ref):
    d, h = int(tok[:2]), int(tok[2:4])
    base = ref.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    # mois : celui de la référence, sauf saut de fin de mois
    month_shift = 0
    if d - ref.day > 15:
        month_shift = -1
    elif ref.day - d > 15:
        month_shift = 1
    y, m = base.year, base.month + month_shift
    if m == 0:
        y, m = y - 1, 12
    elif m == 13:
        y, m = y + 1, 1
    return dt.datetime(y, m, d, tzinfo=UTC) + dt.timedelta(hours=h)


def decode(tokens):
    c = {"clouds": [], "wx": []}
    for t in tokens:
        if t == "CAVOK":
            c["vis_m"], c["cavok"] = 10000, True
        elif re.fullmatch(r"\d{4}", t):
            c["vis_m"] = int(t)
        elif t in ("NSC", "SKC", "NCD"):
            c["clouds"].append(t)
        elif t == "NSW":
            c["wx"].append("NSW")
        elif CLOUD.match(t):
            m = CLOUD.match(t)
            c["clouds"].append(f"{m.group(1)}{m.group(2)}")
        elif VV.match(t):
            c["clouds"].append(t)
        elif WX.match(t):
            c["wx"].append(t)
        elif re.fullmatch(r"(\d{3}|VRB)\d{2,3}(G\d{2,3})?KT", t):
            c["wind"] = t
    ceil = [int(x[3:6]) * 100 for x in c["clouds"] if x[:3] in ("BKN", "OVC") and x[3:6].isdigit()]
    ceil += [int(x[2:]) * 100 if x[2:].isdigit() else 0 for x in c["clouds"] if x.startswith("VV")]
    if ceil:
        c["ceiling_ft"] = min(ceil)
    elif c.get("cavok") or any(x in ("NSC", "SKC") for x in c["clouds"]):
        c["ceiling_ft"] = None  # pas de plafond annoncé
    return c


def parse(raw: str, ref: dt.datetime, status: str = "complete") -> Taf:
    """ref = heure de récupération (pour situer jour et mois). status = complete / partial / failed,
    donné par la récupération ; un texte portant une marque de troncature est rétrogradé en partial."""
    text = " ".join(raw.split())
    notes = []
    if any(m in text for m in TRUNC_MARKS):
        status, notes = "partial", notes + ["texte marqué tronqué"]
        for m in TRUNC_MARKS:
            text = text.split(m)[0].strip()
    toks = [t for t in text.split() if t not in ("TAF", "AMD", "COR", "RTD")]
    try:
        st = toks[0]
        issued_tok = toks[1]
        issued = _ddhh(issued_tok[:4], ref) + dt.timedelta(minutes=int(issued_tok[4:6]))
        v0, v1 = toks[2].split("/")
        vf, vt = _ddhh(v0, issued), _ddhh(v1, issued)
    except (IndexError, ValueError):
        return Taf("?", ref, ref, ref, [], raw, "failed", ["en-tête illisible"])
    body = toks[3:]
    groups, cur, kind, prob, period = [], [], "BASE", None, (vf, vt)

    def close():
        if kind:
            groups.append(Group(kind, period[0], period[1], " ".join(cur), prob, decode(cur)))

    i = 0
    while i < len(body):
        t = body[i]
        if t in ("BECMG", "TEMPO") or re.fullmatch(r"PROB\d{2}", t) or re.fullmatch(r"FM\d{6}", t):
            close()
            cur, prob = [], None
            if t.startswith("PROB"):
                prob = int(t[4:])
                if i + 1 < len(body) and body[i + 1] == "TEMPO":
                    kind, i = "PROB TEMPO", i + 1
                else:
                    kind = "PROB"
            elif t.startswith("FM"):
                kind = "FM"
                start = _ddhh(t[2:6], issued) + dt.timedelta(minutes=int(t[6:8]))
                period = (start, vt)
                i += 1
                continue
            else:
                kind = t
            if i + 1 < len(body) and re.fullmatch(r"\d{4}/\d{4}", body[i + 1]):
                a, b = body[i + 1].split("/")
                period = (_ddhh(a, issued), _ddhh(b, issued))
                i += 2
                continue
            notes.append(f"groupe {t} sans période lisible")
            period = (vf, vt)
        elif not re.fullmatch(r"T[XN]M?\d{2}/\d{4}Z", t):
            cur.append(t)
        i += 1
    close()
    # fin d'un FM = début du FM suivant
    fms = [g for g in groups if g.kind == "FM"]
    for a, b in zip(fms, fms[1:]):
        a.end = b.start
    return Taf(st, issued, vf, vt, groups, raw, status, notes)


def _overlap_min(g, w0, w1):
    a, b = max(g.start, w0), min(g.end, w1)
    return max(0, int((b - a).total_seconds() // 60))


def at(taf: Taf, t: dt.datetime, margin_min: int = 60):
    """Situation à l'heure t : base en vigueur, groupes actifs à t, groupes actifs dans t ± marge."""
    w0, w1 = t - dt.timedelta(minutes=margin_min), t + dt.timedelta(minutes=margin_min)
    out = {"couvre": taf.valid_from <= t <= taf.valid_to, "base": {}, "groupes": [], "statut_texte": taf.status,
           "notes": list(taf.notes)}
    base = dict(next((g.cond for g in taf.groups if g.kind == "BASE"), {}))
    for g in taf.groups:
        if g.kind == "FM" and g.start <= t:
            base = dict(g.cond)
        if g.kind == "BECMG" and g.end <= t:
            base.update({k: v for k, v in g.cond.items() if v not in ([], None)})
    out["base"] = base
    for g in taf.groups:
        if g.kind == "BASE":
            continue
        if g.kind == "BECMG":
            etat = "en vigueur (changement terminé)" if g.end <= t else (
                "en transition à l'heure prévue" if g.start <= t < g.end else (
                    "en transition dans la fenêtre" if g.start < w1 and g.end > w0 else "à venir"))
        elif g.kind == "FM":
            etat = "en vigueur" if g.start <= t < g.end else ("à venir" if g.start > t else "remplacé")
        else:
            if g.start <= t < g.end:
                etat = "actif à l'heure prévue"
            elif g.start < w1 and g.end > w0:
                etat = (f"pas actif à l'heure prévue ; recoupe la fenêtre ±{margin_min} min sur "
                        f"{_overlap_min(g, w0, w1)} min")
            elif g.end <= w0:
                etat = "expiré"
            else:
                etat = "à venir"
        out["groupes"].append({"type": g.kind, "prob": g.prob, "debut": g.start, "fin": g.end, "texte": g.text,
                               "etat": etat, "cond": g.cond, "actif_eta": g.start <= t < g.end,
                               "recouvrement_min": _overlap_min(g, w0, w1)})
    # Deux lectures séparées (audit 2, 2.5) :
    # - a_eta : base + groupes actifs À L'HEURE PRÉVUE exacte (ce que le TAF annonce pour cette heure) ;
    # - retenu : lecture PRUDENTE de la règle 9, qui ajoute les groupes défavorables recoupant la fenêtre
    #   ±marge (l'heure de passage elle-même est incertaine). Ce n'est pas « la condition attendue ».
    def worst_of(groups):
        w = {"ceiling_ft": base.get("ceiling_ft"), "vis_m": base.get("vis_m"), "wx": list(base.get("wx", []))}
        for g in groups:
            c = g["cond"]
            if c.get("ceiling_ft") is not None and (w["ceiling_ft"] is None or c["ceiling_ft"] < w["ceiling_ft"]):
                w["ceiling_ft"] = c["ceiling_ft"]
            if c.get("vis_m") is not None and (w["vis_m"] is None or c["vis_m"] < w["vis_m"]):
                w["vis_m"] = c["vis_m"]
            w["wx"] += [x for x in c.get("wx", []) if x not in w["wx"]]
        return w

    at_eta = [g for g in out["groupes"] if g["etat"] in ("actif à l'heure prévue", "en transition à l'heure prévue")]
    def defavorable(g):  # un groupe favorable (CAVOK, plafond qui remonte) n'entre jamais dans la lecture prudente
        c = g["cond"]
        return ((c.get("ceiling_ft") is not None and (base.get("ceiling_ft") is None
                                                      or c["ceiling_ft"] < base["ceiling_ft"]))
                or (c.get("vis_m") is not None and (base.get("vis_m") is None or c["vis_m"] < base["vis_m"]))
                or any(w for w in c.get("wx", []) if w not in base.get("wx", [])))

    window = [g for g in out["groupes"] if g not in at_eta and defavorable(g)
              and (g["etat"].startswith("pas actif à l'heure prévue") or g["etat"] == "en transition dans la fenêtre")]
    out["a_eta"] = worst_of(at_eta)
    out["retenu"] = worst_of(at_eta + window)
    out["fenetre_seule"] = window       # groupes qui ne jouent que dans la lecture prudente
    if taf.status != "complete":
        out["notes"].append("TAF incomplet : les groupes non récupérés ne sont ni reconstruits ni supposés ; "
                            "la situation retenue peut être plus mauvaise")
    return out
