# meteo-vol

Données météo pour le vol à basse altitude (0-10 000 ft) sur le couloir
Paris → Alpes, mises à jour automatiquement par GitHub Actions et publiées
sur la branche `data`. Claude les lit pour tracer les coupes, comparer les
modèles et diagnostiquer le givrage et le brouillard givrant.

## Sources

| Source | Compte | Modèles | Mise à jour |
|---|---|---|---|
| Météo-France (API portail) | oui, secret `METEOFRANCE_APPLICATION_ID` | AROME 0,025°, ARPEGE 0,1°, AROME-PI 0,01° | toutes les 3 h, AROME-PI toutes les heures 6h-21h |
| MétéoSuisse (données ouvertes) | non | ICON-CH1 (1 km, 0-33 h) | toutes les 6 h |
| Open-Meteo (gratuit, usage non commercial) | non | ICON-D2, ICON-EU, ECMWF, GFS, surface ICON-CH1/CH2 | toutes les 6 h |
| NOAA Aviation Weather Center | non | METAR (3 h), TAF, SIGMET | à chaque passage |
| Windy Webcams (API officielle) | clé gratuite, secret `WINDY_WEBCAMS_API_KEY` | webcams Annecy, Courchevel, Genève, Chambéry, Toussus | toutes les 30 min de 7h à 17h30, branche `webcams` |

Attributions : « Source: MeteoSwiss » ; « Weather data by Open-Meteo.com (CC BY 4.0) ».

## Fichiers

| Fichier | Rôle |
|---|---|
| `.github/workflows/meteo.yml` | Les trois calendriers et la publication sur `data` |
| `scripts/fetch_grids.py` | Météo-France (bibliothèque meteole) |
| `scripts/fetch_icon_ch1.py` | MétéoSuisse ICON-CH1 (bibliothèque meteodata-lab) |
| `scripts/fetch_openmeteo.py` | Open-Meteo |
| `scripts/points.py` | Outils communs (points de route, altitudes fixes) |
| `scripts/fetch_metar_taf.py` | METAR, TAF et SIGMET (aviationweather.gov) |
| `tools/coupe.py` | Coupe verticale et comparaison des modèles (`--compare`) |
| `tools/terrains.py` | Brouillard, brouillard givrant, stratus bas, précipitations verglaçantes aux terrains |
| `tools/sources.py` | Fraîcheur des données : run, récupération, âge, période couverte, prochaine mise à jour, validité du brief |
| `.github/workflows/webcams.yml` | Webcams toutes les 30 min en journée, publiées sur la branche `webcams` |
| `scripts/fetch_webcams.py` | Webcams : images, toutes les heures disponibles (capture annoncée, HTTP, EXIF), webcam figée, mesures |
| `webcams.json` | Zones, webcams imposées, images directes, seuil d'âge, stockage ou non des images |
| `tools/webcams.py` | Contrôle des heures et planches d'images légendées pour Claude |
| `tools/brief_pdf.py` | Brief PDF versionné (n° AAAAMMJJ-HHMM, heure de la demande et d'édition, validité sur chaque page) |
| `exemples/brief_exemple.json` | Modèle du fichier que Claude remplit pour le PDF |
| `requirements.txt` | Dépendances Python |

## Lancer à la main

Onglet **Actions → meteo-grilles → Run workflow**, puis choisir `tout`,
`meteofrance`, `arome-pi` ou `suisse-openmeteo`.

## Route

La route des données par points (Open-Meteo, ICON-CH1) est `ROUTE: LFPN,LFLP,LFLJ`
dans le workflow, plus les terrains LFLB, LSGG, LFLS, LFGJ et LFLM.
Les grilles Météo-France couvrent tout le couloir.

## Brief PDF

Claude rédige un `brief.json` (voir `exemples/brief_exemple.json`) puis :

```
python tools/brief_pdf.py --repo UTILISATEUR/meteo-vol --brief brief.json --out briefs/
```

Le PDF s'appelle `Brief_<route>_vol-<date du vol>_v<AAAAMMJJ-HHMM>.pdf` (heure d'édition, Paris).
Chaque page porte le n° du brief, l'heure d'édition et « valable jusqu'à » : la prochaine mise à jour
attendue d'un modèle décisif qui couvre le vol (AROME, ICON-CH1, AROME-PI le jour J), plafonnée au
prochain passage prévu. Un fichier `.json` du même nom garde la traçabilité (runs, heures, statut des sources).

## Webcams

Clé gratuite à créer sur https://api.windy.com/keys (produit « Webcams API »), à mettre dans le secret
`WINDY_WEBCAMS_API_KEY`. Attribution : « Webcams provided by Windy.com ». Les conditions de Windy demandent
d'utiliser les images via leurs URL : avec `"store_images": true`, une copie de la dernière image de chaque
webcam est publiée sur la branche `webcams` de ce dépôt public. Mettre `false` pour ne garder que les heures,
les mesures et les liens.

```
python tools/webcams.py --repo UTILISATEUR/meteo-vol --zone annecy --out planches/
```

## Méthode de givrage (publiée)

Environnement propice au givrage **inféré** des modèles, non calibré : entre 0 et −20 °C, avec l'eau
liquide nuageuse (AROME, ICON-CH1) ≥ 0,01 g/kg faible, ≥ 0,05 g/kg modéré, ≥ 0,2 g/kg et T > −12 °C fort ;
sans eau liquide (Open-Meteo) : HR ≥ 80 % faible, ≥ 90 % modéré (faible sous −12 °C), ≥ 95 % entre −2 et
−12 °C fort. Données absentes = « inconnu », jamais « pas de givrage ».

## Exemples

```
python tools/coupe.py --repo UTILISATEUR/meteo-vol --compare --depart 2026-12-12T08:30Z --route LFPN,LFLP --alt 7000
python tools/coupe.py --repo UTILISATEUR/meteo-vol --model icon_ch1 --depart 2026-12-12T12:30Z --route LFLP,LFLJ --gs 110 --alt 8500
python tools/sources.py --repo UTILISATEUR/meteo-vol --vol 2026-12-12T08:40Z,2026-12-12T10:28Z
python tools/terrains.py --repo UTILISATEUR/meteo-vol --terrains LFLP,LSGG,LFLB
```

Le givrage affiché est indicatif et ne remplace ni les cartes officielles ni le GRAMET.
