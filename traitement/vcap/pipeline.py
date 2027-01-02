"""Pipeline vcap : capture guidée -> paquet .vcap pour l'add-on LED Wall.

Étapes : préparation des photos, alignement (COLMAP), échelle (mires ChArUco),
repère de l'add-on (gravité + normale du mur du fond), W/H/D par ajustement de
plans, photo maîtresse sans distorsion, textures orthogonales des bandes à
prolonger, raccord colorimétrique, lieu entier, rapport.
Tous les seuils viennent des réglages (defaults.toml, vcap.toml, --config).
"""
import json
import math
import os
import shutil
import sys
import tempfile
import time
import zipfile

import cv2
import numpy as np
import pycolmap

from . import FORMAT_VERSION, __version__
from . import ar as arm
from . import colmap_exe as cmx
from . import plan as planm
from . import avancement as av
from . import echelle_sans_mire as esm
from .dossier import load_capture

SURFACES = ("sol", "plafond", "mur_gauche", "mur_droit", "mur_fond")


def log(*a):
    print("[vcap]", *a, flush=True)


# ---------------------------------------------------------------------------
# 1. Alignement des photos
# ---------------------------------------------------------------------------

def _device(cfg):
    want = cfg["alignement"]["calcul"]
    cuda = bool(getattr(pycolmap, "has_cuda", False))
    if want == "cuda" or (want == "auto" and cuda):
        return pycolmap.Device.cuda if cuda else pycolmap.Device.cpu
    return pycolmap.Device.cpu


def matching_mode(cap, cfg, poses):
    al = cfg["alignement"]
    mode = al["appariement"]
    if mode != "auto":
        return mode
    n = len(cap["images"])
    vrac = cap.get("mode") == "vrac"
    # sans poses AR pour guider (photos d'appareil, vidéo, ancienne capture) : rien ne dit quelles
    # photos se recouvrent ; l'ordre de prise de vue ne suffit pas (contrôle rapide : 107/145 photos
    # alignées en séquentiel contre 145 en exhaustif sur la salle de synthèse)
    if n <= al["seuil_exhaustif"] or (len(poses) < 0.8 * n and n <= al.get("seuil_exhaustif_vrac", 300)):
        return "exhaustive"
    # iPhone + apports (drone, GoPro) : les photos de l'iPhone guident par leurs poses AR
    n_app = sum(1 for e in cap["images"] if not e.get("ajout"))
    if len(poses) >= 0.8 * n or (n_app and len(poses) >= 0.8 * n_app and n_app < n):
        return "ar"
    video = sum(1 for e in cap["images"] if e.get("groupe_camera"))
    return "semblables" if vrac and video < 0.5 * n else "sequential"


def vocab_tree(src):
    """Chemin local de l'arbre de vocabulaire (téléchargé une fois), ou None."""
    if not src:
        return None
    if os.path.isfile(src):
        return src
    cache = os.path.join(os.path.expanduser("~"), ".cache", "vcap")
    dst = os.path.join(cache, os.path.basename(src))
    ancien = os.path.join(os.path.expanduser("~"), ".cache", "ledcap", os.path.basename(src))
    if not os.path.isfile(dst) and os.path.isfile(ancien):  # déjà téléchargé avant 0.8.0
        return ancien
    if not os.path.isfile(dst):
        import urllib.request
        os.makedirs(cache, exist_ok=True)
        try:
            log("téléchargement de l'arbre de vocabulaire…")
            urllib.request.urlretrieve(src, dst + ".part")
            os.replace(dst + ".part", dst)
        except Exception as e:  # pas de réseau : on se contente des paires AR
            log("arbre de vocabulaire indisponible :", e)
            return None
    return dst


def app_intrinsics(cap):
    """(f, cx, cy) médians des photos de l'app si elles ont toutes la même taille, sinon None."""
    # photos de l'iPhone seulement : les apports (drone, GoPro) ont leur propre caméra
    ims = [e for e in cap.get("images", []) if not e.get("groupe_camera") and not e.get("ajout")]
    K = [e["intrinsics"] for e in ims if e.get("intrinsics") and e.get("size")]
    sizes = {tuple(e["size"]) for e in ims if e.get("size")}
    if not K or len(K) < len(ims) or len(sizes) != 1:
        return None
    K = np.array(K, float)
    return float(np.median((K[:, 0] + K[:, 1]) / 2)), float(np.median(K[:, 2])), float(np.median(K[:, 3]))


def groupes_camera(cap):
    """Photos qui partagent un objectif connu : images d'une même vidéo (vcap ≥ 0.14.0)."""
    g = {}
    for e in (cap or {}).get("images", []):
        if e.get("groupe_camera"):
            g.setdefault(e["groupe_camera"], []).append(e["file"])
    return g


def params_groupe(cap, groupe, modele):
    """Focale et centre connus des images d'une vidéo redressée (objectif fisheye, vcap ≥ 0.16.0),
    au format des paramètres COLMAP du modèle ; "" si inconnus."""
    for e in (cap or {}).get("images", []):
        if e.get("groupe_camera") == groupe and e.get("intrinsics"):
            f, _, cx, cy = e["intrinsics"]
            extra = {"SIMPLE_PINHOLE": "", "PINHOLE": None, "SIMPLE_RADIAL": ",0", "RADIAL": ",0,0"}.get(modele)
            if extra is None:
                return ""
            # OpenCV (centre du 1er pixel en 0) -> COLMAP (en 0.5)
            return f"{f},{cx + 0.5},{cy + 0.5}{extra}"
    return ""


def preparer_sfm(image_dir, work, cfg, cap=None):
    """Copies des photos pour la recherche des points (les textures gardent les originales) :
    photos sombres éclaircies (CLAHE), zones brûlées (LED allumées, projecteurs, reflets
    spéculaires) masquées. Renvoie (dossier des photos, dossier des masques ou "")."""
    al = cfg["alignement"]
    masks = os.path.join(work, "masques")
    eclaircir = al.get("eclaircir_sombres", True)
    saturees = al.get("masquer_saturees", True)
    if not (eclaircir or saturees):
        return image_dir, masks if os.path.isdir(masks) else ""
    out = os.path.join(work, "images_alignement")
    out_m = os.path.join(work, "masques_alignement")
    fait = os.path.join(out, ".fait.json")
    noms = sorted(f for f in os.listdir(image_dir) if f.lower().endswith((".jpg", ".jpeg", ".png")))
    if os.path.exists(fait):
        with open(fait, encoding="utf-8") as f:
            st = json.load(f)
        return out, out_m if st.get("masques") else ""
    os.makedirs(out, exist_ok=True)
    os.makedirs(out_m, exist_ok=True)
    seuil = al.get("sombre_luminance", 0.18) * 255
    n_sombres, n_masques, frac = 0, 0, []
    for i, nom in enumerate(noms):
        av.progres(i, len(noms))
        src = os.path.join(image_dir, nom)
        im = cv2.imread(src)
        dst = os.path.join(out, nom)
        if im is None:
            shutil.copy2(src, dst)
            continue
        h, w = im.shape[:2]
        mpeople = os.path.join(masks, nom + ".png")
        m = cv2.imread(mpeople, cv2.IMREAD_GRAYSCALE) if os.path.exists(mpeople) else None
        m = np.full((h, w), 255, np.uint8) if m is None else m
        modif = False
        if saturees:
            v = im.max(-1)
            sat = (v >= 250).astype(np.uint8)
            n_, lab, stats, _ = cv2.connectedComponentsWithStats(sat, connectivity=8)
            gros = np.zeros(n_, bool)
            gros[1:] = stats[1:, cv2.CC_STAT_AREA] >= al.get("saturees_aire_min_pct", 0.05) / 100 * h * w
            zone = gros[lab]
            part = float(zone.mean())
            if zone.any() and part <= al.get("saturees_part_max_pct", 30.0) / 100:
                r = max(2, int(w * al.get("saturees_marge_pct", 1.0) / 100))
                k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
                zone = cv2.dilate(zone.astype(np.uint8), k) > 0
                m = np.where(zone, 0, m).astype(np.uint8)
                n_masques += 1
                frac.append(part)
        cv2.imwrite(os.path.join(out_m, nom + ".png"), m)
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        if eclaircir and float(np.median(g)) < seuil:
            lab_ = cv2.cvtColor(im, cv2.COLOR_BGR2LAB)
            cl = cv2.createCLAHE(clipLimit=al.get("clahe_limite", 3.0), tileGridSize=(8, 8))
            lab_[..., 0] = cl.apply(lab_[..., 0])
            im = cv2.cvtColor(lab_, cv2.COLOR_LAB2BGR)
            modif = True
            n_sombres += 1
        if modif:
            cv2.imwrite(dst, im, [cv2.IMWRITE_JPEG_QUALITY, 95])
        else:
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
    if n_sombres:
        log(f"alignement : {n_sombres} photo(s) sombre(s) éclaircie(s) pour la recherche des points")
    if n_masques:
        log(f"alignement : zones brûlées masquées sur {n_masques} photo(s) "
            f"(LED, projecteurs, reflets ; {np.mean(frac) * 100:.1f} % de l'image en moyenne)")
    avec_masques = bool(n_masques) or os.path.isdir(masks)
    if not avec_masques:
        shutil.rmtree(out_m, ignore_errors=True)
    with open(fait, "w", encoding="utf-8") as f:
        json.dump(dict(sombres=n_sombres, masques=avec_masques, saturees=n_masques), f)
    return out, out_m if avec_masques else ""


