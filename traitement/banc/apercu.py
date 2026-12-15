"""Vues 3D du maillage détaillé d'une scène du banc (PNG, plafond retiré), pour les comptes rendus.

    python banc/apercu.py <maillage .obj/.glb> <sortie.png> [titre]

Ombrage simple (lumière fixe) sur au plus 60 000 faces, deux points de vue. matplotlib seul.
"""
import sys

import numpy as np


def apercu(maillage, sortie, titre=""):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    import trimesh

    m = trimesh.load(maillage, force="mesh", process=False)
    V, F = np.asarray(m.vertices, float), np.asarray(m.faces)
    if len(F) > 60000:
        F = F[np.random.default_rng(0).choice(len(F), 60000, replace=False)]
    # plafond retiré (repère salle : z vers le haut) pour voir l'intérieur
    zc = V[F][:, :, 2].mean(1)
    z0, z1 = np.percentile(V[:, 2], 1), np.percentile(V[:, 2], 99)
    F = F[zc < z0 + 0.8 * (z1 - z0)]
    T = V[F]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    lum = np.array([0.4, -0.5, 0.75])
    lum /= np.linalg.norm(lum)
    g = 0.35 + 0.6 * np.abs(n @ lum)
    col = np.column_stack([g * 0.86, g * 0.88, g * 0.92, np.ones_like(g)])
    lo, hi = np.percentile(V, 1, 0), np.percentile(V, 99, 0)
    fig = plt.figure(figsize=(12, 5.6), dpi=110)
    for k, (el, az) in enumerate(((40, -60), (75, 20))):
        ax = fig.add_subplot(1, 2, k + 1, projection="3d")
        ax.add_collection3d(Poly3DCollection(T, facecolors=col, edgecolors="none", linewidths=0))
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
