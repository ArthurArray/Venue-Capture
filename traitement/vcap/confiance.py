"""Contrôle de fidélité du modèle détaillé (vcap ≥ 0.6.0).

Sur un vrai lieu, il n'y a pas de vérité terrain : ce module dit, partie par partie, ce
qui a été réellement mesuré et ce qui a été deviné, avec trois contrôles indépendants.

1. Carte de confiance du maillage. Le maillage (Poisson) bouche les trous : une surface
   peut paraître complète sans qu'aucune photo ne l'ait mesurée. Chaque sommet est
   « mesuré » (points denses confirmés par plusieurs vues tout près), « peu sûr » (points
   denses à quelques centimètres) ou « inventé » (aucun point dense : surface devinée).
2. Points de contrôle. Les points 3D de l'alignement (triangulés à partir des seuls points
   d'intérêt, par une autre méthode que la stéréo dense) sont comparés au maillage : écart
   par partie, et points sans surface autour (un trou dans le modèle).
3. Photos témoins. Quelques photos ne servent pas à la texture : le modèle texturé est
   rendu depuis leur point de vue et comparé à la vraie photo, bloc par bloc. Une géométrie
   fausse décale les textures venues des autres photos : les blocs ne concordent plus.

Sorties : verdict par partie (sol, murs, plafond, volumes), modèle coloré par la confiance
(glb, couleurs de sommets), cartes vues de dessus et du dessous, planches des témoins, et
liste des zones à reprendre (reprise.json), en repère salle et dans les repères AR de l'app
pour la reprise sur place.

Lieu complexe (vcap ≥ 0.10.0 : arène, Zénith, murs multiples ou en arc, gradins tout autour) :
les parties et les trous ne supposent plus une boîte. Les murs sont le pourtour du lieu,
tranche de hauteur par tranche de hauteur (ce qu'on touche en venant de l'extérieur) ; les
trous sont les directions par lesquelles on « voit dehors » depuis des points où l'on peut
se tenir dans le lieu (sol, gradins, coursives), en lançant des rayons dans le modèle.
"""
import json
import os
import time

import cv2
import numpy as np

PARTIES = ["sol", "murs", "plafond", "volumes"]
CLASSES = ["mesure", "peu_sur", "invente"]
# couleurs (RVB) : vert, orange, rouge
COULEURS = {"mesure": (40, 190, 80), "peu_sur": (255, 160, 0), "invente": (220, 30, 40)}


def _log(*a):
    print("[vcap] confiance :", *a, flush=True)


# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------

class Voisins:
    """Plus proches voisins (FLANN d'OpenCV, sans dépendance de plus)."""

    def __init__(self, P):
        self.P = np.ascontiguousarray(P, np.float32)
        self.index = cv2.flann_Index(self.P, dict(algorithm=1, trees=4)) if len(P) else None

    def query(self, Q, k=1, chunk=500_000):
        Q = np.ascontiguousarray(Q, np.float32)
        d = np.full((len(Q), k), np.inf, np.float32)
        ix = np.full((len(Q), k), -1, np.int64)
        if self.index is None or not len(Q):
            return d, ix
        k_eff = min(k, len(self.P))
        for s in range(0, len(Q), chunk):
            i, dd = self.index.knnSearch(Q[s:s + chunk], k_eff, params=dict(checks=48))
            d[s:s + chunk, :k_eff] = np.sqrt(np.maximum(dd, 0))
            ix[s:s + chunk, :k_eff] = i
        return d, ix


def surfaces_sommets(V, F):
    """Surface rattachée à chaque sommet (tiers des faces voisines), m²."""
    a = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1) / 2
    out = np.zeros(len(V))
    for j in range(3):
        np.add.at(out, F[:, j], a / 3)
    return out, a


def parties(P, dims, e=0.06):
    """Sol, plafond, murs (près des faces de la boîte de la salle) ou volumes."""
    W, H, D = dims["width"], dims["height"], dims["depth"]
    lab = np.full(len(P), "volumes", object)
    lab[(np.abs(P[:, 0]) > W / 2 - e) | (P[:, 1] < e) | (P[:, 1] > D - e)] = "murs"
    lab[P[:, 2] < e] = "sol"
    lab[P[:, 2] > H - e] = "plafond"
    return lab


def parties_lieu(P, dims, pourtour, e=0.06):
    """Comme parties(), sans boîte : murs = pourtour du lieu (lieu complexe)."""
    H = dims["height"]
    lab = np.full(len(P), "volumes", object)
    lab[pourtour.est_mur(P)] = "murs"
    lab[P[:, 2] < e] = "sol"
    lab[P[:, 2] > H - e] = "plafond"
    return lab


class Pourtour:
    """Pourtour d'un lieu de forme quelconque, par tranches de hauteur (vcap ≥ 0.10.0).

    Dans chaque tranche, la surface du modèle est rasterisée vue de dessus (cellules de
    cell_m), les petites ouvertures fermées (fermeture_m), puis l'extérieur est rempli depuis
    le bord : un point est sur un mur s'il est à moins de marge_m de l'extérieur. Murs
    multiples, en angle, en arc de cercle : tous reconnus, sans supposer une boîte."""

    def __init__(self, V, F, dims, cell_m=0.10, tranche_m=0.5, fermeture_m=0.5, marge_m=0.20, rng=None):
        W, H = dims["width"], dims["height"]
        self.c, self.t = cell_m, tranche_m
        lo = np.array([min(-W / 2, float(V[:, 0].min())), min(0.0, float(V[:, 1].min()))])
        hi = np.array([max(W / 2, float(V[:, 0].max())), max(dims["depth"], float(V[:, 1].max()))])
        self.lo = lo - 3 * cell_m
        self.nx = int(np.ceil((hi[0] - self.lo[0]) / cell_m)) + 4
        self.ny = int(np.ceil((hi[1] - self.lo[1]) / cell_m)) + 4
        self.nz = max(1, int(np.ceil(max(H, float(V[:, 2].max())) / tranche_m)))
        S, _ = echantillons(V, F, cell_m * 0.7, max_n=8_000_000, rng=rng)
        ix = np.clip(((S[:, 0] - self.lo[0]) / cell_m).astype(np.int64), 0, self.nx - 1)
        iy = np.clip(((S[:, 1] - self.lo[1]) / cell_m).astype(np.int64), 0, self.ny - 1)
        iz = np.clip((S[:, 2] / tranche_m).astype(np.int64), 0, self.nz - 1)
        kf = max(1, int(round(fermeture_m / cell_m))) | 1
        km = 2 * max(1, int(round(marge_m / cell_m))) + 1
        self.dehors = np.zeros((self.nz, self.ny, self.nx), bool)
        self.mur = np.zeros((self.nz, self.ny, self.nx), bool)
        for k in range(self.nz):
            occ = np.zeros((self.ny, self.nx), np.uint8)
            sel = iz == k
            occ[iy[sel], ix[sel]] = 1
            occ = cv2.morphologyEx(occ, cv2.MORPH_CLOSE, np.ones((kf, kf), np.uint8))
            libre = (occ == 0).astype(np.uint8)
            n, lab = cv2.connectedComponents(libre, connectivity=4)
            bord = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
            bord = bord[bord > 0]
            dehors = np.isin(lab, bord) & (libre > 0)
            self.dehors[k] = dehors
            self.mur[k] = (cv2.dilate(dehors.astype(np.uint8), np.ones((km, km), np.uint8)) > 0) & ~dehors

    def _idx(self, P):
        ix = ((P[:, 0] - self.lo[0]) / self.c).astype(np.int64)
        iy = ((P[:, 1] - self.lo[1]) / self.c).astype(np.int64)
        iz = np.clip((P[:, 2] / self.t).astype(np.int64), 0, self.nz - 1)
        ok = (ix >= 0) & (iy >= 0) & (ix < self.nx) & (iy < self.ny)
        return ix.clip(0, self.nx - 1), iy.clip(0, self.ny - 1), iz, ok

    def est_mur(self, P):
        ix, iy, iz, ok = self._idx(P)
        return ~ok | self.mur[iz, iy, ix]

    def est_dehors(self, P):
        ix, iy, iz, ok = self._idx(P)
        return ~ok | self.dehors[iz, iy, ix]


