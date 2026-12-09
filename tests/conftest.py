import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

# Base d'aérodromes réduite et figée pour les tests (pas de téléchargement d'OurAirports en CI).
os.environ["AERODROMES_CACHE"] = os.path.join(HERE, "fixtures", "aerodromes_mini.json")
