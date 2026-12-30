"""Points faux du maillage détaillé : morceaux volants, surfaces inventées entre deux objets.

Chaque photo a sa carte de profondeur (OpenMVS, COLMAP ou stéréo intégrée ; LiDAR de l'iPhone s'il
y en a). Une vraie surface est retrouvée à la même profondeur par plusieurs photos. Une surface
fausse est traversée : des photos voient nettement plus loin à travers elle. Compter les photos qui
confirment et celles qui traversent sépare les deux sans rien supposer de la forme du lieu.
"""
import glob
import os
import struct

import numpy as np

LIDAR_VOIX = 3          # une mesure LiDAR vaut trois photos


class Carte:
    """Profondeur (unités COLMAP) d'une photo redressée : X_cam = R X + t, pixel = f X/Z + c."""

    def __init__(self, D, fx, fy, cx, cy, R, t, lidar=False):
        self.D, self.K = D, (float(fx), float(fy), float(cx), float(cy))
        self.R, self.t, self.lidar = np.asarray(R, float), np.asarray(t, float), bool(lidar)

    def lire(self, X):
        """Profondeur des points X (monde COLMAP) et profondeur mesurée au même pixel (0 : aucune)."""
        Y = X @ self.R.T + self.t
        z = Y[:, 2]
        fx, fy, cx, cy = self.K
        zz = np.where(z > 1e-9, z, 1.0)
        u, v = np.rint(fx * Y[:, 0] / zz + cx), np.rint(fy * Y[:, 1] / zz + cy)
        h, w = self.D.shape
        ok = (z > 1e-9) & (u >= 0) & (v >= 0) & (u < w) & (v < h)
        d = np.zeros(len(X), np.float32)
        d[ok] = self.D[v[ok].astype(np.int64), u[ok].astype(np.int64)]
        return z, d


def lire_dmap(chemin):
    """Carte de profondeur OpenMVS (.dmap)."""
    with open(chemin, "rb") as f:
        b = f.read()
    if b[:2] != b"DR":
        raise ValueError(f"{chemin} : pas une carte OpenMVS")
    iw, ih, w, h = struct.unpack_from("<4I", b, 4)
    o = 28
    n, = struct.unpack_from("<H", b, o)
    o += 2 + n
    k, = struct.unpack_from("<I", b, o)
    o += 4 + 4 * k
    K = np.frombuffer(b, "<f8", 9, o).reshape(3, 3)
    R = np.frombuffer(b, "<f8", 9, o + 72).reshape(3, 3)
    C = np.frombuffer(b, "<f8", 3, o + 144)
    D = np.frombuffer(b, "<f4", w * h, o + 168).reshape(h, w)
    kx, ky = w / iw, h / ih                                    # K est donné pour la photo entière
    return Carte(D, K[0, 0] * kx, K[1, 1] * ky, K[0, 2] * kx, K[1, 2] * ky, R, -R @ C)


def enregistrer(work, cartes, cams, lidar=False):
    """Garde des cartes {photo: profondeur} de la stéréo intégrée ou du LiDAR pour la suite."""
    d = os.path.join(work, "profondeurs")
    os.makedirs(d, exist_ok=True)
    for n, D in cartes.items():
        c = cams[n]
        np.savez_compressed(os.path.join(d, n.replace("/", "__") + (".lidar" if lidar else "") + ".npz"),
                            D=np.asarray(D, np.float32), K=[c.f, c.f, c.cx, c.cy], R=c.R, t=c.t, lidar=lidar)


def cartes(work, seulement_lidar=False):
    """Toutes les cartes de profondeur gardées dans le dossier de travail, une à la fois."""
    stereo = False
    for p in sorted(glob.glob(os.path.join(work, "profondeurs", "*.npz"))):
        if seulement_lidar and not p.endswith(".lidar.npz"):
            continue
        with np.load(p) as z:
            stereo |= not z["lidar"]
            yield Carte(z["D"], *z["K"], z["R"], z["t"], bool(z["lidar"]))
    if seulement_lidar or stereo:
        return
    for p in sorted(glob.glob(os.path.join(work, "dense", "openmvs", "depth*.dmap"))):
        try:
            yield lire_dmap(p)
        except (ValueError, struct.error):
            continue