def run_sfm(image_dir, work, cfg, cap=None, threads=-1):
    al = cfg["alignement"]
    poses = arm.ar_poses(cap) if cap else {}
    mode = matching_mode(cap or {"images": []}, cfg, poses)
    dev = _device(cfg)
    db = os.path.join(work, "database.db")
    sparse = os.path.join(work, "sparse")
    os.makedirs(sparse, exist_ok=True)
    reader = pycolmap.ImageReaderOptions()
    reader.camera_model = al["modele_camera"]
    # photos pour la recherche des points : sombres éclaircies, zones brûlées masquées
    sfm_dir, masks = preparer_sfm(image_dir, work, cfg, cap)
    if masks:
        reader.mask_path = masks  # zones à 0 (personnes, zones brûlées) ignorées par l'alignement
    camera_mode = al["mode_camera"]
    known = app_intrinsics(cap) if (cap and al["intrinseques_app"]) else None
    params_app = ""
    if known:
        # photos de l'app : focale et centre connus par ARKit (les JPEG n'ont pas d'EXIF de focale)
        f, cx, cy = known
        extra = {"SIMPLE_PINHOLE": "", "PINHOLE": None, "SIMPLE_RADIAL": ",0", "RADIAL": ",0,0"}.get(al["modele_camera"])
        if extra is not None:
            params_app = f"{f},{cx},{cy}{extra}"
            camera_mode = "SINGLE"
            log(f"intrinsèques de l'app : f={f:.1f} px, centre ({cx:.1f}, {cy:.1f})")
    # GPU par COLMAP CUDA (colmap.exe) quand pycolmap n'a pas CUDA (Windows) ; repli processeur
    gpu = None if dev == pycolmap.Device.cuda else cmx.choisir(cfg, log)
    n_img = len(cap["images"]) if cap else len(os.listdir(image_dir))
    av.etape("points")  # avancement : lignes « Processed file [i/n] » de COLMAP, lues par l'appli
    gi = al.get("gpu_index", 0)
    # une caméra par vidéo (même objectif pour toutes ses images), le reste selon mode_camera
    # lots d'extraction (noms, mode de caméra, paramètres de départ) : une caméra par vidéo ;
    # photos de l'iPhone (focale ARKit) ; photos d'autres appareils jointes au scan (vcap ≥ 0.16.0)
    groupes = groupes_camera(cap)
    dans_groupes = {f for v in groupes.values() for f in v}
    ims = (cap or {}).get("images", [])
    reste = [e["file"] for e in ims if e["file"] not in dans_groupes and not e.get("ajout")]
    autres = [e["file"] for e in ims if e["file"] not in dans_groupes and e.get("ajout")]
    lots = [(sorted(v), "SINGLE", params_groupe(cap, g, al["modele_camera"])) for g, v in groupes.items()]
    if not groupes and not autres:
        lots = [([], camera_mode, params_app)]
    else:
        if reste:
            lots.append((reste, camera_mode, params_app))
        if autres:
            lots.append((autres, al["mode_camera"], ""))
    if groupes:
        log(f"{len(groupes)} vidéo(s) : une caméra par vidéo")
    if gpu:
        try:
            for k, (noms, mode_c, params) in enumerate(lots):
                liste = ""
                if noms:
                    liste = os.path.join(work, f"liste_photos_{k}.txt")
                    with open(liste, "w", encoding="utf-8") as f:
                        f.writelines(n + "\n" for n in noms)
                cmx.extraire(gpu, db, sfm_dir, al["modele_camera"], mode_c, params, masks,
                             al["points_par_photo"], log, gi, image_list=liste)
        except Exception as e:  # noqa: BLE001
            log(f"COLMAP CUDA en échec ({e}) : extraction refaite sur le processeur")
            gpu = None
            if os.path.exists(db):
                os.remove(db)
    if not gpu:
        ext = pycolmap.FeatureExtractionOptions()
        ext.num_threads = threads
        ext.sift.max_num_features = al["points_par_photo"]
        if al.get("taille_max_px", 0) > 0:  # photos réduites pour l'extraction (contrôle rapide)
            ext.max_image_size = int(al["taille_max_px"])
        for noms, mode_c, params in lots:
            reader.camera_params = params
            pycolmap.extract_features(db, sfm_dir, image_names=noms, camera_mode=getattr(pycolmap.CameraMode, mode_c),
                                      reader_options=reader, extraction_options=ext, device=dev)
    log("points d'intérêt extraits" + (" (GPU)" if gpu else ""))
    av.etape("appariement")
    mopt = pycolmap.FeatureMatchingOptions()
    mopt.num_threads = threads
    # graine fixe (banc de mesure) : RANSAC de vérification et reconstruction reproductibles
    graine = int(al.get("graine", -1))
    vopt = pycolmap.TwoViewGeometryOptions()
    if graine >= 0:
        vopt.ransac.random_seed = graine
        pycolmap.set_random_seed(graine)
        # l'apparieur approché de COLMAP sur processeur varie d'un passage à l'autre quand il
        # tourne sur plusieurs fils (salle difficile : précision 84 à 91 avec le même moteur) ;
        # sur un seul fil il est identique d'un passage à l'autre (l'apparieur exact l'était
        # aussi, mais 15 fois plus lent : 3 h 47 pour une salle en CI)
        mopt.num_threads = 1

    def apparier(sur_gpu, sur_cpu):
        nonlocal gpu
        if gpu:
            try:
                sur_gpu()
                return
            except Exception as e:  # noqa: BLE001
                log(f"COLMAP CUDA en échec ({e}) : appariement sur le processeur")
                gpu = None
        sur_cpu()
    if mode == "ar" and poses:
        pairs = arm.ar_pairs(cap, poses, al["voisins_ar"], al["angle_voisins_ar_deg"],
                             seq_overlap=5, junction=al["raccord_photos"],
                             video_overlap=al["recouvrement_sequentiel"],
                             video_raccord_pas=al.get("video_raccord_pas", 6))
        pp = os.path.join(work, "paires_ar.txt")
        with open(pp, "w", encoding="utf-8") as f:
            f.writelines(f"{a} {b}\n" for a, b in pairs)
        n = len(cap["images"])
        log(f"appariement guidé par les poses AR : {len(pairs)} paires (exhaustif : {n * (n - 1) // 2})")
        po = pycolmap.ImportedPairingOptions()
        po.match_list_path = pp
        apparier(lambda: cmx.apparier_paires(gpu, db, pp, log, gi),
                 lambda: pycolmap.match_image_pairs(db, matching_options=mopt, pairing_options=po, verification_options=vopt, device=dev))
        frames = {p[0] for p in poses.values()}
        if al["raccord_images_semblables"] > 0 and (len(frames) > 1 or len(poses) < n):
            tree = vocab_tree(al["arbre_vocabulaire"])
            if tree:
                vo = pycolmap.VocabTreePairingOptions()
                vo.vocab_tree_path = tree
                vo.num_images = al["raccord_images_semblables"]
                apparier(lambda: cmx.apparier_semblables(gpu, db, tree, vo.num_images, log, gi),
                         lambda: pycolmap.match_vocabtree(db, matching_options=mopt, pairing_options=vo,
                                                          verification_options=vopt, device=dev))
                log(f"raccord entre repères AR : {vo.num_images} images semblables par photo")
    elif mode == "semblables" and vocab_tree(al["arbre_vocabulaire"]):
        # photos sans ordre : chaque photo comparée aux plus semblables (arbre de vocabulaire)
        vo = pycolmap.VocabTreePairingOptions()
        vo.vocab_tree_path = vocab_tree(al["arbre_vocabulaire"])
        vo.num_images = max(30, al["raccord_images_semblables"] * 2)
        log(f"appariement par images semblables : {vo.num_images} par photo")
        apparier(lambda: cmx.apparier_semblables(gpu, db, vo.vocab_tree_path, vo.num_images, log, gi),
                 lambda: pycolmap.match_vocabtree(db, matching_options=mopt, pairing_options=vo, verification_options=vopt, device=dev))
    elif mode == "sequential":
        po = pycolmap.SequentialPairingOptions()
        po.overlap = al["recouvrement_sequentiel"]
        po.quadratic_overlap = True
        apparier(lambda: cmx.apparier_sequentiel(gpu, db, po.overlap, True, log, gi),
                 lambda: pycolmap.match_sequential(db, matching_options=mopt, pairing_options=po, verification_options=vopt, device=dev))
    else:
        apparier(lambda: cmx.apparier_exhaustif(gpu, db, log, gi),
                 lambda: pycolmap.match_exhaustive(db, matching_options=mopt, verification_options=vopt, device=dev))
    log("appariement terminé")
    av.etape("alignement")
    vues = [0]

    def suivante():
        vues[0] += 1
        av.progres(vues[0], n_img)
    iopt = pycolmap.IncrementalPipelineOptions()
    if graine >= 0:
        iopt.random_seed = graine
        iopt.num_threads = 1
    try:
        recs = pycolmap.incremental_mapping(db, image_dir, sparse, options=iopt, next_image_callback=suivante)
    except TypeError:  # pycolmap sans rappel
        recs = pycolmap.incremental_mapping(db, image_dir, sparse, options=iopt)
    rec = max(recs.values(), key=lambda r: r.num_reg_images())
    return rec


class Cam:
    """Caméra d'une photo alignée (convention COLMAP : x droite, y bas, z avant)."""

    def __init__(self, image, camera):
        pose = image.cam_from_world
        pose = pose() if callable(pose) else pose
        self.R = np.array(pose.rotation.matrix())
        self.t = np.array(pose.translation)
        self.C = -self.R.T @ self.t
        p = np.array(camera.params)
        self.f, self.cx, self.cy = p[0], p[1], p[2]
        self.k = p[3] if len(p) > 3 else 0.0
        self.k2 = p[4] if len(p) > 4 else 0.0
        self.w, self.h = camera.width, camera.height
        self.name = image.name

    def K_cv(self):
        # COLMAP : centre du premier pixel en (0.5, 0.5) ; OpenCV : en (0, 0)
        return np.array([[self.f, 0, self.cx - 0.5], [0, self.f, self.cy - 0.5], [0, 0, 1]])

    def project(self, P):
        """P (..., 3) monde COLMAP -> u, v pixels OpenCV, profondeur."""
        X = P @ self.R.T + self.t
        z = X[..., 2]
        zs = np.where(z > 1e-6, z, 1e-6)
        xn, yn = X[..., 0] / zs, X[..., 1] / zs
        r2 = xn * xn + yn * yn
        fac = 1 + self.k * r2 + self.k2 * r2 * r2
        u = self.f * xn * fac + self.cx - 0.5
        v = self.f * yn * fac + self.cy - 0.5
        return u, v, z


# ---------------------------------------------------------------------------
# 2. Échelle par mires ChArUco
# ---------------------------------------------------------------------------

def spec_mires(ec, app=None):
    """Mires à chercher : celles des réglages du traitement ([echelle], toutes les mires
    imprimables M2), plus celles que déclare l'app. Un côté de carré mesuré et saisi dans
    l'app (différent de la valeur d'usine 50 mm) s'applique à ses mires."""
    firsts = [int(b) for b in ec["mires"]]
    par = ec.get("carres_m_par_mire") or []
    sq = [float(par[k]) if k < len(par) and par[k] else float(ec["carre_m"]) for k in range(len(firsts))]
    dic = ec["dictionnaire"]
    if app:
        for k, b in enumerate(app.get("boards", [])):
            b = int(b)
            if b not in firsts:
                firsts.append(b)
                sq.append(float(app.get("square_m", ec["carre_m"])))
            elif (abs(float(app.get("square_m", 0.05)) - 0.05) > 1e-6
                  and abs(float(app["square_m"]) - float(ec["carre_m"])) > 1e-6):
                sq[firsts.index(b)] = float(app["square_m"])
        tailles = {"DICT_5X5_50": 50, "DICT_5X5_100": 100, "DICT_5X5_250": 250, "DICT_5X5_1000": 1000}
        if tailles.get(app.get("dictionary"), 0) > tailles.get(dic, 0):
            dic = app["dictionary"]  # même famille : les petits dictionnaires sont le début des grands
    return dict(squares=ec["carres"], square_m=float(ec["carre_m"]), squares_m=sq,
                marker_m=float(ec["marqueur_m"]), dictionary=dic, boards=firsts)


def charuco_scale(image_dir, cams, spec, min_views=3):
    """Échelle par les mires ChArUco. Chaque mire peut avoir son propre côté de carré
    (spec["squares_m"], aligné sur spec["boards"]) : mires A3 et A4 mêlées dans un même lieu."""
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, spec["dictionary"]))
    sx, sy = spec["squares"]
    per_board = (sx * sy) // 2
    firsts = list(spec["boards"])
    sq = list(spec.get("squares_m") or [spec["square_m"]] * len(firsts))
    ratio = spec["marker_m"] / spec["square_m"]
    boards = [cv2.aruco.CharucoBoard((sx, sy), sq[k], sq[k] * ratio, d,
                                     np.arange(first, first + per_board)) for k, first in enumerate(firsts)]
    dets = [cv2.aruco.CharucoDetector(b) for b in boards]
    marq = cv2.aruco.ArucoDetector(d)
    obs = {}
    for cam in cams.values():
        gray = cv2.imread(os.path.join(image_dir, cam.name), cv2.IMREAD_GRAYSCALE)
        mc, mi, _ = marq.detectMarkers(gray)  # une seule détection des marqueurs pour toutes les mires
        if mi is None or len(mi) < 2:
            continue
        mi = mi.ravel()
        for bi, det in enumerate(dets):
            sel = np.where((mi >= firsts[bi]) & (mi < firsts[bi] + per_board))[0]
            if len(sel) < 2:
                continue
            cc, ci, _, _ = det.detectBoard(gray, markerCorners=tuple(mc[i] for i in sel),
                                           markerIds=mi[sel].reshape(-1, 1).astype(np.int32))
            if ci is None or len(ci) < 4:
                continue
            pts = cv2.undistortPoints(cc.reshape(-1, 1, 2).astype(np.float64), cam.K_cv(),
                                      np.array([cam.k, cam.k2, 0, 0])).reshape(-1, 2)
            for (x, y), i in zip(pts, ci.ravel()):
                obs.setdefault((bi, int(i)), []).append((cam, x, y))
    X = {}
    for key, lst in obs.items():
        if len(lst) < min_views:
            continue
        A = []
        for cam, x, y in lst:
            P = np.hstack([cam.R, cam.t[:, None]])
            A.append(x * P[2] - P[0])
            A.append(y * P[2] - P[1])
        _, _, vt = np.linalg.svd(np.array(A))
        h = vt[-1]
        X[key] = h[:3] / h[3]
    nx = sx - 1
    rap = []  # côté réel / côté reconstruit, pour chaque paire de coins voisins
    for (bi, i), p in X.items():
        r, c = divmod(i, nx)
        for j in ((i + 1) if c + 1 < nx else None, i + nx if r + 1 < sy - 1 else None):
            if j is not None and (bi, j) in X:
                rap.append(sq[bi] / max(np.linalg.norm(X[(bi, j)] - p), 1e-12))
    if len(rap) < 6:
        return None, None, 0, {}
    rap = np.array(rap)
    s = float(np.median(rap))
    resid = float(np.median(np.abs(s / rap - 1)) * 100)
    vues = sorted({bi for bi, _ in X})
    log(f"mires vues : {', '.join(str(b + 1) for b in vues)} sur {len(firsts)} déclarées")
    return s, resid, len(X), X


# ---------------------------------------------------------------------------
# 3. Repère de l'add-on et géométrie
# ---------------------------------------------------------------------------

def ransac_plane(P, thresh, iters=1500, normal_ok=None, rng=None):
    """Plan dominant ; normal_ok(n) filtre l'orientation admise (mur vertical, etc.)."""
    rng = rng or np.random.default_rng(0)
    best, best_n = None, -1
    for _ in range(iters):
        a, b, c = P[rng.choice(len(P), 3, replace=False)]
        n = np.cross(b - a, c - a)
        nn = np.linalg.norm(n)
        if nn < 1e-9:
            continue
        n /= nn
        if normal_ok is not None and not normal_ok(n):
            continue
        inl = np.abs((P - a) @ n) < thresh
        if inl.sum() > best_n:
            best, best_n = inl, inl.sum()
    Q = P[best]
    c = Q.mean(0)
    n = np.linalg.svd(Q - c)[2][-1]
    return n, c, best