def directions_sphere(n):
    """n directions réparties sur la sphère (spirale de Fibonacci)."""
    i = np.arange(n) + 0.5
    z = 1 - 2 * i / n
    r = np.sqrt(np.maximum(0, 1 - z * z))
    a = np.pi * (1 + 5 ** 0.5) * i
    return np.stack([r * np.cos(a), r * np.sin(a), z], 1)


def trous_rayons(V, F, dims, cc, pourtour=None, rng=None):
    """Trous du modèle d'un lieu de forme quelconque (vcap ≥ 0.10.0).

    Le modèle est rasterisé en cubes de trous_rayons_cellule_m (épaissis d'un cube : une
    fente plus fine ne compte pas). Des points « où l'on peut se tenir » sont tirés dans le
    lieu (hauteur d'œil au-dessus d'un dessus : terrain, gradins, coursives, scène), et de
    chacun on lance trous_rayons_directions rayons : un rayon qui sort du lieu sans rien
    toucher passe par un trou. Part des rayons qui sortent, par direction : vers le bas (sol),
    vers le haut (plafond), à l'horizontale (murs). Sans toit du tout (au-delà de
    plein_air_pct % des rayons montants qui sortent), le lieu est dit en plein air et le
    plafond n'est pas compté. Position d'un trou : le long du rayon, à la distance médiane
    où les rayons voisins touchent le modèle.
    Renvoie (pourcentages par partie, centres des trous, partie de chaque trou, infos)."""
    rng = rng or np.random.default_rng(0)
    c = cc.get("trous_rayons_cellule_m", 0.15)
    W, H, D = dims["width"], dims["height"], dims["depth"]
    lo = np.array([min(-W / 2, V[:, 0].min()), min(0.0, V[:, 1].min()), min(0.0, V[:, 2].min())]) - 2 * c
    hi = np.array([max(W / 2, V[:, 0].max()), max(D, V[:, 1].max()), max(H, V[:, 2].max())]) + 2 * c
    n3 = np.ceil((hi - lo) / c).astype(np.int64)
    S, _ = echantillons(V, F, c * 0.5, max_n=12_000_000, rng=rng)
    ii = np.clip(((S - lo) / c).astype(np.int64), 0, n3 - 1)
    occ = np.zeros(tuple(n3), bool)
    occ[ii[:, 0], ii[:, 1], ii[:, 2]] = True
    del S, ii
    d = occ.copy()
    for ax in range(3):
        d[(slice(None),) * ax + (slice(1, None),)] |= occ[(slice(None),) * ax + (slice(None, -1),)]
        d[(slice(None),) * ax + (slice(None, -1),)] |= occ[(slice(None),) * ax + (slice(1, None),)]
    occ = d
    # points où l'on peut se tenir : dessus d'une surface, libre sur hauteur_libre_m au-dessus
    oeil = cc.get("trous_rayons_oeil_m", 1.6)
    m = int(np.ceil(1.8 / c))
    dessus = occ[:, :, :-1] & ~occ[:, :, 1:]
    ok = dessus.copy()
    for j in range(1, m + 1):
        sh = np.zeros_like(ok)
        sh[:, :, :-j] = ~occ[:, :, 1 + j:]
        ok &= sh
    cand = np.argwhere(ok)
    infos = dict(cellule_m=c)
    if not len(cand):
        return {}, np.zeros((0, 3)), np.zeros(0, object), dict(infos, origines=0)
    O = lo + (cand + [0.5, 0.5, 1.0]) * c + [0, 0, oeil]
    if pourtour is not None:
        O = O[~pourtour.est_dehors(O)]
    # un point par case de 2 m, puis tirage
    _, first = np.unique(np.floor(O / 2.0).astype(np.int64), axis=0, return_index=True)
    O = O[first]
    nmax = int(cc.get("trous_rayons_origines", 48))
    if len(O) > nmax:
        O = O[rng.choice(len(O), nmax, replace=False)]
    Dir = directions_sphere(int(cc.get("trous_rayons_directions", 1200)))
    pas = c / 2
    tmax = float(np.linalg.norm(hi - lo))
    t = np.arange(c, tmax, pas)
    voisins = np.argsort(-(Dir @ Dir.T), 1)[:, 1:13]
    classe = np.where(Dir[:, 2] < -0.5, 0, np.where(Dir[:, 2] > 0.5, 1, 2))
    noms = np.array(["sol", "plafond", "murs"], object)
    sortis = np.zeros(3)
    total = np.zeros(3)
    pts, labs = [], []
    for o in O:
        dist = np.full(len(Dir), np.inf)
        esc = np.zeros(len(Dir), bool)
        for a in range(0, len(Dir), 200):
            dd = Dir[a:a + 200]
            q = o[None, None, :] + dd[:, None, :] * t[None, :, None]
            g = ((q - lo) / c).astype(np.int64)
            dedans = np.all((g >= 0) & (g < n3), axis=2)
            gc = np.minimum(np.maximum(g, 0), n3 - 1)
            touche = occ[gc[..., 0], gc[..., 1], gc[..., 2]] & dedans
            hit = touche.any(1)
            k = touche.argmax(1)
            dist[a:a + 200] = np.where(hit, t[k], np.inf)
            esc[a:a + 200] = ~hit
        np.add.at(sortis, classe[esc], 1)
        np.add.at(total, classe, 1)
        for i in np.nonzero(esc)[0]:
            dv = dist[voisins[i]]
            dv = dv[np.isfinite(dv)]
            if len(dv) >= 3:
                pts.append(o + Dir[i] * float(np.median(dv)))
                labs.append(noms[classe[i]])
    pct = {str(noms[i]): round(float(sortis[i] / max(total[i], 1) * 100), 1) for i in range(3)}
    P_t = np.array(pts) if pts else np.zeros((0, 3))
    L_t = np.array(labs, object) if labs else np.zeros(0, object)
    plein_air = pct["plafond"] >= cc.get("plein_air_pct", 80.0)
    if plein_air:
        pct.pop("plafond")
        P_t, L_t = P_t[L_t != "plafond"], L_t[L_t != "plafond"]
    infos.update(origines=int(len(O)), directions=int(len(Dir)), plein_air=bool(plein_air))
    return pct, P_t, L_t, infos


