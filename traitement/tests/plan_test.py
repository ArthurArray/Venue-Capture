"""Plan coté (vcap ≥ 0.9.0) : lecture DXF / image, calage automatique sur le scan de la salle
d'essai (échelle du scan faussée), puis modèle propre aimanté au plan, contre la vérité.

    python tests/plan_test.py [sortie=/tmp/plan] [erreur_echelle_pct=1.5] [bruit=0.01] [trous=60]
"""
import json
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from vcap import config, plan, propre  # noqa: E402
import synth_plan  # noqa: E402
import synth_propre  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/plan"
err = float(sys.argv[2]) if len(sys.argv) > 2 else 1.5
bruit = float(sys.argv[3]) if len(sys.argv) > 3 else 0.01
trous = int(sys.argv[4]) if len(sys.argv) > 4 else 60
dxf, png, pv = synth_plan.ecrire(out)
V, F, ver = synth_propre.construire(bruit, trous)
k = 1 + err / 100
V = V * k                                    # scan trop grand de err %
W, H, D = [x * k for x in ver["dims"]]
cfg = config.load()
pc = dict(cfg["plan"])
a = math.radians(pv["angle_deg"])
R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
T = np.array(pv["decalage_m"])
temoins = np.array([[-15, 0], [15, 40], [7, 8], [-6, 34], [2, 40], [-11, 28.0]], float)


def erreur(p, decal=(0.0, 0.0)):
    """Écart (cm) entre la position calée des témoins et leur position dans le scan."""
    P_plan = temoins @ R.T + T - np.array(decal)
    return 100 * np.abs(plan.appliquer(p, P_plan) - k * temoins).max()


Nf, Af = propre.normales_faces(V, F)
P, N, fid, _ = propre.echantillonner(V, F, 50, 400000, np.random.default_rng(0))
Q = plan.structure_scan(P, N, 0.0, pc)
res = {}

for nom, fichier, extra in (("dxf", dxf, {}), ("image", png, dict(reference=pv["reference_image"]))):
    t0 = time.time()
    pcx = dict(pc, fichier=fichier, **extra)
    lu = plan.lire(pcx, None, os.path.join(out, "travail_" + nom))
    p, st = plan.caler(lu, Q, pcx, log=lambda *x: print(" ", *x))
    e = erreur(p, pv["image_origine_plan_m"] if nom == "image" else (0.0, 0.0))
    res[nom] = dict(traits=len(lu["segments"]), rotation_deg=round(math.degrees(p[0]), 3),
                    echelle=round(p[1], 5), echelle_attendue=k, erreur_max_cm=round(e, 2),
                    duree_s=round(time.time() - t0, 1), **st)
    print(nom, json.dumps(res[nom], ensure_ascii=False))
with open(os.path.join(out, "plan_test.json"), "w", encoding="utf-8") as f:
    json.dump(res, f, indent=1, ensure_ascii=False)

# --- modèle propre sans plan, puis avec le plan DXF (calage complet sur le maillage) ---------
VERITE_G = {"A": ((7.0, 0.0), 0.0, 0.8, (8.0, 32.0)), "B": ((-7.0, 31.0), 150.0, 0.85, (-2.5, 2.5)),
            "C": ((-11.0, 0.0), 180.0, 0.8, (-28.0, -5.0))}


def evaluer(r):
    ev = {}
    lo, hi = np.array(r["enveloppe"]["lo"]), np.array(r["enveloppe"]["hi"])
    for nom, x, ref in (("Mur gauche", lo[0], -15), ("Mur droit", hi[0], 15), ("Mur entrée", lo[1], 0),
                        ("Mur fond", hi[1], 40)):
        ev[nom] = round(100 * abs(x - k * ref), 1)
    for g in r["gradins"]:
        u, v = np.array(g["u"]), np.array(g["v"])
        ang = math.degrees(math.atan2(u[1], u[0])) % 360
        nom = min(VERITE_G, key=lambda n: abs((VERITE_G[n][1] - ang + 180) % 360 - 180))
        (o, a, gi, (s0, s1)) = VERITE_G[nom]
        o = np.array(o) * k
        tn = r_ = g["rangs_detail"][0]["t"][0]
        kk = round((tn - o @ u) / (gi * k))
        ev[f"gradin {nom} nez"] = round(100 * abs(tn - (o @ u + kk * gi * k)), 1)
        ev[f"gradin {nom} giron"] = round(100 * abs(g["giron_m"] - gi * k), 1)
        ss = [min(x["s"][0] for x in g["rangs_detail"]), max(x["s"][1] for x in g["rangs_detail"])]
        ev[f"gradin {nom} joues"] = round(100 * max(abs(ss[0] - (o @ v + s0 * k)), abs(ss[1] - (o @ v + s1 * k))), 1)
    vp = {"scène": (-6.0, 34.0, 2.0, 40.0), "régie": (-2.0, 4.0, 1.0, 6.0), "coursive": (-11.0, 5.0, -9.0, 28.0)}
    for p in r["plateformes"]:
        E = np.array(p["emprise"])
        b = np.r_[E.min(0), E.max(0)]
        nom = min(vp, key=lambda n: np.abs(np.array(vp[n]) * k - b).sum())
        ev[f"{nom} bords"] = round(100 * np.abs(np.array(vp[nom]) * k - b).max(), 1)
    return ev


pm = cfg["modele_propre"]
t0 = time.time()
_, r0 = propre.construire(V, F, dict(width=W, height=H, depth=D), pm)
e0 = evaluer(r0)
lu = plan.lire(dict(pc, fichier=dxf), None, os.path.join(out, "travail_dxf"))
t1 = time.time()
obj, r1 = propre.construire(V, F, dict(width=W, height=H, depth=D), pm,
                            plan=dict(segments=lu["segments"], reglages=pc, calage="complet"))
e1 = evaluer(r1)
propre.exporter(obj, r1, os.path.join(out, "modele_propre_avec_plan"))
print(f"\nmodèle propre : sans plan {t1 - t0:.0f} s, avec plan {time.time() - t1:.0f} s")
print(f"{'écart à la vérité (cm)':28s} {'sans plan':>10s} {'avec plan':>10s}")
for key in sorted(set(e0) | set(e1)):
    print(f"{key:28s} {str(e0.get(key, '-')):>10s} {str(e1.get(key, '-')):>10s}")
print("plan :", json.dumps({k: v for k, v in r1["plan"].items() if k not in ("gradins", "plateformes")},
                           ensure_ascii=False))
for w in propre.avertissements(r1):
    print("avert.", w)
res["propre"] = dict(sans_plan=e0, avec_plan=e1, plan=r1["plan"], etats_sans=r0["etats"], etats_avec=r1["etats"])
with open(os.path.join(out, "plan_test.json"), "w", encoding="utf-8") as f:
    json.dump(res, f, indent=1, ensure_ascii=False, default=float)