def surface_points(rec, image_ids):
    ids = set(image_ids)
    pts = []
    for p in rec.points3D.values():
        if any(el.image_id in ids for el in p.track.elements):
            pts.append(p.xyz)
    return np.array(pts)


def segment_planes(P, Z, tol, iters, min_pts, max_planes=10):  # noqa: D401
    """Plans dominants d'un nuage sans surfaces étiquetées : RANSAC successif.

    Renvoie [(n, c, points, horizontal)] du plus grand au plus petit.
    """
    out, rest = [], P
    rng = np.random.default_rng(1)
    for _ in range(max_planes):
        if len(rest) < max(min_pts, 30):
            break
        n, c, inl = ransac_plane(rest, tol, iters, rng=rng)
        if inl.sum() < min_pts:
            break
        horiz = abs(n @ Z) > 0.95
        vert = abs(n @ Z) < 0.15
        if horiz or vert:
            out.append((n, c, rest[inl], horiz))
        rest = rest[~inl]
    return out


def _surfaces_requises(planes, keys, ids_for):
    """Arrêt explicite (au lieu d'une KeyError) quand une surface n'a pas assez de points."""
    manque = [k for k in keys if k not in planes]
    if manque:
        detail = ", ".join(f"{k} ({len(ids_for(k) or [])} photo(s) alignée(s))" for k in manque)
        raise SystemExit(f"Surface introuvable : {detail}. Les photos de ces surfaces ne se sont pas "
                         "alignées ou sont trop peu nombreuses : reprendre ces bandes, ou vérifier "
                         "l'export de l'app (focale ARKit, poses AR).")


def type_de_lieu(cap, cfg):
    """« salle » (boîte à 4 murs) ou « complexe » (arène, Zénith…) : [lieu] type, ou en
    « auto » le type choisi dans l'app (capture.json, lieu.type, app ≥ 0.8.0)."""
    t = str(cfg.get("lieu", {}).get("type", "auto"))
    if t == "auto":
        t = str((cap.get("lieu") or {}).get("type", "salle"))
    return "complexe" if t == "complexe" else "salle"


def room_frame(rec, cams, cap, s, cfg, image_dir=None):
    g = cfg["geometrie"]
    tol = math.radians(g["tolerance_angle_deg"])
    ctol, stol = math.cos(tol), math.sin(tol)
    """Rotation A (lignes = X, Y, Z dans le monde COLMAP), translation, dimensions."""
    by_name = {c.name: iid for iid, c in cams.items()}
    meta = {e["file"]: e for e in cap["images"]}
    # gravité moyenne mesurée par l'IMU
    downs = []
    for iid, cam in cams.items():
        grav = meta.get(cam.name, {}).get("gravity_cam")
        if grav:
            downs.append(cam.R.T @ np.array(grav))
    hero = next((cams[by_name[e["file"]]] for e in cap["images"]
                 if e["role"] == "hero" and e["file"] in by_name), None)
    verticale_photos = hero is None and not downs

    def ids_for(surface):
        return [by_name[e["file"]] for e in cap["images"]
                if e.get("surface") == surface and e["file"] in by_name]

    # surfaces étiquetées par l'app (passe Bandes) ; sinon, découpage géométrique du nuage
    tagged = all(ids_for(k) for k in ("sol", "plafond", "mur_fond")) and hero is not None

    if downs:
        down = np.mean(downs, 0)
        Z = -down / np.linalg.norm(down)
        vertical_method = "gravité mesurée (IMU)"
    elif verticale_photos:
        # ni app ni photo maîtresse (photos en vrac, vidéo) : haut moyen des photos, puis le sol
        Z, vertical_method, _ = esm.verticale_photos(rec, cams, s, cfg, ransac_plane, image_dir)
    else:
        # sans app : la photo maîtresse est prise de niveau (fiche P1), puis le sol affine
        up = -(hero.R.T @ np.array([0.0, 1.0, 0.0]))
        Z = up / np.linalg.norm(up)
        vertical_method = "photo maîtresse de niveau"
        sol_ids = ids_for("sol")
        if sol_ids:
            P = surface_points(rec, sol_ids) * s
            if len(P) >= 30:
                c20 = math.cos(math.radians(20))
                n, c, _ = ransac_plane(P, g["tolerance_plan_m"], g["iterations_ransac"],
                                       normal_ok=lambda n: abs(n @ Z) > c20)
                Z = n if n @ Z > 0 else -n
                vertical_method = "plan du sol"

    planes = {}
    if not tagged or type_de_lieu(cap, cfg) == "complexe":
        return _room_frame_geometric(rec, cams, s, cfg, Z, hero, vertical_method,
                                     complexe=type_de_lieu(cap, cfg) == "complexe")

    def fit(key, normal_ok):
        ids = ids_for(key)
        if not ids:
            return
        P = surface_points(rec, ids) * s
        if len(P) < 30:
            return
        n, c, inl = ransac_plane(P, g["tolerance_plan_m"], g["iterations_ransac"], normal_ok=normal_ok)
        planes[key] = dict(n=n, c=c, P=P[inl], count=int(inl.sum()))

    horizontal = lambda n: abs(n @ Z) > ctol  # noqa: E731
    vertical = lambda n: abs(n @ Z) < stol  # noqa: E731
    fit("sol", horizontal)
    fit("plafond", horizontal)
    # la photo maîtresse vise le mur du fond : son axe horizontal départage les murs
    fwd = hero.R.T @ np.array([0.0, 0.0, 1.0])
    yh = fwd - (fwd @ Z) * Z
    yh /= np.linalg.norm(yh)
    fit("mur_fond", lambda n: vertical(n) and abs(n @ yh) > 0.9)
    _surfaces_requises(planes, ["mur_fond"], ids_for)
    nb = planes["mur_fond"]["n"]
    nb = nb - (nb @ Z) * Z
    Y = nb / np.linalg.norm(nb)
    if Y @ (planes["mur_fond"]["c"] - hero.C * s) < 0:
        Y = -Y
    X = np.cross(Y, Z)
    fit("mur_gauche", lambda n: vertical(n) and abs(n @ X) > ctol)
    fit("mur_droit", lambda n: vertical(n) and abs(n @ X) > ctol)
    fit("mur_entree", lambda n: vertical(n) and abs(n @ Y) > ctol)
    _surfaces_requises(planes, ["sol", "plafond", "mur_gauche", "mur_droit"], ids_for)
    A = np.vstack([X, Y, Z])
    q = {k: v["P"] @ A.T for k, v in planes.items()}
    z0 = np.median(q["sol"][:, 2])
    Hh = np.median(q["plafond"][:, 2]) - z0
    xl, xr = np.median(q["mur_gauche"][:, 0]), np.median(q["mur_droit"][:, 0])
    # le mur du fond est souvent uni (peu de points) : les surfaces voisines s'arrêtent
    # contre lui, leur extrémité en profondeur le situe aussi
    adj = np.concatenate([q[k][:, 1] for k in ("sol", "plafond", "mur_gauche", "mur_droit") if k in q])
    y_adj = float(np.percentile(adj, g["percentile_extremite"]))
    if planes.get("mur_fond", {}).get("count", 0) >= g["points_min_mur_fond"]:
        yb, back_method = float(np.median(q["mur_fond"][:, 1])), "plan du mur du fond"
    else:
        yb, back_method = y_adj, "extrémité des surfaces voisines (mur du fond peu texturé)"
    hero_y = (A @ (hero.C * s))[1]
    if "mur_entree" in q:
        ye, entry = np.median(q["mur_entree"][:, 1]), "mesuré"
    else:
        ye, entry = hero_y - 1.0, "estimé (pas de photo du mur d'entrée)"
    t = -np.array([(xl + xr) / 2, ye, z0])
    dims = dict(width=float(xr - xl), height=float(Hh), depth=float(yb - ye))
    def ref_axis(k):
        if k in ("sol", "plafond"):
            return Z
        return Y if k in ("mur_fond", "mur_entree") else X

    tilt = {k: float(np.degrees(np.arccos(min(1.0, abs(float(v["n"] @ ref_axis(k)))))))
            for k, v in planes.items()}
    return A, t, dims, dict(entry=entry, back_wall=back_method, vertical=vertical_method, plane_tilt_deg=tilt,
                            plane_points={k: v["count"] for k, v in planes.items()})


