"""Objectifs fisheye (GoPro du Phantom 2, caméras d'action) : étalonnage et redressement
(vcap ≥ 0.15.0).

L'alignement (COLMAP, modèle RADIAL) et toute la suite du moteur supposent un objectif
« normal » : une ligne droite reste presque droite sur la photo. Une GoPro en grand angle
courbe fortement les bords (fisheye, 120 à 170° de champ) : le modèle RADIAL ne suffit plus,
l'alignement perd des images et le relief se tord sur les bords.

On redresse donc les images d'une vidéo fisheye AVANT l'alignement, une fois l'objectif
étalonné (modèle fisheye équidistant de Kannala-Brandt, k1..k4, le même que OPENCV_FISHEYE de
COLMAP et cv2.fisheye) :

1. par les mires ChArUco filmées par la vidéo : au moins `mire_images_min`
   images où une mire est vue avec `mire_coins_min` coins, et des coins vus sur tout le champ
   (bords et coins de l'image compris, `mire_couverture_min` des cases d'une grille 8 × 6) :
   une mire vue seulement au centre laisserait deviner la distorsion des bords. Il suffit de
   filmer une mire de près en la faisant passer dans chaque coin de l'image, en début de vol ;
2. par auto-étalonnage : un petit alignement COLMAP des images de la vidéo seule, en modèle
   OPENCV_FISHEYE, qui estime focale, centre et distorsion avec le reste (parti des mires si
   elles ont donné un profil). C'est le profil retenu quand il réussit : les images de la vidéo
   couvrent tout le champ, bords compris ; sinon celui des mires ;
3. sinon par un profil générique (champ horizontal `fisheye_champ_deg`, sans distorsion
   supplémentaire), signalé « à vérifier ».

Les images redressées remplacent les images tirées de la vidéo ; elles reçoivent une focale et
un centre connus (PINHOLE), qui servent de départ à l'alignement commun. Le profil retenu est
écrit dans le dossier de travail (objectif_<vidéo>.json) et peut être réutilisé pour d'autres
vidéos de la même caméra ([video] profil = "…json").
"""
import json
import math
import os
import re

import numpy as np

# noms de fichiers des caméras d'action fisheye (GoPro : GOPR0001, GP010001, GH010001, GX010001)
MOTIFS_FISHEYE = (re.compile(r"^(gopr|gp\d|gh\d|gx\d)", re.I),)
MOTS_FISHEYE = ("gopro", "fisheye", "phantom")


def est_fisheye(chemin, reglage="auto"):
    """Objectif fisheye ? réglage "fisheye" / "normal" / "auto" (nom de fichier ou de dossier)."""
    r = (reglage or "auto").lower()
    if r in ("fisheye", "oui", "true"):
        return True
    if r in ("normal", "non", "false"):
        return False
    nom = os.path.basename(chemin)
    if any(m.match(nom) for m in MOTIFS_FISHEYE):
        return True
    bas = chemin.replace("\\", "/").lower()
    return any(m in bas for m in MOTS_FISHEYE)


def profil_generique(w, h, champ_deg):
    """Fisheye équidistant de champ horizontal donné, centré, sans distorsion supplémentaire."""
    f = (w / 2.0) / math.radians(champ_deg / 2.0)
    return dict(K=[[f, 0, w / 2.0], [0, f, h / 2.0], [0, 0, 1]], D=[0.0, 0.0, 0.0, 0.0],
                taille=[w, h], methode="générique", erreur_px=None)


def _adapter(profil, w, h):
    """Profil étalonné à une autre résolution (même rapport) : focale et centre mis à l'échelle."""
    w0, h0 = profil["taille"]
    if (w0, h0) == (w, h):
        return profil
    k = w / float(w0)
    if abs(h / float(h0) - k) > 0.01:
        return None
    K = np.array(profil["K"], float)
    K[:2] *= k
    return dict(profil, K=K.tolist(), taille=[w, h])


# ---------------------------------------------------------------------------
# 1. Étalonnage par les mires ChArUco
# ---------------------------------------------------------------------------

