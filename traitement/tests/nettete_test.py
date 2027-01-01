"""Surfaces nettes, tribunes et paniers (vcap/nettete.py, tribunes.py, paniers.py), sans Blender :
    python tests/nettete_test.py
1. une salle bruitée redevient plate : petit trou bouché, grand trou laissé ouvert, meuble gardé ;
2. une tribune de 5 rangs est retrouvée avec ses sièges et son allée ; des étagères n'en font pas une ;
3. un panier est trouvé grâce à son cercle ; la même planche sans cercle est écartée."""
import os
import sys
import tempfile

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from grilles_test import Cam, Repere  # noqa: E402
from vcap import nettete, paniers, tribunes  # noqa: E402
from vcap.ia_geometrie import Photos  # noqa: E402

rng = np.random.default_rng(5)


def nappe(o, u, v, lu, lv, pas, trous=(), bruit=0.008):
    """Surface plane maillée, bruitée, avec des trous (a0, a1, b0, b1)."""
    a, b = np.arange(0, lu + pas / 2, pas), np.arange(0, lv + pas / 2, pas)
    A, B = np.meshgrid(a, b, indexing="ij")
    n = np.cross(u, v)
    V = np.array(o, float) + A.reshape(-1, 1) * u + B.reshape(-1, 1) * v + rng.normal(0, bruit, (A.size, 1)) * n
    i = np.arange(A.size).reshape(A.shape)
    F = np.r_[np.c_[i[:-1, :-1].ravel(), i[1:, :-1].ravel(), i[1:, 1:].ravel()],
              np.c_[i[:-1, :-1].ravel(), i[1:, 1:].ravel(), i[:-1, 1:].ravel()]]
    c = np.c_[A.ravel(), B.ravel()][F].mean(1)
    for a0, a1, b0, b1 in trous:
        k = (c[:, 0] > a0) & (c[:, 0] < a1) & (c[:, 1] > b0) & (c[:, 1] < b1)
        F, c = F[~k], c[~k]
    return V, F


def reunir(L):
    V, F, n = [], [], 0
    for v, f in L:
        V.append(v)
        F.append(f + n)
        n += len(v)
    return np.concatenate(V), np.concatenate(F)


def points(o, u, v, lu, lv, n, bruit=0.004):
    q = np.array(o, float) + rng.uniform(0, lu, (n, 1)) * u + rng.uniform(0, lv, (n, 1)) * v
    nn = np.cross(u, v)
    return q + rng.normal(0, bruit, (n, 1)) * nn, np.tile(nn, (n, 1))


ux, uy, uz = np.eye(3)


