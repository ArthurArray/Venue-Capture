"""Surfaces nettes (vcap ≥ 0.22.0) : ce qui est plan redevient plan, avec des arêtes franches.

Le maillage dense garde 1 à 5 cm de bruit : croûtes sur les murs, éclats au sol, marches arrondies.
1. plans : les grands plans du lieu, d'abord selon ses axes (sol, murs, marches, scène), puis quelconques ;
2. attribuer : chaque face choisit un plan proche, ou aucun, en accord avec ses voisines ;
3. projeter : chaque sommet va sur son plan, ou sur l'arête commune de ses plans ;
4. redessiner : les plans des axes du lieu deviennent de grands panneaux plats. Un trou y est bouché
   si les photos voient la surface, ou s'il est entouré et petit (compté comme deviné) ;
5. refaire : même chose avec les tribunes (tribunes.py) et les paniers (paniers.py) redessinés.
Un relief de moins de 6 cm posé sur un mur ou au sol peut donc être aplati."""
import cv2
import numpy as np

DEFAUTS = dict(
    actif=True,
    tolerance_m=0.06,            # une face plus loin d'un plan n'y va pas
    serre_m=0.012,               # faces qui font foi pour placer un plan
    angle_deg=40.0,              # écart de normale accepté (le bruit incline les petites faces)
    aire_min_m2=0.4,
    trou_max_m2=6.0,             # trou entouré de surface plane, bouché à plat
    panneau_min_m2=0.15,
    plaque_max_m2=1.0,           # relief de moins de 10 cm entouré par un grand plan : aplati
    miette_m2=0.3,
)


def _log(*a):
    print("[vcap] surfaces nettes :", *a, flush=True)


