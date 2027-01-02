"""Grilles, barrières et garde-corps (vcap ≥ 0.21.0) : barreaux et fils mesurés sur les photos.

La stéréo ne reconstruit pas un fil de 5 mm : autour de lui, chaque photo voit surtout le fond, à
une autre place selon le point de vue. Mais le fil lui-même est net sur chaque photo. On cherche
donc des plans verticaux posés sur un sol, où les traits verticaux de plusieurs photos tombent
exactement au même endroit ; ailleurs, ils se brouillent. Sur un tel plan, chaque barreau est
ensuite mesuré (place, largeur, longueur) et n'est gardé que si assez de photos le confirment.

1. redresser : chaque photo, vue comme par un appareil d'aplomb, réduite à ses traits verticaux ;
2. balayer : accord entre photos, plan par plan ; suivre : le même plan prolongé et affiné ;
3. lire : barreaux verticaux et horizontaux d'un plan, avec leurs bouts ;
4. maille : le tout en volumes.
"""
import json
import os
import shutil
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

PV = 8                  # une ligne gardée sur PV dans les photos redressées
PAS = 0.005             # échantillonnage le long d'un plan (m)
FENETRE = 1.5           # longueur jugée d'un coup (m)

DEFAUTS = dict(
    actif=True,
    distance_max_m=6.0,          # photos plus loin : un fil de 5 mm y fait moins d'un pixel
    photos_min=4,                # photos qui doivent s'accorder
    photos_max=16,
    bande_bas_m=0.12, bande_haut_m=1.0,   # hauteur jugée au-dessus du sol
    accord_min=0.35,             # accord moyen entre photos (0 : hasard, 1 : identiques)
    plein_max=0.5,               # part du plan déjà couverte par le scan : au-delà, c'est une surface pleine
    longueur_min_m=0.9,
    hauteur_max_m=2.6,
    pas_min_m=0.025, pas_max_m=0.2,       # écart entre deux barreaux
    regularite_min=0.45,         # netteté du pas (fausses pistes de l'essai : 0,34 au plus ; barrières : 0,6 à 0,85)
    continu_max=0.5,             # trait horizontal qui continue hors de la grille : décor
    largeurs_mm=[4, 6, 8, 12, 16, 22, 30, 40, 50, 60],
)


# ---------------------------------------------------------------------------
# 1. Photos redressées
# ---------------------------------------------------------------------------

class Redressee:
    """Photo vue par un appareil horizontal au même endroit : tout objet vertical y est une colonne.
    R, M : sommes cumulées, de haut en bas, des traits verticaux et des pixels valables."""

    def __init__(self, C, avant, droite, f, W, t1, R, M):
        self.C, self.avant, self.droite, self.f, self.W, self.t1, self.R, self.M = C, avant, droite, f, W, t1, R, M

    def lire(self, P, z0, z1):
        """Trait vertical moyen entre z0 et z1 aux points P (..., 2) du plan -> valeur, valable ?"""
        d = P - self.C[:2]
        z = d @ self.avant[:2]
        zs = np.maximum(z, 0.05)
        u = d @ self.droite[:2] / zs * self.f + self.W / 2
        va = (self.t1 - (z1 - self.C[2]) / zs) * self.f / PV
        vb = (self.t1 - (z0 - self.C[2]) / zs) * self.f / PV
        n = self.R.shape[0] - 1
        ia, ib = np.clip(np.rint(va), 0, n).astype(np.int64), np.clip(np.rint(vb), 0, n).astype(np.int64)
        ok = (z > 0.4) & (u > 1) & (u < self.W - 2) & (ib - ia >= 2)
        if ok.mean(-1).max() <= 0.9:           # hors de la photo : inutile de la lire
            return np.zeros(ok.shape, np.float32), np.zeros_like(ok)
        u0 = np.clip(np.floor(u), 0, self.W - 2).astype(np.int64)
        w = (u - u0).astype(np.float32)
        a, b = ia * self.W + u0, ib * self.W + u0

        def g(A):
            A = A.ravel()
            return (A.take(b) - A.take(a)) * (1 - w) + (A.take(b + 1) - A.take(a + 1)) * w
        m = g(self.M)
        ok &= m > 0.5 * (vb - va)
        return np.where(ok, g(self.R) / np.maximum(m, 1), 0).astype(np.float32), ok


def traits(g, axe=1):
    """Force des traits fins (clairs ou sombres) perpendiculaires à l'axe ; un simple bord compte peu."""
    g = g if axe == 1 else g.T
    R = np.zeros_like(g)
    for s in (1.0, 2.0, 4.0):
        b = cv2.GaussianBlur(g, (0, 0), sigmaX=s, sigmaY=0.1)
        k = int(round(2.2 * s))
        r, bord = np.zeros_like(g), np.zeros_like(g)
        r[:, k:-k] = b[:, k:-k] - (b[:, 2 * k:] + b[:, :-2 * k]) / 2
        bord[:, k:-k] = np.abs(b[:, 2 * k:] - b[:, :-2 * k]) / 2
        R = np.maximum(R, np.maximum(np.abs(r) - bord, 0))
    return R if axe == 1 else R.T


def redresser(photos, q):
    c, a = photos.cams[q], photos.axe[q]
    if abs(a[2]) > 0.62:                   # visée à plus de 38° : presque pas de barrière dedans
        return None
    cap, pente = np.arctan2(a[1], a[0]), np.arcsin(a[2])
    avant = np.array([np.cos(cap), np.sin(cap), 0])
    droite = np.array([avant[1], -avant[0], 0])
    demi = np.arctan(c.h / 2 / c.f)
    t0, t1 = np.tan(max(pente - demi, -1.2)), np.tan(min(pente + demi, 1.2))
    W, H = int(1.05 * c.w), int((t1 - t0) * c.f)
    U, V = np.meshgrid((np.arange(W) - W / 2) / c.f, t1 - np.arange(H) / c.f)
    X = (avant + U[..., None] * droite + V[..., None] * np.array([0, 0, 1.0])) @ photos.frame.A @ c.R.T
    z = X[..., 2]
    zs = np.maximum(z, 1e-3)
    x, y = X[..., 0] / zs, X[..., 1] / zs
    r2 = x * x + y * y
    k = 1 + c.k * r2 + c.k2 * r2 * r2
    mx, my = (c.f * x * k + c.cx - 0.5).astype(np.float32), (c.f * y * k + c.cy - 0.5).astype(np.float32)
    ok = (z > 0.05) & (mx > 3) & (my > 3) & (mx < c.w - 4) & (my < c.h - 4)
    g = cv2.cvtColor(photos.originale(q), cv2.COLOR_BGR2GRAY)
    if g.shape[1] != c.w:
        g = cv2.resize(g, (c.w, c.h), interpolation=cv2.INTER_AREA)
    g = np.log(cv2.remap(g, mx, my, cv2.INTER_LINEAR).astype(np.float32) + 8.0)
    # moyenne sur 25 px de haut : un trait vertical reste, le grain du mur s'efface
    R = np.minimum(traits(cv2.boxFilter(g, -1, (1, 25))), 0.15)
    ok = cv2.erode(ok.astype(np.uint8), np.ones((27, 11), np.uint8)) > 0
    R[~ok] = 0
    zero = np.zeros((1, W), np.float32)
    return (avant, droite, float(c.f), W, float(t1), np.cumsum(np.r_[zero, R[::PV]], 0, dtype=np.float32),
            np.cumsum(np.r_[zero, ok[::PV].astype(np.float32)], 0, dtype=np.float32))


