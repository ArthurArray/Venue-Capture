"""Modèle détaillé du lieu : maillage dense, texturé par les photos, en repère salle.

Le « lieu entier » historique est une boîte de 6 faces. Ici, on reconstruit la vraie
géométrie (gradins, piliers, scène, régie, balcons…) :

1. photos redressées (sans distorsion) ;
2. cartes de profondeur, selon le moteur :
   - « openmvs » : OpenMVS (DensifyPointCloud, ReconstructMesh, RefineMesh), le plus fidèle,
     CUDA si disponible (binaires Windows publiés par OpenMVS), CPU sinon ;
   - « colmap » : PatchMatch de COLMAP sur la carte NVIDIA : COLMAP CUDA embarqué dans
     l'application bureau Windows (colmap.exe), ou pycolmap compilé avec CUDA (Linux) ;
   - « integre » : stéréo semi-globale OpenCV par paires de photos, CPU, sans outil externe ;
   + profondeur LiDAR de l'app (mode LiDAR), ajoutée aux cartes des moteurs colmap et integre ;
3. fusion des cartes cohérentes entre photos, maillage de Poisson ;
4. repère salle (mètres, Z haut), nettoyage, plans redressés (murs, sol, marches nets) ;
5. dépliage UV (xatlas) et texture cuite depuis les photos les plus nettes et les plus
   frontales, personnes masquées, exposition des bandes ramenée à la photo maîtresse ;
6. version pleine et version allégée (Depence), OBJ + glTF.

Tous les réglages sont dans la section [modele_detaille] de defaults.toml.
"""
import glob
import os
import shutil
import subprocess
import sys
import time

import cv2
import numpy as np
import pycolmap

from . import avancement as av
from . import nettoyage


def _log(*a):
    print("[vcap]", *a, flush=True)


# ---------------------------------------------------------------------------
# Choix du moteur
# ---------------------------------------------------------------------------

OPENMVS_TOOLS = ("InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "RefineMesh")


def find_openmvs(md):
    """Dossier des binaires OpenMVS : réglage openmvs_dossier, variable OPENMVS_BIN, ou PATH."""
    dirs = [md.get("openmvs_dossier") or "", os.environ.get("OPENMVS_BIN", "")]
    if getattr(sys, "frozen", False):   # application bureau : OpenMVS embarqué (bureau ≥ 0.16.0)
        e = os.path.dirname(sys.executable)
        dirs += [os.path.join(e, "openmvs", "bin"), os.path.join(e, "..", "Resources", "openmvs", "bin")]
    for d in dirs:
        if d and all(_exe(os.path.join(d, t)) for t in OPENMVS_TOOLS):
            return d
    p = shutil.which("DensifyPointCloud")
    if p and all(shutil.which(t) for t in OPENMVS_TOOLS):
        return os.path.dirname(p)
    return None


def find_realityscan(md):
    """RealityScan.exe (Epic Games, Windows, carte graphique) : réglage realityscan_exe, variable
    REALITYSCAN_EXE, ou installation par défaut (C:\\Program Files\\Epic Games\\RealityScan*)."""
    cands = [md.get("realityscan_exe") or "", os.environ.get("REALITYSCAN_EXE", "")]
    if os.name == "nt":
        for base in {os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"}:
            cands += sorted(glob.glob(os.path.join(base, "Epic Games", "RealityScan*", "RealityScan.exe")),
                            reverse=True)
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return shutil.which("RealityScan")


def find_acmmp(md):
    """ACMMP (stéréo multi-vues à a priori de plans, CUDA) : réglage acmmp_exe, variable
    ACMMP_EXE, ou acmmp/ à côté de l'application bureau (Windows)."""
    cands = [md.get("acmmp_exe") or "", os.environ.get("ACMMP_EXE", "")]
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(sys.executable), "acmmp", "bin", "ACMMP.exe"))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def _exe(path):
    return any(os.path.isfile(path + ext) for ext in ("", ".exe"))


def colmap_cuda(cfg=None, quiet=True):
    """("pycolmap", None) si pycolmap a CUDA, ("exe", chemin) si COLMAP CUDA (colmap.exe) et une
    carte NVIDIA sont là, sinon None."""
    if getattr(pycolmap, "has_cuda", False):
        return ("pycolmap", None)
    if cfg is not None:
        from . import colmap_exe as cmx
        exe = cmx.choisir(cfg, (lambda *a: None) if quiet else _log)
        if exe:
            return ("exe", exe)
    return None


def choose_engine(cfg):
    md = cfg["modele_detaille"]
    m = md["moteur"]
    if m == "auto":
        if find_openmvs(md):
            return "openmvs"
        return "colmap" if colmap_cuda(cfg) else "integre"
    if m == "openmvs" and not find_openmvs(md):
        raise RuntimeError("moteur openmvs demandé, binaires OpenMVS introuvables "
                           "(réglage modele_detaille.openmvs_dossier ou variable OPENMVS_BIN)")
    if m == "colmap" and not colmap_cuda(cfg):
        raise RuntimeError("moteur colmap demandé, mais ni COLMAP CUDA ni carte NVIDIA")
    if m == "acmmp" and not (find_acmmp(md) and _carte_nvidia()):
        raise RuntimeError("moteur acmmp demandé, mais ACMMP.exe ou la carte NVIDIA manque "
                           "(réglage modele_detaille.acmmp_exe ou variable ACMMP_EXE)")
    if m == "realityscan" and not find_realityscan(md):
        raise RuntimeError("moteur realityscan demandé, RealityScan.exe introuvable "
                           "(réglage modele_detaille.realityscan_exe ou variable REALITYSCAN_EXE)")
    return m


def _carte_nvidia():
    from . import colmap_exe as cmx
    return bool(cmx.cartes_nvidia()) or os.environ.get("ACMMP_SANS_CONTROLE_GPU") == "1"


def moteur_de_secours(cfg):
    """Moteur pris quand un moteur externe (RealityScan, OpenMVS) échoue."""
    if find_openmvs(cfg["modele_detaille"]):
        return "openmvs"
    return "colmap" if colmap_cuda(cfg) else "integre"


# ---------------------------------------------------------------------------
# Caméras sans distorsion
# ---------------------------------------------------------------------------

class PCam:
    """Caméra sténopé (images redressées). Convention COLMAP, pixels OpenCV."""

    def __init__(self, name, R, t, f, cx, cy, w, h):
        self.name, self.R, self.t = name, R, t
        self.C = -R.T @ t
        self.f, self.cx, self.cy, self.w, self.h = f, cx, cy, w, h

    @property
    def K(self):
        return np.array([[self.f, 0, self.cx], [0, self.f, self.cy], [0, 0, 1.0]])

    def project(self, P):
        X = P @ self.R.T + self.t
        z = X[..., 2]
        zs = np.where(z > 1e-9, z, 1e-9)
        return self.f * X[..., 0] / zs + self.cx, self.f * X[..., 1] / zs + self.cy, z

    def scaled(self, k):
        return PCam(self.name, self.R, self.t, self.f * k, (self.cx + 0.5) * k - 0.5,
                    (self.cy + 0.5) * k - 0.5, int(round(self.w * k)), int(round(self.h * k)))


def undistort(rec, image_dir, work, max_px):
    """Photos sans distorsion (dense/images) + modèle COLMAP PINHOLE (dense/sparse)."""
    out = os.path.join(work, "dense")
    if not os.path.isfile(os.path.join(out, "sparse", "images.bin")):
        shutil.rmtree(out, ignore_errors=True)
        src = os.path.join(work, "dense_modele")
        os.makedirs(src, exist_ok=True)
        rec.write(src)
        uo = pycolmap.UndistortCameraOptions()
        uo.max_image_size = int(max_px)
        pycolmap.undistort_images(out, src, image_dir, undistort_options=uo)
    urec = pycolmap.Reconstruction(os.path.join(out, "sparse"))
    cams = {}
    for img in urec.images.values():
        pose = img.cam_from_world
        pose = pose() if callable(pose) else pose
        c = urec.cameras[img.camera_id]
        p = np.array(c.params)
        fx, cx, cy = p[0], p[-2], p[-1]
        cams[img.name] = PCam(img.name, np.array(pose.rotation.matrix()), np.array(pose.translation),
                              fx, cx - 0.5, cy - 0.5, c.width, c.height)
    return out, urec, cams


def undistort_masks(work, dense_dir, orig_cams, pcams):
    """Masques de personnes ramenés sur les photos redressées (255 = garder)."""
    src = os.path.join(work, "masques")
    out = os.path.join(dense_dir, "masques")
    if not os.path.isdir(src):
        return None
    os.makedirs(out, exist_ok=True)
    for name, pc in pcams.items():
        mp = os.path.join(src, name + ".png")
        oc = orig_cams.get(name)
        if not os.path.isfile(mp) or oc is None:
            continue
        m = cv2.imread(mp, cv2.IMREAD_GRAYSCALE)
        m = cv2.resize(m, (oc.w, oc.h), interpolation=cv2.INTER_NEAREST)
        mx, my = cv2.initUndistortRectifyMap(oc.K_cv(), np.array([oc.k, oc.k2, 0, 0]), None,
                                             pc.K, (pc.w, pc.h), cv2.CV_32FC1)
        cv2.imwrite(os.path.join(out, name + ".png"),
                    cv2.remap(m, mx, my, cv2.INTER_NEAREST, borderValue=255))
    return out


