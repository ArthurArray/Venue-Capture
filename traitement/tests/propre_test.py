"""Modèle propre sur la salle d'essai type arène (tests/synth_propre.py) : paramètres
retrouvés contre la vérité.  python tests/propre_test.py [sortie] [bruit] [trous]"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from ledcap import config, propre  # noqa: E402
import synth_propre  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/propre/arene"
bruit = float(sys.argv[2]) if len(sys.argv) > 2 else 0.005
trous = int(sys.argv[3]) if len(sys.argv) > 3 else 40
V, F, ver = synth_propre.construire(bruit, trous)
W, H, D = ver["dims"]
pc = config.load()["modele_propre"]
t0 = time.time()
# cotes « télémètre » visées avec l'app (positions à 3 cm près), dont une fausse de 3 cm
rng = np.random.default_rng(5)


def vise(*p):
    return dict(position=(np.array(p) + rng.normal(0, 0.03, 3)).tolist())


cotes = [dict(name="D1", kind="cote_distance", valeur_m=20.0, ends=[vise(-10, 2, 0), vise(10, 2, 0)]),
         dict(name="H1", kind="cote_hauteur", valeur_m=11.70, ends=[vise(-3, 20, 11.7)]),
         dict(name="G1", kind="cote_giron", valeur_m=0.80, ends=[vise(10.2, 15, 2.2)]),
         dict(name="CM1", kind="cote_contremarche", valeur_m=0.40, ends=[vise(-12.5, 15, 4.8)]),
         dict(name="D2 (fausse)", kind="cote_distance", valeur_m=6.03, ends=[vise(-6, 37, 1.2), vise(0, 37, 1.2)])]
obj, res = propre.construire(V, F, dict(width=W, height=H, depth=D), pc, cotes=cotes)
files = propre.exporter(obj, res, out)
print("durée", round(time.time() - t0, 1), "s", files)
e = res["enveloppe"]
print("enveloppe", e["largeur_m"], e["profondeur_m"], e["hauteur_m"], [(p["nom"], p["plan"], p["appui_pct"]) for p in e["parois"]])
for g in res["gradins"]:
    print("gradin", {k: g[k] for k in ("nom", "rangs", "giron_m", "contremarche_m", "premier_rang_m", "base_m",
                                       "direction_deg", "largeur_m", "rangs_vus", "allees")}, g["allees_detail"])
for g in ver["gradins"]:
    print("  vérité", {k: g.get(k) for k in ("nom", "rangs", "giron_m", "contremarche_m", "premier_rang_m", "base_m", "direction_deg", "largeur_m", "allee")})
for p in res["plateformes"]:
    print("plateforme", p["nom"], p["haut_m"], p["bas_m"], p["forme"], p["surface_m2"], p["dessous"],
          np.array(p["emprise"]).min(0).round(2), np.array(p["emprise"]).max(0).round(2))
for p in ver["plateformes"]:
    print("  vérité", p)
for a in res["accroches"]:
    print("accroche", a["nom"], a["origine"], a["direction"], a["longueur_m"], a["largeur_m"], a["dessous_m"], a["dessus_m"])
for a in ver["poutres"]:
    print("  vérité", a)
for o in res["objets"]:
    if o["categorie"] != "enveloppe" or True:
        print(" ", o["categorie"], o["nom"], o["faces"], {k: o.get(k) for k in ("appui_pct", "ecart_median_cm", "ecart_90_cm", "etat")})
print("volumes scan %", res["volumes_scan_pct"], "états", res["etats"])
for c in res["cotes"]:
    print("cote", c)
print("échelle", res["echelle_ecart_pct"])
for w in propre.avertissements(res):
    print("avert.", w)