_G = {}                 # données partagées entre les fils d'exécution


def _redresser(q):
    r = redresser(_G["photos"], q)
    if r is None:
        return None
    for nom, A in (("R", r[5]), ("M", r[6])):       # sur disque : 5 Mo par photo
        np.save(os.path.join(_G["tmp"], f"{q}_{nom}.npy"), A)
    return r[:5]


def redressees(photos, tmp, carte):
    _G.update(photos=photos, tmp=tmp)
    os.makedirs(tmp, exist_ok=True)
    out = []
    for q, r in enumerate(carte(_redresser, range(len(photos.cams)))):
        out.append(None if r is None else Redressee(photos.C[q], *r, *(
            np.asarray(np.load(os.path.join(tmp, f"{q}_{n}.npy"), mmap_mode="r")) for n in "RM")))
    return out


# ---------------------------------------------------------------------------
# 2. Recherche des plans
# ---------------------------------------------------------------------------

def _choisir(R, m, nh, r):
    """Photos proches et pas trop en biais d'un plan passant par m, les plus proches d'abord."""
    C = _G["C"]
    d = np.linalg.norm(C[:, :2] - m, axis=1)
    inc = np.abs((C[:, :2] - m) @ nh) / np.maximum(d, 1e-6)
    q = np.nonzero((d > 0.7) & (d < r["distance_max_m"]) & (inc > 0.4))[0]
    return [k for k in q[np.argsort(d[q])] if R[k] is not None]


def accord(R, ang, s0, rhos, z0, z1, r, flou, L=FENETRE, pas=PAS):
    """Accord des traits verticaux entre photos, pour chaque plan parallèle rho -> (accord, photos)."""
    u = np.array([np.cos(ang), np.sin(ang)])
    nh = np.array([-u[1], u[0]])
    s = s0 + np.arange(0, L, pas)
    P = s[None, :, None] * u + np.asarray(rhos)[:, None, None] * nh
    n, T = np.zeros(len(P)), np.zeros(P.shape[:2], np.float32)
    for q in _choisir(R, P.mean((0, 1)), nh, r):
        # côté unique pour chaque plan : de l'autre côté, la photo voit la même grille, donc on garde tout
        v, ok = R[q].lire(P, z0, z1)
        bon = (ok.mean(1) > 0.9) & (n < r["photos_max"])
        if not bon.any():
            continue
        v = cv2.GaussianBlur(v, (0, 0), sigmaX=flou, sigmaY=0.01)
        v = v - cv2.GaussianBlur(v, (0, 0), sigmaX=0.06 / pas, sigmaY=0.01)
        k = np.linalg.norm(v, axis=1)
        bon &= k > 1e-3
        T[bon] += v[bon] / k[bon, None]
        n += bon
    sc = np.where(n >= 2, ((T * T).sum(1) - n) / np.maximum(n * (n - 1), 1), 0)
    return np.where(n >= r["photos_min"], sc, 0), n.astype(int)


def orientations(scan):
    """Directions horizontales des murs et des objets du scan (radians, modulo pi)."""
    N = scan[1]
    v = np.abs(N[:, 2]) < 0.15
    a = np.degrees(np.arctan2(N[v, 1], N[v, 0]) + np.pi / 2) % 180
    h = np.bincount(np.rint(a).astype(int) % 180, minlength=180).astype(float)
    h = h + np.roll(h, 1) + np.roll(h, -1)
    out = []
    for k in np.argsort(-h):
        if h[k] < 0.06 * h.max() or len(out) >= 6:
            break
        if all(min(abs(k - o), 180 - abs(k - o)) > 4 for o in out):
            out.append(int(k))
    return [np.radians(k) for k in out]


class Sols:
    """Hauteurs de sol (terrain, coursive, scène) par carré de 50 cm, lues sur le scan."""

    def __init__(self, scan, c=0.5):
        P = scan[0][scan[1][:, 2] > 0.9]
        self.c, self.d = c, {}
        k = np.floor(P[:, :2] / c).astype(int)
        o = np.lexsort((P[:, 2], k[:, 1], k[:, 0]))
        k, z = k[o], P[o, 2]
        cut = np.nonzero(np.any(np.diff(k, axis=0) != 0, axis=1))[0] + 1
        for a, b in zip(np.r_[0, cut], np.r_[cut, len(z)]):
            if b - a < 5:
                continue
            q = np.split(z[a:b], np.nonzero(np.diff(z[a:b]) > 0.15)[0] + 1)
            self.d[tuple(k[a])] = [float(np.median(x)) for x in q if len(x) >= max(4, 0.15 * (b - a))]

    def lire(self, P):
        """Niveaux de sol autour des points P (n, 2), regroupés à 10 cm près."""
        z = []
        for k in {tuple(x) for x in np.floor(P / self.c).astype(int).tolist()}:
            z += self.d.get(k, [])
        z.sort()
        out = []
        for x in z:
            if not out or x - out[-1][-1] > 0.1:
                out.append([x])
            else:
                out[-1].append(x)
        return [float(np.median(x)) for x in out]


