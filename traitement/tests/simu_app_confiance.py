"""Ce que l'app iPhone 0.6.0 aurait affiché, comparé à ce que le traitement a réellement obtenu.

Usage : python simu_app_confiance.py <dossier_synthese> <maillage_reconstruit.obj | paquet.ledcap>

Reproduit les règles de la couverture 3D de l'app (VenueCoverage.swift : cubes de 25 cm,
bonnes vues ≤ 8 mm/px, 2 vues écartées de 10°, précision attendue ≤ 2 cm, détail de l'image
par blocs) sur la salle de synthèse, à partir des vraies poses et des vraies photos. Puis,
pour chaque état annoncé (vert, orange, bleu, rouge), mesure la part de la vraie surface de
ces cubes que le modèle reconstruit à moins de 2 cm.

Un bon indicateur : les cubes verts sont presque tous reconstruits, les autres beaucoup moins.
Dépendances de test : trimesh, scipy.
"""
import json
import os
import sys
import tempfile
import zipfile

import cv2
import numpy as np
import trimesh
from scipy.spatial import cKDTree

VOX = 0.25
GSD_MAX_MM = 8.0
DIST_MAX = 15.0
VIEWS_MIN = 2
PARALLAX_MIN = 10.0
TARGET_MM = 20.0
SIGMA_PX = 0.5
STEREO_W = 1600
DETAIL_MIN = 2.0
LUMA_MIN = 25
MARGIN = 0.04
# angle maximal entre la visée et la normale des sols, plafonds et murs (couverture.lieu_angle_max_deg) ;
# SIMU_ANGLE=0 : sans ce critère (règle de l'app 0.5)
ANGLE_MAX = float(os.environ.get("SIMU_ANGLE", "60"))