def echantillons(V, F, pas_m, max_n=4_000_000, rng=None):
    """Points répartis sur le maillage (environ un par pas_m²), avec leur face."""
    rng = rng or np.random.default_rng(0)
    a = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1) / 2
    n = int(min(max_n, max(1000, a.sum() / (pas_m * pas_m))))
    fi = rng.choice(len(F), n, p=a / a.sum())
    r1, r2 = rng.random(n), rng.random(n)
    s = np.sqrt(r1)
    b = np.stack([1 - s, s * (1 - r2), s * r2], 1)
    return (V[F[fi]] * b[:, :, None]).sum(1), fi


# ---------------------------------------------------------------------------
# 1. Confiance des sommets
# ---------------------------------------------------------------------------

def confiance_sommets(V, P_dense, cnt, cc):
    """Classe de chaque sommet (0 mesuré, 1 peu sûr, 2 inventé) et distance au point dense
    le plus proche (m). P_dense en repère salle ; cnt : vues fusionnées par point (ou None)."""
    if cnt is not None and cc["vues_min"] > 1:
        P_dense = P_dense[cnt >= cc["vues_min"]]
    nn = Voisins(P_dense)
    k = max(2, int(cc["voisins_min"]))
    d, _ = nn.query(V, k)
    d1 = d[:, 0]
    r = cc["voisinage_cm"] / 100
    support = (d <= r).sum(1)
    cls = np.full(len(V), 2, np.int8)
    cls[d1 <= cc["peu_sur_max_cm"] / 100] = 1
    cls[(d1 <= cc["mesure_max_cm"] / 100) & (support >= k)] = 0
    return cls, d1


def trous(V, dims, cc):
    """Trous du modèle sur les faces de la boîte de la salle (sol, plafond, 4 murs).

    Une cellule de la face est « vide » si aucun sommet du maillage ne se trouve dans la
    colonne qui part de la face vers l'intérieur (sol et plafond : la hauteur sans la face opposée ; murs :
    trous_profondeur_m) : ni la face elle-même, ni un objet posé devant (gradins contre un
    mur, régie sur le sol). Renvoie, par partie, la part vide et les centres des cellules vides."""
    W, H, D = dims["width"], dims["height"], dims["depth"]
    c = cc["trous_cellule_m"]
    L = cc["trous_profondeur_m"]
    faces = [  # partie, axe normal, valeur, sens vers l'intérieur, profondeur de colonne, axes du plan
        ("sol", 2, 0.0, 1, H - 0.25, (0, 1)), ("plafond", 2, H, -1, H - 0.25, (0, 1)),
        ("murs", 0, -W / 2, 1, L, (1, 2)), ("murs", 0, W / 2, -1, L, (1, 2)),
        ("murs", 1, 0.0, 1, L, (0, 2)), ("murs", 1, D, -1, L, (0, 2))]
    lo = np.array([-W / 2, 0, 0])
    hi = np.array([W / 2, D, H])
    out = {}
    pts = []
    for part, ax, val, sens, prof, (a, b) in faces:
        d = (V[:, ax] - val) * sens
        sel = (d > -cc["trous_marge_m"]) & (d < prof)
        na = max(1, int(np.ceil((hi[a] - lo[a]) / c)))
        nb = max(1, int(np.ceil((hi[b] - lo[b]) / c)))
        ia = np.clip(((V[sel, a] - lo[a]) / c).astype(np.int64), 0, na - 1)
        ib = np.clip(((V[sel, b] - lo[b]) / c).astype(np.int64), 0, nb - 1)
        occ = np.zeros((na, nb), bool)
        occ[ia, ib] = True
        # une cellule isolée sans sommet entre des cellules pleines n'est pas un trou (maillage
        # simplifié : grandes faces planes)
        occ = cv2.morphologyEx(occ.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)) > 0
        e = out.setdefault(part, [0, 0])
        e[0] += int((~occ).sum())
        e[1] += occ.size
        ja, jb = np.nonzero(~occ)
        P = np.zeros((len(ja), 3))
        P[:, ax] = val
        P[:, a] = lo[a] + (ja + 0.5) * c
        P[:, b] = lo[b] + (jb + 0.5) * c
        pts.append(P)
    res = {k: round(v[0] / max(v[1], 1) * 100, 1) for k, v in out.items()}
    return res, (np.concatenate(pts) if pts else np.zeros((0, 3)))


# ---------------------------------------------------------------------------
# 2. Points de contrôle (alignement)
# ---------------------------------------------------------------------------

def points_controle(rec, frame, cc):
    """Points 3D de l'alignement, bien suivis, en repère salle."""
    P = []
    for p in rec.points3D.values():
        tl = p.track.length() if callable(getattr(p.track, "length", None)) else len(p.track.elements)
        if tl >= cc["controle_vues_min"] and p.error <= cc["controle_erreur_px_max"]:
            P.append(p.xyz)
    if not P:
        return np.zeros((0, 3))
    return frame.to_room(np.asarray(P, float))


def ecarts_controle(Pc, V, F, cc):
    """Distance de chaque point de contrôle au maillage (échantillonné finement)."""
    S, _ = echantillons(V, F, cc["echantillon_cm"] / 100)
    d, _ = Voisins(S).query(Pc, 1)
    return d[:, 0]


# ---------------------------------------------------------------------------
# 3. Photos témoins
# ---------------------------------------------------------------------------

def choisir_temoins(names, cc):
    """Photos témoins réparties régulièrement dans la capture."""
    names = sorted(names)
    n = int(round(len(names) * cc["temoins_pct"] / 100))
    n = min(n, int(cc["temoins_max"]))
    if n <= 0 or len(names) < 20:
        return []
    step = len(names) / n
    return [names[int(step * (i + 0.5))] for i in range(n)]