def _room_frame_geometric(rec, cams, s, cfg, Z, hero, vertical_method, complexe=False):
    """Repère et dimensions sans surfaces étiquetées (capture sans mur LED, ou mur choisi après coup).

    Sol = plan horizontal le plus bas, plafond = le plus haut. Axe Y : visée de la photo
    maîtresse si elle existe (mur LED devant), sinon normale du plus grand mur.
    Lieu complexe (arène, Zénith) : le mur le plus proche du centre est souvent le garde-corps
    du terrain et le premier plan horizontal haut une coursive ; les dimensions sont alors
    l'étendue entière du lieu (percentile_enveloppe du nuage, ou la paroi la plus éloignée).
    """
    g = cfg["geometrie"]
    P = np.array([p.xyz for p in rec.points3D.values()]) * s
    if complexe:
        # sièges, bardage et barrières se répètent : deux photos seules s'accordent sur un faux point,
        # parfois à des centaines de mètres (salle de 600 m) ; trois photos ne s'y trompent guère
        n3 = np.array([len({e.image_id for e in p.track.elements}) >= 3 for p in rec.points3D.values()])
        if n3.sum() >= max(500, 0.3 * len(P)):
            P = P[n3]
    segs = segment_planes(P, Z, g["tolerance_plan_m"], g["iterations_ransac"], g["points_min_plan"],
                          max_planes=g.get("plans_max_segmentation", 20))
    hz = [x for x in segs if x[3]]
    vt = [x for x in segs if not x[3]]
    replis = []
    log(f"repère : {len(segs)} plans ({len(hz)} horizontaux, {len(vt)} verticaux) dans {len(P)} points")
    if not hz:
        # sol peu texturé (pas de plan dans le nuage clairsemé) : le bas du nuage fait le sol
        hz_all = P @ Z
        z1 = float(np.percentile(hz_all, 1.0))
        hz = [(Z, None, P[np.abs(hz_all - z1) < 0.05], True)]
        replis.append("sol pris au bas du nuage (aucun plan horizontal)")
    # le sol est sous les appareils : si aucun plan horizontal n'y est (parquet uni ou brillant), le plus bas
    # trouvé est le toit ou une poutre (arène de synthèse : sol placé 12 m trop haut)
    zc = float(np.median([(c.C * s) @ Z for c in cams.values()]))
    if min(float(np.median(x[2] @ Z)) for x in hz) > zc:
        hz_all = P @ Z
        b = np.bincount(((hz_all[(hz_all > zc - 3) & (hz_all < zc - 0.5)] - zc + 3) / 0.02).astype(int), minlength=125)
        if b.sum() >= 30:
            z1 = zc - 3 + (int(np.convolve(b, [1, 2, 1], mode="same").argmax()) + 0.5) * 0.02
            hz.append((Z, None, P[np.abs(hz_all - z1) < 0.04], True))
            replis.append("sol pris dans la couche de points la plus fournie sous les appareils")
    if not vt and hero is None:
        # murs unis (ETH3D kicker : aucun plan vertical) : axes du nuage vu de dessus
        Q = P - P.mean(0)
        Qh = Q - np.outer(Q @ Z, Z)
        w_, v_ = np.linalg.eigh(Qh.T @ Qh)
        d0 = v_[:, -1] - (v_[:, -1] @ Z) * Z
        vt_axe = d0 / np.linalg.norm(d0)
        replis.append("axes de la salle tirés de l'étendue du nuage (aucun mur plan)")
    elif not vt:
        raise SystemExit("Murs introuvables dans le nuage de points")
    if replis:
        log("repère : " + " ; ".join(replis))
    heights = [float(np.median(x[2] @ Z)) for x in hz]
    z_floor = min(heights)
    floor = hz[int(np.argmin(heights))]
    ceils = [(h, x) for h, x in zip(heights, hz) if h > z_floor + 1.5]
    cams_C = np.array([c.C for c in cams.values()]) * s
    if hero is not None:
        fwd = hero.R.T @ np.array([0.0, 0.0, 1.0])
        axis_method = "visée de la photo maîtresse (mur LED devant)"
    elif vt:
        n0 = vt[0][0]
        fwd = n0
        axis_method = "plus grand mur (pas de mur LED désigné)"
    else:
        fwd = vt_axe
        axis_method = "étendue du nuage (aucun mur plan)"
    yh = fwd - (fwd @ Z) * Z
    Y = yh / np.linalg.norm(yh)
    # aligne Y sur le mur vertical le plus proche de cette direction
    best = max(vt, key=lambda x: abs(x[0] @ Y) * len(x[2]) if abs(x[0] @ Y) > 0.9 else 0) if vt else None
    if best is not None and abs(best[0] @ Y) > 0.9:
        nb = best[0] - (best[0] @ Z) * Z
        nb /= np.linalg.norm(nb)
        Y = nb if nb @ Y > 0 else -nb
    X = np.cross(Y, Z)
    A = np.vstack([X, Y, Z])
    centre = (A @ (hero.C * s)) if hero is not None else (cams_C @ A.T).mean(0)
    walls = {"x": [], "y": []}
    for n, c, pts, _ in vt:
        q = pts @ A.T
        if abs(n @ X) > 0.9:
            walls["x"].append(float(np.median(q[:, 0])))
        elif abs(n @ Y) > 0.9:
            walls["y"].append(float(np.median(q[:, 1])))
    xs, ys = walls["x"], walls["y"]
    qa = P @ A.T
    def side(vals, c, sign, coord):
        cand = [v for v in vals if (v - c) * sign > 0.3]
        if cand:
            return (min if sign > 0 else max)(cand), "plan"
        return float(np.percentile(qa[:, coord], 99.5 if sign > 0 else 0.5)), "extrémité du nuage"
    # lieu complexe, ou pas de photo maîtresse (photos en vrac, vidéo) : rien ne dit où est le public,
    # le plan vertical le plus proche du centre des photos est souvent un volume (gradin, régie) ;
    # la paroi la plus éloignée fait le mur (salle de synthèse en vrac : profondeur 3,2 m au lieu de 8)
    pe = g.get("percentile_enveloppe", 99.8)

    def side_loin(vals, c, sign, coord):  # la paroi la plus éloignée, sinon l'étendue
        ext = float(np.percentile(qa[:, coord], pe if sign > 0 else 100 - pe))
        cand = [v for v in vals if (v - c) * sign > 0.3 and (v - ext) * sign > -0.5]
        if cand:
            return (max if sign > 0 else min)(cand), "paroi la plus éloignée"
        return ext, "étendue du nuage" + (" (lieu complexe)" if complexe else "")

    def boite(f):
        return (*f(xs, centre[0], -1, 0), *f(xs, centre[0], 1, 0), *f(ys, centre[1], 1, 1), *f(ys, centre[1], -1, 1))

    b = boite(side_loin if complexe or hero is None else side)
    # une photo est prise DANS la salle : si la boîte en laisse dehors, ses « murs » sont des
    # volumes (salle aux murs unis : gradin et régie pris pour les murs, 1,4 m de profondeur au lieu de 8)
    Ca = cams_C @ A.T
    dehors = (Ca[:, 0] < b[0] - 0.1) | (Ca[:, 0] > b[2] + 0.1) | (Ca[:, 1] > b[4] + 0.1) | (Ca[:, 1] < b[6] - 0.1)
    if dehors.mean() > 0.05 and not (complexe or hero is None):
        b = boite(side_loin)
        replis.append(f"murs pris au plus loin ({100 * dehors.mean():.0f} % des photos étaient hors de la boîte)")
        log("repère : " + replis[-1])
    xl, ml, xr, mr, yb, mb, ye, me = b
    z0 = float(np.median(floor[2] @ Z))
    if complexe:   # toit : le plus haut plan horizontal, ou l'étendue (plein air : haut des tribunes)
        top = float(np.percentile(qa[:, 2], g.get("percentile_enveloppe", 99.8)))
        Hh = max([top] + [h for h, _ in ceils]) - z0
    else:
        Hh = (min(h for h, _ in ceils) - z0) if ceils else float(np.percentile(qa[:, 2], 99.5)) - z0
    t = -np.array([(xl + xr) / 2, ye, z0])
    dims = dict(width=float(xr - xl), height=float(Hh), depth=float(yb - ye))
    return A, t, dims, dict(entry=me, back_wall=mb, vertical=vertical_method, axis=axis_method,
                            segmentation="géométrique (surfaces non étiquetées)", replis=replis,
                            plane_points={f"plan_{i}": int(len(x[2])) for i, x in enumerate(segs)})


class Frame:
    """room = A @ (s * p_colmap) + t"""

    def __init__(self, s, A, t):
        self.s, self.A, self.t = s, A, t

    def to_colmap(self, Q):
        return ((Q - self.t) @ self.A) / self.s

    def to_room(self, P):
        return (self.s * P) @ self.A.T + self.t


# ---------------------------------------------------------------------------
# 4. Photo maîtresse
# ---------------------------------------------------------------------------

def export_hero(cam, frame, image_dir, out_path):
    img = cv2.imread(os.path.join(image_dir, cam.name), cv2.IMREAD_COLOR)
    newK = np.array([[cam.f, 0, (cam.w - 1) / 2], [0, cam.f, (cam.h - 1) / 2], [0, 0, 1]])
    m1, m2 = cv2.initUndistortRectifyMap(cam.K_cv(), np.array([cam.k, cam.k2, 0, 0]), None, newK,
                                         (cam.w, cam.h), cv2.CV_32FC1)
    cv2.imwrite(out_path, cv2.remap(img, m1, m2, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE))
    R_wc_blender = frame.A @ cam.R.T @ np.diag([1, -1, -1])
    C = frame.to_room(cam.C[None])[0]
    M = np.eye(4)
    M[:3, :3], M[:3, 3] = R_wc_blender, C
    lens = cam.f / max(cam.w, cam.h) * 36.0
    return dict(resolution=[cam.w, cam.h], lens_mm=float(lens), sensor_width_mm=36.0,
                sensor_fit="HORIZONTAL" if cam.w >= cam.h else "VERTICAL",
                shift=[0.0, 0.0], matrix_world=M.round(6).tolist())


# ---------------------------------------------------------------------------
# 5. Textures orthogonales
# ---------------------------------------------------------------------------

def band_surfaces(W, H, D, B):
    w2 = W / 2
    return {
        "sol": ((-w2, D - B, 0), (W, 0, 0), (0, B, 0), (0, 0, 1)),
        "plafond": ((-w2, D - B, H), (W, 0, 0), (0, B, 0), (0, 0, -1)),
        "mur_gauche": ((-w2, D - B, 0), (0, B, 0), (0, 0, H), (1, 0, 0)),
        "mur_droit": ((w2, D, 0), (0, -B, 0), (0, 0, H), (-1, 0, 0)),
        "mur_fond": ((-w2, D, 0), (W, 0, 0), (0, 0, H), (0, -1, 0)),
    }


def venue_surfaces(W, H, D):
    w2 = W / 2
    s = band_surfaces(W, H, D, D)
    s["mur_entree"] = ((w2, 0, 0), (-W, 0, 0), (0, 0, H), (0, 1, 0))
    return s


def texel_grid(origin, u, v, mm_per_px):
    o, u, v = (np.array(x, float) for x in (origin, u, v))
    nx = max(2, int(round(np.linalg.norm(u) * 1000 / mm_per_px)))
    ny = max(2, int(round(np.linalg.norm(v) * 1000 / mm_per_px)))
    a = (np.arange(nx) + 0.5) / nx
    b = 1 - (np.arange(ny) + 0.5) / ny  # ligne 0 = haut de l'image = v = 1
    return o + a[None, :, None] * u + b[:, None, None] * v


def srgb_to_lin(x):
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def lin_to_srgb(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1 / 2.4) - 0.055)


_img_cache = {}


def load_lin(image_dir, name):
    """Photo en linéaire et poids de masque (0 sur les personnes, 1 ailleurs)."""
    if name not in _img_cache:
        if len(_img_cache) > 12:
            _img_cache.clear()
        img = cv2.imread(os.path.join(image_dir, name), cv2.IMREAD_COLOR).astype(np.float32) / 255
        mp = os.path.join(os.path.dirname(image_dir), "masques", name + ".png")
        keep = None
        if os.path.isfile(mp):
            keep = (cv2.imread(mp, cv2.IMREAD_GRAYSCALE) > 127).astype(np.float32)
        _img_cache[name] = (srgb_to_lin(img).astype(np.float32), keep)
    return _img_cache[name]


def ortho_texture(Q, normal, cams, frame, image_dir, gains=None, power=6):  # noqa: C901
    """Fusionne les photos sur une grille de points Q (ny, nx, 3) en repère salle."""
    n = np.array(normal, float)
    P = frame.to_colmap(Q.reshape(-1, 3)).reshape(Q.shape)
    acc = np.zeros(Q.shape[:2] + (3,), np.float32)
    wsum = np.zeros(Q.shape[:2], np.float32)
    best_gsd = np.full(Q.shape[:2], np.inf, np.float32)
    for cam in cams:
        u, v, z = cam.project(P)
        Croom = frame.to_room(cam.C[None])[0]
        d = Croom - Q
        dist = np.linalg.norm(d, axis=-1)
        cos = (d @ n) / dist
        inside = (z > 0.05) & (u >= 0) & (v >= 0) & (u <= cam.w - 1) & (v <= cam.h - 1) & (cos > 0.25)
        if not inside.any():
            continue
        border = np.minimum.reduce([u, v, cam.w - 1 - u, cam.h - 1 - v]) / 100.0
        gsd = dist / (cam.f * frame.s / frame.s) / np.maximum(cos, 1e-3)  # m par pixel
        wgt = np.where(inside, np.clip(border, 0, 1) * (1.0 / gsd) ** power, 0).astype(np.float32)
        wgt /= max(wgt.max(), 1e-30)
        img, keep = load_lin(image_dir, cam.name)
        col = cv2.remap(img, u.astype(np.float32), v.astype(np.float32), cv2.INTER_CUBIC,
                        borderMode=cv2.BORDER_REPLICATE)
        if keep is not None:  # personnes : aucune contribution
            k = cv2.remap(keep, u.astype(np.float32), v.astype(np.float32), cv2.INTER_NEAREST,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=1)
            wgt = wgt * k
            inside = inside & (k > 0.5)
        if gains is not None and cam.name in gains:
            col = col * gains[cam.name]
        # normalisation relative pour éviter les sous-dépassements
        acc *= 1.0
        acc += col * wgt[..., None] * 1e3
        wsum += wgt * 1e3
        best_gsd = np.where(inside, np.minimum(best_gsd, gsd), best_gsd)
    tex = acc / np.maximum(wsum, 1e-12)[..., None]
    return tex, wsum > 0, best_gsd


def save_png16(path, lin_bgr, bits=16):
    if bits == 8:
        cv2.imwrite(path, (lin_to_srgb(lin_bgr) * 255 + 0.5).astype(np.uint8))
    else:
        cv2.imwrite(path, (lin_to_srgb(lin_bgr) * 65535 + 0.5).astype(np.uint16))


# ---------------------------------------------------------------------------
# 6. Maillage du lieu entier (OBJ + glTF)
# ---------------------------------------------------------------------------

def write_venue(out_dir, surfaces, tex_files, formats=("obj", "glb")):
    os.makedirs(out_dir, exist_ok=True)
    obj = ["# vcap : lieu entier, mètres, Z vers le haut", "mtllib lieu.mtl"]
    mtl = []
    vi = 1
    for key, (o, u, v, _n) in surfaces.items():
        o, u, v = (np.array(x, float) for x in (o, u, v))
        for p in (o, o + u, o + u + v, o + v):
            obj.append("v %.5f %.5f %.5f" % tuple(p))
        obj += ["vt 0 0", "vt 1 0", "vt 1 1", "vt 0 1", f"usemtl {key}", f"o {key}",
                f"f {vi}/{vi} {vi+1}/{vi+1} {vi+2}/{vi+2} {vi+3}/{vi+3}"]
        vi += 4
        mtl += [f"newmtl {key}", "Ka 1 1 1", "Kd 1 1 1", f"map_Kd {tex_files[key]}", ""]
    with open(os.path.join(out_dir, "lieu.obj"), "w", encoding="utf-8") as f:
        f.write("\n".join(obj) + "\n")
    with open(os.path.join(out_dir, "lieu.mtl"), "w", encoding="utf-8") as f:
        f.write("\n".join(mtl))
    if "glb" not in formats:
        return
    try:
        import trimesh
        from PIL import Image
        scene = trimesh.Scene()
        for key, (o, u, v, _n) in surfaces.items():
            o, u, v = (np.array(x, float) for x in (o, u, v))
            verts = np.array([o, o + u, o + u + v, o + v])
            # glTF : Y vers le haut
            verts = verts[:, [0, 2, 1]] * np.array([1, 1, -1])
            uvs = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
            img = Image.open(os.path.join(out_dir, tex_files[key])).convert("RGB")
            mat = trimesh.visual.material.PBRMaterial(baseColorTexture=img, metallicFactor=0,
                                                      roughnessFactor=1)
            m = trimesh.Trimesh(verts, [[0, 1, 2], [0, 2, 3], [0, 2, 1], [0, 3, 2]],
                                visual=trimesh.visual.TextureVisuals(uv=uvs, material=mat),
                                process=False)
            scene.add_geometry(m, node_name=key)
        scene.export(os.path.join(out_dir, "lieu.glb"))
    except Exception as e:  # le glb est optionnel
        log("glb non écrit :", e)


