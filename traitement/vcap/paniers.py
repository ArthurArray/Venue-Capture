"""Paniers de basket (vcap ≥ 0.22.0) : retrouvés sur un scan ordinaire, sans IA.

Un panier est un objet normalisé (FIBA) : planche de 1,80 × 1,05 m, cercle de 45 cm à 3,05 m. Le scan
en garde la planche et des bouts de bras, mais perd le cercle. On cherche donc la planche dans les
points du scan, on la cale sur ses bords dans les photos, et on ne la garde que si le cercle est
bien visible à sa place sur les photos. Les bras et le socle, eux, changent d'un modèle à l'autre :
ils sont mesurés sur les points du scan."""
import warnings

import numpy as np

from .grilles import FACES

DEFAUTS = dict(actif=True, germe_min=0.45, distance_max_m=16.0, photos_min=4, cercle_min=0.45)
LARGE, BAS, EP = 1.80, 0.15, 0.05              # planche ; le cercle est 15 cm au-dessus de son bord bas
HAUTS = (1.05, 1.20)
RAYON, FIL, AVANCE = 0.235, 0.010, 0.375       # milieu du fil, demi-épaisseur, centre du cercle devant la planche


def _log(*a):
    print("[vcap] paniers :", *a, flush=True)


def _pave(P0, ax, u, x, w, z):
    """Pavé : x le long de ax, w le long de u, z ; P0 origine."""
    V = np.array([[x[0], w[0], z[0]], [x[1], w[0], z[0]], [x[1], w[1], z[0]], [x[0], w[1], z[0]],
                  [x[0], w[0], z[1]], [x[1], w[0], z[1]], [x[1], w[1], z[1]], [x[0], w[1], z[1]]], float)
    V = P0 + V[:, :1] * ax + V[:, 1:2] * u + V[:, 2:] * [0, 0, 1.0]
    return V, _vers_dehors(V, FACES)


def _vers_dehors(V, F):
    vol = (V[F[:, 0]] - V.mean(0)) * np.cross(V[F[:, 1]] - V.mean(0), V[F[:, 2]] - V.mean(0))
    return F if vol.sum() > 0 else F[:, ::-1]


def germes(P, N, X, sol, r):
    """Rectangles isolés de la taille d'une planche : [(note, ax, u, x, w)], ax vers le terrain."""
    c, out = 0.1, []
    for a in (0, 1):
        for sg in (1, -1):
            ax, u = X[a] * sg, X[1 - a]
            z = P[:, 2] - sol
            k = (z > 2.4) & (z < 4.5) & (N @ ax > 0.8)
            if k.sum() < 100:
                continue
            x, w, z = P[k] @ ax, P[k] @ u, z[k]
            x0, w0 = x.min() - 0.03, w.min() - 1.5
            nx, nw = int((x.max() - x0) / 0.03) + 2, int((w.max() - w0) / c) + 17
            q = np.zeros((nx, nw, 21), np.int32)
            np.add.at(q, (((x - x0) / 0.03).astype(int), ((w - w0) / c).astype(int), ((z - 2.4) / c).astype(int).clip(0, 20)), 1)
            H = q >= 2
            H = H | np.roll(H, 1, 0)
            I = np.pad(H.astype(np.float32).cumsum(1).cumsum(2), ((0, 0), (1, 0), (1, 0)))

            def S(i, j, di, dj):
                return I[:, i + di, j + dj] - I[:, i, j + dj] - I[:, i + di, j] + I[:, i, j]
            i = np.arange(2, nw - 21)
            d = S(i, 5, 18, 10)
            sc = d / 180 - (S(i - 2, 3, 22, 14) - d) / (22 * 14 - 180)
            while True:
                j = np.unravel_index(sc.argmax(), sc.shape)
                if sc[j] < r["germe_min"]:
                    break
                out.append((float(sc[j]), ax, u, x0 + j[0] * 0.03, w0 + (i[j[1]] + 9) * c))
                sc[max(0, j[0] - 12):j[0] + 13, max(0, j[1] - 12):j[1] + 13] = -9
    return sorted(out, key=lambda g: -g[0])


