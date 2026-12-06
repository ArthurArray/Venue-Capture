"""Fidélité géométrique d'un maillage reconstruit, comparé à la vérité terrain de synthèse.

Usage : python fidelite.py <dossier_synthese> <maillage.obj> [<autre.obj> ...]
Le dossier de synthèse contient gt_mesh.obj et gt.json (poses des photos). Seules les parties
de la vraie surface vues par au moins une photo comptent (le dessous d'une régie, le mur
derrière les gradins ne peuvent pas être reconstruits).

Pour chaque maillage (repère salle, mètres), par zone (sol, plafond, murs, volumes) :
  - précision : distance de la surface reconstruite à la vraie surface (médiane, 95 %) ;
  - complétude : part de la vraie surface vue à moins de 2 cm et de 5 cm du maillage.
Dépendances de test : trimesh, rtree, scipy.
"""
import json
import os
import sys

import cv2
import numpy as np
import trimesh

ZONES = ["sol", "plafond", "murs", "volumes"]
# zones fines, d'après l'objet de chaque face (gt_mesh_objets.json, salle complète)
OBJETS = [("sieges", ("siege_", "dossier_")), ("gradins", ("gradin_",)),
          ("scene", ("scene", "nez_de_scene")), ("pilier_regie", ("pilier", "regie")),
          ("accroches", ("ipn_", "truss_", "elingue_", "enceinte"))]


def object_zones(names, face_idx):
    lab = np.full(len(face_idx), "", object)
    nm = np.asarray(names, object)[face_idx]
    for z, pref in OBJETS:
        m = np.array([n.startswith(pref) for n in nm], bool) if len(nm) else np.zeros(0, bool)
        lab[m] = z
    return lab


def zones(P, W, H, D, e=0.005):
    lab = np.full(len(P), "volumes", object)
    lab[P[:, 2] < e] = "sol"
    lab[P[:, 2] > H - e] = "plafond"
    lab[(np.abs(P[:, 0]) > W / 2 - e) | (P[:, 1] < e) | (P[:, 1] > D - e)] = "murs"
    return lab


def visible(P, shots, f, res, k=12, tol=0.02):
    """Points vus par au moins une photo (tampon de profondeur réduit, rempli par les points)."""
    w, h = res
    vis = np.zeros(len(P), bool)
    for s in shots:
        M = np.array(s["matrix_world"])
        R = (M[:3, :3] @ np.diag([1, -1, -1])).T
        X = (P - M[:3, 3]) @ R.T
        z = X[:, 2]
        zs = np.maximum(z, 1e-6)
        u, v = f * X[:, 0] / zs + w / 2, f * X[:, 1] / zs + h / 2
        ins = (z > 0.05) & (u >= 0) & (v >= 0) & (u < w) & (v < h)
        zw, zh = w // k + 1, h // k + 1
        zb = np.full(zw * zh, np.inf, np.float32)
        pix = (v[ins] // k).astype(np.int64) * zw + (u[ins] // k).astype(np.int64)
        np.minimum.at(zb, pix, z[ins].astype(np.float32))
        zb = cv2.erode(zb.reshape(zh, zw), np.ones((3, 3), np.uint8)).reshape(-1)
        ii = np.flatnonzero(ins)
        vis[ii[z[ii] <= zb[pix] * (1 + tol) + 0.01]] = True
    return vis


def compare(gt_dir, path, n=400000):
    gt = trimesh.load(os.path.join(gt_dir, "gt_mesh.obj"), force="mesh", process=False)
    meta = json.load(open(os.path.join(gt_dir, "gt.json")))
    W, H, D = meta["W"], meta["H"], meta["D"]
    f = meta["lens"] / meta["sensor"] * meta["res"][0]
    rec = trimesh.load(path, force="mesh", process=False)
    g, gf = trimesh.sample.sample_surface(gt, 4 * n, seed=0)
    g = np.asarray(g)
    vis = visible(g, meta["shots"], f, meta["res"])
    g, gf = g[vis][:n], np.asarray(gf)[vis][:n]
    r = np.asarray(trimesh.sample.sample_surface(rec, n, seed=1)[0])
    _, d_rg, rf = trimesh.proximity.closest_point(gt, r)
    names_path = os.path.join(gt_dir, "gt_mesh_objets.json")
    names = json.load(open(names_path)) if os.path.exists(names_path) else None
    # complétude : distance aux échantillons denses du maillage (≈ 1 cm d'écart, < 0,5 cm d'erreur)
    from scipy.spatial import cKDTree
    dense_r = np.asarray(trimesh.sample.sample_surface(rec, max(3_000_000, n), seed=2)[0])
    d_gr, _ = cKDTree(dense_r).query(g)
    lg, lr = zones(g, W, H, D), zones(r, W, H, D)
    og = object_zones(names, gf) if names else None
    # un point reconstruit à plus de 10 cm de tout objet n'est attribué à aucun
    orr = object_zones(names, rf) if names else None
    if orr is not None:
        orr[d_rg > 0.10] = ""
    out = dict(faces=int(len(rec.faces)), surface_vue_pct=round(float(vis.mean() * 100), 1))
    for z in ["tout"] + ZONES + ([o for o, _ in OBJETS] if names else []):
        if z in ZONES or z == "tout":
            mg = np.ones(len(g), bool) if z == "tout" else lg == z
            mr = np.ones(len(r), bool) if z == "tout" else lr == z
        else:
            mg, mr = og == z, orr == z
        if not mg.any():
            continue
        out[z] = dict(
            precision_mediane_cm=round(float(np.median(d_rg[mr]) * 100), 2) if mr.any() else None,
            precision_95_cm=round(float(np.percentile(d_rg[mr], 95) * 100), 2) if mr.any() else None,
            completude_2cm_pct=round(float((d_gr[mg] < 0.02).mean() * 100), 1),
            completude_5cm_pct=round(float((d_gr[mg] < 0.05).mean() * 100), 1))
    return out


if __name__ == "__main__":
    res = {p: compare(sys.argv[1], p) for p in sys.argv[2:]}
    print(json.dumps(res, indent=1, ensure_ascii=False))
