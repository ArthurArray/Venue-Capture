"""Modèle propre du lieu pour Depence (vcap ≥ 0.7.0).

Le modèle détaillé est un maillage scanné : fidèle mais bruité, lourd, et sans objets
nommés. Le modèle propre en tire une maquette « de bureau d'études » :

- enveloppe : sol, plafond et murs en plans exacts, recalés sur le scan (si le scan les
  confirme ; sinon la paroi reste en maillage scanné) ;
- gradins : chaque bloc est reconnu (zone en pente régulière), puis ses rangs sont
  ajustés comme un escalier paramétrique (giron, contremarche, hauteur du 1er rang) ;
  les allées à demi-marches sont détectées et modélisées à part ; les sièges restent en
  maillage scanné, rangés sous le bloc ;
- plateformes : scène, régie, coursives (dessus plat, emprise, épaisseur si le dessous est vu) ;
- accroches : poutres, IPN et ponts sous le plafond (position, longueur, hauteur sous poutre) ;
- volumes (scan) : tout ce qui n'est expliqué par aucun objet (piliers, sièges, mobilier).

Chaque objet porte son écart au scan (appui = part de sa surface que le scan confirme,
écart médian et à 90 %) et un état : conforme, à vérifier (peu vu) ou écart (hors tolérance).
Sorties dans venue/modele_propre/ : OBJ (objets et matériaux nommés), glb, modele_propre.json,
vue de dessus.

Repère salle : X en travers (-W/2..W/2), Y en profondeur (0..D), Z vers le haut, mètres.
"""
import json
import math
import os
import time

import cv2
import numpy as np

COULEURS = {  # RVB 0-255 par catégorie (matériaux de l'OBJ et vue de dessus)
    "enveloppe": (205, 205, 200),
    "gradins": (70, 115, 205),
    "allees": (120, 160, 235),
    "plateformes": (80, 170, 95),
    "accroches": (235, 125, 35),
    "volumes": (150, 150, 150),
    "reperes": (220, 40, 160),
    "plan": (225, 30, 30),
    "sieges": (175, 55, 60),
    "siege_modele": (175, 55, 60),
}
TOL_CAT = {"enveloppe": "tolerance_enveloppe_m", "accroches": "tolerance_accroches_m",
           "gradins": "tolerance_volumes_m", "allees": "tolerance_volumes_m",
           "plateformes": "tolerance_volumes_m"}


def _log(*a):
    print("[vcap] modèle propre :", *a, flush=True)


# ---------------------------------------------------------------------------
# Échantillons de surface
# ---------------------------------------------------------------------------

def normales_faces(V, F):
    tri = V[F]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    a2 = np.linalg.norm(n, axis=1)
    return n / np.maximum(a2, 1e-12)[:, None], a2 / 2


def echantillonner(V, F, densite, max_points, rng):
    """Points tirés sur la surface (nombre ∝ aire) : indépendant de la taille des faces
    (le maillage simplifié a de très grands triangles sur les plans)."""
    n, area = normales_faces(V, F)
    tot = float(area.sum())
    dens = min(densite, max_points / max(tot, 1e-9))
    cnt = np.floor(area * dens + rng.random(len(F))).astype(np.int64)
    fid = np.repeat(np.arange(len(F)), cnt)
    r1 = np.sqrt(rng.random(len(fid)))[:, None]
    r2 = rng.random(len(fid))[:, None]
    tri = V[F[fid]]
    P = tri[:, 0] * (1 - r1) + tri[:, 1] * (r1 * (1 - r2)) + tri[:, 2] * (r1 * r2)
    return P, n[fid], fid, 1.0 / dens


class Grille:
    """Grille horizontale (cellules carrées) sur l'emprise de la salle."""

    def __init__(self, lo, hi, c):
        self.lo = np.asarray(lo[:2], float)
        self.c = float(c)
        self.nx = int(math.ceil((hi[0] - lo[0]) / c)) + 1
        self.ny = int(math.ceil((hi[1] - lo[1]) / c)) + 1

    def ij(self, P):
        i = np.clip(((P[:, 1] - self.lo[1]) / self.c).astype(np.int64), 0, self.ny - 1)
        j = np.clip(((P[:, 0] - self.lo[0]) / self.c).astype(np.int64), 0, self.nx - 1)
        return i, j

    def flat(self, P):
        i, j = self.ij(P)
        return i * self.nx + j

    def centres(self):
        x = self.lo[0] + (np.arange(self.nx) + 0.5) * self.c
        y = self.lo[1] + (np.arange(self.ny) + 0.5) * self.c
        return np.meshgrid(x, y)

    def minimum(self, P, z):
        """Z minimal par cellule (NaN si vide)."""
        out = np.full(self.nx * self.ny, np.nan)
        if len(P):
            k = self.flat(P)
            o = np.lexsort((z, k))
            k, zs = k[o], z[o]
            first = np.r_[True, k[1:] != k[:-1]]
            out[k[first]] = zs[first]
        return out.reshape(self.ny, self.nx)


def boucher(Hm, n=2):
    """Comble les cellules vides isolées par le minimum des voisines (échantillonnage clairsemé)."""
    Hm = Hm.copy()
    for _ in range(n):
        vide = ~np.isfinite(Hm)
        if not vide.any():
            break
        A = np.where(vide, np.inf, Hm).astype(np.float32)
        m = cv2.erode(A, np.ones((3, 3), np.uint8)).astype(np.float64)
        m[m > 1e30] = np.nan          # bord : OpenCV met le max du float32, pas l'infini
        Hm = np.where(vide & np.isfinite(m), m, Hm)
    return Hm


def pente_locale(Hm, c, fen, frac_min=0.4):
    """Plan ajusté sur une fenêtre glissante de la carte des hauteurs : pente (tan), direction
    de la montée (rad), écart RMS au plan, part de cellules valides."""
    k = max(3, int(round(fen / c)) | 1)
    ny, nx = Hm.shape
    valid = np.isfinite(Hm)
    X = np.broadcast_to(((np.arange(nx) - nx / 2) * c)[None, :], (ny, nx)).astype(np.float64)
    Y = np.broadcast_to(((np.arange(ny) - ny / 2) * c)[:, None], (ny, nx)).astype(np.float64)
    m = valid.astype(np.float64)
    Z = np.where(valid, Hm, 0.0)

    r = k // 2

    def bf(a):
        # somme sur la fenêtre k×k par images intégrales en float64 (le filtre d'OpenCV perd la
        # précision des moments sur une grande salle)
        I = np.zeros((ny + 1, nx + 1))
        I[1:, 1:] = np.cumsum(np.cumsum(a, 0), 1)
        y0 = np.clip(np.arange(ny) - r, 0, ny)
        y1 = np.clip(np.arange(ny) + r + 1, 0, ny)
        x0 = np.clip(np.arange(nx) - r, 0, nx)
        x1 = np.clip(np.arange(nx) + r + 1, 0, nx)
        return I[y1][:, x1] - I[y0][:, x1] - I[y1][:, x0] + I[y0][:, x0]

    S = bf(m)
    Sx, Sy, Sz = bf(m * X), bf(m * Y), bf(Z)
    Sxx, Sxy, Syy = bf(m * X * X), bf(m * X * Y), bf(m * Y * Y)
    Sxz, Syz, Szz = bf(X * Z), bf(Y * Z), bf(Z * Z)
    Sn = np.maximum(S, 1)
    mx, my, mz = Sx / Sn, Sy / Sn, Sz / Sn
    Cxx, Cxy, Cyy = Sxx / Sn - mx * mx, Sxy / Sn - mx * my, Syy / Sn - my * my
    Cxz, Cyz, Czz = Sxz / Sn - mx * mz, Syz / Sn - my * mz, Szz / Sn - mz * mz
    det = Cxx * Cyy - Cxy * Cxy
    ok = (S >= frac_min * k * k) & (det > 1e-12) & valid
    det = np.where(ok, det, 1)
    bx = (Cyy * Cxz - Cxy * Cyz) / det
    by = (Cxx * Cyz - Cxy * Cxz) / det
    rms = np.sqrt(np.maximum(Czz - bx * Cxz - by * Cyz, 0))
    pente = np.where(ok, np.hypot(bx, by), np.nan)
    return pente, np.arctan2(by, bx), rms, ok


# ---------------------------------------------------------------------------
# Enveloppe
# ---------------------------------------------------------------------------

FACES_ENV = [  # nom, axe, côté (0 = min, 1 = max), normale vers l'intérieur
    ("Sol", 2, 0, +1), ("Plafond", 2, 1, -1), ("Mur gauche", 0, 0, +1), ("Mur droit", 0, 1, -1),
    ("Mur entrée", 1, 0, +1), ("Mur fond", 1, 1, -1)]


def enveloppe(P, N, lo, hi, pc, aire_ech):
    """Recale chaque paroi de la boîte sur le scan et dit si le scan la confirme."""
    lo, hi = lo.copy(), hi.copy()
    tol = pc["tolerance_enveloppe_m"]
    res = []
    for nom, ax, cote, sg in FACES_ENV:
        pos = (lo, hi)[cote][ax]
        near = (np.abs(P[:, ax] - pos) < pc["enveloppe_recherche_m"]) & (N[:, ax] * sg > 0.8)
        if near.sum() > 50:
            pos = float(np.median(P[near, ax]))
        (lo, hi)[cote][ax] = pos
        res.append(dict(nom=nom, axe=ax, cote=cote, sens=sg))
    cell = pc["enveloppe_cellule_m"]
    for r in res:
        ax, cote, sg = r["axe"], r["cote"], r["sens"]
        pos = (lo, hi)[cote][ax]
        others = [a for a in range(3) if a != ax]
        d = (P[:, ax] - pos) * sg            # > 0 : dans la salle
        near = (np.abs(d) < pc["enveloppe_recherche_m"]) & (N[:, ax] * sg > 0.8)
        bruit = 1.4826 * float(np.median(np.abs(d[near]))) if near.sum() > 50 else 0.0
        tol_p = max(tol, 3 * bruit)          # scan bruité : la paroi garde ses points
        sup = (np.abs(d) < tol_p) & (N[:, ax] * sg > 0.8)
        contra = d < -pc["enveloppe_au_dela_m"]  # surface au-delà de la paroi : la boîte ne colle pas
        a0, a1 = others
        n0 = max(1, int(math.ceil((hi[a0] - lo[a0]) / cell)))
        n1 = max(1, int(math.ceil((hi[a1] - lo[a1]) / cell)))

        def cells(mask):
            q = P[mask]
            i = np.clip(((q[:, a0] - lo[a0]) / cell).astype(int), 0, n0 - 1)
            j = np.clip(((q[:, a1] - lo[a1]) / cell).astype(int), 0, n1 - 1)
            g = np.zeros((n0, n1), bool)
            g[i, j] = True
            return g

        gs, gc = cells(sup), cells(contra)
        gc &= ~gs
        appui = 100.0 * gs.mean()
        contr = 100.0 * gc.mean()
        r.update(position_m=round(float(pos), 4), appui_pct=round(appui, 1), contradiction_pct=round(contr, 1),
                 bruit_cm=round(100 * bruit, 2))
        r["plan"] = bool(appui >= pc["enveloppe_appui_min_pct"]
                         and contr <= pc["enveloppe_contradiction_max_pct"])
        r["_sup"] = sup
    return lo, hi, res


def quad_env(r, lo, hi):
    ax, cote, sg = r["axe"], r["cote"], r["sens"]
    pos = (lo, hi)[cote][ax]
    a0, a1 = [a for a in range(3) if a != ax]
    Q = []
    for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
        p = np.zeros(3)
        p[ax] = pos
        p[a0] = (lo, hi)[u][a0]
        p[a1] = (lo, hi)[v][a1]
        Q.append(p)
    Q = np.array(Q)
    F = np.array([[0, 1, 2], [0, 2, 3]])
    n = np.cross(Q[1] - Q[0], Q[2] - Q[0])
    if n[ax] * sg < 0:
        F = F[:, ::-1]
    return Q, F


# ---------------------------------------------------------------------------
# Gradins : escalier paramétrique
# ---------------------------------------------------------------------------

def profil(t, z, pas, q, nmin=3):
    """Profil en long : quantile bas de z par tranche de t (pas en m)."""
    if not len(t):
        return np.zeros(0), np.zeros(0)
    t0 = t.min()
    b = ((t - t0) / pas).astype(np.int64)
    o = np.lexsort((z, b))
    b, zs = b[o], z[o]
    u, start, cnt = np.unique(b, return_index=True, return_counts=True)
    keep = cnt >= nmin
    u, start, cnt = u[keep], start[keep], cnt[keep]
    zq = zs[start + np.floor(q * (cnt - 1)).astype(np.int64)]
    return t0 + (u + 0.5) * pas, zq


def ajuster_escalier(tb, pb, g, h_lim, pc, pas_d=0.005, pas_ph=0.01, d0=None, d_fixe=0.0, h_fixe=0.0):
    """Escalier z = c + h·floor((t - t0)/d) ajusté au profil (moindres écarts asymétriques :
    une mesure AU-DESSUS du modèle (siège, personne, objet posé) coûte peu, une mesure
    EN DESSOUS coûte cher — le dessus des marches est la surface la plus basse vue).
    Renvoie dict(d, t0, h, c, cout) ou None."""
    if len(tb) < 20:
        return None
    alpha = pc["gradins_poids_dessus"]
    cap = 0.3
    tmin = tb.min()
    best = None
    ds = np.arange(g[0], g[1] + 1e-9, pas_d) if d0 is None else np.arange(d0 - 0.01, d0 + 0.0101, 0.001)
    if d_fixe > 0:      # giron mesuré sur place (télémètre) : imposé
        ds = np.array([d_fixe])
    for d in ds:
        ph = np.arange(0, d, pas_ph if d0 is None else 0.002)
        t0 = tmin - ph
        K = np.floor((tb[None, :] - t0[:, None]) / d)
        fr = (tb[None, :] - t0[:, None]) - K * d
        edge = np.minimum(fr, d - fr) < pc["gradins_marge_nez_m"]
        w = np.where(edge, 0.1, 1.0)
        base_w = w.copy()
        for _ in range(4):
            Sw = w.sum(1)
            Sk = (w * K).sum(1)
            Skk = (w * K * K).sum(1)
            Sz = (w * pb).sum(1)
            Skz = (w * K * pb).sum(1)
            den = Sw * Skk - Sk * Sk
            den = np.where(np.abs(den) < 1e-12, 1e-12, den)
            h = (Sw * Skz - Sk * Sz) / den if h_fixe <= 0 else np.full(len(Sw), h_fixe)
            c = (Sz - h * Sk) / np.maximum(Sw, 1e-12)
            r = pb[None, :] - (c[:, None] + h[:, None] * K)
            a = np.maximum(np.abs(r), 0.005)
            w = base_w * np.where(r < 0, 1.0, alpha * (np.abs(r) < cap)) / a
        rr = pb[None, :] - (c[:, None] + h[:, None] * K)
        cost = (base_w * np.where(rr < 0, np.minimum(-rr, cap), alpha * np.minimum(rr, cap))).sum(1)
        cost = np.where((h >= h_lim[0]) & (h <= h_lim[1]), cost, np.inf)
        i = int(np.argmin(cost))
        if np.isfinite(cost[i]) and (best is None or cost[i] < best["cout"]):
            best = dict(d=float(d), t0=float(t0[i]), h=float(h[i]), c=float(c[i]), cout=float(cost[i]))
    return best