def rendu(Vroom, idx, uv, tex_lin, cam, frame, max_par_face=400, rng=None):
    """Rendu du modèle texturé depuis une caméra (points répartis sur les faces, z-buffer).
    Renvoie l'image linéaire (h, w, 3), le masque des pixels couverts et la profondeur."""
    rng = rng or np.random.default_rng(1)
    w, h = cam.w, cam.h
    Pc = frame.to_colmap(Vroom)
    X = Pc @ cam.R.T + cam.t
    tri_z = X[idx][:, :, 2]
    zc = tri_z.mean(1)
    u, v, _ = cam.project(Pc)
    tu, tv = u[idx], v[idx]
    vis = (tri_z.min(1) > 0.05) & (tu.max(1) >= 0) & (tu.min(1) < w) & (tv.max(1) >= 0) & (tv.min(1) < h)
    fi = np.flatnonzero(vis)
    img = np.zeros((h, w, 3), np.float32)
    zbuf = np.full(h * w, np.inf, np.float32)
    if not len(fi):
        return img, np.zeros((h, w), bool), zbuf.reshape(h, w)
    # nombre de points par face : surface projetée en pixels × 3
    a_px = np.abs((tu[fi, 1] - tu[fi, 0]) * (tv[fi, 2] - tv[fi, 0])
                  - (tu[fi, 2] - tu[fi, 0]) * (tv[fi, 1] - tv[fi, 0])) / 2
    n = np.clip(np.ceil(a_px * 3), 1, max_par_face).astype(np.int64)
    rep = np.repeat(fi, n)
    r1, r2 = rng.random(len(rep)), rng.random(len(rep))
    s = np.sqrt(r1)
    b = np.stack([1 - s, s * (1 - r2), s * r2], 1).astype(np.float32)
    pu = (tu[rep] * b).sum(1)
    pv = (tv[rep] * b).sum(1)
    pz = (tri_z[rep] * b).sum(1)
    tuv = (uv[idx[rep]] * b[:, :, None]).sum(1)
    ok = (pu >= 0) & (pv >= 0) & (pu < w) & (pv < h) & (pz > 0.05)
    pu, pv, pz, tuv = pu[ok], pv[ok], pz[ok], tuv[ok]
    pix = pv.astype(np.int64) * w + pu.astype(np.int64)
    np.minimum.at(zbuf, pix, pz.astype(np.float32))
    front = pz <= zbuf[pix] * 1.002 + 1e-6
    th, tw = tex_lin.shape[:2]
    mx = (tuv[front, 0] * tw - 0.5).astype(np.float32)
    my = (tuv[front, 1] * th - 0.5).astype(np.float32)
    from .dense import _sample
    col = _sample(tex_lin, mx, my, cv2.INTER_LINEAR).reshape(-1, 3)
    acc = np.zeros((h * w, 3), np.float32)
    cnt = np.zeros(h * w, np.float32)
    np.add.at(acc, pix[front], col)
    np.add.at(cnt, pix[front], 1)
    m = cnt > 0
    acc[m] /= cnt[m][:, None]
    img = acc.reshape(h, w, 3)
    mask = m.reshape(h, w)
    # petits trous du semis : bouchés par les voisins
    hole = (~mask).astype(np.uint8)
    if hole.any():
        filled = cv2.inpaint((np.clip(img, 0, 1) * 255).astype(np.uint8), hole, 2, cv2.INPAINT_TELEA)
        small = cv2.morphologyEx(hole, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) == 0
        fix = (hole > 0) & small
        img[fix] = filled[fix].astype(np.float32) / 255
        mask = mask | fix
    return img, mask, zbuf.reshape(h, w)


_POLICES = ["DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc"]


def _police(taille):
    """Police avec accents (système) ; à défaut, police intégrée et texte sans accents."""
    from PIL import ImageFont
    for p in _POLICES:
        try:
            return ImageFont.truetype(p, taille), True
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=taille), False
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default(), False


def _sans_accents(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def _texte(img_bgr, lignes, taille=15):
    """Bandeau de texte (accents compris) au-dessus d'une image BGR."""
    from PIL import Image, ImageDraw
    font, accents = _police(taille)
    h = 8 + len(lignes) * (taille + 6)
    bar = Image.new("RGB", (img_bgr.shape[1], h), (255, 255, 255))
    dr = ImageDraw.Draw(bar)
    y = 4
    for ln in lignes:
        x = 8
        for seg in (ln if isinstance(ln, list) else [ln]):
            if isinstance(seg, tuple):  # (couleur RVB, texte) : pastille de légende
                col, t = seg
                dr.rectangle([x, y + 2, x + taille - 2, y + taille], fill=col)
                x += taille + 4
                seg = t
            seg = seg if accents else _sans_accents(seg)
            dr.text((x, y), seg, fill=(0, 0, 0), font=font)
            x += int(dr.textlength(seg, font=font)) + 18
        y += taille + 6
    return np.vstack([cv2.cvtColor(np.asarray(bar), cv2.COLOR_RGB2BGR), img_bgr])


def _lum(lin):
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(np.maximum(lin, 0), 1 / 2.4) - 0.055)
    return (srgb[..., 0] * 0.114 + srgb[..., 1] * 0.587 + srgb[..., 2] * 0.299).astype(np.float32)


def comparer(photo_lin, rendu_lin, mask, keep, cc):
    """Concordance bloc par bloc (corrélation normalisée des luminances, après léger flou).
    Renvoie la grille des blocs (-1 non jugé, 0 discordant, 1 concordant) et les ZNCC."""
    b = int(cc["temoin_bloc_px"])
    a = cv2.GaussianBlur(_lum(photo_lin), (0, 0), 1.0)
    r = cv2.GaussianBlur(_lum(rendu_lin), (0, 0), 1.0)
    h, w = a.shape
    gy, gx = h // b, w // b
    grid = np.full((gy, gx), -1, np.int8)
    z = np.full((gy, gx), np.nan, np.float32)
    for j in range(gy):
        for i in range(gx):
            sl = (slice(j * b, (j + 1) * b), slice(i * b, (i + 1) * b))
            m = mask[sl]
            if keep is not None:
                m = m & keep[sl]
            if m.mean() < 0.9:
                continue
            pa, pr = a[sl][m], r[sl][m]
            sa, sr = pa.std(), pr.std()
            if sa < cc["temoin_contraste_min"]:  # bloc uni : rien à comparer
                continue
            zn = float(((pa - pa.mean()) * (pr - pr.mean())).mean() / (sa * max(sr, 1e-6)))
            z[j, i] = zn
            grid[j, i] = 1 if zn >= cc["temoin_zncc_min"] else 0
    return grid, z


