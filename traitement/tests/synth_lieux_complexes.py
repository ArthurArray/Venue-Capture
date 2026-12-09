"""Lieux complexes de synthèse (vcap ≥ 0.10.0, app ≥ 0.8.0), sans rendu photo.

Deux maillages « comme scannés » (repère salle : X en travers centré, Y en profondeur à
partir de 0, Z vers le haut, normales vers l'espace libre), pour vérifier que l'app et le
traitement ne supposent pas une boîte à 4 murs :

- « arene » : type Espace 3000 (Hyères). Terrain de basket 28 × 15 m, tribunes basses tout
  autour (allées à demi-marches = escaliers de dégagement), coursive derrière les tribunes
  latérales, tribunes hautes au-dessus, murs, toit plat à 14 m et arcs de charpente en
  lamellé-collé tous les 6 m.
- « zenith » : salle en éventail. Scène, fosse, gradin unique en arcs de cercle (20 rangs
  sur ± 65°), mur du fond en arc de cercle, murs obliques et mur de scène (7 parois dont
  une courbe), toit à 16 m et deux ponts.

    python tests/synth_lieux_complexes.py arene|zenith sortie.npz [bruit_m=0.005] [trous=0]

Le .npz contient V, F ; la vérité (dimensions de la boîte englobante, parois, trous percés)
est écrite à côté (…_verite.json).
"""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synth_propre import Maillage, escalier, sieges  # noqa: E402


def dans_polygone(P2, poly):
    poly = np.asarray(poly, float)
    x, y = P2[:, 0], P2[:, 1]
    ins = np.zeros(len(P2), bool)
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        c = ((yi > y) != (yj > y)) & (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi)
        ins ^= c
        j = i
    return ins


def plan_decoupe(m, poly, z, pas=0.5, vers_haut=True):
    """Sol (ou plafond) horizontal limité à un polygone (centres des triangles dedans)."""
    poly = np.asarray(poly, float)
    lo, hi = poly.min(0), poly.max(0)
    m2 = Maillage()
    a, b = (lo[0], lo[1], z), (hi[0], lo[1], z)
    c, d = (hi[0], hi[1], z), (lo[0], hi[1], z)
    if vers_haut:
        m2.quad(a, b, c, d, pas)
    else:
        m2.quad(a, d, c, b, pas)
    V, F = m2.fini()
    keep = dans_polygone(V[F].mean(1)[:, :2], poly)
    m.ajouter(V, F[keep])


def mur_segment(m, p0, p1, z0, z1, pas=0.5):
    """Mur vertical de p0 à p1 (2D) ; normale vers la gauche du sens p0 → p1."""
    a = (p0[0], p0[1], z0)
    b = (p1[0], p1[1], z0)
    m.quad(b, a, (p0[0], p0[1], z1), (p1[0], p1[1], z1), pas)


