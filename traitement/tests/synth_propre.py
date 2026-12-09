"""Salle d'essai type arène pour le modèle propre (ledcap ≥ 0.7.0), sans rendu photo.

Construit directement un maillage « comme scanné » (repère salle, Z haut, normales vers
l'espace libre) avec sa vérité terrain : gradins droits avec sièges et allée à demi-marches,
bloc de coin tourné de 30°, coursive en surplomb et gradin haut, scène, régie, piliers,
IPN sous le plafond et pont suspendu. Bruit de mesure et trous (zones non scannées) réglables.

    python tests/synth_propre.py sortie.npz [bruit_m=0.005] [trous=40]

Le .npz contient V, F ; la vérité est écrite à côté (…_verite.json).
"""
import json
import math
import sys

import numpy as np

W, D, H = 30.0, 40.0, 12.0


class Maillage:
    def __init__(self):
        self.V, self.F = [], []
        self.n = 0

    def quad(self, a, b, c, d, pas=0.25):
        """Rectangle a-b-c-d (sens direct vu depuis l'espace libre), subdivisé à ~pas."""
        a, b, c, d = map(np.asarray, (a, b, c, d))
        nu = max(1, int(math.ceil(np.linalg.norm(b - a) / pas)))
        nv = max(1, int(math.ceil(np.linalg.norm(d - a) / pas)))
        u = np.linspace(0, 1, nu + 1)
        v = np.linspace(0, 1, nv + 1)
        uu, vv = np.meshgrid(u, v)
        uu, vv = uu.ravel()[:, None], vv.ravel()[:, None]
        P = (1 - uu) * (1 - vv) * a + uu * (1 - vv) * b + uu * vv * c + (1 - uu) * vv * d
        idx = np.arange((nu + 1) * (nv + 1)).reshape(nv + 1, nu + 1)
        i0, i1, i2, i3 = idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]
        T = np.concatenate([np.stack([i0, i1, i2], -1).reshape(-1, 3), np.stack([i0, i2, i3], -1).reshape(-1, 3)])
        self.V.append(P)
        self.F.append(T + self.n)
        self.n += len(P)

    def boite(self, lo, hi, faces=("x-", "x+", "y-", "y+", "z+"), pas=0.25):
        """Boîte pleine vue de l'extérieur (sans le dessous par défaut)."""
        x0, y0, z0 = lo
        x1, y1, z1 = hi
        if "z+" in faces:
            self.quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), pas)
        if "z-" in faces:
            self.quad((x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0), pas)
        if "x-" in faces:
            self.quad((x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), pas)
        if "x+" in faces:
            self.quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1), pas)
        if "y-" in faces:
            self.quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), pas)
        if "y+" in faces:
            self.quad((x0, y1, z0), (x0, y1, z1), (x1, y1, z1), (x1, y1, z0), pas)

    def ajouter(self, V, F):
        self.V.append(np.asarray(V, float))
        self.F.append(np.asarray(F) + self.n)
        self.n += len(V)

    def fini(self):
        return np.concatenate(self.V), np.concatenate(self.F)


def escalier(m, origine, angle_deg, t0, giron, hauteur, premier, n, s0, s1, base, pas=0.25,
             cotes=True, allee=None):
    """Gradin en repère local (t vers le haut des rangs, s en travers), posé sur z=base.
    Rang k : t ∈ [t0 + k·giron, t0 + (k+1)·giron], dessus à premier + k·hauteur.
    allee=(sa, sb) : bande en demi-marches (deux marches par rang), sans sièges."""
    a = math.radians(angle_deg)
    u = np.array([math.cos(a), math.sin(a), 0.0])
    v = np.array([-math.sin(a), math.cos(a), 0.0])
    o = np.array([origine[0], origine[1], 0.0])

    def P(t, s, z):
        return o + t * u + s * v + np.array([0, 0, z])

    def bande(sa, sb, marches):
        # marches : liste (t_debut, t_fin, z)
        zprev = base
        for ta, tb, z in marches:
            m.quad(P(ta, sa, zprev), P(ta, sa, z), P(ta, sb, z), P(ta, sb, zprev), pas)   # contremarche
            m.quad(P(ta, sa, z), P(tb, sa, z), P(tb, sb, z), P(ta, sb, z), pas)           # giron
            zprev = z

    rangs = [(t0 + k * giron, t0 + (k + 1) * giron, premier + k * hauteur) for k in range(n)]
    demi = []
    for ta, tb, z in rangs:
        tm = (ta + tb) / 2
        demi += [(ta, tm, z - hauteur / 2), (tm, tb, z)]
    if allee:
        sa, sb = allee
        bande(s0, sa, rangs)
        bande(sa, sb, demi)
        bande(sb, s1, rangs)
    else:
        bande(s0, s1, rangs)
    if cotes:
        for ta, tb, z in rangs:
            m.quad(P(ta, s0, base), P(tb, s0, base), P(tb, s0, z), P(ta, s0, z), pas)
            m.quad(P(ta, s1, base), P(ta, s1, z), P(tb, s1, z), P(tb, s1, base), pas)
    return rangs, P