def planche(photo_lin, rendu_lin, mask, grid, b, titre):
    """Image photo | modèle | concordance, pour le rapport."""
    def s8(x):
        s = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(np.maximum(x, 0), 1 / 2.4) - 0.055)
        return (np.clip(s, 0, 1) * 255).astype(np.uint8)
    p8, r8 = s8(photo_lin), s8(rendu_lin)
    r8[~mask] = (40, 40, 40)
    ov = (p8.astype(np.float32) * 0.55).astype(np.uint8)
    for j in range(grid.shape[0]):
        for i in range(grid.shape[1]):
            g = grid[j, i]
            if g < 0:
                continue
            col = np.array((80, 190, 40) if g == 1 else (40, 30, 220), np.float32)  # BGR
            sl = (slice(j * b, (j + 1) * b), slice(i * b, (i + 1) * b))
            ov[sl] = (ov[sl] * 0.5 + col * 0.5).astype(np.uint8)
    out = np.hstack([p8, r8, ov])  # BGR
    return _texte(out, [titre])


def controle_temoins(temoins, Vroom, idx, uv, tex_lin, pcams, frame, image_dir, load_lin, gains, cc, out_dir):
    res = []
    planches = []
    for name in temoins:
        cam0 = pcams.get(name)
        if cam0 is None:
            continue
        k = cc["temoins_largeur_px"] / cam0.w
        cam = cam0.scaled(k)
        img, keep = load_lin(image_dir, name)
        img = cv2.resize(img, (cam.w, cam.h), interpolation=cv2.INTER_AREA)
        if gains is not None and name in gains:
            img = img * gains[name]
        if keep is not None:
            keep = cv2.resize(keep, (cam.w, cam.h), interpolation=cv2.INTER_NEAREST) > 0.5
        r, mask, _ = rendu(Vroom, idx, uv, tex_lin, cam, frame)
        grid, z = comparer(img, r, mask, keep, cc)
        jug = grid >= 0
        conc = float((grid == 1).sum() / max(jug.sum(), 1) * 100)
        couvert = float(mask.mean() * 100)
        res.append(dict(photo=name, blocs_juges=int(jug.sum()), concordance_pct=round(conc, 1),
                        image_couverte_pct=round(couvert, 1),
                        zncc_median=None if not jug.any() else round(float(np.nanmedian(z)), 3)))
        planches.append((conc, name, planche(img, r, mask, grid, int(cc["temoin_bloc_px"]),
                                             f"{name} : vraie photo | modèle vu du même endroit | "
                                             f"concordance {conc:.0f} % (vert : concordant, rouge : écart)")))
    # planches : les moins bonnes d'abord (ce qu'il faut regarder)
    files = []
    if out_dir and planches:
        os.makedirs(out_dir, exist_ok=True)
        for i, (_, name, im) in enumerate(sorted(planches, key=lambda t: t[0])[:int(cc["planches_max"])]):
            fn = f"temoin_{i + 1:02d}.jpg"
            cv2.imwrite(os.path.join(out_dir, fn), im, [cv2.IMWRITE_JPEG_QUALITY, 85])
            files.append(fn)
    return res, files


# ---------------------------------------------------------------------------
# Cartes, modèle coloré, reprise
# ---------------------------------------------------------------------------

def couleurs_sommets(cls):
    c = np.zeros((len(cls), 4), np.uint8)
    for i, k in enumerate(CLASSES):
        c[cls == i, :3] = COULEURS[k]
    c[:, 3] = 255
    return c


def ecrire_glb(path, V, F, cls):
    import trimesh
    g = V[:, [0, 2, 1]] * np.array([1, 1, -1])  # glTF : Y haut
    m = trimesh.Trimesh(g, F, vertex_colors=couleurs_sommets(cls), process=False)
    m.export(path)


def carte(V, F, cls, dims, vue, px_m=0.01, max_px=2400, P_trous=None, cell_trous=0.1, lab_trous=None):
    """Vue orthographique colorée par la confiance : « dessus » (plafond retiré) ou
    « dessous » (plafond seul, vu d'en bas). Les trous du sol (ou du plafond) en gris foncé."""
    W, H, D = dims["width"], dims["height"], dims["depth"]
    pm = max(px_m, max(W, D) / max_px)
    w, h = int(np.ceil(W / pm)) + 1, int(np.ceil(D / pm)) + 1
    zc = V[F].mean(1)[:, 2]
    if vue == "dessus":
        keep = zc < H - 0.3
        sign = 1
    else:
        keep = zc > H - 0.3
        sign = -1
    Fk = F[keep]
    img = np.full((h, w, 3), 245, np.uint8)
    zb = np.full((h, w), -np.inf, np.float32)
    if not len(Fk):
        return img
    col = couleurs_sommets(cls)[:, :3]
    fc = np.max(np.stack([cls[Fk[:, j]] for j in range(3)], 1), 1)  # pire sommet de la face
    S, fi = echantillons(V, Fk, pm * 0.7, max_n=6_000_000)
    x = ((S[:, 0] + W / 2) / pm).astype(np.int64)
    y = ((D - S[:, 1]) / pm).astype(np.int64)
    z = (S[:, 2] * sign).astype(np.float32)
    ok = (x >= 0) & (y >= 0) & (x < w) & (y < h)
    x, y, z, fi = x[ok], y[ok], z[ok], fi[ok]
    pix = y * w + x
    zflat = zb.reshape(-1)
    np.maximum.at(zflat, pix, z)
    top = z >= zflat[pix] - 1e-4
    flat = img.reshape(-1, 3)
    # teinte : couleur de classe, assombrie avec la profondeur pour lire le relief
    rel = np.clip((z[top] * sign) / max(H, 1e-3), 0, 1) if sign > 0 else np.ones(top.sum())
    shade = (0.75 + 0.25 * rel)[:, None]
    flat[pix[top]] = (np.array([COULEURS[CLASSES[c]] for c in range(3)])[fc[fi[top]]] * shade).astype(np.uint8)
    img = flat.reshape(h, w, 3)
    # semis : petits vides bouchés par les voisins
    cov = np.zeros(h * w, np.uint8)
    cov[pix[top]] = 255
    cov = cov.reshape(h, w)
    k = max(3, int(round(0.06 / pm)) | 1)
    fill = (cv2.morphologyEx(cov, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8)) > 0) & (cov == 0)
    if fill.any():
        img = cv2.inpaint(img, fill.astype(np.uint8), 3, cv2.INPAINT_TELEA)
        cov[fill] = 255
    # trous de la face vue (sol pour « dessus », plafond pour « dessous »)
    if P_trous is not None and len(P_trous):
        if lab_trous is not None:   # lieu complexe : trous trouvés par les rayons
            T = P_trous[lab_trous == ("sol" if vue == "dessus" else "plafond")]
        else:
            zt = 0.0 if vue == "dessus" else H
            T = P_trous[np.abs(P_trous[:, 2] - zt) < 1e-6]
        hc = cell_trous / 2
        for q in T:
            x0, x1 = int((q[0] - hc + W / 2) / pm), int(np.ceil((q[0] + hc + W / 2) / pm))
            y0, y1 = int((D - q[1] - hc) / pm), int(np.ceil((D - q[1] + hc) / pm))
            sl = (slice(max(0, y0), y1), slice(max(0, x0), x1))
            m = cov[sl] == 0
            img[sl][m] = (70, 70, 80)
    img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    if img.shape[1] < 760:  # petite salle : agrandie pour rester lisible
        k = int(np.ceil(760 / img.shape[1]))
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_NEAREST)
    if vue == "dessus":
        titre = "Vu de dessus, plafond retiré (mur d'entrée en bas)"
    else:
        titre = "Plafond vu d'en dessous (mur d'entrée en bas)"
    leg = [(COULEURS["mesure"], "mesuré"), (COULEURS["peu_sur"], "peu sûr"),
           (COULEURS["invente"], "deviné"), ((70, 70, 80), "absent (trou)")]
    return _texte(img, [titre, leg])