def _tuile(a):
    ang, s0, r0, z = a
    r = _G["r"]
    rhos = np.arange(r0, r0 + 1.0, 0.02)
    sc, n = accord(_G["R"], ang, s0, rhos, z + r["bande_bas_m"], z + r["bande_haut_m"], r, 1.2, pas=2 * PAS)
    k = int(sc.argmax())
    if sc[k] < 0.6 * r["accord_min"]:
        return None
    rhos = np.arange(rhos[k] - 0.03, rhos[k] + 0.0301, 0.005)       # au plus près
    sc, n = accord(_G["R"], ang, s0, rhos, z + r["bande_bas_m"], z + r["bande_haut_m"], r, 1.2)
    k = int(sc.argmax())
    return (float(sc[k]), float(rhos[k]), int(n[k]), ang, s0, z) if sc[k] >= r["accord_min"] else None


def balayer(scan, sols, r, carte):
    """Fenêtres de 1,5 m où les photos s'accordent : [(accord, rho, photos, angle, s0, sol)]."""
    lo, hi = np.percentile(scan[0][:, :2], [0.5, 99.5], axis=0)
    C = _G["C"][:, :2]
    T = []
    for ang in orientations(scan):
        u = np.array([np.cos(ang), np.sin(ang)])
        nh = np.array([-u[1], u[0]])
        K = np.array([[x, y] for x in (lo[0], hi[0]) for y in (lo[1], hi[1])])
        for r0 in np.arange((K @ nh).min(), (K @ nh).max(), 0.96):
            for s0 in np.arange((K @ u).min(), (K @ u).max(), FENETRE / 2):
                m = (s0 + FENETRE / 2) * u + (r0 + 0.5) * nh
                if np.any(m < lo - 0.5) or np.any(m > hi + 0.5):
                    continue
                if (np.linalg.norm(C - m, axis=1) < r["distance_max_m"]).sum() < r["photos_min"]:
                    continue
                g = m + (np.linspace(-0.7, 0.7, 4)[:, None, None] * u + np.linspace(-0.45, 0.45, 3)[:, None] * nh)
                T += [(ang, s0, r0, z) for z in sols.lire(g.reshape(-1, 2))]
    return [x for x in carte(_tuile, T) if x], len(T)


class Plan:
    """Plan vertical : point a + s u, au-dessus du sol z0."""

    def __init__(self, ang, rho, z0, s0, s1, accord=0.0, photos=0):
        self.ang, self.rho, self.z0, self.s0, self.s1 = float(ang), float(rho), float(z0), float(s0), float(s1)
        self.accord, self.photos = float(accord), int(photos)
        self.u = np.array([np.cos(ang), np.sin(ang)])
        self.nh = np.array([-self.u[1], self.u[0]])

    def point(self, s, z, d=0.0):
        s, z, d = np.broadcast_arrays(*(np.asarray(x, float) for x in (s, z, d)))
        return np.concatenate([s[..., None] * self.u + (self.rho + d)[..., None] * self.nh, z[..., None]], -1)


def _suivre(X):
    """Un groupe de fenêtres alignées -> un plan, prolongé tant que les photos s'accordent encore."""
    r, R = _G["r"], _G["R"]
    X = np.array(X)
    ang, z = float(X[0, 3]), float(np.median(X[:, 5]))
    m = X[:, 4] + FENETRE / 2
    ok = np.abs(X[:, 1] - np.median(X[:, 1])) < 0.04
    A = np.c_[np.ones(ok.sum()), m[ok]]
    if np.ptp(m[ok]) > 2:
        c = np.linalg.lstsq(A * X[ok, :1], X[ok, 1] * X[ok, 0], rcond=None)[0]
    else:
        c = np.array([np.average(X[ok, 1], weights=X[ok, 0]), 0.0])
    rho = lambda s: c[0] + c[1] * s                 # noqa: E731
    r2 = dict(r, photos_min=max(3, r["photos_min"] - 1))
    bons, pas = {}, FENETRE / 4
    k0, k1 = int(np.floor((X[:, 4].min()) / pas)), int(np.ceil((X[:, 4].max()) / pas))
    # d'un bout à l'autre, puis au-delà tant qu'il n'y a pas 2 m sans rien
    for sens, k in ((1, k0), (-1, k0 - 1)):
        vide = 0
        while vide < 6 or (sens > 0 and k <= k1):
            s0 = k * pas
            d = rho(s0 + FENETRE / 2) + np.arange(-0.02, 0.0201, 0.004)
            sc, n = accord(R, ang, s0, d, z + r["bande_bas_m"], z + r["bande_haut_m"], r2, 1.2)
            j = int(sc.argmax())
            if sc[j] > 0.6 * r["accord_min"]:
                bons[k], vide = (float(d[j]), float(sc[j]), int(n[j])), 0
            else:
                vide += 1
            k += sens
    if not bons:
        return []
    K = np.array(sorted(bons))
    out = []
    for g in np.split(K, np.nonzero(np.diff(K) > 6)[0] + 1):
        s = g * pas + FENETRE / 2
        d, w, n = np.array([bons[k] for k in g]).T
        b = np.polyfit(s, d, 1, w=w) if np.ptp(s) > 2 else np.array([0.0, np.average(d, weights=w)])
        a2 = ang + np.arctan(b[0])
        u, nh = np.array([np.cos(ang), np.sin(ang)]), np.array([-np.sin(ang), np.cos(ang)])
        E = [t * u + np.polyval(b, t) * nh for t in (s[0] - FENETRE / 2, s[-1] + FENETRE / 2)]
        u2 = np.array([np.cos(a2), np.sin(a2)])
        out.append(Plan(a2, E[0] @ np.array([-u2[1], u2[0]]), z, E[0] @ u2, E[1] @ u2, np.average(w), np.median(n)))
    return out


def suivre(X, carte):
    """Fenêtres -> plans distincts."""
    X = sorted(X, reverse=True)
    G = []
    for x in X:
        for g in G:
            y = min(g, key=lambda y: abs(y[4] - x[4]))
            if x[3] == y[3] and abs(x[1] - y[1]) < 0.04 and abs(x[4] - y[4]) < 6 and abs(x[5] - y[5]) < 0.9:
                g.append(x)
                break
        else:
            G.append([x])
    # même barrière jugée depuis deux sols proches (première marche derrière elle) : le meilleur accord
    G = [[x for x in g if abs(x[5] - g[0][5]) < 0.15] for g in G]
    P = sorted((p for L in carte(_suivre, G) for p in L), key=lambda p: -p.accord * (p.s1 - p.s0))
    out = []
    for p in P:
        for q in out:
            a, b = sorted(((q.point(s, 0)[:2] @ p.u) for s in (q.s0, q.s1)))
            d = abs(q.point((q.s0 + q.s1) / 2, 0)[:2] @ p.nh - p.rho)
            if abs(p.u @ q.nh) < 0.05 and d < 0.08 and min(b, p.s1) - max(a, p.s0) > 0.3 * (p.s1 - p.s0) and abs(p.z0 - q.z0) < 1.5:
                break
        else:
            out.append(p)
    return out