def _planches(spec):
    import cv2
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, spec["dictionary"]))
    sx, sy = spec["squares"]
    per = (sx * sy) // 2
    sq = list(spec.get("squares_m") or [spec["square_m"]] * len(spec["boards"]))
    ratio = spec["marker_m"] / spec["square_m"]
    return d, [(first, cv2.aruco.CharucoBoard((sx, sy), sq[k], sq[k] * ratio, d,
                                              np.arange(first, first + per)), per)
               for k, first in enumerate(spec["boards"])]


def coins_mires(images, spec, coins_min=12):
    """[(points 3D de la mire (N,3), points image (N,2))] par image et par mire vue."""
    import cv2
    d, planches = _planches(spec)
    marq = cv2.aruco.ArucoDetector(d)
    vues = []
    for p in images:
        g = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
        if g is None:
            continue
        mc, mi, _ = marq.detectMarkers(g)
        if mi is None or len(mi) < 2:
            continue
        mi = mi.ravel()
        for first, b, per in planches:
            sel = np.where((mi >= first) & (mi < first + per))[0]
            if len(sel) < 2:
                continue
            det = cv2.aruco.CharucoDetector(b)
            cc, ci, _, _ = det.detectBoard(g, markerCorners=tuple(mc[i] for i in sel),
                                           markerIds=mi[sel].reshape(-1, 1).astype(np.int32))
            if ci is None or len(ci) < coins_min:
                continue
            obj = b.getChessboardCorners()[ci.ravel()].astype(np.float64)
            vues.append((obj, cc.reshape(-1, 2).astype(np.float64)))
    return vues


def couverture_mires(vues, w, h):
    """Part du champ couverte par les coins de mires : rayon maximal atteint (en part de la
    demi-diagonale) et part des cases d'une grille 8 × 6 où un coin a été vu."""
    if not vues:
        return 0.0, 0.0
    p = np.concatenate([i for _, i in vues])
    r = np.hypot(p[:, 0] - w / 2.0, p[:, 1] - h / 2.0) / math.hypot(w / 2.0, h / 2.0)
    gx = np.clip((p[:, 0] / w * 8).astype(int), 0, 7)
    gy = np.clip((p[:, 1] / h * 6).astype(int), 0, 5)
    return float(np.percentile(r, 98)), len(set(zip(gx.tolist(), gy.tolist()))) / 48.0


def etalonner_mires(vues, w, h, champ_deg=120.0, couverture_min=0.6):
    """cv2.fisheye.calibrate sur les coins de mires ; None si trop peu de vues, si les mires
    ne couvrent pas assez le champ (la distorsion des bords serait extrapolée), ou échec."""
    import cv2
    if not vues:
        return None
    rayon, cases = couverture_mires(vues, w, h)
    if cases < couverture_min or rayon < 0.6:
        return None
    f0 = (w / 2.0) / math.radians(champ_deg / 2.0)
    K = np.array([[f0, 0, w / 2.0], [0, f0, h / 2.0], [0, 0, 1]])
    D = np.zeros((4, 1))
    obj = [o.reshape(-1, 1, 3) for o, _ in vues]
    img = [i.reshape(-1, 1, 2) for _, i in vues]
    flags = (cv2.fisheye.CALIB_RECOMPUTE_EXTRINSIC | cv2.fisheye.CALIB_FIX_SKEW
             | cv2.fisheye.CALIB_USE_INTRINSIC_GUESS)
    crit = (cv2.TERM_CRITERIA_COUNT + cv2.TERM_CRITERIA_EPS, 100, 1e-7)
    # une vue mal détectée fait échouer tout l'étalonnage (« CALIB_CHECK_COND ») : on l'écarte
    for _ in range(len(vues)):
        try:
            rms, K2, D2, _, _ = cv2.fisheye.calibrate(obj, img, (w, h), K.copy(), D.copy(), flags=flags,
                                                      criteria=crit)
            return dict(K=K2.tolist(), D=D2.ravel().tolist(), taille=[w, h], methode="mires",
                        erreur_px=round(float(rms), 3), vues=len(obj), couverture=round(cases, 2))
        except cv2.error as e:
            m = re.search(r"input array (\d+)", str(e))
            if not m or len(obj) <= 4:
                return None
            k = int(m.group(1))
            obj.pop(k)
            img.pop(k)
    return None


# ---------------------------------------------------------------------------
# 2. Auto-étalonnage par un petit alignement fisheye de la vidéo seule
# ---------------------------------------------------------------------------