def sieges(m, P, rangs, s0, s1, allee=None, ecart=0.5, profondeur=0.45, hauteur=0.42, dossier=0.85):
    for ta, tb, z in rangs:
        s = s0 + 0.05
        while s + 0.45 <= s1:
            if allee and s + 0.45 > allee[0] - 0.05 and s < allee[1] + 0.05:
                s += ecart
                continue
            tA, tB = tb - profondeur - 0.05, tb - 0.05
            # assise
            m.ajouter([P(tA, s, z + hauteur), P(tB, s, z + hauteur), P(tB, s + 0.45, z + hauteur), P(tA, s + 0.45, z + hauteur)],
                      [[0, 1, 2], [0, 2, 3]])
            # devant de l'assise
            m.ajouter([P(tA, s, z), P(tA, s + 0.45, z), P(tA, s + 0.45, z + hauteur), P(tA, s, z + hauteur)],
                      [[0, 2, 1], [0, 3, 2]])
            # dossier (face avant)
            m.ajouter([P(tB, s, z + hauteur), P(tB, s + 0.45, z + hauteur), P(tB, s + 0.45, z + dossier), P(tB, s, z + dossier)],
                      [[0, 2, 1], [0, 3, 2]])
            s += ecart


def construire(bruit=0.005, trous=40, graine=1):
    rng = np.random.default_rng(graine)
    m = Maillage()
    x0, x1 = -W / 2, W / 2
    # enveloppe
    m.quad((x0, 0, 0), (x1, 0, 0), (x1, D, 0), (x0, D, 0), 0.5)                 # sol
    m.quad((x0, 0, H), (x0, D, H), (x1, D, H), (x1, 0, H), 0.5)                 # plafond
    m.quad((x0, 0, 0), (x0, D, 0), (x0, D, H), (x0, 0, H), 0.5)                 # mur gauche
    m.quad((x1, 0, 0), (x1, 0, H), (x1, D, H), (x1, D, 0), 0.5)                 # mur droit
    m.quad((x0, 0, 0), (x0, 0, H), (x1, 0, H), (x1, 0, 0), 0.5)                 # mur entrée
    m.quad((x0, D, 0), (x1, D, 0), (x1, D, H), (x0, D, H), 0.5)                 # mur fond
    verite = dict(dims=[W, H, D], gradins=[], plateformes=[], poutres=[])
    # A : gradin bas le long du mur droit, monte vers +x, sièges, allée à demi-marches
    rA, PA = escalier(m, (7.0, 0.0), 0.0, 0.0, 0.8, 0.4, 1.0, 10, 8.0, 32.0, 0.0, allee=(19.4, 20.6))
    sieges(m, PA, rA, 8.0, 32.0, allee=(19.4, 20.6))
    verite["gradins"].append(dict(nom="A", direction_deg=0.0, rangs=10, giron_m=0.8, contremarche_m=0.4,
                                  premier_rang_m=1.0, base_m=0.0, premier_nez=[7.0, None],
                                  largeur_m=24.0, allee=[19.4, 20.6], sieges=True))
    # B : bloc de coin tourné (sans sièges) : monte vers 150° (vers le coin x-, y+)
    ang = 150.0
    oB = np.array([-7.0, 31.0])
    rB, PB = escalier(m, oB, ang, 0.0, 0.85, 0.45, 0.45, 6, -2.5, 2.5, 0.0)
    verite["gradins"].append(dict(nom="B", direction_deg=ang, rangs=6, giron_m=0.85, contremarche_m=0.45,
                                  premier_rang_m=0.45, base_m=0.0, largeur_m=5.0, sieges=False))
    # coursive en surplomb (dalle de 0,3 m, dessous visible) côté gauche, et gradin haut C dessus
    m.boite((-11.0, 5.0, 3.7), (-9.0, 28.0, 4.0), faces=("x+", "y-", "y+", "z+", "z-"))
    m.boite((-15.0, 5.0, 3.7), (-11.0, 28.0, 4.0), faces=("y-", "y+", "z-"))   # dalle sous le gradin haut
    verite["plateformes"].append(dict(nom="coursive", haut_m=4.0, bas_m=3.7, emprise=[-11.0, 5.0, -9.0, 28.0]))
    rC, PC = escalier(m, (-11.0, 0.0), 180.0, 0.0, 0.8, 0.4, 4.4, 5, -28.0, -5.0, 4.0)
    sieges(m, PC, rC, -28.0, -5.0)
    verite["gradins"].append(dict(nom="C", direction_deg=180.0, rangs=5, giron_m=0.8, contremarche_m=0.4,
                                  premier_rang_m=4.4, base_m=4.0, largeur_m=23.0, sieges=True))
    # scène et régie
    m.boite((-6.0, 34.0, 0.0), (2.0, 40.0, 1.2))
    verite["plateformes"].append(dict(nom="scène", haut_m=1.2, bas_m=0.0, emprise=[-6.0, 34.0, 2.0, 40.0]))
    m.boite((-2.0, 4.0, 0.0), (1.0, 6.0, 1.1))
    verite["plateformes"].append(dict(nom="régie", haut_m=1.1, bas_m=0.0, emprise=[-2.0, 4.0, 1.0, 6.0]))
    # piliers
    for y in (15.0, 25.0):
        m.boite((-6.2, y - 0.2, 0.0), (-5.8, y + 0.2, H), faces=("x-", "x+", "y-", "y+"))
    # IPN 300 en travers (semelle 15 cm), dessous à H - 0.3
    for y in (10.0, 20.0, 30.0):
        m.boite((x0, y - 0.075, H - 0.30), (x1, y + 0.075, H - 0.285), faces=("y-", "y+", "z-"), pas=0.25)
        m.boite((x0, y - 0.006, H - 0.285), (x1, y + 0.006, H - 0.015), faces=("y-", "y+"), pas=0.25)
        verite["poutres"].append(dict(axe="x", position_m=y, dessous_m=H - 0.30, largeur_m=0.15))
    # pont 30 x 30 dans l'axe, dessous à 10 m
    m.boite((-0.15, 6.0, 10.0), (0.15, 34.0, 10.3), faces=("x-", "x+", "y-", "y+", "z-", "z+"), pas=0.15)
    verite["poutres"].append(dict(axe="y", position_m=0.0, dessous_m=10.0, largeur_m=0.3))
    V, F = m.fini()
    # trous : zones non scannées (boules de 0,4 à 1,2 m), sauf le sol entier
    if trous:
        C = V[F].mean(1)
        garde = np.ones(len(F), bool)
        for _ in range(trous):
            c = C[rng.integers(len(C))]
            r = rng.uniform(0.4, 1.2)
            garde &= np.linalg.norm(C - c, axis=1) > r
        F = F[garde]
    V = V + rng.normal(0, bruit, V.shape)
    return V, F, verite


if __name__ == "__main__":
    out = sys.argv[1]
    bruit = float(sys.argv[2]) if len(sys.argv) > 2 else 0.005
    trous = int(sys.argv[3]) if len(sys.argv) > 3 else 40
    V, F, verite = construire(bruit, trous)
    np.savez(out, V=V, F=F)
    with open(out.replace(".npz", "") + "_verite.json", "w", encoding="utf-8") as f:
        json.dump(verite, f, indent=1, ensure_ascii=False)
    print(len(V), "sommets", len(F), "faces")
