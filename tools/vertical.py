"""
Politique d'estimation de la température en altitude (backlog B4, audit 3.3, 3.4, 3.5).

Niveau A : profil mesuré ou modèle (radiosondage, GRIB multi-niveaux) qui encadre l'altitude
           visée -> valeur principale, interpolée ; inversions et isothermies détectées.
Niveau B : référence EN ALTITUDE connue (altitude et température), par exemple « +3 °C à 2 000 m »
           du bulletin MétéoSuisse -> gradient standard 2 °C / 1 000 ft (6,5 °C/km), étiqueté
           « estimation ISA simplifiée », avec des SCÉNARIOS DE SENSIBILITÉ : gradient 0 (isotherme)
           et 3 °C / 1 000 ft (adiabatique sèche). Ce n'est pas un intervalle de confiance (audit 2, 2.4) :
           une inversion peut donner plus chaud que le scénario isotherme.
Niveau C : seulement une température de SURFACE -> scénarios seuls, sans valeur centrale au-delà
           de 3 000 ft d'écart (en hiver sous inversion, l'extrapolation depuis le sol peut se tromper
           de plus de 10 °C).

Jamais : déduire humidité, saturation ou givrage de la température estimée seule ; présenter une
estimation comme une mesure ; utiliser une source de surface (met.no Locationforecast, prévision
ponctuelle MétéoSuisse) comme température en altitude.
"""
from __future__ import annotations

SURFACE_ONLY = ("met.no", "locationforecast", "metar", "prévision ponctuelle", "meteoswiss app", "2 m")


def is_surface_source(source: str) -> bool:
    s = (source or "").lower()
    return any(k in s for k in SURFACE_ONLY)


def estimate(target_ft, profile=None, ref=None, lapse=2.0, lapse_min=0.0, lapse_max=3.0, surface_limit_ft=3000):
    """profile : liste de (altitude_ft, t_c) d'une même source ; ref : dict(alt_ft, t_c, source, nature)
    avec nature « altitude » ou « surface ». Renvoie un dict documenté."""
    if profile:
        pts = sorted(profile)
        lo = [p for p in pts if p[0] <= target_ft]
        hi = [p for p in pts if p[0] >= target_ft]
        if lo and hi:
            (z0, t0), (z1, t1) = lo[-1], hi[0]
            val = t0 if z1 == z0 else t0 + (t1 - t0) * (target_ft - z0) / (z1 - z0)
            inv = [(a, b) for (a, ta), (b, tb) in zip(pts, pts[1:]) if tb > ta + 0.2]
            iso = [(a, b) for (a, ta), (b, tb) in zip(pts, pts[1:]) if abs(tb - ta) <= 0.2 and b - a >= 500]
            return {"niveau": "A", "valeur": round(val, 1), "bas": round(val - 1, 1), "haut": round(val + 1, 1),
                    "plage": "± 1 °C (interpolation du profil)",
                    "methode": "profil mesuré ou modèle, interpolation linéaire", "inversions": inv,
                    "isothermies": iso, "label": "profil (mesure ou modèle)",
                    "avertissements": (["inversion présente dans le profil"] if inv else [])}
    if not ref:
        return {"niveau": "aucun", "valeur": None, "bas": None, "haut": None, "plage": "", "label": "pas d'estimation",
                "methode": "aucune référence verticale", "avertissements": ["température en altitude inconnue"]}
    dz = (target_ft - ref["alt_ft"]) / 1000.0
    central = ref["t_c"] - lapse * dz
    a, b = ref["t_c"] - lapse_max * dz, ref["t_c"] - lapse_min * dz
    lo_, hi_ = round(min(a, b), 1), round(max(a, b), 1)
    surface = ref.get("nature") == "surface" or is_surface_source(ref.get("source", ""))
    plage = (f"scénarios de sensibilité Γ = {lapse_min:g} à {lapse_max:g} °C/1 000 ft "
             "(pas un intervalle de confiance)")
    warn = ["estimation, pas une mesure", "une inversion peut rendre l'air plus chaud que le scénario isotherme",
            "ne dit rien de l'humidité ni du givrage"]
    if surface:
        warn.insert(0, "référence de SURFACE : extrapolation peu fiable, surtout sous inversion")
        return {"niveau": "C", "valeur": None if abs(dz) * 1000 > surface_limit_ft else round(central, 1),
                "bas": lo_, "haut": hi_, "plage": plage, "label": "extrapolation depuis la surface, très incertaine",
                "methode": f"{ref['t_c']:+.0f} °C à {ref['alt_ft']:.0f} ft ({ref.get('source', '?')}), "
                           f"gradient 0 à {lapse_max:g} °C/1 000 ft sur {dz * 1000:+.0f} ft",
                "avertissements": warn}
    return {"niveau": "B", "valeur": round(central, 1), "bas": lo_, "haut": hi_, "plage": plage,
            "label": "estimation ISA simplifiée",
            "methode": f"{ref['t_c']:+.0f} °C à {ref['alt_ft']:.0f} ft ({ref.get('source', '?')}), "
                       f"{lapse:g} °C/1 000 ft sur {dz * 1000:+.0f} ft ; scénarios Γ {lapse_min:g} à "
                       f"{lapse_max:g} °C/1 000 ft",
            "avertissements": warn}
