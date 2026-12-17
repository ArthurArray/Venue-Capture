"""Note d'un paquet .vcap par rapport à la vérité terrain d'une scène du banc.

1. Recalage : les centres des photos alignées (repère salle du paquet, manifest scale.repere) sont
   recalés sur les vrais centres (similitude, Umeyama). Le facteur d'échelle de cette similitude
   donne l'ERREUR D'ÉCHELLE du paquet (1 = échelle juste) ; l'écart résiduel, celui des POSES.
2. Géométrie (après recalage complet, donc indépendante de l'erreur d'échelle), façon ETH3D :
   - précision à τ : part de la surface reconstruite à moins de τ de la vraie surface
     (seules les parties à moins de `zone_m` de la vérité comptent : ailleurs, la vérité ne sait
     rien, comme le masque d'évaluation d'ETH3D) ;
   - complétude à τ : part de la vraie surface (vue par au moins une photo pour la synthèse) à
     moins de τ du modèle ;
   - F-score à τ : moyenne harmonique des deux. τ = 2, 5 et 10 cm.

Vérités terrain lues :
   synthèse : gt_mesh.obj + gt.json (poses Blender) ;
   ETH3D    : dslr_scan_eval/scan_alignment.mlp + scans PLY, dslr_calibration_undistorted/images.txt.
Dépendances : numpy, scipy, trimesh, pycolmap (déjà là pour vcap).
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

import numpy as np

TAUX = (0.02, 0.05, 0.10)


# ---------------------------------------------------------------------------
# Lecture du paquet et du dossier de travail
# ---------------------------------------------------------------------------

def lire_paquet(vcap_path, dossier):
    """Extrait manifest et maillage détaillé. Renvoie (manifest, chemin du maillage ou None)."""
    os.makedirs(dossier, exist_ok=True)
    with zipfile.ZipFile(vcap_path) as z:
        man = json.loads(z.read("manifest.json"))
        noms = z.namelist()
        obj = next((n for n in noms if re.match(r"venue/lieu_detaille/.*\.obj$", n)), None)
        if obj is None:
            obj = next((n for n in noms if n.endswith(".glb") and "lieu_detaille" in n), None)
        if obj:
            base = os.path.dirname(obj)
            for n in noms:
                if n.startswith(base + "/") and n.endswith((".obj", ".glb")):
                    z.extract(n, dossier)
            return man, os.path.join(dossier, obj)
    return man, None


def centres_paquet(work, man):
    """Centres des photos alignées dans le repère salle : {nom source (minuscules, sans ext.): C}."""
    import pycolmap

    if not os.path.isdir(os.path.join(work, "sparse")) and os.path.isdir(os.path.join(work, "rapide")):
        work = os.path.join(work, "rapide")   # contrôle rapide : dossier de travail séparé
    sp = os.path.join(work, "sparse")
    recs = [pycolmap.Reconstruction(os.path.join(sp, d)) for d in sorted(os.listdir(sp))
            if os.path.exists(os.path.join(sp, d, "images.bin"))]
    rec = max(recs, key=lambda r: r.num_reg_images())
    rp = man["scale"]["repere"]
    s, A, t = rp["s"], np.array(rp["A"]), np.array(rp["t"])
    source = {}
    cg = os.path.join(work, "capture_generee.json")
    if os.path.exists(cg):
        for e in json.load(open(cg, encoding="utf-8"))["images"]:
            if e.get("source"):
                source[e["file"]] = os.path.splitext(os.path.basename(e["source"]))[0].lower()
    out = {}
    for img in rec.images.values():
        has = img.has_pose() if callable(getattr(img, "has_pose", None)) else True
        if not has:
            continue
        pose = img.cam_from_world
        pose = pose() if callable(pose) else pose
        R, tt = np.array(pose.rotation.matrix()), np.array(pose.translation)
        C = -R.T @ tt
        key = source.get(img.name, os.path.splitext(img.name)[0].lower())
        out[key] = A @ (s * C) + t
    return out


# ---------------------------------------------------------------------------
# Vérités terrain
# ---------------------------------------------------------------------------

def gt_synthese(dossier):
    meta = json.load(open(os.path.join(dossier, "gt.json"), encoding="utf-8"))
    C = {os.path.splitext(s["file"])[0].lower(): np.array(s["matrix_world"])[:3, 3] for s in meta["shots"]}
    return meta, C


def _qvec_R(q):
    w, x, y, z = q
    return np.array([[1 - 2 * y * y - 2 * z * z, 2 * x * y - 2 * w * z, 2 * x * z + 2 * w * y],
                     [2 * x * y + 2 * w * z, 1 - 2 * x * x - 2 * z * z, 2 * y * z - 2 * w * x],
                     [2 * x * z - 2 * w * y, 2 * y * z + 2 * w * x, 1 - 2 * x * x - 2 * y * y]])


def lire_images_txt(path):
    """COLMAP images.txt -> {nom: (R, t, [(x, y, id3d)])}."""
    out = {}
    lignes = [ln for ln in open(path, encoding="utf-8") if not ln.startswith("#")]
    for i in range(0, len(lignes) - 1, 2):
        p = lignes[i].split()
        if len(p) < 10:
            continue
        q = [float(v) for v in p[1:5]]
        t = np.array([float(v) for v in p[5:8]])
        nom = p[9]
        obs = lignes[i + 1].split()
        pts = [(float(obs[k]), float(obs[k + 1]), int(obs[k + 2])) for k in range(0, len(obs) - 2, 3)]
        out[nom] = (_qvec_R(q), t, pts)
    return out


def lire_points3d_txt(path):
    out = {}
    for ln in open(path, encoding="utf-8"):
        if ln.startswith("#"):
            continue
        p = ln.split()
        if len(p) < 8:
            continue
        out[int(p[0])] = (np.array([float(v) for v in p[1:4]]), (len(p) - 8) // 2)
    return out


def gt_eth3d(scene_dir, n_max=3_000_000):
    """Nuage de la vérité terrain (scans laser recalés) et centres des photos."""
    import trimesh

    ev = os.path.join(scene_dir, "dslr_scan_eval")
    root = ET.parse(os.path.join(ev, "scan_alignment.mlp")).getroot()
    P = []
    for m in root.iter("MLMesh"):
        M = np.array([float(v) for v in m.find("MLMatrix44").text.split()]).reshape(4, 4)
        pc = trimesh.load(os.path.join(ev, m.get("filename")), process=False)
        V = np.asarray(pc.vertices if hasattr(pc, "vertices") else pc.points, float)
        P.append(V @ M[:3, :3].T + M[:3, 3])
    P = np.concatenate(P)
    if len(P) > n_max:
        P = P[np.random.default_rng(0).choice(len(P), n_max, replace=False)]
    ims = lire_images_txt(os.path.join(scene_dir, "dslr_calibration_undistorted", "images.txt"))
    C = {os.path.splitext(os.path.basename(n))[0].lower(): -R.T @ t for n, (R, t, _) in ims.items()}
    return P, C


# ---------------------------------------------------------------------------
# Mesures
# ---------------------------------------------------------------------------

def umeyama(X, Y):
    """Similitude Y ≈ c R X + t (moindres carrés)."""
    mx, my = X.mean(0), Y.mean(0)
    Xc, Yc = X - mx, Y - my
    S = Yc.T @ Xc / len(X)
    U, D, Vt = np.linalg.svd(S)
    E = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        E[2, 2] = -1
    R = U @ E @ Vt
    c = np.trace(np.diag(D) @ E) / Xc.var(0).sum()
    return c, R, my - c * R @ mx


def recaler(C_rec, C_gt):
    noms = sorted(set(C_rec) & set(C_gt))
    if len(noms) < 3:
        raise SystemExit(f"recalage impossible : {len(noms)} photo(s) en commun avec la vérité")
    X = np.array([C_rec[n] for n in noms])
    Y = np.array([C_gt[n] for n in noms])
    c, R, t = umeyama(X, Y)
    # deuxième passe sans les 10 % de poses les plus éloignées (photo mal placée)
    r = np.linalg.norm((c * X @ R.T + t) - Y, axis=1)
    ok = r <= np.percentile(r, 90) + 1e-9
    if ok.sum() >= 3:
        c, R, t = umeyama(X[ok], Y[ok])
    r = np.linalg.norm((c * X @ R.T + t) - Y, axis=1)
    return c, R, t, dict(photos_communes=len(noms), poses_ecart_median_cm=round(float(np.median(r)) * 100, 2),
                         poses_ecart_90_cm=round(float(np.percentile(r, 90)) * 100, 2))


def _echantillons(mesh, n, seed):
    import trimesh
    return np.asarray(trimesh.sample.sample_surface(mesh, n, seed=seed)[0])


def scores(rec_pts, gt_pts, zone_m=0.5):
    from scipy.spatial import cKDTree

    d_rg, _ = cKDTree(gt_pts).query(rec_pts, distance_upper_bound=zone_m * 2)
    d_gr, _ = cKDTree(rec_pts).query(gt_pts, distance_upper_bound=1.0)
    dans = d_rg < zone_m
    out = dict(points_hors_zone_pct=round(float((~dans).mean() * 100), 1))
    for tau in TAUX:
        k = int(round(tau * 100))
        p = float((d_rg[dans] < tau).mean() * 100) if dans.any() else 0.0
        c = float((d_gr < tau).mean() * 100)
        f = 2 * p * c / (p + c) if p + c > 0 else 0.0
        out[f"precision_{k}cm_pct"] = round(p, 1)
        out[f"completude_{k}cm_pct"] = round(c, 1)
        out[f"f_{k}cm"] = round(f, 1)
    out["ecart_median_cm"] = round(float(np.median(d_rg[dans])) * 100, 2) if dans.any() else None
    return out


def _etapes(work, man, c, R, t, gt_pts):
    """Diagnostic : F-score aux étapes intermédiaires (nuage fusionné, maillage de Poisson avant
    découpe à la boîte de la salle et calage sur les plans), pour savoir où la qualité se perd.
    Ces fichiers sont dans le repère COLMAP : repère salle (manifest scale.repere) puis recalage."""
    import trimesh

    if not os.path.exists(os.path.join(work, "points_fusion.ply")) and os.path.isdir(os.path.join(work, "rapide")):
        work = os.path.join(work, "rapide")
    rp = man["scale"]["repere"]
    s_, A, t_ = rp["s"], np.array(rp["A"]), np.array(rp["t"])

    def vers_gt(P):
        P = (s_ * np.asarray(P, float)) @ A.T + t_
        return c * P @ R.T + t

    out = {}
    pf = os.path.join(work, "points_fusion.ply")
    if os.path.exists(pf):
        m = trimesh.load(pf, process=False)
        P = np.asarray(m.vertices, float)
        if len(P) > 600_000:
            P = P[np.random.default_rng(2).choice(len(P), 600_000, replace=False)]
        out["fusion"] = dict(points=int(len(m.vertices)), **{k: v for k, v in scores(vers_gt(P), gt_pts).items()
                                                            if k.startswith(("f_", "precision_5", "completude_5"))})
    pm = os.path.join(work, "maillage_poisson.ply")
    if os.path.exists(pm):
        m = trimesh.load(pm, force="mesh", process=False)
        if len(m.faces):
            P = _echantillons(m, 600_000, 3)
            out["poisson"] = {k: v for k, v in scores(vers_gt(P), gt_pts).items()
                              if k.startswith(("f_", "precision_5", "completude_5", "points_hors"))}
            if os.path.exists(pf):   # même maillage, faces loin des points denses retirées
                sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
                from vcap.dense import pres_des_points
                V, F = np.asarray(m.vertices), np.asarray(m.faces)
                Pd = np.asarray(trimesh.load(pf, process=False).vertices, float)
                for dm in (0.02, 0.04, 0.08):
                    Fk = F[pres_des_points(V, Pd, dm / s_)[F].all(axis=1)]
                    if len(Fk):
                        sc = scores(vers_gt(_echantillons(trimesh.Trimesh(V, Fk, process=False), 400_000, 4)), gt_pts)
                        out[f"poisson_rogne_{int(dm * 100)}cm"] = {k: sc[k] for k in ("f_2cm", "f_5cm", "precision_5cm_pct",
                                                                                     "completude_5cm_pct")}
    # OpenMVS : nuage dense et maillages bruts, avant nos découpes, calage sur les plans et
    # simplification (pour savoir si la complétude se perd dans OpenMVS ou après)
    om = os.path.join(work, "dense", "openmvs")
    if os.path.isdir(om):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        from vcap.dense import read_ply_vertices
        if os.path.exists(os.path.join(om, "dense.ply")):
            d = read_ply_vertices(os.path.join(om, "dense.ply"))
            P = np.column_stack([d["x"], d["y"], d["z"]]).astype(float)
            n = len(P)
            if n > 600_000:
                P = P[np.random.default_rng(2).choice(n, 600_000, replace=False)]
            out["openmvs_nuage"] = dict(points=int(n), **{k: v for k, v in scores(vers_gt(P), gt_pts).items()
                                                          if k.startswith(("f_", "precision_5", "completude_5"))})
        for nom in ("mesh", "refined"):
            f = os.path.join(om, nom + ".ply")
            if os.path.exists(f):
                m = trimesh.load(f, force="mesh", process=False)
                if len(m.faces):
                    out[f"openmvs_{nom}"] = dict(faces=int(len(m.faces)), **{
                        k: v for k, v in scores(vers_gt(_echantillons(m, 600_000, 5)), gt_pts).items()
                        if k.startswith(("f_", "precision_5", "completude_5"))})
    return out


def gt_dans_les_photos(scene_dir, gt_pts):
    """Part des points de la vérité dans le champ d'au moins 2 photos (sans tenir compte des
    occlusions) : plafond de la complétude qu'un moteur peut atteindre."""
    d = os.path.join(scene_dir, "dslr_calibration_undistorted")
    cams = {}
    for ln in open(os.path.join(d, "cameras.txt"), encoding="utf-8"):
        p = ln.split()
        if ln.startswith("#") or len(p) < 8:
            continue
        cams[int(p[0])] = (int(p[2]), int(p[3]), [float(v) for v in p[4:]])
    vus = np.zeros(len(gt_pts), np.int32)
    lignes = [ln for ln in open(os.path.join(d, "images.txt"), encoding="utf-8") if not ln.startswith("#")]
    for i in range(0, len(lignes) - 1, 2):
        p = lignes[i].split()
        if len(p) < 10:
            continue
        Rm, t = _qvec_R([float(v) for v in p[1:5]]), np.array([float(v) for v in p[5:8]])
        w, h, k = cams[int(p[8])]
        fx, fy, cx, cy = (k[0], k[0], k[1], k[2]) if len(k) == 3 else k[:4]
        X = gt_pts @ Rm.T + t
        z = np.maximum(X[:, 2], 1e-9)
        u, v = fx * X[:, 0] / z + cx, fy * X[:, 1] / z + cy
        vus += ((X[:, 2] > 0.1) & (u >= 0) & (v >= 0) & (u < w) & (v < h)).astype(np.int32)
    return round(float((vus >= 2).mean() * 100), 1)