PM = 0.0025             # pixel des vues de face (m)


def vue_de_face(photos, plan, s0, s1, z0, z1, r, maxi=14):
    """Photos remises à plat sur le plan : [(numéro, distance, gris (log), valable)]."""
    S, Z = np.meshgrid(s0 + np.arange(round((s1 - s0) / PM)) * PM, z1 - np.arange(round((z1 - z0) / PM)) * PM)
    X = plan.point(S, Z)
    m = plan.point((s0 + s1) / 2, 0)[:2]
    out = []
    for q in _choisir(_G["R"], m, plan.nh, dict(r, distance_max_m=r["distance_max_m"] + 0.5)):
        c = photos.cams[q]
        uv, z = photos.projeter(q, X)
        ok = (z > 0.3) & (uv[..., 0] > 2) & (uv[..., 1] > 2) & (uv[..., 0] < c.w - 3) & (uv[..., 1] < c.h - 3)
        if ok.mean() < 0.2:
            continue
        g = cv2.cvtColor(photos.originale(q), cv2.COLOR_BGR2GRAY)
        k = g.shape[1] / c.w                       # la photo d'origine, pas sa copie réduite
        # plus fine que la grille de sortie : moyennée d'abord
        px = float(np.linalg.norm(photos.C[q] - plan.point((s0 + s1) / 2, (z0 + z1) / 2))) / (c.f * k)
        if px < 0.6 * PM:
            g = cv2.GaussianBlur(g, (0, 0), 0.4 * PM / px)
        mp_ = ((uv + 0.5) * k - 0.5).astype(np.float32)
        v = np.log(cv2.remap(g, mp_[..., 0], mp_[..., 1], cv2.INTER_LINEAR).astype(np.float32) + 8.0)
        v[~ok] = np.nan
        out.append((q, px, v, ok))
        if len(out) >= maxi:
            break
    return out


# ---------------------------------------------------------------------------
# 3. Lecture des barreaux
# ---------------------------------------------------------------------------
BANDE = 1.5             # une vue de face à la fois (m)
SOUS = 0.15             # vu sous le sol, pour trouver le pied des barreaux
NZ, NS = 8, 8           # regroupement des vues : 2 cm
CP = 24                 # demi-largeur des profils de barreaux (6 cm)


