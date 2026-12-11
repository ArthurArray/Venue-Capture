"""Essai du bilan des pièces et passages (vcap ≥ 0.13.0, app ≥ 0.11.0).

Salle (zone 0, gradins = zone 1 de la salle), couloir (pièce, zone 2) relié par une porte bien
photographiée, loge (pièce, zone 3) dont la porte n'a que des photos aller (alignée quand même : passage fragile), cage d'escalier
(zone 4) reliée par un escalier, avec 3 paliers ; pièce « Bar » (zone 5) commencée après un
redémarrage du suivi, sans passage, dont les photos ne s'alignent pas.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vcap import pieces  # noqa: E402

images = []


def photo(zone, pos, visee, frame=0):
    """Photo à pos (x, y, z, repère AR), visée horizontale vers visee (vecteur x, z)."""
    f = np.array([visee[0], 0.0, visee[1]], float)
    f /= np.linalg.norm(f)
    z_ = -f                          # ARKit : -Z vers l'avant
    x_ = np.cross([0, 1, 0], z_)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = x_, [0, 1, 0], z_, pos
    nom = f"img_{len(images):04d}.jpg"
    images.append(dict(file=nom, zone=zone, ar_frame=frame, ar_transform=M.tolist()))
    return nom


rng = np.random.default_rng(1)
for i in range(40):     # salle et gradins
    photo(0 if i < 30 else 1, [rng.uniform(-10, 10), 1.5, rng.uniform(-10, 10)], rng.normal(size=2))
# porte salle -> couloir en (10, 1.5, 0), marche vers +X : 4 aller, 3 retour
for i in range(4):
    photo(0, [8.5 + 0.3 * i, 1.5, 0.2 * i], (1, 0.1 * i))
for i in range(3):
    photo(2, [11.0 + 0.3 * i, 1.5, 0.2], (-1, 0.2))
for i in range(10):
    photo(2, [14 + i, 1.5, 0], (1, 0))
# porte couloir -> loge en (20, 1.5, 0), marche vers +Z : 3 aller, 0 retour
for i in range(3):
    photo(2, [20, 1.5, -1.5 + 0.2 * i], (0, 1))
for i in range(8):
    photo(3, [20 + 0.2 * i, 1.5, 3], (1, 0.3))
# escalier salle -> cage en (-10, 1.5, 0), marche vers -X ; paliers à 1.5, 4.5 et 7.5 m
for i in range(3):
    photo(0, [-9, 1.5, 0.1 * i], (-1, 0))
for i in range(3):
    photo(4, [-11.5, 1.5 + 0.1 * i, 0], (1, 0))
for y in (1.5, 4.5, 7.5):
    for i in range(5):
        photo(4, [-12, y + 0.05 * i, 0], rng.normal(size=2))
for i in range(10):     # bar, nouveau repère AR : rien ne s'aligne
    bar = photo(5, [30 + i, 1.5, 0], (1, 0), frame=1)

cap = dict(images=images,
           zones=[dict(id=0, name="Salle"), dict(id=1, name="Gradins bas"),
                  dict(id=2, name="Couloir", kind="piece"), dict(id=3, name="Loges", kind="piece"),
                  dict(id=4, name="Cage d'escalier", kind="cage"), dict(id=5, name="Bar", kind="piece")],
           passages=[dict(id=0, de=0, vers=2, type="porte", ar_frame=0, position=[10, 1.5, 0], direction=[1, 0, 0]),
                     dict(id=1, de=2, vers=3, type="porte", ar_frame=0, position=[20, 1.5, 0], direction=[0, 0, 1]),
                     dict(id=2, de=0, vers=4, type="escalier", ar_frame=0, position=[-10, 1.5, 0],
                          direction=[-1, 0, 0])])
alignees = [e["file"] for e in images if e["zone"] != 5]
b = pieces.bilan(cap, alignees)
for x in b["passages"]:
    print("passage", x)
for x in b["pieces"]:
    print("pièce", x)
for a in b["avertissements"]:
    print("!", a)
ok = True
P = {x["id"]: x for x in b["passages"]}
Z = {x["id"]: x for x in b["pieces"]}
attendu = [(P[0]["relie"], True, "porte salle-couloir reliée"),
           (P[1]["relie"], False, "porte couloir-loges à reprendre (pas de retour)"),
           ((P[1]["aller"], P[1]["retour"]), (3, 0), "porte loges : 3 aller, 0 retour"),
           (P[2]["relie"], True, "escalier relié"),
           (Z[2]["reliee"], True, "couloir relié"),
           (Z[3]["reliee"], True, "loges alignées"),
           (Z[3]["passage_relie"], False, "loges : passage fragile"),
           (Z[4]["reliee"], True, "cage reliée"),
           (Z[4]["paliers"], 3, "3 paliers"),
           (Z[5]["reliee"], False, "bar non relié"),
           (len(b["avertissements"]), 2, "2 avertissements (porte loges, bar)"),
           (pieces.bilan(dict(images=images[:5], zones=[dict(id=0, name="Salle")]), []), None, "sans pièce : rien")]
for val, att, txt in attendu:
    bon = val == att
    ok &= bon
    print(("conforme" if bon else "ÉCART") + f" : {txt} ({val})")
print("RÉSULTAT :", "conforme" if ok else "ÉCART")
sys.exit(0 if ok else 1)
