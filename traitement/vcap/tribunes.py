"""Tribunes et sièges (vcap ≥ 0.22.0) : marches nettes et vrais sièges, retrouvés sur un scan ordinaire.

Vus de loin, des centaines de sièges identiques fondent en un « pâté ». Mais ils se répètent : en
regardant les points du scan dans l'axe d'une rangée, toutes les places se superposent et la coupe
devient nette au centimètre. De la même façon, toutes les photos de toutes les places s'ajoutent
pour mesurer un siège. Rien ici ne demande de gros plan ni d'IA.

1. coupes : points du scan vus dans l'axe des rangs ; contremarches et dossiers y sont des traits ;
2. chaines : traits qui se répètent de rang en rang (même giron, même hauteur) ;
3. places : écart entre sièges et position de chacun, lus sur les photos ;
4. siège : cotes de l'assise et du dossier, lues sur toutes les places à la fois.
"""
import numpy as np

CP = 0.01               # case des coupes (m)


def _log(*a):
    print("[vcap] tribunes :", *a, flush=True)


def traits(x, z, poids, r):
    """Traits verticaux d'une coupe (x, z) : [(x, bas, haut, poids)]."""
    if len(x) < 200:
        return []
    x0, z0 = x.min() - 0.1, z.min() - 0.1
    nx, nz = int((x.max() - x0) / CP) + 12, int((z.max() - z0) / CP) + 12
    H = np.zeros((nz, nx))
    np.add.at(H, (((z - z0) / CP).astype(int), ((x - x0) / CP).astype(int)), poids)
    # un trait : 3 cm de large, continu sur au moins 10 cm
    H3 = H.copy()
    H3[:, 1:-1] += H[:, :-2] + H[:, 2:]
    fond = np.zeros_like(H3)
    fond[:, 6:-6] = (H3[:, :-12] + H3[:, 12:]) / 2
    out = []
    p75, p99 = np.percentile(H3[H3 > 0], [75, 99])
    seuil = max(min(p75, 0.15 * p99), 1e-9) * r["trait_min"]
    fort = (H3 > seuil) & (H3 > 2 * fond)
    S = H3 * fort
    col = S.sum(0)
    for _ in range(200):
        i = int(col.argmax())
        if col[i] <= 0:
            break
        g = S[:, max(0, i - 1):i + 2].max(1) > 0
        k = np.flatnonzero(g)
        for s in np.split(k, np.flatnonzero(np.diff(k) > 4) + 1):
            if len(s) >= 10:
                w = H[s[0]:s[-1] + 1, max(0, i - 2):i + 3]
                xx = x0 + (np.arange(max(0, i - 2), max(0, i - 2) + w.shape[1]) + 0.5) * CP
                out.append((float((w.sum(0) * xx).sum() / w.sum()), z0 + s[0] * CP, z0 + (s[-1] + 1) * CP, float(w.sum())))
        S[:, max(0, i - 3):i + 4] = 0
        col = S.sum(0)
    return out


def chaines(T, r):
    """Traits répétés avec un pas (giron, hauteur) constant : [(giron, hauteur, indices)], les plus longues d'abord."""
    T = np.array(T)
    out = []
    if len(T) < r["rangs_min"]:
        return out
    libre = np.ones(len(T), bool)
    while True:
        best = (0, None)
        for i in np.flatnonzero(libre):
            for j in np.flatnonzero(libre):
                g, h = T[j, 0] - T[i, 0], T[j, 2] - T[i, 2]
                if not (r["giron_min_m"] < g < r["giron_max_m"] and r["marche_min_m"] < h < r["marche_max_m"]):
                    continue
                L, a = [i, j], j
                while True:
                    n = len(L)
                    gx, hz = (T[a, 0] - T[i, 0]) / (n - 1), (T[a, 2] - T[i, 2]) / (n - 1)
                    d = np.maximum(np.abs(T[:, 0] - T[a, 0] - gx) / 0.03, np.abs(T[:, 2] - T[a, 2] - hz) / 0.06)
                    d[~libre] = 9
                    k = int(d.argmin())
                    if d[k] > 1:
                        break
                    L.append(k)
                    a = k
                q = len(L) + 0.1 * min(1, T[L, 3].mean() / T[:, 3].mean())
                if len(L) >= r["rangs_min"] and q > best[0]:
                    best = (q, L)
        if best[1] is None:
            return out
        L = best[1]
        k = np.arange(len(L))
        out.append((float(np.polyfit(k, T[L, 0], 1)[0]), float(np.polyfit(k, T[L, 2], 1)[0]), L))
        libre[L] = False