def auto_etalonner(images, w, h, travail, champ_deg=120.0, images_max=60, log=print, depart=None):
    """Alignement COLMAP OPENCV_FISHEYE des images (une caméra) ; profil ou None.
    `depart` : profil de départ (par ex. celui des mires) au lieu du profil générique."""
    import shutil

    import pycolmap
    noms = sorted(images)
    if len(noms) > images_max:
        sel = np.linspace(0, len(noms) - 1, images_max).round().astype(int)
        noms = [noms[i] for i in sorted(set(sel))]
    if len(noms) < 8:
        return None
    os.makedirs(travail, exist_ok=True)
    src = os.path.join(travail, "images")
    shutil.rmtree(src, ignore_errors=True)
    os.makedirs(src)
    for p in noms:
        dst = os.path.join(src, os.path.basename(p))
        try:
            os.link(p, dst)
        except OSError:
            shutil.copy2(p, dst)
    db = os.path.join(travail, "base.db")
    if os.path.exists(db):
        os.remove(db)
    f0 = (w / 2.0) / math.radians(champ_deg / 2.0)
    reader = pycolmap.ImageReaderOptions()
    reader.camera_model = "OPENCV_FISHEYE"
    if depart:
        K, D = depart["K"], depart["D"]
        reader.camera_params = ",".join(str(float(x)) for x in
                                        (K[0][0], K[1][1], K[0][2] + 0.5, K[1][2] + 0.5, *D))
    else:
        reader.camera_params = f"{f0},{f0},{w / 2.0},{h / 2.0},0,0,0,0"
    ext = pycolmap.FeatureExtractionOptions()
    ext.sift.max_num_features = 4096
    pycolmap.extract_features(db, src, camera_mode=pycolmap.CameraMode.SINGLE, reader_options=reader,
                              extraction_options=ext)
    po = pycolmap.SequentialPairingOptions()
    po.overlap = 10
    po.quadratic_overlap = True
    pycolmap.match_sequential(db, pairing_options=po)
    opts = pycolmap.IncrementalPipelineOptions()
    opts.ba_refine_focal_length = True
    opts.ba_refine_extra_params = True
    opts.ba_refine_principal_point = True  # le centre optique d'une GoPro n'est pas au milieu
    out = os.path.join(travail, "sparse")
    os.makedirs(out, exist_ok=True)
    try:
        recs = pycolmap.incremental_mapping(db, src, out, options=opts)
    except Exception as e:  # noqa: BLE001
        log(f"objectif : auto-étalonnage impossible ({e})")
        return None
    if not recs:
        return None
    rec = max(recs.values(), key=lambda r: r.num_reg_images())
    n = rec.num_reg_images()
    if n < max(8, 0.5 * len(noms)):
        log(f"objectif : auto-étalonnage peu sûr ({n}/{len(noms)} images alignées)")
        return None
    cam = next(iter(rec.cameras.values()))
    fx, fy, cx, cy, k1, k2, k3, k4 = [float(x) for x in cam.params]
    # COLMAP : centre du premier pixel en (0.5, 0.5) ; OpenCV : en (0, 0)
    return dict(K=[[fx, 0, cx - 0.5], [0, fy, cy - 0.5], [0, 0, 1]], D=[k1, k2, k3, k4], taille=[w, h],
                methode="auto-étalonnage", erreur_px=round(float(rec.compute_mean_reprojection_error()), 3),
                vues=n)


# ---------------------------------------------------------------------------
# 3. Redressement
# ---------------------------------------------------------------------------

def nouvelle_camera(profil, w, h, champ_max_deg=110.0):
    """Caméra sans distorsion pour les images redressées : même taille, centre au milieu,
    focale qui garde l'essentiel du champ sans étirer les bords à l'infini (une image
    rectiligne ne peut pas montrer 170°) : champ horizontal limité à champ_max_deg."""
    import cv2
    K = np.array(profil["K"], float)
    D = np.array(profil["D"], float).reshape(4, 1)
    Kn = cv2.fisheye.estimateNewCameraMatrixForUndistortRectify(K, D, (w, h), np.eye(3), balance=0.0,
                                                                new_size=(w, h))
    f_min = (w / 2.0) / math.tan(math.radians(champ_max_deg / 2.0))
    f = max(float(Kn[0, 0]), float(Kn[1, 1]), f_min)
    return np.array([[f, 0, (w - 1) / 2.0], [0, f, (h - 1) / 2.0], [0, 0, 1]])