def niveau_escalier(e, t):
    k = np.floor((t - e["t0"]) / e["d"])
    return e["c"] + e["h"] * k, k


def distance_escalier(e, t, z):
    """Distance d'un point (t, z) à la surface de l'escalier (giron ou contremarche)."""
    zl, k = niveau_escalier(e, t)
    d_giron = np.abs(z - zl)
    tk = e["t0"] + k * e["d"]          # nez de la marche k (contremarche à son pied)
    tk1 = tk + e["d"]
    d1 = np.where((z <= zl) & (z >= zl - e["h"]), np.abs(t - tk), np.inf)
    d2 = np.where((z >= zl) & (z <= zl + e["h"]), np.abs(t - tk1), np.inf)
    return np.minimum(d_giron, np.minimum(d1, d2))


def directions(theta, poids, larg_deg=10, min_part=0.15):
    """Pics de l'histogramme circulaire des directions (rad)."""
    nb = int(360 / larg_deg)
    h = np.bincount(((np.degrees(theta) % 360) / larg_deg).astype(int) % nb, poids, nb)
    hs = h + 0.5 * (np.roll(h, 1) + np.roll(h, -1))
    pics = []
    for i in np.argsort(-hs):
        if hs[i] < min_part * hs.sum():
            break
        if all(min(abs(i - j), nb - abs(i - j)) > 2 for j in pics):
            pics.append(i)
    out = []
    for i in pics:
        sel = np.abs(((np.degrees(theta) - (i + 0.5) * larg_deg + 180) % 360) - 180) < 1.5 * larg_deg
        out.append(math.atan2(np.sin(theta[sel]).mean(), np.cos(theta[sel]).mean()) if sel.any()
                   else math.radians((i + 0.5) * larg_deg))
    return out


def caler_axes(a, tol_deg):
    for k in range(4):
        ax = k * math.pi / 2
        if abs((a - ax + math.pi) % (2 * math.pi) - math.pi) < math.radians(tol_deg):
            return ax
    return a


def combler_trous(Hm, c, aire_max):
    """Comble les trous fermés de la carte (zones non vues au milieu d'un dessus), pas le vide autour."""
    vide = ~np.isfinite(Hm)
    if not vide.any():
        return Hm
    n, lab, st, _ = cv2.connectedComponentsWithStats(vide.astype(np.uint8), connectivity=4)
    petit = st[:, cv2.CC_STAT_AREA] * c * c <= aire_max
    petit[0] = False
    a_remplir = petit[lab] & vide
    Hm = Hm.copy()
    for _ in range(int(math.sqrt(aire_max) / c) + 2):
        if not a_remplir.any():
            break
        A = np.where(np.isfinite(Hm), Hm, np.inf).astype(np.float32)
        m = cv2.erode(A, np.ones((3, 3), np.uint8)).astype(np.float64)
        m[m > 1e30] = np.nan
        ok = a_remplir & np.isfinite(m)
        Hm[ok] = m[ok]
        a_remplir &= ~ok
    return Hm


def compatibles(b1, b2, pc):
    e1, e2 = b1["escalier"], b2["escalier"]
    if abs(((b1["angle_deg"] - b2["angle_deg"]) + 180) % 360 - 180) > 3:
        return False
    if abs(e1["d"] - e2["d"]) > 0.03 or abs(e1["h"] - e2["h"]) > 0.03:
        return False
    # mêmes rangs : niveaux égaux au même t (les deux en repère du 1er)
    tt = np.linspace(max(b1["emprise"]["t"][0], b2["emprise"]["t"][0]) + 0.1,
                     min(b1["emprise"]["t"][1], b2["emprise"]["t"][1]) - 0.1, 25)
    if len(tt) < 2 or tt[0] >= tt[-1]:
        return False
    z1 = niveau_escalier(e1, tt)[0]
    z2 = niveau_escalier(e2, tt)[0]
    return np.mean(np.abs(z1 - z2) < pc["tolerance_volumes_m"]) > 0.7


def gradins(Pu, grille, pc, z_sol, nom0, rng, aire_ech, ctx=None):
    """Blocs de gradins dans les échantillons tournés vers le haut Pu (hors sol)."""
    c = grille.c
    Hm = combler_trous(boucher(grille.minimum(Pu, Pu[:, 2])), c, pc["trous_fermes_max_m2"])
    pente, theta, rms, ok = pente_locale(Hm, c, pc["gradins_fenetre_m"])
    tmin, tmax = math.tan(math.radians(pc["gradins_pente_min_deg"])), math.tan(math.radians(pc["gradins_pente_max_deg"]))
    mask = ok & (pente >= tmin) & (pente <= tmax)
    blocs = []
    if not mask.any():
        return blocs, Hm
    n, lab = cv2.connectedComponents(mask.astype(np.uint8), connectivity=8)
    cell_a = c * c
    for L in range(1, n):
        comp = lab == L
        if comp.sum() * cell_a < pc["gradins_surface_min_m2"]:
            continue
        th = theta[comp]
        for dirn in directions(th, np.ones(len(th))):
            dif = np.abs((theta - dirn + math.pi) % (2 * math.pi) - math.pi)
            sub = comp & (dif < math.radians(pc["gradins_direction_tol_deg"]))
            m2, lab2 = cv2.connectedComponents(sub.astype(np.uint8), connectivity=8)
            for L2 in range(1, m2):
                cm = lab2 == L2
                if cm.sum() * cell_a < pc["gradins_surface_min_m2"]:
                    continue
                b = bloc(Pu, grille, cm, dirn, pc, z_sol, aire_ech, ctx)
                if b:
                    b["_cm"], b["_dir"] = cm, dirn
                    blocs.append(b)
    # morceaux d'un même bloc (coupés par une allée, un trou) : réunis s'ils ont les mêmes rangs
    fus = True
    while fus:
        fus = False
        for i1 in range(len(blocs)):
            for i2 in range(i1 + 1, len(blocs)):
                b1, b2 = blocs[i1], blocs[i2]
                if not compatibles(b1, b2, pc):
                    continue
                cm = b1["_cm"] | b2["_cm"]
                b = bloc(Pu, grille, cm, b1["_dir"] if b1["surface_m2"] >= b2["surface_m2"] else b2["_dir"],
                         pc, z_sol, aire_ech, ctx)
                if b is None:
                    continue
                b["_cm"], b["_dir"] = cm, b1["_dir"]
                blocs = [x for q, x in enumerate(blocs) if q not in (i1, i2)] + [b]
                fus = True
                break
            if fus:
                break
    # cotes prises au télémètre (giron, contremarche) visées sur un bloc : imposées à son ajustement
    if ctx is not None and ctx.get("cotes"):
        for q, b in enumerate(blocs):
            imp = {}
            for c_ in ctx["cotes"]:
                if c_["genre"] not in ("giron", "contremarche") or c_.get("_bloc_fait"):
                    continue
                if dans_bloc(b, np.array(c_["positions"][0]), pc["cotes_rayon_bloc_m"]):
                    imp["gradins_giron_impose_m" if c_["genre"] == "giron" else "gradins_contremarche_impose_m"] = c_["valeur_m"]
                    c_["_bloc"] = b
            if not imp:
                continue
            b2 = bloc(Pu, grille, b["_cm"], b["_dir"], dict(pc, **imp), z_sol, aire_ech, ctx)
            if b2 is None:
                continue
            b2["_cm"], b2["_dir"] = b["_cm"], b["_dir"]
            b2["libre"] = dict(giron_m=round(b["escalier"]["d"], 4), contremarche_m=round(b["escalier"]["h"], 4))
            b2["cotes_imposees"] = {k.split("_")[1]: v for k, v in imp.items()}
            for c_ in ctx["cotes"]:
                if c_.get("_bloc") is b:
                    c_["_bloc"] = b2
                    c_["_bloc_fait"] = True
            blocs[q] = b2
    # noms : A, B, C… dans l'ordre de la surface
    blocs.sort(key=lambda b: -b["surface_m2"])
    for i, b in enumerate(blocs):
        b["nom"] = f"Gradin {chr(ord('A') + nom0 + i) if nom0 + i < 26 else nom0 + i + 1}"
    return blocs, Hm


def _ajuster_direction(Q, a, pc, d0=None, t_min=None):
    """Profil en long selon la direction a (rad) et escalier ajusté ; coût moyen par tranche."""
    u = np.array([math.cos(a), math.sin(a)])
    v = np.array([-u[1], u[0]])
    t, s, z = Q[:, :2] @ u, Q[:, :2] @ v, Q[:, 2]
    m = np.ones(len(t), bool) if t_min is None else t >= t_min
    tb, pb = profil(t[m], z[m], pc["gradins_profil_pas_m"], pc["gradins_profil_quantile"])
    hl = (pc["gradins_contremarche_min_m"], pc["gradins_contremarche_max_m"])
    imp = dict(d_fixe=pc.get("gradins_giron_impose_m", 0.0), h_fixe=pc.get("gradins_contremarche_impose_m", 0.0))
    if d0 is None:
        e = ajuster_escalier(tb, pb, (pc["gradins_giron_min_m"], pc["gradins_giron_max_m"]), hl, pc, **imp)
        if e is None:
            return None
        d0 = e["d"]
    e = ajuster_escalier(tb, pb, None, hl, pc, d0=d0, **imp)
    if e is None:
        return None
    return dict(a=a, u=u, v=v, t=t, s=s, z=z, e=e, cout=e["cout"] / max(len(tb), 1))


