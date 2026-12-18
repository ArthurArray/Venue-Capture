"""Vues 3D du maillage détaillé d'une scène du banc (PNG, plafond retiré), pour les comptes rendus.

    python banc/apercu.py <maillage .obj/.glb> <sortie.png> [titre]

250 000 points répartis sur la surface, ombrés selon la normale, deux points de vue. matplotlib.
"""
import sys

import numpy as np


def apercu(maillage, sortie, titre=""):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import trimesh

    m = trimesh.load(maillage, force="mesh", process=False)
    V, F = np.asarray(m.vertices, float), np.asarray(m.faces)
    # plafond retiré (repère salle : z vers le haut) pour voir l'intérieur
    z0, z1 = np.percentile(V[:, 2], 1), np.percentile(V[:, 2], 99)
    F = F[V[F][:, :, 2].mean(1) < z0 + 0.8 * (z1 - z0)]
    m = trimesh.Trimesh(V, F, process=False)
    # points répartis sur la surface (par aire) : rendu continu, sans trous d'échantillonnage
    P, fi = trimesh.sample.sample_surface_even(m, 250000, seed=0) if len(F) else (np.zeros((0, 3)), [])
    n = m.face_normals[fi]
    lum = np.array([0.4, -0.5, 0.75])
    lum /= np.linalg.norm(lum)
    g = 0.25 + 0.6 * np.abs(n @ lum)
    col = np.column_stack([g * 0.86, g * 0.88, g * 0.92])
    lo, hi = np.percentile(V, 1, 0), np.percentile(V, 99, 0)
    fig = plt.figure(figsize=(12, 5.6), dpi=110)
    for k, (el, az) in enumerate(((40, -60), (75, 20))):
        ax = fig.add_subplot(1, 2, k + 1, projection="3d")
        ax.scatter(P[:, 0], P[:, 1], P[:, 2], c=col, s=2.2, marker=".", linewidths=0, depthshade=False)
        c, r = (lo + hi) / 2, (hi - lo).max() / 2
        ax.set_xlim(c[0] - r, c[0] + r)
        ax.set_ylim(c[1] - r, c[1] + r)
        ax.set_zlim(c[2] - r, c[2] + r)
        ax.view_init(elev=el, azim=az)
        ax.set_axis_off()
    if titre:
        fig.suptitle(titre, fontsize=13)
    fig.tight_layout()
    fig.savefig(sortie)
    plt.close(fig)


if __name__ == "__main__":
    apercu(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
