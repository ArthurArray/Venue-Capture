"""AI enhance, partie géométrie (sans IA) : volumes simples calés sur les photos.

L'IA propose des prismes (salle, marches, scène, régie, piliers, poutres) à quelques centimètres
près. Ce module les ajuste : chaque arête est projetée dans toutes les photos qui la voient, le
contraste réel est cherché en travers de l'arête, et les faces sont rapprochées de la surface
scannée. Tous les paramètres (position de chaque face) sont résolus ensemble. C'est donc le code,
pas l'IA, qui décide des cotes et de ce qui est mesuré ou deviné.

Un prisme : contour horizontal (polygone, sens direct), bas, haut. La salle est un prisme vu de
l'intérieur. Les directions des côtés sont celles proposées (redressées sur les axes à 2° près) ;
seules les positions sont ajustées.
"""
import math
import os
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

DOUTE_M = 0.07      # erreur attendue de la position proposée par l'IA
DERIVE_PCT = 50      # en dessous, le déplacement d'une face non mesurée n'est pas cru
PHOTO_PX = 1600      # grand côté des photos utilisées ici
CARREAUX_MAX = 1_500_000  # carreaux du modèle de l'IA dont on cherche s'ils sont vus par une photo
ANCRE_M = 0.012     # une face tenue par des coins pointés ne s'en éloigne pas plus que cela
POINTAGE_PX = 2.0   # précision d'un pointage à la main
RATTACHE_PX = 60    # un coin pointé appartient au sommet du modèle qui tombe à moins de cela
DOUTE_POSE_M = 0.10 # confiance dans la position donnée par l'IA avant de lire ses coins pointés
COLLE_M = 0.04      # côté à moins de 4 cm d'un mur, du sol ou du plafond : même plan
N_ECH = 9           # échantillons de visibilité par arête
NETTETE_PCT = 55    # et netteté moyenne de ces contrastes (100 = franc partout)
CONFIRME_PCT = 78   # part des arêtes d'une face qui tombent sur un contraste, pour la dire mesurée
M_LONG = 24         # échantillons le long d'un tronçon