def noter(scene, vcap_path, work, dossier_note):
    """scene : dict(type="synthese"|"eth3d", gt=dossier). Renvoie le dict de notes."""
    import trimesh

    man, maillage = lire_paquet(vcap_path, os.path.join(dossier_note, "paquet"))
    q = man.get("quality", {})
    note = dict(photos=q.get("images_total"), photos_alignees=q.get("images_aligned"),
                photos_alignees_pct=round(100 * q.get("images_aligned", 0) / max(1, q.get("images_total") or 1), 1),
                echelle_methode=man["scale"]["method"], temps_s=q.get("processing_s"),
                statut=q.get("status"), avertissements=len(q.get("warnings") or []))
    dm = q.get("detailed_model") or {}
    for k in ("moteur", "maillage", "realityscan_echec", "openmvs_echec"):
        if dm.get(k):
            note[k] = dm[k]
    C_rec = centres_paquet(work, man)
    if scene["type"] == "synthese":
        meta, C_gt = gt_synthese(scene["gt"])
        gt_mesh = trimesh.load(os.path.join(scene["gt"], "gt_mesh.obj"), force="mesh", process=False)
    else:
        P_gt, C_gt = gt_eth3d(scene["gt"])
    c, R, t, st = recaler(C_rec, C_gt)
    note.update(st)
    note["echelle_erreur_pct"] = round((c - 1) * 100, 2)
    if maillage is None:
        note["maillage"] = "absent"
        return note
    rec = trimesh.load(maillage, force="mesh", process=False)
    if maillage.endswith(".glb"):   # glTF : Y haut (x, z, -y) -> repère salle Z haut
        V = np.asarray(rec.vertices)
        rec = trimesh.Trimesh(np.stack([V[:, 0], -V[:, 2], V[:, 1]], 1), rec.faces, process=False)
    note["faces"] = int(len(rec.faces))
    R_pts = _echantillons(rec, 600_000, 1)
    R_pts = c * R_pts @ R.T + t
    if scene["type"] == "synthese":
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tests"))
        from fidelite import visible  # surface vue par au moins une photo
        g = _echantillons(gt_mesh, 2_400_000, 0)
        f = meta["lens"] / meta["sensor"] * meta["res"][0]
        g = g[visible(g, meta["shots"], f, meta["res"])][:800_000]
        note.update(scores(R_pts, g))
    else:
        g = P_gt
        note.update(scores(R_pts, g))
        try:
            note["verite_dans_2_photos_pct"] = gt_dans_les_photos(scene["gt"], g)
        except Exception as e:  # noqa: BLE001 — diagnostic seulement
            note["verite_dans_2_photos_pct"] = f"erreur : {str(e)[:100]}"
    try:
        note["etapes"] = _etapes(work, man, c, R, t, g[:800_000] if len(g) > 800_000 else g)
    except Exception as e:  # diagnostic seulement
        note["etapes"] = dict(erreur=str(e)[:200])
    return note


if __name__ == "__main__":
    sc = dict(type=sys.argv[1], gt=sys.argv[2])
    print(json.dumps(noter(sc, sys.argv[3], sys.argv[4], sys.argv[5]), indent=1, ensure_ascii=False))