def redresser(images, profil, champ_max_deg=110.0):
    """Redresse les images sur place ; renvoie (f, cx, cy) OpenCV de la caméra redressée."""
    import cv2
    w, h = profil["taille"]
    K = np.array(profil["K"], float)
    D = np.array(profil["D"], float).reshape(4, 1)
    Kn = nouvelle_camera(profil, w, h, champ_max_deg)
    mx, my = cv2.fisheye.initUndistortRectifyMap(K, D, np.eye(3), Kn, (w, h), cv2.CV_32FC1)
    for p in images:
        im = cv2.imread(p)
        if im is None:
            continue
        if im.shape[1] != w or im.shape[0] != h:
            raise ValueError(f"taille inattendue {im.shape[1]}×{im.shape[0]} pour {p}")
        out = cv2.remap(im, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        cv2.imwrite(p, out, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return float(Kn[0, 0]), float(Kn[0, 2]), float(Kn[1, 2])


def traiter_video(images, spec_mires, reglages, travail, nom, log=print):
    """Étalonne puis redresse les images d'une vidéo fisheye. Renvoie un résumé (dict) avec
    `intrinsics` [f, f, cx, cy] (convention OpenCV) et `size` [w, h] des images redressées."""
    import cv2
    if not images:
        return None
    im0 = cv2.imread(images[0])
    h, w = im0.shape[:2]
    champ = float(reglages.get("fisheye_champ_deg", 120.0))
    profil = None
    fichier = reglages.get("profil") or ""
    if fichier and os.path.isfile(fichier):
        with open(fichier, encoding="utf-8") as f:
            profil = _adapter(json.load(f), w, h)
        if profil is None:
            log(f"objectif : profil {fichier} d'une autre taille d'image, ignoré")
        else:
            profil["methode"] = f"profil {os.path.basename(fichier)}"
    p_mires = None
    if profil is None and spec_mires:
        vues = coins_mires(images, spec_mires, int(reglages.get("mire_coins_min", 12)))
        if len(vues) >= int(reglages.get("mire_images_min", 8)):
            p_mires = etalonner_mires(vues, w, h, champ, float(reglages.get("mire_couverture_min", 0.6)))
            if p_mires is None:
                log(f"objectif : mires vues sur {len(vues)} images mais pas sur tout le champ "
                    "(bords et coins de l'image)")
            elif p_mires["erreur_px"] > float(reglages.get("mire_erreur_max_px", 1.5)):
                log(f"objectif : étalonnage par les mires imprécis ({p_mires['erreur_px']} px), écarté")
                p_mires = None
    if profil is None and reglages.get("auto_etalonnage", True):
        # toute la vidéo voit tout le champ : l'auto-étalonnage, parti des mires s'il y en a,
        # est le plus juste sur les bords (essai de synthèse : 0,2 px contre 1,8 px par les mires)
        profil = auto_etalonner(images, w, h, os.path.join(travail, f"objectif_{nom}"), champ,
                                int(reglages.get("auto_images_max", 60)), log, depart=p_mires)
        if profil and p_mires:
            profil["methode"] = "auto-étalonnage parti des mires"
    if profil is None:
        profil = p_mires
    if profil is None:
        profil = profil_generique(w, h, champ)
    with open(os.path.join(travail, f"objectif_{nom}.json"), "w", encoding="utf-8") as f:
        json.dump(profil, f, indent=1, ensure_ascii=False)
    f_, cx, cy = redresser(images, profil, float(reglages.get("redresse_champ_max_deg", 110.0)))
    fx = profil["K"][0][0]
    log(f"objectif fisheye ({nom}) : {profil['methode']}"
        + (f", erreur {profil['erreur_px']} px" if profil.get("erreur_px") is not None else ", À VÉRIFIER")
        + f", focale fisheye {fx:.0f} px, k = {', '.join(f'{k:.3f}' for k in profil['D'])} ; "
        f"{len(images)} images redressées (focale {f_:.0f} px)")
    return dict(methode=profil["methode"], erreur_px=profil.get("erreur_px"),
                intrinsics=[f_, f_, cx, cy], size=[w, h])