# ---------------------------------------------------------------------------
# Programme principal
# ---------------------------------------------------------------------------

def build(cap_dir, out_path, cfg, work=None):
    t0 = time.time()
    tx, ec, vcfg = cfg["textures"], cfg["echelle"], cfg["lieu_entier"]
    band = tx["bande_m"]
    mm_per_px = tx["pitch_led_mm"] if tx["mm_par_px"] == 0 and tx["pitch_led_mm"] > 0 else tx["mm_par_px"]
    venue_mm = vcfg["mm_par_px"]
    bits = cfg["sortie"]["bits"]
    power = tx["poids_nettete"]
    log(f"vcap {__version__}, réglages : {', '.join(cfg['_sources'])}")
    av.AV.demarrer((cfg.get("avancement") or {}).get("poids"))
    av.etape("preparation")
    work = work or tempfile.mkdtemp(prefix="vcap_")
    os.makedirs(work, exist_ok=True)
    image_dir, cap = load_capture(cap_dir, work, cfg, log)
    cfg["lieu"]["type_effectif"] = type_de_lieu(cap, cfg)
    if cfg["lieu"]["type_effectif"] == "complexe":
        log("lieu complexe (arène, Zénith…) : étendue entière, contrôle sans boîte")
    chosen = cfg["lieu"].get("photo_maitresse") or ""
    if chosen:
        # mur LED choisi après la capture : une photo prise face au futur mur LED, de niveau
        names = {os.path.splitext(e["file"])[0]: e for e in cap["images"]}
        e = names.get(os.path.splitext(os.path.basename(chosen))[0])
        if e is None:
            raise SystemExit(f"Photo maîtresse « {chosen} » absente de la capture")
        for x in cap["images"]:
            if x["role"] == "hero":
                x["role"] = "link"
        e["role"] = "hero"
        log(f"photo maîtresse choisie : {e['file']} (le mur LED est celui qu'elle vise)")
    sparse = os.path.join(work, "sparse")
    models = [os.path.join(sparse, d) for d in sorted(os.listdir(sparse))
              if os.path.exists(os.path.join(sparse, d, "images.bin"))] if os.path.isdir(sparse) else []
    if models:
        rec = max((pycolmap.Reconstruction(m) for m in models), key=lambda r: r.num_reg_images())
        log("alignement existant réutilisé")
    else:
        rec = run_sfm(image_dir, work, cfg, cap)
    cams = {iid: Cam(img, rec.cameras[img.camera_id]) for iid, img in rec.images.items()
            if (img.has_pose() if callable(getattr(img, "has_pose", None)) else getattr(img, "has_pose", True))}
    log(f"{len(cams)}/{len(cap['images'])} photos alignées")
    av.etape("repere")
    meta = {e["file"]: e for e in cap["images"]}

    spec = spec_mires(ec, cap.get("scale", {}).get("charuco"))
    # poses AR de l'app : un recalage par repère AR
    poses = arm.ar_poses(cap)
    sims = arm.align_frames(cams, poses, cfg["ar"]["photos_min"], cfg["ar"]["ecart_max_m"]) if poses else {}
    for f, m in sims.items():
        log(f"repère AR {f} : {m.inliers}/{m.n} poses retenues, écart {m.rms_m * 100:.1f} cm")
    douteuses = arm.photos_douteuses(cams, poses, sims)
    if douteuses:
        log(f"{len(douteuses)} photo(s) placée(s) loin de la position de l'iPhone : " + ", ".join(sorted(douteuses)))
    with open(os.path.join(work, "photos_douteuses.json"), "w", encoding="utf-8") as f:   # lu par ia.py
        json.dump(douteuses, f)
    s_ar = arm.ar_scale(sims)
    warnings = []
    s, scale_resid, n_corners, corners = (None, None, 0, {})
    if ec["source"] in ("auto", "mires"):
        s, scale_resid, n_corners, corners = charuco_scale(image_dir, cams, spec, ec["vues_min_par_coin"])
    scale_method = "charuco"
    echelle_sure = True          # False : échelle provisoire, que le plan coté doit fixer
    cotes_echelle = None
    pc = cfg.get("plan", {})
    if s is None and ec["source"] in ("auto", "ar") and s_ar is not None:
        s, scale_resid, scale_method = s_ar, 0.0, "poses AR"
        warnings.append("Échelle tirée des poses AR de l'app (sans mire) : précision de l'ordre de 1 à 2 %.")
        log(f"échelle par les poses AR : {s:.4f}")
    elif s is None:
        if ec["source"] in ("mires", "ar"):
            raise SystemExit("Échelle introuvable : " + ("aucune mire ChArUco triangulée" if ec["source"] == "mires"
                                                         else "pas de poses AR"))
        # sans mire ni app (photos d'appareil, vidéo de drone) : cotes connues, sinon plan coté
        s0 = esm.normaliser(rec, cams)
        A0, tr0, dims0, _ = room_frame(rec, cams, cap, s0, cfg, image_dir)
        f0 = Frame(s0, A0, tr0)
        facteurs, cotes_echelle = esm.mesurer_cotes(ec.get("cotes") or [], cap, cams, f0, dims0, log)
        scale_resid = 0.0
        if facteurs:
            s = s0 * float(np.median(facteurs))
            scale_method = f"cotes connues ({len(facteurs)})"
            if len(facteurs) > 1:
                scale_resid = float(np.std(facteurs) / np.mean(facteurs) * 100)
            log(f"échelle par {len(facteurs)} cote(s) connue(s) : {s:.4f}, dispersion {scale_resid:.2f} %")
        elif pc.get("fichier"):
            # échelle provisoire (photos supposées prises debout), seulement pour amorcer le calage du
            # plan coté qui fixe l'échelle ; s'il n'y arrive pas, le traitement s'arrête
            k, _ = esm.estimer_par_hauteur(cams, f0, 1.55)
            s, echelle_sure = s0 * (k or 1.0), False
            scale_method = "provisoire (avant plan coté)"
            log("échelle provisoire : le plan coté va la fixer")
        else:
            raise SystemExit("Échelle introuvable : ni mire ChArUco, ni poses AR de l'app, ni cote connue, ni plan "
                             "coté. Ajouter une cote connue (application bureau : « Cote connue sur une photo… », "
                             "ou [[echelle.cotes]] dans vcap.toml) ou un plan coté.")
    else:
        log(f"échelle {s:.4f}, résidu {scale_resid:.2f} %, {n_corners} coins")
    scale_ar_diff = None
    if s_ar is not None and scale_method == "charuco":
        scale_ar_diff = (s_ar - s) / s * 100
        log(f"échelle des poses AR : écart {scale_ar_diff:+.2f} % avec les mires")
        if abs(scale_ar_diff) > ec["ecart_ar_max_pct"]:
            warnings.append(f"Échelle des mires et des poses AR en désaccord ({scale_ar_diff:+.1f} %) : "
                            "vérifier la taille imprimée des mires (carre_m).")
    A, t, dims, geo_q = room_frame(rec, cams, cap, s, cfg, image_dir)
    # plan coté (facultatif, vcap ≥ 0.9.0) : lu en traits, calé automatiquement sur le scan
    # (surfaces verticales du nuage SfM vues de dessus) ; s'il fait foi, l'échelle de la capture
    # est recalée sur lui AVANT tout export (paquet Blender, modèle propre Depence)
    if not echelle_sure:
        # échelle provisoire : le calage du plan cherche l'échelle sur une plage large et la recale
        pc = dict(pc, ecart_max_pct=max(pc.get("ecart_max_pct", 5.0), ec.get("plan_ecart_estimee_pct", 35.0)))
    plan_info, plan_lu, plan_p = None, None, None
    if pc.get("fichier"):
        try:
            plan_lu = planm.lire(pc, cap_dir, work)
        except SystemExit as e:
            warnings.append(f"Plan coté non utilisé : {e}")
            log("plan :", e)
        if plan_lu is not None:
            log(f"plan : {plan_lu['fichier']} ({plan_lu['type']}), {len(plan_lu['segments'])} traits")
            Psp = np.array([p_.xyz for p_ in rec.points3D.values()])

            def nuage(s_, A_, t_):
                return planm.structure_scan(Frame(s_, A_, t_).to_room(Psp), None, 0.0, pc)

            init = planm.init_coins(pc, dims["width"], dims["depth"])
            plan_p, st = planm.caler(plan_lu, nuage(s, A, t), pc, init=init, log=log)
            gap = (plan_p[1] - 1) * 100          # > 0 : la capture est plus grande que le plan
            plan_info = dict(fichier=plan_lu["fichier"], source=plan_lu["type"], traits=len(plan_lu["segments"]),
                             ecart_echelle_pct=round(gap, 3), calage=st)
            if plan_lu.get("sieges_blocs"):    # sièges dessinés en blocs répétés (vcap ≥ 0.12.0)
                plan_info["sieges_blocs"] = plan_lu["sieges_blocs"]
                log("plan : sièges dessinés : " + ", ".join(f"{x['nom']} × {x['nombre']}" for x in plan_lu["sieges_blocs"]))
            if st["scan_sur_plan_10cm_pct"] < pc["accord_min_pct"]:
                warnings.append(f"Plan coté : calage incertain ({st['scan_sur_plan_10cm_pct']:.0f} % des murs du "
                                "scan sur un trait du plan) : plan ignoré. Vérifier qu'il s'agit du bon plan / niveau.")
                plan_info["etat"] = "calage incertain, plan ignoré"
                plan_lu = None
            else:
                log(f"plan : la capture diffère de {gap:+.2f} % du plan")
                if (pc["recaler_echelle"] or not echelle_sure) and abs(gap) <= pc["ecart_max_pct"]:
                    s /= plan_p[1]
                    scale_method = ("plan coté" if not echelle_sure else scale_method + " recalée sur le plan coté")
                    echelle_sure = True
                    plan_info["echelle_recalee"] = True
                    A, t, dims, geo_q = room_frame(rec, cams, cap, s, cfg, image_dir)
                    plan_p, st = planm.caler(plan_lu, nuage(s, A, t), pc, init=None, echelle_libre=False, log=log)
                    plan_info["calage"] = st
                    log(f"échelle recalée sur le plan (× {1 / (1 + gap / 100):.4f})")
                elif abs(gap) > pc["ecart_max_pct"]:
                    warnings.append(f"Plan et capture diffèrent de {gap:+.1f} % : échelle du plan à vérifier, "
                                    "échelle de la capture gardée.")
                plan_info["etat"] = "calé"
                plan_info["correction"] = dict(rotation_deg=round(math.degrees(plan_p[0]) % 360, 3),
                                               echelle=round(float(plan_p[1]), 5))
    if not echelle_sure:
        raise SystemExit("Échelle introuvable : le plan coté n'a pas pu être calé sur le scan (sans mire ni cote, "
                         "c'est lui qui devait donner l'échelle). Ajouter une cote connue ou vérifier le plan.")
    frame = Frame(s, A, t)
    frame.boite_sure = not (geo_q or {}).get("replis")
    W, H, D = dims["width"], dims["height"], dims["depth"]
    log(f"salle W={W:.3f} H={H:.3f} D={D:.3f} m")

    stage = os.path.join(work, "paquet")
    shutil.rmtree(stage, ignore_errors=True)
    for sub in ("hero", "textures", "venue"):
        os.makedirs(os.path.join(stage, sub))

    for e in cap["images"]:
        if e.get("role") == "hero" and (e.get("people_pct") or 0) > cfg["personnes"]["alerte_photo_maitresse_pct"]:
            warnings.append(f"Photo maîtresse {e['file']} : {e['people_pct']:.1f} % de l'image occupée par "
                            "des personnes ; elles resteront visibles dans la projection.")
    heroes = []
    hero_cams = [c for c in cams.values() if meta[c.name]["role"] == "hero"]
    led_mode = bool(hero_cams)
    if not led_mode:
        log("pas de photo maîtresse : paquet « lieu entier » seulement (mur LED à choisir plus tard)")
    for i, cam in enumerate(hero_cams):
        hid = f"hero_{i + 1:02d}"
        h = export_hero(cam, frame, image_dir, os.path.join(stage, "hero", hid + ".png"))
        h.update(id=hid, image=f"hero/{hid}.png", source=cam.name)
        heroes.append(h)

    # raccord colorimétrique : gain des photos de bandes vers la photo maîtresse
    band_cams = {k: [c for c in cams.values() if meta[c.name]["role"] == "band"
                     and meta[c.name].get("surface") == k] for k in SURFACES}
    if led_mode:
        for k in SURFACES:
            if not band_cams[k]:
                # pas de photos de bande pour cette surface (mur LED choisi après la capture) :
                # toutes les photos, les plus proches et les plus frontales l'emportent
                band_cams[k] = [c for c in cams.values() if meta[c.name]["role"] != "hero"]
                warnings.append(f"Bande {k} : pas de photos dédiées, texture tirée de toutes les photos.")
    else:
        band_cams = {k: [] for k in SURFACES}
    surfs = band_surfaces(W, H, D, band)
    av.etape("surfaces")
    n_surf = 2 * len(surfs) + (len(venue_surfaces(W, H, D)) if vcfg["exporter"] else 0)
    k_surf = [0]

    def surf_faite():
        k_surf[0] += 1
        av.progres(k_surf[0], n_surf)
    hero0 = hero_cams[0] if hero_cams else None
    ratios = []
    raw = {}
    for key, (o, u, v, n) in surfs.items():
        if not band_cams[key]:
            continue
        Q = texel_grid(o, u, v, mm_per_px)
        tex, ok, gsd = ortho_texture(Q, n, band_cams[key], frame, image_dir, power=power)
        raw[key] = (Q, tex, ok, gsd)
        surf_faite()
        # même zone vue par la photo maîtresse, rééchantillonnée et floutée au même niveau
        hv, hok, _ = ortho_texture(Q, n, [hero0], frame, image_dir, power=power)
        m = ok & hok
        k = max(3, int(min(Q.shape[:2]) / 40) | 1)
        tb = cv2.GaussianBlur(tex, (k, k), 0)
        hb = cv2.GaussianBlur(hv, (k, k), 0)
        good = m & (tb.min(-1) > 0.01) & (hb.max(-1) < 0.95)
        if good.sum() > 100:
            ratios.append(np.median((hb[good] / tb[good]), axis=0))
    gain = np.median(np.array(ratios), axis=0) if ratios and tx["raccord_couleur"] else np.ones(3)
    log("gain couleur bandes -> photo maîtresse (BGR) :", np.round(gain, 3))

    gains = {c.name: gain.astype(np.float32) for c in cams.values() if meta[c.name]["role"] == "band"}
    # mires dans une bande : elles seraient répétées sur toute l'extension
    if corners and led_mode:
        cr = frame.to_room(np.array(list(corners.values())))
        in_band = (cr[:, 1] > D - band) & (cr[:, 1] < D + 0.05)
        if in_band.any():
            warnings.append("Des mires sont dans la bande à prolonger : elles seront répétées. "
                            "Les poser à plus de %.1f m du mur du fond." % band)
    surf_json, tex_quality = {}, {}
    for key, (Q, tex, ok, gsd) in raw.items():
        o, u, v, n = surfs[key]
        fn = f"textures/{key}.png"
        tex = tex * gain
        fill_pct = 0.0
        if not ok.all() and tx["combler_trous"]:
            # trous : complétés par toutes les photos (moins nettes), puis par diffusion
            t2, ok2, _ = ortho_texture(Q, n, list(cams.values()), frame, image_dir, gains=gains, power=power)
            hole = ~ok & ok2
            tex[hole] = t2[hole]
            fill_pct = float(hole.mean() * 100)
            rest = ~(ok | ok2)
            if rest.any():
                m8 = rest.astype(np.uint8) * 255
                tex = np.dstack([cv2.inpaint(tex[..., c].astype(np.float32), m8, 5, cv2.INPAINT_TELEA)
                                 for c in range(3)])
        save_png16(os.path.join(stage, fn), tex, bits)
        surf_json[key] = dict(image=fn, origin=list(map(float, o)), u=list(map(float, u)),
                              v=list(map(float, v)), normal=list(map(float, n)),
                              mm_per_px=mm_per_px)
        g = gsd[ok]
        tex_quality[key] = dict(coverage_pct=float(ok.mean() * 100), filled_from_other_photos_pct=fill_pct,
                                capture_mm_per_px_median=float(np.median(g) * 1000) if g.size else None)
        log(f"texture {key}: {Q.shape[1]}x{Q.shape[0]} px, couverture {ok.mean() * 100:.0f} %")
        surf_faite()

    # lieu entier : toutes les photos, bandes ramenées à l'exposition de la photo maîtresse
    venue_json = None
    if vcfg["exporter"]:
        vs = venue_surfaces(W, H, D)
        venue_files = {}
        for key, (o, u, v, n) in vs.items():
            Q = texel_grid(o, u, v, venue_mm)
            tex, ok, _ = ortho_texture(Q, n, list(cams.values()), frame, image_dir, gains=gains, power=power)
            venue_files[key] = f"{key}.png"
            surf_faite()
            save_png16(os.path.join(stage, "venue", f"{key}.png"), tex, bits)
        write_venue(os.path.join(stage, "venue"), vs, venue_files, vcfg["formats"])
        venue_json = dict(obj="venue/lieu.obj", textures={k: f"venue/{v}" for k, v in venue_files.items()},
                          mm_per_px=venue_mm)
        if "glb" in vcfg["formats"]:
            venue_json["glb"] = "venue/lieu.glb"
        if vcfg["nuage_de_points"]:
            pts = np.array([p.xyz for p in rec.points3D.values()])
            cols = np.array([p.color for p in rec.points3D.values()])
            Pr = frame.to_room(pts)
            with open(os.path.join(stage, "venue", "points.ply"), "w", encoding="utf-8") as f:
                f.write(f"ply\nformat ascii 1.0\nelement vertex {len(Pr)}\nproperty float x\n"
                        "property float y\nproperty float z\nproperty uchar red\nproperty uchar green\n"
                        "property uchar blue\nend_header\n")
                for p, c in zip(Pr, cols):
                    f.write("%.4f %.4f %.4f %d %d %d\n" % (*p, *c))
            venue_json["points"] = "venue/points.ply"

    # modèle détaillé : vrai maillage dense texturé
    detail_q = None
    detail_VF = detail_cls = None
    sieges_fins = None
    # sièges modèles visés avec l'app (≥ 0.10.0) : leur zone est densifiée plus finement
    graines_sieges = []
    for r in (arm.rig_points(cap, sims, frame, cfg["accroches"]["angle_min_deg"])[0] if cap else []):
        if r.get("kind") == "siege_modele":
            graines_sieges += [e["position"] for e in r["ends"] if e.get("position")]
    mdc = cfg.get("modele_detaille", {})
    if mdc.get("exporter"):
        from . import dense
        try:
            files, detail_q, detail_VF = dense.build_detailed(
                rec, image_dir, work, cfg, frame, dims, cap, os.path.join(cap_dir, "images"),
                {c.name: c for c in cams.values()}, gains, load_lin, lin_to_srgb, os.path.join(stage, "venue"),
                sims=sims, sieges=graines_sieges)
            if venue_json is None:
                venue_json = {}
            venue_json["detailed"] = {k: f"venue/{v}" for k, v in files.items()}
            reprise = detail_q.pop("_reprise", None)
            detail_cls = detail_q.pop("_cls", None)
            sieges_fins = detail_q.pop("_sieges_points", None)
            fid = detail_q.get("fidelite") or {}
            if fid.get("fichiers"):
                venue_json["detailed"]["confiance"] = fid["fichiers"]["modele"]
            if reprise is not None:
                with open(os.path.join(stage, "reprise.json"), "w", encoding="utf-8") as f:
                    json.dump(reprise, f, indent=1, ensure_ascii=False)
                # à côté du paquet aussi : à copier sur l'iPhone pour la reprise sur place
                with open(os.path.splitext(out_path)[0] + "_reprise.json", "w", encoding="utf-8") as f:
                    json.dump(reprise, f, indent=1, ensure_ascii=False)
            if fid.get("verdict") and fid["verdict"] != "fiable":
                warnings.append(f"Fidélité du modèle : {fid['verdict']} ("
                                + "; ".join(fid.get("raisons", [])[:4])
                                + f"). {fid.get('zones_a_reprendre', 0)} zones à reprendre : voir reprise.json.")
            if detail_q.get("texels_sans_photo_pct", 0) > 25:
                warnings.append(f"Modèle détaillé : {detail_q['texels_sans_photo_pct']:.0f} % de la surface "
                                "sans photo nette (texture complétée) : compléter la couverture.")
        except Exception as e:  # le modèle détaillé ne doit pas empêcher le paquet
            import traceback
            traceback.print_exc()
            log("modèle détaillé non produit :", e)
            warnings.append(f"Modèle détaillé non produit : {e}")
            detail_q = dict(erreur=str(e))

    # cotes de contrôle mesurées sur place (facultatives) : écart affiché dans le rapport
    checks = {}
    for k, dim in (("largeur_m", "width"), ("hauteur_m", "height"), ("profondeur_m", "depth")):
        ref = cfg.get("controle", {}).get(k)
        if ref:
            checks[k] = dict(mesure=ref, calcule=round(dims[dim], 4),
                             ecart_pct=round((dims[dim] - ref) / ref * 100, 2))
            if abs(dims[dim] - ref) / ref * 100 > ec["residu_max_pct"]:
                warnings.append(f"Cote de contrôle {k} : écart de {checks[k]['ecart_pct']} %")

    # points d'accroche et IPN visés avec l'app
    rigging, rig_warn = arm.rig_points(cap, sims, frame, cfg["accroches"]["angle_min_deg"])
    warnings += rig_warn
    # cotes prises au télémètre (app ≥ 0.7.0) : à part, l'add-on ne lit que les accroches
    cotes = [r for r in rigging if str(r.get("kind", "")).startswith("cote_")]
    # siège(s) modèle(s) (app ≥ 0.10.0) : à part aussi (ni accroche ni cote)
    sieges_modeles = [dict(nom=r["name"], position=next((e["position"] for e in r["ends"] if e.get("position")), None))
                      for r in rigging if r.get("kind") == "siege_modele"]
    rigging = [r for r in rigging if not str(r.get("kind", "")).startswith("cote_") and r.get("kind") != "siege_modele"]
    for r in rigging:
        pos = [e.get("position") for e in r["ends"]]
        log(f"repère {r['name']} ({r['kind']}) :", " -> ".join(
            "?" if p is None else "(%.2f, %.2f, %.2f)" % tuple(p) for p in pos))
    # modèle propre (Depence) : plans, gradins en marches, plateformes, accroches, écarts au scan
    pmc = cfg.get("modele_propre", {})
    if pmc.get("exporter") and detail_VF is not None:
        av.etape("propre")
        from . import propre
        try:
            pfiles, pres = propre.traiter(detail_VF[0], detail_VF[1],
                                          dict(dims, lieu=cfg["lieu"].get("type_effectif", "salle")), pmc,
                                          os.path.join(stage, "venue", "modele_propre"),
                                          cls=detail_cls, reperes=rigging, cotes=cotes,
                                          sieges=dict(graines=graines_sieges, fins=sieges_fins,
                                                      plan=None if plan_lu is None or plan_lu.get("sieges") is None
                                                      else planm.appliquer(plan_p, plan_lu["sieges"]))
                                          if graines_sieges else None,
                                          plan=None if plan_lu is None else dict(
                                              segments=planm.segments_salle(plan_lu, plan_p), reglages=pc,
                                              calage="verifier"))
            sim_p = (pres.get("plan") or {}).get("similitude")
            if plan_lu is not None and sim_p is not None and (pres["plan"].get("etat") == "calé"):
                plan_p = planm.composer(np.array(sim_p), plan_p)   # calage du scan dense, plus sûr
            venue_json["propre"] = {k: f"venue/modele_propre/{v}" for k, v in pfiles.items()}
            if detail_q is not None:
                detail_q["modele_propre"] = propre.resume_court(pres)
            warnings += propre.avertissements(pres)
        except Exception as e:  # le modèle propre ne doit pas empêcher le paquet
            import traceback
            traceback.print_exc()
            log("modèle propre non produit :", e)
            warnings.append(f"Modèle propre non produit : {e}")

    plan_json = None
    if plan_info is not None:
        plan_json = dict(plan_info)
        if plan_lu is not None:
            from PIL import Image
            with Image.open(plan_lu["image"]) as im:
                im.convert("RGB").save(os.path.join(stage, "plan.png"))
            o, u, v = planm.placement_image(plan_lu, plan_p)
            Sr = planm.segments_salle(plan_lu, plan_p)
            with open(os.path.join(stage, "plan_lignes.json"), "w", encoding="utf-8") as f:
                json.dump(dict(version=1, repere="salle (m)", segments=Sr.round(4).tolist(),
                               calques=plan_lu["calques"]), f)
            plan_json.update(image="plan.png", origin=o, u=u, v=v, lignes="plan_lignes.json")
            log("plan posé au sol (paquet : plan.png, plan_lignes.json)")
    zones = cap.get("zones") or []
    zone_stats = []
    for z in zones:
        files = [e["file"] for e in cap["images"] if (e.get("zone") or 0) == z.get("id")]
        aligned = sum(1 for c in cams.values() if c.name in set(files))
        zone_stats.append(dict(id=z.get("id"), name=z.get("name"), photos=len(files), aligned=aligned))
        if files and aligned < 0.5 * len(files) and (z.get("kind") or "zone") == "zone":   # pièces : bilan à part
            warnings.append(f"Zone « {z.get('name')} » : {aligned}/{len(files)} photos alignées, "
                            "probablement pas reliée au reste (raccord par mire ou liaison).")
    # pièces et passages (app ≥ 0.11.0) : pièces reliées à la salle, portes et escaliers
    pieces_q = None
    try:
        from . import pieces as piecesm
        pieces_q = piecesm.bilan(cap, [c.name for c in cams.values()])
    except Exception as ex:  # bilan d'information : n'arrête pas le traitement
        log(f"bilan des pièces non fait : {ex}")
    if pieces_q:
        warnings.extend(pieces_q["avertissements"])
        np_ = sum(1 for x in pieces_q["passages"] if x["relie"])
        log(f"pièces : {len(pieces_q['pieces'])} zones, passages reliés {np_}/{len(pieces_q['passages'])}")
    frames_all = sorted({p[0] for p in poses.values()})
    for f in frames_all:
        if f not in sims:
            warnings.append(f"Repère AR {f} non recalé : ses poses et ses visées ne sont pas utilisées.")
    ar_q = dict(frames={str(f): dict(photos=m.n, retenues=m.inliers, ecart_cm=round(m.rms_m * 100, 2))
                        for f, m in sims.items()},
                frames_non_recales=[f for f in frames_all if f not in sims],
                scale_m_per_unit=s_ar, scale_diff_pct=None if scale_ar_diff is None else round(scale_ar_diff, 3))

    reproj = rec.compute_mean_reprojection_error() if hasattr(rec, "compute_mean_reprojection_error") else None
    quality = dict(
        images_total=len(cap["images"]), images_aligned=len(cams),
        reprojection_error_px=float(reproj) if reproj is not None else None,
        scale_residual_pct=scale_resid, charuco_corners=n_corners,
        color_gain_bgr=gain.round(4).tolist(), textures=tex_quality,
        geometry=geo_q, detailed_model=detail_q, checks=checks, warnings=warnings, ar=ar_q, zones=zone_stats, pieces=pieces_q, processing_s=round(time.time() - t0, 1),
        app_vigilance=vigilance_app(cap),
        status="ok" if scale_resid <= ec["residu_max_pct"] and not warnings and echelle_sure else "à vérifier",
    )
    manifest = dict(
        format="vcap", version=FORMAT_VERSION, format_version=FORMAT_VERSION,
        generator=f"vcap {__version__}", capture_mode=cap.get("mode", "application"),
        settings={k: v for k, v in cfg.items() if not k.startswith("_")},
        settings_sources=cfg["_sources"], units="m",
        axes="X largeur centrée, Y profondeur (0 = mur d'entrée), Z haut",
        room=dict(type="box", lieu=cfg["lieu"].get("type_effectif", "salle"),
                  **{k: round(v, 4) for k, v in dims.items()}),
        led_wall=cap.get("led_wall", cfg["lieu"]["mur_led"]) if led_mode else None,
        content="mur_led" if led_mode else "lieu",
        band_depth=band,
        scale=dict(method=scale_method, residual_pct=round(scale_resid, 3), sure=echelle_sure,
                   cotes=cotes_echelle,
                   # passage COLMAP -> salle (salle = A @ (s * p) + t) : banc de mesure, débogage
                   repere=dict(s=float(s), A=np.asarray(A).round(9).tolist(), t=np.asarray(t).round(6).tolist())),
        zones=zones,
        rigging=rigging,
        cotes=cotes,
        sieges_modeles=sieges_modeles,
        heroes=heroes, surfaces=surf_json,
        venue=venue_json,
        plan=plan_json,
        quality=quality,
    )
    av.etape("paquet")
    with open(os.path.join(stage, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1, ensure_ascii=False)
    write_report(os.path.join(stage, "rapport.html"), manifest)
    if os.path.exists(out_path):
        os.remove(out_path)
    tous = [os.path.join(r, fn) for r, _, fs in os.walk(stage) for fn in fs]
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_STORED) as z:
        for i, p in enumerate(tous):
            z.write(p, os.path.relpath(p, stage))
            av.progres(i + 1, len(tous))
    av.AV.fin()
    log(f"paquet écrit : {out_path} ({os.path.getsize(out_path) / 1e6:.1f} Mo) en {time.time() - t0:.0f} s")
    return manifest