def zones_reprise(V, cls, area_v, Pc_orphan, dims, cc, P_trous=None, pourtour=None):
    """Groupes de surface non mesurée (devinée, peu sûre, trous, points de contrôle sans
    surface), par cubes."""
    cell = cc["reprise_cellule_m"]
    bad = cls > 0
    pts = [V[bad]]
    wts = [area_v[bad]]
    if P_trous is not None and len(P_trous):
        pts.append(P_trous)
        wts.append(np.full(len(P_trous), cc["trous_cellule_m"] ** 2))
    if len(Pc_orphan):
        pts.append(Pc_orphan)
        wts.append(np.full(len(Pc_orphan), cc["reprise_poids_point_m2"]))
    P = np.concatenate(pts)
    wgt = np.concatenate(wts)
    if not len(P):
        return []
    key = np.floor(P / cell).astype(np.int64)
    u, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    s = np.bincount(inv, wgt, len(u))
    cen = np.stack([np.bincount(inv, P[:, i] * wgt, len(u)) for i in range(3)], 1) / np.maximum(s, 1e-12)[:, None]
    lab = parties(cen, dims, e=cell / 2) if pourtour is None else parties_lieu(cen, dims, pourtour, e=cell / 2)
    order = np.argsort(-s)
    out = []
    for i in order:
        if s[i] < cc["reprise_surface_min_m2"] or len(out) >= cc["reprise_max"]:
            break
        out.append(dict(centre=[round(float(x), 3) for x in cen[i]], surface_m2=round(float(s[i]), 2),
                        partie=str(lab[i])))
    return out


def vers_ar(zones, sims, frame):
    """Centres des zones dans chaque repère AR recalé (pour l'app, à la reprise)."""
    out = {}
    if not zones:
        return out
    C = np.array([z["centre"] for z in zones])
    Pcol = frame.to_colmap(C)
    for f, m in sims.items():
        Par = ((Pcol - m.t) @ m.R) / m.s
        out[str(f)] = [[round(float(x), 3) for x in p] for p in Par]
    return out


# ---------------------------------------------------------------------------
# Accord avec la couverture annoncée par l'app (couverture_lieu.json, app ≥ 0.6.0)
# ---------------------------------------------------------------------------

def accord_app(src_dir, sims, frame, V, cls, area_v):
    path = os.path.join(src_dir, "couverture_lieu.json")
    if not os.path.isfile(path):
        return None
    try:
        cj = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vox = cj.get("voxel_m", 0.25)
    f = cj.get("ar_frame", 0)
    m = sims.get(int(f))
    rows = cj.get("voxels") or []
    if m is None or not rows:
        return dict(remarque="repère AR de la couverture non recalé" if rows else "couverture vide")
    A = np.array([r[:3] for r in rows], float)
    etat = np.array([r[3] for r in rows])
    room = frame.to_room(m.to_colmap(A))
    # part de surface mesurée du modèle dans chaque cube de l'app
    nn = Voisins(room)
    d, ix = nn.query(V, 1)
    near = d[:, 0] <= vox * 0.9
    meas = np.zeros(len(rows))
    tot = np.zeros(len(rows))
    np.add.at(tot, ix[near, 0], area_v[near])
    np.add.at(meas, ix[near, 0], area_v[near] * (cls[near] == 0))
    has = tot > 0
    res = dict(cubes=len(rows))
    for e in ("ok", "faible", "lisse", "masque", "sombre"):
        all_e = etat == e
        sel = has & all_e
        if sel.sum() >= 5:
            res[e] = dict(cubes=int(all_e.sum()),
                          surface_mesuree_pct=round(float(meas[sel].sum() / tot[sel].sum() * 100), 1),
                          # cube où l'app a vu de la matière, mais où le modèle n'a rien : un trou
                          sans_surface_pct=round(float((~has[all_e]).mean() * 100), 1))
    if "ok" in res:
        res["vert_confirme_pct"] = res["ok"]["surface_mesuree_pct"]
    # points de vigilance (app ≥ 0.9.0) : les cubes que l'app jugeait difficiles l'étaient-ils ?
    vig = accord_vigilance(rows, etat, has, meas, tot)
    if vig:
        res["vigilance"] = vig
    return res


RISQUES_APP = (("relief", 1), ("fin", 2), ("repetitif", 4), ("reflet", 8))


def accord_vigilance(rows, etat, has, meas, tot, cubes_min=5):
    """Par risque signalé par l'app (7e colonne de couverture_lieu.json : relief 1, fin 2,
    motif répété 4, reflet 8) : surface mesurée dans le modèle pour les cubes verts à risque et
    sans risque, et cubes à risque sans aucune surface. C'est la mesure qui permet de régler
    les exigences de l'app sur de vrais lieux : si les cubes verts « à risque » sont aussi bien
    mesurés que les autres, l'exigence suffit ; s'ils le sont moins, elle doit monter."""
    if not rows or len(rows[0]) < 7:
        return None
    rk = np.array([int(r[6]) if len(r) > 6 and r[6] is not None else 0 for r in rows])
    ok = etat == "ok"

    def mes(sel):
        sel = sel & has
        if sel.sum() < cubes_min or tot[sel].sum() <= 0:
            return None
        return round(float(meas[sel].sum() / tot[sel].sum() * 100), 1)

    out = dict(sans_risque=dict(cubes=int((rk == 0).sum()), vert_mesure_pct=mes(ok & (rk == 0))))
    for nom, bit in RISQUES_APP:
        r = (rk & bit) > 0
        if r.sum() < cubes_min:
            continue
        out[nom] = dict(cubes=int(r.sum()), verts=int((r & ok).sum()),
                        vert_mesure_pct=mes(ok & r), autres_mesure_pct=mes(~ok & r),
                        sans_surface_pct=round(float((~has[r]).mean() * 100), 1))
    return out


# ---------------------------------------------------------------------------
# Ensemble
# ---------------------------------------------------------------------------

