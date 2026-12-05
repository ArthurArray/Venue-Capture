"""Contrôle des nouveautés 0.3 sur la salle de synthèse : recalage AR, échelle, points d'accroche.

Usage : python controle_ar.py <paquet.ledcap> <gt_points.json>
"""
import json
import math
import sys
import zipfile

m = json.loads(zipfile.ZipFile(sys.argv[1]).read("manifest.json"))
truth = json.load(open(sys.argv[2]))
q = m["quality"]
print("échelle :", m["scale"]["method"], "; poses AR :", q["ar"])
print("zones :", q["zones"])
print("salle :", m["room"])
worst = 0.0
for r in m.get("rigging", []):
    for e, t in zip(r["ends"], truth[r["name"]]):
        if e.get("position") is None:
            print(r["name"], "non situé")
            worst = math.inf
            continue
        d = math.dist(e["position"], t)
        worst = max(worst, d)
        print(f"{r['name']} : calculé {e['position']}, vrai {t}, écart {d * 1000:.0f} mm, "
              f"écart des visées {e.get('miss_m')} m, angle {e.get('angle_deg')}°")
print(f"écart maximal des points d'accroche : {worst * 1000:.0f} mm")
print("avertissements :", q["warnings"])