def detail_grid(gray, cols=32, rows=24, avg=12):
    """Même calcul que DetailGrid.measure (FrameQuality.swift)."""
    h, w = gray.shape
    a = max(2, avg * w // 1920)
    sw, sh = w // a, h // a
    small = gray[:sh * a, :sw * a].reshape(sh, a, sw, a).mean((1, 3))
    lap = np.zeros_like(small)
    lap[1:-1, 1:-1] = np.abs(4 * small[1:-1, 1:-1] - small[1:-1, :-2] - small[1:-1, 2:]
                             - small[:-2, 1:-1] - small[2:, 1:-1])
    by = np.minimum(rows - 1, np.arange(sh) * rows // sh)
    bx = np.minimum(cols - 1, np.arange(sw) * cols // sw)
    c = np.zeros((rows, cols))
    lu = np.zeros((rows, cols))
    n = np.zeros((rows, cols))
    np.add.at(c, (by[:, None], bx[None, :]), lap)
    np.add.at(lu, (by[:, None], bx[None, :]), small)
    np.add.at(n, (by[:, None], bx[None, :]), 1)
    return c / n, lu / n


def mesh_of(path):
    if path.endswith(".ledcap"):
        d = tempfile.mkdtemp()
        with zipfile.ZipFile(path) as z:
            z.extractall(d)
        man = json.load(open(os.path.join(d, "manifest.json")))
        path = os.path.join(d, man["venue"]["detailed"]["obj"])
    return trimesh.load(path, force="mesh", process=False)


def main(gt_dir, rec_path):
    meta = json.load(open(os.path.join(gt_dir, "gt.json")))
    w, h = meta["res"]
    f = meta["lens"] / meta["sensor"] * w
    gt = trimesh.load(os.path.join(gt_dir, "gt_mesh.obj"), force="mesh", process=False)
    G, _ = trimesh.sample.sample_surface(gt, 600_000, seed=0)
    G = np.asarray(G)
    key = np.floor(G / VOX).astype(np.int64)
    uk, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    nv = len(uk)
    cen = np.stack([np.bincount(inv, G[:, i], nv) for i in range(3)], 1) / np.bincount(inv, None, nv)[:, None]
    W, H, D = meta["W"], meta["H"], meta["D"]
    e = VOX / 2
    part = np.full(nv, "volumes", object)
    nrm = np.zeros((nv, 3))
    m = np.abs(cen[:, 0]) > W / 2 - e
    part[m] = "murs"
    nrm[m] = np.c_[-np.sign(cen[m, 0]), np.zeros(m.sum()), np.zeros(m.sum())]
    m = cen[:, 1] < e
    part[m] = "murs"
    nrm[m] = [0, 1, 0]
    m = cen[:, 1] > D - e
    part[m] = "murs"
    nrm[m] = [0, -1, 0]
    m = cen[:, 2] < e
    part[m] = "sol"
    nrm[m] = [0, 0, 1]
    m = cen[:, 2] > H - e
    part[m] = "plafond"
    nrm[m] = [0, 0, -1]
    cos_min = np.cos(np.radians(ANGLE_MAX)) if ANGLE_MAX > 0 else -2
    dirs = [[] for _ in range(nv)]
    dists = [[] for _ in range(nv)]
    views = np.zeros(nv, int)
    detail = np.full(nv, -1.0)
    sigma = np.full(nv, np.inf)
    f_eff = f * STEREO_W / w
    gvis = np.zeros(len(G), bool)  # vraie surface vue par au moins une photo
    for s in meta["shots"]:
        M = np.array(s["matrix_world"])
        R = (M[:3, :3] @ np.diag([1, -1, -1])).T
        C = M[:3, 3]
        X = (cen - C) @ R.T
        z = X[:, 2]
        zs = np.maximum(z, 1e-6)
        u, v = f * X[:, 0] / zs + w / 2, f * X[:, 1] / zs + h / 2
        mx, my = MARGIN * w, MARGIN * h
        ins = (z > 0.1) & (u >= mx) & (v >= my) & (u < w - mx) & (v < h - my)
        # visibilité : z-buffer des échantillons de la vraie surface
        XG = (G - C) @ R.T
        zg = XG[:, 2]
        k = 8
        ok = zg > 0.05
        ug = (f * XG[ok, 0] / zg[ok] + w / 2) // k
        vg = (f * XG[ok, 1] / zg[ok] + h / 2) // k
        zw, zh = w // k + 1, h // k + 1
        good = (ug >= 0) & (vg >= 0) & (ug < zw) & (vg < zh)
        zb = np.full(zw * zh, np.inf, np.float32)
        np.minimum.at(zb, (vg[good] * zw + ug[good]).astype(np.int64), zg[ok][good].astype(np.float32))
        zb = cv2.erode(zb.reshape(zh, zw), np.ones((3, 3), np.uint8)).reshape(-1)
        okg = np.flatnonzero(ok)[good]
        pg = (vg[good] * zw + ug[good]).astype(np.int64)
        gvis[okg[zg[okg] <= zb[pg] * 1.02 + 0.01]] = True
        ii = np.flatnonzero(ins)
        pix = (v[ii] // k).astype(np.int64) * zw + (u[ii] // k).astype(np.int64)
        ii = ii[z[ii] <= zb[pix] + 1.5 * VOX + 0.03 * z[ii]]
        dist = np.linalg.norm(cen[ii] - C, axis=1)
        sel = dist <= DIST_MAX
        ii, dist = ii[sel], dist[sel]
        views[ii] += 1
        gsd = dist / f * 1000
        img = cv2.imread(os.path.join(gt_dir, "images", s["file"]), cv2.IMREAD_GRAYSCALE)
        cg, lg = detail_grid(img.astype(np.float64)) if img is not None else (None, None)
        for j, i in enumerate(ii):
            if gsd[j] > GSD_MAX_MM:
                continue
            d = (C - cen[i]) / dist[j]
            if part[i] != "volumes" and d @ nrm[i] < cos_min:
                continue  # trop rasant : la stéréo ne mesure pas un sol vu de biais
            for e, de in zip(dirs[i], dists[i]):
                c = float(np.clip(e @ d, -1, 1))
                a = np.degrees(np.arccos(c))
                if a > 1:
                    sigma[i] = min(sigma[i], max(dist[j], de) * SIGMA_PX / f_eff / np.sqrt(1 - c * c) * 1000)
            if len(dirs[i]) < 4:
                dirs[i].append(d)
                dists[i].append(dist[j])
            if cg is not None:
                bi, bj = int(u[i] / w * 32), int(v[i] / h * 24)
                if 0 <= bi < 32 and 0 <= bj < 24:
                    detail[i] = max(detail[i], 0 if lg[bj, bi] < LUMA_MIN else cg[bj, bi])
    par = np.zeros(nv)
    for i in range(nv):
        for a in range(len(dirs[i])):
            for b in range(a):
                par[i] = max(par[i], np.degrees(np.arccos(np.clip(dirs[i][a] @ dirs[i][b], -1, 1))))
    state = np.full(nv, "sombre", object)
    seen = views > 0
    geo = np.array([len(x) >= VIEWS_MIN for x in dirs]) & (par >= PARALLAX_MIN)
    state[seen] = "faible"
    state[seen & geo & (sigma <= TARGET_MM)] = "ok"
    state[seen & (detail >= 0) & (detail < DETAIL_MIN)] = "lisse"
    # réalité : part de la vraie surface du cube reconstruite à moins de 2 cm
    rec = mesh_of(rec_path)
    S = np.asarray(trimesh.sample.sample_surface(rec, 3_000_000, seed=2)[0])
    dg, _ = cKDTree(S).query(G)
    # seule la surface vue compte (le sol sous les gradins ne peut pas être reconstruit)
    wv = np.bincount(inv, gvis.astype(float), nv)
    got = np.bincount(inv, ((dg < 0.02) & gvis).astype(float), nv) / np.maximum(wv, 1)
    out = dict(cubes=int(nv))
    for st in ["ok", "faible", "lisse", "sombre"]:
        m = state == st
        if m.any():
            out[st] = dict(cubes=int(m.sum()), surface_reconstruite_2cm_pct=round(float((got[m] * wv[m]).sum() / wv[m].sum() * 100), 1),
                           precision_attendue_mediane_mm=None if not np.isfinite(sigma[m]).any()
                           else round(float(np.median(sigma[m][np.isfinite(sigma[m])])), 1))
    # par partie de la salle (centre du cube)
    out["vert_par_partie"] = {}
    for p in ["sol", "murs", "plafond", "volumes"]:
        m = (state == "ok") & (part == p)
        if m.any():
            out["vert_par_partie"][p] = dict(cubes=int(m.sum()), surface_reconstruite_2cm_pct=round(
                float((got[m] * wv[m]).sum() / wv[m].sum() * 100), 1))
    if os.environ.get("SIMU_NPZ"):
        np.savez(os.environ["SIMU_NPZ"], cen=cen, state=state.astype(str), part=part.astype(str), got=got, wv=wv,
                 views=views, sigma=sigma, par=par, ndirs=np.array([len(x) for x in dirs]))
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return out


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