DEFAUTS = dict(
    actif=True, trait_min=1.0, rangs_min=3, giron_min_m=0.5, giron_max_m=1.3, marche_min_m=0.1, marche_max_m=0.65,
    distance_max_m=16.0, photos=16, entraxe_min_m=0.40, entraxe_max_m=0.80, regularite_min=0.3, sieges_min=6,
    siege_haut_max_m=1.1, longueur_min_m=2.0,
    # cotes d'un siège que l'on suppose quand le scan ne les donne pas
    siege_haut_m=0.80, assise_haut_m=0.42, assise_prof_m=0.38, jeu_part=0.10, epaisseur_m=0.04)


def trouver(P, N, X, r):
    """Tribunes d'un scan (points P, normales N, axes X du lieu)."""
    out = []
    for a in (0, 1):
        for sg in (1, -1):
            ax, u = X[a] * sg, X[1 - a]
            m = N @ ax < -0.8
            if m.sum() < 1000:
                continue
            x, z, w = P[m] @ ax, P[m, 2], P[m] @ u
            T = traits(x, z, np.ones(m.sum()), r)
            Ch = chaines(T, r)
            for g, h, L in Ch:
                haut = np.array([T[i][2] - T[i][1] for i in L])
                xs, zt = np.array([T[i][0] for i in L]), np.array([T[i][2] for i in L])
                # étendue le long des rangs
                k = np.zeros(len(x), bool)
                for i in L:
                    k |= (np.abs(x - T[i][0]) < 0.06) & (z > T[i][1]) & (z < T[i][2])
                if k.sum() < 200:
                    continue
                u0, u1 = np.percentile(w[k], [0.5, 99.5])
                if u1 - u0 < r["longueur_min_m"]:
                    continue
                out.append(dict(ax=ax, u=u, g=g, h=h, x=xs, haut=zt, bas=zt - haut, u0=u0, u1=u1, poids=int(k.sum()),
                                rangs=len(L)))
    return out


def _rangee(c, k, R, r, lo, hi, z0, z1):
    """Traits verticaux le long d'une rangée, au 1 cm, moyenne des photos les plus proches."""
    from . import grilles as gr
    ang = np.arctan2(c["u"][1], c["u"][0])
    nh = np.array([-c["u"][1], c["u"][0]])
    rho = c["x"][k] * np.sign(c["ax"][:2] @ nh)
    pl = gr.Plan(ang, rho, 0, lo, hi)
    ss = lo + np.arange(0, hi - lo, 0.01)
    tot, n = np.zeros(len(ss)), np.zeros(len(ss))
    for a in range(0, len(ss), 300):
        PP = pl.point(ss[a:a + 300], 0)[:, :2]
        q = 0
        for i in gr._choisir(R, PP.mean(0), pl.nh, dict(r)):
            if (gr._G["C"][i][:2] @ c["ax"][:2]) > c["x"][k]:      # depuis le terrain seulement
                continue
            v, ok = R[i].lire(PP, z0, z1)
            if ok.mean() > 0.6:
                tot[a:a + 300] += np.where(ok, v, 0)
                n[a:a + 300] += ok
                q += 1
                if q >= r["photos"]:
                    break
    return ss, tot / np.maximum(n, 1)


def sieges(c, P, N, R, r):
    """Écart et place de chaque siège, rang par rang ; None si la chaîne n'est pas une suite de dossiers."""
    from . import grilles as gr
    prof, nets, pas = [], [], []
    for k in range(len(c["x"])):
        z0, z1 = c["bas"][k], c["haut"][k]
        ss, p = _rangee(c, k, R, r, c["u0"] - 0.3, c["u1"] + 0.3, max(z0, z1 - 0.35) + 0.02, z1 - 0.02)
        prof.append((ss, p))
        e, v = gr.periode(p, int(r["entraxe_min_m"] * 100), int(r["entraxe_max_m"] * 100))
        nets.append(v)
        pas.append(e / 100)
    nets, pas = np.array(nets), np.array(pas)
    med = float(np.median(pas[nets >= r["regularite_min"]])) if (nets >= r["regularite_min"]).sum() >= 2 else 0
    bon = (nets >= r["regularite_min"]) & (np.abs(pas - med) < 0.012)
    if not med or bon.sum() < max(2, 0.5 * len(pas)):
        return None
    e = float(np.average(pas[bon], weights=nets[bon]))
    m = N @ c["ax"] < -0.5
    x, z, w = P[m] @ c["ax"], P[m, 2], P[m] @ c["u"]
    rangs = []
    for k, (ss, p) in enumerate(prof):
        q = (np.abs(x - c["x"][k]) < 0.08) & (z > max(c["bas"][k], c["haut"][k] - 0.3)) & (z < c["haut"][k] + 0.03)
        lo = ss[0]
        h = np.bincount(((w[q] - lo) / 0.1).astype(int).clip(0, int(len(ss) / 10) + 1), minlength=int(len(ss) / 10) + 2).astype(float)
        h = np.convolve(np.pad(h, 2, mode="edge"), np.ones(5) / 5, mode="valid")
        plein = h > 0.3 * np.percentile(h[h > 0], 60) if (h > 0).any() else h > 0
        # suites occupées
        f = np.flatnonzero(plein)
        places = []
        for s in np.split(f, np.flatnonzero(np.diff(f) > 1) + 1) if len(f) else []:
            a, b = lo + s[0] * 0.1, lo + (s[-1] + 1) * 0.1
            n = int(round((b - a) / e))
            if n < 2:
                continue
            i0, i1 = np.searchsorted(ss, [a - e / 2, b + e / 2])
            v, t = p[i0:i1] - np.median(p[i0:i1]), ss[i0:i1]
            ph = np.arange(0, e, 0.005)                     # place des jeux entre sièges
            d = (t[None] - ph[:, None] + e / 2) % e - e / 2
            score = (np.where(np.abs(d) < 0.03, 1.0, 0) * v).sum(1)
            j0 = ph[int(score.argmax())]
            j = np.round((a - j0) / e) * e + j0             # jeu le plus proche du début
            n = int(round((b - j) / e))
            places += [float(j + (i + 0.5) * e) for i in range(n)]
        rangs.append(places)
    return dict(entraxe=e, rangs=rangs, nettete=float(np.mean(nets[bon])), lus=int(bon.sum()))