def main():
    ok = True

    def verif(nom, bon, detail=""):
        nonlocal ok
        ok &= bool(bon)
        print(f"{'OK ' if bon else 'NON'} {nom} {detail}")

    # 1. salle de 10 x 8 x 4 m, caisse de 1 m
    L = [nappe((0, 0, 0), ux, uy, 10, 8, 0.1, [(2, 2.6, 2, 2.6), (5, 9, 4, 7)]), nappe((0, 8, 0), ux, uz, 10, 4, 0.1),
         nappe((0, 0, 0), uy, uz, 8, 4, 0.1), nappe((7, 1, 1), ux, uy, 1, 1, 0.1), nappe((7, 1, 0), ux, uz, 1, 1, 0.1)]
    V, F = reunir(L)
    V2, F2, bilan, _ = nettete.refaire(V, F, None, None, None, [], "", {})
    c, (N, A) = V2[F2].mean(1), nettete.normales(V2, F2)
    sol = (np.abs(c[:, 2]) < 0.05) & (np.abs(N[:, 2]) > 0.9)
    verif("sol plat", np.ptp(V2[F2[sol]][:, :, 2]) < 0.002, f"({1000 * np.ptp(V2[F2[sol]][:, :, 2]):.1f} mm)")
    verif("petit trou bouché, grand trou ouvert", abs(A[sol].sum() - 68) < 1.5, f"({A[sol].sum():.1f} m² pour 68)")
    verif("caisse gardée", abs(A[(np.abs(c[:, 2] - 1) < 0.03) & (N[:, 2] > 0.9)].sum() - 1) < 0.15)
    verif("normales dans le bon sens", (N[sol][:, 2] > 0).all())

    # 2. tribune : 5 rangs, giron 0,80, marche 0,30, 12 places de 0,50 m, allée au milieu
    def tribune(g=0.8, h=0.3, rangs=5):
        PN = [points((-3, -4, 0), ux, uy, 9, 12, 20000)]
        for k in range(rangs):
            PN += [points((4 + g * k, 0, h * k), -uz * 0 + uz, uy, h, 8, 9000), points((4 + g * k, 0, h * (k + 1)), ux, uy, g, 8, 1500)]
            PN[-2] = (PN[-2][0], np.tile([-1.0, 0, 0], (9000, 1)))
            for y in np.r_[np.arange(0.5, 3.4, 0.5), np.arange(5, 7.9, 0.5)]:
                q, _ = points((4.6 + g * k, y - 0.22, h * (k + 1) + 0.42), uz, uy, 0.38, 0.44, 500)
                PN.append((q, np.tile([-1.0, 0, 0], (500, 1))))
        return np.concatenate([a for a, _ in PN]), np.concatenate([b for _, b in PN])
    P, N = tribune()
    vrai = np.r_[np.arange(0.5, 3.4, 0.5), np.arange(5, 7.9, 0.5)]

    def rangee(c, k, R, r, lo, hi, z0, z1):           # jeux entre sièges, vus sur les photos
        ss = lo + np.arange(0, hi - lo, 0.01)
        if abs((c["x"][k] - 4 + 0.4) % 0.8 - 0.4) < 0.05:          # contremarche : unie
            return ss, rng.normal(0, 0.01, len(ss))
        w = ss * np.sign(c["u"][1])
        b = np.r_[vrai - 0.25, vrai + 0.25]
        return ss, np.exp(-(np.abs(w[:, None] - b).min(1) / 0.015) ** 2) * 0.1 + rng.normal(0, 0.01, len(ss))
    vraie, tribunes._rangee = tribunes._rangee, rangee

    class Vide:
        C = np.zeros((0, 3))
    r = dict(tribunes.DEFAUTS)
    T = tribunes.mesurer(Vide, P, N, np.eye(3), [], r)
    verif("une tribune", len(T) == 1, f"({len(T)})")
    if T:
        t = T[0]
        verif("marches", t["n"] == 5 and abs(t["g"] - 0.8) < 0.01 and abs(t["h"] - 0.3) < 0.01 and abs(t["z0"] - 0.3) < 0.03
              and abs(t["x0"] - 4) < 0.03, f"({t['n']} rangs, {t['g']:.3f} x {t['h']:.3f}, pied à {t['x0']:.2f})")
        y = [np.sort(np.array(p) * np.sign(t["u"][1])) for p in t["rangs"]]
        verif("sièges à leur place, allée libre", all(len(p) == 12 and np.abs(p - vrai).max() < 0.03 for p in y), f"({[len(p) for p in y]})")
        M = tribunes.maille(t, r)
        a = nettete.normales(*M[0][1:])
        verif("marches vers le haut", (a[0][np.abs(a[0][:, 2]) > 0.9][:, 2] > 0).all())
    tribunes._rangee = lambda *a: (vraie, rangee(*a)[0], rng.normal(0, 0.05, len(rangee(*a)[0])))[1:]
    verif("rangs sans sièges réguliers : rien", not tribunes.mesurer(Vide, P, N, np.eye(3), [], r))
    tribunes._rangee = vraie

    # 3. panier : planche à y = 0 face aux photos (y < 0), bras et socle derrière
    b = dict(ax=-uy, u=ux, x=0.0, w=0.3, bas=2.9, h=1.05, sol=0.0)
    S = [points((-0.6, 0, 2.9), ux, uz, 1.8, 1.05, 9000), points((-4, -6, 0), ux, uy, 8, 9, 20000)]
    for x in (0.05, 0.55):                            # bras : de (1,9 m, 0,9) à (0,2 m, 3,2)
        s = rng.uniform(0, 1, (4000, 1))
        e = rng.uniform(-0.06, 0.06, (4000, 1))
        S.append((np.c_[x + rng.choice([-0.05, 0.05], 4000), (1.9 - 1.7 * s + e)[:, 0], (0.9 + 2.3 * s)[:, 0]],
                  np.tile(ux, (4000, 1))))
    for sg, x in ((-1, -0.3), (1, 0.9)):
        q, _ = points((x, 1.3, 0), uy, uz, 1.6, 0.9, 3000)
        S.append((q, np.tile(ux * sg, (3000, 1))))
    S.append(points((-0.3, 1.3, 0.9), ux, uy, 1.2, 1.6, 3000))
    P, N = np.concatenate([a for a, _ in S]), np.concatenate([a for _, a in S])

    def photos(d, cercle):
        cams = []
        for i, (x, y) in enumerate([(-2, -5), (-1, -6), (0.5, -5.5), (1.5, -5), (2.5, -6), (0, -7)]):
            c = Cam(f"p{i}.png", (x, y, 2.3))
            im = np.full((c.h * 2, c.w * 2, 3), 110, np.uint8)

            def px(Q):
                u, v, _ = c.project(np.asarray(Q, float))
                return np.round(np.c_[u + 0.5, v + 0.5] * 2 * 16).astype(np.int32)
            pl = [(-0.6, 0, 2.9), (1.2, 0, 2.9), (1.2, 0, 3.95), (-0.6, 0, 3.95)]
            cv2.fillConvexPoly(im, px(pl), (225,) * 3, cv2.LINE_AA, 4)
            ci = [(0.03, 0, 3.075), (0.57, 0, 3.075), (0.57, 0, 3.475), (0.03, 0, 3.475)]
            cv2.polylines(im, [px(ci)], True, (30,) * 3, 12, cv2.LINE_AA, 4)
            if cercle:
                a = np.linspace(0, 2 * np.pi, 60)
                cv2.polylines(im, [px(np.c_[0.3 + 0.235 * np.cos(a), -0.375 + 0.235 * np.sin(a), np.full(60, 3.05)])],
                              True, (40, 60, 200), 6, cv2.LINE_AA, 4)
            im = cv2.resize(im, (c.w, c.h), interpolation=cv2.INTER_AREA).astype(float) + rng.normal(0, 2, (c.h, c.w, 1))
            cv2.imwrite(os.path.join(d, c.name), np.clip(im, 0, 255).astype(np.uint8))
            cams.append(c)
        return Photos(cams, Repere(), d)
    for cercle in (True, False):
        with tempfile.TemporaryDirectory() as d:
            B = paniers.chercher(photos(d, cercle), P, N, np.eye(3), 0.0)
        if not cercle:
            verif("planche sans cercle écartée", not B)
            continue
        verif("un panier", len(B) == 1, f"({len(B)})")
        if B:
            q = B[0]
            verif("planche à sa place", abs(q["w"] - 0.3) < 0.03 and abs(q["bas"] - b["bas"]) < 0.03 and abs(q["x"]) < 0.06,
                  f"({q['w']:.3f}, {q['bas']:.3f}, {q['x']:.3f})")
            s = q["support"]
            verif("deux bras et un socle", len(s["bras"]) == 2 and s["socle"] and abs(s["socle"][5] - 0.9) < 0.05)
            M = paniers.maille(q)
            vol = [np.einsum("ij,ij->", v[f[:, 0]] - v.mean(0), np.cross(v[f[:, 1]] - v.mean(0), v[f[:, 2]] - v.mean(0))) for _, v, f in M]
            verif("volumes fermés vers l'extérieur", min(vol) > 0)
    print("CONFORME" if ok else "NON CONFORME")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
