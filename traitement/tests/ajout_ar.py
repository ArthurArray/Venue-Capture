"""Ajoute à une salle de synthèse ce que l'app 0.2 écrit (format de capture 2) :
poses AR bruitées dans deux repères AR distincts (reprise sans recalage), zones,
points d'accroche visés depuis deux endroits. Écrit aussi gt_points.json.

Usage : python ajout_ar.py <dossier_synthese> [coupure]
"""
import json
import math
import os
import sys

import numpy as np

d = sys.argv[1]
cut = int(sys.argv[2]) if len(sys.argv) > 2 else 55
rng = np.random.default_rng(7)
cap = json.load(open(os.path.join(d, "capture.json")))
gt = json.load(open(os.path.join(d, "gt.json")))
Z2Y = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)  # Blender Z haut -> ARKit Y haut


def yaw(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


# deux repères AR : cap et origine arbitraires (le 2e simule un suivi redémarré)
frames = {0: (yaw(0.7) @ Z2Y, np.array([1.3, -1.6, 0.4])),
          1: (yaw(-2.1) @ Z2Y, np.array([-4.0, -1.5, 2.2]))}


def small_rot(deg):
    v = rng.normal(size=3)
    v /= np.linalg.norm(v)
    a = math.radians(deg) * rng.normal()
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


shots = {s["file"]: np.array(s["matrix_world"]) for s in gt["shots"]}
for i, e in enumerate(cap["images"]):
    f = 0 if i < cut else 1
    G, t = frames[f]
    M = shots[e["file"]]
    R = small_rot(0.2) @ G @ M[:3, :3]  # caméra Blender = caméra ARKit (-Z avant, Y haut)
    C = G @ M[:3, 3] + t + rng.normal(scale=0.01, size=3)
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = R, C
    e["ar_transform"] = T.round(6).tolist()
    e["ar_frame"] = f
    fpx = gt["lens"] / gt["sensor"] * gt["res"][0]
    e["intrinsics"] = [fpx, fpx, gt["res"][0] / 2, gt["res"][1] / 2]
    e["size"] = list(gt["res"])
    e["zone"] = f
    if e["role"] == "link" and abs(M[2, 3] - 1.3) < 1e-6:
        e["pass"] = "echelle"
cap["version"] = 2
cap["zones"] = [{"id": 0, "name": "Salle"}, {"id": 1, "name": "Gradins"}]

# points d'accroche (repère Blender = repère salle de la synthèse)
truth = {"P1": [[1.0, 3.0, 2.95]], "IPN1": [[-2.5, 6.0, 2.9], [2.5, 6.0, 2.9]]}
eyes = [np.array(p) for p in ([-1.0, 3.2, 1.6], [1.6, 4.4, 1.5], [0.2, 2.0, 1.7], [-1.8, 5.0, 1.6])]
points = []
for k, (name, ends) in enumerate(truth.items()):
    rig_ends = []
    for j, q in enumerate(ends):
        sights = []
        for m, eye in enumerate(eyes[:2] if j == 0 else eyes[2:]):
            f = (k + m) % 2  # visées dans les deux repères AR
            G, t = frames[f]
            dvec = np.array(q) - eye
            dvec = small_rot(0.15) @ (dvec / np.linalg.norm(dvec))
            sights.append(dict(ar_frame=f, origin=(G @ eye + t).round(5).tolist(),
                               dir=(G @ dvec).round(6).tolist()))
        rig_ends.append(dict(sightings=sights))
    points.append(dict(id=f"id{k}", name=name, kind="point" if len(ends) == 1 else "poutre", zone=0,
                       ends=rig_ends))
cap["points"] = points
json.dump(cap, open(os.path.join(d, "capture.json"), "w"), indent=1)
json.dump(truth, open(os.path.join(d, "gt_points.json"), "w"))
print("poses AR ajoutées :", len(cap["images"]), "photos ;", len(points), "repères")