def _aire(P):
    x, y = P[:, 0], P[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


class Prisme:
    def __init__(self, nom, contour, bas, haut, categorie="volumes", salle=False, suppose=False):
        P = np.asarray(contour, float)
        if P.ndim != 2 or P.shape[1] != 2 or len(P) < 3 or not np.isfinite(P).all():
            raise ValueError(f"{nom} : contour = au moins 3 points [x, y]")
        if not haut > bas:
            raise ValueError(f"{nom} : haut ({haut}) doit dépasser bas ({bas})")
        if abs(_aire(P)) < 1e-3:
            raise ValueError(f"{nom} : contour d'aire nulle")
        if _aire(P) < 0:
            P = P[::-1]
        self.nom, self.categorie, self.salle, self.suppose = nom, categorie, salle, bool(suppose)
        self.etagere = None      # détail d'une étagère (ia_etagere) : remplace le bloc plein
        self.bas, self.haut = float(bas), float(haut)
        T = np.roll(P, -1, axis=0) - P
        if np.linalg.norm(T, axis=1).min() < 0.012:
            raise ValueError(f"{nom} : côté de moins de 1,2 cm")
        a = np.degrees(np.arctan2(T[:, 1], T[:, 0]))
        droit = np.round(a / 90) * 90
        # presque droit : remis droit, sauf si le côté est assez long pour que le biais soit réel
        ecart = np.linalg.norm(T, axis=1) * np.sin(np.radians(np.abs(a - droit)))
        a = np.radians(np.where((np.abs(a - droit) < 2.0) & (ecart < 0.05), droit, a))
        self.n = np.c_[np.sin(a), -np.cos(a)]              # normales sortantes des côtés
        self.c = np.sum(self.n * (P + T / 2), axis=1)      # n.x = c
        cr = self.n[:, 0] * np.roll(self.n[:, 1], 1) - self.n[:, 1] * np.roll(self.n[:, 0], 1)
        if np.abs(cr).min() < 0.03:
            raise ValueError(f"{nom} : deux côtés consécutifs alignés, les réunir en un seul")

    def coins(self, c=None):
        c = self.c if c is None else c
        n0, c0 = np.roll(self.n, 1, axis=0), np.roll(c, 1)
        det = n0[:, 0] * self.n[:, 1] - n0[:, 1] * self.n[:, 0]
        return np.c_[(c0 * self.n[:, 1] - c * n0[:, 1]) / det, (n0[:, 0] * c - self.n[:, 0] * c0) / det]

    def sommets(self):
        P = self.coins()
        return np.r_[np.c_[P, np.full(len(P), self.bas)], np.c_[P, np.full(len(P), self.haut)]]

    def faces(self):
        """Triangles, tournés vers l'extérieur (vers l'intérieur pour la salle), et face de chacun :
        0..n-1 côtés, n dessus, n+1 dessous."""
        from .propre import trianguler
        n = len(self.n)
        F, q = [], []
        for i in range(n):
            j = (i + 1) % n
            F += [(i, j, n + j), (i, n + j, n + i)]
            q += [i, i]
        P = self.coins()
        for t in trianguler(P):
            t = [int(x) for x in t]
            if _aire(P[t]) < 0:
                t = t[::-1]
            F += [tuple(n + x for x in t), tuple(t[::-1])]
            q += [n, n + 1]
        F = np.array(F, np.int64)
        return (F[:, ::-1] if self.salle else F), np.array(q)

    def aretes(self):
        """(sommet a, sommet b, faces voisines)"""
        n = len(self.n)
        out = []
        for i in range(n):
            j = (i + 1) % n
            out += [(i, j, (i, n + 1)), (n + i, n + j, (i, n)), (i, n + i, (i, (i - 1) % n))]
        return out

    def normale(self, f):
        n = len(self.n)
        v = np.array([*self.n[f], 0.0]) if f < n else np.array([0, 0, 1.0 if f == n else -1.0])
        return -v if self.salle else v

    def valide(self):
        P, T0 = self.coins(), None
        T = np.roll(P, -1, axis=0) - P
        T0 = np.c_[-self.n[:, 1], self.n[:, 0]]
        return self.haut - self.bas > 0.0122 and bool((np.sum(T * T0, axis=1) > 0.0122).all())   # reste relisible par __init__

    def json(self):
        return dict(nom=self.nom, categorie=self.categorie, contour=self.coins().round(4).tolist(),
                    bas=round(self.bas, 4), haut=round(self.haut, 4), suppose=self.suppose)


class Modele:
    """Salle + objets, et leurs paramètres partagés : une face collée à une paroi de la salle
    n'a pas de paramètre à elle."""

    def __init__(self, salle, objets):
        self.prismes = [salle] + list(objets)
        self.lier()

    def lier(self):
        s = self.prismes[0]
        ns = len(s.n)
        self.par = []            # (prisme, "c", i) | (prisme, "bas"|"haut", None)
        self.lien = {}           # (k, face) -> indice du paramètre
        for k, p in enumerate(self.prismes):
            for i in range(len(p.n) + 2):
                cle = None
                if k:
                    if i < len(p.n):
                        for j in range(ns):
                            if p.n[i] @ s.n[j] > 0.9998 and abs(p.c[i] - s.c[j]) < COLLE_M:
                                cle = (0, j)
                    elif i == len(p.n) and abs(p.haut - s.haut) < COLLE_M:
                        cle = (0, ns)
                    elif i == len(p.n) + 1 and abs(p.bas - s.bas) < COLLE_M:
                        cle = (0, ns + 1)
                if cle is not None:
                    self.lien[(k, i)] = self.lien[cle]
                else:
                    self.lien[(k, i)] = len(self.par)
                    self.par.append((k, i))
        self.ecrire(self.lire())

    def lire(self):
        x = np.zeros(len(self.par))
        for q, (k, i) in enumerate(self.par):
            p = self.prismes[k]
            x[q] = p.c[i] if i < len(p.n) else p.haut if i == len(p.n) else p.bas
        return x

    def ecrire(self, x):
        for (k, i), q in self.lien.items():
            p = self.prismes[k]
            if i < len(p.n):
                p.c[i] = x[q]
            elif i == len(p.n):
                p.haut = float(x[q])
            else:
                p.bas = float(x[q])

    def groupes(self):
        """Volumes qui tournent ensemble : la salle avec ce qui est collé à ses murs, puis chacun."""
        colle = [k for k, p in enumerate(self.prismes) if k == 0 or
                 any(self.par[self.lien[(k, i)]][0] == 0 for i in range(len(p.n)))]
        return [colle] + [[k] for k in range(len(self.prismes)) if k not in colle]

    def tourner(self, groupe, a):
        """Ces volumes, de l'angle a (rad) autour de la verticale du centre du premier."""
        R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
        g = self.prismes[groupe[0]].coins().mean(0)
        for k in groupe:
            p = self.prismes[k]
            n = p.n @ R.T
            p.c = p.c + (n - p.n) @ g
            p.n = n

    def triangles(self, detail=False):
        """Triangles, objet et face de chacun. detail : étagères ouvertes au lieu de blocs pleins."""
        T, ob, fa = [], [], []
        for k, p in enumerate(self.prismes):
            if detail and p.etagere:
                from .ia_etagere import maille
                t = maille(p, p.etagere)[0]
                T.append(t)
                ob += [k] * len(t)
                fa += [0] * len(t)
                continue
            F, q = p.faces()
            T.append(p.sommets()[F])
            ob += [k] * len(F)
            fa += list(q)
        return np.concatenate(T), np.array(ob), np.array(fa)


def caches(C, P, T, marge=0.02):
    """P (n, 3) caché de C (n, 3) par un des triangles T (m, 3, 3) ?"""
    out = np.zeros(len(P), bool)
    e1, e2 = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
    for a in range(0, len(P), 4096):
        c, d = C[a:a + 4096], P[a:a + 4096] - C[a:a + 4096]
        L = np.linalg.norm(d, axis=1)
        h = np.cross(d[:, None], e2[None])
        det = np.einsum("mj,nmj->nm", e1, h)
        ok = np.abs(det) > 1e-12
        inv = 1 / np.where(ok, det, 1)
        s = c[:, None] - T[None, :, 0]
        u = inv * np.einsum("nmj,nmj->nm", s, h)
        q = np.cross(s, e1[None])
        v = inv * np.einsum("nj,nmj->nm", d, q)
        t = inv * np.einsum("mj,nmj->nm", e2, q)
        out[a:a + 4096] = (ok & (u > -1e-9) & (v > -1e-9) & (u + v < 1 + 1e-9) & (t > 1e-6)
                           & (t < (1 - marge / np.maximum(L, 1e-6))[:, None])).any(1)
    return out


def caches_par_objet(C, P, T, ob, marge=0.02):
    """Comme caches(), objet par objet : seuls comptent les rayons qui traversent sa boîte."""
    out = np.zeros(len(P), bool)
    d = P - C
    d = np.where(np.abs(d) < 1e-9, 1e-9, d)
    for k in np.unique(ob):
        t = T[ob == k]
        lo, hi = t.reshape(-1, 3).min(0) - 1e-3, t.reshape(-1, 3).max(0) + 1e-3
        i = np.flatnonzero(~out)
        a, b = (lo - C[i]) / d[i], (hi - C[i]) / d[i]
        i = i[np.maximum(np.minimum(a, b).max(1), 0) <= np.minimum(np.maximum(a, b).min(1), 1)]
        if len(i):
            out[i] = caches(C[i], P[i], t, marge)
    return out


def eclaircir(im):
    """Relève les zones sombres (salle peu éclairée) : sans cela, les angles de murs s'y perdent."""
    # flou très large : calculé sur une copie 8 fois plus petite, même résultat bien plus vite
    h, w = im.shape[:2]
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)
    g = cv2.resize(g, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
    fond = cv2.resize(cv2.GaussianBlur(g, (0, 0), max(h, w) / 25 / 8), (w, h), interpolation=cv2.INTER_LINEAR)
    gain = np.clip(115.0 / (fond + 1.0), 1.0, 4.0)
    return np.clip(im * gain[..., None], 0, 255).astype(np.uint8)


class Photos:
    """Photos alignées, en repère salle."""

    def __init__(self, cams, frame, image_dir):
        self.cams = sorted(cams, key=lambda c: c.name)
        for c in self.cams:      # même échelle pour toutes les photos : les seuils en pixels en dépendent
            r = PHOTO_PX / max(c.w, c.h)
            if r < 1:
                c.f, c.cx, c.cy, c.w, c.h = c.f * r, c.cx * r, c.cy * r, round(c.w * r), round(c.h * r)
        self.nom = {os.path.splitext(c.name)[0]: q for q, c in enumerate(self.cams)}
        self.frame, self.dir = frame, image_dir
        self.C = np.array([frame.to_room(c.C[None])[0] for c in self.cams])
        self.axe = np.array([frame.A @ c.R[2] for c in self.cams])
        self._gris = {}

    def indice(self, nom):
        q = self.nom.get(os.path.splitext(os.path.basename(str(nom)))[0])
        if q is None:
            raise ValueError(f"photo inconnue : {nom}")
        return q

    def originale(self, q):
        im = cv2.imread(os.path.join(self.dir, self.cams[q].name), cv2.IMREAD_COLOR)
        if im is None:
            raise ValueError(f"photo illisible : {self.cams[q].name}")
        return im

    def image(self, q):
        c = self.cams[q]
        im = self.originale(q)
        return eclaircir(im if im.shape[1] <= c.w else cv2.resize(im, (c.w, c.h), interpolation=cv2.INTER_AREA))

    def gris(self, q):
        if q not in self._gris:
            self._gris[q] = cv2.GaussianBlur(cv2.cvtColor(self.image(q), cv2.COLOR_BGR2GRAY), (0, 0), 0.8)
        return self._gris[q]

    def projeter(self, q, P):
        """Pixels et profondeur. Un point très loin de l'axe passe derrière (profondeur -1) : la
        distorsion n'y vaut plus rien et peut le replier au milieu de la photo."""
        c = self.cams[q]
        X = self.frame.to_colmap(P)
        u, v, z = c.project(X)
        Y = X @ c.R.T + c.t
        hors = np.hypot(Y[..., 0], Y[..., 1]) * c.f > 1.3 * np.hypot(c.w, c.h) / 2 * np.maximum(z, 1e-9)
        return np.stack([u, v], -1), np.where(hors, -1.0, z * self.frame.s)

    def rayon(self, q, uv):
        """Direction unitaire (repère salle) du pixel uv."""
        c = self.cams[q]
        x = cv2.undistortPoints(np.array([[uv]], float), c.K_cv(), np.array([c.k, c.k2, 0, 0]))[0, 0]
        d = self.frame.A @ (c.R.T @ np.array([*x, 1.0]))
        return d / np.linalg.norm(d)


def trianguler_reperes(photos, vues):
    """vues = [(photo, x, y)] -> position, écart type (m), écart en pixels par vue."""
    D = [(photos.indice(n), np.array([x, y], float)) for n, x, y in vues]
    C = np.array([photos.C[q] for q, _ in D])
    d = np.array([photos.rayon(q, uv) for q, uv in D])
    M = np.eye(3)[None] - d[:, :, None] * d[:, None, :]
    X = np.linalg.lstsq(M.sum(0), np.einsum("nij,nj->i", M, C), rcond=None)[0]
    for _ in range(8):
        r, J = [], []
        for q, uv in D:
            p0 = photos.projeter(q, X[None])[0][0]
            J.append(np.array([(photos.projeter(q, (X + e)[None])[0][0] - p0) / 1e-4 for e in np.eye(3) * 1e-4]).T)
            r.append(uv - p0)
        r, J = np.concatenate(r), np.concatenate(J)
        dx = np.linalg.lstsq(J.T @ J + 1e-6 * np.eye(3), J.T @ r, rcond=None)[0]
        X = X + dx
        if np.linalg.norm(dx) < 1e-6:
            break
    s = max(2.0, float(np.sqrt((r ** 2).sum() / max(1, len(r) - 3))))   # pointage à 2 px près au mieux
    cov = np.linalg.pinv(J.T @ J) * s * s
    return X, float(np.sqrt(np.trace(cov))), np.linalg.norm(r.reshape(-1, 2), axis=1)


def troncons(modele, photos, seule=None):
    """Tronçons d'arêtes visibles : photo, sommets 3D (a, b), prisme, arête, fractions."""
    T, _, _ = modele.triangles()
    lignes = []
    f = np.linspace(0.02, 0.98, N_ECH)
    for k, p in enumerate(modele.prismes):
        S = p.sommets()
        for e, (a, b, fv) in enumerate(p.aretes()):
            if seule is not None and seule != (k, e):
                continue
            lignes.append((k, e, S[a], S[b], np.array([p.normale(x) for x in fv])))
    A = np.array([x[2] for x in lignes])
    B = np.array([x[3] for x in lignes])
    N = np.array([x[4] for x in lignes])
    X = A[:, None] + f[None, :, None] * (B - A)[:, None]
    out = []
    for q, cam in enumerate(photos.cams):
        uv, z = photos.projeter(q, X.reshape(-1, 3))
        uv, z = uv.reshape(len(A), N_ECH, 2), z.reshape(len(A), N_ECH)
        dans = (z > 0.2) & (uv[..., 0] > 4) & (uv[..., 1] > 4) & (uv[..., 0] < cam.w - 5) & (uv[..., 1] < cam.h - 5)
        vers = photos.C[q] - X
        face = (np.einsum("eij,efj->eif", vers, N) > 0.01).any(-1)
        ok = dans & face
        ie, ii = np.nonzero(ok)
        if not len(ie):
            continue
        cc = caches(np.repeat(photos.C[q][None], len(ie), 0), X[ie, ii], T)
        ok[ie[cc], ii[cc]] = False
        for e in np.unique(ie):
            for i in range(0, N_ECH - 1, 2):
                if ok[e, i:i + 3].all() and np.linalg.norm(uv[e, i + 2] - uv[e, i]) > 25:
                    out.append((q, lignes[e][0], lignes[e][1], f[i], f[i + 2]))
    return out


def profils(modele, photos, tr, rayon):
    """Contraste en travers de chaque tronçon : décalages o (px), |dérivée| (tronçon, o), normales."""
    S = [p.sommets() for p in modele.prismes]
    AR = [p.aretes() for p in modele.prismes]
    pas = 0.5
    o = np.arange(-rayon - 3, rayon + 3 + pas, pas)
    D = np.zeros((len(tr), len(o)), np.float32)
    nor = np.zeros((len(tr), 2))
    par_photo = {}
    for i, t in enumerate(tr):
        par_photo.setdefault(t[0], []).append(i)
    s = np.linspace(0, 1, M_LONG)
    for q, idx in par_photo.items():
        X = []
        for i in idx:
            _, k, e, f0, f1 = tr[i]
            a, b, _ = AR[k][e]
            X.append(S[k][a] + (f0 + s * (f1 - f0))[:, None] * (S[k][b] - S[k][a]))
        uv, _ = photos.projeter(q, np.array(X))
        t = uv[:, -1] - uv[:, 0]
        n = np.c_[-t[:, 1], t[:, 0]] / np.linalg.norm(t, axis=1)[:, None]
        g = uv[:, :, None] + o[None, None, :, None] * n[:, None, None]
        m = g.reshape(-1, len(o), 2).astype(np.float32)
        val = cv2.remap(photos.gris(q), m[..., 0], m[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        prof = val.reshape(len(idx), M_LONG, len(o)).astype(np.float32).mean(1)
        prof = cv2.GaussianBlur(prof, (0, 0), 1.6 / pas * 0.6, borderType=cv2.BORDER_REPLICATE)
        D[idx] = np.abs(np.gradient(prof, pas, axis=1))
        nor[idx] = n
    return o, D, nor


def mesurer(modele, photos, tr, rayon, francs=False):
    """Écart (px, en travers de l'arête) entre le contraste réel et chaque tronçon ; nan si rien."""
    o, d, nor = profils(modele, photos, tr, rayon)
    if not len(tr):
        return np.zeros(0), nor
    zone = np.abs(o) <= rayon
    j = np.clip((d * np.exp(-0.5 * (o / (0.6 * rayon)) ** 2) * zone).argmax(1), 1, len(o) - 2)
    r = np.arange(len(tr))
    bon = (d[r, j] > 0.5) & (d[r, j] > 3 * np.median(d[:, zone], axis=1))
    y0, y1, y2 = d[r, j - 1], d[r, j], d[r, j + 1]
    den = y0 - 2 * y1 + y2
    den = np.where(np.abs(den) > 1e-9, den, 1e9)
    if francs:      # contraste franc, bien au-dessus du grain de la surface
        c = np.clip(d[r, j] - 2 * np.median(d, axis=1), 0, None)
        bon &= c / (c + 2.0) > 0.25
    return np.where(bon, o[j] + np.clip(0.5 * (y0 - y2) / den, -1, 1) * (o[1] - o[0]), np.nan), nor


def voter(modele, photos, portee, tours, x0, seuls=None, doute=None):
    """Recherche large, une face à la fois : la position où le plus d'arêtes, sur le plus de
    photos, tombent ensemble sur un contraste. Une texture ne peut pas l'emporter : ses contrastes
    ne tombent pas au même endroit d'une photo à l'autre."""
    delta = np.arange(-portee, portee + 1e-9, 0.0025)
    doute = np.full(len(x0), DOUTE_M) if doute is None else doute
    for _ in range(tours):
        tr = troncons(modele, photos)
        o, d, nor = profils(modele, photos, tr, 80)
        fond = np.median(d, axis=1)[:, None]
        sc = np.clip(d - 2 * fond, 0, None)
        sc = sc / (sc + 2.0)
        J, _, _ = _systeme(modele, photos, tr, np.zeros(len(tr)), nor)
        x = modele.lire()
        ph = np.array([t[0] for t in tr])
        for q in range(len(x)) if seuls is None else seuls:
            i = np.nonzero(np.abs(J[:, q]) > 50)[0]
            if len(set(ph[i])) < 3:
                continue
            k = np.round((J[i, q][:, None] * delta[None] - o[0]) / (o[1] - o[0])).astype(int)
            hors = (k < 0) | (k >= len(o))
            v = sc[i[:, None], np.clip(k, 0, len(o) - 1)]
            v = np.where(hors, sc[i].mean(1)[:, None], v)
            # une voix par photo
            n = np.bincount(ph[i], minlength=len(photos.cams))[ph[i]]
            y = cv2.GaussianBlur((v / n[:, None]).sum(0)[None], (0, 0), 1.2, borderType=cv2.BORDER_REPLICATE)[0]
            y /= len(set(ph[i]))
            b = int((y * np.exp(-0.5 * ((x[q] + delta - x0[q]) / doute[q]) ** 2)).argmax())
            if y[b] < 0.2 or y[b] < 1.1 * y[len(delta) // 2]:
                continue
            y_q = x.copy()
            y_q[q] += delta[b]
            modele.ecrire(y_q)
            if all(p.valide() for p in modele.prismes):
                x = y_q
            modele.ecrire(x)


def voter_paires(modele, photos, x0, portee=0.12, pas=0.01, seuls=None, doute=None):
    """Comme voter(), pour deux faces voisines à la fois : une arête est à la rencontre de deux
    faces, et la chercher avec l'une des deux mal placée peut tromper."""
    delta = np.arange(-portee, portee + 1e-9, pas)
    doute = np.full(len(x0), DOUTE_M) if doute is None else doute
    a, b = (g.ravel() for g in np.meshgrid(delta, delta, indexing="ij"))
    for k, p in enumerate(modele.prismes):
        n = len(p.n)
        for f1, f2 in [(i, n) for i in range(n)] + [(i, (i + 1) % n) for i in range(n)]:
            q1, q2 = modele.lien[(k, f1)], modele.lien[(k, f2)]
            if modele.par[q1][0] != k or modele.par[q2][0] != k or (seuls is not None and not {q1, q2} & set(seuls)):
                continue
            # la seule arête commune aux deux faces, sur toutes les photos
            e = next(j for j, x in enumerate(p.aretes()) if set(x[2]) == {f1, f2})
            tr = troncons(modele, photos, (k, e))
            if len({t[0] for t in tr}) < 3:
                continue
            o, d, nor = profils(modele, photos, tr, 80)
            sc = np.clip(d - 2 * np.median(d, axis=1)[:, None], 0, None)
            sc = cv2.GaussianBlur(sc / (sc + 2.0), (0, 0), 3.0, borderType=cv2.BORDER_REPLICATE)
            J, _, _ = _systeme(modele, photos, tr, np.zeros(len(tr)), nor, (q1, q2))
            v = np.round((J[:, q1][:, None] * a + J[:, q2][:, None] * b - o[0]) / (o[1] - o[0])).astype(int)
            hors = (v < 0) | (v >= len(o))
            y = np.where(hors, sc.mean(1)[:, None], np.take_along_axis(sc, np.clip(v, 0, len(o) - 1), 1))
            ph = np.array([t[0] for t in tr])
            y = (y / np.bincount(ph)[ph][:, None]).sum(0) / len(set(ph.tolist()))
            x = modele.lire()
            poids = np.exp(-0.5 * (((x[q1] + a - x0[q1]) / doute[q1]) ** 2 + ((x[q2] + b - x0[q2]) / doute[q2]) ** 2))
            j = int((y * poids).argmax())
            if y[j] < 0.25 or y[j] < 1.3 * y[len(a) // 2]:      # pas nettement mieux qu'ici : on ne bouge pas
                continue
            z = x.copy()
            z[q1] += a[j]
            z[q2] += b[j]
            modele.ecrire(z)
            if not all(w.valide() for w in modele.prismes):
                modele.ecrire(x)


def appui_scan(modele, scan):
    """Écart signé médian de la surface scannée à chaque face, quand le scan l'appuie."""
    if scan is None:
        return []
    P, N = scan
    out = []
    for k, p in enumerate(modele.prismes):
        C = p.coins()
        for i in range(len(p.n) + 2):
            if modele.par[modele.lien[(k, i)]] != (k, i):
                continue
            nf = p.normale(i)
            horiz = i >= len(p.n)
            val = p.c[i] if not horiz else (p.haut if i == len(p.n) else p.bas)
            ax = np.array([*p.n[i], 0.0]) if not horiz else np.array([0, 0, 1.0])
            d = P @ ax - val
            m = (np.abs(d) < 0.06) & (N @ nf > 0.9)
            if horiz:
                m[m] = cv2_dans(P[m][:, :2], C, -0.03)
            else:
                a, b = C[i], C[(i + 1) % len(C)]
                L = np.linalg.norm(b - a)
                s = (P[m][:, :2] - a) @ ((b - a) / L)
                m[m] = (s > 0.03) & (s < L - 0.03) & (P[m][:, 2] > p.bas + 0.03) & (P[m][:, 2] < p.haut - 0.03)
            if m.sum() >= 60:
                out.append((modele.lien[(k, i)], float(np.median(d[m])), int(m.sum())))
    return out


def cv2_dans(P, C, marge):
    c = C.astype(np.float32).reshape(-1, 1, 2)
    return np.array([cv2.pointPolygonTest(c, (float(x), float(y)), True) > marge for x, y in P], bool)


def rattacher(modele, photos, reperes):
    """Coins pointés [(nom du volume, vues)] -> [(objet, sommet, [(photo, uv)])] : le sommet de ce
    volume qui se projette au plus près des pointages, sauf si aucun n'est assez proche ou si deux
    s'y disputent. Les volumes qui partagent ce sommet en profitent aussi."""
    S = [p.sommets() for p in modele.prismes]
    P, ob = np.concatenate(S), [(k, v) for k, x in enumerate(S) for v in range(len(x))]
    out = []
    for nom, vues in reperes:
        vues = [(photos.indice(n), np.array([x, y], float)) for n, x, y in vues]
        e = np.zeros(len(P))
        for q, uv in vues:
            pr, z = photos.projeter(q, P)
            e = np.maximum(e, np.where(z > 0.05, np.linalg.norm(pr - uv, axis=1), np.inf))
        a = min((i for i, (k, _) in enumerate(ob) if modele.prismes[k].nom == nom), key=lambda i: e[i], default=None)
        if a is None:
            continue
        autres = np.linalg.norm(P - P[a], axis=1) > 0.02
        meme = np.array([k == ob[a][0] for k, _ in ob])
        if e[a] < RATTACHE_PX and e[a] < 0.6 * np.min(e[autres & meme], initial=np.inf):
            out += [(*ob[b], vues) for b in np.nonzero(~autres)[0]]
    return out


def _pointages(modele, photos, coins):
    """Écarts (px) des sommets rattachés à leurs pointages, et leur dérivée par paramètre."""
    x, h = modele.lire(), 1e-4
    S0 = [p.sommets() for p in modele.prismes]
    J = np.zeros((sum(2 * len(v) for _, _, v in coins), len(x)))
    r = np.zeros(len(J))
    l, lignes = 0, []
    for k, v, vues in coins:
        for q, uv in vues:
            X = S0[k][v]
            pr, _ = photos.projeter(q, np.r_[X[None], X + np.eye(3) * h])
            r[l:l + 2] = uv - pr[0]
            lignes.append((l, k, v, ((pr[1:] - pr[0]) / h).T))
            l += 2
    for j in range(len(x)):
        y = x.copy()
        y[j] += h
        modele.ecrire(y)
        dS = [(p.sommets() - s) / h for p, s in zip(modele.prismes, S0)]
        for l, k, v, g in lignes:
            J[l:l + 2, j] = g @ dS[k][v]
    modele.ecrire(x)
    return J, r


def _poids(r):
    e = np.repeat(np.linalg.norm(r.reshape(-1, 2), axis=1), 2)
    return 1 / (1 + (e / (4 * POINTAGE_PX)) ** 2) ** 2 / POINTAGE_PX ** 2


def poser(modele, photos, coins):
    """Place les faces d'après les seuls coins pointés, tous ensemble : une face partagée par
    plusieurs coins en profite, même si chacun, pris seul, est mal fixé en profondeur.
    Renvoie l'écart type de chaque paramètre."""
    x0 = modele.lire()
    if not coins:
        return np.full(len(x0), DOUTE_M)
    # volume de biais par rapport au repère : sa direction vient de l'IA, à affiner aussi. Un volume
    # droit garde celle que le moteur a mesurée.
    libres = [g for g in modele.groupes() if np.abs(modele.prismes[g[0]].n).min(1).max() > 1e-6
              and len({(k, v % len(modele.prismes[k].n)) for k, v, _ in coins if k in g}) >= 2]
    n, m = len(x0), len(libres)
    tourne = np.zeros(m)
    P = np.diag(np.r_[np.full(n, 1 / DOUTE_POSE_M ** 2), np.full(m, 1 / math.radians(1.5) ** 2)])
    for _ in range(12):
        x = modele.lire()
        J, r = _pointages(modele, photos, coins)
        for g in libres:
            modele.tourner(g, 1e-4)
            J = np.c_[J, (r - _pointages(modele, photos, coins)[1]) / 1e-4]
            modele.tourner(g, -1e-4)
        w = _poids(r)
        H = J.T @ (w[:, None] * J) + P
        dx = np.linalg.solve(H, J.T @ (w * r) + P @ np.r_[x0 - x, -tourne])
        avant = [(p.n, p.c, p.bas, p.haut) for p in modele.prismes]
        for _ in range(5):
            modele.ecrire(x + dx[:n])
            for g, a in zip(libres, dx[n:]):
                modele.tourner(g, a)
            if all(p.valide() for p in modele.prismes):
                x0 = x0 + (modele.lire() - x - dx[:n])      # la rotation change les cotes, pas la confiance
                tourne += dx[n:]
                break
            for p, (a, b, c, d) in zip(modele.prismes, avant):
                p.n, p.c, p.bas, p.haut = a, b.copy(), c, d
            dx = dx / 2
        if np.abs(dx).max() < 1e-4:
            break
    H = np.linalg.inv(np.linalg.inv(H)[:n, :n])
    return np.clip(np.sqrt(np.diag(np.linalg.inv(H))), ANCRE_M, DOUTE_M)


def caler(modele, photos, scan=None, rayons=(12, 8, 5), reperes=()):
    """Ajuste tous les paramètres. Renvoie le bilan par paramètre et par objet. `reperes` : coins
    pointés, chacun (volume, [(photo, x, y), ...]) ; ils placent les faces, puis les retiennent."""
    propose = modele.lire()
    coins = rattacher(modele, photos, reperes)
    doute = poser(modele, photos, coins)
    x0 = modele.lire()
    voter(modele, photos, 0.12, 2, x0, doute=doute)
    voter_paires(modele, photos, x0, doute=doute)
    voter(modele, photos, 0.12, 1, x0, doute=doute)
    voter(modele, photos, 0.04, 2, x0, doute=doute)
    _affiner(modele, photos, scan, rayons, coins)
    for _ in range(3):      # faces encore mal confirmées : nouvelle recherche, voisines bien placées
        b = bilan(modele, photos, scan, coins=coins)
        faibles = [q for q, f in enumerate(b["_par"]) if not f["mesure"]]
        if not faibles:
            break
        voter_paires(modele, photos, x0, seuls=faibles, doute=doute)
        voter(modele, photos, 0.04, 1, x0, doute=doute)
        _affiner(modele, photos, scan, rayons, coins)
    # une face que les photos ne confirment pas reste où l'IA l'a mise : un calage sans appui dérive
    b, x = bilan(modele, photos, scan, propose, coins), modele.lire()
    retour = [q for q, f in enumerate(b["_par"]) if not f["mesure"] and f["confirme_pct"] < DERIVE_PCT
              and abs(x[q] - x0[q]) > 0.02]
    if retour:
        z = x.copy()
        z[retour] = x0[retour]
        modele.ecrire(z)
        if all(p.valide() for p in modele.prismes):
            return bilan(modele, photos, scan, propose, coins)
        modele.ecrire(x)
    return b


def _affiner(modele, photos, scan, rayons, coins=()):
    for R in rayons:
        for _ in range(2):
            tr = troncons(modele, photos)
            ec, nor = mesurer(modele, photos, tr, R)
            x = modele.lire()
            J, r, w = _systeme(modele, photos, tr, ec, nor)
            H = J.T @ (w[:, None] * J)
            g = J.T @ (w * r)
            for q, d, _ in appui_scan(modele, scan):       # surface scannée : 1 cm
                H[q, q] += 1 / 0.01 ** 2
                g[q] += d / 0.01 ** 2
            if coins:
                Jc, rc = _pointages(modele, photos, coins)
                wc = _poids(rc)
                H += Jc.T @ (wc[:, None] * Jc)
                g += Jc.T @ (wc * rc)
            H += np.eye(len(x)) / 0.05 ** 2                # pas de saut de plus de quelques cm par tour
            dx = np.clip(np.linalg.solve(H, g), -0.08, 0.08)
            for _ in range(5):
                modele.ecrire(x + dx)
                if all(p.valide() for p in modele.prismes):
                    break
                dx = dx / 2
            else:
                modele.ecrire(x)


def _systeme(modele, photos, tr, ec, nor, seuls=None):
    x = modele.lire()
    S0 = [p.sommets() for p in modele.prismes]
    h = 1e-4
    dS = []
    for q in range(len(x)):
        if seuls is not None and q not in seuls:
            dS.append(None)
            continue
        y = x.copy()
        y[q] += h
        modele.ecrire(y)
        dS.append([(p.sommets() - s) / h for p, s in zip(modele.prismes, S0)])
    modele.ecrire(x)
    AR = [p.aretes() for p in modele.prismes]
    idx = np.nonzero(np.isfinite(ec))[0]
    J = np.zeros((len(idx), len(x)))
    for l, i in enumerate(idx):
        q, k, e, f0, f1 = tr[i]
        a, b, _ = AR[k][e]
        f = (f0 + f1) / 2
        X = (1 - f) * S0[k][a] + f * S0[k][b]
        uv, _ = photos.projeter(q, np.r_[X[None], X + np.eye(3) * h])
        g = nor[i] @ ((uv[1:] - uv[0]).T / h)
        for j in range(len(x)):
            if dS[j] is None:
                continue
            v = (1 - f) * dS[j][k][a] + f * dS[j][k][b]
            if v.any():
                J[l, j] = g @ v
    r = ec[idx]
    s = max(1.0, 1.4826 * float(np.median(np.abs(r))) if len(r) else 1.0)
    w = 1 / (1 + (r / (2 * s)) ** 2) ** 2 / s ** 2
    # tronçons d'une même photo : pas indépendants, poids partagé
    if len(idx):
        n = np.bincount([tr[i][0] for i in idx], minlength=len(photos.cams))
        w = w / np.sqrt(np.maximum(1, n[[tr[i][0] for i in idx]]))
    return J, r, w


def bilan(modele, photos, scan=None, x0=None, coins=()):
    """État de chaque face et de chaque objet, décidé par les mesures seulement."""
    tr = troncons(modele, photos)
    ec, nor = mesurer(modele, photos, tr, 12, francs=True)
    J, r, w = _systeme(modele, photos, tr, ec, nor)
    o, d, _ = profils(modele, photos, tr, 40)
    net = np.clip(d - 2 * np.median(d, axis=1)[:, None], 0, None)[:, np.abs(o) <= 1.5].max(1) if len(tr) else np.zeros(0)
    net = net / (net + 2.0)
    Jt, _, _ = _systeme(modele, photos, tr, np.zeros(len(tr)), nor)
    app = {q: (d, n) for q, d, n in appui_scan(modele, scan)}
    x = modele.lire()
    H = J.T @ (w[:, None] * J) + np.eye(len(x)) / 1.0 ** 2
    for q in app:
        H[q, q] += 1 / 0.01 ** 2
    sig = np.sqrt(np.diag(np.linalg.inv(H)))
    idx = np.nonzero(np.isfinite(ec))[0]
    pres = np.abs(r) < 2.5
    par = []
    for q in range(len(x)):
        # vues qui fixent vraiment ce paramètre : au moins 20 px par 10 cm, contraste sur l'arête
        m = pres & (np.abs(J[:, q]) > 50)
        nb = len({tr[idx[i]][0] for i in np.nonzero(m)[0]})
        pct = round(100 * float(m.sum()) / max(1, int((np.abs(Jt[:, q]) > 50).sum())))
        t = np.nonzero(np.abs(Jt[:, q]) > 50)[0]
        nettete = round(100 * float(net[t].mean())) if len(t) else 0
        ok = sig[q] < 0.015 and ((nb >= 3 and pct >= CONFIRME_PCT and nettete >= NETTETE_PCT) or q in app)
        par.append(dict(photos=nb, confirme_pct=pct, nettete_pct=nettete, ecart_type_cm=round(100 * float(sig[q]), 2), scan=q in app, mesure=bool(ok)))
    if coins:       # arêtes et coin pointé se contredisent : au moins un des deux se trompe
        Jc, rc = _pointages(modele, photos, coins)
        for l in np.nonzero(np.linalg.norm(rc.reshape(-1, 2), axis=1) > 4 * POINTAGE_PX)[0]:
            for q in np.nonzero(np.abs(Jc[2 * l:2 * l + 2]).max(0) > 50)[0]:
                par[q]["mesure"] = False
    objets = []
    for k, p in enumerate(modele.prismes):
        ii = [i for i, t in enumerate(tr) if t[1] == k]
        conf = [i for i in ii if np.isfinite(ec[i]) and abs(ec[i]) < 2.5]
        qs = sorted({modele.lien[(k, i)] for i in range(len(p.n) + 2)})
        propres = [q for q in qs if modele.par[q][0] == k]
        nb = sum(par[q]["mesure"] for q in propres)
        pct = round(100 * len(conf) / max(1, len(ii)))
        etat = "deviné"
        if ii and (not propres or nb == len(propres)) and pct >= 50:
            etat = "mesuré"
        elif ii and (pct >= 50 or (pct >= 35 and nb * 2 >= len(propres))):
            etat = "estimé"
        if p.suppose and etat == "mesuré":
            etat = "estimé"
        faces = {}
        for i in range(len(p.n) + 2):
            q = modele.lien[(k, i)]
            nom = f"côté {i + 1}" if i < len(p.n) else ("haut" if i == len(p.n) else "bas")
            faces[nom] = dict(par[q], collee_a_la_salle=modele.par[q][0] != k)
            if x0 is not None and len(x0) == len(x):
                faces[nom]["deplacement_cm"] = round(100 * float(x[q] - x0[q]), 1)
        objets.append(dict(p.json(), etat=etat, aretes_confirmees_pct=pct, troncons=len(ii), faces=faces))
    return dict(objets=objets, ecart_median_px=round(float(np.median(np.abs(r))), 2) if len(r) else None,
                _par=par, _troncons=[(t[0], t[1], t[2], t[3], t[4], bool(np.isfinite(e) and abs(e) < 2.5))
                           for t, e in zip(tr, ec)])


def surface_vue(modele, photos, pas=0.04):
    """Surface du modèle vue par au moins une photo, en carreaux : (V, F, objet de chaque face).
    Les faces cachées (dessous d'une marche, mur derrière un gradin) n'y sont pas."""
    T, ob, _ = modele.triangles(detail=True)
    # arène : carreaux un peu plus grands, sinon dix millions de carreaux et des heures de calcul
    aire = float(np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1).sum() / 2)
    pas = max(pas, math.sqrt(2 * aire / CARREAUX_MAX))
    V, F, O = [], [], []
    base = 0
    pile = list(zip(T, ob))
    while pile:
        t, o = pile.pop()
        cotes = np.linalg.norm(t[[1, 2, 0]] - t, axis=1)
        L, i = cotes.max(), int(cotes.argmax())
        # triangle très allongé (mur d'un long couloir) : coupé en deux, sinon des carreaux minuscules
        if L > 4 * pas and L * L > 4 * np.linalg.norm(np.cross(t[1] - t[0], t[2] - t[0])):
            m = (t[i] + t[(i + 1) % 3]) / 2
            pile += [(np.array([t[i], m, t[(i + 2) % 3]]), o), (np.array([m, t[(i + 1) % 3], t[(i + 2) % 3]]), o)]
            continue
        n = max(1, int(math.ceil(L / pas)))
        ij = [(i, j) for i in range(n + 1) for j in range(n + 1 - i)]
        num = {c: q for q, c in enumerate(ij)}
        g = np.array(ij, float) / n
        V.append(t[0] + g[:, :1] * (t[1] - t[0]) + g[:, 1:] * (t[2] - t[0]))
        f = [(num[i, j], num[i + 1, j], num[i, j + 1]) for i, j in ij if i + j < n]
        f += [(num[i + 1, j], num[i + 1, j + 1], num[i, j + 1]) for i, j in ij if i + j < n - 1]
        F.append(np.array(f) + base)
        O.append(np.full(len(f), o))
        base += len(ij)
    V, F, O = np.concatenate(V), np.concatenate(F), np.concatenate(O)
    c = V[F].mean(1)
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
    vu = np.zeros(len(F), bool)

    def voir(q):
        cam = photos.cams[q]
        i = np.nonzero(~vu)[0]
        i = i[np.sum((photos.C[q] - c[i]) * n[i], axis=1) > 0.01]
        if not len(i):
            return
        uv, z = photos.projeter(q, c[i])
        i = i[(z > 0.1) & (uv[:, 0] >= 0) & (uv[:, 1] >= 0) & (uv[:, 0] < cam.w) & (uv[:, 1] < cam.h)]
        vu[i[~caches_par_objet(np.repeat(photos.C[q][None], len(i), 0), c[i], T, ob, 0.01)]] = True
    # l'ordre des photos ne change rien au résultat : une surface vue une fois le reste
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as ex:
        list(ex.map(voir, range(len(photos.cams))))
    return V, F[vu], O[vu]


def _normales(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    a = np.linalg.norm(n, axis=1)
    return n / np.maximum(a, 1e-12)[:, None], a / 2


def rapprocher(Vm, Fm, O, P, N, portee=0.12, rayon=1.0):
    """Décale chaque face du modèle de l'IA vers la surface sûre voisine : dans un même plan,
    l'écart relevé là où le scan existe vaut aussi à côté, de moins en moins jusqu'à `rayon` m."""
    n = _normales(Vm, Fm)[0]
    c = Vm[Fm].mean(1)
    Vr = Vm.copy()
    # un groupe par plan : même objet, même direction, même position (2 cm)
    ng = np.round(n * 50) / 50
    _, u = np.unique(np.c_[O, np.round(n * 50), np.round(np.sum(c * ng, axis=1) / 0.02)].astype(int), axis=0,
                     return_inverse=True)
    u = u.reshape(-1)
    for k in range(u.max() + 1 if len(u) else 0):
        t = np.flatnonzero(u == k)
        n0 = n[t[0]]
        lo, hi = c[t].min(0) - 0.1, c[t].max(0) + 0.1
        h = P @ n0 - c[t[0]] @ n0
        q = np.flatnonzero((np.abs(h) < portee) & (np.abs(N @ n0) > 0.8))
        X = P[q] - h[q, None] * n0
        q = q[np.all((X > lo) & (X < hi), axis=1)]
        if len(q) < 200:
            continue
        # échantillon régulier sur le plan (un point par case) : le même, que le reste du modèle change ou non
        cote = max(0.05, math.sqrt(np.prod(np.sort(np.ptp(P[q], 0))[1:]) / 2500))
        q = q[np.unique(np.floor(P[q] / cote).astype(int), axis=0, return_index=True)[1]]
        q = q[np.argsort(h[q])]                              # écarts croissants : médiane pondérée
        X, e = (P[q] - h[q, None] * n0).astype(np.float32), h[q]
        v = np.unique(Fm[t])
        for b in range(0, len(v), 4000):
            Y = Vm[v[b:b + 4000]].astype(np.float32)
            D = np.maximum((Y ** 2).sum(1)[:, None] + (X ** 2).sum(1)[None] - 2 * Y @ X.T, 0)
            w = np.cumsum((D + 0.15 ** 2) ** -1.5, axis=1)
            j = (w < w[:, -1:] / 2).sum(1)
            Vr[v[b:b + 4000]] += (e[j] * np.exp(-D.min(1) / rayon ** 2))[:, None] * n0
    return Vr


def _semer(V, F, pas=0.02, graine=0, maxi=1_500_000):
    """Points répartis sur les faces (un par carré de `pas`), avec leur normale."""
    n, a = _normales(V, F)
    if not len(F) or a.sum() <= 0:
        return np.zeros((0, 3)), np.zeros((0, 3))
    rng = np.random.default_rng(graine)
    f = rng.choice(len(F), int(min(max(a.sum() / pas ** 2, 100), maxi)), p=a / a.sum())
    r = rng.random((len(f), 2))
    r = np.where(r.sum(1, keepdims=True) > 1, 1 - r, r)
    A, B, C = (V[F[f, i]] for i in range(3))
    return A + r[:, :1] * (B - A) + r[:, 1:] * (C - A), n[f]


def fusionner(V, F, Vm, Fm, O, modele, oui=None, non=None, lidar=None, portee=0.12, miette_m2=0.02):
    """Le scan partout où il est sûr, les surfaces de l'IA seulement dans ses trous.

    oui, non : photos qui confirment chaque face du scan, et qui voient à travers (nettoyage.voix) ;
    sans elles, tout le scan est tenu pour sûr. lidar : (points, normales) mesurés par l'iPhone.
    Une face peu sûre du scan ne reste que loin de toute surface de l'IA (objet non dessiné)."""
    from .confiance import Voisins
    from .nettoyage import morceaux, sans_mouchetures
    s = modele.prismes[0]
    n, a = _normales(V, F)
    c = V[F].mean(1)
    dehors = (c[:, 2] < s.bas - 0.1) | (c[:, 2] > s.haut + 0.1)
    dehors[~dehors] = ~cv2_dans(c[~dehors][:, :2], s.coins(), -0.1)
    sur = ~dehors
    if oui is not None:
        sur &= (oui >= 2) & (non <= oui)
    # une miette isolée ne fait pas une surface : là où l'IA en a une, elle la remplace
    i, A = morceaux(V, F)
    d = Voisins(Vm[Fm].mean(1)).query(c)[0][:, 0]
    pres = d < portee
    sur &= ~(pres & (A[i] < miette_m2))
    # ni mouchetures sûres dans une zone à refaire, ni petits trous dans une bonne surface
    sur &= ~(pres & ~dehors & sur & ~sans_mouchetures(V, F, sur, miette_m2))
    sur = ~sans_mouchetures(V, F, ~sur, miette_m2) & ~dehors
    P, N = _semer(V, F[sur])
    if lidar is not None and len(lidar[0]):
        P, N = np.r_[P, lidar[0]], np.r_[N, lidar[1]]
    Vr = rapprocher(Vm, Fm, O, P, N, portee) if len(P) else Vm
    garde = sur | ~(dehors | pres)
    # carreau de l'IA inutile : une surface sûre passe devant ou derrière lui, à peu près parallèle
    P, N = _semer(V, F[garde & sur], 0.015, maxi=3_000_000)
    # deux fois l'écart moyen entre points : pas de faux trou dans le semis, ni fissure au raccord
    r_trou = max(0.03, 2 * math.sqrt(a[garde & sur].sum() / max(len(P), 1)))
    nm, am = _normales(Vr, Fm)
    cm = Vr[Fm].mean(1)
    couvert = np.zeros(len(Fm), bool)
    if len(P):
        vo = Voisins(P)
        couvert[:] = True
        proche = vo.query(cm)[0][:, 0] < portee + 0.05
        couvert[proche] = False
        loin = ~proche
        for e in np.arange(-portee, portee + 1e-6, 0.04):
            r = np.flatnonzero(~couvert)
            if not len(r):
                break
            dd, ii = (x[:, 0] for x in vo.query(cm[r] + e * nm[r]))
            couvert[r] = (dd < r_trou) & (np.abs(np.sum(N[ii] * nm[r], axis=1)) > 0.6)
        couvert &= ~loin
        couvert = ~sans_mouchetures(Vr, Fm, ~couvert, 0.004)      # carreaux épars sur le scan
    Fi = Fm[~couvert]
    Ff = np.r_[F[garde], Fi + len(V)]
    ia = np.r_[np.zeros(int(garde.sum()), bool), np.ones(len(Fi), bool)]
    u, inv = np.unique(Ff, return_inverse=True)
    return np.r_[V, Vr][u], inv.reshape(-1, 3), ia, dict(
        scan_garde_m2=round(float(a[garde].sum()), 2),
        scan_remplace_m2=round(float(a[~garde & ~dehors].sum()), 2),
        scan_hors_salle_m2=round(float(a[dehors].sum()), 2), ia_ajoute_m2=round(float(am[~couvert].sum()), 2))