def bloc(Pu, grille, cm, dirn, pc, z_sol, aire_ech, ctx=None):
    c = grille.c
    a = caler_axes(dirn, pc["gradins_axes_deg"])
    cale = abs(a - dirn) > 1e-9 or any(abs(a - k * math.pi / 2) < 1e-9 for k in range(-4, 5))
    marge = max(1, int(round(pc["gradins_marge_m"] / c)))
    dil = cv2.dilate(cm.astype(np.uint8), np.ones((2 * marge + 1, 2 * marge + 1), np.uint8)).astype(bool)
    i, j = grille.ij(Pu)
    Q = Pu[dil[i, j]]
    if len(Q) < 200:
        return None
    f = _ajuster_direction(Q, a, pc)
    if f is None:
        return None
    if not cale:  # direction libre (bloc de coin) : affinée au quart de degré
        for da in np.arange(-2.0, 2.01, 0.25):
            if abs(da) < 1e-9:
                continue
            f2 = _ajuster_direction(Q, a + math.radians(da), pc, d0=f["e"]["d"])
            if f2 is not None and f2["cout"] < f["cout"]:
                f = f2
        f = _ajuster_direction(Q, f["a"], pc) or f
    tol = pc["tolerance_volumes_m"]
    palier = None
    t_cut = -np.inf
    for _ in range(3):
        e, t, s, z = f["e"], f["t"], f["s"], f["z"]
        zl, k = niveau_escalier(e, t)
        on = np.abs(z - zl) < tol             # sur le dessus d'une marche
        if on.sum() < 100:
            return None
        ks, cnt = np.unique(k[on], return_counts=True)
        # rangs vus : assez de points sur leur giron (aire ≈ giron × largeur)
        larg_est = np.percentile(s[on], 99) - np.percentile(s[on], 1)
        min_cnt = pc["gradins_rang_vu_pct"] / 100 * e["d"] * larg_est / aire_ech
        vus = ks[cnt >= min_cnt]
        vus = vus[e["t0"] + vus * e["d"] >= t_cut - e["d"] / 2]
        if len(vus) < pc["gradins_rangs_min"]:
            return None
        # palier (coursive, plateforme) pris pour un 1er rang : le dessus continue devant le nez
        k0 = int(vus.min())
        nez = e["t0"] + k0 * e["d"]
        zk0 = e["c"] + e["h"] * k0
        dev = (t > nez - 0.5 * e["d"]) & (t < nez - 0.03)
        if dev.sum() > 30 and np.mean(np.abs(z[dev] - zk0) < tol) > 0.5:
            palier = zk0
            t_cut = nez + e["d"]
            f2 = _ajuster_direction(Q, f["a"], pc, t_min=t_cut - 0.02)
            if f2 is None:
                return None
            f = f2
            continue
        break
    u, v, a = f["u"], f["v"], f["a"]
    k0, k1 = int(vus.min()), int(vus.max())
    rangs = []
    for kk in range(k0, k1 + 1):
        m = on & (k == kk)
        ta = e["t0"] + kk * e["d"]
        tb_ = ta + e["d"]
        if m.sum() >= 20:
            s_lo, s_hi = np.percentile(s[m], 0.5), np.percentile(s[m], 99.5)
        else:
            s_lo = s_hi = np.nan
        rangs.append(dict(k=kk, t=[ta, tb_], z=e["c"] + e["h"] * kk, s=[s_lo, s_hi],
                          vu=bool(m.sum() >= min_cnt)))
    S = np.array([r["s"] for r in rangs])
    good = np.isfinite(S[:, 0])
    if not good.any():
        return None
    med = np.nanmedian(S, axis=0)
    for r, sv in zip(rangs, S):
        for q in (0, 1):
            if not np.isfinite(sv[q]) or abs(sv[q] - med[q]) < pc["gradins_alignement_m"]:
                r["s"][q] = float(med[q])
    # extrémités recalées sur les joues du bloc (faces verticales vues), si elles sont visibles
    if ctx is not None and len(ctx["Pv"]):
        Pv, Nv = ctx["Pv"], ctx["Nv"]
        tV, sV = Pv[:, :2] @ u, Pv[:, :2] @ v
        t_a, t_b = rangs[0]["t"][0], rangs[-1]["t"][1]
        for q, sg in ((0, -1.0), (1, 1.0)):
            mm = ((Nv[:, :2] @ (sg * v)) > 0.8) & (np.abs(sV - med[q]) < 0.3) & (tV > t_a) & (tV < t_b) & \
                (Pv[:, 2] < rangs[-1]["z"])
            if mm.sum() >= 30:
                nouveau = float(np.median(sV[mm]))
                for r in rangs:
                    if r["s"][q] == float(med[q]):
                        r["s"][q] = nouveau
    # dernier rang : jusqu'où va vraiment le giron (mur du fond, coursive…)
    last = on & (k == k1)
    if last.sum() > 20:
        rangs[-1]["t"][1] = float(min(rangs[-1]["t"][1] + pc["gradins_dernier_rang_max_m"],
                                      max(rangs[-1]["t"][0] + 0.2, np.percentile(t[last], 99.5))))
    # niveau d'appui devant le 1er rang
    t_nez = rangs[0]["t"][0]
    dev = (t > t_nez - 0.8) & (t < t_nez - 0.05) & (z < rangs[0]["z"] - 0.05) & \
          (s > rangs[0]["s"][0]) & (s < rangs[0]["s"][1])
    base = float(np.median(z[dev])) if dev.sum() > 20 else (palier if palier is not None else z_sol)
    # allées : bandes en travers où les mesures sont nettement SOUS le modèle (demi-marches)
    allees = []
    sa_lo = float(min(r["s"][0] for r in rangs if np.isfinite(r["s"][0])))
    sa_hi = float(max(r["s"][1] for r in rangs if np.isfinite(r["s"][1])))
    pas = pc["allees_bande_m"]
    inside = (t > rangs[0]["t"][0] + 0.05) & (t < rangs[-1]["t"][1] - 0.05) & (z < zl + 0.15)
    dz = z - zl
    nb = max(1, int((sa_hi - sa_lo) / pas))
    bi = np.clip(((s - sa_lo) / pas).astype(int), 0, nb - 1)
    frac = np.zeros(nb)
    for q in range(nb):
        mq = inside & (bi == q)
        if mq.sum() > 30:
            frac[q] = np.mean(dz[mq] < -e["h"] / 4)
    est = frac >= pc["allees_part_min"]
    q = 0
    while q < nb:
        if est[q]:
            q1 = q
            while q1 + 1 < nb and est[q1 + 1]:
                q1 += 1
            sa, sb = sa_lo + q * pas, sa_lo + (q1 + 1) * pas
            if sb - sa >= pc["allees_largeur_min_m"]:
                ms = (s > sa + 0.05) & (s < sb - 0.05)
                tb2, pb2 = profil(t[ms], z[ms], pc["gradins_profil_pas_m"], pc["gradins_profil_quantile"])
                ea = ajuster_escalier(tb2, pb2, (pc["gradins_giron_min_m"] / 2, e["d"] + 0.01),
                                      (pc["gradins_contremarche_min_m"] / 2, e["h"] + 0.01), pc)
                # bords de l'allée : là où les mesures redeviennent celles du rang
                allees.append(dict(s=[float(sa), float(sb)], escalier=ea))
            q = q1 + 1
        else:
            q += 1
    surf = float(cm.sum() * c * c)
    return dict(u=u.tolist(), v=v.tolist(), angle_deg=round(math.degrees(a) % 360, 2), escalier=e,
                rangs=rangs, base=base, allees=allees, surface_m2=round(surf, 1),
                emprise=dict(t=[rangs[0]["t"][0], rangs[-1]["t"][1]], s=[sa_lo, sa_hi]))


def dans_bloc(b, p, rayon):
    """Le point p (repère salle) est-il sur le bloc (emprise élargie, près des marches) ?"""
    t, s_ = float(p[:2] @ np.array(b["u"])), float(p[:2] @ np.array(b["v"]))
    em = b["emprise"]
    if not (em["t"][0] - rayon < t < em["t"][1] + rayon and em["s"][0] - rayon < s_ < em["s"][1] + rayon):
        return False
    zl = niveau_escalier(b["escalier"], np.array([t]))[0][0]
    return abs(p[2] - zl) < max(rayon, b["escalier"]["h"] * 2)


def controle_cotes(cotes, P, Pn, voisins, blocs, acc, z_sol, pc):
    """Cotes du télémètre comparées au modèle : distance entre deux points visés (posés sur la
    surface scannée), hauteur d'un point au-dessus du sol (dessous de poutre si visé dessus),
    giron et contremarche d'un bloc (valeur ajustée librement, avant d'imposer la cote)."""
    out = []
    ech = []
    for c_ in cotes:
        pos = [np.array(p_) for p_ in c_["positions"]]
        g = c_["genre"]
        mes = c_["valeur_m"]
        r = dict(nom=c_["nom"], genre=g, mesure_m=round(mes, 4))
        # chaque point visé posé sur la surface scannée la plus proche (visée à quelques cm près)
        q = []
        for p_ in pos:
            d, i = voisins.query(p_[None], 1)
            q.append(P[i[0, 0]] if np.isfinite(d[0, 0]) and d[0, 0] < pc["cotes_accroche_surface_m"] else p_)
        if g == "distance":
            if len(q) < 2:
                r["etat"] = "non située"
                out.append(r)
                continue
            mod = float(np.linalg.norm(q[1] - q[0]))
            tol = max(pc["cotes_tolerance_distance_m"], pc["cotes_tolerance_distance_pct"] / 100 * mes)
            if mes >= pc["cotes_echelle_longueur_min_m"]:
                ech.append((mod - mes) / mes * 100)
        elif g == "hauteur":
            mod = float(q[0][2] - z_sol)
            tol = pc["cotes_tolerance_hauteur_m"]
            for a_ in acc:
                ax = np.array(a_["direction"])
                rel = pos[0][:2] - np.array(a_["origine"])
                if abs(rel @ np.array([-ax[1], ax[0]])) < a_["largeur_m"] / 2 + 0.3 and \
                        -0.3 < rel @ ax < a_["longueur_m"] + 0.3 and abs(pos[0][2] - a_["dessous_m"]) < 0.3:
                    mod = a_["dessous_m"] - z_sol
                    tol = pc["tolerance_accroches_m"]
                    r["objet"] = a_["nom"]
                    break
        elif g in ("giron", "contremarche"):
            b = c_.get("_bloc")
            if b is None:
                b = next((b_ for b_ in blocs if dans_bloc(b_, pos[0], pc["cotes_rayon_bloc_m"])), None)
            if b is None:
                r["etat"] = "aucun gradin à cet endroit"
                out.append(r)
                continue
            libre = b.get("libre") or dict(giron_m=b["escalier"]["d"], contremarche_m=b["escalier"]["h"])
            mod = float(libre["giron_m" if g == "giron" else "contremarche_m"])
            tol = pc["cotes_tolerance_marche_m"]
            r["objet"] = b.get("nom")
            r["imposee"] = bool(b.get("cotes_imposees"))
        else:
            continue
        r.update(modele_m=round(mod, 4), ecart_cm=round(100 * (mod - mes), 1), tolerance_cm=round(100 * tol, 1),
                 etat="conforme" if abs(mod - mes) <= tol else "écart")
        out.append(r)
    # écart d'échelle : seulement si plusieurs grandes distances concordent (sinon c'est une cote
    # ou une visée fausse, déjà signalée)
    echelle = None
    if len(ech) >= 2 and max(ech) - min(ech) <= pc["cotes_echelle_concordance_pct"]:
        echelle = round(float(np.mean(ech)), 3)
    return out, echelle