def vigilance_app(cap):
    """Points de vigilance signalés par l'app (≥ 0.9.0) : risques, raccords, mires, dérive."""
    v = ((cap.get("venue_coverage") or {}).get("vigilance")) or {}
    mi = cap.get("mires_ar") or {}
    if not v and not mi:
        return None
    return dict(points=v.get("points", []), raccords_faibles=v.get("raccords_faibles", []),
                zones_isolees=v.get("zones_isolees", []), scintillement=v.get("scintillement", False),
                risques=v.get("risques", {}), mires_reperees=mi.get("reperees", []),
                photos_par_mire=mi.get("photos_par_mire", {}), derives=mi.get("derives", []))


def _report_fidelite(f):
    """Section « Fidélité du modèle » du rapport (vcap ≥ 0.6.0)."""
    if not f or "surface" not in f:
        return []
    coul = {"fiable": "#1e8e3e", "réserves": "#e37400", "à reprendre": "#c5221f"}[f["verdict"]]
    texte = {"fiable": "Fiable : le modèle reproduit la salle telle que photographiée.",
             "réserves": "Utilisable avec réserves : certaines parties sont devinées ou peu sûres.",
             "à reprendre": "À reprendre : des parties importantes n'ont pas été mesurées."}[f["verdict"]]
    h = ["<h2>Fidélité du modèle</h2>",
         f"<p style='padding:10px 14px;border-radius:8px;background:{coul};color:#fff;font-weight:600'>{texte}</p>"]
    if f.get("raisons"):
        h.append("<ul>" + "".join(f"<li>{r}</li>" for r in f["raisons"]) + "</ul>")
    noms = {"tout": "Ensemble", "sol": "Sol", "murs": "Murs", "plafond": "Plafond", "volumes": "Volumes (gradins, scène, objets)"}
    h.append("<table><tr><th>Partie</th><th>Surface</th><th style='color:#1e8e3e'>Mesurée</th>"
             "<th style='color:#e37400'>Peu sûre</th><th style='color:#c5221f'>Devinée</th>"
             "<th>Points de contrôle : écart médian / 90 %</th><th>Points sans surface</th></tr>")
    for k, s in f["surface"].items():
        c = f.get("points_controle", {}).get(k)
        cc = f"{c['ecart_median_cm']} / {c['ecart_90_cm']} cm ({c['points']} pts)" if c else "-"
        cs = f"{c['sans_surface_pct']} %" if c else "-"
        h.append(f"<tr><td>{noms.get(k, k)}</td><td>{s['surface_m2']} m²</td><td>{s['mesure_pct']} %</td>"
                 f"<td>{s['peu_sur_pct']} %</td><td>{s['invente_pct']} %</td><td>{cc}</td><td>{cs}</td></tr>")
    h.append("</table>")
    h.append("<p>Mesurée : des points denses, confirmés par plusieurs photos, sont sur la surface. "
             "Devinée : aucune photo ne l'a mesurée, le maillage l'a inventée pour boucher un trou. "
             "Points de contrôle : points de l'alignement (autre méthode que le modèle dense) comparés au modèle ; "
             "un point sans surface autour signale un trou.</p>")
    t = f.get("temoins")
    if t and t.get("concordance_pct") is not None:
        h.append(f"<h3>Photos témoins</h3><p>{t['photos']} photos mises de côté (non utilisées pour la texture) : "
                 f"le modèle vu depuis leur point de vue concorde avec la vraie photo sur "
                 f"<b>{t['concordance_pct']} %</b> des blocs détaillés. Les moins bonnes d'abord :</p>")
        h += [f"<p><img src='{p}' style='max-width:100%'></p>" for p in t.get("planches", [])]
    a = f.get("accord_app")
    if a and a.get("vert_confirme_pct") is not None:
        h.append(f"<h3>Accord avec l'app</h3><p>Cubes verts dans l'app : {a['vert_confirme_pct']} % de leur "
                 f"surface mesurée dans le modèle, {a['ok']['sans_surface_pct']} % sans aucune surface (trou)"
                 + "".join(f" ; cubes {n} : {a[e]['surface_mesuree_pct']} %" for e, n in (
                     ("faible", "à compléter"), ("lisse", "unis ou sombres"), ("masque", "masqués"),
                     ("sombre", "non couverts")) if e in a)
                 + ".</p>")
    v = (a or {}).get("vigilance")
    if v:
        noms = dict(relief="relief (marches, sièges, arêtes)", fin="éléments fins (garde-corps, ponts)",
                    repetitif="motif répété (sièges identiques)", reflet="reflets (sol verni, vitres)")
        lignes = []
        for k, n in noms.items():
            x = v.get(k)
            if not x:
                continue
            lignes.append(f"<tr><td>{n}</td><td>{x['cubes']}</td><td>{x['verts']}</td>"
                          f"<td>{'' if x['vert_mesure_pct'] is None else x['vert_mesure_pct']}</td>"
                          f"<td>{'' if x['autres_mesure_pct'] is None else x['autres_mesure_pct']}</td>"
                          f"<td>{x['sans_surface_pct']}</td></tr>")
        if lignes:
            ref = v.get("sans_risque", {}).get("vert_mesure_pct")
            h.append("<h4>Points de vigilance de l'app</h4><p>Surface mesurée dans le modèle (%) des cubes "
                     "que l'app jugeait difficiles"
                     + (f", à comparer aux cubes verts sans risque : <b>{ref} %</b>" if ref is not None else "")
                     + ". Un écart net veut dire que l'exigence de l'app pour ce risque doit monter "
                       "(section vigilance des réglages de l'app).</p>"
                     "<table><tr><th>Risque</th><th>Cubes</th><th>Verts</th><th>Verts mesurés %</th>"
                     "<th>Autres mesurés %</th><th>Sans surface %</th></tr>" + "".join(lignes) + "</table>")
    fi = f.get("fichiers", {})
    if fi:
        h.append("<h3>Cartes de confiance</h3><p>Vert mesuré, orange peu sûr, rouge deviné. "
                 "Modèle coloré : " + fi["modele"] + " (Blender : Fichier > Importer > glTF, affichage "
                 "Solide > Attribut).</p>")
        h.append(f"<p>Vu de dessus (sans le plafond) :<br><img src='{fi['carte_dessus']}' style='max-width:100%'></p>")
        h.append(f"<p>Plafond vu d'en dessous :<br><img src='{fi['carte_plafond']}' style='max-width:100%'></p>")
    if f.get("zones_a_reprendre"):
        h.append(f"<p>{f['zones_a_reprendre']} zones à reprendre, listées dans reprise.json (à importer dans "
                 "l'app pour y retourner).</p>")
    return h