def normales(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    a = np.linalg.norm(n, axis=1)
    return n / np.maximum(a, 1e-15)[:, None], a / 2


def voisines(F):
    """Paires de faces partageant une arête."""
    E = np.sort(np.r_[F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], 1).astype(np.int64)
    k = E[:, 0] * (F.max() + 1) + E[:, 1]
    f = np.tile(np.arange(len(F)), 3)
    o = np.argsort(k, kind="stable")
    k, f = k[o], f[o]
    m = k[1:] == k[:-1]
    return np.c_[f[:-1][m], f[1:][m]]


def axes_du_lieu(N, A):
    """Les deux directions horizontales dominantes des murs (à 90° près) + la verticale."""
    v = np.abs(N[:, 2]) < 0.2
    a = (np.degrees(np.arctan2(N[v, 1], N[v, 0])) % 90)
    h = np.bincount((a * 4).astype(int) % 360, weights=A[v], minlength=360)
    h = np.convolve(np.r_[h[-8:], h, h[:8]], np.hanning(13), mode="same")[8:-8]
    k = h.argmax() / 4 + 0.125
    d = (a - k + 45) % 90 - 45
    k += np.average(d[np.abs(d) < 2], weights=A[v][np.abs(d) < 2])
    c, s = np.cos(np.radians(k)), np.sin(np.radians(k))
    return np.array([[c, s, 0], [-s, c, 0], [0, 0, 1.0]])


def aplomb(X, V, F, N, A):
    """Axes redressés sur le plus grand sol : 0,05° d'écart de verticale font déjà 2 cm au bout de 25 m."""
    C = V[F].mean(1)
    m = N[:, 2] > 0.95
    if A[m].sum() < 10:
        return X
    c, a = C[m], A[m]
    z0 = c[:, 2].min()
    h = np.convolve(np.bincount(((c[:, 2] - z0) / 0.02).astype(int), weights=a), np.ones(3), mode="same")
    n, d = np.array([0, 0, 1.0]), z0 + (h.argmax() + 0.5) * 0.02
    for tol in (0.10, 0.06, 0.03, 0.02, 0.02):
        k = np.abs(c @ n - d) < tol
        if a[k].sum() < 10:
            return X
        o = np.average(c[k], axis=0, weights=a[k])
        q = (c[k] - o) * np.sqrt(a[k])[:, None]
        w, v = np.linalg.eigh(q.T @ q)
        if w[1] < 1.0 * a[k].sum():                      # bande trop étroite pour dire la pente
            return X
        n = v[:, 0] * np.sign(v[2, 0])
        d = float(o @ n)
    if n[2] < np.cos(np.radians(0.5)):                   # au-delà, c'est une vraie pente
        return X
    x = X[0] - (X[0] @ n) * n
    x /= np.linalg.norm(x)
    return np.array([x, np.cross(n, x), n])


CELL = 0.5


def _cellules(P, n):
    """Case de 50 cm de chaque point dans le plan de normale n (numéro unique)."""
    t = np.cross(n, [0, 0, 1.0]) if abs(n[2]) < 0.9 else np.array([1.0, 0, 0])
    t = t / np.linalg.norm(t)
    b = np.cross(n, t)
    return (np.floor(P @ t / CELL).astype(np.int64) + 5000) * 10000 + np.floor(P @ b / CELL).astype(np.int64) + 5000


def plans(V, F, N, A, r):
    """[(normale, position, cases où il existe)] : parallèles aux axes du lieu, puis quelconques."""
    C = V[F].mean(1)
    X = aplomb(axes_du_lieu(N, A), V, F, N, A)
    out = []
    libre = np.ones(len(F), bool)
    cos = np.cos(np.radians(r["angle_deg"]))
    for ax in X:
        for sg in (1, -1):
            n = ax * sg
            m = np.flatnonzero((N @ n > 0.94))
            if not len(m):
                continue
            d, a = C[m] @ n, A[m]
            cases = _cellules(C[m], n)
            reste = np.ones(len(m), bool)
            d0 = d.min()
            for _ in range(80):
                h = np.bincount(((d[reste] - d0) / 0.005).astype(int), weights=a[reste])
                if not len(h):
                    break
                h3 = np.convolve(h, [0.5, 1, 1, 1, 0.5], mode="same")
                k = d0 + (h3.argmax() + 0.5) * 0.005
                if h3.max() < r["aire_min_m2"]:
                    break
                p = np.abs(d - k) < r["serre_m"]
                k = float(np.average(d[p & reste], weights=a[p & reste])) if (p & reste).any() else k
                p = reste & (np.abs(d - k) < r["serre_m"])
                # le plan n'existe que là où il est majoritaire parmi les faces proches
                proche = reste & (np.abs(d - k) < r["tolerance_m"])
                u, inv = np.unique(cases[proche], return_inverse=True)
                tot = np.bincount(inv, a[proche], len(u))
                oui = np.bincount(inv, a[proche] * p[proche], len(u))
                u = u[(oui > 0.25 * tot) & (oui > 0.01)]
                pris = proche & np.isin(cases, u)
                if a[p & pris].sum() >= r["aire_min_m2"]:
                    out.append((n, k, u))
                reste &= ~(pris | (p & ~pris) if a[p & pris].sum() < r["aire_min_m2"] else pris | p)
                libre[m[pris]] = False
    nb = len(out)
    # plans de biais (toit en pente, panneaux)
    rng = np.random.default_rng(0)
    c = np.flatnonzero(libre & (np.abs(N @ X.T).max(1) < 0.995))
    if len(c) > 200:
        c = rng.choice(c, min(len(c), 120_000), replace=False, p=A[c] / A[c].sum())
        unit = A[libre].sum() / len(c)
        ok = np.ones(len(c), bool)
        for _ in range(25):
            q = np.flatnonzero(ok)
            if len(q) < 100:
                break
            best = (0, None)
            for k in rng.choice(q, 120):
                i = ok & (np.abs((C[c] - C[c[k]]) @ N[c[k]]) < 0.02) & (N[c] @ N[c[k]] > 0.97)
                if i.sum() > best[0]:
                    best = (int(i.sum()), i)
            if best[0] * unit < 4 * r["aire_min_m2"]:
                break
            Q = C[c[best[1]]]
            _, _, vt = np.linalg.svd(Q - Q.mean(0), full_matrices=False)
            n = vt[2] * np.sign(vt[2] @ N[c[best[1]]].mean(0))
            k = float(np.median(Q @ n))
            i = ok & (np.abs(C[c] @ n - k) < r["tolerance_m"]) & (N[c] @ n > cos)
            s = i & (np.abs(C[c] @ n - k) < r["serre_m"])
            if s.sum() > 0.3 * i.sum():
                out.append((n, k, np.unique(_cellules(C[c[s]], n))))
            ok &= ~(i | best[1])
    return out, nb


def attribuer(V, F, N, A, P, r, tours=30):
    """Numéro de plan de chaque face (-1 : aucun)."""
    C = V[F].mean(1)
    K = 4                                            # plans candidats par face
    cand = np.full((len(F), K), -1, np.int32)
    cout = np.full((len(F), K), np.inf, np.float32)
    cos = np.cos(np.radians(r["angle_deg"]))
    for j, (n, d, cases) in enumerate(P):
        dist = np.abs(C @ n - d)
        m = np.flatnonzero((dist < r["tolerance_m"]) & (N @ n > 0.3))
        m = m[np.isin(_cellules(C[m], n), cases)]
        c = (dist[m] / r["tolerance_m"]) + 1.5 * np.clip((1 - N[m] @ n) / (1 - cos), 0, 2)
        pire = cout[m].argmax(1)
        ok = c < cout[m, pire]
        cand[m[ok], pire[ok]], cout[m[ok], pire[ok]] = j, c[ok]
    AUCUN = 1.3
    E = voisines(F)
    L = np.linalg.norm(V[F].max(1) - V[F].min(1), axis=1)
    we = np.minimum(L[E[:, 0]], L[E[:, 1]])
    moy = np.bincount(E.ravel(), np.r_[we, we].reshape(2, -1).T.ravel(), len(F)) + 1e-9
    lab = np.where(cout.min(1) < AUCUN, cand[np.arange(len(F)), cout.argmin(1)], -1)
    for _ in range(tours):
        # voix des voisines pour chaque candidat, et pour « aucun »
        v = np.zeros((len(F), K + 1), np.float32)
        for a, b in ((0, 1), (1, 0)):
            lb = lab[E[:, b]]
            fa = E[:, a]
            for k in range(K):
                m = (cand[fa, k] == lb) & (lb >= 0)
                v[:, k] += np.bincount(fa[m], we[m], len(F))
            m = lb < 0
            v[:, K] += np.bincount(fa[m], we[m], len(F))
        v /= moy[:, None]
        tot = np.c_[cout, np.full(len(F), AUCUN)] - 2.0 * v
        k = tot.argmin(1)
        neuf = np.where(k < K, cand[np.arange(len(F)), np.minimum(k, K - 1)], -1)
        if (neuf != lab).mean() < 1e-4:
            break
        lab = neuf
    return lab


def projeter(V, F, lab, P, r):
    """Sommets sur leur plan, ou sur l'intersection des plans de leurs faces."""
    nP = len(P)
    if not nP:
        return V
    NP, DP = np.array([p[0] for p in P]), np.array([p[1] for p in P])
    f = np.repeat(np.arange(len(F)), 3)
    m = lab[f] >= 0
    k = np.unique(F.ravel()[m].astype(np.int64) * nP + lab[f][m])
    v, p = k // nP, k % nP
    d0 = np.abs((V[v] * NP[p]).sum(1) - DP[p])
    o = np.lexsort((d0, v))
    v, p = v[o], p[o]
    deb = np.r_[True, v[1:] != v[:-1]]
    rang = np.arange(len(v)) - np.maximum.accumulate(np.where(deb, np.arange(len(v)), 0))
    V2 = V.copy()
    ids = v[deb]
    T = np.full((len(ids), 3), -1)
    pos = np.cumsum(deb) - 1
    g = rang < 3
    T[pos[g], rang[g]] = p[g]
    for n in (1, 2, 3):
        q = np.flatnonzero((T >= 0).sum(1) == n)
        if not len(q):
            continue
        J = T[q, :n]
        M = NP[J]
        res = np.einsum("mkj,mj->mk", M, V[ids[q]]) - DP[J]
        G = np.einsum("mkj,mlj->mkl", M, M)
        mal = np.linalg.cond(G) > 30 if n > 1 else np.zeros(len(q), bool)
        dv = np.zeros((len(q), 3))
        if (~mal).any():
            lam = np.linalg.solve(G[~mal], res[~mal][..., None])[..., 0]
            dv[~mal] = np.einsum("mkj,mk->mj", M[~mal], lam)
        loin = mal | (np.linalg.norm(dv, axis=1) > 2.5 * r["tolerance_m"])
        dv[loin] = M[loin, 0] * res[loin, :1]
        V2[ids[q]] -= dv
    return V2


def nettoyer(V, F, r=None):
    r = dict(DEFAUTS, **(r or {}))
    N, A = normales(V, F)
    P, nb = plans(V, F, N, A, r)
    lab = attribuer(V, F, N, A, P, r)
    _log(f"{nb} plans dans les axes, {len(P) - nb} de biais ; {100 * A[lab >= 0].sum() / A.sum():.0f} % de la surface")
    return projeter(V, F, lab, P, r), lab, P


# ---------------------------------------------------------------------------
# Plans des axes du lieu redessinés en grands panneaux
# ---------------------------------------------------------------------------
PAS = 0.05
B_ = 4                   # cases : un plan est prolongé d'autant jusqu'au plan perpendiculaire


def _bases(X):
    """(normale, u, v) pour les trois directions du lieu."""
    return [(X[0], X[1], X[2]), (X[1], X[0], X[2]), (X[2], X[0], X[1])]


def fusionner_plans(P, lab, V, F, A, X):
    """Plans des axes de même sens à moins de 2,5 cm : un seul s'ils se touchent ou se suivent."""
    info = []
    for j, (n, d, cases) in enumerate(P):
        k = int(np.abs(X @ n).argmax())
        info.append((k, np.sign(X[k] @ n), d) if abs(X[k] @ n) > 0.99999 else None)
    aire = np.bincount(lab[lab >= 0], A[lab >= 0], len(P))
    vers = np.arange(len(P))
    for j in np.argsort(-aire):
        if info[j] is None or vers[j] != j:
            continue
        for i in range(len(P)):
            if i != j and info[i] and vers[i] == i and info[i][:2] == info[j][:2] and aire[i] <= aire[j] \
                    and abs(info[i][2] - info[j][2]) < 0.025:
                vers[i] = j
    return np.where(lab >= 0, vers[np.maximum(lab, 0)], -1), info, aire


def _couvrir(T, nu, nv, sur=4):
    """Part de chaque case couverte par des triangles (coordonnées en cases)."""
    im = np.zeros((nv * sur, nu * sur), np.uint8)
    Q = np.round(T * sur * 16).astype(np.int32)
    for t in Q:
        cv2.fillConvexPoly(im, t, 1, cv2.LINE_8, 4)
    return cv2.resize(im.astype(np.float32), (nu, nv), interpolation=cv2.INTER_AREA)


def _trous(m, aire_max):
    """Trous entourés de surface, d'au plus aire_max cases."""
    n, L, st, _ = cv2.connectedComponentsWithStats((~m).astype(np.uint8), connectivity=4)
    h, w = m.shape
    ok = (st[:, 0] > 0) & (st[:, 1] > 0) & (st[:, 0] + st[:, 2] < w) & (st[:, 1] + st[:, 3] < h) & (st[:, 4] <= aire_max)
    ok[0] = False
    return ok[L]


def _rectangles(m):
    """Cases vraies -> rectangles (i0, i1, j0, j1), les plus grands d'abord dans le sens de la lecture."""
    m = m.copy()
    out = []
    for j in range(m.shape[0]):
        i = 0
        ligne = m[j]
        while True:
            k = np.flatnonzero(ligne[i:])
            if not len(k):
                break
            a = i + int(k[0])
            f = np.flatnonzero(~ligne[a:])
            b = a + int(f[0]) if len(f) else len(ligne)
            e = j + 1
            while e < m.shape[0] and m[e, a:b].all() and not (a > 0 and m[e, a - 1]) and not (b < len(ligne) and m[e, b]):
                e += 1
            m[j:e, a:b] = False
            out.append((a, b, j, e))
            i = b
    return out


def _voix(P, frame, cartes):
    """Photos qui voient la surface, qui voient au travers, et qui s'arrêtent devant. Sur une matière noire ou
    unie les profondeurs se dispersent des deux côtés : voir « au travers » n'y prouve rien."""
    X = frame.to_colmap(P)
    oui, non, devant = (np.zeros(len(P), np.int32) for _ in range(3))
    for c in cartes:
        z, d = c.lire(X)
        e = (d - z) * frame.s
        tol = np.maximum(0.03, 0.01 * z * frame.s)
        oui += (d > 0) & (np.abs(e) < tol)
        non += (d > 0) & (e > 3 * tol)
        devant += (d > 0) & (e < -3 * tol)
    return oui, non, devant


def redessiner(V, F, lab, P, r, frame=None, cartes=None, pieds=()):
    """Remplace les faces des plans des axes par des panneaux plats, trous confirmés ou entourés bouchés.
    Renvoie (V, F, surface mesurée, surface devinée)."""
    N, A = normales(V, F)
    X = np.round(axes_du_lieu(N, A), 12)
    for k in range(3):                         # mêmes axes que ceux des plans
        for n, d, _ in P:
            if abs(n @ X[k]) > 0.999:
                X[k] = n * np.sign(n @ X[k])
    lab, info, aire = fusionner_plans(P, lab, V, F, A, X)
    B = _bases(X)
    lo, hi = (V @ X.T).min(0) - 0.3, (V @ X.T).max(0) + 0.3
    C = V[F].mean(1) @ X.T
    VX = V @ X.T
    panneaux = {}
    for j in np.unique(lab[lab >= 0]):
        if info[j] is None:
            continue
        k, sg, d = info[j]
        iu, iv = [a for a in (0, 1, 2) if a != k] if k != 1 else (0, 2)
        f = np.flatnonzero(lab == j)
        T = VX[F[f]][:, :, [iu, iv]]
        o = np.floor((T.min((0, 1)) - 0.6) / PAS) * PAS
        n = np.ceil((T.max((0, 1)) + 0.6 - o) / PAS).astype(int)
        c = _couvrir((T - o) / PAS, n[0], n[1])
        panneaux[j] = dict(k=k, sg=sg, d=sg * d, iu=iu, iv=iv, o=o, n=n, c=c)   # d : coordonnée le long de l'axe k
    cartes = list(cartes) if cartes is not None else []
    deviné = mesuré = 0.0
    sortie_V, sortie_F, nv = [], [], 0
    for j, p in panneaux.items():
        # bords du plan : arêtes communes avec les plans perpendiculaires
        gu, gv = (p["o"][a] + np.arange(p["n"][a] + 1) * PAS for a in (0, 1))
        m = p["c"] > 0.35
        conf = contre = None
        if cartes:
            large = cv2.dilate(m.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
            large |= _trous(large, 4000)
            q = np.argwhere(large)
            Q = np.zeros((len(q), 3))
            Q[:, p["k"]] = p["d"]
            Q[:, p["iu"]], Q[:, p["iv"]] = gu[q[:, 1]] + PAS / 2, gv[q[:, 0]] + PAS / 2
            oui, non, devant = _voix(Q @ X, frame, cartes)
            conf, contre = np.zeros(m.shape, bool), np.zeros(m.shape, bool)
            conf[q[:, 0], q[:, 1]] = (oui >= 2) & (oui > 2 * non)
            contre[q[:, 0], q[:, 1]] = (non >= 3) & (non > oui) & (non > 1.5 * devant)
        # un autre plan parallèle tout proche tient déjà la place
        pris = np.zeros(m.shape, bool)
        for i, w in panneaux.items():
            if i == j or w["k"] != p["k"] or w["sg"] != p["sg"] or not 0 < abs(w["d"] - p["d"]) < 0.1:
                continue
            a = np.round((w["o"] - p["o"]) / PAS).astype(int)
            x0, y0 = np.maximum(a, 0)
            x1, y1 = np.minimum(a + w["n"], p["n"])
            if x1 > x0 and y1 > y0:
                pris[y0:y1, x0:x1] |= w["c"][y0 - a[1]:y1 - a[1], x0 - a[0]:x1 - a[0]] > p["c"][y0:y1, x0:x1]
        p["pris"] = pris
        m0 = m & ~pris
        if conf is not None:
            m0 = (m0 & ~(contre & (p["c"] < 0.9))) | (conf & ~pris)
        m1 = cv2.morphologyEx(m0.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)) > 0
        if contre is not None:
            m1 &= ~contre | m0
        m1 &= ~pris | m0
        if p["k"] != 2:                                       # devant de scène, muret : coupures étroites
            pont = cv2.morphologyEx(m1.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, 31), np.uint8)) > 0
            _, L, st, _ = cv2.connectedComponentsWithStats((pont | m1).astype(np.uint8), connectivity=4)
            pont &= st[:, 3][L] * PAS < 1.6
            m1 |= pont & ~pris & (~contre if contre is not None else False)
        t = _trous(m1, int(r["trou_max_m2"] / PAS ** 2)) & ~pris
        if contre is not None:
            t &= ~contre
        m1 |= t
        if p["k"] == 2 and p["sg"] > 0:                       # sol prolongé jusqu'au pied des tribunes
            for Q in pieds:
                if abs((Q @ X.T)[:, 2].mean() - p["d"]) < 0.06:
                    q = np.round((Q @ X.T)[:, [p["iu"], p["iv"]]] / PAS - p["o"] / PAS).astype(int)
                    (a, c), (b, e) = np.maximum(q.min(0), 0), np.maximum(q.max(0), 0)
                    bande = np.zeros(m.shape, bool)
                    bande[c:e, a:b] = True
                    m1 |= bande
                    m1 |= _trous(m1, int(r["trou_max_m2"] / PAS ** 2))     # un sol n'a pas de trou
        m1 = cv2.morphologyEx(m1.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) > 0
        p.update(m=m1, gu=gu, gv=gv, mesure=m0 | (conf if conf is not None else False))
    # fentes et petites plaques entre deux plans presque confondus : au plus grand des deux
    ordre = sorted(panneaux, key=lambda j: -panneaux[j]["m"].sum())
    for rang, j in enumerate(ordre):
        p = panneaux[j]
        plein = cv2.morphologyEx(p["m"].astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)) > 0
        plein |= _trous(plein, int(r["plaque_max_m2"] / PAS ** 2))
        ajout = plein & ~p["m"]
        if not ajout.any() or p["m"].sum() * PAS ** 2 < 5:
            continue
        p["m"] = plein
        for i in ordre[rang + 1:]:
            w = panneaux[i]
            if w["k"] != p["k"] or w["sg"] != p["sg"] or abs(w["d"] - p["d"]) >= 0.1:
                continue
            a = np.round((w["o"] - p["o"]) / PAS).astype(int)
            x0, y0 = np.maximum(a, 0)
            x1, y1 = np.minimum(a + w["n"], p["n"])
            if x1 > x0 and y1 > y0:
                w["m"][y0 - a[1]:y1 - a[1], x0 - a[0]:x1 - a[0]] &= ~ajout[y0:y1, x0:x1]
    # arêtes : un plan qui s'arrête à moins de 20 cm d'un plan perpendiculaire va jusqu'à lui, pas au-delà
    for j, p in panneaux.items():
        for i, w in panneaux.items():
            if w["k"] == p["k"]:
                continue
            a = 0 if w["k"] == p["iu"] else 1                    # axe de p que w coupe
            g = p["gu"] if a == 0 else p["gv"]
            if not g[0] < w["d"] < g[-1]:
                continue
            l = int(np.rint((w["d"] - g[0]) / PAS))
            # le long de l'arête : là où w existe tout près de p
            b = 1 - a
            kb = p["iv"] if a == 0 else p["iu"]
            if p["k"] == w["iu"]:
                pos, lig = p["d"] - w["o"][0], w["m"].T            # lig[coordonnée le long de p, le long de l'arête]
                ob = w["o"][1]
            else:
                pos, lig, ob = p["d"] - w["o"][1], w["m"], w["o"][0]
            e = int(pos / PAS)
            if e < -2 or e > lig.shape[0] + 2:
                continue
            bande = lig[max(0, e - B_):e + B_ + 1]
            if not len(bande):
                continue
            existe = bande.any(0)
            dec = int(round(((p["o"][b]) - ob) / PAS))
            nb = p["n"][b]
            idx = np.arange(nb) + dec
            ex = np.zeros(nb, bool)
            q = (idx >= 0) & (idx < len(existe))
            ex[q] = existe[idx[q]]
            if ex.sum() < 4:
                continue
            M = p["m"] if a == 0 else p["m"].T                     # M[le long de l'arête, à travers]
            g[l] = w["d"]
            av, ap = M[:, max(0, l - B_):l], M[:, l:l + B_]
            if not av.shape[1] or not ap.shape[1]:
                continue
            ga = M[:, max(0, l - B_ - 5):max(0, l - B_)].any(1) | av.all(1)
            dr = M[:, l + B_:l + B_ + 5].any(1) | ap.all(1)
            s1 = ex & ga & ~dr
            s2 = ex & dr & ~ga
            av[s1], ap[s1] = True, False
            av[s2], ap[s2] = False, True
    garde, colle = np.ones(len(F), bool), np.zeros(len(F), bool)
    for j, p in panneaux.items():
        m = p["m"]
        n, L, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=4)
        bon = st[:, 4] * PAS ** 2 >= r["panneau_min_m2"]
        bon[0] = False
        m = p["m"] = bon[L]
        # faces du scan remplacées : celles du plan, et les éclats tout près
        q = np.floor((C[:, [p["iu"], p["iv"]]] - p["o"]) / PAS).astype(int)
        dans = np.all((q >= 0) & (q < p["n"]), 1)
        dd = np.abs(C[:, p["k"]] - p["d"])
        cand = np.flatnonzero(dans & (dd < r["tolerance_m"]))
        gros = cv2.dilate(m.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        k = gros[q[cand, 1], q[cand, 0]] & ((lab[cand] == j) | (lab[cand] < 0) | (np.abs(N[cand] @ X[p["k"]]) < 0.9))
        garde[cand[k]] = False
        c12 = np.flatnonzero(dans & (dd < 2 * r["tolerance_m"]))
        colle[c12] |= cv2.dilate(m.astype(np.uint8), np.ones((5, 5), np.uint8))[q[c12, 1], q[c12, 0]] > 0
        aire = m.sum() * PAS ** 2
        me = (m & p["mesure"]).sum() * PAS ** 2
        mesuré, deviné = mesuré + me, deviné + aire - me
        for a, b, c, d in _rectangles(m):
            Q = np.zeros((4, 3))
            Q[:, p["k"]] = p["d"]
            Q[:, p["iu"]] = p["gu"][[a, b, b, a]]
            Q[:, p["iv"]] = p["gv"][[c, c, d, d]]
            Q = Q @ X
            f = np.array([[0, 1, 2], [0, 2, 3]])
            if np.cross(Q[1] - Q[0], Q[2] - Q[0]) @ X[p["k"]] * p["sg"] < 0:
                f = f[:, ::-1]
            sortie_V.append(Q)
            sortie_F.append(f + nv)
            nv += 4
    from .dense import components
    Fg = F[garde]
    if len(Fg):                       # éclats restés seuls contre un panneau ; ailleurs, c'est peut-être un objet
        c = components(Fg, len(V))[Fg[:, 0]]
        u, inv = np.unique(c, return_inverse=True)
        a = np.bincount(inv, A[garde], len(u))
        contre = np.bincount(inv, A[garde] * colle[garde], len(u)) > 0.5 * a
        Fg = Fg[((a > r["miette_m2"]) | ~contre)[inv]]
    V2 = np.concatenate([V] + sortie_V)
    F2 = np.concatenate([Fg] + [f + len(V) for f in sortie_F])
    u, inv = np.unique(F2, return_inverse=True)
    _log(f"{len(panneaux)} plans redessinés : {mesuré:.0f} m² mesurés, {deviné:.0f} m² de trous bouchés ; "
         f"{len(F)} faces -> {len(F2)}")
    return V2[u], inv.reshape(-1, 3), mesuré, deviné


# ---------------------------------------------------------------------------
# Étape complète
# ---------------------------------------------------------------------------

def photos_de(rec, frame, image_dir):
    from .ia_geometrie import Photos
    from .pipeline import Cam
    return Photos([Cam(im, rec.cameras[im.camera_id]) for im in rec.images.values()
                   if (im.has_pose() if callable(getattr(im, "has_pose", None)) else getattr(im, "has_pose", True))],
                  frame, image_dir)


def _sol(P, N):
    """Hauteur du plus grand plan horizontal vu de dessus."""
    z = P[N[:, 2] > 0.95, 2]
    h = np.bincount(((z - z.min()) / 0.01).astype(int))
    k = z.min() + (h.argmax() + 0.5) * 0.01
    return float(np.median(z[np.abs(z - k) < 0.02]))


def refaire(V, F, photos, P, N, cartes, tmp, cfg):
    """Maillage du scan -> (V, F, rapport). P, N : points denses et normales, repère salle.
    Sol, murs et scène à plat ; tribunes et paniers retrouvés puis redessinés."""
    import os
    import shutil
    from concurrent.futures import ThreadPoolExecutor

    from . import grilles, paniers, tribunes
    r = dict(DEFAUTS, **{k: v for k, v in cfg.get("nettete", {}).items() if k in DEFAUTS})
    rt = dict(grilles.DEFAUTS, **tribunes.DEFAUTS)
    rt.update({k: v for k, v in cfg.get("tribunes", {}).items() if k in tribunes.DEFAUTS})
    rp = dict(paniers.DEFAUTS, **{k: v for k, v in cfg.get("paniers", {}).items() if k in paniers.DEFAUTS})
    V2, lab, PL = nettoyer(V, F, r)
    Nf, A = normales(V, F)
    X = axes_du_lieu(Nf, A)
    T, B = [], []
    if photos is not None and P is not None and len(P) and np.abs(N[:: max(1, len(N) // 1000)]).sum() > 0:
        if rt["actif"]:
            try:
                with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
                    R = grilles.redressees(photos, tmp, ex.map)
                T = tribunes.mesurer(photos, P, N, X, R, rt)
            except Exception as e:  # noqa: BLE001 : le reste du modèle reste valable
                _log(f"tribunes non cherchées : {e}")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        if rp["actif"]:
            try:
                B = paniers.chercher(photos, P, N, X, _sol(P, N), rp)
            except Exception as e:  # noqa: BLE001
                _log(f"paniers non cherchés : {e}")
    objets, pieds = [], []
    garde = np.ones(len(F), bool)
    C = V[F].mean(1)
    for i, t in enumerate(T, 1):
        M = tribunes.maille(t, rt)
        objets += [(f"tribune_{i}_{nom}", v, f) for nom, v, f in M]
        garde &= ~tribunes.autour(t, C)
        z = t["z0"] - t["h"]
        pieds.append(tribunes._point(t, t["x0"] + np.array([-1.5, 0.02]), np.array(t["bords"]), np.full(2, z)))
    for i, b in enumerate(B, 1):
        objets += [(f"panier_{i}_{nom}", v, f) for nom, v, f in paniers.maille(b)]
        garde &= ~paniers.autour(b, C)
    V3, F3, me, de = redessiner(V2, F[garde], lab[garde], PL, r, photos.frame if photos is not None else None, cartes, pieds)
    n = len(V3)
    for _, v, f in objets:
        V3, F3 = np.r_[V3, v], np.r_[F3, f + n]
        n = len(V3)
    bilan = dict(plans_m2=round(float(me), 1), plans_combles_m2=round(float(de), 1), faces=int(len(F3)),
                 tribunes=[dict(rangs=t["n"], giron_m=round(float(t["g"]), 3), marche_m=round(float(t["h"]), 3),
                                sieges=sum(map(len, t["rangs"])), entraxe_m=round(float(t["entraxe"]), 3),
                                marches_mesurees=bool(t["marches_mesurees"]), assise_mesuree=t["assise"] is not None) for t in T],
                 paniers=[dict(cercle_m=round(float(b["bas"] + paniers.BAS - b["sol"]), 3), photos=b["photos"],
                               cercle_vu_part=round(float(b["cercle"]), 2), bras=len(b["support"]["bras"]),
                               socle=b["support"]["socle"] is not None) for b in B])
    for t in bilan["tribunes"]:
        tribunes._log("{rangs} rangs, marche de {marche_m:.3f} m tous les {giron_m:.3f} m, {sieges} sièges tous les "
                      "{entraxe_m:.3f} m".format(**t))
    return V3, F3, bilan, objets