def mesurer(photos, P, N, X, R, r):
    """Tribunes complètes : marches, sièges. [dict]"""
    from . import grilles as gr
    gr._G.update(C=photos.C)
    Ch = trouver(P, N, X, r)
    dos = []
    for c in Ch:
        s = sieges(c, P, N, R, r)
        if s is not None and sum(map(len, s["rangs"])) >= r["sieges_min"]:
            dos.append((c, s))
    # de deux chaînes au même endroit, celle qui couvre le plus de rangs
    dos.sort(key=lambda t: -t[0]["rangs"] * t[0]["poids"])
    garde = []
    for c, s in dos:
        for d, _ in garde:
            if d["ax"] @ c["ax"] > 0.9 and c["x"].min() < d["x"].max() + 0.3 and c["x"].max() > d["x"].min() - 0.3 \
                    and c["u0"] < d["u1"] and c["u1"] > d["u0"]:
                break
        else:
            garde.append((c, s))
    out = []
    for c, s in garde:
        g, h, n = c["g"], c["h"], len(c["x"])
        k = np.arange(n)
        xd = np.polyval(np.polyfit(k, c["x"], 1), k)
        ht = float(np.median(c["haut"] - k * h))              # haut du dossier du rang 0
        # contremarches : chaîne parallèle, juste derrière les dossiers et plus bas
        xr = zr = None
        pi, u0, u1 = 0, c["u0"], c["u1"]
        for d in Ch:
            if d is c or d["ax"] @ c["ax"] < 0.9 or abs(d["g"] - g) > 0.03 or abs(d["h"] - h) > 0.03:
                continue
            dx = float(np.median((d["x"] - xd[0] + 0.05) % g - 0.05))       # décalage au dossier
            i = np.round((d["x"] - dx - xd[0]) / g)
            haut, bas = d["haut"] - (i + 1) * h, d["bas"] - i * h           # dessus du rang 0, deux mesures
            z = float(np.median(np.r_[haut, bas]))
            if 0.45 < ht - z < r["siege_haut_max_m"] and 0.02 <= dx < 0.45 and d["poids"] > pi:
                xr, zr, pi = xd[0] + dx - g, z, d["poids"]
                u0, u1 = min(c["u0"], d["u0"]), max(c["u1"], d["u1"])
        mesure = xr is not None
        if not mesure:
            xr, zr = xd[0] + 0.07 - g, ht - r["siege_haut_m"]
        out.append(dict(ax=c["ax"], u=c["u"], g=g, h=h, n=n, x0=float(xr), z0=float(zr), dos=float(xd[0] - xr),
                        haut=float(ht - zr), marches_mesurees=mesure, u0=u0, u1=u1, **s))
        out[-1]["assise"] = _assise(out[-1], P, N)
    return out


def _coupe(t, C):
    """Points en repère de la tribune : recul depuis la contremarche du rang, rang, place, hauteur sur la marche."""
    a = C @ t["ax"] - t["x0"]
    k = np.clip(np.floor(a / t["g"]), 0, t["n"] - 1).astype(int)
    return a, k, C @ t["u"], C[:, 2] - t["z0"] - k * t["h"]