def _report_propre(p, fichiers):
    """Section « Modèle propre pour Depence » du rapport (vcap ≥ 0.7.0)."""
    if not p:
        return []
    e = p["etats"]
    h = ["<h2>Modèle propre pour Depence</h2>",
         f"<p>Maquette à objets nommés (OBJ, glb) : {e.get('conforme', 0)} objets conformes, "
         f"{e.get('à vérifier', 0)} à vérifier (peu vus), {e.get('écart', 0)} hors tolérance. "
         f"{p['volumes_scan_pct']} % de la surface scannée reste en maillage (sièges, piliers, mobilier).</p>"]
    if fichiers.get("dessus"):
        h.append(f"<p><img src='{fichiers['dessus']}' style='max-width:100%'></p>")
    if p.get("gradins"):
        h.append("<h3>Gradins</h3><table><tr><th>Bloc</th><th>Rangs (vus)</th><th>Giron</th><th>Contremarche</th>"
                 "<th>1er rang</th><th>Hauteur du 1er rang</th><th>Largeur</th><th>Allées</th></tr>")
        for g in p["gradins"]:
            h.append(f"<tr><td>{g['nom']}</td><td>{g['rangs']} ({g['rangs_vus']})</td><td>{g['giron_m']:.3f} m</td>"
                     f"<td>{g['contremarche_m']:.3f} m</td><td>{g['premier_rang_m']:.3f} m</td>"
                     f"<td>{g['hauteur_premier_rang_m']:.3f} m</td><td>{g['largeur_m']:.2f} m</td><td>{g['allees']}</td></tr>")
        h.append("</table>")
    sg = p.get("sieges")
    if sg and sg.get("modeles"):
        h.append(f"<h3>Sièges</h3><p>{sg['total']} sièges posés à partir du siège modèle scanné de près "
                 "(glb : un seul maillage fin, une instance par place ; sieges.json : position et rotation de "
                 "chaque place ; siege_modele_1.obj : le siège seul, pour Blender ou Depence).</p>")
        h.append("<table><tr><th>Siège modèle</th><th>Bloc, rang</th><th>Entraxe</th><th>Maillage</th>"
                 "<th>Dimensions</th></tr>")
        for m in sg["modeles"]:
            d = m["dimensions_m"]
            h.append(f"<tr><td>{m['nom']}</td><td>{m['bloc']}, rang {m['rang']}</td><td>{m['entraxe_m']:.3f} m "
                     f"({m['entraxe_source']})</td><td>{m['maillage']}, {m['faces']} faces</td>"
                     f"<td>{d[0]:.2f} × {d[1]:.2f} × {d[2]:.2f} m</td></tr>")
        h.append("</table><table><tr><th>Bloc</th><th>Sièges</th><th>Entraxe</th><th>Places vides</th>"
                 "<th>Places jamais photographiées (sièges supposés)</th></tr>")
        for b in sg["blocs"]:
            if not b.get("sieges"):
                h.append(f"<tr><td>{b['nom']}</td><td>0</td><td colspan=3>{b.get('remarque', '')}</td></tr>")
                continue
            h.append(f"<tr><td>{b['nom']}</td><td>{b['sieges']}</td><td>{b['entraxe_m']:.3f} m</td>"
                     f"<td>{b['places_vides']}</td><td>{b['places_non_vues']} places, {b['rangs_non_vus']} rangs</td></tr>")
        h.append("</table>")
    elif sg and sg.get("remarques"):
        h.append("<h3>Sièges</h3><p>" + " ; ".join(sg["remarques"]) + "</p>")
    pl = p.get("plan")
    if pl:
        h.append("<h3>Plan coté</h3>")
        h.append(f"<p>{pl.get('etat', '')}" + (f" : résidu médian {pl['residu_median_cm']} cm, "
                 f"{pl.get('scan_sur_plan_10cm_pct', '?')} % des surfaces verticales du scan à moins de 10 cm "
                 "d'un trait." if "residu_median_cm" in pl else ".") + "</p>")
        if pl.get("parois"):
            h.append("<table><tr><th>Mur</th><th>Scan</th><th>Plan</th><th>Écart</th><th>Retenu</th></tr>")
            for x in pl["parois"]:
                h.append(f"<tr><td>{x['nom']}</td><td>{x['scan_m']:.3f} m</td><td>"
                         f"{'' if 'plan_m' not in x else format(x['plan_m'], '.3f') + ' m'}</td><td>"
                         f"{'' if 'ecart_cm' not in x else format(x['ecart_cm'], '+.1f') + ' cm'}</td><td>{x['etat']}</td></tr>")
            h.append("</table>")
        gs = [g for g in pl.get("gradins", []) if g.get("cale")]
        if gs:
            h.append("<p>Gradins calés sur le plan : " + ", ".join(
                f"{g['nom']} ({g.get('nez_cales', 0)} nez, nez déplacés de {g.get('decalage_nez_cm', 0):+.1f} cm, "
                f"{g.get('joues_calees', 0)} joue(s))" for g in gs) + ".</p>")
        ps = [x for x in pl.get("plateformes", []) if x["cotes_cales"]]
        if ps:
            h.append("<p>Plateformes calées : " + ", ".join(f"{x['nom']} ({x['cotes_cales']}/{x['cotes']} côtés)"
                                                           for x in ps) + ".</p>")
    if p.get("accroches"):
        h.append("<h3>Accroches trouvées dans le scan</h3><table><tr><th>Objet</th><th>Hauteur sous poutre</th>"
                 "<th>Longueur</th><th>Repère de l'app</th></tr>")
        for a in p["accroches"]:
            h.append(f"<tr><td>{a['nom']}</td><td>{a['dessous_m']:.3f} m</td><td>{a['longueur_m']:.2f} m</td>"
                     f"<td>{a.get('repere') or ''}</td></tr>")
        h.append("</table>")
    if p.get("cotes"):
        h.append("<h3>Cotes au télémètre</h3><table><tr><th>Cote</th><th>Mesurée</th><th>Modèle</th>"
                 "<th>Écart</th><th>Tolérance</th><th>État</th></tr>")
        for c in p["cotes"]:
            mod = f"{c['modele_m']:.3f} m" if "modele_m" in c else ""
            ec = f"{c['ecart_cm']:+.1f} cm" if "ecart_cm" in c else ""
            tol = f"±{c['tolerance_cm']} cm" if "tolerance_cm" in c else ""
            obj = f" ({c['objet']})" if c.get("objet") else ""
            h.append(f"<tr><td>{c['nom']} : {c['genre']}{obj}</td><td>{c['mesure_m']:.3f} m</td><td>{mod}</td>"
                     f"<td>{ec}</td><td>{tol}</td><td>{c.get('etat', '')}</td></tr>")
        h.append("</table>")
        if p.get("echelle_ecart_pct") is not None:
            h.append(f"<p>Échelle du modèle d'après les grandes distances : {p['echelle_ecart_pct']:+.2f} %.</p>")
    h.append("<h3>Écart de chaque objet au scan</h3><table><tr><th>Objet</th><th>État</th><th>Vu par le scan</th>"
             "<th>Écart (90 %)</th><th>Tolérance</th></tr>")
    coul = {"conforme": "#1e8e3e", "à vérifier": "#e37400", "écart": "#c5221f"}
    for o in p["objets"]:
        h.append(f"<tr><td>{o['nom']}</td><td style='color:{coul.get(o.get('etat'), '#000')}'>{o.get('etat') or ''}</td>"
                 f"<td>{o.get('appui_pct', 0)} %</td><td>{'' if o.get('ecart_90_cm') is None else str(o['ecart_90_cm']) + ' cm'}</td>"
                 f"<td>±{o.get('tolerance_cm', '')} cm</td></tr>")
    h.append("</table><p>Vu par le scan : part de la surface de l'objet que le scan confirme. Écart : "
             "par plaques de 50 cm (le bruit du scan se moyenne). Un objet peu vu (sous les sièges, "
             "derrière une rambarde) garde la forme déduite : à confirmer au télémètre.</p>")
    return h