def boite_locale(u, v, t, s, z):
    """Boîte (t0,t1)×(s0,s1)×(z0,z1) dans le repère (u, v) → sommets, faces (sans dessous)."""
    u3 = np.array([u[0], u[1], 0.0])
    v3 = np.array([v[0], v[1], 0.0])
    C = []
    for zz in z:
        for tt, ss in ((t[0], s[0]), (t[1], s[0]), (t[1], s[1]), (t[0], s[1])):
            C.append(tt * u3 + ss * v3 + np.array([0, 0, zz]))
    C = np.array(C)
    F = np.array([[4, 5, 6], [4, 6, 7],                # dessus
                  [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return C, F


def marche(u, v, t, s, zb, zf, zt, dos):
    """Une marche vue : dessus, contremarche (de zf à zt), côtés (de zb à zt), dos si dernier rang.
    Renvoie sommets, faces, et le masque des faces « vues » (dessus, contremarche) pour l'écart."""
    u3 = np.array([u[0], u[1], 0.0])
    v3 = np.array([v[0], v[1], 0.0])

    def p(tt, ss, zz):
        return tt * u3 + ss * v3 + np.array([0, 0, zz])

    t0, t1 = t
    s0, s1 = s
    V = [p(t0, s0, zt), p(t1, s0, zt), p(t1, s1, zt), p(t0, s1, zt),      # 0-3 dessus
         p(t0, s0, zf), p(t0, s1, zf),                                      # 4-5 pied de contremarche
         p(t0, s0, zb), p(t1, s0, zb), p(t1, s1, zb), p(t0, s1, zb)]        # 6-9 base
    F = [[0, 1, 2], [0, 2, 3],                 # dessus
         [5, 4, 0], [5, 0, 3],                 # contremarche (vers -u)
         [6, 7, 1], [6, 1, 0],                 # côté s0 (vers -v)
         [8, 9, 3], [8, 3, 2]]                 # côté s1 (vers +v)
    vu = [True] * 4 + [False] * 4
    if dos:
        F += [[7, 8, 2], [7, 2, 1]]
        vu += [False, False]
    return np.array(V), np.array(F), np.array(vu)


def _assembler(parts):
    if not parts:
        return np.zeros((0, 3)), np.zeros((0, 3), int), np.zeros(0, bool)
    Vs, Fs, Ms, n = [], [], [], 0
    for V, F, M in parts:
        Vs.append(V)
        Fs.append(F + n)
        Ms.append(M)
        n += len(V)
    return np.concatenate(Vs), np.concatenate(Fs), np.concatenate(Ms)


def maillage_bloc(b):
    """Rangs en marches pleines (coupées aux allées) et marches des allées."""
    u, v = b["u"], b["v"]
    alle = sorted(b["allees"], key=lambda a: a["s"][0])
    parts = []
    nr = len(b["rangs"])
    for i, r in enumerate(b["rangs"]):
        s0, s1 = r["s"]
        cuts = [s0]
        for a in alle:
            if a["s"][0] > s0 and a["s"][1] < s1:
                cuts += [a["s"][0], a["s"][1]]
        cuts.append(s1)
        zf = b["base"] if i == 0 else b["rangs"][i - 1]["z"]
        for q in range(0, len(cuts), 2):
            if cuts[q + 1] - cuts[q] < 0.05:
                continue
            parts.append(marche(u, v, r["t"], (cuts[q], cuts[q + 1]), b["base"], zf, r["z"], i == nr - 1))
    gradin = _assembler(parts)
    allees = []
    t_start, t_end = b["rangs"][0]["t"][0], b["rangs"][-1]["t"][1]
    for a in alle:
        ea = a["escalier"]
        if ea is None:
            continue
        ap = []
        kk = int(math.floor((t_start - ea["t0"]) / ea["d"] + 1e-6))
        zprev = b["base"]
        while True:
            ta = max(ea["t0"] + kk * ea["d"], t_start)
            if ta >= t_end - 0.02:
                break
            tb = min(ea["t0"] + (kk + 1) * ea["d"], t_end)
            zt = ea["c"] + ea["h"] * kk
            if zt > b["base"] + 0.02:
                ap.append(marche(u, v, (ta, tb), tuple(a["s"]), b["base"], max(zprev, b["base"]), zt,
                                 tb >= t_end - 0.02))
                zprev = zt
            kk += 1
        if ap:
            allees.append(_assembler(ap))
    return gradin, allees


# ---------------------------------------------------------------------------
# Plateformes
# ---------------------------------------------------------------------------

def recaler_bords(poly, Pv, Nv, zlo, zhi, rech=0.3):
    """Déplace chaque côté du polygone sur la face verticale vue (si elle l'est), puis recalcule
    les sommets à l'intersection des côtés voisins."""
    n = len(poly)
    lignes = []
    for q in range(n):
        A, B = poly[q], poly[(q + 1) % n]
        L = np.linalg.norm(B - A)
        a = (B - A) / max(L, 1e-9)
        no = np.array([a[1], -a[0]])           # extérieur (polygone en sens direct)
        rel = Pv[:, :2] - A
        al, off = rel @ a, rel @ no
        m = (al > 0.1) & (al < L - 0.1) & (np.abs(off) < rech) & ((Nv[:, :2] @ no) > 0.8) & \
            (Pv[:, 2] > zlo) & (Pv[:, 2] < zhi)
        dec = float(np.median(off[m])) if m.sum() >= max(15, 10 * L) else 0.0
        lignes.append((A + dec * no, a))
    out = []
    for q in range(n):
        (p1, a1), (p2, a2) = lignes[q - 1], lignes[q]
        M = np.array([a1, -a2]).T
        if abs(np.linalg.det(M)) < 1e-6:
            out.append(p2)
            continue
        k = np.linalg.solve(M, p2 - p1)
        out.append(p1 + k[0] * a1)
    out = np.array(out)
    # garde-fou : un recalage qui déforme trop est ignoré
    if np.max(np.linalg.norm(out - poly, axis=1)) > 2 * rech:
        return poly
    return out


def polygone(mask, c, lo, rect_min, inconnu=None):
    """Contour de l'emprise (repère salle) : rectangle si l'emprise en est un (les cellules non
    vues comptent pour), sinon polygone."""
    m8 = mask.astype(np.uint8)
    cs, _ = cv2.findContours(m8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cs:
        return None, "vide"
    cnt = max(cs, key=cv2.contourArea)
    area = mask.sum()
    rect = cv2.minAreaRect(cnt.astype(np.float32))
    (cx, cy), (w, h), ang = rect
    if inconnu is not None and w * h > 0:
        box = np.zeros_like(m8)
        cv2.fillConvexPoly(box, np.round(cv2.boxPoints(rect)).astype(np.int32), 1)
        area = float(((mask | inconnu) & (box > 0)).sum())
    if w * h > 0 and area / ((w + 1) * (h + 1)) >= rect_min:
        # angle calé sur les axes s'il en est proche
        a = ang % 90
        if a < 3 or a > 87:
            ys, xs = np.nonzero(mask)
            pts = np.array([[xs.min(), ys.min()], [xs.max() + 1, ys.min()], [xs.max() + 1, ys.max() + 1],
                            [xs.min(), ys.max() + 1]], float)
        else:
            pts = cv2.boxPoints(((cx + 0.5, cy + 0.5), (w + 1, h + 1), ang))
        forme = "rectangle"
    else:
        pts = cv2.approxPolyDP(cnt, 1.5, True)[:, 0, :].astype(float) + 0.5
        forme = "polygone"
    P = np.c_[lo[0] + pts[:, 0] * c, lo[1] + pts[:, 1] * c]
    # sens direct
    if 0.5 * np.sum(P[:, 0] * np.roll(P[:, 1], -1) - np.roll(P[:, 0], -1) * P[:, 1]) < 0:
        P = P[::-1]
    return P, forme


def trianguler(P):
    """Oreilles (polygone simple, sens direct)."""
    idx = list(range(len(P)))
    T = []
    guard = 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        found = False
        for q in range(len(idx)):
            a, b, cc = idx[q - 1], idx[q], idx[(q + 1) % len(idx)]
            A, B, C = P[a], P[b], P[cc]
            cr = (B[0] - A[0]) * (C[1] - A[1]) - (B[1] - A[1]) * (C[0] - A[0])
            if cr <= 1e-12:
                continue
            inside = False
            for o in idx:
                if o in (a, b, cc):
                    continue
                p = P[o]
                d1 = (B[0] - A[0]) * (p[1] - A[1]) - (B[1] - A[1]) * (p[0] - A[0])
                d2 = (C[0] - B[0]) * (p[1] - B[1]) - (C[1] - B[1]) * (p[0] - B[0])
                d3 = (A[0] - C[0]) * (p[1] - C[1]) - (A[1] - C[1]) * (p[0] - C[0])
                if d1 >= 0 and d2 >= 0 and d3 >= 0:
                    inside = True
                    break
            if not inside:
                T.append((a, b, cc))
                idx.pop(q)
                found = True
                break
        if not found:
            break
    if len(idx) == 3:
        T.append(tuple(idx))
    return np.array(T, int).reshape(-1, 3)


def prisme(P2, z0, z1, dessous=False):
    n = len(P2)
    V = np.r_[np.c_[P2, np.full(n, z0)], np.c_[P2, np.full(n, z1)]]
    T = trianguler(P2)
    F = [T + n]
    if dessous:
        F.append(T[:, ::-1])
    side = []
    for q in range(n):
        a, b = q, (q + 1) % n
        side += [(a, b, b + n), (a, b + n, a + n)]
    F.append(np.array(side))
    return V, np.concatenate(F)


def dans_polygone(P2, poly):
    """Points (x, y) dans le polygone (rayons)."""
    x, y = P2[:, 0], P2[:, 1]
    ins = np.zeros(len(P2), bool)
    n = len(poly)
    for q in range(n):
        x1, y1 = poly[q]
        x2, y2 = poly[(q + 1) % n]
        cond = (y1 > y) != (y2 > y)
        xi = (x2 - x1) * (y - y1) / np.where(y2 - y1 == 0, 1e-12, y2 - y1) + x1
        ins ^= cond & (x < xi)
    return ins


def dist_contour(P2, poly):
    d = np.full(len(P2), np.inf)
    n = len(poly)
    for q in range(n):
        A, B = poly[q], poly[(q + 1) % n]
        AB = B - A
        tt = np.clip(((P2 - A) @ AB) / max(AB @ AB, 1e-12), 0, 1)
        d = np.minimum(d, np.linalg.norm(P2 - (A + tt[:, None] * AB), axis=1))
    return d


def plateformes(Pu, Pd, grille, Hm, exclus, pc, z_sol, aire_ech, n0, ctx=None):
    c = grille.c
    pente, _, rms, ok = pente_locale(Hm, c, pc["plateformes_fenetre_m"], frac_min=0.3)
    plat = ok & (pente < math.tan(math.radians(pc["plateformes_pente_max_deg"]))) & ~exclus
    saut = pc["plateformes_saut_max_m"]
    cut = np.zeros_like(plat)
    with np.errstate(invalid="ignore"):
        dx = np.abs(Hm[:, 1:] - Hm[:, :-1]) > saut      # NaN : pas une coupure
        dy = np.abs(Hm[1:, :] - Hm[:-1, :]) > saut
    cut[:, 1:] |= dx
    cut[:, :-1] |= dx
    cut[1:, :] |= dy
    cut[:-1, :] |= dy
    n, lab = cv2.connectedComponents((plat & ~cut).astype(np.uint8), connectivity=4)
    out = []
    X, Y = grille.centres()
    for L in range(1, n):
        cm = lab == L
        # le noyau plat perd une demi-fenêtre sur chaque bord : petit seuil ici, vrai seuil après
        # avoir recollé les bords (une régie de 1,2 x 0,8 m n'a qu'un noyau de ~0,4 m²)
        if cm.sum() * c * c < 0.3 * pc["plateformes_surface_min_m2"]:
            continue
        top = float(np.median(Hm[cm]))
        # recoller les cellules de bord (coupées) au même niveau
        grow = cv2.dilate(cm.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        cm = cm | (grow & np.isfinite(Hm) & (np.abs(Hm - top) < saut) & ~exclus)
        cm = cv2.morphologyEx(cm.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)).astype(bool)
        inconnu = None if ctx is None else ~ctx["occupe"]
        poly, forme = polygone(cm, c, grille.lo, pc["plateformes_rectangle_min"], inconnu)
        if poly is None or len(poly) < 3:
            continue
        if ctx is not None:
            poly = recaler_bords(poly, ctx["Pv"], ctx["Nv"], z_sol + 0.03, top - 0.02)
        aire_poly = 0.5 * abs(float(np.sum(poly[:, 0] * np.roll(poly[:, 1], -1) - np.roll(poly[:, 0], -1) * poly[:, 1])))
        if aire_poly < pc["plateformes_surface_min_m2"]:
            continue
        aire = float(cm.sum() * c * c)
        # épaisseur : dessous vu (surfaces tournées vers le bas sous l'emprise) ?
        ins_d = dans_polygone(Pd[:, :2], poly) & (Pd[:, 2] < top - 0.03) & (Pd[:, 2] > top - pc["plateformes_epaisseur_max_m"])
        dessous_vu = ins_d.sum() * aire_ech >= pc["plateformes_dessous_vu_pct"] / 100 * aire
        if dessous_vu:
            bas = float(np.median(Pd[ins_d, 2]))
            appui = "dessous vu"
        else:
            # plein jusqu'au niveau autour (sol, ou rang devant)
            ring = cv2.dilate(cm.astype(np.uint8), np.ones((13, 13), np.uint8)).astype(bool) & ~cm
            zr = Hm[ring & np.isfinite(Hm) & (Hm < top - 0.05)]
            bas = float(np.percentile(zr, 20)) if len(zr) > 10 else z_sol
            if not len(zr) > 10 or top - z_sol < 0.15 or bas - z_sol < pc["plateformes_saut_sol_m"]:
                bas = z_sol
            appui = "plein (dessous non vu)"
        out.append(dict(nom=f"Plateforme {n0 + len(out) + 1}", haut_m=round(top, 4), bas_m=round(bas, 4),
                        epaisseur_m=round(top - bas, 3), emprise=poly.round(4).tolist(), forme=forme,
                        surface_m2=round(aire, 2), dessous=appui, _mask=cm))
    return out


# ---------------------------------------------------------------------------
# Accroches : poutres, IPN, ponts sous le plafond
# ---------------------------------------------------------------------------

def accroches(Pz, grille, z_plafond, pc, lo_box=None, hi_box=None):
    c = grille.c
    if len(Pz) < 50:
        return []
    occ = np.zeros((grille.ny, grille.nx), np.uint8)
    i, j = grille.ij(Pz)
    occ[i, j] = 255
    occ = cv2.morphologyEx(occ, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    Lmin = pc["accroches_longueur_min_m"] / c
    lines = cv2.HoughLinesP(occ, 1, np.pi / 360, threshold=int(Lmin * 0.6), minLineLength=Lmin,
                            maxLineGap=pc["accroches_trou_max_m"] / c)
    if lines is None:
        return []
    segs = []
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
        A = grille.lo + (np.array([x1, y1]) + 0.5) * c
        B = grille.lo + (np.array([x2, y2]) + 0.5) * c
        segs.append((A, B))
    segs.sort(key=lambda ab: -np.linalg.norm(ab[1] - ab[0]))
    pris = []
    out = []
    wmax = pc["accroches_largeur_max_m"]
    for A, B in segs:
        d = B - A
        L = np.linalg.norm(d)
        a = d / L
        a = np.array([math.cos(caler_axes(math.atan2(a[1], a[0]), 3)), math.sin(caler_axes(math.atan2(a[1], a[0]), 3))])
        nrm = np.array([-a[1], a[0]])
        dup = False
        for (a2, o2, r2) in pris:
            if abs(a @ a2) > math.cos(math.radians(5)) and abs((A - o2) @ np.array([-a2[1], a2[0]])) < r2:
                dup = True
                break
        if dup:
            continue
        al = (Pz[:, :2] - A) @ a
        pe = (Pz[:, :2] - A) @ nrm
        sel = (np.abs(pe) < wmax) & (al > -L) & (al < 2 * L)
        if sel.sum() < 30:
            continue
        # recentrage sur le paquet de points (le segment peut longer un bord)
        p50 = np.median(pe[sel])
        sel = sel & (np.abs(pe - p50) < wmax / 2 + c)
        lo_, hi_ = np.percentile(pe[sel], [3, 97])
        larg = float(hi_ - lo_)
        mid = (lo_ + hi_) / 2
        if larg > wmax:
            continue
        # étendue : tranches de 10 cm occupées, sans trou de plus de accroches_trou_max_m
        tr = np.unique(np.floor(al[sel] / 0.1).astype(int))
        if not len(tr):
            continue
        gaps = np.flatnonzero(np.diff(tr) * 0.1 > pc["accroches_trou_max_m"])
        bounds = np.split(tr, gaps + 1)
        best = max(bounds, key=len)
        t0_, t1_ = best[0] * 0.1, (best[-1] + 1) * 0.1
        long_ = t1_ - t0_
        if long_ < pc["accroches_longueur_min_m"] or long_ / max(larg, c) < pc["accroches_allongement_min"]:
            continue
        sel = sel & (al >= t0_) & (al <= t1_)
        # dessous : z mini par tranche de 20 cm, médiane (robuste aux croisements)
        zz = Pz[sel, 2]
        tb_ = np.floor(al[sel] / 0.2).astype(int)
        o = np.lexsort((zz, tb_))
        tbs, zs = tb_[o], zz[o]
        first = np.r_[True, tbs[1:] != tbs[:-1]]
        bas = float(np.median(zs[first]))
        last = np.r_[tbs[1:] != tbs[:-1], True]
        haut = float(np.median(zs[last]))
        if z_plafond - haut < pc["accroches_colle_plafond_m"]:
            haut = z_plafond
            genre = "poutre / IPN"
        else:
            genre = "structure suspendue (pont…)"
        o2 = A + mid * nrm
        # bout de poutre près d'un mur (zone écartée) : prolongée jusqu'au mur
        if lo_box is not None:
            for bout in (0, 1):
                p_ = o2 + (t0_ if bout == 0 else t1_) * a
                sens = -a if bout == 0 else a
                with np.errstate(divide="ignore"):
                    lim = np.where(sens > 1e-6, (hi_box - p_) / sens, np.where(sens < -1e-6, (lo_box - p_) / sens, np.inf))
                dmur = float(np.min(lim))
                if 0 < dmur < pc["accroches_marge_murs_m"] + 0.25:
                    if bout == 0:
                        t0_ -= dmur
                    else:
                        t1_ += dmur
            long_ = t1_ - t0_
        pris.append((a, o2, larg / 2 + 0.15))
        out.append(dict(nom=f"Accroche {len(out) + 1}", genre=genre, origine=(o2 + t0_ * a).round(4).tolist(),
                        direction=a.round(5).tolist(), longueur_m=round(float(long_), 3),
                        largeur_m=round(larg, 3), dessous_m=round(bas, 4), dessus_m=round(haut, 4)))
    return out


def maillage_accroche(r):
    a = np.array(r["direction"])
    nrm = np.array([-a[1], a[0]])
    o = np.array(r["origine"])
    # repère (a, nrm) : boîte centrée en travers
    C, F = boite_locale(a, nrm, (0, r["longueur_m"]), (-r["largeur_m"] / 2, r["largeur_m"] / 2),
                        (r["dessous_m"], r["dessus_m"]))
    C[:, :2] += o
    # dessous visible : on l'ajoute (les boîtes posées n'en ont pas)
    F = np.r_[F, [[0, 2, 1], [0, 3, 2]]]
    return C, F


# ---------------------------------------------------------------------------
# Affectation des faces du scan, écarts, export
# ---------------------------------------------------------------------------

def coord_bloc(b, P2):
    u, v = np.array(b["u"]), np.array(b["v"])
    return P2 @ u, P2 @ v


def affecter(Cf, Nf, objets_env, lo, hi, blocs, plats, acc, pc):
    """Catégorie de chaque face du scan : -1 = rien (volume scanné), sinon index d'objet."""
    n = len(Cf)
    lab = np.full(n, -1, np.int64)
    groupe = np.full(n, -1, np.int64)        # bloc / plateforme qui « porte » un volume résiduel
    tol_e = pc["tolerance_enveloppe_m"] * 2
    tol_v = pc["tolerance_volumes_m"]
    k = 0
    for r in objets_env:
        if r["plan"]:
            ax, cote, sg = r["axe"], r["cote"], r["sens"]
            pos = (lo, hi)[cote][ax]
            m = (lab < 0) & (np.abs(Cf[:, ax] - pos) < tol_e) & (Nf[:, ax] * sg > 0.7)
            lab[m] = k
        r["_id"] = k
        k += 1
    for bi, b in enumerate(blocs):
        t, s = coord_bloc(b, Cf[:, :2])
        e = b["escalier"]
        em = b["emprise"]
        ins = (t > em["t"][0] - tol_v) & (t < em["t"][1] + tol_v) & (s > em["s"][0] - tol_v) & (s < em["s"][1] + tol_v)
        d = np.full(n, np.inf)
        d[ins] = distance_escalier(e, t[ins], Cf[ins, 2])
        # côtés du bloc
        side = ins & ((np.abs(s - em["s"][0]) < tol_v) | (np.abs(s - em["s"][1]) < tol_v)) & \
            (Cf[:, 2] >= b["base"] - tol_v) & (Cf[:, 2] <= niveau_escalier(e, t)[0] + tol_v)
        in_al = np.zeros(n, bool)
        for a in b["allees"]:
            in_al |= ins & (s > a["s"][0]) & (s < a["s"][1])
            if a["escalier"] is not None:
                da = np.full(n, np.inf)
                mm = ins & (s > a["s"][0] - tol_v) & (s < a["s"][1] + tol_v)
                da[mm] = distance_escalier(a["escalier"], t[mm], Cf[mm, 2])
                m = (lab < 0) & (da < tol_v)
                lab[m] = k + 1
        m = (lab < 0) & ((d < tol_v) & ~in_al | side)
        lab[m] = k
        zl = niveau_escalier(e, t)[0]
        g = (lab < 0) & ins & (Cf[:, 2] > zl - tol_v) & (Cf[:, 2] < zl + pc["gradins_sieges_max_m"])
        groupe[g] = k
        b["_id"], b["_id_allees"] = k, k + 1
        k += 2
    for p in plats:
        poly = np.array(p["emprise"])
        ins = dans_polygone(Cf[:, :2], poly)
        dc = dist_contour(Cf[:, :2], poly)
        top = (ins | (dc < tol_v)) & (np.abs(Cf[:, 2] - p["haut_m"]) < tol_v)
        side = (dc < tol_v) & (Cf[:, 2] > p["bas_m"] - tol_v) & (Cf[:, 2] < p["haut_m"] + tol_v)
        under = ins & (p["dessous"] == "dessous vu") & (np.abs(Cf[:, 2] - p["bas_m"]) < tol_v)
        m = (lab < 0) & (top | side | under)
        lab[m] = k
        g = (lab < 0) & ins & (Cf[:, 2] > p["haut_m"]) & (Cf[:, 2] < p["haut_m"] + pc["plateformes_objets_max_m"])
        groupe[g] = k
        p["_id"] = k
        k += 1
    tol_a = pc["tolerance_accroches_m"] * 2
    for r in acc:
        a = np.array(r["direction"])
        nrm = np.array([-a[1], a[0]])
        rel = Cf[:, :2] - np.array(r["origine"])
        al, pe = rel @ a, rel @ nrm
        m = (lab < 0) & (al > -tol_a) & (al < r["longueur_m"] + tol_a) & (np.abs(pe) < r["largeur_m"] / 2 + tol_a) & \
            (Cf[:, 2] > r["dessous_m"] - tol_a) & (Cf[:, 2] < r["dessus_m"] + tol_a)
        lab[m] = k
        r["_id"] = k
        k += 1
    return lab, groupe


def echantillons_objet(V, F, dens, rng, maxn=200_000):
    if not len(F):
        return np.zeros((0, 3))
    P, _, _, _ = echantillonner(V, F, dens, maxn, rng)
    return P


def ecart(Vo, Fo, scan, pc, cat, rng):
    """Écart d'un objet au scan : pour des points de sa surface, distance à la surface scannée
    la plus proche (point-plan sur les voisins du scan, qui est échantillonné)."""
    voisins, Ps, Ns = scan
    tol = pc[TOL_CAT.get(cat, "tolerance_volumes_m")]
    P = echantillons_objet(Vo, Fo, pc["ecart_densite_par_m2"], rng)
    if not len(P):
        return dict(appui_pct=0.0)
    dk, ik = voisins.query(P, 8)
    ik = np.where(ik < 0, 0, ik)
    rel = P[:, None, :] - Ps[ik]
    sn = np.einsum("nkj,nkj->nk", rel, Ns[ik])          # distance signée (côté normale du scan)
    dn = np.abs(sn)
    tang = np.sqrt(np.maximum(dk ** 2 - dn ** 2, 0))
    dd = np.where(tang < pc["ecart_voisinage_m"], dn, np.inf)
    j = dd.argmin(1)
    d = dd[np.arange(len(P)), j]
    sd = sn[np.arange(len(P)), j]
    ap = np.isfinite(d) & (d <= pc["ecart_appui_m"])
    out = dict(appui_pct=round(100 * float(ap.mean()), 1), tolerance_cm=round(tol * 100, 1))
    if ap.sum() >= 20:
        # écart par plaque de surface (médiane des écarts signés sur ~ecart_plaque_m) : le bruit
        # du scan se moyenne, une erreur de forme ou de position du modèle reste
        q = np.floor(P[ap] / pc["ecart_plaque_m"]).astype(np.int64)
        key = (q[:, 0] * 73856093) ^ (q[:, 1] * 19349663) ^ (q[:, 2] * 83492791)
        o = np.argsort(key, kind="stable")
        ks, vs = key[o], sd[ap][o]
        cut = np.flatnonzero(np.diff(ks)) + 1
        groupes = [g for g in np.split(vs, cut) if len(g) >= 5]
        med = np.array([np.median(g) for g in groupes]) if groupes else np.median(vs)[None]
        bruit = np.median(np.concatenate([np.abs(g - np.median(g)) for g in groupes])) * 1.4826 if groupes else 0.0
        out["decalage_cm"] = round(100 * float(np.median(sd[ap])), 2)
        out["ecart_median_cm"] = round(100 * float(np.median(np.abs(med))), 2)
        out["ecart_90_cm"] = round(100 * float(np.percentile(np.abs(med), 90)), 2)
        out["bruit_scan_cm"] = round(100 * float(bruit), 2)
    amin = pc["appui_min_pct"].get(cat, 40) if isinstance(pc["appui_min_pct"], dict) else pc["appui_min_pct"]
    if out["appui_pct"] < amin:
        out["etat"] = "à vérifier"
    elif out.get("ecart_90_cm", 1e9) > tol * 100:
        out["etat"] = "écart"
    else:
        out["etat"] = "conforme"
    return out


def construire(V, F, dims, pc, cls=None, rng=None, reperes=None, cotes=None, plan=None, sieges=None):
    """Modèle propre depuis le maillage détaillé (repère salle). dims : width/height/depth.
    cls : classe de confiance par sommet ("mesure", "peu_sur", "invente") ou None.
    plan : dict(segments (n, 2, 2) en repère salle, reglages = section [plan], calage = "affiner"
    (déjà calé par le traitement) ou "complet" (à caler ici)), ou None.
    sieges : dict(graines = positions du (des) siège(s) modèle(s) visé(s) avec l'app, fins =
    points denses fins (P, N) autour de chaque graine ou None), ou None (vcap ≥ 0.12.0).
    Renvoie (objets, resume) ; objets = liste de dict(nom, categorie, V, F, ...)."""
    t_0 = time.time()
    rng = rng or np.random.default_rng(0)
    W, H, D = dims["width"], dims["height"], dims["depth"]
    lo = np.array([-W / 2, 0.0, 0.0])
    hi = np.array([W / 2, D, H])
    Nf, Af = normales_faces(V, F)
    Cf = V[F].mean(1)
    P, N, fid, aire_ech = echantillonner(V, F, pc["echantillons_par_m2"], pc["echantillons_max"], rng)
    if cls is not None:
        # une face « devinée » (Poisson a bouché un trou) n'appuie aucun objet
        inv = np.asarray(cls)[F] == "invente"
        f_inv = inv.sum(1) >= 2
        keep = ~f_inv[fid]
        P, N, fid = P[keep], N[keep], fid[keep]
    _log(f"{len(P)} points de surface ({aire_ech * 1e4:.1f} cm² par point)")
    lo, hi, env = enveloppe(P, N, lo, hi, pc, aire_ech)
    # lieu complexe (vcap ≥ 0.10.0 : arène, Zénith) : la boîte n'est que l'étendue du lieu ; une
    # de ses faces n'est une paroi que si le scan la confirme presque partout (sinon : murs en
    # arc, obliques ou multiples, gardés en maillage scanné), et le pourtour réel du lieu
    # remplace la marge aux faces de la boîte pour chercher les accroches
    pourtour = None
    if dims.get("lieu") == "complexe":
        for r in env:
            if r["plan"] and r["appui_pct"] < pc.get("enveloppe_appui_min_complexe_pct", 85.0):
                r["plan"] = False
                r["remarque"] = "lieu complexe : face de la boîte englobante, pas une paroi"
        from .confiance import Pourtour
        pourtour = Pourtour(V, F, dims, rng=rng)
    z_sol, z_plaf = lo[2], hi[2]
    # plan coté : calage affiné sur les surfaces verticales du scan dense, puis murs aimantés
    S_plan, plan_res = None, None
    if plan is not None and len(plan.get("segments", [])):
        S_plan, plan_res = _caler_plan(plan, P, N, z_sol, pc)
        if S_plan is not None:
            plan_res["parois"] = plan_parois(lo, hi, env, S_plan, pc)
    on_env = np.zeros(len(P), bool)
    for r in env:
        if r["plan"]:
            on_env |= r.pop("_sup")
        else:
            r.pop("_sup")
    grille = Grille(lo, hi, pc["cellule_m"])
    up = (N[:, 2] > math.cos(math.radians(pc["dessus_angle_deg"]))) & ~on_env & \
         (P[:, 2] > z_sol + pc["tolerance_volumes_m"]) & (P[:, 2] < z_plaf - 0.15)
    down = (N[:, 2] < -math.cos(math.radians(pc["dessus_angle_deg"]))) & ~on_env
    Pu, Pd = P[up], P[down]
    vert = (np.abs(N[:, 2]) < 0.3) & ~on_env
    ctx = dict(Pv=P[vert], Nv=N[vert])
    ctx["cotes"] = []
    for c_ in cotes or []:
        pos = [e["position"] for e in c_.get("ends", []) if e.get("position") is not None]
        if c_.get("valeur_m") is None or not pos:
            continue
        ctx["cotes"].append(dict(nom=c_.get("name"), genre=str(c_.get("kind", ""))[5:], valeur_m=float(c_["valeur_m"]),
                                 positions=pos))
    occ = np.zeros(grille.ny * grille.nx, bool)
    occ[grille.flat(P[N[:, 2] > 0.5])] = True
    ctx["occupe"] = occ.reshape(grille.ny, grille.nx)        # cellules où une surface « dessus » est vue
    zone = (P[:, 2] > z_plaf - min(pc["accroches_zone_m"], 0.4 * (z_plaf - z_sol))) & ~on_env & \
        (P[:, 2] < z_plaf - pc["accroches_sous_plafond_min_m"]) & \
        (P[:, 0] > lo[0] + pc["accroches_marge_murs_m"]) & (P[:, 0] < hi[0] - pc["accroches_marge_murs_m"]) & \
        (P[:, 1] > lo[1] + pc["accroches_marge_murs_m"]) & (P[:, 1] < hi[1] - pc["accroches_marge_murs_m"])
    if pourtour is not None:
        zone &= ~pourtour.est_mur(P)
    acc = accroches(P[zone], grille, z_plaf, pc, lo[:2], hi[:2])
    for r in acc:   # le dessus d'un pont n'est pas une plateforme
        a_ = np.array(r["direction"])
        rel = Pu[:, :2] - np.array(r["origine"])
        al, pe = rel @ a_, rel @ np.array([-a_[1], a_[0]])
        dedans = (al > -0.1) & (al < r["longueur_m"] + 0.1) & (np.abs(pe) < r["largeur_m"] / 2 + 0.1) & \
            (Pu[:, 2] > r["dessous_m"] - 0.1) & (Pu[:, 2] < r["dessus_m"] + 0.1)
        Pu = Pu[~dedans]
    blocs, plats = [], []
    exclus_tot = np.zeros((grille.ny, grille.nx), bool)
    for passe in range(pc["passes"]):
        if len(Pu) < 100:
            break
        bl, Hm = gradins(Pu, grille, pc, z_sol, len(blocs), rng, aire_ech, ctx)
        exclus = np.zeros_like(exclus_tot)
        keep = np.ones(len(Pu), bool)
        for b in bl:
            t, s = coord_bloc(b, Pu[:, :2])
            em = b["emprise"]
            inb = (t > em["t"][0] - 0.05) & (t < em["t"][1] + 0.05) & (s > em["s"][0] - 0.05) & (s < em["s"][1] + 0.05)
            zl = niveau_escalier(b["escalier"], t)[0]
            keep &= ~(inb & (Pu[:, 2] < zl + pc["gradins_sieges_max_m"]))
            # cellules couvertes par le bloc
            X, Y = grille.centres()
            tg, sg_ = X * b["u"][0] + Y * b["u"][1], X * b["v"][0] + Y * b["v"][1]
            exclus |= (tg > em["t"][0] - 0.1) & (tg < em["t"][1] + 0.1) & (sg_ > em["s"][0] - 0.1) & (sg_ < em["s"][1] + 0.1)
        blocs += bl
        pl = plateformes(Pu, Pd, grille, Hm, exclus | exclus_tot, pc, z_sol, aire_ech, len(plats), ctx)
        for p in pl:
            ins = dans_polygone(Pu[:, :2], np.array(p["emprise"]))
            keep &= ~(ins & (Pu[:, 2] < p["haut_m"] + pc["plateformes_objets_max_m"]))
            exclus |= p.pop("_mask")
        plats += pl
        exclus_tot |= exclus
        if not bl and not pl:
            break
        Pu = Pu[keep]
    _log(f"{len(blocs)} gradins, {len(plats)} plateformes, {len(acc)} accroches")
    if S_plan is not None:
        plan_res["gradins"] = [plan_gradin(b, S_plan, pc) for b in blocs]
        plan_res["plateformes"] = []
        for p_ in plats:
            poly, nc = plan_polygone(p_["emprise"], S_plan, pc) if pc["plan_fait_foi"] else (p_["emprise"], 0)
            p_["emprise"] = np.asarray(poly).round(4).tolist()
            p_["plan"] = dict(cotes_cales=int(nc))
            plan_res["plateformes"].append(dict(nom=p_["nom"], cotes_cales=int(nc), cotes=len(poly)))
        _log("plan : " + ", ".join(f"{x['nom']} {x['etat']}" for x in plan_res["parois"]) + " ; "
             f"{sum(g['cale'] for g in plan_res['gradins'])}/{len(blocs)} gradins et "
             f"{sum(x['cotes_cales'] > 0 for x in plan_res['plateformes'])}/{len(plats)} plateformes calés")
    # sièges : le siège modèle scanné de près, dupliqué sur chaque place (vcap ≥ 0.12.0)
    sieges_obj, sieges_res = [], None
    if sieges is not None and pc.get("sieges", True):
        from . import siege as sg
        ent = [c_ for c_ in ctx["cotes"] if c_["genre"] == "entraxe"]
        pts_plan = sieges.get("plan")
        if pts_plan is not None and len(pts_plan) and S_plan is not None and (plan_res or {}).get("similitude"):
            from . import plan as planm   # même recalage que les traits du plan
            pts_plan = planm.appliquer(np.array(plan_res["similitude"]), np.asarray(pts_plan, float))
        sieges_obj, sieges_res = sg.construire_sieges(blocs, P, V, F, sieges.get("graines") or [], ent,
                                                     sieges.get("fins"), pc, plan=pts_plan)
    # objets
    objets = []
    for r in env:
        if r["plan"]:
            Q, Fq = quad_env(r, lo, hi)
            objets.append(dict(nom=r["nom"], categorie="enveloppe", V=Q, F=Fq, infos=r))
    for b in blocs:
        (gV, gF, gM), alls = maillage_bloc(b)
        e = b["escalier"]
        objets.append(dict(nom=b["nom"], categorie="gradins", V=gV, F=gF, vu=gM, infos=b))
        for q, (aV, aF, aM) in enumerate(alls):
            objets.append(dict(nom=f"{b['nom']} - allée {q + 1}", categorie="allees", V=aV, F=aF, vu=aM,
                               infos=b["allees"][q]))
        b["resume"] = dict(rangs=len(b["rangs"]), giron_m=round(e["d"], 3), contremarche_m=round(e["h"], 3),
                           premier_rang_m=round(b["rangs"][0]["z"], 3), base_m=round(b["base"], 3),
                           hauteur_premier_rang_m=round(b["rangs"][0]["z"] - b["base"], 3),
                           dernier_rang_m=round(b["rangs"][-1]["z"], 3), direction_deg=b["angle_deg"],
                           largeur_m=round(b["emprise"]["s"][1] - b["emprise"]["s"][0], 2),
                           rangs_vus=int(sum(r["vu"] for r in b["rangs"])), allees=len(b["allees"]))
    objets += sieges_obj
    for p in plats:
        Vp, Fp = prisme(np.array(p["emprise"]), p["bas_m"], p["haut_m"], dessous=p["dessous"] == "dessous vu")
        objets.append(dict(nom=p["nom"], categorie="plateformes", V=Vp, F=Fp, infos=p))
    for r in acc:
        Va, Fa = maillage_accroche(r)
        r["nom"] = f"{r['nom']} ({'IPN' if r['genre'].startswith('poutre') else 'pont'}, dessous {r['dessous_m']:.2f} m)"
        vu = np.zeros(len(Fa), bool)
        vu[-2:] = True     # l'écart d'une accroche se mesure sur son dessous (hauteur sous poutre)
        objets.append(dict(nom=r["nom"], categorie="accroches", V=Va, F=Fa, vu=vu, infos=r))
    if S_plan is not None and pc["plan_traits_exporter"]:
        Vt, Ft = traits_plan(S_plan, z_sol + 0.003, pc["plan_traits_largeur_m"])
        objets.append(dict(nom="Plan coté (traits au sol)", categorie="plan", V=Vt, F=Ft,
                           infos=dict(traits=int(len(S_plan)))))
    # repères visés avec l'app (points d'accroche, IPN nommés) : objets nommés, et contrôle
    # croisé avec les poutres trouvées dans le scan
    rep_json = []
    for r in reperes or []:
        pos = [e.get("position") for e in r.get("ends", []) if e.get("position") is not None]
        if not pos:
            continue
        Vr, Fr = repere_maillage(np.array(pos, float), pc["reperes_taille_m"])
        objets.append(dict(nom=f"Repère {r.get('name', '?')}", categorie="reperes", V=Vr, F=Fr, infos=r))
        rj = dict(nom=r.get("name"), genre=r.get("kind"), positions=[[round(x, 4) for x in p_] for p_ in pos])
        for a_ in acc:
            ax = np.array(a_["direction"])
            no = np.array([-ax[1], ax[0]])
            rel = np.array(pos)[:, :2] - np.array(a_["origine"])
            if np.all(np.abs(rel @ no) < a_["largeur_m"] / 2 + pc["reperes_rayon_m"]) and \
                    np.all((rel @ ax > -0.3) & (rel @ ax < a_["longueur_m"] + 0.3)):
                dz = [p_[2] - a_["dessous_m"] for p_ in pos]
                rj.update(accroche=a_["nom"], ecart_dessous_cm=[round(100 * x, 1) for x in dz])
                a_["repere"] = r.get("name")
                break
        rep_json.append(rj)
    # faces du scan non expliquées : volumes scannés, rangés sous l'objet qui les porte
    lab, groupe = affecter(Cf, Nf, env, lo, hi, blocs, plats, acc, pc)
    res = lab < 0
    if sieges_obj:   # sièges scannés remplacés par les sièges dupliqués
        res &= ~sg.retirer_scan(blocs, Cf, pc)
    noms_groupe = {}
    for b in blocs:
        noms_groupe[b["_id"]] = f"{b['nom']} - sièges et objets (scan)"
    for p in plats:
        noms_groupe[p["_id"]] = f"{p['nom']} - objets (scan)"
    for g in np.unique(groupe[res]):
        m = res & (groupe == g)
        if Af[m].sum() < pc["volumes_morceau_min_m2"]:
            continue
        Fr = F[m]
        used, inv = np.unique(Fr, return_inverse=True)
        objets.append(dict(nom=noms_groupe.get(int(g), "Volumes (scan)"), categorie="volumes",
                           V=V[used], F=inv.reshape(-1, 3), infos=dict(surface_m2=round(float(Af[m].sum()), 2))))
    # écarts au scan
    from .confiance import Voisins
    scan = (Voisins(P), P, N)
    cotes_res, echelle = controle_cotes(ctx["cotes"], P, N, scan[0], blocs, acc, z_sol, pc)
    for o in objets:
        if o["categorie"] not in ("volumes", "reperes", "plan", "sieges", "siege_modele"):
            Fe = o["F"][o["vu"]] if "vu" in o else o["F"]
            o["ecart"] = ecart(o["V"], Fe, scan, pc, o["categorie"], rng)
    aire_tot = float(Af.sum())
    resume = dict(
        version=1, unites="m", repere="salle : X en travers, Y en profondeur, Z vers le haut",
        enveloppe=dict(largeur_m=round(hi[0] - lo[0], 3), profondeur_m=round(hi[1] - lo[1], 3),
                       hauteur_m=round(hi[2] - lo[2], 3), lo=lo.round(4).tolist(), hi=hi.round(4).tolist(),
                       parois=[{k: v for k, v in r.items() if not k.startswith("_")} for r in env]),
        gradins=[dict(nom=b["nom"], **b["resume"],
                      rangs_detail=[dict(z_m=round(r["z"], 3), t=[round(x, 3) for x in r["t"]],
                                         s=[round(x, 3) for x in r["s"]], vu=r["vu"]) for r in b["rangs"]],
                      allees_detail=[dict(s=[round(x, 3) for x in a["s"]],
                                          giron_m=round(a["escalier"]["d"], 3) if a["escalier"] else None,
                                          contremarche_m=round(a["escalier"]["h"], 3) if a["escalier"] else None)
                                     for a in b["allees"]],
                      u=[round(x, 5) for x in b["u"]], v=[round(x, 5) for x in b["v"]],
                      ajustement_libre=b.get("libre"), cotes_imposees=b.get("cotes_imposees"),
                      plan=b.get("plan")) for b in blocs],
        plateformes=[{k: v for k, v in p.items() if not k.startswith("_")} for p in plats],
        accroches=[{k: v for k, v in r.items() if not k.startswith("_")} for r in acc],
        reperes=rep_json,
        plan=plan_res,
        cotes=cotes_res, echelle_ecart_pct=echelle, sieges=sieges_res,
        volumes_scan_pct=round(100 * float(Af[res].sum()) / max(aire_tot, 1e-9), 1),
        objets=[dict(nom=o["nom"], categorie=o["categorie"], faces=int(len(o["F"])), **(o.get("ecart") or {}))
                for o in objets],
        duree_s=round(time.time() - t_0, 1))
    et = [o.get("ecart", {}).get("etat") for o in objets
          if o["categorie"] not in ("volumes", "reperes", "plan", "sieges", "siege_modele")]
    resume["etats"] = {k: et.count(k) for k in ("conforme", "à vérifier", "écart")}
    _log(f"terminé en {resume['duree_s']:.0f} s : " + ", ".join(f"{v} {k}" for k, v in resume["etats"].items()))
    return objets, resume


# ---------------------------------------------------------------------------
# Plan coté (vcap ≥ 0.9.0) : parois, gradins et plateformes aimantés aux traits du plan
# ---------------------------------------------------------------------------

def _caler_plan(plan, P, N, z_sol, pc):
    """Segments du plan en repère salle, calage affiné (ou complet) sur le scan dense."""
    from . import plan as planm
    reg = plan.get("reglages") or {}
    S = np.asarray(plan["segments"], float).reshape(-1, 2, 2)
    Q = planm.structure_scan(P, N, z_sol, reg)
    res = dict(traits=int(len(S)), calage=plan.get("calage", "affiner"))
    if len(Q) < 200:
        res["etat"] = "scan sans surfaces verticales : plan non utilisé"
        return None, res
    if plan.get("calage") == "complet":
        p, st = planm.caler(dict(segments=S), Q, reg, echelle_libre=True, log=_log)
    elif plan.get("calage") == "verifier":
        # plan déjà calé (et l'échelle recalée) sur le nuage clairsemé : le scan dense tranche entre
        # les quarts de tour d'une salle presque symétrique, à échelle 1
        p, st = planm.caler(dict(segments=S), Q, reg, echelle_libre=True, log=_log)
        if abs(p[1] - 1) > 0.002:
            p, st = planm.affiner(S, Q, [p[0], 1.0, p[2], p[3]], reg, echelle_libre=False, log=_log)
    elif pc["plan_affiner"]:
        p, st = planm.affiner(S, Q, [0.0, 1.0, 0.0, 0.0], reg, echelle_libre=False, log=_log)
    else:
        p, st = np.array([0.0, 1.0, 0.0, 0.0]), {}
    res.update(st)
    res["correction"] = dict(rotation_deg=round(math.degrees(p[0]), 4), echelle=round(float(p[1]), 5),
                             translation_cm=[round(100 * p[2], 1), round(100 * p[3], 1)])
    res["similitude"] = [float(x) for x in p]
    if st.get("scan_sur_plan_10cm_pct", 100) < reg.get("accord_min_pct", 25):
        res["etat"] = (f"calage incertain ({st['scan_sur_plan_10cm_pct']:.0f} % du scan sur le plan) : "
                       "plan non utilisé")
        _log("plan :", res["etat"])
        return None, res
    res["etat"] = "calé"
    return planm.segments_salle(dict(segments=S), p), res


def _paralleles(S, d, tol_deg):
    D = S[:, 1] - S[:, 0]
    L = np.linalg.norm(D, axis=1)
    c = np.abs(D @ np.asarray(d, float)) / np.maximum(L, 1e-9)
    return S[c >= math.cos(math.radians(tol_deg))]


def _lignes(S, d, n, lo_al, hi_al, rec_min):
    """Traits parallèles à d : (position le long de n, recouvrement de [lo_al, hi_al], longueur)."""
    if not len(S):
        return np.zeros(0), np.zeros(0)
    a, b = S[:, 0] @ d, S[:, 1] @ d
    s0, s1 = np.minimum(a, b), np.maximum(a, b)
    rec = np.clip(np.minimum(s1, hi_al) - np.maximum(s0, lo_al), 0, None)
    ref = np.minimum(np.maximum(s1 - s0, 1e-9), max(hi_al - lo_al, 1e-9))
    ok = rec / ref >= rec_min
    pos = (S[:, 0] @ n + S[:, 1] @ n) / 2
    return pos[ok], rec[ok]


def _plus_proche(pos, x, rayon):
    if not len(pos):
        return None
    i = int(np.argmin(np.abs(pos - x)))
    return float(pos[i]) if abs(pos[i] - x) <= rayon else None


def plan_parois(lo, hi, env, S, pc):
    """Murs (X, Y) recalés sur le trait du plan le plus proche, si plan et scan s'accordent."""
    out = []
    for r in env:
        ax = r["axe"]
        if ax == 2:
            continue
        d = np.array([0.0, 1.0]) if ax == 0 else np.array([1.0, 0.0])
        n = np.array([1.0, 0.0]) if ax == 0 else np.array([0.0, 1.0])
        o = 1 - ax
        Sp = _paralleles(S, d, pc["plan_angle_deg"])
        pos, _ = _lignes(Sp, d, n, lo[o], hi[o], pc["plan_recouvrement_min"])
        cur = (lo, hi)[r["cote"]][ax]
        x = _plus_proche(pos, cur, pc["plan_parois_recherche_m"])
        info = dict(nom=r["nom"], scan_m=round(float(cur), 4))
        if x is None:
            info["etat"] = "absent du plan"
        else:
            info.update(plan_m=round(x, 4), ecart_cm=round(100 * (x - cur), 1))
            if abs(x - cur) <= pc["plan_parois_accord_m"] and pc["plan_fait_foi"]:
                (lo, hi)[r["cote"]][ax] = x
                r["position_m"] = round(x, 4)
                r["source"] = "plan"
                info["etat"] = "calé sur le plan"
            else:
                info["etat"] = "désaccord plan / scan" if abs(x - cur) > pc["plan_parois_accord_m"] else "comparé"
        out.append(info)
    return out


def plan_gradin(b, S, pc):
    """Nez des rangs, fond du dernier rang, joues et allées d'un bloc calés sur les traits du plan."""
    u, v = np.array(b["u"]), np.array(b["v"])
    e = b["escalier"]
    rangs = b["rangs"]
    t_a, t_b = rangs[0]["t"][0], rangs[-1]["t"][1]
    s_lo = float(min(r["s"][0] for r in rangs))
    s_hi = float(max(r["s"][1] for r in rangs))
    aim = pc["plan_aimant_m"]
    tol = pc["plan_angle_deg"]
    info = dict(nom=b.get("nom"))
    # traits en travers (nez de marche) dans l'emprise
    tl, _ = _lignes(_paralleles(S, v, tol), v, u, s_lo, s_hi, pc["plan_recouvrement_min"])
    tl = tl[(tl > t_a - aim - 0.05) & (tl < t_b + aim + 0.05)]
    ks, tp = [], []
    for r in rangs:
        x = _plus_proche(tl, e["t0"] + r["k"] * e["d"], min(aim, 0.35 * e["d"]))
        if x is not None:
            ks.append(r["k"])
            tp.append(x)
    ks, tp = np.array(ks, float), np.array(tp)
    t0, d = e["t0"], e["d"]
    # garde-fou : quelques nez isolés qui ne concordent pas (plan mal calé, autre trait) ne
    # déplacent pas le gradin ; il faut la moitié des rangs, ou le nez du 1er rang
    if len(ks) and not (len(ks) >= math.ceil(len(rangs) / 2) or rangs[0]["k"] in ks):
        info["nez_non_concordants"] = int(len(ks))
        ks, tp = np.zeros(0), np.zeros(0)
    if len(ks) >= 2 and np.std(tp - ks * d - np.median(tp - ks * d)) > pc["plan_giron_ecart_max_m"]:
        info["nez_non_concordants"] = int(len(ks))
        ks, tp = np.zeros(0), np.zeros(0)
    giron_fixe = bool((b.get("cotes_imposees") or {}).get("giron"))
    if len(ks) >= 2 and len(np.unique(ks)) >= 2 and not giron_fixe:
        A = np.c_[np.ones_like(ks), ks]
        t0n, dn = np.linalg.lstsq(A, tp, rcond=None)[0]
        if abs(dn - d) > pc["plan_giron_ecart_max_m"]:
            t0n, dn = float(np.median(tp - ks * d)), d
    elif len(ks) >= 1:
        t0n, dn = float(np.median(tp - ks * d)), d
    else:
        t0n, dn = t0, d
    if len(ks) and pc["plan_fait_foi"]:
        dt0 = t0n - t0
        for r in rangs:
            fin_ext = r["t"][1] - (t0 + (r["k"] + 1) * d)   # prolongement du dernier rang
            r["t"] = [t0n + r["k"] * dn, t0n + (r["k"] + 1) * dn + (fin_ext if r is rangs[-1] else 0.0)]
        e["t0"], e["d"] = float(t0n), float(dn)
        for a in b["allees"]:
            if a.get("escalier"):
                a["escalier"]["t0"] += dt0
        info.update(nez_cales=int(len(ks)), decalage_nez_cm=round(100 * (t0n - t0), 1),
                    giron_plan_m=round(float(dn), 4), giron_scan_m=round(float(d), 4))
        # fond du dernier rang
        x = _plus_proche(tl, rangs[-1]["t"][1], aim)
        if x is not None and x > rangs[-1]["t"][0] + 0.2:
            rangs[-1]["t"][1] = x
            info["fond_cale"] = True
    # joues (traits dans le sens de la montée) et allées
    t_a, t_b = rangs[0]["t"][0], rangs[-1]["t"][1]
    sl, _ = _lignes(_paralleles(S, u, tol), u, v, t_a, t_b, pc["plan_recouvrement_min"])
    joues = 0
    if pc["plan_fait_foi"]:
        for q, bord in ((0, s_lo), (1, s_hi)):
            x = _plus_proche(sl, bord, aim)
            if x is None:
                continue
            for r in rangs:
                if abs(r["s"][q] - bord) < 1e-6:
                    r["s"][q] = x
            joues += 1
        for a in b["allees"]:
            for q in (0, 1):
                x = _plus_proche(sl, a["s"][q], min(aim, 0.3))
                if x is not None:
                    a["s"][q] = x
                    info["allees_calees"] = info.get("allees_calees", 0) + 1
    info["joues_calees"] = joues
    b["emprise"] = dict(t=[rangs[0]["t"][0], rangs[-1]["t"][1]],
                        s=[float(min(r["s"][0] for r in rangs)), float(max(r["s"][1] for r in rangs))])
    info["cale"] = bool(len(ks) or joues)
    b["plan"] = info
    return info


def plan_polygone(poly, S, pc):
    """Chaque côté du polygone posé sur le trait parallèle du plan le plus proche (≤ aimant)."""
    poly = np.asarray(poly, float)
    n = len(poly)
    lignes, cales = [], 0
    for q in range(n):
        A, B = poly[q], poly[(q + 1) % n]
        L = float(np.linalg.norm(B - A))
        a = (B - A) / max(L, 1e-9)
        no = np.array([a[1], -a[0]])
        Sp = _paralleles(S, a, pc["plan_angle_deg"])
        pos, _ = _lignes(Sp, a, no, float(A @ a), float(B @ a), pc["plan_recouvrement_min"])
        x = _plus_proche(pos, float(A @ no), pc["plan_aimant_m"])
        dec = 0.0 if x is None else x - float(A @ no)
        cales += x is not None
        lignes.append((A + dec * no, a))
    if not cales:
        return poly, 0
    out = []
    for q in range(n):
        (p1, a1), (p2, a2) = lignes[q - 1], lignes[q]
        M = np.array([a1, -a2]).T
        if abs(np.linalg.det(M)) < 1e-6:
            out.append(p2)
            continue
        k = np.linalg.solve(M, p2 - p1)
        out.append(p1 + k[0] * a1)
    out = np.array(out)
    if np.max(np.linalg.norm(out - poly, axis=1)) > 2.5 * pc["plan_aimant_m"]:
        return poly, 0
    return out, cales


def traits_plan(S, z, largeur):
    """Traits du plan en rubans plats au sol (repère pour Depence et Blender)."""
    if not len(S):
        return np.zeros((0, 3)), np.zeros((0, 3), int)
    d = S[:, 1] - S[:, 0]
    n = np.c_[-d[:, 1], d[:, 0]] / np.maximum(np.linalg.norm(d, axis=1), 1e-9)[:, None] * largeur / 2
    P = np.stack([S[:, 0] - n, S[:, 1] - n, S[:, 1] + n, S[:, 0] + n], 1)
    V = np.c_[P.reshape(-1, 2), np.full(len(P) * 4, z)]
    i = np.arange(len(S))[:, None] * 4
    F = np.concatenate([i + [0, 1, 2], i + [0, 2, 3]])
    return V, F


def _nom_obj(s):
    return "".join(ch if ch.isalnum() else "_" for ch in s).strip("_")


def exporter(objets, resume, out_dir, formats=("obj", "glb")):
    os.makedirs(out_dir, exist_ok=True)
    files = {}
    modeles = {o["nom"]: o for o in objets if o["categorie"] == "siege_modele"}
    for o in objets:
        if o.get("instances") and o["instances"]["modele"] in modeles:
            o["instances"]["_V"] = modeles[o["instances"]["modele"]]["V"]
    scene = [o for o in objets if o["categorie"] != "siege_modele"]
    if "obj" in formats:
        with open(os.path.join(out_dir, "modele_propre.mtl"), "w", encoding="utf-8") as f:
            for cat, (r, g, b) in COULEURS.items():
                f.write(f"newmtl {cat}\nKd {r / 255:.3f} {g / 255:.3f} {b / 255:.3f}\nKa 0 0 0\n\n")
        with open(os.path.join(out_dir, "modele_propre.obj"), "w", encoding="utf-8") as f:
            f.write("# vcap : modèle propre du lieu (Depence / Blender), mètres, Z vers le haut\n"
                    "mtllib modele_propre.mtl\n")
            base = 1
            for o in scene:
                f.write(f"o {_nom_obj(o['nom'])}\nusemtl {o['categorie']}\n")
                f.write("".join("v %.4f %.4f %.4f\n" % tuple(p) for p in o["V"]))
                f.write("".join("f %d %d %d\n" % tuple(t + base) for t in o["F"]))
                base += len(o["V"])
        files["obj"] = "modele_propre.obj"
        # siège(s) modèle(s) dans leur repère (à dupliquer dans Blender ou Depence avec sieges.json)
        for q, o in enumerate(modeles.values()):
            nom = f"siege_modele_{q + 1}.obj"
            with open(os.path.join(out_dir, nom), "w", encoding="utf-8") as f:
                f.write("# vcap : siège modèle, mètres, Z haut ; origine au nez du rang, milieu de la place,\n"
                        "# X le long du rang, Y vers le dossier\nmtllib modele_propre.mtl\n"
                        f"o {_nom_obj(o['nom'])}\nusemtl sieges\n")
                f.write("".join("v %.4f %.4f %.4f\n" % tuple(p) for p in o["V"]))
                f.write("".join("f %d %d %d\n" % tuple(t + 1) for t in o["F"]))
            o["fichier"] = nom
            files[f"siege_modele_{q + 1}"] = nom
    if modeles:
        from .siege import instances_json
        with open(os.path.join(out_dir, "sieges.json"), "w", encoding="utf-8") as f:
            json.dump(instances_json(objets), f, indent=1, ensure_ascii=False)
        files["sieges"] = "sieges.json"
    if "glb" in formats:
        try:
            import trimesh
            sc = trimesh.Scene()
            C = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], float)  # salle -> glTF (Y haut)
            Ci = np.linalg.inv(C)

            def maillage(V_, F_, cat):
                g = V_[:, [0, 2, 1]] * np.array([1, 1, -1])  # glTF : Y haut
                col = np.array(list(COULEURS[cat]) + [255], np.uint8)
                # un matériau de couleur unie par objet (et pas des couleurs par face, dont la
                # conversion demande scipy, absent des exécutables)
                mat = trimesh.visual.material.PBRMaterial(name=cat, baseColorFactor=col,
                                                          metallicFactor=0.0, roughnessFactor=1.0)
                return trimesh.Trimesh(g, F_, process=False, visual=trimesh.visual.TextureVisuals(material=mat))

            geo_sieges = {}
            for o in scene:
                if not len(o["F"]):
                    continue
                if o.get("instances") and o["instances"]["modele"] in modeles:
                    # un seul maillage fin par siège modèle, un nœud par place
                    nm = o["instances"]["modele"]
                    if nm not in geo_sieges:
                        mo = modeles[nm]
                        sc.geometry[nm] = maillage(mo["V"], mo["F"], "sieges")   # sans nœud propre
                        geo_sieges[nm] = True
                    parent = sc.graph.base_frame
                    grp = o["nom"]
                    sc.graph.update(frame_from=parent, frame_to=grp, matrix=np.eye(4))
                    for q, M in enumerate(o["instances"]["T"]):
                        sc.graph.update(frame_from=grp, frame_to=f"{grp} #{q + 1}", matrix=C @ M @ Ci,
                                        geometry=nm)
                    continue
                sc.add_geometry(maillage(o["V"], o["F"], o["categorie"]), node_name=o["nom"], geom_name=o["nom"])
            sc.export(os.path.join(out_dir, "modele_propre.glb"))
            files["glb"] = "modele_propre.glb"
        except Exception as e:
            _log("glb non écrit :", e)
    with open(os.path.join(out_dir, "modele_propre.json"), "w", encoding="utf-8") as f:
        json.dump(resume, f, indent=1, ensure_ascii=False)
    files["json"] = "modele_propre.json"
    img = vue_dessus(objets, resume)
    cv2.imwrite(os.path.join(out_dir, "modele_propre_dessus.png"), img)
    files["dessus"] = "modele_propre_dessus.png"
    return files


def vue_dessus(objets, resume, px_m=0.05):
    """Vue de dessus : couleur par catégorie, ombrée par la hauteur ; contour rouge si écart."""
    lo, hi = np.array(resume["enveloppe"]["lo"]), np.array(resume["enveloppe"]["hi"])
    s = 1 / px_m
    w, h = int((hi[0] - lo[0]) * s) + 1, int((hi[1] - lo[1]) * s) + 1
    k = max(1, int(math.ceil(900 / max(w, h))))
    s *= k
    w, h = int((hi[0] - lo[0]) * s) + 1, int((hi[1] - lo[1]) * s) + 1
    img = np.full((h, w, 3), 235, np.uint8)
    zbuf = np.full((h, w), -np.inf)
    ordre = {"plan": -1, "volumes": 0, "plateformes": 1, "gradins": 2, "allees": 3, "accroches": 4, "reperes": 5}
    for o in sorted(objets, key=lambda o: ordre.get(o["categorie"], 0)):
        if o["categorie"] in ("enveloppe", "siege_modele") or not len(o["F"]):
            continue
        col = np.array(COULEURS[o["categorie"]][::-1], float)
        if o.get("instances"):   # sièges dupliqués : l'emprise de chaque place
            Vm = o["instances"]["_V"]
            x0_, y0_ = Vm[:, 0].min(), Vm[:, 1].min()
            x1_, y1_, z1_ = Vm[:, 0].max(), Vm[:, 1].max(), Vm[:, 2].max()
            box = np.array([[x0_, y0_, 0, 1], [x1_, y0_, 0, 1], [x1_, y1_, 0, 1], [x0_, y1_, 0, 1]])
            for M in o["instances"]["T"]:
                q = (box @ M.T)[:, :2]
                pts = np.c_[(q[:, 0] - lo[0]) * s, (hi[1] - q[:, 1]) * s].astype(np.int32)
                z = M[2, 3] + z1_
                shade = 0.55 + 0.45 * min(1.0, max(0.0, (z - lo[2]) / max(hi[2] - lo[2], 1e-6) * 2.5))
                xa, ya = np.clip(pts.min(0), 0, [w - 1, h - 1])
                xb, yb = np.clip(pts.max(0) + 1, 1, [w, h])
                if xb <= xa or yb <= ya:
                    continue
                m = np.zeros((yb - ya, xb - xa), np.uint8)
                cv2.fillConvexPoly(m, pts - [xa, ya], 1)
                zb = zbuf[ya:yb, xa:xb]
                sel = (m > 0) & (z >= zb)
                img[ya:yb, xa:xb][sel] = (col * shade).astype(np.uint8)
                zb[sel] = z
            continue
        T = o["V"][o["F"]]
        n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
        upf = n[:, 2] > 1e-9
        for tri in T[upf]:
            z = tri[:, 2].mean()
            pts = np.c_[(tri[:, 0] - lo[0]) * s, (hi[1] - tri[:, 1]) * s]
            x0, y0 = np.clip(np.floor(pts.min(0)).astype(int), 0, [w - 1, h - 1])
            x1, y1 = np.clip(np.ceil(pts.max(0)).astype(int) + 1, 1, [w, h])
            if x1 <= x0 or y1 <= y0:
                continue
            shade = 0.55 + 0.45 * min(1.0, max(0.0, (z - lo[2]) / max(hi[2] - lo[2], 1e-6) * 2.5))
            m = np.zeros((y1 - y0, x1 - x0), np.uint8)
            cv2.fillConvexPoly(m, (pts - [x0, y0]).astype(np.int32), 1)
            zb = zbuf[y0:y1, x0:x1]
            sel = (m > 0) & (z >= zb)
            img[y0:y1, x0:x1][sel] = (col * shade).astype(np.uint8)
            zb[sel] = z
        if o.get("ecart", {}).get("etat") == "écart":
            for tri in T[upf]:
                pts = np.c_[(tri[:, 0] - lo[0]) * s, (hi[1] - tri[:, 1]) * s].astype(np.int32)
                cv2.polylines(img, [pts], True, (40, 40, 210), 1)
    cv2.rectangle(img, (0, 0), (w - 1, h - 1), (60, 60, 60), 2)
    return img


def repere_maillage(pos, taille):
    """Cube (point d'accroche) ou barre (poutre visée par ses deux bouts)."""
    h = taille / 2
    if len(pos) == 1:
        lo, hi = pos[0] - h, pos[0] + h
        C, F = boite_locale((1, 0), (0, 1), (lo[0], hi[0]), (lo[1], hi[1]), (lo[2], hi[2]))
        return C, np.r_[F, [[0, 2, 1], [0, 3, 2]]]
    A, B = pos[0], pos[-1]
    d = B[:2] - A[:2]
    L = float(np.linalg.norm(d))
    a = d / max(L, 1e-9)
    no = np.array([-a[1], a[0]])
    C, F = boite_locale(a, no, (0, L), (-h, h), (0, 2 * h))
    # la barre suit la pente entre les deux visées
    tt = C[:, :2] @ a
    C[:, 2] += A[2] - h + (B[2] - A[2]) * np.clip(tt / max(L, 1e-9), 0, 1)
    C[:, :2] += A[:2]
    return C, np.r_[F, [[0, 2, 1], [0, 3, 2]]]


def resume_court(res):
    """Ce que le manifeste et le rapport gardent (le détail est dans modele_propre.json)."""
    return dict(
        etats=res["etats"], volumes_scan_pct=res["volumes_scan_pct"], duree_s=res["duree_s"],
        enveloppe={k: res["enveloppe"][k] for k in ("largeur_m", "profondeur_m", "hauteur_m")},
        parois=[{k: p[k] for k in ("nom", "plan", "appui_pct", "position_m")} for p in res["enveloppe"]["parois"]],
        gradins=[{k: v for k, v in g.items() if k not in ("rangs_detail", "allees_detail", "u", "v")}
                 for g in res["gradins"]],
        plateformes=[{k: p[k] for k in ("nom", "haut_m", "bas_m", "surface_m2", "forme", "dessous")}
                     for p in res["plateformes"]],
        accroches=[{k: a.get(k) for k in ("nom", "genre", "dessous_m", "longueur_m", "largeur_m", "repere")}
                   for a in res["accroches"]],
        reperes=res.get("reperes", []),
        plan=res.get("plan"),
        cotes=res.get("cotes", []), echelle_ecart_pct=res.get("echelle_ecart_pct"),
        sieges=None if not res.get("sieges") else dict(
            total=res["sieges"].get("total", 0), modeles=res["sieges"].get("modeles", []),
            blocs=[{k: v for k, v in b.items() if k != "rangs"} for b in res["sieges"].get("blocs", [])],
            remarques=res["sieges"].get("remarques", [])),
        objets=[{k: o.get(k) for k in ("nom", "categorie", "etat", "appui_pct", "ecart_90_cm", "decalage_cm",
                                       "tolerance_cm")} for o in res["objets"]
                if o["categorie"] not in ("volumes", "reperes", "plan", "sieges", "siege_modele")])


def avertissements(res):
    out = []
    ec = [o["nom"] for o in res["objets"] if o.get("etat") == "écart"]
    av = [o["nom"] for o in res["objets"] if o.get("etat") == "à vérifier"]
    if ec:
        out.append(f"Modèle propre : {len(ec)} objet(s) hors tolérance ({', '.join(ec[:5])}) : "
                   "à contrôler au télémètre ou à reprendre.")
    if av:
        out.append(f"Modèle propre : {len(av)} objet(s) peu vus par le scan ({', '.join(av[:5])}) : "
                   "forme déduite, à confirmer.")
    ce = [c_ for c_ in res.get("cotes", []) if c_.get("etat") not in ("conforme", None)]
    for c_ in ce:
        out.append(f"Cote {c_['nom']} ({c_['genre']}) : " + (
            f"mesurée {c_['mesure_m']:.3f} m, modèle {c_['modele_m']:.3f} m ({c_['ecart_cm']:+.1f} cm, "
            f"tolérance ±{c_['tolerance_cm']} cm)" if "modele_m" in c_ else c_["etat"]))
    if res.get("echelle_ecart_pct") is not None and abs(res["echelle_ecart_pct"]) > 0.15:
        out.append(f"Échelle : les distances du modèle diffèrent de {res['echelle_ecart_pct']:+.2f} % des cotes "
                   "du télémètre : contrôler l'échelle (mires, cote de la salle) avant d'utiliser le modèle.")
    if any(p.get("remarque") for p in res["enveloppe"]["parois"]):
        out.append("Modèle propre (lieu complexe) : parois multiples ou courbes gardées en maillage scanné ; "
                   "seules les faces confirmées partout par le scan deviennent des plans.")
    pl = res.get("plan")
    if pl:
        if pl.get("etat") != "calé":
            out.append(f"Plan coté : {pl.get('etat')}.")
        for x in pl.get("parois", []):
            if x["etat"] == "désaccord plan / scan":
                out.append(f"Plan coté : {x['nom']} à {x['ecart_cm']:+.0f} cm du scan (plan ancien, travaux, "
                           "ou trait mal choisi) : mur gardé à la position du scan, à vérifier au télémètre.")
    sg = res.get("sieges") or {}
    for r in sg.get("remarques", []):
        out.append(f"Sièges : {r}.")
    vides = sum(b.get("places_vides", 0) for b in sg.get("blocs", []))
    if vides:
        out.append(f"Sièges : {vides} place(s) vue(s) sans siège laissée(s) vide(s) (place PMR, siège retiré ?) : "
                   "à vérifier dans sieges.json.")
    murs = [p["nom"] for p in res["enveloppe"]["parois"] if not p["plan"] and not p.get("remarque")]
    if murs:
        out.append("Modèle propre : " + ", ".join(murs) + " non plan(s) d'après le scan : gardé(s) en maillage scanné.")
    return out


def traiter(V, F, dims, pc, out_dir, cls=None, reperes=None, cotes=None, plan=None, sieges=None):
    objets, res = construire(V, F, dims, pc, cls=cls, reperes=reperes, cotes=cotes, plan=plan, sieges=sieges)
    files = exporter(objets, res, out_dir, pc.get("formats", ("obj", "glb")))
    return files, res


def lire_obj(path):
    """Sommets et faces d'un OBJ (sans UV ni matériaux), sans les grilles ajoutées au scan."""
    V, F = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for ligne in f:
            if ligne.startswith("# vcap : grilles"):
                break
            if ligne.startswith("v "):
                V.append(ligne[2:].split()[:3])
            elif ligne.startswith("f "):
                ids = [int(x.split("/")[0]) for x in ligne[2:].split()]
                for q in range(1, len(ids) - 1):
                    F.append((ids[0], ids[q], ids[q + 1]))
    V = np.array(V, float)
    F = np.array(F, np.int64)
    F = np.where(F < 0, F + len(V), F - 1)
    return V, F


def depuis_paquet(paquet, sortie, cfg, dans_paquet=False):
    """Refait le modèle propre d'un paquet .vcap existant (ex. avec des cotes prises au
    télémètre dans un vcap.toml), sans refaire tout le traitement."""
    import shutil
    import tempfile
    import zipfile
    with zipfile.ZipFile(paquet) as z:
        m = json.loads(z.read("manifest.json"))
        d = (m.get("venue") or {}).get("detailed") or {}
        det = d.get("obj") or d.get("glb")  # contrôle rapide : glb seulement
        if not det:
            raise SystemExit("ce paquet n'a pas de modèle détaillé (venue/lieu_detaille) : rien à ajuster")
        plan = None
        pcp = cfg.get("plan", {})
        if not pcp.get("fichier") and (m.get("plan") or {}).get("lignes") in z.namelist():
            pl = json.loads(z.read(m["plan"]["lignes"]))
            plan = dict(segments=pl["segments"], reglages=pcp, calage="affiner")
            _log(f"plan coté du paquet : {len(pl['segments'])} traits")
        tmp = tempfile.mkdtemp(prefix="vcap_propre_")
        try:
            z.extract(det, tmp)
            if det.endswith(".obj"):
                V, F = lire_obj(os.path.join(tmp, det))
            else:
                import trimesh
                g = trimesh.load(os.path.join(tmp, det), force="mesh", process=False)
                G = np.asarray(g.vertices, float)
                V = np.c_[G[:, 0], -G[:, 2], G[:, 1]]  # glTF (Y haut) -> salle (Z haut)
                F = np.asarray(g.faces, np.int64)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    dims = {k: m["room"][k] for k in ("width", "height", "depth")}
    dims["lieu"] = m["room"].get("lieu", "salle")
    _log(f"{paquet} : {len(F)} faces, salle {dims['width']:.2f} x {dims['depth']:.2f} x {dims['height']:.2f} m")
    pc = cfg["modele_propre"]
    if pcp.get("fichier"):   # plan donné maintenant : lu et calé sur le maillage (rotation, échelle, position)
        from . import plan as planm
        lu = planm.lire(pcp, os.path.dirname(os.path.abspath(paquet)), os.path.join(sortie, "_plan"))
        _log(f"plan coté {lu['fichier']} ({lu['type']}) : {len(lu['segments'])} traits, calage complet")
        plan = dict(segments=lu["segments"], reglages=pcp, calage="complet")
    sg = m.get("sieges_modeles") or []
    files, res = traiter(V, F, dims, pc, sortie, reperes=m.get("rigging"), cotes=m.get("cotes"), plan=plan,
                         sieges=dict(graines=[g["position"] for g in sg if g.get("position")]) if sg else None)
    pr = res.get("plan") or {}
    if pr.get("correction") and pr.get("calage") == "complet" and abs(pr["correction"]["echelle"] - 1) > 0.002:
        _log(f"plan : le scan diffère de {100 * (pr['correction']['echelle'] - 1):+.2f} % du plan. Le modèle propre "
             "garde l'échelle du scan ; pour recaler toute la capture sur le plan, relancer le traitement avec le plan.")
    for w in avertissements(res):
        _log(w)
    if dans_paquet:
        m.setdefault("venue", {})["propre"] = {k: f"venue/modele_propre/{v}" for k, v in files.items()}
        m.setdefault("quality", {})["modele_propre"] = resume_court(res)
        tmpz = paquet + ".tmp"
        with zipfile.ZipFile(paquet) as zi, zipfile.ZipFile(tmpz, "w", zipfile.ZIP_STORED) as zo:
            for it in zi.infolist():
                if it.filename == "manifest.json" or it.filename.startswith("venue/modele_propre/"):
                    continue
                zo.writestr(it, zi.read(it.filename))
            zo.writestr("manifest.json", json.dumps(m, indent=1, ensure_ascii=False))
            for v in files.values():
                zo.write(os.path.join(sortie, v), f"venue/modele_propre/{v}")
        os.replace(tmpz, paquet)
        _log(f"paquet mis à jour : {paquet}")
    return files, res