def points_lidar(work, frame, pas=0.03, n_max=400_000):
    """Points mesurés par le LiDAR de l'iPhone et leurs normales (repère salle), un par cube."""
    from types import SimpleNamespace

    from .dense import _normals_from_depth
    P, N = [], []
    for c in cartes(work, seulement_lidar=True):
        cam = SimpleNamespace(f=c.K[0], cx=c.K[2], cy=c.K[3])
        X, n, ok = _normals_from_depth(cam, c.D)
        P.append(frame.to_room((X[ok] - c.t) @ c.R))
        N.append(n[ok] @ c.R @ frame.A.T)
    if not P:
        return np.zeros((0, 3)), np.zeros((0, 3))
    P, N = np.concatenate(P), np.concatenate(N)
    _, i = np.unique(np.floor(P / pas).astype(np.int64), axis=0, return_index=True)
    if len(i) > n_max:
        i = np.random.default_rng(0).choice(i, n_max, replace=False)
    return P[i], N[i]


def voix(P, frame, les_cartes):
    """Pour chaque point (repère salle) : photos qui le confirment, photos qui voient à travers."""
    X = frame.to_colmap(P)
    oui, non = np.zeros(len(P), np.int32), np.zeros(len(P), np.int32)
    n = 0
    for c in les_cartes:
        n += 1
        z, d = c.lire(X)
        e = (d - z) * frame.s
        tol = np.maximum(0.03, 0.01 * z * frame.s)
        k = LIDAR_VOIX if c.lidar else 1
        oui += k * ((d > 0) & (np.abs(e) < tol))
        non += k * ((d > 0) & (e > 3 * tol))
    return oui, non, n


def aires(V, F):
    return np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1) / 2


def souder(V, F):
    """Faces renumérotées sur des sommets uniques : un maillage texturé répète ses sommets le
    long des coutures de texture et paraît sinon en milliers de morceaux."""
    u, i = np.unique(np.round(V, 5), axis=0, return_inverse=True)
    return i.reshape(-1)[F], len(u)


def morceaux(V, F):
    """Morceau connexe de chaque face, et aire de chaque morceau."""
    from .dense import components
    G, n = souder(V, F)
    _, i = np.unique(components(G, n)[G[:, 0]], return_inverse=True)
    i = i.reshape(-1)
    return i, np.bincount(i, aires(V, F))


def sans_mouchetures(V, F, masque, aire_m2):
    """Rend au reste les taches du masque plus petites que aire_m2 qui le touchent : une décision
    prise face par face perce sinon une bonne surface de petits trous."""
    if not masque.any() or masque.all():
        return masque
    t = np.flatnonzero(masque)
    i, A = morceaux(V, F[t])
    G, n = souder(V, F)
    voisin = np.zeros(n, bool)
    voisin[G[~masque]] = True
    touche = np.zeros(len(A), bool)
    np.logical_or.at(touche, i, voisin[G[t]].any(1))
    m = masque.copy()
    m[t[(touche & (A < aire_m2))[i]]] = False
    return m


def faces_fausses(V, F, oui, non, points, md):
    """Faces à retirer du maillage, avec ou sans AI enhance. points : nuage dense, repère salle."""
    from .confiance import Voisins
    c, a = V[F].mean(1), aires(V, F)
    loin = np.full(len(F), np.inf)
    if points is not None and len(points):
        loin = Voisins(points).query(c)[0][:, 0]
    faux = (non >= 2) & (non > 2 * oui) & (loin > 0.03)
    faux |= (oui == 0) & (loin > float(md["points_faux_loin_m"]))
    faux = sans_mouchetures(V, F, faux, 0.004)
    # petit morceau à l'écart de toute grande surface, que presque aucune photo ne confirme
    i, A = morceaux(V, F)
    petit = A < float(md["points_faux_morceau_m2"])
    if petit.any() and (~petit).any():
        s = petit[i]
        d = np.zeros(len(F))
        d[s] = Voisins(c[~s]).query(c[s])[0][:, 0]
        ecart = np.full(len(A), np.inf)
        np.minimum.at(ecart, i, d)
        sur = np.bincount(i, a * (oui >= 2), len(A)) / np.maximum(A, 1e-12)
        faux |= (petit & (ecart > 0.05) & (sur < 0.5))[i]
    return faux