def arene():
    """Type Espace 3000 : terrain 28 × 15, tribunes basses tout autour, coursive, tribunes hautes."""
    m = Maillage()
    W, D, H = 44.0, 46.0, 14.0
    x0, x1 = -W / 2, W / 2
    yc = D / 2
    # enveloppe : sol (sauf sous les tribunes, jamais vu), toit, 4 murs
    sol = Maillage()
    sol.quad((x0, 0, 0), (x1, 0, 0), (x1, D, 0), (x0, D, 0), 0.5)
    Vs, Fs = sol.fini()
    Cs = Vs[Fs].mean(1)
    sous = ((np.abs(Cs[:, 0]) > 9.5) & (Cs[:, 1] > yc - 14.0) & (Cs[:, 1] < yc + 14.0)) | \
        ((np.abs(Cs[:, 0]) < 9.0) & (np.abs(Cs[:, 1] - yc) > 15.0) & (np.abs(Cs[:, 1] - yc) < 19.8))
    m.ajouter(Vs, Fs[~sous])
    m.quad((x0, 0, H), (x0, D, H), (x1, D, H), (x1, 0, H), 0.5)
    m.quad((x0, 0, 0), (x0, D, 0), (x0, D, H), (x0, 0, H), 0.5)
    m.quad((x1, 0, 0), (x1, 0, H), (x1, D, H), (x1, D, 0), 0.5)
    m.quad((x0, 0, 0), (x0, 0, H), (x1, 0, H), (x1, 0, 0), 0.5)
    m.quad((x0, D, 0), (x1, D, 0), (x1, D, H), (x0, D, H), 0.5)
    ver = dict(type="arene", dims=dict(width=W, height=H, depth=D), terrain=[-7.5, yc - 14, 7.5, yc + 14],
               gradins=[], coursives=[], niveaux_z=[0.0, 3.4])
    # tribunes basses latérales (x+ et x-) : 6 rangs, de x = 9,5 à 14,3, allées tous les ~9 m
    allees = [(yc - 4.7, yc - 3.5), (yc + 3.5, yc + 4.7)]
    for sens in (1, -1):
        ang = 0.0 if sens > 0 else 180.0
        s0, s1 = (yc - 14.0, yc + 14.0) if sens > 0 else (-(yc + 14.0), -(yc - 14.0))
        al = allees[0] if sens > 0 else (-allees[0][1], -allees[0][0])
        r, P = escalier(m, (9.5 * sens, 0.0), ang, 0.0, 0.8, 0.4, 1.0, 6, s0, s1, 0.0, allee=al)
        sieges(m, P, r, s0, s1, allee=al)
        ver["gradins"].append(dict(nom=f"bas {'est' if sens > 0 else 'ouest'}", rangs=6, giron_m=0.8,
                                   contremarche_m=0.4, premier_rang_m=1.0))
        # coursive : dalle à 3,4 m de x = 14,3 à 16,8 (dessus + nez), sous elle un mur plein
        xa, xb = sorted((14.3 * sens, 16.8 * sens))
        m.boite((xa, yc - 14.0, 0.0), (xb, yc + 14.0, 3.4), faces=("z+", "y-", "y+"))
        ver["coursives"].append(dict(z_m=3.4, x=[xa, xb]))
        # tribune haute : 6 rangs au-dessus de la coursive, jusqu'au mur
        r2, P2 = escalier(m, (16.8 * sens, 0.0), ang, 0.0, 0.8, 0.45, 4.0, 6, s0, s1, 3.4)
        sieges(m, P2, r2, s0, s1)
        ver["gradins"].append(dict(nom=f"haut {'est' if sens > 0 else 'ouest'}", rangs=6, giron_m=0.8,
                                   contremarche_m=0.45, premier_rang_m=4.0))
    # tribunes basses des virages (y- et y+) : 6 rangs, sans tribune haute
    for sens in (1, -1):
        ang = -90.0 if sens < 0 else 90.0
        oy = (yc + 15.0) if sens > 0 else (yc - 15.0)
        s0, s1 = -9.0, 9.0
        r, P = escalier(m, (0.0, oy), ang, 0.0, 0.8, 0.4, 1.0, 6, s0, s1, 0.0, allee=(-0.6, 0.6))
        sieges(m, P, r, s0, s1, allee=(-0.6, 0.6))
        ver["gradins"].append(dict(nom=f"virage {'nord' if sens > 0 else 'sud'}", rangs=6, giron_m=0.8,
                                   contremarche_m=0.4, premier_rang_m=1.0))
    # charpente : arcs en lamellé-collé en travers, tous les 6 m (dessous à 12,8 m)
    for y in np.arange(5.0, D - 4.0, 6.0):
        m.boite((x0, y - 0.12, 12.8), (x1, y + 0.12, H), faces=("y-", "y+", "z-"), pas=0.25)
    # panier de basket et tables de marque (petits volumes sur le terrain)
    for y in (yc - 14.0, yc + 14.0):
        m.boite((-0.6, y - 0.3, 0.0), (0.6, y + 0.3, 3.0), faces=("x-", "x+", "y-", "y+", "z+"), pas=0.15)
    m.boite((-8.7, yc - 3.0, 0.0), (-7.9, yc + 3.0, 0.8))
    return m, ver


