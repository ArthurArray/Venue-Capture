"""Fidélité géométrique d'un maillage reconstruit, comparé à la vérité terrain de synthèse.

Usage : python fidelite.py <gt_mesh.obj> <maillage.obj> [<autre.obj> ...]
Pour chaque maillage (repère salle, mètres) :
  - précision : distance de la surface reconstruite à la vraie surface (médiane, 90 %, 95 %) ;
  - complétude : part de la vraie surface à moins de 2 cm et de 5 cm du maillage.
"""
import json
import sys

import numpy as np
import trimesh
from scipy.spatial import cKDTree


def load(p):
    m = trimesh.load(p, force="mesh", process=False)
    return m


def sample(m, n, seed=0):
    pts, _ = trimesh.sample.sample_surface(m, n, seed=seed)
    return np.asarray(pts)


def compare(gt, rec, n=300000):
    g = sample(gt, n)
    r = sample(rec, n, 1)
    d_rg, _ = cKDTree(g).query(r)
    d_gr, _ = cKDTree(r).query(g)
    return dict(
        precision_mediane_cm=round(float(np.median(d_rg) * 100), 2),
        precision_90_cm=round(float(np.percentile(d_rg, 90) * 100), 2),
        precision_95_cm=round(float(np.percentile(d_rg, 95) * 100), 2),
        completude_2cm_pct=round(float((d_gr < 0.02).mean() * 100), 1),
        completude_5cm_pct=round(float((d_gr < 0.05).mean() * 100), 1),
        faces=int(len(rec.faces)))


if __name__ == "__main__":
    gt = load(sys.argv[1])
    out = {p: compare(gt, load(p)) for p in sys.argv[2:]}
    print(json.dumps(out, indent=1, ensure_ascii=False))