def _mask(mask_dir, name, shape):
    if not mask_dir:
        return None
    p = os.path.join(mask_dir, name + ".png")
    if not os.path.isfile(p):
        return None
    m = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
    return cv2.resize(m, (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST) > 127


# ---------------------------------------------------------------------------
# Cartes de profondeur : moteur intégré (stéréo semi-globale par paires)
# ---------------------------------------------------------------------------

def _scene_depths(urec):
    """Profondeurs des points épars vus par chaque photo (percentiles 2 et 98)."""
    pts = {pid: np.array(p.xyz) for pid, p in urec.points3D.items()}
    out, shared = {}, {}
    for img in urec.images.values():
        pose = img.cam_from_world
        pose = pose() if callable(pose) else pose
        R, t = np.array(pose.rotation.matrix()), np.array(pose.translation)
        ids = [p.point3D_id for p in img.points2D if p.has_point3D()]
        shared[img.name] = set(ids)
        if len(ids) < 20:
            continue
        z = (np.array([pts[i] for i in ids]) @ R.T + t)[:, 2]
        z = z[z > 0]
        if len(z) >= 20:
            out[img.name] = (np.percentile(z, 2), np.percentile(z, 50), np.percentile(z, 98))
    return out, shared


def _rectification_ok(ca, cb, md):
    """Rectification utilisable : focale rectifiée positive et proche de celle des photos."""
    R = cb.R @ ca.R.T
    T = cb.t - R @ ca.t
    z5 = np.zeros(5)
    try:
        _, _, P1, _, _, _, _ = cv2.stereoRectify(ca.K, z5, cb.K, z5, (ca.w, ca.h), R.astype(np.float64),
                                                 T.reshape(3, 1).astype(np.float64),
                                                 alpha=float(md.get("rectification_alpha", 1)),
                                                 flags=cv2.CALIB_ZERO_DISPARITY)
    except cv2.error:
        return False
    k = P1[0, 0] / ca.f
    lim = float(md.get("rectification_focale_max", 1.6))
    return 1.0 / lim <= k <= lim


def choose_pairs(cams, depths, shared, md):
    """Pour chaque photo, les partenaires de stéréo : axes proches, base latérale,
    angle de triangulation autour de la cible, points communs nombreux."""
    target = np.radians(md["angle_triangulation_deg"])
    names = [n for n in cams if n in depths]
    axes = {n: cams[n].R[2] for n in names}
    pairs = []
    for a in names:
        ca, za = cams[a], depths[a][1]
        cand = []
        for b in names:
            if b == a:
                continue
            cb = cams[b]
            if axes[a] @ axes[b] < np.cos(np.radians(md["angle_axes_max_deg"])):
                continue
            base = cb.C - ca.C
            B = np.linalg.norm(base)
            if B < 1e-9:
                continue
            ang = B / za
            if not md["angle_min_rel"] * target < ang < md["angle_max_rel"] * target:
                continue
            # base trop dans l'axe de visée : rectification dégénérée
            if abs(base @ axes[a]) / B > md["base_axe_max"]:
                continue
            common = len(shared[a] & shared[b])
            if common < 30:
                continue
            # rectification dégénérée (rotation forte, épipôle dans l'image) : la focale rectifiée
            # explose ou change de signe et SGBM ne trouve rien (salle unie : 1 paire sur 3)
            if not _rectification_ok(ca, cb, md):
                continue
            cand.append((common * np.exp(-((ang - target) / target) ** 2), b))
        cand.sort(reverse=True)
        pairs += [(a, b) for _, b in cand[:md["paires_par_photo"]]]
    return pairs


def _load_gray_color(dense_dir, name, k):
    img = cv2.imread(os.path.join(dense_dir, "images", name), cv2.IMREAD_COLOR)
    if k != 1:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    return img


def sgbm_depth(dense_dir, ca, cb, zr, md, cache):
    """Profondeur dans la vue ca (taille ca), estimée avec cb. 0 = inconnue."""
    def img(c):
        if c.name not in cache:
            if len(cache) > 8:
                cache.clear()
            cache[c.name] = _load_gray_color(dense_dir, c.name, 1)
        return cache[c.name]
    Ia, Ib = img(ca), img(cb)
    R = cb.R @ ca.R.T
    T = cb.t - R @ ca.t
    size = (ca.w, ca.h)
    z5 = np.zeros(5)
    R1, R2, P1, P2, _, _, _ = cv2.stereoRectify(ca.K, z5, cb.K, z5, size, R.astype(np.float64),
                                                T.reshape(3, 1).astype(np.float64),
                                                alpha=float(md.get("rectification_alpha", 1)),
                                                flags=cv2.CALIB_ZERO_DISPARITY)
    vertical = abs(P2[1, 3]) > abs(P2[0, 3])
    m1 = cv2.initUndistortRectifyMap(ca.K, z5, R1, P1, size, cv2.CV_32FC1)
    m2 = cv2.initUndistortRectifyMap(cb.K, z5, R2, P2, size, cv2.CV_32FC1)
    ra = cv2.remap(Ia, *m1, cv2.INTER_LINEAR)
    rb = cv2.remap(Ib, *m2, cv2.INTER_LINEAR)
    valid_a = cv2.remap(np.full(Ia.shape[:2], 255, np.uint8), *m1, cv2.INTER_NEAREST) > 0
    off = P2[1, 3] if vertical else P2[0, 3]
    if vertical:
        ra, rb, valid_a = ra.transpose(1, 0, 2), rb.transpose(1, 0, 2), valid_a.T
    flip = off > 0
    if flip:
        ra, rb, valid_a = ra[:, ::-1], rb[:, ::-1], valid_a[:, ::-1]
    f = P1[0, 0]
    B = abs(off) / f
    zmin, zmax = zr[0] * 0.7, zr[2] * 1.4
    dmax = f * B / zmin
    dmin = max(0.0, f * B / zmax)
    nd = int(np.ceil((dmax - dmin) / 16.0)) * 16
    nd = max(16, min(nd, md["disparites_max"]))
    bs = md["sgbm_bloc"]
    uni, p2 = int(md.get("sgbm_unicite", 10)), int(md.get("sgbm_p2", 32))
    sg = cv2.StereoSGBM_create(minDisparity=int(dmin), numDisparities=nd, blockSize=bs,
                               P1=8 * 3 * bs * bs, P2=p2 * 3 * bs * bs, disp12MaxDiff=1,
                               uniquenessRatio=uni, speckleWindowSize=100, speckleRange=2,
                               mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)
    if int(dmin) + nd >= ra.shape[1] - bs:  # base trop grande pour cette taille d'image
        return np.zeros((ca.h, ca.w), np.float32)
    try:
        disp = sg.compute(np.ascontiguousarray(ra), np.ascontiguousarray(rb)).astype(np.float32) / 16
    except cv2.error:
        return np.zeros((ca.h, ca.w), np.float32)
    ok = (disp > dmin + 0.5) & valid_a
    # murs unis : là où la pleine résolution ne trouve rien, la même paire en plus petit (fenêtre
    # de corrélation 2 ou 4 fois plus large) trouve souvent ; la fusion exige toujours une vue
    # qui confirme (vcap 0.15.0)
    hh, ww = ra.shape[:2]
    for e in md.get("sgbm_echelles_secours", []) or []:
        e = float(e)
        w2, h2 = int(ww * e), int(hh * e)
        dmin2 = int(dmin * e)
        nd2 = max(16, int(np.ceil(nd * e / 16.0)) * 16)
        if w2 < 64 or dmin2 + nd2 >= w2 - bs:
            continue
        sg2 = cv2.StereoSGBM_create(minDisparity=dmin2, numDisparities=nd2, blockSize=bs,
                                    P1=8 * 3 * bs * bs, P2=p2 * 3 * bs * bs, disp12MaxDiff=1,
                                    uniquenessRatio=uni, speckleWindowSize=int(100 * e * e) + 10,
                                    speckleRange=2, mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)
        try:
            d2 = sg2.compute(np.ascontiguousarray(cv2.resize(ra, (w2, h2), interpolation=cv2.INTER_AREA)),
                             np.ascontiguousarray(cv2.resize(rb, (w2, h2), interpolation=cv2.INTER_AREA)))
        except cv2.error:
            continue
        d2 = cv2.resize(d2.astype(np.float32) / 16 / e, (ww, hh), interpolation=cv2.INTER_NEAREST)
        trou = ~ok & valid_a & (d2 > dmin + 0.5)
        disp = np.where(trou, d2, disp)
        ok = ok | trou
    if flip:
        disp, ok = disp[:, ::-1], ok[:, ::-1]
    if vertical:
        disp, ok = disp.T, ok.T
    zrect = np.where(ok, f * B / np.maximum(disp, 1e-3), 0)
    # pixels rectifiés -> points dans la caméra ca -> profondeur dans ca
    h, w = zrect.shape
    v, u = np.mgrid[0:h, 0:w].astype(np.float32)
    Kr = P1[:3, :3]
    X = np.stack([(u - Kr[0, 2]) / Kr[0, 0], (v - Kr[1, 2]) / Kr[1, 1], np.ones_like(u)], -1) * zrect[..., None]
    X = X[ok].reshape(-1, 3) @ R1  # R1ᵀ appliqué à gauche : rect -> caméra
    return _splat_depth(ca, X)


def _splat_depth(cam, X):
    """Points en repère caméra -> carte de profondeur (z minimal par pixel)."""
    depth = np.zeros((cam.h, cam.w), np.float32)
    if len(X) == 0:
        return depth
    z = X[:, 2]
    good = z > 1e-6
    X, z = X[good], z[good]
    u = np.round(cam.f * X[:, 0] / z + cam.cx).astype(np.int64)
    v = np.round(cam.f * X[:, 1] / z + cam.cy).astype(np.int64)
    ins = (u >= 0) & (v >= 0) & (u < cam.w) & (v < cam.h)
    u, v, z = u[ins], v[ins], z[ins]
    order = np.argsort(-z)  # les plus proches écrits en dernier
    depth[v[order], u[order]] = z[order]
    return depth


def integrated_depths(dense_dir, urec, cams, md, mask_dir):
    k = min(1.0, md["stereo_px"] / max(max(c.w, c.h) for c in cams.values()))
    small = {n: c.scaled(k) for n, c in cams.items()}
    depths, shared = _scene_depths(urec)
    pairs = choose_pairs(small, depths, shared, md)
    _log(f"stéréo intégrée : {len(pairs)} paires, images {next(iter(small.values())).w} px")
    out = {}
    accords = {}   # pixels où deux paires (donc 3 photos) donnent la même profondeur
    cache = {}
    # images réduites une fois pour toutes
    tmp = os.path.join(dense_dir, "stereo_px")
    if k < 1:
        os.makedirs(os.path.join(tmp, "images"), exist_ok=True)
        for n in small:
            p = os.path.join(tmp, "images", n)
            if not os.path.exists(p):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                cv2.imwrite(p, _load_gray_color(dense_dir, n, k))
        src = tmp
    else:
        src = dense_dir
    t0 = time.time()
    for i, (a, b) in enumerate(pairs):
        d = sgbm_depth(src, small[a], small[b], depths[a], md, cache)
        if a in out:
            cur = out[a]
            # deux estimations : on garde les pixels où elles s'accordent, sinon celle qui existe
            both = (cur > 0) & (d > 0)
            agree = both & (np.abs(cur - d) < md["coherence_rel"] * cur)
            merged = np.where(cur > 0, cur, d)
            merged[both & ~agree] = 0
            merged[agree] = 0.5 * (cur[agree] + d[agree])
            out[a] = merged
            accords[a] = (accords[a] & ~(both & ~agree)) | agree
        else:
            out[a] = d
            accords[a] = np.zeros(d.shape, bool)
        av.progres(i + 1, len(pairs))
        if (i + 1) % 25 == 0:
            _log(f"  {i + 1}/{len(pairs)} paires ({time.time() - t0:.0f} s)")
    for n, d in out.items():
        m = _mask(mask_dir, n, d.shape)
        if m is not None:
            d[~m] = 0
    integrated_depths.accords = accords
    return out, small


# ---------------------------------------------------------------------------
# Profondeur LiDAR de l'app
# ---------------------------------------------------------------------------

def lidar_depths(cap, src_dir, cams_orig, pcams, s, md):
    """Cartes LiDAR (mètres) -> profondeur en unités COLMAP dans la vue redressée réduite.

    La carte LiDAR (256 × 192) a le cadrage de la photo. Si l'app a enregistré la pose AR
    de la trame de profondeur (depth_ar_transform), le léger décalage avec la photo est corrigé.
    """
    out = {}
    for e in cap.get("images", []):
        dn, size = e.get("depth"), e.get("depth_size")
        if not dn or not size or e["file"] not in pcams:
            continue
        p = os.path.join(src_dir, dn)
        if not os.path.isfile(p):
            continue
        w, h = size
        d = np.fromfile(p, np.float32)
        if d.size != w * h:
            continue
        d = d.reshape(h, w)
        cp = e.get("depth_confidence")
        if cp and os.path.isfile(os.path.join(src_dir, cp)):
            c = np.fromfile(os.path.join(src_dir, cp), np.uint8)
            if c.size == w * h:
                d = np.where(c.reshape(h, w) >= md["lidar_confiance_min"], d, 0)
        d = np.where((d > 0.2) & (d < md["lidar_portee_m"]), d, 0)
        oc = cams_orig[e["file"]]
        # rayons de la carte LiDAR (pixels de la photo d'origine, avec sa distorsion)
        kx, ky = oc.w / w, oc.h / h
        v, u = np.mgrid[0:h, 0:w].astype(np.float64)
        pts = np.stack([(u + 0.5) * kx - 0.5, (v + 0.5) * ky - 0.5], -1).reshape(-1, 1, 2)
        xn = cv2.undistortPoints(pts, oc.K_cv(), np.array([oc.k, oc.k2, 0, 0])).reshape(-1, 2)
        z = d.reshape(-1)
        good = z > 0
        X = np.column_stack([xn * z[:, None], z])[good] / s  # unités COLMAP
        rel = e.get("_depth_rel")
        if rel is not None:  # pose de la trame de profondeur relative à la photo (caméra COLMAP)
            X = X @ rel[:3, :3].T + rel[:3, 3] / s
        pc = pcams[e["file"]]
        dc = pc.scaled(w / pc.w)  # carte à la résolution du LiDAR : voisins denses, normales justes
        out[e["file"]] = (dc, _splat_depth(dc, X))
    return out


def depth_relative_pose(e):
    """Pose de la caméra de profondeur dans le repère caméra (COLMAP) de la photo, en mètres."""
    if not e.get("depth_ar_transform") or not e.get("ar_transform"):
        return None
    flip = np.diag([1.0, -1, -1, 1])  # caméra ARKit (y haut, -z avant) <-> COLMAP
    Tp = np.array(e["ar_transform"], float) @ flip
    Td = np.array(e["depth_ar_transform"], float) @ flip
    return np.linalg.inv(Tp) @ Td


# ---------------------------------------------------------------------------
# Fusion des cartes de profondeur
# ---------------------------------------------------------------------------

def _normals_from_depth(cam, depth, jump=0.05):
    """Points (repère caméra) et normales tirées des voisins. Une normale n'est valable que si
    les 4 voisins existent et sans saut de profondeur (bord d'objet) : sinon, masque faux."""
    h, w = depth.shape
    v, u = np.mgrid[0:h, 0:w].astype(np.float32)
    X = np.stack([(u - cam.cx) / cam.f * depth, (v - cam.cy) / cam.f * depth, depth], -1)
    dx = np.zeros_like(X)
    dy = np.zeros_like(X)
    dx[:, 1:-1] = X[:, 2:] - X[:, :-2]
    dy[1:-1] = X[2:] - X[:-2]
    good = depth > 0
    nb = np.zeros_like(good)
    d = depth
    nb[1:-1, 1:-1] = ((d[1:-1, 2:] > 0) & (d[1:-1, :-2] > 0) & (d[2:, 1:-1] > 0) & (d[:-2, 1:-1] > 0)
                      & (np.abs(d[1:-1, 2:] - d[1:-1, :-2]) < 2 * jump * d[1:-1, 1:-1])
                      & (np.abs(d[2:, 1:-1] - d[:-2, 1:-1]) < 2 * jump * d[1:-1, 1:-1]))
    n = np.cross(dx, dy)
    nn = np.linalg.norm(n, axis=-1, keepdims=True)
    n = n / np.maximum(nn, 1e-12)
    # orientée vers la caméra
    s = np.sign(-(n * X).sum(-1, keepdims=True))
    return X, n * np.where(s == 0, 1, s), good & nb


class VoxelAccumulator:
    """Moyenne des points par cellule (position, normale, couleur), mémoire bornée :
    chaque vue est réduite à ses cellules, puis fusionnée par lots."""

    def __init__(self, voxel):
        self.voxel = voxel
        self.parts = []
        self.pending = 0

    @staticmethod
    def _key(P, voxel):
        q = np.floor(P / voxel).astype(np.int64) + (1 << 20)
        return (q[:, 0] << 42) | (q[:, 1] << 21) | q[:, 2]

    @staticmethod
    def _reduce(key, S, cnt):
        u, inv = np.unique(key, return_inverse=True)
        inv = inv.reshape(-1)
        out = np.stack([np.bincount(inv, S[:, i], len(u)) for i in range(S.shape[1])], 1)
        return u, out, np.bincount(inv, cnt, len(u))

    def add(self, P, N, C):
        if not len(P):
            return
        S = np.hstack([P, N, C.astype(np.float64)])
        self.parts.append(self._reduce(self._key(P, self.voxel), S, np.ones(len(P))))
        self.pending += 1
        if self.pending >= 16:
            self._merge()

    def _merge(self):
        if len(self.parts) > 1:
            k = np.concatenate([p[0] for p in self.parts])
            S = np.concatenate([p[1] for p in self.parts])
            c = np.concatenate([p[2] for p in self.parts])
            self.parts = [self._reduce(k, S, c)]
        self.pending = 0

    def result(self):
        self._merge()
        if not self.parts:
            z = np.zeros((0, 3))
            return z, z, z.astype(np.uint8), np.zeros(0)
        _, S, c = self.parts[0]
        P = S[:, :3] / c[:, None]
        N = S[:, 3:6]
        N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
        C = (S[:, 6:9] / c[:, None]).round().clip(0, 255).astype(np.uint8)
        return P, N, C, c


class AccSieges:
    """Accumulateur du lieu + zones fines autour des sièges modèles (vcap ≥ 0.12.0) : les points
    proches d'un siège modèle (photographié de près avec l'app) sont aussi gardés à un voxel
    bien plus fin que celui du lieu, pour mailler ce siège au mm."""

    def __init__(self, acc, centres, rayon, voxel):
        self.acc = acc
        self.C = [np.asarray(c, float) for c in centres]
        self.r2 = float(rayon) ** 2
        self.fins = [VoxelAccumulator(voxel) for _ in self.C]

    def add(self, P, N, C):
        self.acc.add(P, N, C)
        for c, f in zip(self.C, self.fins):
            m = ((P - c) ** 2).sum(1) < self.r2
            if m.any():
                f.add(P[m], N[m], C[m])

    def result(self):
        return self.acc.result()

    def zones(self):
        return [f.result()[:2] for f in self.fins]


def fuse(depth_maps, cams, colors_dir, md, acc, trusted=(), confirmes=None):
    """Ajoute à acc les points 3D (monde COLMAP) confirmés par au moins N autres vues.

    trusted : vues dont la profondeur est mesurée (LiDAR) et gardée sans confirmation.
    confirmes : {vue: masque des pixels déjà confirmés} (deux paires stéréo concordantes).
    """
    names = list(depth_maps)
    centers = np.array([cams[n].C for n in names])
    axes = np.array([cams[n].R[2] for n in names])
    need = md["vues_coherentes_min"]
    total = 0
    for i_n, n in enumerate(names):
        av.progres(i_n, len(names))
        cam, d = cams[n], depth_maps[n]
        X, nrm, ok = _normals_from_depth(cam, d)
        if not ok.any():
            continue
        Xc, Nc = X[ok], nrm[ok]
        del X, nrm
        Pw = (Xc - cam.t) @ cam.R  # caméra -> monde
        Nw = Nc @ cam.R
        if n in trusted:
            keep = np.ones(len(Pw), bool)
        else:
            votes = np.zeros(len(Pw), np.int32)
            # vues voisines : même zone regardée
            close = np.argsort(np.linalg.norm(centers - cam.C, axis=1))
            for j in close[1:md["voisins_fusion"] + 1]:
                m = names[j]
                if axes[j] @ cam.R[2] < 0.3:
                    continue
                cj, dj = cams[m], depth_maps[m]
                u, v, z = cj.project(Pw)
                ui, vi = np.round(u).astype(np.int64), np.round(v).astype(np.int64)
                ins = (ui >= 0) & (vi >= 0) & (ui < cj.w) & (vi < cj.h) & (z > 0)
                zj = np.zeros(len(Pw), np.float32)
                zj[ins] = dj[vi[ins], ui[ins]]
                votes += ((zj > 0) & (np.abs(zj - z) < md["coherence_rel"] * z)).astype(np.int32)
            keep = votes >= need
            if confirmes is not None and n in confirmes:
                keep |= confirmes[n][ok]
        if not keep.any():
            continue
        img = cv2.imread(os.path.join(colors_dir, "images", n), cv2.IMREAD_COLOR)
        if img is not None and img.shape[:2] != d.shape:
            img = cv2.resize(img, (d.shape[1], d.shape[0]), interpolation=cv2.INTER_AREA)
        col = img[ok][keep][:, ::-1] if img is not None else np.full((keep.sum(), 3), 128)
        acc.add(Pw[keep], Nw[keep], col)
        total += int(keep.sum())
    return total


def write_ply(path, P, N=None, C=None, F=None):
    n = len(P)
    props = [("x", "f4"), ("y", "f4"), ("z", "f4")]
    if N is not None:
        props += [("nx", "f4"), ("ny", "f4"), ("nz", "f4")]
    if C is not None:
        props += [("red", "u1"), ("green", "u1"), ("blue", "u1")]
    arr = np.empty(n, dtype=props)
    arr["x"], arr["y"], arr["z"] = P.T
    if N is not None:
        arr["nx"], arr["ny"], arr["nz"] = N.T
    if C is not None:
        arr["red"], arr["green"], arr["blue"] = C.T
    names = {"f4": "float", "u1": "uchar"}
    head = ["ply", "format binary_little_endian 1.0", f"element vertex {n}"]
    head += [f"property {names[t]} {k}" for k, t in props]
    if F is not None:
        head += [f"element face {len(F)}", "property list uchar int vertex_indices"]
    head.append("end_header")
    with open(path, "wb") as f:
        f.write(("\n".join(head) + "\n").encode())
        f.write(arr.tobytes())
        if F is not None:
            fa = np.empty(len(F), dtype=[("n", "u1"), ("i", "<i4", (3,))])
            fa["n"], fa["i"] = 3, F
            f.write(fa.tobytes())


def _poisson_enfant(pin, pout, depth, trim, point_weight, essai, fils="-1"):
    """Poisson dans un processus à part : PoissonRecon peut s'arrêter net (abort C++,
    « Failed to close loop »), ce qui tuerait tout le traitement s'il tournait ici."""
    essai = int(essai)
    if os.environ.get("VCAP_TEST_POISSON_ECHEC", "") and essai < int(os.environ["VCAP_TEST_POISSON_ECHEC"]):
        os.abort()  # essai du repli (mise au point)
    po = pycolmap.PoissonMeshingOptions()
    po.depth = int(depth)
    po.trim = float(trim)
    po.point_weight = float(point_weight)
    po.num_threads = int(fils)
    pycolmap.poisson_meshing(pin, pout, po)


def _nettoyer_points(P, N, C, pas):
    """Points finis, normales unitaires, un seul point par cube de `pas` m (les doublons et
    normales nulles font échouer PoissonRecon)."""
    n = np.linalg.norm(N, axis=1)
    ok = np.isfinite(P).all(1) & np.isfinite(N).all(1) & (n > 1e-6)
    P, N, C, n = P[ok], N[ok], C[ok], n[ok]
    N = N / n[:, None]
    if pas > 0:
        q = np.floor(P / pas).astype(np.int64)
        _, idx = np.unique(q, axis=0, return_index=True)
        idx.sort()
        P, N, C = P[idx], N[idx], C[idx]
    return P, N, C


def poisson(P, N, C, work, md, s):
    """Maillage de Poisson (pycolmap), protégé : chaque essai tourne dans un processus à part ;
    en cas d'arrêt, on réessaie avec des points nettoyés puis une profondeur plus faible
    (réglages poisson_essais, poisson_pas_nettoyage_m)."""
    pin = os.path.join(work, "points_fusion.ply")
    pout = os.path.join(work, "maillage_poisson.ply")
    depth = int(md["poisson_profondeur"])
    # points isolés très loin (reflets, fenêtres) : ils agrandissent la boîte de l'octree et
    # grossissent les cellules de Poisson (ETH3D terrains : 33 m pour une pièce de 8 m)
    pq = float(md.get("poisson_percentile_etendue", 0) or 0)
    if pq > 0 and len(P) > 1000:
        lo_, hi_ = np.percentile(P, pq, axis=0), np.percentile(P, 100 - pq, axis=0)
        mg_ = 0.1 * (hi_ - lo_) + 0.5 / s
        ok = np.all((P >= lo_ - mg_) & (P <= hi_ + mg_), axis=1)
        if (~ok).any():
            _log(f"Poisson : {int((~ok).sum())} points isolés hors de l'étendue écartés "
                 f"({float(np.ptp(P, 0).max() * s):.1f} m -> {float(np.ptp(P[ok], 0).max() * s):.1f} m)")
            P, N, C = P[ok], N[ok], C[ok]
    # profondeur : assez pour des cellules de poisson_cellule_m au plus, sans dépasser le plafond
    cel = float(md.get("poisson_cellule_m", 0) or 0)
    if cel > 0 and len(P):
        L = float(np.ptp(P, 0).max() * s)
        besoin = int(np.ceil(np.log2(max(L, cel) / cel)))
        d2 = max(depth, min(int(md.get("poisson_profondeur_max", depth)), besoin))
        if d2 != depth:
            _log(f"Poisson : étendue {L:.1f} m, profondeur {depth} -> {d2} (cellules {L / 2 ** d2 * 100:.1f} cm)")
            depth = d2
    pas = float(md.get("poisson_pas_nettoyage_m", 0.004))
    # Fils de calcul : sur processeur ARM (Mac Apple Silicon), l'extraction parallèle de la
    # surface de PoissonRecon a une course de données (« Failed to close loop », signalée
    # chez COLMAP et PoissonRecon) que les x86 masquent : un seul fil l'évite.
    import platform
    arm = platform.machine().lower() in ("arm64", "aarch64")
    f = str(md.get("poisson_fils", "auto"))
    fils = (1 if arm else -1) if f == "auto" else int(f)
    essais = [(depth, 0.0, fils)]  # (profondeur, pas de nettoyage, fils)
    if fils != 1:
        essais.append((depth, 0.0, 1))
    essais += [(depth, pas, 1), (depth - 1, pas * 2, 1)]
    essais = essais[:max(1, int(md.get("poisson_essais", 3)))]
    if md.get("maillage", "auto") == "secours":  # Poisson jamais tenté
        essais = []
    if getattr(sys, "frozen", False):  # exécutable venuecapture-cli
        base = [sys.executable]
    else:
        base = [sys.executable, "-m", "vcap"]
    env = dict(os.environ)
    racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = racine + os.pathsep + env.get("PYTHONPATH", "")
    for k, (d, ps, nf) in enumerate(essais):
        Pk, Nk, Ck = (P, N, C) if ps <= 0 else _nettoyer_points(P, N, C, ps / s)  # m -> unités du modèle
        write_ply(pin, Pk, Nk, Ck)
        if os.path.exists(pout):
            os.remove(pout)
        cmd = base + ["--poisson-enfant", pin, pout, str(d), str(md["poisson_rognage"]), "1.0", str(k), str(nf)]
        t1 = time.time()
        r = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode == 0 and os.path.isfile(pout) and os.path.getsize(pout) > 0:
            _log(f"Poisson : profondeur {d}, {'1 fil' if nf == 1 else 'tous les fils'}, "
                 f"{time.time() - t1:.0f} s" + (f" (essai {k + 1})" if k else ""))
            import trimesh
            m = trimesh.load(pout, process=False)
            poisson.dernier = "poisson"
            return np.asarray(m.vertices, float), np.asarray(m.faces, np.int64)
        cles = ("exception", "failed", "error", "erreur")
        fin = [l for l in r.stdout.splitlines() if any(c in l.lower() for c in cles)][:3]
        suite = "nouvel essai" if k + 1 < len(essais) else "maillage de secours"
        _log(f"Poisson s'est arrêté (essai {k + 1}, profondeur {d}, {'1 fil' if nf == 1 else 'tous les fils'}, "
             f"code {r.returncode}) : {suite}")
        for l in fin:
            _log("   ", l[:200])
    vox = float(md.get("secours_voxel_m", 0.02))
    t0 = time.time()
    V, F = maillage_secours(P, N, vox / s, float(md.get("secours_soutien_min", 0.25)))  # m -> unités du modèle
    _log(f"maillage de secours (sans Poisson, voxel {vox * 100:.0f} cm) : {len(F)} faces ({time.time() - t0:.0f} s)")
    poisson.dernier = "secours"
    return V, F


# ---------------------------------------------------------------------------
# Maillage de secours (sans PoissonRecon) : distance signée aux points orientés,
# puis surface de niveau 0 par tétraèdres (numpy seul).
# ---------------------------------------------------------------------------

# 6 tétraèdres d'un cube (coins 0..7, bit 0 = x, bit 1 = y, bit 2 = z), autour de la diagonale 0-7
_TETS = np.array([[0, 1, 3, 7], [0, 3, 2, 7], [0, 2, 6, 7], [0, 6, 4, 7], [0, 4, 5, 7], [0, 5, 1, 7]])
_COINS = np.array([[i & 1, (i >> 1) & 1, (i >> 2) & 1] for i in range(8)], np.int64)


def maillage_secours(P, N, vox, poids_rel=0.25, bloc=4_000_000):
    """Surface passant par les points orientés P, N (normales vers les caméras) :
    1. un point moyen par voxel (taille vox), normale moyenne ;
    2. distance signée f(x) = n·(x - p) répandue sur les coins voisins (±1 voxel), moyennée ;
    3. surface f = 0 par tétraèdres (6 par cube), sommets soudés par arête, faces orientées
       selon le gradient de f (donc vers les caméras, comme Poisson)."""
    P = np.asarray(P, np.float64)
    N = np.asarray(N, np.float64)
    N = N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
    o = P.min(0) - 2 * vox
    dims = np.ceil((P.max(0) + 2 * vox - o) / vox).astype(np.int64) + 2
    def cle(ijk):
        return (ijk[:, 0] * dims[1] + ijk[:, 1]) * dims[2] + ijk[:, 2]
    # 1. un point par voxel
    k, inv, cnt = np.unique(cle(np.floor((P - o) / vox).astype(np.int64)), return_inverse=True,
                            return_counts=True)
    Pm = np.stack([np.bincount(inv, P[:, i]) for i in range(3)], 1) / cnt[:, None]
    Nm = np.stack([np.bincount(inv, N[:, i]) for i in range(3)], 1)
    Nm /= np.maximum(np.linalg.norm(Nm, axis=1, keepdims=True), 1e-12)
    W = np.minimum(cnt, 8).astype(np.float64)
    del P, N, inv
    # 2. distance signée aux coins voisins (coins = sommets de la grille, indices entiers)
    base = np.floor((Pm - o) / vox).astype(np.int64)
    voisins = np.array([[a, b, c] for a in (-1, 0, 1, 2) for b in (-1, 0, 1, 2) for c in (-1, 0, 1, 2)])
    cles, sf, sw = [], [], []
    pas = max(1, bloc // len(voisins))
    for i0 in range(0, len(Pm), pas):
        b, p, n, w = base[i0:i0 + pas], Pm[i0:i0 + pas], Nm[i0:i0 + pas], W[i0:i0 + pas]
        ijk = (b[:, None, :] + voisins[None]).reshape(-1, 3)
        x = o + ijk * vox
        d = x - np.repeat(p, len(voisins), 0)
        f = np.einsum("ij,ij->i", d, np.repeat(n, len(voisins), 0))
        r2 = np.einsum("ij,ij->i", d, d)
        ww = np.repeat(w, len(voisins)) * np.exp(-r2 / (2 * (1.2 * vox) ** 2))
        kk, iv = np.unique(cle(ijk), return_inverse=True)
        cles.append(kk)
        sf.append(np.bincount(iv, ww * f))
        sw.append(np.bincount(iv, ww))
    cles = np.concatenate(cles)
    kk, iv = np.unique(cles, return_inverse=True)
    sf = np.bincount(iv, np.concatenate(sf))
    sw = np.bincount(iv, np.concatenate(sw))
    del cles, iv
    # coins peu soutenus (points épars, bords) écartés : seuil relatif au soutien médian
    ok = sw >= poids_rel * np.median(sw)
    kk, F_ = kk[ok], sf[ok] / sw[ok]
    # 3. cubes dont les 8 coins sont connus et qui changent de signe
    ijk0 = np.stack([kk // (dims[1] * dims[2]), (kk // dims[2]) % dims[1], kk % dims[2]], 1)
    idx = np.empty((len(kk), 8), np.int64)
    present = np.ones(len(kk), bool)
    for c in range(8):
        kc = cle(ijk0 + _COINS[c])
        j = np.clip(np.searchsorted(kk, kc), 0, len(kk) - 1)
        hit = kk[j] == kc
        present &= hit
        idx[:, c] = j
    idx = idx[present]
    v = F_[idx]
    idx = idx[(v.min(1) < 0) & (v.max(1) > 0)]
    tets = idx[:, _TETS].reshape(-1, 4)  # indices de coins (dans kk)
    v = F_[tets]
    neg = v < 0
    nneg = neg.sum(1)
    tets, v, neg, nneg = tets[(nneg > 0) & (nneg < 4)], v[(nneg > 0) & (nneg < 4)], neg[(nneg > 0) & (nneg < 4)], nneg[(nneg > 0) & (nneg < 4)]
    pos_coin = o + np.stack([kk // (dims[1] * dims[2]), (kk // dims[2]) % dims[1], kk % dims[2]], 1) * vox
    aretes = np.array([[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]])
    # arêtes coupées de chaque tétraèdre (3 ou 4), dans un ordre qui fait un polygone
    tris_a, tris_b = [], []  # paires de coins (indices kk) pour chaque sommet de triangle
    # cas 1 ou 3 négatifs : un triangle autour du coin isolé
    for lone in range(4):
        m = ((nneg == 1) & neg[:, lone]) | ((nneg == 3) & ~neg[:, lone])
        if not m.any():
            continue
        autres = [c for c in range(4) if c != lone]
        t = tets[m]
        tris_a.append(np.stack([t[:, lone]] * 3, 1))
        tris_b.append(t[:, autres])
    # cas 2 négatifs : un quadrilatère (deux triangles)
    for a, b in [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]:
        m = (nneg == 2) & neg[:, a] & neg[:, b]
        if not m.any():
            continue
        c, d = [x for x in range(4) if x not in (a, b)]
        t = tets[m]
        quad_a = np.stack([t[:, a], t[:, a], t[:, b], t[:, b]], 1)  # a-c, a-d, b-d, b-c
        quad_b = np.stack([t[:, c], t[:, d], t[:, d], t[:, c]], 1)
        tris_a += [quad_a[:, [0, 1, 2]], quad_a[:, [0, 2, 3]]]
        tris_b += [quad_b[:, [0, 1, 2]], quad_b[:, [0, 2, 3]]]
    if not tris_a:
        raise RuntimeError("maillage de secours vide")
    A = np.concatenate(tris_a)
    B = np.concatenate(tris_b)
    lo, hi = np.minimum(A, B), np.maximum(A, B)
    ek = lo * len(kk) + hi  # clé d'arête (deux coins)
    ue, tri = np.unique(ek.ravel(), return_inverse=True)
    tri = tri.reshape(-1, 3)
    e0, e1 = ue // len(kk), ue % len(kk)
    f0, f1 = F_[e0], F_[e1]
    t = f0 / np.where(f0 - f1 == 0, 1e-12, f0 - f1)
    V = pos_coin[e0] + t[:, None] * (pos_coin[e1] - pos_coin[e0])
    # orientation : normale du triangle dans le sens du gradient (du négatif vers le positif)
    g = np.zeros((len(A), 3))
    for j in range(3):
        sa = F_[A[:, j]] < 0
        neg_pt = np.where(sa[:, None], pos_coin[A[:, j]], pos_coin[B[:, j]])
        pos_pt = np.where(sa[:, None], pos_coin[B[:, j]], pos_coin[A[:, j]])
        g += pos_pt - neg_pt
    nrm = np.cross(V[tri[:, 1]] - V[tri[:, 0]], V[tri[:, 2]] - V[tri[:, 0]])
    flip = np.einsum("ij,ij->i", nrm, g) < 0
    tri[flip] = tri[flip][:, [0, 2, 1]]
    bon = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
    return V, tri[bon].astype(np.int64)


# ---------------------------------------------------------------------------
# Moteurs externes
# ---------------------------------------------------------------------------

def _run(cmd, cwd):
    _log(" ".join(os.path.basename(c) if i == 0 else c for i, c in enumerate(cmd)))
    r = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        tail = "\n".join(r.stdout.splitlines()[-15:])
        raise RuntimeError(f"{os.path.basename(cmd[0])} a échoué :\n{tail}")


def openmvs_mesh(dense_dir, md, mask_dir, nuage_seulement=False):
    b = os.path.abspath(find_openmvs(md))
    # chemins absolus : les outils tournent dans dense/openmvs (chemins relatifs faux sinon)
    dense_dir = os.path.abspath(dense_dir)
    mask_dir = os.path.abspath(mask_dir) if mask_dir else mask_dir

    def tool(t):
        return os.path.join(b, t + (".exe" if os.path.isfile(os.path.join(b, t + ".exe")) else ""))
    w = os.path.join(dense_dir, "openmvs")
    os.makedirs(w, exist_ok=True)
    if mask_dir:  # OpenMVS : <photo>.mask.png à côté des images, 0 = ignoré
        for p in glob.glob(os.path.join(mask_dir, "*.png")):
            name = os.path.basename(p)[:-4]
            stem = os.path.splitext(name)[0]
            m = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
            cv2.imwrite(os.path.join(dense_dir, "images", stem + ".mask.png"), np.where(m > 127, 255, 0).astype(np.uint8))
    _run([tool("InterfaceCOLMAP"), "-i", dense_dir, "-o", os.path.join(w, "scene.mvs"),
          "--image-folder", os.path.join(dense_dir, "images")], w)
    cmd = [tool("DensifyPointCloud"), "scene.mvs", "-o", "dense.mvs",
           "--resolution-level", str(md["openmvs_niveau_resolution"]),
           "--max-resolution", str(md["stereo_px"])]
    if mask_dir:
        cmd += ["--ignore-mask-label", "0"]
    cmd += ["--estimate-normals", "1"]  # normales dans dense.ply : Poisson qui bouche les trous
    cmd += [str(a) for a in md.get("openmvs_densifier_options", [])]
    _run(cmd, w)
    if nuage_seulement:   # moteur combiné : seul le nuage dense sert
        return None
    _run([tool("ReconstructMesh"), "dense.mvs", "-o", "mesh.mvs", "--export-type", "ply"]
         + [str(a) for a in md.get("openmvs_maillage_options", [])], w)
    _log("OpenMVS : " + ", ".join(sorted(f for f in os.listdir(w) if f.endswith((".ply", ".mvs")))))
    if md["openmvs_affiner"]:
        _run([tool("RefineMesh"), "dense.mvs", "-m", "mesh.ply", "-o", "refined.mvs",
              "--resolution-level", str(md["openmvs_niveau_resolution"]), "--export-type", "ply"], w)
        mp = os.path.join(w, "refined.ply")
    else:
        mp = os.path.join(w, "mesh.ply")
    import trimesh
    m = trimesh.load(mp, process=False)
    return np.asarray(m.vertices, float), np.asarray(m.faces, np.int64)


def realityscan_mesh(dense_dir, urec, md, s):
    """Maillage par RealityScan, sur les photos redressées et les poses de notre alignement
    (import COLMAP : le maillage sort dans notre repère, échelle et mires comprises).
    Renvoie (V, F) dans le repère COLMAP. Lève RuntimeError si RealityScan échoue ou si le
    maillage n'est pas dans notre repère (il aurait réaligné les photos de lui-même)."""
    exe = find_realityscan(md)
    dense_dir = os.path.abspath(dense_dir)
    w = os.path.join(dense_dir, "realityscan")
    shutil.rmtree(w, ignore_errors=True)
    txt = os.path.join(w, "colmap")
    os.makedirs(txt)
    urec.write_text(txt)   # cameras.txt, images.txt, points3D.txt (PINHOLE, photos redressées)
    sortie = os.path.join(w, "maillage.ply")
    qualite = str(md.get("realityscan_qualite", "haute"))
    cmd = [exe, "-headless", "-silent", "-set", "appQuitOnError=true", "-newScene",
           "-addFolder", os.path.join(dense_dir, "images"),
           "-importColmap", os.path.join(txt, "cameras.txt")]
    cmd += ["-setReconstructionRegionAuto",
            "-calculateHighModel" if qualite == "haute" else "-calculateNormalModel"]
    tri = int(md.get("realityscan_triangles", 0) or 0)
    if tri > 0:
        cmd += ["-simplify", str(tri)]
    cmd += ["-exportSelectedModel", sortie, "-save", os.path.join(w, "projet.rsproj"), "-quit"]
    _log("RealityScan " + " ".join(cmd[1:]))
    t0 = time.time()
    r = subprocess.run(cmd, cwd=w, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       errors="replace")
    _log(f"RealityScan : code {r.returncode} en {time.time() - t0:.0f} s")
    if not os.path.isfile(sortie):
        fin = "\n".join((r.stdout or "").splitlines()[-15:])
        raise RuntimeError(f"RealityScan n'a pas exporté de maillage (code {r.returncode})\n{fin}")
    import trimesh
    m = trimesh.load(sortie, force="mesh", process=False)
    V, F = np.asarray(m.vertices, float), np.asarray(m.faces, np.int64)
    if len(F) < 100:
        raise RuntimeError(f"RealityScan : maillage vide ({len(F)} faces)")
    # contrôle du repère : les points de notre alignement doivent toucher le maillage
    P = np.array([p.xyz for p in urec.points3D.values()], float)
    if len(P):
        Vs = V[:: max(1, len(V) // 3_000_000)]
        ok = float(pres_des_points(P[:: max(1, len(P) // 50_000)], Vs, 0.075 / s).mean() * 100)
        _log(f"RealityScan : {len(F)} faces, {ok:.0f} % des points de l'alignement sur le maillage")
        if ok < float(md.get("realityscan_repere_min_pct", 25.0)):
            raise RuntimeError(f"RealityScan : maillage hors de notre repère ({ok:.0f} % des points "
                               "de l'alignement à moins de 15 cm)")
    return V, F


def _paires_acmmp(urec, ids, n_vues, n_points=30_000, theta0=5.0):
    """Voisines de chaque photo pour ACMMP (pair.txt), score de MVSNet : points communs pondérés
    par l'angle de triangulation (meilleur vers theta0 degrés)."""
    C = {}
    for iid in ids:
        pose = urec.images[iid].cam_from_world
        pose = pose() if callable(pose) else pose
        R, t = np.array(pose.rotation.matrix()), np.array(pose.translation)
        C[iid] = -R.T @ t
    pts = list(urec.points3D.items())
    if len(pts) > n_points:
        pts = [pts[i] for i in np.random.default_rng(0).choice(len(pts), n_points, replace=False)]
    score = {}
    for _, p in pts:
        vus = sorted({e.image_id for e in p.track.elements if e.image_id in C})
        X = np.asarray(p.xyz, float)
        for a in range(len(vus)):
            for b in range(a + 1, len(vus)):
                u, v = C[vus[a]] - X, C[vus[b]] - X
                cos = float(u @ v / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-12))
                th = np.degrees(np.arccos(np.clip(cos, -1, 1)))
                sg = 1.0 if th <= theta0 else 10.0
                w = float(np.exp(-(th - theta0) ** 2 / (2 * sg * sg)))
                k = (vus[a], vus[b])
                score[k] = score.get(k, 0.0) + w
    voisins = {i: [] for i in ids}
    for (a, b), w in score.items():
        voisins[a].append((w, b))
        voisins[b].append((w, a))
    return {i: sorted(v, reverse=True)[:n_vues] for i, v in voisins.items()}


def acmmp_points(dense_dir, urec, md):
    """Stéréo multi-vues ACMMP (Xu et al., TPAMI 2022 : cohérence géométrique multi-échelle et
    a priori de plans pour les surfaces unies) sur les photos redressées et nos poses. Renvoie
    (P, N, C) dans le repère COLMAP."""
    exe = find_acmmp(md)
    dense_dir = os.path.abspath(dense_dir)
    w = os.path.join(dense_dir, "acmmp")
    shutil.rmtree(w, ignore_errors=True)
    os.makedirs(os.path.join(w, "images"))
    os.makedirs(os.path.join(w, "cams"))
    ids = sorted(urec.images)
    num = {iid: k for k, iid in enumerate(ids)}
    for iid in ids:
        img = urec.images[iid]
        cam = urec.cameras[img.camera_id]
        pose = img.cam_from_world
        pose = pose() if callable(pose) else pose
        R, t = np.array(pose.rotation.matrix()), np.array(pose.translation)
        src = os.path.join(dense_dir, "images", img.name)
        dst = os.path.join(w, "images", f"{num[iid]:08d}.jpg")
        if img.name.lower().endswith((".jpg", ".jpeg")):
            shutil.copyfile(src, dst)
        else:
            cv2.imwrite(dst, cv2.imread(src, cv2.IMREAD_COLOR), [cv2.IMWRITE_JPEG_QUALITY, 95])
        prm = np.array(cam.params, float)   # PINHOLE : fx fy cx cy
        fx, fy = prm[0], prm[1] if len(prm) >= 4 else prm[0]
        cx, cy = prm[-2], prm[-1]
        z = [float((np.asarray(urec.points3D[p.point3D_id].xyz) @ R.T + t)[2])
             for p in img.points2D if p.has_point3D()]
        z = np.array([v for v in z if v > 0]) if z else np.array([])
        if len(z) >= 10:
            dmin, dmax = float(np.percentile(z, 1)) * 0.75, float(np.percentile(z, 99)) * 1.25
        else:
            dmin, dmax = 0.1, 100.0
        with open(os.path.join(w, "cams", f"{num[iid]:08d}_cam.txt"), "w", encoding="ascii") as f:
            f.write("extrinsic\n")
            for i in range(3):
                f.write(" ".join(f"{v:.10g}" for v in (*R[i], t[i])) + "\n")
            f.write("0 0 0 1\n\nintrinsic\n")
            f.write(f"{fx:.10g} 0 {cx:.10g}\n0 {fy:.10g} {cy:.10g}\n0 0 1\n\n")
            f.write(f"{dmin:.10g} {(dmax - dmin) / 192:.10g} 192 {dmax:.10g}\n")
    vois = _paires_acmmp(urec, ids, int(md.get("acmmp_vues", 10)))
    with open(os.path.join(w, "pair.txt"), "w", encoding="ascii") as f:
        f.write(f"{len(ids)}\n")
        for iid in ids:
            v = vois[iid]
            f.write(f"{num[iid]}\n{len(v)}" + "".join(f" {num[b]} {s:.4f}" for s, b in v) + "\n")
    _log(f"ACMMP : {len(ids)} photos")
    t0 = time.time()
    _run([exe, w], w)
    _log(f"ACMMP : {time.time() - t0:.0f} s")
    out = os.path.join(w, "ACMMP", "ACMMP_model.ply")
    if not os.path.isfile(out):
        raise RuntimeError("ACMMP n'a pas écrit de nuage (ACMMP/ACMMP_model.ply)")
    d = read_ply_vertices(out)
    P = np.column_stack([d["x"], d["y"], d["z"]]).astype(float)
    N = np.column_stack([d["nx"], d["ny"], d["nz"]]).astype(float)
    Cc = np.column_stack([d["red"], d["green"], d["blue"]]).astype(np.uint8)
    ok = np.isfinite(P).all(1) & np.isfinite(N).all(1)
    _log(f"ACMMP : {int(ok.sum())} points")
    if ok.sum() < 1000:
        raise RuntimeError(f"ACMMP : trop peu de points ({int(ok.sum())})")
    return P[ok], N[ok], Cc[ok]


# ---------------------------------------------------------------------------
# Moteur combiné : chaque moteur là où il est fort
# ---------------------------------------------------------------------------

MOTEURS_SURS = ("openmvs", "acmmp", "colmap", "realityscan")


def _points_maillage(V, F, n):
    import trimesh
    m = trimesh.Trimesh(V, F, process=False)
    P, fi = trimesh.sample.sample_surface(m, n, seed=0)
    return np.asarray(P, float), np.asarray(m.face_normals[fi], float), np.full((len(P), 3), 128, np.uint8)


def combiner_nuages(sources, cams, md, s):
    """Fusion de nuages de plusieurs moteurs. sources : [(nom, P, N, C)] en repère COLMAP.
    Les moteurs « sûrs » (précis : OpenMVS, ACMMP, COLMAP, RealityScan) sont tous gardés. Les
    points des autres (stéréo intégrée : plus complète, moins précise) ne sont gardés que s'ils ne
    contredisent pas les moteurs sûrs : un point vu par une photo DEVANT une surface que les
    moteurs sûrs y voient est dans le vide (cohérence d'espace libre) et part. Là où aucun moteur
    sûr n'a rien vu (murs unis, recoins), ils comblent. Renvoie (P, N, C, stats)."""
    surs = set(md.get("combiner_surs") or MOTEURS_SURS)
    S = [x for x in sources if x[0] in surs]
    U = [x for x in sources if x[0] not in surs]
    stats = {f"points_{nom}": int(len(P)) for nom, P, _, _ in sources}
    if not S or not U:
        P = np.concatenate([x[1] for x in sources])
        return P, np.concatenate([x[2] for x in sources]), np.concatenate([x[3] for x in sources]), stats
    PS = np.concatenate([x[1] for x in S])
    tol_rel = float(md.get("combiner_tolerance_rel", 0.02))
    marge = float(md.get("combiner_marge_m", 0.03)) / s
    nmin = int(md.get("combiner_conflits_min", 2))
    px = int(md.get("combiner_px", 640))
    cs = list(cams.values()) if isinstance(cams, dict) else list(cams)
    if len(cs) > int(md.get("combiner_photos_max", 200)):
        cs = [cs[i] for i in np.linspace(0, len(cs) - 1, int(md.get("combiner_photos_max", 200))).astype(int)]
    gardes = []
    for nom, PU, NU, CU in U:
        conflits = np.zeros(len(PU), np.int16)
        for c in cs:
            k = px / max(c.w, c.h)
            cc = c.scaled(k) if k < 1 else c
            D = _splat_depth(cc, PS @ cc.R.T + cc.t)
            D[D <= 0] = np.inf
            D = cv2.erode(D, np.ones((5, 5), np.uint8))   # bouche les trous entre points projetés
            u, v, z = cc.project(PU)
            ui, vi = np.round(u).astype(np.int64), np.round(v).astype(np.int64)
            ins = (z > 1e-6) & (ui >= 0) & (vi >= 0) & (ui < cc.w) & (vi < cc.h)
            ii = np.flatnonzero(ins)
            ds = D[vi[ii], ui[ii]]
            devant = np.isfinite(ds) & (z[ii] < ds * (1 - tol_rel) - marge)
            conflits[ii[devant]] += 1
        ok = conflits < nmin
        r = float(md.get("combiner_rayon_m", 0) or 0)
        if r > 0:   # seulement dans les trous des moteurs sûrs : pas de doublon moins précis
            ok &= ~pres_des_points(PU, PS, r / s / 2)   # numpy seul (exécutables sans scipy)
        stats[f"points_{nom}_gardes"] = int(ok.sum())
        _log(f"moteur combiné : {nom} {int(ok.sum())} / {len(PU)} points gardés (les autres contredisent "
             "les moteurs sûrs)")
        gardes.append((PU[ok], NU[ok], CU[ok]))
    P = np.concatenate([PS] + [g[0] for g in gardes])
    N = np.concatenate([x[2] for x in S] + [g[1] for g in gardes])
    C = np.concatenate([x[3] for x in S] + [g[2] for g in gardes])
    return P, N, C, stats


def nuages_combines(cfg, md, dense_dir, urec, pcams, mask_dir, s):
    """Nuages de chaque moteur de modele_detaille.combiner disponible sur cette machine, puis
    combinaison (combiner_nuages). Un moteur absent ou en échec est sauté (noté)."""
    sources, stats = [], {}
    for nom in md.get("combiner") or ["openmvs", "integre"]:
        t0 = time.time()
        try:
            if nom == "openmvs":
                if not find_openmvs(md):
                    stats["openmvs"] = "absent"
                    continue
                openmvs_mesh(dense_dir, md, mask_dir, nuage_seulement=True)
                dp = openmvs_points(os.path.abspath(dense_dir))
                if dp is None:
                    raise RuntimeError("pas de nuage dense")
                sources.append(("openmvs",) + tuple(dp))
            elif nom == "integre":
                acc = VoxelAccumulator(md["voxel_m"] / s)
                maps, small = integrated_depths(dense_dir, urec, pcams, md, mask_dir)
                src = os.path.join(dense_dir, "stereo_px")
                src = src if os.path.isdir(src) else dense_dir
                conf = getattr(integrated_depths, "accords", None) if md.get("paires_concordantes_confirment") else None
                fuse(maps, small, src, md, acc, confirmes=conf)
                del maps
                P, N, C, _ = acc.result()
                sources.append(("integre", P, N, C))
            elif nom == "colmap":
                if not colmap_cuda(cfg):
                    stats["colmap"] = "absent"
                    continue
                sources.append(("colmap",) + tuple(colmap_points(dense_dir, cfg)))
            elif nom == "acmmp":
                if not (find_acmmp(md) and _carte_nvidia()):
                    stats["acmmp"] = "absent"
                    continue
                sources.append(("acmmp",) + tuple(acmmp_points(dense_dir, urec, md)))
            elif nom == "realityscan":
                if not find_realityscan(md):
                    stats["realityscan"] = "absent"
                    continue
                V, F = realityscan_mesh(dense_dir, urec, md, s)
                sources.append(("realityscan",) + _points_maillage(V, F, int(md.get("combiner_points_maillage", 3_000_000))))
            else:
                stats[nom] = "inconnu"
                continue
            _log(f"moteur combiné : {nom} {len(sources[-1][1])} points en {time.time() - t0:.0f} s")
        except Exception as e:  # noqa: BLE001 — un moteur en échec n'arrête pas les autres
            stats[nom] = "échec : " + str(e).splitlines()[0][:150]
            _log(f"moteur combiné : {nom} en échec ({stats[nom]})")
    if not sources:
        raise RuntimeError("moteur combiné : aucun moteur n'a donné de points")
    P, N, C, st = combiner_nuages(sources, pcams, md, s)
    stats.update(st)
    stats["moteurs_combines"] = "+".join(x[0] for x in sources)
    return (P, N, C), stats


_PLY_T = {"float": "f4", "float32": "f4", "double": "f8", "float64": "f8", "uchar": "u1", "uint8": "u1",
          "char": "i1", "int8": "i1", "ushort": "u2", "uint16": "u2", "short": "i2", "int16": "i2",
          "uint": "u4", "uint32": "u4", "int": "i4", "int32": "i4"}


def read_ply_vertices(path):
    """Sommets d'un PLY binaire, propriétés scalaires seulement ; les listes (vues et poids des
    points d'OpenMVS) sont sautées. Renvoie {nom: tableau}."""
    with open(path, "rb") as f:
        head = []
        while True:
            line = f.readline().decode("ascii", "replace").strip()
            head.append(line)
            if line == "end_header" or not line:
                break
        buf = f.read()
    fmt, n, props, elem = "binary_little_endian", 0, [], None
    for line in head:
        t = line.split()
        if not t:
            continue
        if t[0] == "format":
            fmt = t[1]
        elif t[0] == "element":
            elem = t[1]
            if elem == "vertex":
                n = int(t[2])
        elif t[0] == "property" and elem == "vertex":
            props.append(("list", _PLY_T[t[2]], _PLY_T[t[3]], t[4]) if t[1] == "list" else ("s", _PLY_T[t[1]], t[2]))
    if fmt == "ascii":
        raise ValueError("PLY texte non pris en charge")
    bo = "<" if fmt == "binary_little_endian" else ">"
    if not any(p[0] == "list" for p in props):
        dt = np.dtype([(p[2], bo + p[1]) for p in props])
        data = np.frombuffer(buf, dtype=dt, count=n)
        return {k: data[k] for k in dt.names}
    # avec des listes : décalage de chaque sommet, propriété par propriété (vectorisé par
    # blocs de propriétés scalaires consécutives)
    off = np.zeros(n, np.int64)
    out = {}
    raw = np.frombuffer(buf, np.uint8)
    # longueur de chaque enregistrement calculée en parcourant les sommets (listes variables)
    import struct
    pos = 0
    starts = np.empty(n, np.int64)
    pieces = []
    for p in props:
        if p[0] == "s":
            pieces.append(("s", np.dtype(p[1]).itemsize))
        else:
            pieces.append(("l", np.dtype(p[1]).itemsize, struct.Struct(bo + {"u1": "B", "i1": "b", "u2": "H", "i2": "h", "u4": "I", "i4": "i"}[p[1]]), np.dtype(p[2]).itemsize))
    for i in range(n):
        starts[i] = pos
        for pc in pieces:
            if pc[0] == "s":
                pos += pc[1]
            else:
                k = pc[2].unpack_from(buf, pos)[0]
                pos += pc[1] + k * pc[3]
    off = starts.copy()
    for p, pc in zip(props, pieces):
        if p[0] == "s":
            sz = pc[1]
            idx = off[:, None] + np.arange(sz)
            out[p[2]] = raw[idx].copy().view(bo + p[1]).reshape(n)
            off = off + sz
        else:
            cnt = raw[off[:, None] + np.arange(pc[1])].copy().view(bo + p[1]).reshape(n).astype(np.int64)
            off = off + pc[1] + cnt * pc[3]
    return out


def openmvs_points(dense_dir):
    """Nuage dense d'OpenMVS (dense.ply : x y z, normales, couleurs, vues) ; None s'il manque."""
    p = os.path.join(dense_dir, "openmvs", "dense.ply")
    if not os.path.isfile(p):
        return None
    try:
        data = read_ply_vertices(p)
    except Exception as e:  # noqa: BLE001
        _log(f"OpenMVS : nuage dense illisible ({e})")
        return None
    P = np.column_stack([data["x"], data["y"], data["z"]]).astype(float)
    n = len(P)
    N = (np.column_stack([data["nx"], data["ny"], data["nz"]]).astype(float)
         if "nx" in data else np.zeros_like(P))
    C = (np.column_stack([data["red"], data["green"], data["blue"]]).astype(np.uint8)
         if "red" in data else np.full((n, 3), 128, np.uint8))
    _log(f"OpenMVS : {n} points denses ({', '.join(data)})")
    return P, N, C


def points_sur_faces(V, F, pas):
    """Points répartis sur les faces (au moins un tous les pas environ), sommets compris."""
    A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    cote = np.maximum(np.linalg.norm(B - A, axis=1), np.linalg.norm(C - A, axis=1))
    cote = np.maximum(cote, np.linalg.norm(C - B, axis=1))
    k = np.clip(np.ceil(cote / pas).astype(np.int64), 1, 64)
    out = [V[np.unique(F)]]
    for kk in np.unique(k[k > 1]):
        sel = k == kk
        i, j = np.meshgrid(np.arange(kk + 1), np.arange(kk + 1), indexing="ij")
        m = (i + j) <= kk
        u, v = (i[m] / kk)[:, None], (j[m] / kk)[:, None]          # barycentriques
        a, b, c = A[sel][:, None], B[sel][:, None], C[sel][:, None]
        out.append((a + u.T[..., None] * (b - a) + v.T[..., None] * (c - a)).reshape(-1, 3))
    return np.concatenate(out)


def combler_trous(V, F, Vp, Fp, md, s):
    """Trous du maillage mesuré (OpenMVS) bouchés par les faces de Poisson qui les recouvrent :
    seules les faces de Poisson loin du maillage mesuré, groupées en morceaux qui touchent ce
    maillage (trou entre des bords mesurés) et pas trop grands, sont ajoutées. Les morceaux
    isolés (surface inventée en l'air) sont écartés. Retourne V, F, aire ajoutée (m²), nombre
    de faces de départ (les faces ajoutées sont à la fin)."""
    d = float(md.get("combler_trous_ecart_m", 0.03)) / s
    if not len(Fp) or not len(F):
        return V, F, 0.0, len(F)
    pres = pres_des_points(Vp, points_sur_faces(V, F, d), d)   # sommets de Poisson sur le maillage mesuré
    loin = ~pres[Fp].all(axis=1)                          # faces au moins en partie dans un trou
    if not loin.any():
        return V, F, 0.0, len(F)
    # morceaux connexes des faces « trou » ; un morceau qui touche un sommet sur le maillage
    # mesuré borde une surface mesurée
    Ft = Fp[loin]
    comp = components(Ft, len(Vp))
    lab = comp[Ft[:, 0]]
    bord = pres[Ft].any(axis=1)
    aires = np.linalg.norm(np.cross(Vp[Ft[:, 1]] - Vp[Ft[:, 0]], Vp[Ft[:, 2]] - Vp[Ft[:, 0]]), axis=1) / 2 * s * s
    u, inv = np.unique(lab, return_inverse=True)
    a_c = np.bincount(inv, weights=aires, minlength=len(u))
    b_c = np.bincount(inv, weights=bord.astype(float), minlength=len(u)) > 0
    amax = float(md.get("combler_trous_max_m2", 6.0))
    garder = (b_c & (a_c <= amax))[inv]
    Ft = Ft[garder]
    if not len(Ft):
        return V, F, 0.0, len(F)
    used, Fl = np.unique(Ft, return_inverse=True)
    Fl = Fl.reshape(-1, 3)
    n0 = len(F)
    V2 = np.concatenate([V, Vp[used]])
    F2 = np.concatenate([F, Fl + len(V)])
    return V2, F2, float(aires[garder].sum()), n0


def read_ply_points(path):
    """Nuage PLY binaire de COLMAP (x y z nx ny nz red green blue)."""
    with open(path, "rb") as f:
        n, props = 0, []
        while True:
            line = f.readline().decode("ascii", "replace").strip()
            if line.startswith("element vertex"):
                n = int(line.split()[-1])
            elif line.startswith("property"):
                _, t, name = line.split()
                props.append((name, {"float": "<f4", "double": "<f8", "uchar": "u1", "int": "<i4"}[t]))
            elif line == "end_header":
                break
        data = np.frombuffer(f.read(n * np.dtype(props).itemsize), dtype=props, count=n)
    P = np.column_stack([data["x"], data["y"], data["z"]]).astype(float)
    N = np.column_stack([data["nx"], data["ny"], data["nz"]]).astype(float)
    C = np.column_stack([data["red"], data["green"], data["blue"]]).astype(np.uint8)
    return P, N, C


def colmap_points(dense_dir, cfg):
    """PatchMatch multi-vues + fusion de COLMAP, sur la carte NVIDIA."""
    md = cfg["modele_detaille"]
    kind, exe = colmap_cuda(cfg, quiet=False)
    out = os.path.join(dense_dir, "fused.ply")
    if kind == "exe":
        from . import colmap_exe as cmx
        gpu = str(cfg["alignement"].get("gpu_index", 0))
        cmx.lancer(exe, "patch_match_stereo", [
            "--workspace_path", dense_dir, "--workspace_format", "COLMAP",
            "--PatchMatchStereo.max_image_size", int(md["stereo_px"]),
            "--PatchMatchStereo.geom_consistency", "true", "--PatchMatchStereo.gpu_index", gpu], _log)
        cmx.lancer(exe, "stereo_fusion", [
            "--workspace_path", dense_dir, "--workspace_format", "COLMAP", "--input_type", "geometric",
            "--output_type", "PLY", "--output_path", out,
            "--StereoFusion.min_num_pixels", int(md["vues_coherentes_min"]) + 1], _log)
    else:
        pmo = pycolmap.PatchMatchOptions()
        pmo.max_image_size = int(md["stereo_px"])
        pmo.geom_consistency = True
        pycolmap.patch_match_stereo(dense_dir, options=pmo)
        fo = pycolmap.StereoFusionOptions()
        fo.min_num_pixels = int(md["vues_coherentes_min"]) + 1
        pycolmap.stereo_fusion(out, dense_dir, options=fo, output_type="PLY")
    return read_ply_points(out)


# ---------------------------------------------------------------------------
# Nettoyage en repère salle
# ---------------------------------------------------------------------------

def components(F, nv):
    """Numéro de composante connexe de chaque sommet (union-find vectorisé)."""
    parent = np.arange(nv)
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]]])
    while True:
        ra, rb = parent[e[:, 0]], parent[e[:, 1]]
        diff = ra != rb
        if not diff.any():
            break
        lo, hi = np.minimum(ra[diff], rb[diff]), np.maximum(ra[diff], rb[diff])
        np.minimum.at(parent, hi, lo)
        while True:
            nxt = parent[parent]
            if np.array_equal(nxt, parent):
                break
            parent = nxt
    return parent


def pres_des_points(V, P, d):
    """Sommets V à moins d'environ d de l'un des points P (grille de pas d, cellules voisines
    comprises : distance réelle entre d et 2√3·d au plus). numpy seul (pas de scipy dans les
    exécutables)."""
    o = np.minimum(V.min(0), P.min(0)) - 2 * d

    def cles(Q):
        ijk = np.floor((Q - o) / d).astype(np.int64)
        return ijk

    ijk = np.unique(cles(P), axis=0)
    m = ijk.max(0) + 3
    occ = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                q = ijk + (dx, dy, dz)
                occ.append((q[:, 0] * m[1] + q[:, 1]) * m[2] + q[:, 2])
    occ = np.unique(np.concatenate(occ))
    q = cles(V)
    ok = np.all((q >= 0) & (q < m), axis=1)
    k = (q[:, 0] * m[1] + q[:, 1]) * m[2] + q[:, 2]
    i = np.clip(np.searchsorted(occ, k), 0, len(occ) - 1)
    return ok & (occ[i] == k)


def rogner_loin_des_points(V, F, P, d):
    """Retire les faces dont un sommet est loin des points denses : surfaces inventées par
    Poisson (bouchage de trous, bulles derrière les murs)."""
    if d <= 0 or P is None or not len(P) or not len(F):
        return F
    pres = pres_des_points(V, P, d)
    return F[pres[F].all(axis=1)]


def combler_plans(planes, P, md):
    """Trous des grands plans (mur blanc, plafond uni : la stéréo n'y trouve rien) : sur chaque
    plan, grille des points denses posés dessus, fermeture morphologique puis remplissage des
    trous ENTIÈREMENT entourés de surface mesurée. Renvoie (V, F) des carreaux ajoutés."""
    cel = float(md.get("combler_cellule_m", 0.05))
    r = max(1, int(round(float(md.get("combler_fermeture_m", 0.3)) / cel)))
    tol = float(md["plans_tolerance_m"])
    Vs, Fs, nv = [], [], 0
    for n, d, a in planes:
        if a < float(md.get("combler_plan_min_m2", 1.0)):
            continue
        n = np.asarray(n, float)
        sel = np.abs(P @ n - d) < tol
        if sel.sum() < 200:
            continue
        u = np.cross(n, [0, 0, 1.0] if abs(n[2]) < 0.9 else [1.0, 0, 0])
        u /= np.linalg.norm(u)
        v = np.cross(n, u)
        Q = P[sel]
        q = np.stack([Q @ u, Q @ v], 1)
        o = q.min(0) - (r + 2) * cel
        ij = np.floor((q - o) / cel).astype(np.int64)
        H, W = ij.max(0) + r + 3
        if H * W > 25_000_000:
            continue
        occ = np.zeros((int(W), int(H)), np.uint8)
        occ[ij[:, 1], ij[:, 0]] = 1
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        ferme = cv2.morphologyEx(occ, cv2.MORPH_CLOSE, k)
        # trous fermés : ce qui n'est pas relié au bord de la grille par des cellules vides
        dehors = (1 - ferme).astype(np.uint8)
        masque = np.zeros((dehors.shape[0] + 2, dehors.shape[1] + 2), np.uint8)
        cv2.floodFill(dehors, masque, (0, 0), 2)
        plein = (dehors != 2)
        neuf = plein & (cv2.dilate(occ, np.ones((3, 3), np.uint8)) == 0)
        yy, xx = np.nonzero(neuf)
        # pas plus de surface devinée que de surface mesurée sur ce plan
        if not len(xx) or len(xx) > float(md.get("combler_max_rel", 1.0)) * occ.sum():
            continue
        c0 = o[None] + np.stack([xx, yy], 1) * cel
        coins = [c0, c0 + [cel, 0], c0 + [cel, cel], c0 + [0, cel]]
        m = len(xx)
        Vp = np.concatenate([c[:, :1] * u + c[:, 1:] * v + d * n for c in coins])
        i = np.arange(m) + nv
        Fs.append(np.concatenate([np.stack([i, i + m, i + 2 * m], 1), np.stack([i, i + 2 * m, i + 3 * m], 1)]))
        Vs.append(Vp)
        nv += 4 * m
    if not Vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    return np.concatenate(Vs), np.concatenate(Fs)


def combler_plans_ar(plans, V, F, md):
    """Murs unis complétés par les plans d'ARKit (contour mesuré par l'iPhone) : dans chaque
    contour, les carreaux où le maillage n'a rien sont ajoutés à plat. Le plan est recalé sur le
    maillage proche s'il y en a assez (ARKit est à quelques cm près). Renvoie (V, F, aire m²)."""
    cel = float(md.get("plans_ar_cellule_m", 0.05))
    tol = float(md.get("plans_ar_ecart_m", 0.10))
    S = points_sur_faces(V, F, cel / 2) if len(F) else np.zeros((0, 3))
    Vs, Fs, nv, aire = [], [], 0, 0.0
    for n, Pc, _cl, _al in plans:
        d0 = float(np.median(Pc @ n))
        near = S[np.abs(S @ n - d0) < tol]
        u = np.cross(n, [0, 0, 1.0] if abs(n[2]) < 0.9 else [1.0, 0, 0])
        u /= np.linalg.norm(u)
        v = np.cross(n, u)
        q = np.stack([Pc @ u, Pc @ v], 1)
        o = q.min(0) - 2 * cel
        W, H = (np.ceil((q.max(0) - o) / cel).astype(int) + 3)
        if W * H > 25_000_000:
            continue
        poly = np.zeros((H, W), np.uint8)
        cv2.fillPoly(poly, [np.round((q - o) / cel).astype(np.int32)], 1)
        dans = np.zeros((H, W), bool)
        d = d0
        if len(near):
            qn = np.stack([near @ u, near @ v], 1)
            ij = np.floor((qn - o) / cel).astype(int)
            ok = (ij[:, 0] >= 0) & (ij[:, 0] < W) & (ij[:, 1] >= 0) & (ij[:, 1] < H)
            ij, nr = ij[ok], near[ok]
            inside = poly[ij[:, 1], ij[:, 0]] > 0
            if inside.sum() >= int(md.get("plans_ar_points_recalage", 500)):
                d = float(np.median(nr[inside] @ n))     # recalé sur la surface mesurée
            dans[ij[:, 1], ij[:, 0]] = True
        occ = cv2.dilate(dans.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        neuf = (poly > 0) & ~occ
        yy, xx = np.nonzero(neuf)
        if not len(xx):
            continue
        c0 = o[None] + np.stack([xx, yy], 1) * cel
        coins = [c0, c0 + [cel, 0], c0 + [cel, cel], c0 + [0, cel]]
        m = len(xx)
        Vs.append(np.concatenate([c[:, :1] * u + c[:, 1:] * v + d * n for c in coins]))
        i = np.arange(m) + nv
        Fs.append(np.concatenate([np.stack([i, i + m, i + 2 * m], 1), np.stack([i, i + 2 * m, i + 3 * m], 1)]))
        nv += 4 * m
        aire += m * cel * cel
    if not Vs:
        return V, F, 0.0
    return np.concatenate([V, np.concatenate(Vs)]), np.concatenate([F, np.concatenate(Fs) + len(V)]), aire


def clean_mesh(V, F, box_lo, box_hi, min_part):
    """Garde les faces dans la boîte de la salle (+ marge) et les morceaux assez grands."""
    inside = np.all((V >= box_lo) & (V <= box_hi), axis=1)
    F = F[inside[F].all(axis=1)]
    lab = components(F, len(V))[F[:, 0]]
    area = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1) / 2
    u, inv = np.unique(lab, return_inverse=True)
    part_area = np.bincount(inv.reshape(-1), area, len(u))
    F = F[part_area[inv.reshape(-1)] >= min_part]
    used = np.unique(F)
    remap = np.full(len(V), -1)
    remap[used] = np.arange(len(used))
    return V[used], remap[F]


def find_planes(V, F, md, rng, sample=200_000):
    """Plans dominants (RANSAC sur un échantillon de faces tiré selon l'aire)."""
    tri = V[F]
    ctr = tri.mean(1)
    nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area = np.linalg.norm(nrm, axis=1) / 2
    nrm = nrm / np.maximum(2 * area[:, None], 1e-12)
    tol = md["plans_tolerance_m"]
    cos_ok = np.cos(np.radians(md["plans_angle_deg"]))
    total = area.sum()
    # échantillon : chaque face tirée représente total / sample m²
    idx_s = rng.choice(len(F), size=min(sample, len(F)), p=area / total)
    cs, ns = ctr[idx_s], nrm[idx_s]
    unit = total / len(idx_s)
    free_s = np.ones(len(idx_s), bool)
    planes = []
    for _ in range(md["plans_max"]):
        cand = np.flatnonzero(free_s)
        if len(cand) < 50:
            break
        best = None
        for k in rng.choice(cand, size=min(200, len(cand)), replace=False):
            n0 = ns[k]
            d0 = n0 @ cs[k]
            inl = free_s & (np.abs(cs @ n0 - d0) < tol) & (np.abs(ns @ n0) > cos_ok)
            c = int(inl.sum())
            if best is None or c > best[0]:
                best = (c, n0, inl)
        c, n0, inl = best
        if c * unit < md["plans_surface_min_m2"]:
            break
        Q = cs[inl]
        cm = Q.mean(0)
        _, _, vt = np.linalg.svd(Q - cm, full_matrices=False)
        n1 = vt[2] if vt[2] @ n0 > 0 else -vt[2]
        # axes de la salle : plans quasi verticaux / horizontaux rendus exacts
        for ax in np.eye(3):
            if abs(n1 @ ax) > np.cos(np.radians(md["plans_redresser_axes_deg"])):
                n1 = ax * np.sign(n1 @ ax)
        d1 = n1 @ cm
        inl = free_s & (np.abs(cs @ n1 - d1) < tol) & (np.abs(ns @ n1) > cos_ok)
        planes.append((n1, float(d1), float(inl.sum() * unit)))
        free_s &= ~inl
    return planes


def snap_to_planes(V, F, planes, md):
    """Projette les sommets proches d'un plan (ou de l'intersection de 2-3 plans) dessus."""
    if not planes:
        return V, 0
    tri = V[F]
    fn = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    vn = np.zeros_like(V)
    for k in range(3):
        np.add.at(vn, F[:, k], fn)
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
    Nm = np.array([p[0] for p in planes])
    Dm = np.array([p[1] for p in planes])
    dist = np.abs(V @ Nm.T - Dm)
    near = (dist < md["plans_tolerance_m"]) & (np.abs(vn @ Nm.T) > 0.5)
    cnt = near.sum(1)
    V2 = V.copy()
    # les 3 plans les plus proches parmi les plans retenus, par sommet
    dsort = np.where(near, dist, np.inf)
    order = np.argsort(dsort, axis=1)[:, :3]
    for k in (1, 2, 3):
        ids = np.flatnonzero(np.minimum(cnt, 3) == k)
        if not len(ids):
            continue
        J = order[ids, :k]
        A = Nm[J]                       # (m, k, 3)
        r = np.einsum("mkj,mj->mk", A, V[ids]) - Dm[J]
        G = np.einsum("mkj,mlj->mkl", A, A)
        if k > 1:  # plans presque parallèles : on se contente du plus proche
            bad = np.linalg.cond(G) > 1e3
            if bad.any():
                A1 = A[bad, :1]
                r1 = r[bad, :1]
                V2[ids[bad]] = V[ids[bad]] - (A1 * r1[:, :, None]).sum(1)
            ids, A, r, G = ids[~bad], A[~bad], r[~bad], G[~bad]
            if not len(ids):
                continue
        lam = np.linalg.solve(G, r[..., None])[..., 0]
        V2[ids] = V[ids] - np.einsum("mkj,mk->mj", A, lam)
    return V2, int((cnt > 0).sum())


# ---------------------------------------------------------------------------
# Texture : dépliage UV et cuisson depuis les photos
# ---------------------------------------------------------------------------

def _chunks(V, F, max_faces):
    """Découpe les faces en blocs spatiaux d'au plus max_faces (coupe au milieu de l'axe le
    plus long) : xatlas est bien plus rapide sur plusieurs petits maillages."""
    ctr = V[F].mean(1)
    todo, out = [np.arange(len(F))], []
    while todo:
        ids = todo.pop()
        if len(ids) <= max_faces:
            out.append(ids)
            continue
        c = ctr[ids]
        ax = int(np.argmax(c.max(0) - c.min(0)))
        med = np.median(c[:, ax])
        left = c[:, ax] <= med
        if left.all() or not left.any():
            out.append(ids)
            continue
        todo += [ids[left], ids[~left]]
    return out


def unwrap(V, F, mm_per_px, max_px, chunk_faces=15000):
    """Dépliage UV sur une seule page. Renvoie (vmap : sommet d'origine de chaque sommet UV,
    idx : faces en sommets UV, uv, largeur, hauteur, mm/px effectifs)."""
    import xatlas
    area = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1).sum() / 2
    tpu = 1000.0 / mm_per_px
    # une seule page : on dégrade la résolution si nécessaire (remplissage ~ 60 %)
    tpu_max = np.sqrt(0.6 * max_px * max_px / max(area, 1e-9))
    eff_mm = mm_per_px
    if tpu > tpu_max:
        tpu = tpu_max
        eff_mm = 1000.0 / tpu
    po = xatlas.PackOptions()
    po.texels_per_unit = float(tpu)
    po.padding = 2
    po.bilinear = True
    po.resolution = 0
    co = xatlas.ChartOptions()
    co.max_iterations = 1
    atlas = xatlas.Atlas()
    parts = _chunks(V, F, chunk_faces)
    gverts = []
    for ids in parts:
        sub = F[ids]
        used, inv = np.unique(sub, return_inverse=True)
        gverts.append(used)
        atlas.add_mesh(V[used].astype(np.float32), inv.reshape(-1, 3).astype(np.uint32))
    atlas.generate(chart_options=co, pack_options=po)
    vmaps, idxs, uvs = [], [], []
    off = 0
    for i, used in enumerate(gverts):
        vm, ix, uv = atlas[i]
        vmaps.append(used[vm])
        idxs.append(ix.astype(np.int64) + off)
        uvs.append(uv)
        off += len(vm)
    return (np.concatenate(vmaps), np.concatenate(idxs), np.concatenate(uvs), atlas.width,
            atlas.height, eff_mm)


def rasterize_uv(idx, uv, W, H):
    """Numéro de face par texel (-1 = vide) et coordonnées barycentriques."""
    tid = np.full((H, W), -1, np.int32)
    px = uv[idx] * np.array([W, H]) - 0.5
    for i, t in enumerate(np.round(px * 16).astype(np.int32)):
        cv2.fillConvexPoly(tid, t, i, lineType=cv2.LINE_8, shift=4)
    ys, xs = np.nonzero(tid >= 0)
    f = tid[ys, xs]
    a, b, c = px[f, 0], px[f, 1], px[f, 2]
    p = np.column_stack([xs, ys]).astype(np.float64)
    v0, v1, v2 = b - a, c - a, p - a
    d00 = (v0 * v0).sum(1)
    d01 = (v0 * v1).sum(1)
    d11 = (v1 * v1).sum(1)
    d20 = (v2 * v0).sum(1)
    d21 = (v2 * v1).sum(1)
    den = np.where(np.abs(d00 * d11 - d01 * d01) < 1e-12, 1e-12, d00 * d11 - d01 * d01)
    l1 = (d11 * d20 - d01 * d21) / den
    l2 = (d00 * d21 - d01 * d20) / den
    bary = np.clip(np.column_stack([1 - l1 - l2, l1, l2]), 0, 1)
    bary /= bary.sum(1, keepdims=True)
    return tid, ys, xs, f, bary


def push_pull(img, known):
    """Comble les pixels inconnus par une moyenne lissée des pixels connus (pyramide)."""
    levels = []
    cur, w = img * known[..., None], known.astype(np.float32)
    while min(cur.shape[:2]) > 1:
        levels.append((cur, w))
        h2, w2 = (cur.shape[0] + 1) // 2, (cur.shape[1] + 1) // 2
        cs = cv2.resize(cur, (w2, h2), interpolation=cv2.INTER_AREA)
        ws = cv2.resize(w, (w2, h2), interpolation=cv2.INTER_AREA)
        cur, w = cs, ws
    fill = cur / np.maximum(w, 1e-6)[..., None]
    for cur, w in reversed(levels):
        up = cv2.resize(fill, (cur.shape[1], cur.shape[0]), interpolation=cv2.INTER_LINEAR)
        a = np.clip(w, 0, 1)[..., None]
        fill = np.where(w[..., None] > 1e-6, cur / np.maximum(w, 1e-6)[..., None], 0) * a + up * (1 - a)
    return np.where(known[..., None], img, fill).astype(np.float32)


def _sample(img, u, v, interp, border_value=None):
    """cv2.remap sur une liste de points (remap limite chaque dimension à 32767)."""
    n = len(u)
    w = 4096
    rows = (n + w - 1) // w
    pad = rows * w - n
    uu = np.pad(u.astype(np.float32), (0, pad)).reshape(rows, w)
    vv = np.pad(v.astype(np.float32), (0, pad)).reshape(rows, w)
    if border_value is None:
        out = cv2.remap(img, uu, vv, interp, borderMode=cv2.BORDER_REPLICATE)
    else:
        out = cv2.remap(img, uu, vv, interp, borderMode=cv2.BORDER_CONSTANT, borderValue=border_value)
    return out.reshape((rows * w,) + img.shape[2:])[:n]


def bake(V, F, vmap, idx, uv, W, H, cams, frame, image_dir, md, gains, load_lin, chunk=3_000_000):
    """Couleur (linéaire) de chaque texel : moyenne pondérée des vues visibles, les plus nettes
    et frontales dominant (exposant), personnes exclues. V en repère salle.
    Traité par blocs de texels pour borner la mémoire."""
    tid, ys, xs, f, bary = rasterize_uv(idx, uv, W, H)
    del tid
    Vt = V[vmap]
    fn = np.cross(Vt[idx[:, 1]] - Vt[idx[:, 0]], Vt[idx[:, 2]] - Vt[idx[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    n = len(f)

    def points(sl):
        tri = Vt[idx[f[sl]]]
        Q = (tri * bary[sl][:, :, None]).sum(1)
        return Q, frame.to_colmap(Q)
    power = md["poids_nettete"]
    zb_k = md["visibilite_reduction"]
    tol = md["visibilite_tolerance"]
    blocks = [slice(i, min(n, i + chunk)) for i in range(0, n, chunk)]
    # 1. tampons de profondeur réduits, remplis par un texel sur 4
    zbufs = {}
    for cam in cams:
        zw, zh = cam.w // zb_k + 1, cam.h // zb_k + 1
        zbufs[cam.name] = np.full(zw * zh, np.inf, np.float32)
    for sl in blocks:
        sub = slice(sl.start, sl.stop, 4)
        _, P = points(sub)
        for cam in cams:
            u, v, z = cam.project(P)
            ok = (z > 0) & (u >= 0) & (v >= 0) & (u < cam.w) & (v < cam.h)
            if ok.any():
                zw = cam.w // zb_k + 1
                pix = (v[ok] // zb_k).astype(np.int64) * zw + (u[ok] // zb_k).astype(np.int64)
                np.minimum.at(zbufs[cam.name], pix, z[ok].astype(np.float32))
    for cam in cams:
        zw, zh = cam.w // zb_k + 1, cam.h // zb_k + 1
        zbufs[cam.name] = cv2.erode(zbufs[cam.name].reshape(zh, zw), np.ones((3, 3), np.uint8)).reshape(-1)
    # 2. couleurs
    acc = np.zeros((n, 3), np.float32)
    wsum = np.zeros(n, np.float32)
    best = np.full(n, np.inf, np.float32)
    for i_c, cam in enumerate(cams):
        av.progres(i_c, len(cams))
        img = keep = None
        Croom = frame.to_room(cam.C[None])[0]
        zw = cam.w // zb_k + 1
        for sl in blocks:
            Q, P = points(sl)
            u, v, z = cam.project(P)
            dvec = Croom - Q
            dist = np.linalg.norm(dvec, axis=1)
            cos = (dvec * fn[f[sl]]).sum(1) / np.maximum(dist, 1e-9)
            ins = (z > 0) & (u >= 0) & (v >= 0) & (u <= cam.w - 1) & (v <= cam.h - 1) & (cos > 0.15)
            ii = np.flatnonzero(ins)
            if not len(ii):
                continue
            pix = (v[ii] // zb_k).astype(np.int64) * zw + (u[ii] // zb_k).astype(np.int64)
            with np.errstate(over="ignore", invalid="ignore"):
                ii = ii[z[ii] <= zbufs[cam.name][pix] * (1 + tol) + 1e-9]
            if not len(ii):
                continue
            if img is None:
                img, keep = load_lin(image_dir, cam.name)
            uu, vv = u[ii], v[ii]
            col = _sample(img, uu, vv, cv2.INTER_LINEAR)
            gsd = dist[ii] / cam.f / np.maximum(cos[ii], 1e-3)  # m par pixel photo
            border = np.clip(np.minimum.reduce([u[ii], v[ii], cam.w - 1 - u[ii], cam.h - 1 - v[ii]]) / 100.0, 0, 1)
            # poids en mm/px : (1/0,5)^6 à (1/100)^6, sans sous-dépassement en float32
            wgt = (border * (1.0 / np.maximum(gsd * 1000, 0.5)) ** power).astype(np.float32)
            if keep is not None:
                k = _sample(keep, uu, vv, cv2.INTER_NEAREST, border_value=1)
                wgt = wgt * k
            if gains is not None and cam.name in gains:
                col = col * gains[cam.name]
            gi = ii + sl.start
            acc[gi] += col * wgt[:, None]
            wsum[gi] += wgt
            best[gi] = np.minimum(best[gi], np.where(wgt > 0, gsd, np.inf))
    ok = wsum > 0
    tex = np.zeros((H, W, 3), np.float32)
    tex[ys[ok], xs[ok]] = acc[ok] / wsum[ok][:, None]
    filled = np.zeros((H, W), bool)
    filled[ys[ok], xs[ok]] = True
    # texels sans photo (faces jamais vues) et marges des îlots : couleur lissée des voisins
    tex = push_pull(tex, filled)
    g = best[ok]
    stats = dict(texels=int(n), texels_sans_photo_pct=round(float((~ok).mean() * 100), 2),
                 mm_par_px_photo_median=round(float(np.median(g) * 1000), 2) if g.size else None)
    return tex, stats


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def write_textured(out_dir, stem, V, F, vmap, idx, uv, tex_srgb8, formats):
    """OBJ + MTL + PNG, et glb. V en repère salle (Z haut)."""
    os.makedirs(out_dir, exist_ok=True)
    tex_name = stem + ".png"
    cv2.imwrite(os.path.join(out_dir, tex_name), tex_srgb8)
    Vt = V[vmap]
    files = {}
    if "obj" in formats:
        with open(os.path.join(out_dir, stem + ".mtl"), "w", encoding="utf-8") as f:
            f.write(f"newmtl {stem}\nKa 1 1 1\nKd 1 1 1\nmap_Kd {tex_name}\n")
        with open(os.path.join(out_dir, stem + ".obj"), "w", encoding="utf-8") as f:
            f.write(f"# vcap : modèle détaillé, mètres, Z vers le haut\nmtllib {stem}.mtl\no {stem}\n")
            f.write("".join("v %.5f %.5f %.5f\n" % tuple(p) for p in Vt))
            f.write("".join("vt %.6f %.6f\n" % (a, 1 - b) for a, b in uv))
            f.write(f"usemtl {stem}\n")
            f.write("".join("f %d/%d %d/%d %d/%d\n" % (a + 1, a + 1, b + 1, b + 1, c + 1, c + 1) for a, b, c in idx))
        files["obj"] = stem + ".obj"
    if "glb" in formats:
        try:
            import trimesh
            from PIL import Image
            img = Image.fromarray(cv2.cvtColor(tex_srgb8, cv2.COLOR_BGR2RGB))
            mat = trimesh.visual.material.PBRMaterial(baseColorTexture=img, metallicFactor=0, roughnessFactor=1)
            g = Vt[:, [0, 2, 1]] * np.array([1, 1, -1])  # glTF : Y haut
            m = trimesh.Trimesh(g, idx, visual=trimesh.visual.TextureVisuals(uv=uv, material=mat), process=False)
            m.export(os.path.join(out_dir, stem + ".glb"))
            files["glb"] = stem + ".glb"
        except Exception as e:  # le glb est facultatif
            _log("glb non écrit :", e)
    return files


def simplify(V, F, ratio, work):
    pin = os.path.join(work, "a_simplifier.ply")
    pout = os.path.join(work, "simplifie.ply")
    write_ply(pin, V, F=F)
    so = pycolmap.MeshSimplificationOptions()
    so.target_face_ratio = float(ratio)
    pycolmap.simplify_mesh(pin, pout, so)
    import trimesh
    m = trimesh.load(pout, process=False)
    return np.asarray(m.vertices, float), np.asarray(m.faces, np.int64)


# ---------------------------------------------------------------------------
# Programme
# ---------------------------------------------------------------------------

def build_detailed(rec, image_dir, work, cfg, frame, dims, cap, src_dir, orig_cams, gains, load_lin,
                   lin_to_srgb, out_dir, sims=None, sieges=None):
    """sieges : positions (repère salle) des sièges modèles visés avec l'app ; leur zone est
    densifiée à part (stats["_sieges_points"] : (P, N) en repère salle par siège, ou None)."""
    md = cfg["modele_detaille"]
    t0 = time.time()
    engine = choose_engine(cfg)
    av.etape("profondeurs")
    _log(f"modèle détaillé : moteur {engine}")
    dense_dir, urec, pcams = undistort(rec, image_dir, work, md["photos_px"])
    mask_dir = undistort_masks(work, dense_dir, orig_cams, pcams)
    s = frame.s
    stats = dict(moteur=engine)
    lidar_used = 0
    P_dense = cnt_dense = N_dense = None
    if engine == "realityscan":
        try:
            V, F = realityscan_mesh(dense_dir, urec, md, s)
            stats["maillage"] = "realityscan"
            if mask_dir:
                stats["remarque"] = "masques non transmis à RealityScan"
            if md["lidar"] and any(e.get("depth") for e in cap.get("images", [])):
                stats["remarque"] = "profondeur LiDAR non utilisée par le moteur realityscan"
            # sommets du maillage : contrôle de la boîte et de fidélité (pas de nuage dense)
            P_dense = V[:: max(1, len(V) // 2_000_000)]
            stats["points_denses"] = int(len(P_dense))
        except Exception as e:  # noqa: BLE001 — secours : OpenMVS, COLMAP ou intégré
            engine = moteur_de_secours(cfg)
            stats.update(moteur=engine, realityscan_echec=str(e).splitlines()[0][:200])
            _log(f"RealityScan en échec ({stats['realityscan_echec']}) : secours par le moteur {engine}")
    if engine == "openmvs":
        try:
            V, F = openmvs_mesh(dense_dir, md, mask_dir)
        except Exception as e:  # noqa: BLE001 — secours : stéréo de COLMAP ou intégrée + Poisson
            engine = "colmap" if colmap_cuda(cfg) else "integre"
            stats.update(moteur=engine, openmvs_echec=str(e).splitlines()[0][:200])
            _log(f"OpenMVS en échec ({stats['openmvs_echec']}) : secours par le moteur {engine} et Poisson")
    # profondeurs gardées pour repérer les points faux et pour AI enhance (nettoyage.py)
    shutil.rmtree(os.path.join(work, "profondeurs"), ignore_errors=True)
    if md["lidar"]:
        for e in cap.get("images", []):
            e["_depth_rel"] = depth_relative_pose(e)
        ld = lidar_depths(cap, src_dir, orig_cams, pcams, s, md)
        nettoyage.enregistrer(work, {n: d for n, (_, d) in ld.items()}, {n: c for n, (c, _) in ld.items()}, lidar=True)
        del ld
    comb = None
    if engine == "combine":
        comb, st = nuages_combines(cfg, md, dense_dir, urec, pcams, mask_dir, s)
        stats.update(st)
    acm = None
    if engine == "acmmp":
        try:
            acm = acmmp_points(dense_dir, urec, md)
        except Exception as e:  # noqa: BLE001 — secours : COLMAP CUDA ou moteur intégré
            engine = "colmap" if colmap_cuda(cfg) else "integre"
            stats.update(moteur=engine, acmmp_echec=str(e).splitlines()[0][:200])
            _log(f"ACMMP en échec ({stats['acmmp_echec']}) : secours par le moteur {engine}")
    if engine == "openmvs":
        av.etape("maillage")
        stats["maillage"] = "openmvs"
        if md["lidar"] and any(e.get("depth") for e in cap.get("images", [])):
            stats["remarque"] = "profondeur LiDAR non utilisée par le moteur openmvs"
        dp = openmvs_points(os.path.abspath(dense_dir))
        if dp is not None and len(dp[0]) >= 1000:
            N_dense = dp[1]
            P_dense = dp[0]   # contrôle de la boîte, rognage, contrôle de fidélité
            stats["points_denses"] = int(len(P_dense))
            mode = str(md.get("openmvs_combler", "poisson"))
            if mode == "poisson" and np.abs(dp[1]).sum() > 0:
                Vp, Fp = poisson(dp[0], dp[1], dp[2], work, md, s)
                V, F, aire, _ = combler_trous(V, F, Vp, Fp, md, s)
                stats["maillage"] = "openmvs+" + getattr(poisson, "dernier", "poisson")
                stats["trous_combles_m2"] = round(aire, 2)
                _log(f"maillage OpenMVS : {aire:.1f} m² de trous bouchés par Poisson")
            elif mode == "poisson_seul" and np.abs(dp[1]).sum() > 0:
                V, F = poisson(dp[0], dp[1], dp[2], work, md, s)
                stats["maillage"] = "poisson (points openmvs)"
    elif engine == "realityscan":
        av.etape("maillage")
    else:
        acc = VoxelAccumulator(md["voxel_m"] / s)
        pm = cfg.get("modele_propre", {})
        if sieges and pm.get("sieges", True):
            acc = AccSieges(acc, frame.to_colmap(np.asarray(sieges, float)), pm["sieges_zone_rayon_m"] / s,
                            pm["sieges_voxel_fin_m"] / s)
        if engine == "colmap":
            P0, N0, C0 = colmap_points(dense_dir, cfg)
            acc.add(P0, N0, C0)
            del P0, N0, C0
            small = pcams
            maps = {}
        elif engine == "combine":
            acc.add(*comb)
            comb = None
            small = pcams
            maps = {}
        elif engine == "acmmp":
            acc.add(*acm)
            stats["points_acmmp"] = int(len(acm[0]))
            acm = None
            small = pcams
            maps = {}
        else:
            maps, small = integrated_depths(dense_dir, urec, pcams, md, mask_dir)
        av.etape("maillage")
        if maps:
            src = os.path.join(dense_dir, "stereo_px")
            src = src if os.path.isdir(src) else dense_dir
            conf = getattr(integrated_depths, "accords", None) if md.get("paires_concordantes_confirment") else None
            n_st = fuse(maps, small, src, md, acc, confirmes=conf)
            stats["points_stereo"] = n_st
            nettoyage.enregistrer(work, maps, small)
            del maps
        if md["lidar"]:
            ld = lidar_depths(cap, src_dir, orig_cams, small, s, md)
            if ld:
                lidar_used = len(ld)
                src = os.path.join(dense_dir, "stereo_px")
                src = src if os.path.isdir(src) else dense_dir
                lcams = {n: c for n, (c, _) in ld.items()}
                ld = {n: d for n, (_, d) in ld.items()}
                n_li = fuse(ld, lcams, src, md, acc, trusted=set(ld) if md["lidar_sans_confirmation"] else ())
                stats["points_lidar"] = n_li
                _log(f"profondeur LiDAR : {len(ld)} photos, {n_li} points")
                del ld
        P, N, C, cnt_dense = acc.result()
        if isinstance(acc, AccSieges):
            zs = []
            for Pz, Nz in acc.zones():
                if len(Pz) < 100:
                    zs.append(None)
                    continue
                zs.append((frame.to_room(Pz), Nz @ frame.A.T))
            stats["_sieges_points"] = zs
            _log("sièges modèles : " + ", ".join("aucun point fin" if z is None else f"{len(z[0])} points fins"
                                                  for z in zs))
        if len(P) < 1000:
            raise RuntimeError("trop peu de points denses pour mailler")
        stats["points_denses"] = int(len(P))
        _log(f"{len(P)} points denses fusionnés ({time.time() - t0:.0f} s)")
        V, F = poisson(P, N, C, work, md, s)
        stats["maillage"] = getattr(poisson, "dernier", "poisson")
        P_dense, N_dense = P, N  # gardés pour le contrôle de fidélité et les surfaces nettes
        del N, C
    # repère salle
    V = frame.to_room(V)
    W_, H_, D_ = dims["width"], dims["height"], dims["depth"]
    mg = md["marge_salle_m"]
    boite_sure = getattr(frame, "boite_sure", True)
    lo = np.array([-W_ / 2 - mg, -mg, -mg])
    hi = np.array([W_ / 2 + mg, D_ + mg, H_ + mg])
    if P_dense is not None and len(P_dense):
        # la boîte vient du nuage clairsemé : si elle laisse dehors trop de points denses, elle est
        # fausse (salle unie : profondeur 1,5 m au lieu de 8 ; ETH3D terrains : 33 × 1,4 m)
        Pr = frame.to_room(P_dense[:: max(1, len(P_dense) // 200_000)])
        dedans = float(np.all((Pr >= lo) & (Pr <= hi), axis=1).mean() * 100)
        stats["points_dans_boite_pct"] = round(dedans, 1)
        if dedans < float(md.get("boite_points_min_pct", 95.0)):
            boite_sure = False
            _log(f"maillage : la boîte de la salle ne contient que {dedans:.0f} % des points denses : "
                 "pas de découpe à la boîte")
    if not boite_sure:
        # repère de repli (ni sol ni mur plan dans le nuage clairsemé) ou boîte fausse : la découpe
        # y retirerait de vraies surfaces (ETH3D terrains : complétude 70 % -> 3 %)
        lo, hi = V.min(0) - 1, V.max(0) + 1
        if not getattr(frame, "boite_sure", True):
            _log("maillage : repère de repli, pas de découpe à la boîte de la salle")
    V, F = clean_mesh(V, F, lo, hi, md["morceau_min_m2"])
    _log(f"maillage : {len(F)} faces après nettoyage")
    av.etape("texture")
    fmax = md["faces_max"]
    if fmax and len(F) > 4 * fmax:  # dégrossi avant la recherche des plans
        V, F = simplify(frame.to_colmap(V), F, 4 * fmax / len(F), work)
        V = frame.to_room(V)
    # surfaces inventées par Poisson loin des points denses (vcap 0.15.0 ; ETH3D : précision du
    # nuage 81-86 %, du maillage 56-64 %) : retirées, sauf si elles prolongent un plan mesuré
    # (trou d'un mur uni bouché à plat)
    rg = float(md.get("rognage_points_m", 0) or 0)
    pres = None
    if rg > 0 and P_dense is not None and len(F) and engine not in ("openmvs", "realityscan"):
        # (OpenMVS : maillage déjà tiré des points et des lignes de vue ; ses trous bouchés par
        # Poisson sont loin des points par nature, le contrôle de fidélité les marque devinés)
        pres = pres_des_points(V, frame.to_room(P_dense), rg)
    Fp = F if pres is None else F[pres[F].all(axis=1)]
    sur_plan = np.zeros(len(V), bool)
    planes = []
    if md["redresser_plans"] and len(Fp):
        planes = find_planes(V, Fp, md if boite_sure else dict(md, plans_redresser_axes_deg=0.0),
                             np.random.default_rng(0))
        V, moved = snap_to_planes(V, F, planes, md)
        if planes:
            Nm = np.array([p[0] for p in planes])
            Dm = np.array([p[1] for p in planes])
            sur_plan = np.abs(V @ Nm.T - Dm).min(1) < 1e-4
        stats["plans"] = [dict(normale=[round(float(x), 4) for x in n], d_m=round(float(d), 4),
                               surface_m2=round(a, 2)) for n, d, a in planes]
        stats["sommets_redresses_pct"] = round(100 * moved / max(len(V), 1), 1)
        _log(f"{len(planes)} plans redressés, {stats['sommets_redresses_pct']} % des sommets")
    if pres is not None:
        n0 = len(F)
        # prolongement d'un plan gardé seulement si le repère de la salle est sûr (ailleurs, des
        # plans parasites gardaient des surfaces inventées : ETH3D terrains)
        F = F[((pres | sur_plan) if boite_sure else pres)[F].all(axis=1)]
        V, F = clean_mesh(V, F, V.min(0) - 1, V.max(0) + 1, md["morceau_min_m2"])
        stats["rognage_points_pct"] = round(100 * (n0 - len(F)) / max(n0, 1), 1)
        _log(f"maillage : {stats['rognage_points_pct']} % des faces retirées, à plus de {rg * 100:.0f} cm "
             "des points denses et hors des plans")
    if md.get("points_faux") and len(F):
        # points faux : morceaux volants et surfaces à travers lesquelles d'autres photos voient (vcap 0.20.0)
        oui, non, n_c = nettoyage.voix(V[F].mean(1), frame, nettoyage.cartes(work))
        if n_c >= 3:
            faux = nettoyage.faces_fausses(V, F, oui, non, frame.to_room(P_dense) if P_dense is not None else None, md)
            a = nettoyage.aires(V, F)
            stats["points_faux_m2"] = round(float(a[faux].sum()), 2)
            _log(f"points faux : {stats['points_faux_m2']:.2f} m² retirés ({100 * a[faux].sum() / max(a.sum(), 1e-9):.1f} %)")
            V, F = clean_mesh(V, F[~faux], V.min(0) - 1, V.max(0) + 1, 0.0)
    # trous des grands plans entourés de surface mesurée (murs blancs) : comblés à plat (vcap 0.15.0)
    if md.get("combler_plans") and md["redresser_plans"] and P_dense is not None and planes and boite_sure:
        Pr = frame.to_room(P_dense[:: max(1, len(P_dense) // 2_000_000)])
        Vc, Fc = combler_plans(planes, Pr, md)
        if len(Fc):
            if pres is not None:   # pas sur les faces déjà là (Poisson a parfois bouché le trou)
                Fc = Fc[~pres_des_points(Vc, V[np.unique(F)], float(md.get("combler_cellule_m", 0.05)))[Fc].all(1)]
            if len(Fc):
                aire = float(np.linalg.norm(np.cross(Vc[Fc[:, 1]] - Vc[Fc[:, 0]], Vc[Fc[:, 2]] - Vc[Fc[:, 0]]),
                                            axis=1).sum() / 2)
                F = np.concatenate([F, Fc + len(V)])
                V = np.concatenate([V, Vc])
                stats["plans_combles_m2"] = round(aire, 2)
                _log(f"maillage : {aire:.1f} m² de trous comblés sur les grands plans")
    # murs unis complétés par les plans ARKit (app ≥ 0.16.0) : morceaux devinés (vcap 0.17.0)
    if md.get("plans_ar") and sims:
        from . import ar as arm
        pa = arm.plans_ar(cap, sims, frame, float(md.get("plans_ar_aire_min_m2", 1.0)))
        if pa:
            V, F, aire = combler_plans_ar(pa, V, F, md)
            stats["plans_ar"] = len(pa)
            stats["plans_ar_combles_m2"] = round(aire, 2)
            _log(f"maillage : {len(pa)} plans ARKit, {aire:.1f} m² de murs unis complétés")
    # sol, murs et scène redessinés à plat ; tribunes, sièges et paniers retrouvés (vcap 0.22.0)
    if cfg.get("nettete", {}).get("actif") and len(F):
        from . import nettete
        from .propre import echantillonner
        av_ = (V, F)
        Pb, Nb = echantillonner(V, F, 400, 300_000, np.random.default_rng(0))[:2]
        np.savez(os.path.join(work, "scan_brut.npz"), P=Pb, N=Nb)   # les barrières se cherchent sur ce scan-là
        try:
            V, F, stats["nettete"], _ = nettete.refaire(
                V, F, nettete.photos_de(rec, frame, image_dir), frame.to_room(P_dense) if P_dense is not None else None,
                N_dense @ frame.A.T if N_dense is not None else None, list(nettoyage.cartes(work)),
                os.path.join(work, "nettete_tmp"), cfg)
        except Exception as e:  # noqa: BLE001 : le maillage d'avant reste valable
            V, F = av_
            stats["nettete"] = dict(erreur=str(e)[:200])
            _log(f"surfaces nettes non faites : {e}")
    del N_dense
    # simplification après redressement : les zones planes se réduisent à peu de faces
    if fmax and len(F) > fmax:
        V, F = simplify(frame.to_colmap(V), F, fmax / len(F), work)
        V = frame.to_room(V)
        _log(f"maillage simplifié : {len(F)} faces")
    stats["faces"] = int(len(F))
    stats["lidar_photos"] = lidar_used
    files = {}
    # contrôle de fidélité : quelques photos témoins ne servent pas à la texture
    cc = cfg.get("controle_fidelite", {})
    from . import confiance
    temoins = confiance.choisir_temoins(list(pcams), cc) if cc.get("exporter") else []
    bake_cams = [c for n, c in pcams.items() if n not in set(temoins)]
    tex_ctrl = None
    for stem, Vx, Fx, mm, mx in (("lieu_detaille", V, F, md["texture_mm_par_px"], md["texture_px_max"]),):
        vmap, idx, uv, tw, th, eff = unwrap(Vx, Fx, mm, mx)
        _log(f"texture {tw} x {th} px, {eff:.1f} mm/px")
        tex, tst = bake(Vx, Fx, vmap, idx, uv, tw, th, bake_cams, frame, os.path.join(dense_dir, "images"),
                        md, gains, _undist_loader(load_lin, mask_dir))
        tex_ctrl = (idx, uv, tex, Vx[vmap])
        tex8 = (lin_to_srgb(tex) * 255 + 0.5).astype(np.uint8)
        files.update({k: f"{stem}/{v}" for k, v in
                      write_textured(os.path.join(out_dir, stem), stem, Vx, Fx, vmap, idx, uv, tex8,
                                     md["formats"]).items()})
        stats.update(texture_px=[tw, th], texture_mm_par_px=round(eff, 2), **tst)
    if md["version_legere_faces"] and len(F) > md["version_legere_faces"]:
        Vl, Fl = simplify(frame.to_colmap(V), F, md["version_legere_faces"] / len(F), work)
        Vl = frame.to_room(Vl)
        vmap, idx, uv, tw, th, eff = unwrap(Vl, Fl, md["texture_mm_par_px"] * 2, md["texture_px_max"] // 2)
        tex, _ = bake(Vl, Fl, vmap, idx, uv, tw, th, bake_cams, frame, os.path.join(dense_dir, "images"),
                      md, gains, _undist_loader(load_lin, mask_dir))
        tex8 = (lin_to_srgb(tex) * 255 + 0.5).astype(np.uint8)
        lf = write_textured(os.path.join(out_dir, "lieu_leger"), "lieu_leger", Vl, Fl, vmap, idx, uv, tex8,
                            md["formats"])
        files.update({"leger_" + k: f"lieu_leger/{v}" for k, v in lf.items()})
        stats["faces_version_legere"] = int(len(Fl))
    if os.environ.get("VCAP_GARDER_CONTROLE") or os.environ.get("LEDCAP_GARDER_CONTROLE"):  # mise au point : entrées du contrôle gardées
        np.savez(os.path.join(work, "controle_entrees.npz"), V=V, F=F,
                 P=P_dense if P_dense is not None else np.zeros((0, 3)),
                 cnt=cnt_dense if cnt_dense is not None else np.zeros(0),
                 idx=tex_ctrl[0], uv=tex_ctrl[1], tex=tex_ctrl[2], Vt=tex_ctrl[3], temoins=np.array(temoins))
        import pickle
        with open(os.path.join(work, "controle_entrees.pkl"), "wb") as fh:
            pickle.dump(dict(frame=frame, gains=gains, sims=sims, dims=dims, cfg=cfg), fh)
    if cc.get("exporter"):
        av.etape("controle")
        try:
            fid, reprise, cls_conf = confiance.evaluer(
                V, F, P_dense, cnt_dense, rec, frame, dims, cc, tex=tex_ctrl, temoins=temoins, pcams=pcams,
                image_dir=os.path.join(dense_dir, "images"), load_lin=_undist_loader(load_lin, mask_dir),
                gains=gains, out_dir=os.path.join(os.path.dirname(out_dir), "fidelite"), sims=sims,
                src_dir=os.path.dirname(src_dir), lieu=cfg.get("lieu", {}).get("type_effectif", "salle"))
            fid["photos_temoins"] = temoins
            stats["fidelite"] = fid
            stats["_reprise"] = reprise
            stats["_cls"] = cls_conf          # pour le modèle propre (retiré par le pipeline)
        except Exception as e:  # le contrôle ne doit pas empêcher le paquet
            import traceback
            traceback.print_exc()
            stats["fidelite"] = dict(erreur=str(e))
    del P_dense
    stats["duree_s"] = round(time.time() - t0, 1)
    _log(f"modèle détaillé terminé en {stats['duree_s']:.0f} s")
    return files, stats, (V, F)


def _undist_loader(load_lin, mask_dir):
    """Photos redressées en linéaire, masque de personnes redressé."""
    cache = {}

    def load(image_dir, name):
        if name not in cache:
            if len(cache) > 12:
                cache.clear()
            from .pipeline import srgb_to_lin
            img = cv2.imread(os.path.join(image_dir, name), cv2.IMREAD_COLOR).astype(np.float32) / 255
            keep = None
            if mask_dir and os.path.isfile(os.path.join(mask_dir, name + ".png")):
                keep = (cv2.imread(os.path.join(mask_dir, name + ".png"), cv2.IMREAD_GRAYSCALE) > 127).astype(np.float32)
            cache[name] = (srgb_to_lin(img).astype(np.float32), keep)
        return cache[name]
    return load