def zenith():
    """Salle en éventail : 7 parois dont une en arc, gradin unique en arcs de cercle."""
    m = Maillage()
    H = 16.0
    O = np.array([0.0, 8.0])          # foyer de l'éventail (devant de scène)
    a_max = math.radians(65.0)
    R_fond = 33.5
    # contour : mur de scène (y = 0), deux murs de scène en retour, deux murs obliques, arc du fond
    arc = [O + R_fond * np.array([math.sin(a), math.cos(a)]) for a in np.linspace(-a_max, a_max, 53)]
    poly = [np.array([-14.0, 0.0]), np.array([14.0, 0.0]), np.array([14.0, 6.0]),
            np.array([arc[-1][0], O[1] + 2.0])] + arc[::-1] + [np.array([arc[0][0], O[1] + 2.0]),
                                                              np.array([-14.0, 6.0])]
    poly = np.array(poly)
    # sol, sauf sous le gradin (jamais vu)
    sol = Maillage()
    plan_decoupe(sol, poly, 0.0, 0.5, vers_haut=True)
    Vs, Fs = sol.fini()
    Cs = Vs[Fs].mean(1)[:, :2] - O
    rr = np.linalg.norm(Cs, axis=1)
    sous = (rr > 14.0) & (np.abs(np.arctan2(Cs[:, 0], Cs[:, 1])) < a_max)
    m.ajouter(Vs, Fs[~sous])
    plan_decoupe(m, poly, H, 0.5, vers_haut=False)
    # parois, parcourues dans le sens direct : la normale (gauche) regarde vers l'intérieur
    n = len(poly)
    for i in range(n):
        mur_segment(m, poly[i], poly[(i + 1) % n], 0.0, H, 0.5)
    # scène
    m.boite((-12.0, 0.0, 0.0), (12.0, 8.0, 1.6), faces=("x-", "x+", "y+", "z+"))
    # gradin en éventail : rang k = couronne r ∈ [r_k, r_k + giron] à z_k
    giron, cm, z1, r0, nr = 0.9, 0.45, 0.6, 14.0, 20
    nseg = 90
    angs = np.linspace(-a_max, a_max, nseg + 1)

    def pt(r, a, z):
        return (O[0] + r * math.sin(a), O[1] + r * math.cos(a), z)

    zprev = 0.0
    for k in range(nr):
        ra, rb, z = r0 + k * giron, r0 + (k + 1) * giron, z1 + k * cm
        for i in range(nseg):
            a, b = angs[i], angs[i + 1]
            m.ajouter([pt(ra, a, zprev), pt(ra, b, zprev), pt(ra, b, z), pt(ra, a, z)], [[0, 1, 2], [0, 2, 3]])  # contremarche
            m.ajouter([pt(ra, a, z), pt(ra, b, z), pt(rb, b, z), pt(rb, a, z)], [[0, 1, 2], [0, 2, 3]])          # giron
        # joues aux deux bouts
        for a, sg in ((-a_max, 1), (a_max, -1)):
            q = [pt(ra, a, 0), pt(rb, a, 0), pt(rb, a, z), pt(ra, a, z)]
            m.ajouter(q, [[0, 1, 2], [0, 2, 3]] if sg > 0 else [[0, 2, 1], [0, 3, 2]])
        zprev = z
    # fond du gradin jusqu'au mur courbe (palier haut)
    rt = r0 + nr * giron
    for i in range(nseg):
        a, b = angs[i], angs[i + 1]
        m.ajouter([pt(rt, a, zprev), pt(rt, b, zprev), pt(R_fond, b, zprev), pt(R_fond, a, zprev)], [[0, 1, 2], [0, 2, 3]])
    # deux ponts au-dessus de la fosse
    for y in (12.0, 18.0):
        m.boite((-10.0, y - 0.2, 12.0), (10.0, y + 0.2, 12.4), faces=("x-", "x+", "y-", "y+", "z-", "z+"), pas=0.2)
    lo, hi = poly.min(0), poly.max(0)
    ver = dict(type="zenith", dims=dict(width=float(hi[0] - lo[0]), height=H, depth=float(hi[1] - lo[1])),
               parois=len(poly), arc_rayon_m=R_fond, foyer=O.tolist(), gradin=dict(rangs=nr, giron_m=giron,
                                                                                  contremarche_m=cm, premier_rang_m=z1,
                                                                                  angle_deg=130))
    return m, ver


def construire(nom, bruit=0.005, trous=0, graine=1):
    """Maillage (repère salle) et vérité. trous : boules de 0,8 à 1,6 m retirées, hors sol."""
    rng = np.random.default_rng(graine)
    m, ver = {"arene": arene, "zenith": zenith}[nom]()
    V, F = m.fini()
    # repère salle : X centré, Y à partir de 0 (déjà le cas ; on s'en assure)
    V = V - np.array([(V[:, 0].min() + V[:, 0].max()) / 2, V[:, 1].min(), 0.0])
    ver["trous"] = []
    if trous:
        C = V[F].mean(1)
        garde = np.ones(len(F), bool)
        cand = np.nonzero(C[:, 2] > 0.5)[0]
        for _ in range(trous):
            c = C[cand[rng.integers(len(cand))]]
            r = rng.uniform(0.8, 1.6)
            garde &= np.linalg.norm(C - c, axis=1) > r
            ver["trous"].append(dict(centre=c.round(3).tolist(), rayon_m=round(r, 2)))
        F = F[garde]
    V = V + rng.normal(0, bruit, V.shape)
    return V, F, ver


if __name__ == "__main__":
    nom, out = sys.argv[1], sys.argv[2]
    bruit = float(sys.argv[3]) if len(sys.argv) > 3 else 0.005
    trous = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    V, F, ver = construire(nom, bruit, trous)
    np.savez(out, V=V, F=F)
    with open(out.replace(".npz", "") + "_verite.json", "w", encoding="utf-8") as f:
        json.dump(ver, f, indent=1, ensure_ascii=False)
    print(nom, len(V), "sommets", len(F), "faces", ver["dims"])