def stats_parties(lab, cls, area_v):
    out = {}
    for p in ["tout"] + PARTIES:
        sel = np.ones(len(lab), bool) if p == "tout" else lab == p
        a = area_v[sel].sum()
        if a <= 0:
            continue
        out[p] = dict(surface_m2=round(float(a), 1),
                      **{f"{k}_pct": round(float(area_v[sel & (cls == i)].sum() / a * 100), 1)
                         for i, k in enumerate(CLASSES)})
    return out


def verdict(st, ctrl, tem, cc, tr=None):
    """« fiable », « réserves » ou « à reprendre », avec les raisons."""
    raisons, pire = [], 0
    for p, v in (tr or {}).items():
        if v > 3 * cc["trous_max_pct"]:
            pire = max(pire, 2)
        elif v > cc["trous_max_pct"]:
            pire = max(pire, 1)
        if v > cc["trous_max_pct"]:
            raisons.append(f"{p} : {v:.0f} % de la surface absente du modèle (trous)")
    for p in PARTIES:
        s = st.get(p)
        if not s or s["surface_m2"] < cc["partie_surface_min_m2"]:
            continue
        if s["mesure_pct"] < cc["objectif_mesure_pct"] - cc["marge_reprise_pct"] or \
                s["invente_pct"] > 3 * cc["invente_max_pct"]:
            pire = max(pire, 2)
            raisons.append(f"{p} : {s['mesure_pct']:.0f} % mesuré, {s['invente_pct']:.0f} % deviné")
        elif s["mesure_pct"] < cc["objectif_mesure_pct"] or s["invente_pct"] > cc["invente_max_pct"]:
            pire = max(pire, 1)
            raisons.append(f"{p} : {s['mesure_pct']:.0f} % mesuré, {s['invente_pct']:.0f} % deviné")
        c = ctrl.get(p)
        if c and c.get("points", 0) >= 50 and c["ecart_90_cm"] > cc["controle_ecart_max_cm"]:
            pire = max(pire, 1)
            raisons.append(f"{p} : écart aux points de contrôle {c['ecart_90_cm']:.1f} cm (90 %)")
    if tem and tem.get("concordance_pct") is not None:
        if tem["concordance_pct"] < cc["temoins_concordance_min_pct"] - 20:
            pire = max(pire, 2)
        elif tem["concordance_pct"] < cc["temoins_concordance_min_pct"]:
            pire = max(pire, 1)
        if tem["concordance_pct"] < cc["temoins_concordance_min_pct"]:
            raisons.append(f"photos témoins : {tem['concordance_pct']:.0f} % de concordance")
    return ["fiable", "réserves", "à reprendre"][pire], raisons


def evaluer(V, F, P_dense_colmap, cnt, rec, frame, dims, cc, tex=None, temoins=(), pcams=None,
            image_dir=None, load_lin=None, gains=None, out_dir=None, sims=None, src_dir=None, lieu="salle"):
    """Contrôle complet. V en repère salle. tex = (idx, uv, tex_lin) du modèle texturé
    (texture cuite sans les photos témoins). lieu : « salle » (boîte : parties et trous par
    face) ou « complexe » (pourtour et rayons, sans boîte), cf. methode_lieu. Écrit dans out_dir : confiance.glb, cartes,
    planches des témoins. Renvoie le résumé (manifeste) et la liste des zones à reprendre."""
    t0 = time.time()
    os.makedirs(out_dir, exist_ok=True)
    res = {}
    area_v, _ = surfaces_sommets(V, F)
    methode = cc.get("methode_lieu", "auto")
    complexe = methode == "complexe" or (methode == "auto" and lieu == "complexe")
    res["methode"] = "pourtour et rayons (lieu complexe)" if complexe else "boîte (salle)"
    pourtour = None
    if complexe:
        pourtour = Pourtour(V, F, dims, cc.get("pourtour_cellule_m", 0.10), cc.get("pourtour_tranche_m", 0.5),
                            cc.get("pourtour_fermeture_m", 0.5), cc.get("pourtour_marge_m", 0.20))
        lab = parties_lieu(V, dims, pourtour)
    else:
        lab = parties(V, dims)
    if P_dense_colmap is not None and len(P_dense_colmap):
        Pd = frame.to_room(P_dense_colmap)
        cls, d1 = confiance_sommets(V, Pd, cnt, cc)
        del Pd
    else:
        cls = np.ones(len(V), np.int8)
        d1 = None
        res["remarque"] = "points denses non disponibles (moteur openmvs) : confiance des sommets non mesurée"
    st = stats_parties(lab, cls, area_v)
    res["surface"] = st
    _log("surface mesurée %.0f %%, peu sûre %.0f %%, devinée %.0f %%" % (
        st["tout"]["mesure_pct"], st["tout"]["peu_sur_pct"], st["tout"]["invente_pct"]))
    # points de contrôle
    Pc = points_controle(rec, frame, cc)
    ctrl = {}
    orphan = np.zeros((0, 3))
    if len(Pc):
        W, H, D = dims["width"], dims["height"], dims["depth"]
        mg = 0.05
        inside = (np.abs(Pc[:, 0]) <= W / 2 + mg) & (Pc[:, 1] >= -mg) & (Pc[:, 1] <= D + mg) & \
                 (Pc[:, 2] >= -mg) & (Pc[:, 2] <= H + mg)
        Pc = Pc[inside]
        dc = ecarts_controle(Pc, V, F, cc)
        lc = parties(Pc, dims) if pourtour is None else parties_lieu(Pc, dims, pourtour)
        loin = dc > cc["controle_orphelin_cm"] / 100
        orphan = Pc[loin]
        for p in ["tout"] + PARTIES:
            sel = (np.ones(len(Pc), bool) if p == "tout" else lc == p)
            sn = sel & ~loin
            if sn.sum() < 10:
                continue
            ctrl[p] = dict(points=int(sn.sum()),
                           ecart_median_cm=round(float(np.median(dc[sn]) * 100), 2),
                           ecart_90_cm=round(float(np.percentile(dc[sn], 90) * 100), 2),
                           sous_2cm_pct=round(float((dc[sn] < 0.02).mean() * 100), 1),
                           sans_surface_pct=round(float(loin[sel].mean() * 100), 1))
        if "tout" in ctrl:
            _log(f"{ctrl['tout']['points']} points de contrôle : écart médian "
                 f"{ctrl['tout']['ecart_median_cm']} cm, {ctrl['tout']['sans_surface_pct']} % sans surface")
    res["points_controle"] = ctrl
    lab_trous = None
    if complexe:
        tr, P_trous, lab_trous, infos = trous_rayons(V, F, dims, cc, pourtour)
        res["trous_rayons"] = infos
        if infos.get("plein_air"):
            res["remarque_plafond"] = "lieu en plein air (pas de toit dans le modèle) : plafond non compté"
    else:
        tr, P_trous = trous(V, dims, cc)
    res["trous_pct"] = tr
    _log("trous : " + ", ".join(f"{k} {v} %" for k, v in tr.items()))
    # photos témoins
    tem = None
    if tex is not None and temoins and pcams is not None:
        idx, uv, tex_lin, Vt = tex
        rows, files = controle_temoins(temoins, Vt, idx, uv, tex_lin, pcams, frame, image_dir, load_lin,
                                       gains, cc, out_dir)
        jug = sum(r["blocs_juges"] for r in rows)
        conc = sum(r["concordance_pct"] * r["blocs_juges"] for r in rows) / max(jug, 1)
        tem = dict(photos=len(rows), blocs_juges=int(jug),
                   concordance_pct=round(conc, 1) if jug else None,
                   pire_photo=min(rows, key=lambda r: r["concordance_pct"])["photo"] if rows else None,
                   detail=rows, planches=[f"fidelite/{f}" for f in files])
        if jug:
            _log(f"{len(rows)} photos témoins : concordance {conc:.0f} %")
    res["temoins"] = tem
    # accord avec l'app
    if src_dir and sims is not None:
        acc = accord_app(src_dir, sims, frame, V, cls, area_v)
        if acc:
            res["accord_app"] = acc
    # verdict, zones à reprendre
    v, raisons = verdict(st, ctrl, tem, cc, tr)
    res["verdict"] = v
    res["raisons"] = raisons
    zones = zones_reprise(V, cls, area_v, orphan, dims, cc, P_trous, pourtour)
    res["zones_a_reprendre"] = len(zones)
    # fichiers
    ecrire_glb(os.path.join(out_dir, "confiance.glb"), V, F, cls)
    ct = cc["trous_cellule_m"]
    cv2.imwrite(os.path.join(out_dir, "carte_dessus.png"), carte(V, F, cls, dims, "dessus", P_trous=P_trous, cell_trous=ct,
                                                                         lab_trous=lab_trous))
    cv2.imwrite(os.path.join(out_dir, "carte_plafond.png"), carte(V, F, cls, dims, "dessous", P_trous=P_trous, cell_trous=ct,
                                                                          lab_trous=lab_trous))
    res["fichiers"] = dict(modele="fidelite/confiance.glb", carte_dessus="fidelite/carte_dessus.png",
                           carte_plafond="fidelite/carte_plafond.png")
    res["duree_s"] = round(time.time() - t0, 1)
    _log(f"verdict : {v} ({res['duree_s']:.0f} s)")
    reprise = dict(version=1, verdict=v, unite="m", zones=zones,
                   repere_salle="X largeur centrée, Y profondeur (0 = mur d'entrée), Z haut",
                   reperes_ar=vers_ar(zones, sims or {}, frame),
                   aide="Zones à reprendre, de la plus grande à la plus petite. Dans l'app Venue Capture "
                        "(≥ 0.6.0) : reprendre la capture (▶︎), puis Importer la reprise : les zones "
                        "apparaissent en rouge et la passe « Compléter le lieu » y conduit.")
    return res, reprise, cls