def _traits_planche(h):
    """Bords de la planche et du cadre de visée : points (w, z au-dessus du bas) et normales."""
    L = []
    for w0, w1, z0, z1 in ((-LARGE / 2, LARGE / 2, 0, h), (-0.295, 0.295, BAS, BAS + 0.45)):
        for a, b, n in (((w0, z0), (w1, z0), (0, 1)), ((w0, z1), (w1, z1), (0, 1)),
                        ((w0, z0), (w0, z1), (1, 0)), ((w1, z0), (w1, z1), (1, 0))):
            t = np.linspace(0.02, 0.98, 30)[:, None]
            L.append(np.c_[(1 - t) * a + t * np.array(b), np.tile(n, (30, 1))])
    return np.concatenate(L)


def _contraste(photos, q, A, B):
    """Écart de gris (logarithme) entre deux points voisins ; nan hors photo."""
    import cv2
    im = photos.gris(q)
    v = []
    for P in (A, B):
        uv, z = photos.projeter(q, P)
        ok = (z > 0.3) & (uv[:, 0] > 1) & (uv[:, 1] > 1) & (uv[:, 0] < im.shape[1] - 2) & (uv[:, 1] < im.shape[0] - 2)
        g = cv2.remap(im, uv[None, :, 0].astype(np.float32), uv[None, :, 1].astype(np.float32), cv2.INTER_LINEAR)[0]
        v.append(np.where(ok, np.log(g.astype(float) + 8), np.nan))
    return np.abs(v[0] - v[1])


def caler(photos, g, sol, r):
    """Planche calée sur ses bords dans les photos, puis cercle vérifié. dict ou None."""
    _, ax, u, x, w = g
    M = x * ax + w * u + np.array([0, 0, sol + 3.4])
    D = photos.C - M
    d = np.linalg.norm(D, axis=1)
    Q = [int(q) for q in np.argsort(d) if d[q] < r["distance_max_m"] and D[q] @ ax > 0.35 * d[q]]
    Z = np.array([0, 0, 1.0])

    def vu(q):
        uv, z = photos.projeter(q, M[None])
        c = photos.cams[q]
        return z[0] > 0 and 0 < uv[0, 0] < c.w and 0 < uv[0, 1] < c.h
    Q = [q for q in Q if vu(q)][:12]
    if len(Q) < r["photos_min"]:
        return None
    best = (-1, None)
    for h in HAUTS:
        T = _traits_planche(h)
        n = T[:, 2, None] * u + T[:, 3, None] * Z
        base = T[:, 0, None] * u + T[:, 1, None] * Z

        def note(dx, dw, dz, T=T, n=n, base=base):
            O = (x + dx) * ax + (w + dw) * u + Z * (sol + 2.90 + dz) + base
            V = [np.nanmean(np.minimum(_contraste(photos, q, O - 0.012 * n, O + 0.012 * n), 0.6)) for q in Q]
            return float(np.nanmean(V))
        p = np.zeros(3)
        if h > 1.1:
            p[2] = -0.15
        v = note(*p)
        for pas, tour in ((0.04, 4), (0.015, 3), (0.005, 3)):
            for _ in range(tour):
                avant = v
                for k in (1, 2, 0):
                    for e in np.arange(-4, 5) * pas:
                        t = p.copy()
                        t[k] += e
                        if abs(t[0]) > 0.08 or abs(t[1]) > 0.3 or abs(t[2]) > 0.3:
                            continue
                        s = note(*t)
                        if s > v:
                            v, p = s, t
                if v <= avant:
                    break
        if v > best[0]:
            best = (v, p, h)
    v, p, h = best
    x, w, bas = x + p[0], w + p[1], sol + 2.90 + p[2]
    a = np.linspace(0, 2 * np.pi, 72, endpoint=False)

    def confondu(q, K):
        """Points du cercle que la photo voit juste devant un trait de la planche : ils ne prouvent rien."""
        C0 = photos.C[q]
        k = (x - C0 @ ax) / np.minimum((K - C0) @ ax, -1e-6)
        H = C0 + k[:, None] * (K - C0)
        a_, b_ = np.abs(H @ u - w), H[:, 2] - bas
        pres = np.zeros(len(K), bool)
        for l, z0, z1 in ((LARGE / 2, 0, h), (0.27, BAS + 0.025, BAS + 0.425)):
            dans = (a_ < l + 0.07) & (b_ > z0 - 0.07) & (b_ < z1 + 0.07)
            pres |= dans & ((np.abs(a_ - l) < 0.07) | (np.abs(b_ - z0) < 0.07) | (np.abs(b_ - z1) < 0.07))
        return pres

    def cercle(de, dw, dz):
        O = (x + AVANCE + de) * ax + (w + dw) * u + Z * (bas + BAS + dz)
        rd = np.cos(a)[:, None] * ax + np.sin(a)[:, None] * u
        V = []
        for q in Q:
            # seulement les côtés du cercle qui passent devant autre chose que lui-même
            F, E1, E2 = (O + k * rd for k in (RAYON, RAYON - 0.03, RAYON + 0.03))
            c = np.fmin(_contraste(photos, q, F, E1), _contraste(photos, q, F, E2))
            c[confondu(q, F)] = np.nan
            vus = np.isfinite(c)
            if vus.sum() > 24:
                V.append(float((c[vus] > 0.06).mean()))        # part du tour où un trait se voit
        return float(np.mean(V)) if V else 0.0
    ici = max(cercle(e, dw, dz) for e in (-.02, 0, .02) for dw in (-.02, 0, .02) for dz in (-.02, 0, .02))
    ailleurs = np.median([cercle(e, dw, dz) for e in (0, .1) for dw in (-.2, -.1, .1, .2) for dz in (-.15, .12, .25)])
    return dict(ax=ax, u=u, x=x, w=w, bas=bas, h=h, note=v, cercle=ici, ailleurs=float(ailleurs), photos=len(Q), sol=sol)


