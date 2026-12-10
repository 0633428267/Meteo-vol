#!/usr/bin/env python3
"""
Brief météo PDF versionné (version 2, après l'audit du 6/12/2026).

Plan (audit §7) :
  1. Résumé : identification, verdict météo et sa base en mots (plus d'indice /100 depuis le 10/12/2026), complétude des
     sources, route continue avec heures de passage, hypothèses.
  2. Conditions attendues par point : TAF à l'heure de passage (groupes actifs, expirés, à venir), METAR
     avec âge à l'édition ET à l'heure de passage, proxies séparés, estimations thermiques étiquetées,
     enveloppes montée / descente.
  3. Matrice des sources (statuts : complet, partiel, échec, non accessible, non consulté, hors domaine,
     hors période, trop ancien, absent) et validité motivée.
  4. METAR / TAF bruts et groupes décodés ; SIGMET ; PIREP avec couverture.
  5. Produits spécialisés et GRAMET : demandé, reçu, échec, non disponible, non consulté ; cartes autorouter
     reçues (brief["cartes"] : fichier + légende), affichées en pleine largeur.
  6. Météo détaillée (phases, diagnostics A et B, webcams, coupes du dépôt).
  7. Contexte opérationnel, séparé de la météo.
  8. Limites, hypothèses, revalidation, historique des versions.

Entrée : brief.json (voir exemples/brief_exemple.json) rédigé par Claude, + dépôt facultatif.
  python tools/brief_pdf.py --repo UTILISATEUR/meteo-vol --brief brief.json --out briefs/
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import html
import json
import os
import sys
import time
import zoneinfo

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coupe  # noqa: E402
import metar as MET  # noqa: E402
import route as R  # noqa: E402
import scoring as SC  # noqa: E402
import sources as src  # noqa: E402
import taf as TAF  # noqa: E402
import terrains  # noqa: E402
import vertical as VERT  # noqa: E402

from reportlab.lib import colors  # noqa: E402
from reportlab.lib.enums import TA_LEFT  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import cm  # noqa: E402
from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402
from reportlab.platypus import (CondPageBreak, Image, KeepTogether, PageBreak, Paragraph,  # noqa: E402
                                SimpleDocTemplate, Spacer, Table, TableStyle)

UTC = dt.timezone.utc
VERSION_OUTIL = "brief_pdf 2.0"
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]
ALPES = ((45.2, 46.4), (5.7, 7.1))

FONT, BOLD, MONO = "Helvetica", "Helvetica-Bold", "Courier"
for name, path in (("DejaVu", "DejaVuSans.ttf"), ("DejaVu-Bold", "DejaVuSans-Bold.ttf"),
                   ("DejaVuMono", "DejaVuSansMono.ttf")):
    for d in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", os.path.dirname(__file__)):
        if os.path.exists(os.path.join(d, path)):
            pdfmetrics.registerFont(TTFont(name, os.path.join(d, path)))
            break
if "DejaVu" in pdfmetrics.getRegisteredFontNames():
    FONT, BOLD = "DejaVu", "DejaVu-Bold"
if "DejaVuMono" in pdfmetrics.getRegisteredFontNames():
    MONO = "DejaVuMono"

INK, MUTED, RULE, BAND = (colors.HexColor(x) for x in ("#1d2733", "#5b6675", "#c9d1db", "#eef2f6"))
GREEN, AMBER, RED, GREY, ORANGE = "#d8efdc", "#fbe7c6", "#f6d0d0", "#e4e4e4", "#fbd9a8"
STATUS = {"ok": GREEN, "complet": GREEN, "reçu": GREEN, "utilisable": GREEN, "non": GREEN, "aucun": GREEN,
          "limite": AMBER, "incertain": AMBER, "partiel": AMBER, "périmée": AMBER, "figée": AMBER,
          "faible": "#fff3c4", "possible": ORANGE, "modéré": ORANGE, "demandé": AMBER,
          "no-go": RED, "échec": RED, "fort": "#f6c0c0", "probable": "#f6c0c0",
          "inconnu": GREY, "non consulté": GREY, "non accessible": GREY, "absent": GREY, "hors domaine": GREY,
          "hors période": GREY, "trop ancien": GREY, "non disponible": GREY, "nuit": GREY,
          "aucun signal défavorable": GREEN, "non évalué": GREY, "risque possible": ORANGE,
          "supersédé": AMBER, "résumé seul": AMBER, "récupéré mais obsolète": GREY, "pas actif": GREY}
VERDICT = {"GO CONDITIONNEL": "#2e7d4f", "INDÉTERMINÉ": "#b36b00", "NO-GO": "#b3261e"}
VERDICT_SECTEUR = {"GO": "#1b6b3a", "GO CONDITIONNEL": "#2e7d4f", "INCERTAIN": "#b36b00", "NO-GO": "#b3261e"}

ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=ss["Heading1"], fontName=BOLD, fontSize=16, leading=20, textColor=INK, spaceAfter=3)
H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontName=BOLD, fontSize=12, leading=15, textColor=INK,
                    spaceBefore=9, spaceAfter=4)
H3 = ParagraphStyle("H3", parent=ss["Heading3"], fontName=BOLD, fontSize=10, leading=12.5, textColor=INK,
                    spaceBefore=5, spaceAfter=2)
BODY = ParagraphStyle("B", parent=ss["BodyText"], fontName=FONT, fontSize=9.2, leading=12, textColor=INK,
                      alignment=TA_LEFT)
SMALL = ParagraphStyle("S", parent=BODY, fontSize=7.8, leading=9.8, textColor=MUTED)
CELL = ParagraphStyle("C", parent=BODY, fontSize=7.7, leading=9.4)
CELLB = ParagraphStyle("CB", parent=CELL, fontName=BOLD)
MONOS = ParagraphStyle("M", parent=BODY, fontName=MONO, fontSize=7.4, leading=9.2)


def P(text, style=BODY):
    return Paragraph(html.escape(str(text)).replace("\n", "<br/>"), style)


def status_key(v):
    v = str(v).lower()
    for k in sorted(STATUS, key=len, reverse=True):
        if v.startswith(k):
            return k
    return None


def table(rows, widths, header=True, status_cols=()):
    data = [[c if not isinstance(c, str) else P(c, CELLB if (header and i == 0) else CELL) for c in r]
            for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.4, RULE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
          ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    if header:
        st.append(("BACKGROUND", (0, 0), (-1, 0), BAND))
    for col in status_cols:
        for i, r in enumerate(rows[1 if header else 0:], start=1 if header else 0):
            k = status_key(r[col]) if isinstance(r[col], str) else None
            if k:
                st.append(("BACKGROUND", (col, i), (col, i), colors.HexColor(STATUS[k])))
    t.setStyle(TableStyle(st))
    return t


FR_STATUS = {"complete": "complet", "partial": "partiel", "failed": "échec"}


def ceil_txt(c):
    v = c.get("ceiling_ft")
    return "aucun" if v is None else f"{v} ft sol"


def pt(x):
    return src.parse_t(x) if x else None


def parse_local(s, tz):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t.replace(tzinfo=tz) if t.tzinfo is None else t


def ampm(lt):
    """Heure locale sur 12 h avec AM / PM (demande de JC, 7/12/2026) et le nom du fuseau (10/12/2026 : toute
    heure dit si elle est locale ou Z) : 10:30 AM Paris, 9:15 PM Paris."""
    h = lt.hour % 12 or 12
    nom = getattr(lt.tzinfo, "key", "") or ""
    nom = nom.split("/")[-1].replace("_", " ") if nom else "loc."
    return f"{h}:{lt:%M} {'AM' if lt.hour < 12 else 'PM'} {nom}"


def dual(t, tz, date=True):
    if t is None:
        return "n/d"
    lt = t.astimezone(tz)
    return f"{lt:%d/%m} {ampm(lt)} ({t:%H:%M}Z)" if date else f"{ampm(lt)} ({t:%H:%M}Z)"


def age(a, b):
    if a is None or b is None:
        return "n/d"
    m = int((b - a).total_seconds() // 60)
    sign = "-" if m < 0 else ""
    m = abs(m)
    return f"{sign}{m // 60} h {m % 60:02d}" if m >= 60 else f"{sign}{m} min"


class Frame:
    def __init__(self, meta):
        self.m = meta

    def __call__(self, canv, doc):
        m, (w, h) = self.m, A4
        canv.saveState()
        if m.get("exemple"):
            canv.saveState()
            canv.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.13))
            canv.setFont(BOLD, 46)
            canv.translate(w / 2, h / 2)
            canv.rotate(35)
            canv.drawCentredString(0, 0, "EXEMPLE – DONNÉES SIMULÉES")
            canv.restoreState()
        canv.setFillColor(INK)
        canv.setFont(BOLD, 8.5)
        canv.drawString(1.6 * cm, h - 1.1 * cm, m["titre_court"])
        canv.setFont(FONT, 8)
        canv.drawRightString(w - 1.6 * cm, h - 1.1 * cm, f"Brief n° {m['version']}  ·  édité {m['edite_court']}")
        canv.setStrokeColor(RULE)
        canv.line(1.6 * cm, h - 1.3 * cm, w - 1.6 * cm, h - 1.3 * cm)
        canv.line(1.6 * cm, 1.45 * cm, w - 1.6 * cm, 1.45 * cm)
        canv.setFillColor(MUTED)
        canv.setFont(FONT, 7.3)
        canv.drawString(1.6 * cm, 1.1 * cm, f"Valable jusqu'à {m['validite_txt']} ({m['validite_motif'][:70]})")
        canv.drawRightString(w - 1.6 * cm, 1.1 * cm, f"page {doc.page}")
        canv.drawString(1.6 * cm, 0.75 * cm, f"{m['rang_txt']} · aide au briefing, ni autorisation de vol ni "
                                             f"garantie d'absence de givrage · {VERSION_OUTIL}")
        canv.restoreState()


def best_section(repo, plan):
    order = [plan["modele"]] + [m for m in ("arome", "icon_ch1", "om_icon_d2", "om_ecmwf", "arpege", "om_gfs")
                                if m != plan["modele"]]
    tried = []
    for m in order:
        try:
            d = coupe.load(repo, coupe.model_file(m, plan["wps"]))
            s = coupe.section(d, plan["wps"], plan["depart"].replace(tzinfo=None), plan["gs"])
        except Exception:  # noqa: BLE001
            tried.append(f"{coupe.MODEL_LABEL.get(m, m)} indisponible")
            continue
        if np.mean([tv is not None for tv in s["tvalid"]]) >= 0.999 and not np.all(np.isnan(s["t"])):
            return m, d, s, tried
        tried.append(f"{coupe.MODEL_LABEL.get(m, m)} ne couvre pas l'heure du vol")
    return None, None, None, tried


def build(repo, brief, out_dir, now=None, exemple=False):
    t_proc = time.time()
    vol = brief.get("vol", {})
    tz = zoneinfo.ZoneInfo(vol.get("fuseau", "Europe/Paris"))
    now = now or dt.datetime.now(UTC)
    ref = pt(brief.get("heure_reference_utc")) or now        # heure à laquelle les âges sont calculés
    asked = pt(brief.get("demande_utc"))

    # ---------------- route continue (B1)
    r = brief["route"]
    pts = R.parse_route(r["points"], r.get("escales"))
    t_in = parse_local(r["decollage"], tz).astimezone(UTC)
    taxi = int(r.get("roulage_min", 10))
    takeoff = t_in + dt.timedelta(minutes=taxi) if r.get("type_heure") == "off-block" else t_in
    gs = float(r.get("gs_kt", vol.get("gs_kt", 130)))
    tl = R.timeline(pts, takeoff, gs)
    codes = [p.code for p in pts]
    tron = r.get("troncons") or [{"de": codes[0], "a": codes[-1], "altitude_ft": r.get("altitude_ft")}]
    when = {row["code"]: (row["etd_utc"] if row["type"] == "départ" else row["eta_utc"]) for row in tl}

    def alt_after(code):
        i = codes.index(code)
        for t_ in tron:
            if codes.index(t_["de"]) <= i < codes.index(t_["a"]):
                return t_.get("altitude_ft")
        return None

    def alt_before(code):
        i = codes.index(code)
        for t_ in tron:
            if codes.index(t_["de"]) < i <= codes.index(t_["a"]):
                return t_.get("altitude_ft")
        return None

    flight_times = [x for row in tl for x in (row["eta_utc"], row["etd_utc"]) if x]

    # ---------------- dépôt (facultatif)
    try:
        manifest = src.load_manifest(repo) if repo else None
    except Exception:  # noqa: BLE001
        manifest = None
    repo_ok = bool(manifest)
    repo_rows = src.freshness(manifest, ref, flight_times) if repo_ok else []

    # ---------------- observations : METAR et TAF (B2, B3, proxies)
    obs_out = []
    for o in brief.get("observations", []):
        rec = pt(o.get("recupere_utc")) or ref
        target = o.get("pour") or (o["station"] if o["station"] in when else codes[-1])
        t_point = when.get(target)
        item = {"o": o, "pour": target, "t": t_point, "metars": [], "taf": None, "at": None}
        for line in o.get("metar", []):
            try:
                m = MET.parse(line, rec)
                m["usage"] = MET.usage(m["obs"], ref, t_point) if t_point else None
                item["metars"].append(m)
            except (StopIteration, IndexError, ValueError):
                item["metars"].append({"raw": line, "erreur": "illisible"})
        ok = [m["obs"] for m in item["metars"] if "obs" in m]
        item["gaps"] = MET.gaps(ok, o.get("cadence_min", 30)) if len(ok) > 1 else []
        if o.get("taf"):
            item["taf"] = TAF.parse(o["taf"], rec, o.get("taf_statut", "complete"))
            if t_point:
                item["at"] = TAF.at(item["taf"], t_point, int(o.get("marge_min", 60)))
        obs_out.append(item)

    # ---------------- estimations thermiques (B4) et enveloppes (B5)
    est = []
    for e in brief.get("estimations_thermiques", []):
        res = VERT.estimate(e["altitude_ft"], profile=e.get("profil"), ref=e.get("reference"))
        est.append((e, res))
    env = []
    layers = brief.get("couches", {})
    for row in tl:
        c, el = row["code"], R.AIRFIELDS[row["code"]][2]
        if row["type"] in ("arrivée", "escale") and alt_before(c):
            env.append((c, SC.envelope(layers.get(c, []), el, alt_before(c), "descente")))
        if row["type"] in ("départ", "escale") and alt_after(c):
            env.append((c, SC.envelope(layers.get(c, []), el, alt_after(c), "montée")))

    # ---------------- sources, complétude, indice, verdict (B5)
    srcs = brief.get("sources", [])
    compl, crit_missing = SC.completeness(srcs)
    vol_day = takeoff.astimezone(tz).date()
    hz = (vol_day - ref.astimezone(tz).date()).days
    phases = []
    for p_ in brief.get("phases", []):
        st_, why_ = SC.phase_status(p_, montagne=vol.get("mode", "montagne") == "montagne")
        phases.append(dict(p_, statut_declare=p_.get("statut"), statut=st_, raison=why_))
    sc = SC.index(phases, brief.get("decisives_non_verifiees", 0), brief.get("signaux_voisins", 0),
                  max(hz, 0), crit_missing, brief.get("nogo", []))
    # verdict par secteur et indice de confiance (demande de JC, 8/12/2026)
    h_avant = max((takeoff - ref).total_seconds() / 3600, 0) if ref else None
    secs = SC.secteurs(phases, codes, max(hz, 0), h_avant, srcs, brief.get("confiance_ajustements", []),
                       brief.get("secteurs_resume"), montagne=vol.get("mode", "montagne") == "montagne")
    conf, conf_sec = SC.confiance_globale(sc["verdict"], secs)

    # ---------------- validité motivée (B5, audit 3.16)
    events = []
    for it in obs_out:
        tf = it["taf"]
        # seuls les TAF des points de la route comptent, et seulement le premier qui couvrira l'heure de passage
        if tf and tf.status != "failed" and tf.station in codes and it["t"]:
            nxt = SC.first_covering_taf(tf.issued, tf.valid_from, tf.valid_to, it["t"])
            events.append({"heure": nxt, "motif": f"nouveau TAF {tf.station} couvrant l'heure de passage",
                           "estime": True, "marge_min": 60, "origine": SC.CYCLE_TAF})
    for s_ in srcs:
        if s_.get("prochaine_maj_utc") and s_.get("decisive", s_.get("critique")):
            events.append({"heure": pt(s_["prochaine_maj_utc"]), "motif": f"mise à jour : {s_['nom']}"})
    for rr in repo_rows:
        if rr["prochaine_maj"] and rr["decisif"] is True and rr["statut"] != "absente":
            events.append({"heure": rr["prochaine_maj"], "motif": f"nouveau run : {rr['source']}"})
    if brief.get("revalidation_utc"):
        events.append({"heure": pt(brief["revalidation_utc"]), "motif": "revalidation choisie (heure de décision)"})
    if brief.get("sigmet_fin_utc"):
        events.append({"heure": pt(brief["sigmet_fin_utc"]), "motif": "fin de validité d'un SIGMET"})
    events.append({"heure": takeoff, "motif": "décollage"})
    until, motif, fut = SC.validity(ref, events)

    # ---------------- version
    ln = now.astimezone(tz)
    version = f"{ln:%Y%m%d-%H%M}"
    route_all = "-".join(codes)
    stem = f"Brief_{route_all}_vol-{vol_day:%Y-%m-%d}"
    os.makedirs(out_dir, exist_ok=True)
    history = []
    for f in sorted(glob.glob(os.path.join(out_dir, f"{stem}_v*.json"))):
        try:
            j = json.load(open(f))
            history.append(j)
        except Exception:  # noqa: BLE001
            pass
    rang = 1 + sum(1 for h_ in history if str(h_.get("version", "")).startswith(f"{ln:%Y%m%d}"))
    fname = os.path.join(out_dir, f"{stem}_v{version}.pdf")
    meta = {"version": version, "edite_court": f"{ln:%d/%m} {ampm(ln)} ({now:%H:%M}Z)",
            "validite_txt": dual(until, tz) if until else "à revalider avant décision", "validite_motif": motif,
            "titre_court": " · ".join(x for x in (vol.get("immat", ""), " → ".join(codes),
                                                  f"vol du {vol_day:%d/%m/%Y}") if x),
            "rang_txt": f"{rang}{'er' if rang == 1 else 'e'} brief édité le {ln:%d/%m} pour ce vol", "exemple": exemple}

    S = []
    S.append(P(f"Briefing météo et givrage – {' → '.join(codes)}", H1))
    S.append(P(f"Vol du {JOURS[vol_day.weekday()]} {vol_day.day} {MOIS[vol_day.month - 1]} {vol_day.year} · "
               f"{vol.get('aeronef', 'avion non certifié pour le givrage connu')}",
               SMALL))
    if brief.get("rejeu_de"):
        S.append(Spacer(1, 3))
        S.append(P(f"REJEU du brief n° {brief['rejeu_de']} {brief.get('rejeu_motif', 'avec les règles corrigées')}, sur les mêmes données "
                   f"(état au {dual(ref, tz)}). Ce n'est pas une actualisation météo.",
                   ParagraphStyle("R", parent=BODY, textColor=colors.HexColor("#b3261e"), fontName=BOLD)))
    S.append(Spacer(1, 5))
    newest = max([x for x in [pt(s_.get("emission_utc")) for s_ in srcs] + [rr["run"] for rr in repo_rows] if x],
                 default=None)
    ident = [["Brief n°", f"{version} ({meta['rang_txt']})"],
             ["Demande de JC", dual(asked, tz) if asked else "non précisée"],
             ["Édité le", f"{ln:%d/%m/%Y} {ampm(ln)} / {now:%H:%M}Z · {{DUREE}}"],
             ["Données à l'état du", dual(ref, tz)],
             ["Valable jusqu'à", f"{meta['validite_txt']} – motif : {motif}"],
             ["Donnée la plus récente", dual(newest, tz) if newest else "n/d"],
             ["Hypothèses de calcul", f"GS {gs:.0f} kt (planification, pas une performance certifiée) ; "
                                      "montée et descente non modélisées dans le temps"],
             ["Dépôt GitHub (AROME, ICON-CH1…)", "utilisé" if repo_ok else brief.get("depot_etat", "pas encore en service")]]
    S.append(table(ident, [4.2 * cm, 13.3 * cm], header=False))
    S.append(Spacer(1, 6))
    vcol = colors.HexColor(VERDICT.get(sc["verdict"], "#5b6675"))
    vt = Table([[Paragraph(f"Verdict météo : {html.escape(sc['verdict'])}",
                           ParagraphStyle("V", parent=BODY, fontName=BOLD, fontSize=12, textColor=colors.white,
                                          leading=15)),
                 P(brief.get("verdict_texte", ""), ParagraphStyle("VT", parent=BODY, textColor=colors.white))]],
               colWidths=[4.8 * cm, 12.7 * cm])
    vt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), vcol), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), 6),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    S.append(vt)
    if conf is not None:
        lim_ = [f"{m} ({v:+d})" for m, v in conf_sec["facteurs"][1:] if v]
        ct = Table([[Paragraph(f"Indice de confiance<br/><font size=16>{conf} %</font>", ParagraphStyle(
                         "IC", parent=BODY, fontName=BOLD, fontSize=11, leading=17, textColor=vcol)),
                     P(f"Confiance {SC.niveau_confiance(conf)} dans ce verdict. "
                       + (f"Elle repose sur le secteur « {conf_sec['secteur']} » "
                          + ("(raison no-go la plus solide)" if sc["verdict"] == "NO-GO" else "(maillon le plus faible)")
                          + ". " if len(secs) > 1 else "")
                       + ("Ce qui la limite : " + " ; ".join(lim_) + "." if lim_ else ""), CELL)]],
                   colWidths=[4.8 * cm, 12.7 * cm])
        ct.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, vcol), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                ("LEFTPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), 4),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        S.append(ct)
        S.append(Spacer(1, 5))
        S.append(P("Verdict par secteur : où est le problème", H3))
        rows_ = [["Secteur", "Verdict", "Confiance", "Ce qui décide"]]
        for x in secs:
            rows_.append([x["secteur"], x["verdict"], f"{x['confiance']} %", x["resume"]])
        st_ = table(rows_, [3.6 * cm, 2.9 * cm, 1.9 * cm, 9.1 * cm])
        for i, x in enumerate(secs, start=1):
            col_ = colors.HexColor(VERDICT_SECTEUR.get(x["verdict"], "#5b6675"))
            st_.setStyle(TableStyle([("BACKGROUND", (1, i), (1, i), col_)]))
            st_._cellvalues[i][1] = Paragraph(html.escape(x["verdict"]), ParagraphStyle(
                f"VS{i}", parent=CELLB, textColor=colors.white))
        S.append(st_)
        S.append(P("Indice de confiance : barème heuristique publié (page des limites), pas une probabilité "
                   "calibrée. Il dit à quel point le verdict est sûr (observations directes, accord des modèles, "
                   "marge au seuil, échéance, sources manquantes ou récupérées par d'autres que Claude) ; le verdict "
                   "lui-même vient des règles publiées, sans note chiffrée.", SMALL))
        S.append(Spacer(1, 3))
    if brief.get("prochaine_verification"):
        S.append(P(f"Prochaine vérification : {brief['prochaine_verification']}", BODY))
    S.append(Spacer(1, 4))
    # 10/12/2026 (revue) : plus d'indice /100 ; en page 1, ce qui manque ou ne colle pas, et la revalidation
    manquent = [s_["nom"] + f" ({s_.get('statut')})" for s_ in srcs
                if s_.get("critique") and s_.get("statut") not in ("complet",)]
    S.append(table([["Base du verdict", "Complétude des sources", "Sources critiques absentes ou hors période"],
                    [SC.base_verdict(sc, phases), f"{compl} %", " ; ".join(manquent) or "aucune"]],
                   [5.6 * cm, 3.0 * cm, 8.9 * cm]))
    S.append(P(sc["note"] + " Complétude = part pondérée des sources complètes (partielles à 50 %).", SMALL))
    if brief.get("incoherences"):
        S.append(P("Incohérences entre sources : " + " ; ".join(brief["incoherences"]), BODY))
    if brief.get("revalidation"):
        S.append(P("Revalidation avant décision", H3))
        for x in brief["revalidation"]:
            S.append(P("☐ " + x, BODY))

    # ---------------------------------------------------------------- résumé du vol (temps corrigé du vent)
    resume = None
    tas = float(brief.get("vol", {}).get("tas_kt") or gs)
    alt_cr = max((t.get("altitude_ft") or 0) for t in r.get("troncons", [{}])) or None
    if repo_ok and alt_cr and not r.get("escales"):
        try:
            import vol as VOL
            mbl = {int(k): v for k, v in (brief.get("modeles_vent") or {}).items()}
            resume = VOL.temps_de_vol(repo, [(p.code, p.lat, p.lon) for p in pts], takeoff, tas, alt_cr, mbl,
                                      str(tz))
        except Exception as e:  # noqa: BLE001 – le résumé ne doit jamais empêcher le brief
            resume = None
            print("résumé du vol indisponible :", e, file=sys.stderr)
    resume = resume or brief.get("resume_vol")
    if resume:
        S.append(P("Résumé du vol", H2))
        mp = brief.get("meteo_passage", {})
        rv = [["Point", "Sans vent (130 kt)", "Corrigé du vent", "Écart", "Vent et vitesse sol", "Météo au passage"]]
        for row in resume:
            ec = row.get("ecart_min", 0)
            rv.append([row["point"], row["sans_vent"], row["corrige"],
                       "—" if row["detail"] == "décollage" else f"{ec:+d} min", row["detail"],
                       mp.get(row["point"], "")])
        S.append(table(rv, [1.3 * cm, 2.5 * cm, 2.5 * cm, 1.2 * cm, 4.9 * cm, 5.1 * cm]))
        S.append(P(f"Vitesse propre {tas:.0f} kt supposée constante ; vent du modèle à {alt_cr} ft le long de la route, "
                   "à l'heure de passage (pas d'observation) ; montée et descente non modélisées faute de manuel de vol "
                   "et de masse : compter quelques minutes de plus à la montée vers 10 000 ft.", SMALL))

    S.append(P("Route continue et heures de passage", H2))
    rt = [["Point", "Type", "Distance cumulée", "Arrivée", "Départ", "Altitude ensuite"]]
    for row in tl:
        rt.append([row["code"], row["type"] + (f" ({row['escale_min']} min)" if row.get("escale_min") else ""),
                   f"{row['cum_nm']:.0f} NM", dual(row["eta_utc"], tz, False) if row["eta_utc"] else "—",
                   dual(row["etd_utc"], tz, False) if row["etd_utc"] else "—",
                   f"{alt_after(row['code']):.0f} ft" if alt_after(row["code"]) else "—"])
    S.append(table(rt, [2.0 * cm, 3.6 * cm, 2.6 * cm, 3.1 * cm, 3.1 * cm, 3.1 * cm]))
    S.append(P("Un point cité dans la route est un point de passage ; une escale n'apparaît que si elle a été "
               "demandée, avec sa durée." + (f" Heure saisie : off-block {dual(t_in, tz, False)}, + {taxi} min de "
                                              "roulage." if r.get("type_heure") == "off-block" else ""), SMALL))
    if brief.get("hypotheses"):
        S.append(P("Hypothèses à confirmer", H3))
        for h_ in brief["hypotheses"]:
            S.append(P(f"• {h_}"))

    # ---------------- 2. conditions par point
    S.append(PageBreak())
    S.append(P("Conditions attendues par point (TAF à l'heure de passage, METAR et leur âge)", H2))
    for it in obs_out:
        o = it["o"]
        role = o.get("role", "")
        if o.get("proxy_de"):
            role = f"PROXY régional de {o['proxy_de']} (ne remplace pas sa propre observation)"
        S.append(P(f"{o['station']} – {role} – pour {it['pour']} à {dual(it['t'], tz) if it['t'] else 'n/d'}", H3))
        rows = [["Élément", "Situation"]]
        if it["taf"]:
            tf, at = it["taf"], it["at"]
            rows.append(["TAF", f"émis {dual(tf.issued, tz)}, valide {dual(tf.valid_from, tz)} → "
                                f"{dual(tf.valid_to, tz)} ; texte {FR_STATUS.get(tf.status, tf.status)}"
                                + ("" if not at else ("" if at["couvre"] else " ; NE COUVRE PAS l'heure de passage"))])
            if at and at["couvre"]:
                b = at["base"]
                rows.append(["Base à l'heure de passage", f"plafond {ceil_txt(b)}, visibilité "
                                                          f"{b.get('vis_m', 'n/d')} m {' '.join(b.get('wx', []))}"])
                for g in at["groupes"]:
                    rows.append([f"{g['type']}{' ' + str(g['prob']) + ' %' if g['prob'] else ''} "
                                 f"{g['debut']:%d/%H}-{g['fin']:%d/%H}Z", f"{g['etat']} : {g['texte']}"])
                ae_ = at["a_eta"]
                rows.append(["Annoncé à l'heure prévue (exacte)",
                             f"plafond {ceil_txt(ae_)}, visibilité {ae_.get('vis_m', 'n/d')} m "
                             f"{' '.join(ae_.get('wx', []))}"])
                rt_ = at["retenu"]
                fen = at.get("fenetre_seule", [])
                rows.append(["Lecture prudente (règle 9, fenêtre ±60 min)",
                             f"plafond {ceil_txt(rt_)}, visibilité {rt_.get('vis_m', 'n/d')} m "
                             f"{' '.join(rt_.get('wx', []))}"
                             + (" – ajoute des groupes PAS actifs à l'heure prévue : "
                                + " ; ".join(f"{g['texte']} (recouvrement {g['recouvrement_min']} min)" for g in fen)
                                + ". Ce n'est pas la condition annoncée pour l'heure de passage."
                                if fen else " – identique à l'heure prévue")])
            for n in (at or {}).get("notes", []) + tf.notes:
                rows.append(["Note", n])
        elif o.get("taf_statut") in ("absent", "failed"):
            rows.append(["TAF", "absent" if o.get("taf_statut") == "absent" else "échec de récupération"])
        good = [m for m in it["metars"] if "obs" in m]
        if good:
            last = max(good, key=lambda m: m["obs"])
            u = last["usage"] or {}
            c = last["cond"]
            rows.append(["Dernier METAR", f"{dual(last['obs'], tz)} : plafond {ceil_txt(c)}, "
                                         f"{c.get('t', '?')}/{c.get('td', '?')} °C {' '.join(c.get('wx', []))}"])
            rows.append(["Âge", f"{age(last['obs'], ref)} à l'édition ; {age(last['obs'], it['t'])} à l'heure de "
                                f"passage → {u.get('usage', 'n/d')}"])
        if it["gaps"]:
            rows.append(["Intervalles sans observation récupérée",
                         " ; ".join(f"{a:%H:%M}-{b:%H:%M}Z" for a, b in it["gaps"])])
        S.append(table(rows, [4.6 * cm, 12.9 * cm]))
    if est:
        S.append(P("Températures en altitude : estimations étiquetées", H3))
        et = [["Point", "Altitude", "Valeur", "Plage (voir type)", "Niveau", "Méthode"]]
        for e, res in est:
            et.append([e.get("point", ""), f"{e['altitude_ft']} ft",
                       "—" if res["valeur"] is None else f"{res['valeur']:+.1f} °C",
                       "—" if res["bas"] is None else f"{res['bas']:+.1f} à {res['haut']:+.1f} °C – "
                                                      f"{res.get('plage', '')}",
                       f"{res['niveau']} – {res['label']}", res["methode"] + ". " + " ; ".join(res["avertissements"])])
        S.append(table(et, [2.0 * cm, 1.5 * cm, 1.4 * cm, 3.4 * cm, 2.6 * cm, 6.6 * cm]))
        S.append(P("Niveau A : profil mesuré ou modèle ; B : référence à une altitude atmosphérique connue + gradient "
                   "standard 2 °C/1 000 ft, avec des scénarios de sensibilité Γ = 0 à 3 °C/1 000 ft (pas un intervalle "
                   "de confiance ; une inversion peut donner plus chaud) ; C : référence de surface, très incertaine. "
                   "L'altitude d'un point met.no est celle du terrain : ce n'est jamais un niveau atmosphérique. Une "
                   "température estimée ne dit rien de l'humidité ni du givrage.", SMALL))
    if env:
        S.append(P("Enveloppes verticales de montée et de descente", H3))
        ev = [["Lieu", "Phase", "Tranche", "Couche", "Température", "Givrage", "Source"]]
        for c, e in env:
            if not e["couches"]:
                ev.append([c, e["phase"], f"{e['de_ft']:.0f} → {e['a_ft']:.0f} ft", "aucune couche connue", "", "inconnu",
                           ""])
            for l in e["couches"]:
                ev.append([c, e["phase"], l["tranche_txt"], l.get("nom", ""),
                           l.get("temperature", ""), l.get("givrage", ""), l.get("source", "")])
        S.append(table(ev, [1.4 * cm, 1.6 * cm, 2.3 * cm, 4.0 * cm, 2.6 * cm, 2.6 * cm, 3.0 * cm], status_cols=(5,)))
        S.append(P(env[0][1]["note"], SMALL))

    # ---------------- 3. matrice des sources et validité
    S.append(PageBreak())
    S.append(P("Matrice des sources", H2))
    mt = [["Source", "Catégorie", "Statut", "Critique", "Émission / run", "Consulté (âge à l'édition)",
           "Âge à l'édition",
           "Âge au décollage", "Prochaine mise à jour"]]
    for s_ in srcs:
        em = pt(s_.get("emission_utc"))
        mt.append([s_["nom"] + (f" (proxy de {s_['proxy_de']})" if s_.get("proxy_de") else "")
                   + (f" – {s_['note']}" if s_.get("note") else ""), s_.get("categorie", ""), s_["statut"],
                   "oui" if s_.get("critique") else "", dual(em, tz) if em else "n/d",
                   (f"{dual(pt(s_['recupere_utc']), tz)} (il y a {SC.age_txt(pt(s_['recupere_utc']), ref)})"
                    if s_.get("recupere_utc") else "n/d"),
                   age(em, ref) if em else "n/d", age(em, takeoff) if em else "n/d",
                   dual(pt(s_.get("prochaine_maj_utc")), tz) if s_.get("prochaine_maj_utc") else "n/d"])
    for rr in repo_rows:
        mt.append([rr["source"], "modèle (dépôt)", "complet" if rr["statut"] == "à jour" else rr["statut"],
                   "oui" if rr["decisif"] is True else "", dual(rr["run"], tz) if rr["run"] else "n/d",
                   dual(rr["recupere"], tz) if rr["recupere"] else "n/d", src.fmt_age(rr["age_run"]),
                   age(rr["run"], takeoff) if rr["run"] else "n/d",
                   dual(rr["prochaine_maj"], tz) if rr["prochaine_maj"] else "n/d"])
    S.append(table(mt, [3.9 * cm, 1.9 * cm, 1.6 * cm, 1.1 * cm, 1.9 * cm, 1.9 * cm, 1.4 * cm, 1.5 * cm, 2.3 * cm],
                   status_cols=(2,)))
    S.append(P("Catégories : observation, prévision aéronautique, prévision texte, prévision ponctuelle de surface, "
               "modèle numérique, produit spécialisé de givrage. Une source de surface ne donne pas de température "
               "en altitude ; un bulletin texte n'est pas un profil ICON.", SMALL))
    S.append(P("Calcul de la complétude des sources", H3))
    rows_c, val_c, tot_c = SC.completeness_detail(srcs)
    ct = [["Source", "Statut", "Poids", "Valeur du statut", "Contribution"]]
    for r in rows_c:
        ct.append([r["nom"], r["statut"], f"{r['poids']:g}", f"{r['valeur']:g}", f"{r['contribution']:g}"])
    ct.append(["Total", "", f"{tot_c:g}", "", f"{val_c:g} / {tot_c:g} = {compl} %"])
    S.append(table(ct, [6.6 * cm, 3.4 * cm, 1.6 * cm, 2.4 * cm, 3.5 * cm], status_cols=(1,)))
    S.append(P("Valeurs des statuts : " + " ; ".join(f"{k} {v:g}" for k, v in SC.STATUTS.items()
                                                       if k != "trop ancien")
               + ". Poids : choisis par source dans le brief (3 = décisive, 1 = d'appoint).", SMALL))
    S.append(P("Validité du brief : échéances connues", H3))
    vt_ = [["Échéance", "Motif"]] + [[("≈ " if e.get("estime") else "") + dual(e["heure"], tz)
                                       + (f" ± {e['marge_min']} min" if e.get("estime") else ""),
                                       e["motif"] + (f" ({e['origine']})" if e.get("estime") else "")]
                                      for e in fut[:8]]
    S.append(table(vt_, [4.2 * cm, 13.3 * cm]))
    S.append(P("Le brief expire à la première échéance. Fraîcheur du téléchargement, validité de la prévision et "
               "rétention chez le fournisseur sont trois choses distinctes, détaillées dans la matrice.", SMALL))

    # ---------------- 4. bruts, SIGMET, PIREP
    S.append(CondPageBreak(10 * cm))
    S.append(P("METAR et TAF bruts (tels que récupérés)", H2))
    S.append(P("Âges recalculés à partir de l'heure écrite dans chaque message (pas de l'heure de la page) ; "
               "un voisin ou un proxy n'est jamais la prévision du terrain lui-même.", SMALL))
    for it in obs_out:
        o = it["o"]
        nat_ = f"proxy de {o['proxy_de']}" if o.get("proxy_de") else (o.get("role") or "terrain de la route")
        S.append(P(f"{o['station']} – {nat_} – récupéré "
                   f"{dual(pt(o.get('recupere_utc')), tz) if o.get('recupere_utc') else 'n/d'}"
                   f" – METAR {o.get('metar_statut', 'complet')}, TAF "
                   f"{FR_STATUS.get(o.get('taf_statut', 'complete'), o.get('taf_statut')) if o.get('taf') else 'absent'}"
                   f" – méthode : {o.get('methode', 'n/d')}", H3))
        for m in it["metars"]:
            S.append(P(m["raw"], MONOS))
            if "obs" in m:
                u_ = m.get("usage") or {}
                S.append(P(f"observé {m['obs']:%d/%m %H:%M}Z – âge {SC.age_txt(m['obs'], ref)} à l'édition"
                           + (f", {SC.age_txt(m['obs'], it['t'])} à l'heure de passage – {u_.get('usage')}"
                              if it["t"] else "")
                           + (" – PÉRIMÉ (plus de 3 h à l'édition)"
                              if (ref - m["obs"]).total_seconds() > 3 * 3600 else ""), SMALL))
        if o.get("taf"):
            S.append(P(o["taf"], MONOS))
            tf_ = it["taf"]
            if tf_ and tf_.status != "failed":
                couvre_ = it["t"] is not None and tf_.valid_from <= it["t"] <= tf_.valid_to
                S.append(P(f"émis {tf_.issued:%d/%m %H:%M}Z (il y a {SC.age_txt(tf_.issued, ref)}), valable jusqu'au "
                           f"{tf_.valid_to:%d/%m %H:%M}Z – "
                           + ("couvre l'heure de passage" if couvre_ else
                              "NE COUVRE PAS l'heure de passage : périmé pour ce vol"), SMALL))
    sg = brief.get("sigmet", {})
    S.append(P("SIGMET / AIRMET", H3))
    sg_t = pt(sg.get("recupere_utc"))
    S.append(P(f"{sg.get('statut', 'non consulté')} – {sg.get('texte', '')} – consulté "
               f"{dual(sg_t, tz) if sg_t else 'n/d'}"
               + (f" (consulté il y a {SC.age_txt(sg_t, ref)} à l'édition)" if sg_t else "")
               + ". Ce constat ne vaut qu'à l'instant de la consultation : reconsulter avant le vol. Absence de "
                 "SIGMET ≠ absence de givrage.", BODY))
    pr = brief.get("pirep", {})
    S.append(P("PIREP / AIREP", H3))
    S.append(P(f"{pr.get('statut', 'non consulté')} – source : {pr.get('source', 'aucune')} – zone : "
               f"{pr.get('zone', 'n/d')} – période : {pr.get('periode', 'n/d')} – rapports retournés : "
               f"{pr.get('nb', 'n/d')} – couverture : {pr.get('couverture', 'n/d')}. Aucun rapport retourné ne prouve "
               "pas l'absence de givrage et n'améliore pas l'indice.", BODY))

    # ---------------- 5. produits spécialisés
    S.append(P("Produits spécialisés de givrage et GRAMET", H2))
    pd_ = [["Produit", "Statut", "Format / heure / cycle", "Note"]]
    for p_ in brief.get("produits", []):
        pd_.append([p_["produit"], p_["statut"], " / ".join(x for x in (p_.get("format"), p_.get("heure"),
                                                                       p_.get("cycle")) if x) or "—",
                    p_.get("note", "")])
    S.append(table(pd_, [4.0 * cm, 2.6 * cm, 3.6 * cm, 7.3 * cm], status_cols=(1,)))
    S.append(P("Aucun GRAMET, Skew-T ou carte n'est décrit s'il n'a pas été reçu et ouvert.", SMALL))
    cartes = [c for c in brief.get("cartes", []) if os.path.exists(c.get("fichier", ""))]
    if cartes:  # cartes du bot autorouter via Telegram (TEMSI, SIGWX, GRAMET…), 9/12/2026
        from reportlab.lib.utils import ImageReader
        S.append(P("Cartes reçues et lues (autorouter, Telegram)", H3))
        for c in cartes:
            try:
                w_, h_ = ImageReader(c["fichier"]).getSize()
            except Exception:  # noqa: BLE001
                continue
            larg = 17.5 * cm
            haut = min(larg * h_ / w_, 21 * cm)
            larg = haut * w_ / h_
            S.append(CondPageBreak(haut + 1.6 * cm))
            S.append(Image(c["fichier"], width=larg, height=haut))
            S.append(P(c.get("legende", ""), SMALL))
    lc = brief.get("lecture_cartes") or []
    if lc:  # inventaire de lecture tuile par tuile (tools/lecture_cartes.py), 10/12/2026
        S.append(CondPageBreak(5 * cm))
        S.append(P("Lecture détaillée des cartes (tuiles zoomées, tout élément vu, même hors route)", H3))
        rows = [["Carte et validité", "Élément (tel qu'écrit)", "Signification", "Niveaux", "Position / route"]]
        for e in lc:
            rows.append([e.get("carte", ""), e.get("element", ""), e.get("signification", ""),
                         e.get("niveaux", ""), e.get("position", "")])
        S.append(table(rows, [3.2 * cm, 3.0 * cm, 4.6 * cm, 2.6 * cm, 4.1 * cm]))
        S.append(P("Lecture faite sur des tuiles zoomées (×1,6 à ×3), dont une centrée sur chaque terrain ; route et "
                   "couloir tracés sur les cartes calées (TEMSI France ±5 km, EUROC ±15 km, SIGWX ±10 km, calage "
                   "contrôlé sur les repères de la carte) ; croisière, altitude des terrains et 0 °C mesuré sur le "
                   "GRAMET. Limite de zone à moins de 25 km d'un terrain : lecture la plus prudente. Symbole "
                   "illisible : noté « illisible », jamais interprété.", SMALL))

    # ---------------- 6. météo détaillée
    S.append(CondPageBreak(8 * cm))
    S.append(P("Météo par phase (sans élément opérationnel)", H2))
    ph = [["Phase", "Observé", "Prévu", "Preuves (niveau, couverture)", "Statut"]]
    for p_ in phases:
        pv = " ; ".join(f"{x['source']} ({x.get('niveau', 'surface')}, {x.get('couverture', 'direct')})"
                        for x in p_.get("preuves", [])) or "—"
        stt = p_["statut"] + (f" – déclassé : {p_['raison']}" if p_.get("raison") else "")
        ph.append([p_["phase"], p_.get("observe", ""), p_.get("prevu", ""), pv, stt])
    S.append(table(ph, [2.8 * cm, 3.6 * cm, 4.4 * cm, 3.4 * cm, 3.3 * cm], status_cols=(4,)))
    S.append(P("Statuts de phase : no-go, limite, risque possible (inféré), non évalué (couverture insuffisante), "
               "aucun signal défavorable (sources consultées). Le dernier n'exclut aucun risque ; il exige une preuve "
               "directe, et de niveau atmosphérique pour une phase en altitude. « ok » n'est plus utilisé.", SMALL))
    for k, title in (("givrage_altitude", "A. Givrage en altitude"), ("basses_couches", "B. Brouillard givrant et "
                                                                                          "basses couches")):
        if brief.get(k):
            S.append(P(title, H3))
            S.append(P(brief[k]))
    if brief.get("webcams"):
        S.append(P("Webcams (observations visuelles)", H3))
        if h_avant is not None and h_avant > SC.OBS_VALABLE_H:  # 9/12/2026 : la veille, contexte seulement
            S.append(P(f"Décollage dans {h_avant:.0f} h : ces images montrent la situation au moment du brief, "
                       "pas celle de l'heure du vol. Elles servent à contrôler les modèles (le modèle décrit-il "
                       "bien la situation actuelle ?), à situer la mer de nuages et l'enneigement, et n'entrent ni "
                       "dans le verdict ni dans l'indice de confiance. À revoir le jour J, à l'heure de décision.",
                       SMALL))
        wt = [["Webcam", "Altitude", "Capture lue", "Âge", "Statut", "Ce qu'on voit"]]
        for w in brief["webcams"]:
            wt.append([w.get("webcam", ""), w.get("altitude", ""), w.get("capture", ""), w.get("age", ""),
                       w.get("statut", ""), w.get("lecture", "")])
        S.append(table(wt, [3.3 * cm, 1.8 * cm, 2.6 * cm, 1.4 * cm, 1.8 * cm, 6.6 * cm], status_cols=(4,)))
    imgs = [w for w in brief.get("webcam_images", []) if os.path.exists(w.get("fichier", ""))]
    if imgs:  # vignettes des captures lues (demande de JC, 8/12/2026)
        S.append(P("Captures webcam lues pour ce brief", H3))
        cells, row = [], []
        for w in imgs:
            try:
                im = Image(w["fichier"], width=8.3 * cm, height=8.3 * cm * 224 / 400)
            except Exception:  # noqa: BLE001
                continue
            row.append([im, P(w.get("legende", ""), SMALL)])
            if len(row) == 2:
                cells.append(row)
                row = []
        if row:
            cells.append(row + [""])
        if cells:
            g = Table(cells, colWidths=[8.75 * cm, 8.75 * cm])
            g.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
            S.append(g)
    limits = []
    if repo_ok:
        for t_ in tron:
            i0, i1 = codes.index(t_["de"]), codes.index(t_["a"])
            wps = [R.AIRFIELDS[c] for c in codes[i0:i1 + 1]]
            start = tl[i0]["etd_utc"] or tl[i0]["eta_utc"]
            in_alps = all(ALPES[0][0] <= w[0] <= ALPES[0][1] and ALPES[1][0] <= w[1] <= ALPES[1][1] for w in wps)
            plan = {"wps": wps, "route": codes[i0:i1 + 1], "depart": start, "gs": gs,
                    "modele": t_.get("modele_coupe") or ("icon_ch1" if in_alps else "arome")}
            m, d, s, tried = best_section(repo, plan)
            S.append(P(f"Coupe {' → '.join(plan['route'])}", H3))
            if m is None:
                S.append(P("Aucun modèle ne couvre ce tronçon : données insuffisantes (ce n'est pas « pas de givrage »).",
                           BODY))
                limits += tried
                continue
            png = os.path.join(out_dir, f".coupe_{version}_{i0}.png")
            coupe.plot(s, wps, plan["route"], coupe.MODEL_LABEL.get(m, m), str(d["run"])[:16], png,
                       t_.get("altitude_ft"))
            S.append(Image(png, width=17.5 * cm, height=17.5 * cm * 5.5 / 12))
            alt_t = t_.get("altitude_ft")
            if alt_t:
                dist = sum(R.gc_nm(a, b) for a, b in zip(pts[i0:i1], pts[i0 + 1:i1 + 1]))
                seg = [["Point", "NM", "Heure", "T °C", "HR %", "Eau liq. g/kg", "Vent", "Propice (inféré)",
                        "Échéances modèle"]]
                for rw in coupe.segments(s, wps, plan["route"], alt_t, step_nm=max(5, round(dist / 12 / 5) * 5),
                                         tz=str(tz)):
                    seg.append([rw["point"], str(rw["nm"]), f"{rw['eta_loc']} ({rw['eta_utc']})",
                                "n/d" if rw["t"] is None else f"{rw['t']:+.1f}",
                                "n/d" if rw["rh"] is None else str(rw["rh"]),
                                "—" if rw["clw"] is None else f"{rw['clw']:.2f}", rw["vent"], rw["propice"],
                                rw["echeances"]])
                S.append(P(f"Segment par segment à {alt_t:.0f} ft ({coupe.MODEL_LABEL.get(m, m)})", H3))
                S.append(table(seg, [2.5 * cm, 0.9 * cm, 2.3 * cm, 1.1 * cm, 1.0 * cm, 1.4 * cm, 2.0 * cm, 2.2 * cm,
                                     4.1 * cm], status_cols=(7,)))
            cr = [["Modèle", "Run", "Iso 0 °C dép./mi/arr. (ft)", "Propice maxi", "À la croisière",
                   "Couches HR ≥ 90 % entre 0 et −20 °C"]]
            for rw in coupe.compare_rows(repo, wps, plan["route"], start.replace(tzinfo=None), gs, alt_t):
                if rw["statut"] != "ok":
                    cr.append([rw["modele"], "—", "absent du dépôt" if "Errno 2" in rw["statut"] else rw["statut"],
                               "", "", ""])
                else:
                    cr.append([rw["modele"], str(rw["run"])[:16], rw["iso0"], rw["propice_max"],
                               rw.get("propice_croisiere", "—"), rw["couches"]])
            S.append(P("Comparaison des modèles", H3))
            S.append(table(cr, [1.9 * cm, 2.6 * cm, 3.8 * cm, 2.6 * cm, 2.6 * cm, 4.0 * cm], status_cols=(4,)))
            S.append(P(coupe.ICE_NOTE, SMALL))
    else:
        limits.append("Pas de coupe AROME / ICON-CH1 : " + brief.get("depot_etat", "dépôt GitHub pas encore en service"))

    # ---------------- 7. contexte opérationnel (séparé)
    op = brief.get("operationnel")
    if op:
        S.append(CondPageBreak(6 * cm))
        S.append(P("Contexte opérationnel (hors météo, n'entre pas dans l'indice)", H2))
        for x in op:
            S.append(P(f"• {x}"))

    # ---------------- 8. limites, historique
    S.append(CondPageBreak(8 * cm))
    S.append(P("Limites, hypothèses et données manquantes", H2))
    auto = [f"{s_['nom']} : {s_['statut']}" for s_ in srcs if s_["statut"] not in ("complet",)]
    for it_ in list(brief.get("limites", [])) + limits + auto + [
            "Heures de passage interpolées, pas de précision à la minute ; montée et descente analysées en "
            "enveloppe, sans durée.",
            "Données absentes = inconnu, jamais « pas de givrage ». Absence de SIGMET, de PIREP ou de précipitation "
            "et température positive au sol ne prouvent rien."]:
        S.append(P(f"• {it_}"))
    if secs:
        S.append(P("Détail de l'indice de confiance par secteur", H3))
        dc = [["Secteur", "Confiance", "Facteurs (départ 100, plafonné entre 5 et 95)"]]
        for x in secs:
            dc.append([x["secteur"], f"{x['confiance']} %",
                       " ; ".join(f"{m} {v:+d}" for m, v in x["facteurs"][1:]) or "aucune retenue"])
        S.append(table(dc, [3.6 * cm, 1.8 * cm, 12.1 * cm]))
        S.append(P("Barème : sans observation directe −15 (produits officiels seuls −5) ; modèles en désaccord "
                   "jusqu'à −30 ; près du seuil −15, marge moyenne −7 ; observations et modèles contradictoires −15 ; "
                   "phase non évaluée −15 ; vol dans 3-12 h −5, 12-24 h −10, 24-48 h −20, au-delà −30 ; sources "
                   "critiques non consultées −5 chacune (max −15) ; sources indirectes ou non récupérées par Claude "
                   "−2 chacune (max −10). Pour un NO-GO, les deux dernières pèsent moitié moins : une donnée manquante "
                   "ne rend jamais le vol plus faisable. Verdict global NO-GO : confiance du no-go le plus solide ; "
                   "sinon celle du secteur le plus faible.", SMALL))
    S.append(P("Historique des versions pour ce vol", H3))
    hv = [["Version", "Édité", "Verdict", "Confiance", "Complétude", "Valable jusqu'à"]]
    for h_ in history:
        hv.append([h_.get("version", ""), h_.get("edite_utc", ""), h_.get("verdict", "—"),
                   f"{h_['confiance']} %" if h_.get("confiance") is not None else "—",
                   str(h_.get("completude", "—")), h_.get("valable_jusqu_utc", "—")])
    hv.append([version + " (ce brief)", now.strftime("%Y-%m-%dT%H:%MZ"), sc["verdict"],
               f"{conf} %" if conf is not None else "—", str(compl),
               until.strftime("%Y-%m-%dT%H:%MZ") if until else "—"])
    S.append(table(hv, [3.4 * cm, 3.0 * cm, 3.6 * cm, 2.0 * cm, 2.2 * cm, 3.3 * cm]))
    S.append(P("Sources", H3))
    for s_ in brief.get("liens", []):
        S.append(P(f"• {s_.get('titre', '')} – {s_.get('url', '')}"))
    S.append(Spacer(1, 6))
    S.append(P("Outil de préparation et de comparaison des sources : ni autorisation de vol, ni garantie d'absence "
               "de givrage. Consulter les produits officiels et appliquer les limitations du Saratoga ; la décision "
               "appartient au pilote, avec l'instructeur.", SMALL))

    # durée de traitement réelle, puis rendu
    duree = f"temps de calcul du PDF : {max(time.time() - t_proc, 0.1):.1f} s"
    if asked:
        duree += f" · délai depuis la demande : {age(asked, now)}"
    ident[2][1] = ident[2][1].replace("{DUREE}", duree)
    S[S.index(next(x for x in S if isinstance(x, Table)))] = table(ident, [4.2 * cm, 13.3 * cm], header=False)
    doc = SimpleDocTemplate(fname, pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm, topMargin=1.7 * cm,
                            bottomMargin=1.8 * cm, title=f"Brief {route_all} {vol_day:%d/%m/%Y} n° {version}",
                            author=" – ".join(x for x in ("Claude pour JC", vol.get("immat", "")) if x), subject=f"Brief n° {version}, valable jusqu'à "
                                                                      f"{meta['validite_txt']}")
    fr_ = Frame(meta)
    doc.build(S, onFirstPage=fr_, onLaterPages=fr_)
    for f in glob.glob(os.path.join(out_dir, f".coupe_{version}_*.png")):
        os.remove(f)
    side = {"version": version, "rang_du_jour": rang, "fichier": os.path.basename(fname),
            "demande_utc": asked.strftime("%Y-%m-%dT%H:%MZ") if asked else None,
            "edite_utc": now.strftime("%Y-%m-%dT%H:%MZ"), "reference_utc": ref.strftime("%Y-%m-%dT%H:%MZ"),
            "verdict": sc["verdict"], "confiance": conf, "indice": sc["affichage"], "completude": compl,
            "secteurs": [{k: x[k] for k in ("secteur", "verdict", "confiance")} for x in secs],
            "critiques_manquantes": crit_missing,
            "valable_jusqu_utc": until.strftime("%Y-%m-%dT%H:%MZ") if until else None, "motif_expiration": motif,
            "rejeu_de": brief.get("rejeu_de")}
    with open(fname.replace(".pdf", ".json"), "w") as f:
        json.dump(side, f, indent=1, ensure_ascii=False)
    return fname, side


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="")
    ap.add_argument("--brief", required=True)
    ap.add_argument("--out", default="briefs")
    ap.add_argument("--now", help="heure d'édition forcée (tests), ISO UTC")
    ap.add_argument("--exemple", action="store_true")
    a = ap.parse_args()
    now = dt.datetime.fromisoformat(a.now.replace("Z", "+00:00")) if a.now else None
    fname, side = build(a.repo, json.load(open(a.brief)), a.out, now, a.exemple)
    print(json.dumps(side, indent=1, ensure_ascii=False))
    print(f"PDF : {fname}")


if __name__ == "__main__":
    main()