def write_report(path, m):
    q = m["quality"]
    rows = [("Photos alignées", f"{q['images_aligned']} / {q['images_total']}"),
            ("Erreur de reprojection", f"{q['reprojection_error_px']:.2f} px" if q["reprojection_error_px"] else "-"),
            ("Résidu d'échelle", f"{q['scale_residual_pct']:.2f} %"),
            ("Salle (W × H × D)", "{width:.3f} × {height:.3f} × {depth:.3f} m".format(**m["room"])),
            ("Mur d'entrée", q["geometry"]["entry"]),
            ("Mur du fond situé par", q["geometry"]["back_wall"]),
            ("Verticale", q["geometry"]["vertical"]),
            ("Version", m["generator"] + f", format {m['format_version']}"),
            ("Statut", q["status"])]
    for k, t in q["textures"].items():
        rows.append((f"Texture {k}", f"couverture {t['coverage_pct']:.0f} %, prise de vue "
                     f"{t['capture_mm_per_px_median']:.2f} mm/px" if t["capture_mm_per_px_median"] else "-"))
    html = ["<!doctype html><meta charset='utf-8'><title>Rapport vcap</title>",
            "<style>body{font:15px system-ui;margin:2em}td{padding:4px 12px;border-bottom:1px solid #ddd}</style>",
            "<h1>Rapport de capture</h1><table>"]
    for r in m.get("rigging", []):
        pos = ", ".join("?" if e.get("position") is None else "(%.2f ; %.2f ; %.2f)" % tuple(e["position"])
                        for e in r["ends"])
        rows.append((f"Repère {r['name']} ({r['kind']})", pos))
    if q.get("ar", {}).get("frames"):
        rows.append(("Poses AR", ", ".join(f"repère {f} : {v['retenues']}/{v['photos']}, {v['ecart_cm']} cm"
                                          for f, v in q["ar"]["frames"].items())))
        if q["ar"].get("scale_diff_pct") is not None:
            rows.append(("Échelle AR / mires", f"{q['ar']['scale_diff_pct']:+.2f} %"))
    if m.get("plan"):
        pl = m["plan"]
        rows.append(("Plan coté", f"{pl['fichier']} ({pl.get('source', '?')}, {pl.get('traits', '?')} traits) — "
                     f"{pl.get('etat', '')}" + (" — échelle de la capture recalée" if pl.get("echelle_recalee") else "")))
        if pl.get("ecart_echelle_pct") is not None:
            rows.append(("Plan : échelle", f"capture {pl['ecart_echelle_pct']:+.2f} % par rapport au plan avant recalage"))
        ca = pl.get("calage") or {}
        if ca:
            rows.append(("Plan : calage", f"résidu médian {ca.get('residu_median_cm', '?')} cm, "
                         f"{ca.get('scan_sur_plan_10cm_pct', '?')} % des murs du scan à moins de 10 cm d'un trait"))
    dq = q.get("detailed_model")
    if dq and "faces" in dq:
        rows.append(("Modèle détaillé", f"moteur {dq['moteur']}, {dq['faces']} faces"
                     + (f" (allégé : {dq['faces_version_legere']})" if dq.get("faces_version_legere") else "")
                     + (f", LiDAR sur {dq['lidar_photos']} photos" if dq.get("lidar_photos") else "")))
        rows.append(("Modèle détaillé : texture", f"{dq['texture_px'][0]} × {dq['texture_px'][1]} px, "
                     f"{dq['texture_mm_par_px']} mm/px, {dq['texels_sans_photo_pct']} % sans photo"))
        if dq.get("plans") is not None:
            rows.append(("Modèle détaillé : plans redressés",
                         f"{len(dq['plans'])} plans, {dq['sommets_redresses_pct']} % des sommets"))
    elif dq and dq.get("erreur"):
        rows.append(("Modèle détaillé", "non produit : " + dq["erreur"]))
    for z in q.get("zones", []):
        rows.append((f"Zone {z['name']}", f"{z['aligned']} / {z['photos']} photos alignées"))
    pq = q.get("pieces") or {}
    for x in pq.get("passages", []):
        rows.append((f"{'Escalier' if x['type'] == 'escalier' else 'Porte'} {x['nom']}",
                     ("relié" if x["relie"] else "À REPRENDRE")
                     + f" (aller {x['aller_alignees']}/{x['aller']}, retour {x['retour_alignees']}/{x['retour']} photos alignées)"))
    for x in pq.get("pieces", []):
        if x["type"] == "cage":
            rows.append((f"Cage {x['nom']}", f"{x.get('paliers', 0)} palier(s) photographié(s)"))
    for k, c in q.get("checks", {}).items():
        rows.append((f"Contrôle {k}", f"mesuré {c['mesure']} m, calculé {c['calcule']} m ({c['ecart_pct']} %)"))
    av_ = q.get("app_vigilance")
    if av_:
        if av_.get("mires_reperees"):
            rows.append(("Mires repérées par l'iPhone", ", ".join(
                f"n° {n} ({av_.get('photos_par_mire', {}).get(str(n), 0)} photos)" for n in av_["mires_reperees"])))
        if av_.get("derives"):
            d = max(av_["derives"], key=lambda x: x.get("ecart_cm", 0))
            rows.append(("Dérive du suivi (app)", f"{len(av_['derives'])} passages mesurés, au plus "
                         f"{d.get('ecart_cm')} cm (mire n° {d.get('mire')}, après {d.get('marche_m')} m)"))
        if av_.get("points"):
            rows.append(("Points de vigilance (app)", " ; ".join(av_["points"])))
    html += [f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in rows]
    html.append("</table>")
    html += _report_fidelite((q.get("detailed_model") or {}).get("fidelite"))
    html += _report_propre((q.get("detailed_model") or {}).get("modele_propre"),
                           {k: v for k, v in ((m.get("venue") or {}).get("propre") or {}).items()})
    if q.get("warnings"):
        html.append("<h2>À vérifier</h2><ul>" + "".join(f"<li>{w}</li>" for w in q["warnings"]) + "</ul>")
    open(path, "w", encoding="utf-8").write("\n".join(html))