def _bande(a):
    """Une bande du plan : traits verticaux et horizontaux moyens, vues signées gardées pour les largeurs."""
    plan, s0 = a
    r = _G["r"]
    marge = 40 * PM
    vues = vue_de_face(_G["photos"], plan, s0 - marge, s0 + BANDE + marge, plan.z0 - SOUS, plan.z0 + r["hauteur_max_m"], r)
    if len(vues) < 2:
        return None
    V = H = nV = nH = 0
    for q, px, v, ok in vues:
        g = np.where(ok, v, np.nanmedian(v)).astype(np.float32)
        a = np.minimum(traits(cv2.boxFilter(g, -1, (1, 21))), 0.1)
        b = np.minimum(traits(cv2.boxFilter(g, -1, (17, 1)), 0), 0.1)
        e = (cv2.erode(ok.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0).astype(np.float32)
        a, b, e = ((x[:, 40:-40]) for x in (a, b, e))
        h, w = a.shape[0] // NZ * NZ, a.shape[1] // NS * NS
        V, nV = V + (a * e)[:h].reshape(-1, NZ, a.shape[1]).mean(1), nV + e[:h].reshape(-1, NZ, a.shape[1]).mean(1)
        H, nH = H + (b * e)[:, :w].reshape(len(b), -1, NS).mean(2), nH + e[:, :w].reshape(len(b), -1, NS).mean(2)
    return V, nV, H, nH


def ecarts(p, demi):
    """Profil en écarts-types au-dessus de son fond (médiane glissante)."""
    q = np.pad(np.asarray(p, float), demi, mode="reflect")
    v = np.lib.stride_tricks.sliding_window_view(q, 2 * demi + 1)[:, ::max(1, demi // 40)]
    d = p - np.median(v, 1)
    return d / max(1.5 * np.median(np.abs(d)), 1e-6)


def periode(p, mini, maxi):
    """Pas régulier d'un profil (en échantillons) et sa netteté (0 à 1)."""
    x = p - cv2.GaussianBlur(p[None].astype(np.float64), (0, 0), sigmaX=maxi / 2, sigmaY=0.01)[0]
    x = np.clip(x, -np.inf, 4 * x.std())
    n = 2 * len(x)
    F = np.fft.rfft(x, n)
    a = np.fft.irfft(F * np.conj(F), n)[:4 * maxi]
    a = a / max(a[0], 1e-12) * len(x) / (len(x) - np.arange(len(a)))
    best = (0, 0.0)
    for k in range(mini, maxi + 1):
        if a[k] >= a[k - 1] and a[k] >= a[k + 1] and a[k] > 1.15 * best[1]:
            best = (k, float(a[k]))
    k, v = best
    if k:                                       # affiné sur la 3e répétition
        j = 3 * k - 3 + int(a[3 * k - 3:3 * k + 4].argmax())
        d = (a[j - 1] - a[j + 1]) / 2 / (a[j - 1] - 2 * a[j] + a[j + 1] + 1e-12)
        k = (j + np.clip(d, -1, 1)) / 3
    return float(k), v


def enchainer(p, pas):
    """Barreaux d'un profil (écart au fond, en écarts-types) : suite de pas réguliers, avec quelques sauts."""
    n, p = len(p), np.clip(p, -4.0, 6.0)
    lo, hi = int(0.4 * pas), int(np.ceil(4 * pas))
    D = np.arange(lo, hi + 1)
    cout = np.minimum(0.6 * np.abs(D - pas), 4.0)
    best, prec = np.full(n, -np.inf), np.full(n, -1)
    for i in range(n):
        best[i] = p[i]
        k = i - D
        m = k >= 0
        if m.any():
            c = best[k[m]] - cout[m]
            j = int(c.argmax())
            if c[j] > 0:                # sinon, on repart de zéro
                best[i], prec[i] = p[i] + c[j], k[m][j]
    i, out = int(best.argmax()), []
    while i >= 0:
        out.append(i)
        i = prec[i]
    return np.array(out[::-1])


def _profils(a):
    """Contraste moyen en travers de barreaux d'une bande, photo par photo : (barreaux, photos, 2 CP + 1)."""
    plan, s0, vert, demi, z0, z1 = a
    marge = (CP + 2) * PM
    vues = vue_de_face(_G["photos"], plan, s0 - marge, s0 + BANDE + marge, z0 - marge, z1 + marge, _G["r"])
    out = np.full((len(vert), len(vues), 2 * CP + 1), np.nan, np.float32)
    flous = [px for _, px, _, _ in vues]
    for j, (_, _, v, ok) in enumerate(vues):
        v = np.where(ok, v, np.nan)
        for i, x in enumerate(vert):
            c = int(round((x - s0 + marge) / PM))
            b = v[CP:-CP, max(0, c - CP):c + CP + 1]
            n = len(b) // 20 * 20                         # morceaux de 5 cm : le fond change derrière
            if b.shape[1] != 2 * CP + 1 or n < 40:
                continue
            with np.errstate(all="ignore"):
                b = b[:n].reshape(-1, 20, 2 * CP + 1).mean(1)
            b = b[np.isfinite(b).all(1)]
            if len(b) < 3:
                continue
            bord = (b[:, CP - demi:CP - demi + 3].mean(1) + b[:, CP + demi - 2:CP + demi + 1].mean(1)) / 2
            out[i, j] = np.mean((b - bord[:, None]) * np.sign(b[:, CP - 1:CP + 2].mean(1) - bord)[:, None], 0)
    return out, flous


def largeur(P, flous, largeurs, dec=4, demi=CP):
    """Barreau le plus ressemblant : (largeur, décalage du centre, force), en mètres. P : (photos, 2 CP + 1).
    demi : on ne regarde que +/- demi pixels, pour ne pas voir le barreau d'à côté."""
    x = (np.arange(-demi, demi + 1)) * PM
    c = max(2, demi // 4)
    P = np.asarray(P)[:, CP - demi:CP + demi + 1]
    P = P - (P[:, :c].mean(1) + P[:, -c:].mean(1))[:, None] / 2
    T = {}
    best = (-1.0, largeurs[0], 0.0)
    for w in largeurs:
        for d in range(-dec, dec + 1):
            t = 0.0
            for p, px in zip(P, flous):
                if not np.isfinite(p).all():
                    continue
                k = (w, d, round(px * 2000))
                if k not in T:
                    f = 0.7 * max(px, PM)
                    m = np.arange(-CP * 4, CP * 4 + 1) * PM / 4
                    b = (np.abs(m[None] - d * PM) < w / 2 + PM / 8).astype(float)
                    b = cv2.GaussianBlur(b, (0, 0), sigmaX=4 * f / PM, sigmaY=0.01)[0]
                    b = np.interp(x, m, b)
                    b = b - (b[:c].mean() + b[-c:].mean()) / 2
                    T[k] = b / np.linalg.norm(b)
                t += float(p @ T[k])
            if t > best[0]:
                best = (t, w, d * PM)
    return best[1], best[2], best[0]


def couverture(plan, scan, z0, z1):
    """Part du plan déjà couverte par le scan (carrés de 5 cm, à 2 cm près)."""
    P = scan[0]
    s, d = P[:, :2] @ plan.u, P[:, :2] @ plan.nh - plan.rho
    k = (np.abs(d) < 0.02) & (s > plan.s0) & (s < plan.s1) & (P[:, 2] > z0) & (P[:, 2] < z1)
    ns, nz = max(1, int((plan.s1 - plan.s0) / 0.05)), max(1, int((z1 - z0) / 0.05))
    c = np.unique(np.floor((s[k] - plan.s0) / 0.05).astype(int) * 1000 + np.floor((P[k, 2] - z0) / 0.05).astype(int))
    return len(c) / (ns * nz)


def regularite(plan):
    """Première idée, rapide, de la netteté du pas : sur les photos redressées, sans les rouvrir."""
    r, R = _G["r"], _G["R"]
    T = []
    for s0 in np.arange(plan.s0, plan.s1, BANDE):
        s = s0 + np.arange(0, BANDE, PAS)
        P = plan.point(s, 0)[:, :2]
        n, t = 0, np.zeros(len(s))
        for q in _choisir(R, P.mean(0), plan.nh, r)[:r["photos_max"]]:
            v, ok = R[q].lire(P, plan.z0 + r["bande_bas_m"], plan.z0 + r["bande_haut_m"])
            if ok.mean() > 0.9:
                t, n = t + v, n + 1
        T.append(t / max(n, 1))
    return periode(np.concatenate(T), int(r["pas_min_m"] / PAS), int(r["pas_max_m"] / PAS))[1]


def lire(plan, carte):
    """Barreaux du plan, ou la raison du refus (texte)."""
    r = _G["r"]
    S = np.arange(plan.s0 - BANDE / 2, plan.s1 + BANDE / 2, BANDE)
    B = carte(_bande, [(plan, s) for s in S])
    b0 = next((b for b in B if b is not None), None)
    if b0 is None:
        return "trop peu de photos"
    V, nV, H, nH = (np.concatenate([b[i] if b is not None else np.zeros_like(b0[i]) for b in B], 1) for i in range(4))
    haut = plan.z0 + r["hauteur_max_m"]
    zv = haut - (np.arange(len(V)) + 0.5) * NZ * PM
    zh = haut - np.arange(len(H)) * PM

    def moyen(A, n, axe):
        return A.sum(axe) / np.maximum(n.sum(axe), 1)
    m = (zv > plan.z0 + r["bande_bas_m"]) & (zv < plan.z0 + r["bande_haut_m"])
    p = moyen(V[m], nV[m], 0)
    pas, net = periode(p, int(r["pas_min_m"] / PM), int(r["pas_max_m"] / PM))
    if net < r["regularite_min"]:
        return f"pas de barreaux réguliers ({net:.2f})"
    e = ecarts(p, int(4 * pas))
    q = enchainer(e, pas)
    # bouts et passages : on garde ce qui tient à plusieurs
    f = np.convolve(np.clip(e[q], -2, 6), np.ones(5) / 5, mode="same") if len(q) >= 5 else e[q]
    q = q[(f > 1.2) & (e[q] > 0)]
    # l'enchaînement ne distingue pas le haut d'un pic fort de ses flancs : on se recale dessus
    k = np.clip(q[:, None] + np.arange(-4, 5), 1, len(e) - 2)
    q = np.unique(k[np.arange(len(q)), e[k].argmax(1)]) if len(q) else q
    net_min = max(2.0, 0.3 * np.median(e[q])) if len(q) else 0
    while len(q) and e[q[0]] < net_min:
        q = q[1:]
    while len(q) and e[q[-1]] < net_min:
        q = q[:-1]
    if len(q) < 6:
        return "trop peu de barreaux"
    # hauteur : là où les traits verticaux commencent et finissent
    E = moyen(V[:, q], nV[:, q], 1)
    dans = np.median(E[m])
    dehors = np.percentile(E[nV[:, q].sum(1) > 0], 10)
    ok = E > dehors + 0.35 * (dans - dehors)
    i0 = i1 = int(np.abs(zv - plan.z0 - 0.5).argmin())
    trou = max(2, int(0.06 / (NZ * PM)))
    while i0 > trou and ok[i0 - trou:i0].any():
        i0 -= 1
    while i1 < len(ok) - trou - 1 and ok[i1 + 1:i1 + 1 + trou].any():
        i1 += 1
    zt, zb = float(zv[i0]), float(zv[i1])
    couv = couverture(plan, _G["scan"], zb, zt)
    if couv > r["plein_max"]:
        return f"surface pleine ({100 * couv:.0f} % déjà dans le scan)"
    a, b, c = e[q - 1], e[q], e[q + 1]
    s = S[0] + (q + np.clip((a - c) / 2 / np.minimum(a - 2 * b + c, -1e-6), -0.5, 0.5)) * PM
    mes = float(np.mean(e[q] > 2.0))
    # morceaux : un écart de plus de 1,6 pas coupe la grille
    C = np.split(np.arange(len(s)), np.nonzero(np.diff(s) > 1.6 * pas * PM)[0] + 1)
    # un morceau reste s'il est bien marqué, ou long et très régulier ; du bruit n'est ni l'un ni l'autre
    reg = [np.mean(np.abs(np.diff(s[c]) / (pas * PM) - 1) < 0.12) if len(c) >= 4 else 0 for c in C]
    C = [c for c, x in zip(C, reg) if (x > 0.6 and np.median(e[q[c]]) > net_min) or (x > 0.8 and len(c) >= 8)]
    if not C:
        return "trop peu de barreaux"
    # traits horizontaux : à la grille s'ils s'arrêtent avec elle, sinon c'est le décor derrière
    sh = S[0] + (np.arange(H.shape[1]) + 0.5) * NS * PM
    dd = np.zeros(len(sh), bool)
    pres = np.zeros(len(sh), bool)
    for c in C:
        dd |= (sh > s[c[0]] + 0.05) & (sh < s[c[-1]] - 0.05)
        pres |= (sh > s[c[0]] - 0.03) & (sh < s[c[-1]] + 0.03)
    de = ~pres & (sh > s[0] - 1.0) & (sh < s[-1] + 1.0)
    pin, pde = moyen(H[:, dd], nH[:, dd], 1), moyen(H[:, de], nH[:, de], 1)
    ein, ede = ecarts(pin, 40), pde - np.median(pde)
    hz = []
    for i in np.argsort(-ein):
        if ein[i] < 4:
            break
        if not zb - 0.06 < zh[i] < zt + 0.06 or any(abs(zh[i] - z) < 0.025 for z, _ in hz):
            continue
        if max(ede[max(0, i - 3):i + 4]) > r["continu_max"] * (pin[i] - np.median(pin)):
            continue
        hz.append((float(zh[i]), float(ein[i])))
    hz = sorted(z for z, _ in hz)
    # largeurs et centres des barreaux verticaux
    demi = int(np.clip(0.45 * pas, 5, CP))
    T, bandes = [], []
    for c in C:
        for a in np.arange(s[c[0]], s[c[-1]] + 1e-6, BANDE):
            k = c[(s[c] >= a) & (s[c] < a + BANDE)]
            if len(k) and a + 0.3 < s[c[-1]]:
                T.append((plan, a, s[k], demi, zb + 0.03, zt - 0.03))
                bandes.append(k)
    L = np.array(r["largeurs_mm"]) / 1000
    R = carte(_profils, T)
    w, ds, force = np.full(len(s), np.nan), np.zeros(len(s)), np.zeros(len(s))
    for k, (P, fl) in zip(bandes, R):
        for i, j in enumerate(k):
            if np.isfinite(P[i]).any():
                w[j], ds[j], force[j] = largeur(P[i], fl, L)
                force[j] /= max(1, np.isfinite(P[i]).all(1).sum())
    if not np.isfinite(w).any():
        return "trop peu de photos nettes"
    fil = float(np.nanmedian(w))
    # le fil commun, mesuré sur tous à la fois
    fins = [(P[(w[k] <= 2 * fil)], fl) for k, (P, fl) in zip(bandes, R) if (w[k] <= 2 * fil).any()]
    fil = largeur(np.concatenate([a.mean(0) for a, _ in fins]), sum((f for _, f in fins), []), L[L < demi * PM], 1, demi)[0]
    # poteau : nettement plus large, et plus marqué que ses voisins (sinon c'est l'ombre du poteau d'à côté)
    gros = np.nan_to_num(w) >= max(2.5 * fil, fil + 0.008)
    for i in np.argsort(-force):
        if gros[i]:
            gros[i] = force[i] > 1.5 * np.median(force)
            if gros[i]:
                gros[(np.abs(s - s[i]) < 1.6 * pas * PM) & (np.arange(len(s)) != i)] = False
    cadre = float(np.median(w[gros])) if gros.any() else fil
    s = s + np.where(gros, ds, np.clip(ds, -PM, PM))
    # quelques fils perdus au milieu d'un panneau : remis au même pas, comptés à part
    M = [list(C[0])]
    s, gros, devine = list(s), list(gros), []
    for c in C[1:]:
        a, b = M[-1][-1], c[0]
        n = (s[b] - s[a]) / (pas * PM)
        if gros[a] or gros[b] or n > 14 or abs(n - round(n)) > 0.25:
            M.append(list(c))
            continue
        for x in np.linspace(s[a], s[b], int(round(n)) + 1)[1:-1]:
            M[-1].append(len(s))
            devine.append(len(s))
            s.append(float(x))
            gros.append(False)
        M[-1] += list(c)
    gros = np.array(gros)
    # lisses : deux traits voisins sont les deux bords de la même
    G = []
    for z in hz:
        if G and z - G[-1][-1] < 0.06 and z - G[-1][0] < 0.1:
            G[-1].append(z)
        else:
            G.append([z])
    # une lisse au bord de la grille a la section des poteaux ; au milieu, c'est un fil
    h = []
    for g in G:
        z = (g[0] + g[-1]) / 2
        bord = min(abs(z - zb), abs(z - zt)) < 0.06
        h.append((float(z), float(max(fil, cadre if gros.any() else (g[-1] - g[0]) / 2) if bord else fil)))
    return dict(plan=plan, s=np.array(s), gros=gros, morceaux=M, devine=devine, z0=zb, z1=zt, h=h,
                pas=pas * PM, fil=float(fil), cadre=float(cadre), regularite=net, mesures=mes, couvert=couv)


def pieces(g):
    """Pavés d'une grille, dans le repère du plan : (genre, s0, s1, z0, z1, demi-épaisseur)."""
    zs = g["plan"].z0
    bas = min([g["z0"]] + [z for z, _ in g["h"] if z < g["z0"] + 0.06])
    haut = max([g["z1"]] + [z for z, _ in g["h"] if z > g["z1"] - 0.06])
    pied = zs if bas - zs < 0.4 else bas                  # une grille ne flotte pas : ses poteaux vont au sol
    out = []
    for c in g["morceaux"]:
        s = g["s"][c]
        poteaux = g["gros"][c]
        for x, p in zip(s, poteaux):
            w = (g["cadre"] if p else g["fil"]) / 2
            out.append(("cadre" if p else "fil", x - w, x + w, pied if p else bas, haut + (g["cadre"] / 2 if p else 0), w))
        for z, w in g["h"]:
            out.append(("fil" if w <= g["fil"] else "cadre", s.min(), s.max(), z - w / 2, z + w / 2, w / 2))
    return out


FACES = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                  [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])


def maille(g, genre):
    """Sommets et faces des pavés d'un genre (« cadre » ou « fil »)."""
    V, F = [], []
    for k, s0, s1, z0, z1, e in pieces(g):
        if k != genre:
            continue
        F.append(FACES + 8 * len(V))
        # s, d, z direct : (u, nh, z) est un repère direct
        V.append(g["plan"].point(*np.array([[s0, z0, -e], [s1, z0, -e], [s1, z0, e], [s0, z0, e],
                                            [s0, z1, -e], [s1, z1, -e], [s1, z1, e], [s0, z1, e]]).T))
    if not V:
        return np.zeros((0, 3)), np.zeros((0, 3), int)
    return np.concatenate(V), np.concatenate(F)


# ---------------------------------------------------------------------------
# 4. Étape complète et paquet
# ---------------------------------------------------------------------------
MARQUE = "# vcap : grilles"     # dans les OBJ : ce qui suit vient d'ici, pas du scan


def _log(*a):
    print("[vcap] grilles :", *a, flush=True)


def sans_fantomes(G):
    """Un motif régulier peut sembler net sur un autre plan, juste devant ou derrière le vrai, pour une partie des
    photos. De deux grilles parallèles qui se recouvrent à moins de 1,5 m, on garde la mieux confirmée."""
    out = []
    for g in sorted(G, key=lambda g: -g["plan"].photos * g["plan"].accord * len(g["s"])):
        p = g["plan"]
        for h in out:
            q = h["plan"]
            a, b = sorted(q.point(x, 0)[:2] @ p.u for x in (h["s"].min(), h["s"].max()))
            d = abs(q.point(h["s"].mean(), 0)[:2] @ p.nh - p.rho)
            if (abs(p.u @ q.nh) < 0.1 and d < 1.5 and min(b, g["s"].max()) - max(a, g["s"].min()) > 0.3
                    and min(g["z1"], h["z1"]) > max(g["z0"], h["z0"])):
                break
        else:
            out.append(g)
    return out


def chercher(photos, scan, r, tmp):
    """Toutes les grilles du lieu : [dict de lire()]."""
    t0 = time.time()
    cv2.setNumThreads(1)                 # déjà un fil par cœur
    with ThreadPoolExecutor(max(1, os.cpu_count() or 1)) as ex:
        def carte(f, L):
            return list(ex.map(f, list(L)))
        try:
            _G.update(C=photos.C, r=r, scan=scan)
            _G["R"] = redressees(photos, tmp, carte)
            X, n = balayer(scan, Sols(scan), r, carte)
            P = suivre(X, carte)
            _log(f"{n} endroits essayés, {len(P)} plans à vérifier ({time.time() - t0:.0f} s)")
            out = []
            for p, net in zip(P, carte(regularite, P)):
                if net < 0.6 * r["regularite_min"]:
                    continue
                g = lire(p, carte)
                if isinstance(g, str):
                    _log(f"plan de {p.s1 - p.s0:.1f} m écarté : {g}")
                elif sum(np.ptp(g["s"][c]) for c in g["morceaux"]) >= r["longueur_min_m"]:
                    out.append(g)
            return sans_fantomes(out)
        finally:
            _G.clear()
            cv2.setNumThreads(-1)


def resume(g):
    long = sum(float(np.ptp(g["s"][c])) for c in g["morceaux"])
    p = g["plan"]
    return dict(longueur_m=round(long, 2), panneaux=len(g["morceaux"]), bas_m=round(g["z0"], 3), haut_m=round(g["z1"], 3),
                debut=p.point(g["s"].min(), p.z0).round(3).tolist(), fin=p.point(g["s"].max(), p.z0).round(3).tolist(),
                pas_mm=round(1000 * g["pas"], 1), fil_mm=round(1000 * g["fil"], 1), cadre_mm=round(1000 * g["cadre"], 1),
                barreaux=len(g["s"]), poteaux=int(g["gros"].sum()), lisses=len(g["h"]),
                barreaux_mesures_pct=round(100 * g["mesures"] * (1 - len(g["devine"]) / len(g["s"]))),
                barreaux_devines=len(g["devine"]), accord=round(p.accord, 2), regularite=round(g["regularite"], 2))


def maillages(G):
    """[(nom, sommets, faces)] : un objet pour le cadre et un pour les fils de chaque grille."""
    out = []
    for i, g in enumerate(G, 1):
        for genre, nom in (("cadre", "cadre"), ("fil", "fils")):
            V, F = maille(g, genre)
            if len(F):
                out.append((f"grille_{i}_{nom}", V, F))
    return out


def _suite_obj(M, n, mat):
    """Objets à ajouter au bout d'un OBJ qui a déjà n sommets."""
    L = [MARQUE + ", barreaux mesurés sur les photos"]
    for nom, V, F in M:
        L += [f"o {nom}", f"usemtl {mat}"] + ["v %.5f %.5f %.5f" % tuple(v) for v in V]
        L += ["f %d %d %d" % tuple(f + n + 1) for f in F]
        n += len(V)
    return "\n".join(L) + "\n"


MTL = "\nnewmtl grille\nKa 1 1 1\nKd 0.35 0.36 0.38\n"


def dans_glb(chemin, M):
    """Ajoute les grilles à un GLB (Y vers le haut)."""
    import trimesh
    sc = trimesh.load(chemin, process=False)
    if not isinstance(sc, trimesh.Scene):
        sc = trimesh.Scene(sc)
    for nom, V, F in M:
        c = np.tile(np.array([90, 92, 97, 255], np.uint8), (len(F), 1))
        sc.add_geometry(trimesh.Trimesh(np.c_[V[:, 0], V[:, 2], -V[:, 1]], F, face_colors=c, process=False),
                        node_name=nom, geom_name=nom)
    sc.export(chemin)


def du_paquet(paquet, man):
    """Maillages des grilles déjà écrites dans un paquet."""
    nom = ((man.get("venue") or {}).get("grilles") or {}).get("obj")
    if not nom:
        return []
    with zipfile.ZipFile(paquet) as z:
        lignes = z.read(nom).decode("utf-8").splitlines()
    out, n = [], 0
    for x in lignes:
        if x.startswith("o "):
            n += len(out[-1][1]) if out else 0
            out.append((x[2:], [], []))
        elif x.startswith("v "):
            out[-1][1].append([float(y) for y in x[2:].split()])
        elif x.startswith("f "):
            out[-1][2].append([int(y) - 1 - n for y in x[2:].split()])
    return [(a, np.array(V), np.array(F)) for a, V, F in out]


def ecrire(paquet, man, G, tmp):
    """Ajoute les grilles au modèle détaillé (complet et léger) et à part, dans venue/grilles/."""
    M = maillages(G)
    det = man["venue"]["detailed"]
    neuf = {}
    with zipfile.ZipFile(paquet) as zi:
        for k in ("obj", "leger_obj"):
            if det.get(k):
                x = zi.read(det[k]).decode("utf-8")
                n = sum(1 for y in x.splitlines() if y.startswith("v "))
                neuf[det[k]] = x.rstrip("\n") + "\n" + _suite_obj(M, n, "grille")
                mtl = os.path.splitext(det[k])[0] + ".mtl"
                if mtl in zi.namelist():
                    neuf[mtl] = zi.read(mtl).decode("utf-8") + MTL
        for k in ("glb", "leger_glb"):
            if det.get(k):
                f = os.path.join(tmp, os.path.basename(det[k]))
                with open(f, "wb") as h:
                    h.write(zi.read(det[k]))
                dans_glb(f, M)
                with open(f, "rb") as h:
                    neuf[det[k]] = h.read()
        neuf["venue/grilles/grilles.obj"] = ("# vcap : grilles et barrières, mètres, Z vers le haut\nmtllib grilles.mtl\n"
                                             + _suite_obj(M, 0, "grille"))
        neuf["venue/grilles/grilles.mtl"] = MTL.lstrip()
        neuf["venue/grilles/grilles.json"] = json.dumps(dict(version=1, grilles=[resume(g) for g in G]), indent=1,
                                                        ensure_ascii=False)
        man["venue"]["grilles"] = dict(obj="venue/grilles/grilles.obj", json="venue/grilles/grilles.json", nombre=len(G))
        neuf["manifest.json"] = json.dumps(man, indent=1, ensure_ascii=False)
        with zipfile.ZipFile(paquet + ".tmp", "w", zipfile.ZIP_STORED) as zo:
            for it in zi.infolist():
                if it.filename not in neuf:
                    zo.writestr(it, zi.read(it.filename))
            for k, v in neuf.items():
                zo.writestr(k, v)
    os.replace(paquet + ".tmp", paquet)


def enrichir(paquet, travail, cfg):
    """Cherche les grilles et les ajoute au paquet déjà écrit. Rien trouvé : paquet inchangé."""
    from .ia import Session
    r = dict(DEFAUTS, **{k: v for k, v in cfg.get("grilles", {}).items() if k in DEFAUTS})
    with zipfile.ZipFile(paquet) as z:
        man = json.loads(z.read("manifest.json"))
    if (man.get("venue") or {}).get("grilles"):
        _log("déjà dans ce paquet")
        return []
    if not ((man.get("venue") or {}).get("detailed") or {}).get("obj"):
        return []
    t0 = time.time()
    s = Session(paquet, travail, cfg.get("ai_enhance", {}))
    tmp = os.path.join(travail, "grilles_tmp")
    try:
        os.makedirs(tmp, exist_ok=True)
        f = os.path.join(travail, "scan_brut.npz")      # avant les marches et sièges redessinés, qui la gênent
        scan = s.scan
        if os.path.exists(f):
            with np.load(f) as z:
                scan = (z["P"], z["N"])
        G = chercher(s.photos, scan, r, tmp)
        if G:
            ecrire(paquet, s.man, G, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for g in map(resume, G):
        _log("{longueur_m:.1f} m en {panneaux} panneau(x), de {bas_m:.2f} à {haut_m:.2f} m, un barreau tous les "
             "{pas_mm:.0f} mm, {barreaux_mesures_pct} % mesurés".format(**g))
    _log(f"{len(G)} grille(s) ajoutée(s) au modèle en {time.time() - t0:.0f} s")
    return G