def _etendue(v, c=0.03, jeu=2):
    """Bornes de la partie bien remplie d'une répartition : les points isolés ne comptent pas."""
    k = np.floor(v / c).astype(int)
    h = np.bincount(k - k.min()).astype(float)
    f = np.flatnonzero(h > 0.3 * np.median(h[h > 0.05 * h.max()]))
    L = np.split(f, np.flatnonzero(np.diff(f) > jeu) + 1)
    a = max(L, key=lambda a: h[a].sum())
    return float((a[0] + k.min()) * c), float((a[-1] + 1 + k.min()) * c)


def support(b, P, N):
    """Bras et socle derrière la planche, lus sur les points du scan : [(pavé, mesuré)]."""
    d, w, z = b["x"] - P @ b["ax"], P @ b["u"] - b["w"], P[:, 2] - b["sol"]
    k = (np.abs(w) < 1.3) & (d > 0.1) & (d < 5) & (z > 0.06) & (z < b["bas"] + b["h"] - b["sol"] + 0.2)
    d, w, z, n = d[k], w[k], z[k], N[k]
    out = dict(socle=None, bras=[])
    # bras : droite qui monte vers la planche, dans le plan (d, z)
    h = np.flatnonzero((z > 1.0) & (np.abs(w) < 0.7))
    if len(h) < 200:
        return out
    rng = np.random.default_rng(0)
    h = rng.choice(h, min(len(h), 6000), replace=False)
    Q = np.c_[d[h], z[h]]
    best = (0, None)
    for _ in range(600):
        i, j = rng.integers(0, len(Q), 2)
        t = Q[j] - Q[i]
        L = np.hypot(*t)
        if L < 0.7:
            continue
        t = t / L * (1 if t[1] > 0 else -1)
        if t[1] < 0.15:
            continue
        e = (Q - Q[i]) @ [-t[1], t[0]]
        s = (Q - Q[i]) @ t
        m = np.abs(e) < 0.10
        long = np.count_nonzero(np.bincount(((s[m] - s[m].min()) / 0.1).astype(int)) >= 3)
        v = long * 0.1 * np.sqrt(m.mean())
        if v > best[0]:
            best = (v, (Q[i], t))
    if best[1] is None or best[0] < 0.6:
        return out
    o, t = best[1]
    nn = np.array([-t[1], t[0]])
    A = np.c_[d, z]
    for _ in range(3):
        e = (A - o) @ nn
        m = (np.abs(e) < 0.13) & (z > 1.0) & (np.abs(w) < 0.7)
        _, _, vt = np.linalg.svd(A[m] - A[m].mean(0), full_matrices=False)
        t = vt[0] * np.sign(vt[0][1])
        nn = np.array([-t[1], t[0]])
        o = A[m].mean(0)
    e, s = (A - o) @ nn, (A - o) @ t
    m = (np.abs(e) < 0.14) & (z > 1.0) & (np.abs(w) < 0.7)
    e0, e1 = np.percentile(e[m], [4, 96])
    # haut du bras : prolongé jusque derrière la planche, sans la traverser
    c = np.bincount(((s[m] - s[m].min()) / 0.05).astype(int))
    f = np.flatnonzero(c >= max(3, 0.1 * np.median(c)))
    s1 = s[m].min() + 0.05 * (f[-1] + 1)
    s1 = min(s1, (EP + 0.02 - o[0]) / t[0]) if t[0] < 0 else s1
    # un ou plusieurs bras : amas le long de la planche
    m &= np.abs(n[:, 2]) < 0.95
    H = np.bincount(((w[m] + 0.7) / 0.02).astype(int).clip(0, 69), minlength=70).astype(float)
    H = np.convolve(H, [1, 1, 1], mode="same")
    g = np.flatnonzero(H > 0.35 * np.percentile(H, 97))
    lots = [(-0.7 + 0.02 * a[0], -0.7 + 0.02 * (a[-1] + 1)) for a in np.split(g, np.flatnonzero(np.diff(g) > 3) + 1)
            if H[a].sum() > 0.1 * H.sum() and len(a) >= 3]
    # socle : pavé au sol, au pied du bras
    zs = None
    bas = (z < 1.6) & (np.abs(w) < 1.3) & (np.abs(e) > 0.2) & (d > 0.3)
    nu = n @ b["u"]
    W = []
    for sg in (-1, 1):                                            # ses deux côtés
        q = bas & (nu * sg > 0.8) & (w * sg > 0.2)
        if q.sum() < 50:
            break
        h = np.convolve(np.bincount((np.abs(w[q]) / 0.02).astype(int), minlength=70), [1, 1, 1], mode="same")
        W.append(sg * (h.argmax() + 0.5) * 0.02)
    if len(W) == 2:
        q = bas & (((np.abs(w - W[0]) < 0.07) & (nu < -0.8)) | ((np.abs(w - W[1]) < 0.07) & (nu > 0.8)))
        zs = _etendue(z[q])[1]
        d0, d1 = _etendue(d[q & (z < zs)], jeu=15)
        q = bas & (n[:, 2] > 0.9) & (w > W[0]) & (w < W[1]) & (d > d0) & (d < d1) & (np.abs(z - zs - 0.07) < 0.15)
        if q.sum() > 50:                                          # son dessus
            zs = float(np.median(z[q]))
        if zs > 0.1 and d1 - d0 > 0.3:
            out["socle"] = (d0, d1, W[0], W[1], 0.0, zs)
        else:
            zs = None
    z0 = (zs or 0.0) - 0.03
    s0 = (z0 - o[1]) / t[1]
    if s1 - s0 > 0.5:
        for w0, w1 in lots:
            out["bras"].append(dict(o=o.tolist(), t=t.tolist(), s=(float(s0), float(s1)), e=(float(e0), float(e1)), w=(w0, w1)))
    return out