def _assise(t, P, N):
    """Hauteur du dessus de l'assise si le scan la montre (toutes les places superposées), sinon None."""
    a, k, u, z = _coupe(t, P)
    f = a - k * t["g"]
    m = (N[:, 2] > 0.9) & (a > 0) & (a < t["n"] * t["g"]) & (u > t["u0"]) & (u < t["u1"]) & (f > t["dos"] - 0.3) & (f < t["dos"] - 0.03)
    h = np.bincount((z[m & (z > 0.2) & (z < t["haut"] - 0.2)] / 0.01).astype(int), minlength=100).astype(float)
    h = np.convolve(h, [1, 1, 1], mode="same")
    i = int(h.argmax())
    return (i + 0.5) * 0.01 if h[i] > 300 and h[i] > 5 * np.median(h[20:max(21, int(100 * t["haut"]) - 20)]) else None


def _point(t, x, u, z):
    return x[:, None] * t["ax"] + u[:, None] * t["u"] + z[:, None] * np.array([0, 0, 1.0])


def _paves(t, B):
    """Pavés (x0, x1, u0, u1, z0, z1), x compté depuis la première contremarche, z depuis la première marche."""
    from .grilles import FACES
    B = np.asarray(B, float)
    i = np.array([[0, 2, 4], [1, 2, 4], [1, 3, 4], [0, 3, 4], [0, 2, 5], [1, 2, 5], [1, 3, 5], [0, 3, 5]])
    Q = B[:, i].reshape(-1, 3)
    V = _point(t, Q[:, 0] + t["x0"], Q[:, 1], Q[:, 2] + t["z0"])
    F = FACES + 8 * np.arange(len(B))[:, None, None]
    v = V[:8] - V[:8].mean(0)
    f = FACES
    if np.einsum("ij,ij->", v[f[:, 0]], np.cross(v[f[:, 1]], v[f[:, 2]])) < 0:
        F = F[..., ::-1]
    return V, F.reshape(-1, 3)


def maille(t, r):
    """[(nom, V, F)] : marches (sans dessous), sièges."""
    g, h, n = t["g"], t["h"], t["n"]
    bords = [x for p in t["rangs"] for x in p]
    e = t["entraxe"]
    u0, u1 = min(t["u0"], min(bords) - e / 2), max(t["u1"], max(bords) + e / 2)
    V, F = [], []

    def quad(x, u, z, sens):
        k = sum(map(len, V))
        V.append(_point(t, np.array(x, float) + t["x0"], np.array(u, float), np.array(z, float) + t["z0"]))
        nn = np.cross(V[-1][1] - V[-1][0], V[-1][2] - V[-1][0])
        f = np.array([[0, 1, 2], [0, 2, 3]]) + k
        F.append(f if nn @ sens > 0 else f[:, ::-1])
    for k in range(n):
        x, z = k * g, k * h
        quad((x, x + g, x + g, x), (u0, u0, u1, u1), (z,) * 4, np.array([0, 0, 1.0]))
        quad((x,) * 4, (u0, u1, u1, u0), (z - h, z - h, z, z), -t["ax"])
        for u, s in ((u0, -1), (u1, 1)):                      # joues
            quad((x, x + g, x + g, x), (u,) * 4, (-h, -h, z, z), s * t["u"])
    t["bords"] = (u0, u1)
    A = t["assise"] or min(r["assise_haut_m"], t["haut"] - 0.25)
    l = e * (1 - r["jeu_part"]) / 2
    ep, d = r["epaisseur_m"], t["dos"]
    B = []
    for k, p in enumerate(t["rangs"]):
        for c in p:
            x, z = k * g, k * h
            B.append((x + d + ep - r["assise_prof_m"], x + d + ep, c - l, c + l, z + A - ep, z + A))
            B.append((x + d, x + d + ep, c - l, c + l, z + A, z + t["haut"]))
    return [("marches", np.concatenate(V), np.concatenate(F)), ("sieges", *_paves(t, B))]


def autour(t, C):
    """Points du scan remplacés par la tribune dessinée."""
    a, k, u, z = _coupe(t, C)
    u0, u1 = t["bords"]
    m = (a > -0.12) & (a < t["n"] * t["g"] - 0.03) & (u > u0 - 0.1) & (u < u1 + 0.1) & (z > -(k + 1) * t["h"] + 0.04)
    place = np.zeros(len(C), bool)
    for i, p in enumerate(t["rangs"]):
        q = np.flatnonzero(m & (np.abs(k - i) <= 1))
        if len(p) and len(q):
            p = np.sort(p)
            j = np.searchsorted(p, u[q]).clip(1, max(len(p) - 1, 1)) if len(p) > 1 else np.zeros(len(q), int)
            dd = np.minimum(np.abs(u[q] - p[np.maximum(j - 1, 0)]), np.abs(u[q] - p[np.minimum(j, len(p) - 1)]))
            place[q] |= dd < 0.8 * t["entraxe"]
    return m & (z < np.where(place, t["haut"] + 0.12, 0.25))
