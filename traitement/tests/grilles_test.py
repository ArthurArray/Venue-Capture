"""Barrières et grilles (vcap/grilles.py) sur de petites scènes calculées ici, sans Blender :
    python tests/grilles_test.py
1. une grille devant un mur : trouvée, barreaux à leur place ;
2. les mêmes traits peints sur le mur : rien n'est ajouté ;
3. le mur seul : rien n'est ajouté ;
4. l'OBJ complété se relit sans les grilles (modèle propre, AI enhance)."""
import os
import sys
import tempfile

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from vcap import grilles  # noqa: E402
from vcap.ia_geometrie import Photos  # noqa: E402
from vcap.propre import lire_obj  # noqa: E402

PAS, FIL, HAUT, X0, X1, YG, YM = 0.08, 0.008, 1.1, -1.6, 1.6, 0.0, 1.3


class Cam:
    k = k2 = 0.0

    def __init__(self, name, C, w=1200, h=900, f=900.0):
        self.name, self.C, self.w, self.h, self.f, self.cx, self.cy = name, np.array(C, float), w, h, f, w / 2, h / 2
        self.R = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)         # regarde vers +Y, d'aplomb
        self.t = -self.R @ self.C

    def project(self, P):
        X = P @ self.R.T + self.t
        z = np.where(np.abs(X[..., 2]) < 1e-9, 1e-9, X[..., 2])
        return X[..., 0] / z * self.f + self.cx - 0.5, X[..., 1] / z * self.f + self.cy - 0.5, X[..., 2]


class Repere:
    A, s = np.eye(3), 1.0

    def to_room(self, P):
        return P

    to_colmap = to_room


def barreau(x, z):
    """Un barreau (ou une lisse) passe-t-il en ce point du plan de la grille ?"""
    d = np.abs((x - X0 + PAS / 2) % PAS - PAS / 2)
    dans = (x > X0 - FIL / 2) & (x < X1 + FIL / 2) & (z > 0) & (z < HAUT)
    return dans & ((d < FIL / 2) | (np.abs(z - 0.1) < 0.015) | (np.abs(z - HAUT + 0.015) < 0.015))


def scene(dossier, genre):
    rng = np.random.default_rng(3)
    mur = sum(cv2.resize(rng.normal(0, a, (n, 4 * n)).astype(np.float32), (4800, 1200), interpolation=cv2.INTER_CUBIC)
              for n, a in ((6, 25), (40, 14), (300, 8))) + 120            # 1 cm = 4 px, de x = -6 à 6
    cams = []
    for i, (x, y, z) in enumerate([(x, y, 1.5 + 0.05 * (k % 3)) for y in (-2.2, -3.2)
                                   for k, x in enumerate(np.arange(-1.6, 1.61, 0.4))]):
        # pas de l'appareil à la main : irrégulier (à intervalle multiple du pas de la grille, tout serait ambigu)
        c = Cam(f"p{i:02d}.png", np.array([x, y, z]) + rng.uniform(-0.06, 0.06, 3))
        x, y, z = c.C
        u, v = np.meshgrid((np.arange(c.w * 3) + 0.5) / 3, (np.arange(c.h * 3) + 0.5) / 3)
        a, b = (u - c.cx) / c.f, -(v - c.cy) / c.f
        xm, zm = x + a * (YM - y), z + b * (YM - y)
        g = cv2.remap(mur, ((xm + 6) * 400).astype(np.float32), ((3 - zm) * 400).astype(np.float32), cv2.INTER_LINEAR,
                      borderMode=cv2.BORDER_REFLECT)
        ps = (YM - y) * b + z < 0                                          # sol uni devant le mur
        g = np.where(ps, 90, g)
        if genre == "grille":
            g = np.where(barreau(x + a * (YG - y), z + b * (YG - y)), 175, g)
        elif genre == "peinte":
            g = np.where(barreau(xm, zm), 175, g)
        g = cv2.resize(g.astype(np.float32), (c.w, c.h), interpolation=cv2.INTER_AREA) + rng.normal(0, 2, (c.h, c.w))
        cv2.imwrite(os.path.join(dossier, c.name), np.repeat(np.clip(g, 0, 255).astype(np.uint8)[..., None], 3, 2))
        cams.append(c)
    # scan : le mur et le sol, comme la stéréo les rend (la grille y manque)
    n = 40000
    P = np.r_[np.c_[rng.uniform(-3, 3, n), np.full(n, YM), rng.uniform(0, 2.5, n)],
              np.c_[rng.uniform(-3, 3, n), rng.uniform(-3.5, YM, n), np.zeros(n)]]
    N = np.r_[np.tile([0.0, -1, 0], (n, 1)), np.tile([0.0, 0, 1], (n, 1))]
    return Photos(cams, Repere(), dossier), (P, N)


def main():
    ok = True

    def verif(nom, bon, detail=""):
        nonlocal ok
        ok &= bool(bon)
        print(f"{'OK ' if bon else 'NON'} {nom} {detail}")
    for genre in ("grille", "peinte", "mur"):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as tmp:
            photos, scan = scene(d, genre)
            G = grilles.chercher(photos, scan, dict(grilles.DEFAUTS), tmp)
        if genre != "grille":
            verif(f"{genre} : rien d'ajouté", not G, f"({len(G)})")
            continue
        verif("grille trouvée, une seule", len(G) == 1, f"({len(G)})")
        if not G:
            continue
        g = G[0]
        P = g["plan"].point(g["s"], 0.5)
        r = grilles.resume(g)
        print("   ", r)
        e = np.abs((P[:, 0] - X0 + PAS / 2) % PAS - PAS / 2)
        verif("plan à moins de 1 cm", np.abs(P[:, 1] - YG).max() < 0.01, f"({1000 * np.abs(P[:, 1] - YG).max():.1f} mm)")
        verif("barreaux à moins de 5 mm", np.quantile(e, 0.9) < 0.005, f"({1000 * np.quantile(e, 0.9):.1f} mm)")
        verif("nombre de barreaux", abs(len(g["s"]) - 41) <= 2, f"({len(g['s'])} pour 41)")
        verif("pas", abs(g["pas"] - PAS) < 0.001, f"({1000 * g['pas']:.1f} mm)")
        verif("hauteur", abs(g["z1"] - HAUT) < 0.06, f"({g['z1']:.2f} m)")
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.obj")
            with open(f, "w", encoding="utf-8") as h:
                h.write("o scan\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n" + grilles._suite_obj(grilles.maillages(G), 3, "grille"))
            V, F = lire_obj(f)
            verif("OBJ relu sans les grilles", len(V) == 3 and len(F) == 1)
            import trimesh
            n = len(trimesh.load(f, force="mesh", process=False).faces)
            verif("OBJ complet lu par un autre logiciel", n == 1 + sum(len(x[2]) for x in grilles.maillages(G)), f"({n} faces)")
    print("CONFORME" if ok else "NON CONFORME")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
