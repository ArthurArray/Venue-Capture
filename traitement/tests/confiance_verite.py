"""La confiance annoncée par ledcap correspond-elle à l'erreur réelle ? (salle de synthèse)

Usage : python confiance_verite.py <dossier_synthese> <paquet.ledcap | dossier du paquet>

Lit le modèle coloré par la confiance (fidelite/confiance.glb : vert mesuré, orange peu sûr,
rouge deviné) et mesure, pour chaque classe, l'écart réel de ses sommets à la vraie surface
(gt_mesh.obj). Un bon indicateur : « mesuré » presque toujours à moins de 2 cm, « deviné »
souvent loin. Dépendances de test : trimesh, scipy.
"""
import json
import os
import sys
import tempfile
import zipfile

import numpy as np
import trimesh
from scipy.spatial import cKDTree

CLASSES = {(40, 190, 80): "mesure", (255, 160, 0): "peu_sur", (220, 30, 40): "invente"}


def load_pkg(path):
    if os.path.isdir(path):
        return path
    d = tempfile.mkdtemp()
    with zipfile.ZipFile(path) as z:
        z.extractall(d)
    return d


def main(gt_dir, pkg):
    d = load_pkg(pkg)
    m = trimesh.load(os.path.join(d, "fidelite", "confiance.glb"), force="mesh", process=False)
    V = np.asarray(m.vertices)
    V = np.column_stack([V[:, 0], -V[:, 2], V[:, 1]])  # glTF Y haut -> salle Z haut
    col = np.asarray(m.visual.vertex_colors)[:, :3]
    cls = np.array([CLASSES.get(tuple(int(x) for x in c), "?") for c in col])
    gt = trimesh.load(os.path.join(gt_dir, "gt_mesh.obj"), force="mesh", process=False)
    G = np.asarray(trimesh.sample.sample_surface(gt, 6_000_000, seed=0)[0])
    err, _ = cKDTree(G).query(V)
    F = np.asarray(m.faces)
    a = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1) / 2
    av = np.zeros(len(V))
    for j in range(3):
        np.add.at(av, F[:, j], a / 3)
    out = {}
    for k in ["mesure", "peu_sur", "invente"]:
        s = cls == k
        if not s.any():
            continue
        w = av[s]
        e = err[s]
        o = np.argsort(e)
        cw = np.cumsum(w[o]) / w.sum()
        out[k] = dict(surface_m2=round(float(w.sum()), 1),
                      ecart_median_cm=round(float(e[o][np.searchsorted(cw, 0.5)] * 100), 2),
                      ecart_90_cm=round(float(e[o][min(len(o) - 1, np.searchsorted(cw, 0.9))] * 100), 2),
                      sous_2cm_pct=round(float(w[e < 0.02].sum() / w.sum() * 100), 1),
                      au_dela_5cm_pct=round(float(w[e > 0.05].sum() / w.sum() * 100), 1))
    # l'inverse : parmi la surface réellement fausse (> 5 cm), quelle part est signalée ?
    bad = err > 0.05
    if bad.any():
        out["surface_fausse_signalee_pct"] = round(float(av[bad & (cls != "mesure")].sum() / av[bad].sum() * 100), 1)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return out


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