def chercher(photos, P, N, X, sol, r=None):
    r = dict(DEFAUTS, **(r or {}))
    out = []
    for g in germes(P, N, X, sol, r)[:12]:
        with warnings.catch_warnings():           # planche hors de certaines photos
            warnings.simplefilter("ignore", RuntimeWarning)
            b = caler(photos, g, sol, r)
        if b is None or b["cercle"] < max(r["cercle_min"], 1.5 * b["ailleurs"]):
            _log(f"planche possible écartée (isolée {g[0]:.2f}, cercle {b['cercle'] if b else 0:.2f})")
            continue
        if any(np.linalg.norm(b["x"] * b["ax"] + b["w"] * b["u"] - c["x"] * c["ax"] - c["w"] * c["u"]) < 1 for c in out):
            continue
        b["support"] = support(b, P, N)
        out.append(b)
        _log(f"panier trouvé, cercle à {b['bas'] + BAS - sol:.2f} m du sol, vu sur {b['photos']} photos, "
             f"{len(b['support']['bras'])} bras, {'avec' if b['support']['socle'] else 'sans'} socle")
    return out


def maille(b):
    """[(nom, V, F)] d'un panier."""
    ax, u = b["ax"], b["u"]
    O = b["x"] * ax + b["w"] * u
    L = [("planche", *_pave(O, ax, u, (-EP, 0), (-LARGE / 2, LARGE / 2), (b["bas"], b["bas"] + b["h"])))]
    n, m = 32, 8
    a, c = np.linspace(0, 2 * np.pi, n, endpoint=False), np.linspace(0, 2 * np.pi, m, endpoint=False)
    A, C = np.meshgrid(a, c, indexing="ij")
    rr = RAYON + FIL * np.cos(C)
    V = (O + np.array([0, 0, b["bas"] + BAS]) + (AVANCE + rr * np.cos(A)).reshape(-1, 1) * ax
         + (rr * np.sin(A)).reshape(-1, 1) * u + (FIL * np.sin(C)).reshape(-1, 1) * np.array([0, 0, 1.0]))
    i, j = np.meshgrid(np.arange(n), np.arange(m), indexing="ij")
    q = [((i + di) % n * m + (j + dj) % m).ravel() for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1))]
    F = np.r_[np.c_[q[0], q[1], q[2]], np.c_[q[0], q[2], q[3]]]
    k = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = O + np.array([0, 0, b["bas"] + BAS]) + (AVANCE + RAYON * np.cos(A)).reshape(-1, 1) * ax + (RAYON * np.sin(A)).reshape(-1, 1) * u
    if ((V[F].mean(1) - cen[F[:, 0]]) * k).sum() < 0:
        F = F[:, ::-1]
    L.append(("cercle", V, F))
    L.append(("patte", *_pave(O, ax, u, (0, AVANCE - RAYON), (-0.05, 0.05), (b["bas"] + BAS - 0.02, b["bas"] + BAS + 0.01))))
    s = b["support"]
    if s["socle"]:
        d0, d1, w0, w1, z0, z1 = s["socle"]
        L.append(("socle", *_pave(O, ax, u, (-d1, -d0), (w0, w1), (b["sol"] + z0, b["sol"] + z1))))
    for i, g in enumerate(s["bras"], 1):
        o, t = np.array(g["o"]), np.array(g["t"])
        nn = np.array([-t[1], t[0]])
        V = []
        for wi in g["w"]:
            for si, ei in ((0, 0), (1, 0), (1, 1), (0, 1)):
                d, z = o + g["s"][si] * t + g["e"][ei] * nn
                V.append(O - max(d, EP) * ax + wi * u + np.array([0, 0, b["sol"] + z]))
        V = np.array(V)
        L.append((f"bras_{i}", V, _vers_dehors(V, FACES)))
    return L