# ---------------------------------------------------------------------------
# Bilan sur place (--rapide)
# ---------------------------------------------------------------------------

def bilan_sur_place(manifest, paquet):
    """Résumé lisible à la fin du contrôle rapide : peut-on quitter le lieu ?"""
    q = manifest["quality"]
    L = ["", "=" * 64, "CONTRÔLE SUR PLACE"]
    ok = True
    echec_logiciel = False
    n_al, n_tot = q["images_aligned"], q["images_total"]
    if n_al < 0.95 * n_tot:
        ok = False
        L.append(f"✗ {n_tot - n_al} photos sur {n_tot} non alignées : refaire des photos de liaison "
                 "là où elles ont été prises (voir les zones ci-dessous).")
    else:
        L.append(f"✓ {n_al}/{n_tot} photos alignées")
    for z in q.get("zones", []):
        if z["photos"] and z["aligned"] < 0.5 * z["photos"]:
            ok = False
            L.append(f"✗ Zone « {z['name']} » non reliée au reste ({z['aligned']}/{z['photos']}) : "
                     "photos de raccord dans l'escalier ou le passage, ou mire visible des deux côtés.")
    nr = (q.get("ar") or {}).get("frames_non_recales") or []
    if nr:
        ok = False
        L.append(f"✗ Repères AR non recalés : {nr} (après un redémarrage du suivi) : relier par des photos communes.")
    f = (q.get("detailed_model") or {}).get("fidelite") or {}
    if (q.get("detailed_model") or {}).get("maillage") == "secours":
        L.append("⚠ Maillage de secours (Poisson a échoué) : surfaces unies un peu moins bien mesurées "
                 "qu'avec Poisson ; un « à reprendre » limite sur le plafond ou le sol peut venir de là.")
    if f.get("verdict"):
        if f["verdict"] == "à reprendre":
            ok = False
        L.append(("✓ " if f["verdict"] == "fiable" else "✗ ") + f"Modèle : {f['verdict']}")
        for r in f.get("raisons", [])[:8]:
            L.append(f"    - {r}")
    elif (q.get("detailed_model") or {}).get("erreur"):
        echec_logiciel = True  # problème du traitement, pas de la capture : ne pas faire rescanner
        L.append("⚠ Modèle détaillé non produit (échec du logiciel, pas de la capture) : "
                 + q["detailed_model"]["erreur"])
    base = os.path.splitext(paquet)[0]
    if os.path.isfile(base + "_reprise.json"):
        try:
            rp = json.load(open(base + "_reprise.json", encoding="utf-8"))
            zs = rp.get("zones", [])
            if zs:
                L.append(f"  {len(zs)} zones à reprendre (les plus grandes) :")
                for z in zs[:6]:
                    c = z["centre"]
                    L.append(f"    - {z['partie']}, {z['surface_m2']} m², à x {c[0]:+.1f} m, "
                             f"{c[1]:.1f} m du mur d'entrée, hauteur {c[2]:.1f} m")
                L.append(f"  Copier {os.path.basename(base)}_reprise.json sur l'iPhone, puis dans l'app : "
                         "bouton ↩︎ de la capture, ▶︎ pour reprendre.")
        except (OSError, ValueError):
            pass
    L.append("")
    if not ok:
        L.append("→ À compléter avant de partir (le traitement complet ne fera pas mieux sur ces zones).")
    elif echec_logiciel:
        L.append("→ Photos alignées : la capture est bonne de ce côté. Le contrôle du modèle n'a pas pu se "
                 "faire à cause du logiciel ; rescanner n'y changera rien. Garder la capture, la retraiter "
                 "et signaler le journal.")
    else:
        L.append("→ Vous pouvez quitter le lieu.")
    L.append("=" * 64)
    return "\n".join(L)