def autour(b, C, marge=0.06):
    """Points (n, 3) du scan qui appartiennent au panier : remplacés par le modèle."""
    d, w, z = b["x"] - C @ b["ax"], C @ b["u"] - b["w"], C[:, 2] - b["sol"]
    zb = b["bas"] - b["sol"]
    k = (d > -0.72) & (d < EP + 0.12) & (np.abs(w) < LARGE / 2 + marge) & (z > zb - 0.12) & (z < zb + b["h"] + marge)
    s = b["support"]
    if s["socle"]:
        d0, d1, w0, w1, _, z1 = s["socle"]
        k |= (d > d0 - marge) & (d < d1 + marge) & (w > w0 - marge) & (w < w1 + marge) & (z > 0.03) & (z < z1 + marge)
    for g in s["bras"]:
        t = np.array(g["t"])
        q = np.c_[d, z] - g["o"]
        a, e = q @ t, q @ [-t[1], t[0]]
        ws = [x["w"] for x in s["bras"]]
        k |= (a > g["s"][0]) & (a < g["s"][1] + 0.5) & (e > g["e"][0] - 0.15) & (e < g["e"][1] + 0.15) \
            & (w > min(x[0] for x in ws) - marge) & (w < max(x[1] for x in ws) + marge)
    return k
