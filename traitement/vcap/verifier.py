"""Vérification de l'installation (bouton « Vérifier » de l'application, ou --verifier).

Contrôle que chaque bibliothèque se charge, puis fait un mini-alignement COLMAP sur
6 vues de synthèse d'un plan texturé (extraction, appariement, reconstruction).
Ne touche à aucun fichier de l'utilisateur : tout se passe dans un dossier temporaire.
"""
import os
import platform
import shutil
import sys
import tempfile
import time


def _ok(nom, detail=""):
    print(f"[verif] OK      {nom} {detail}".rstrip(), flush=True)


def _ko(nom, e):
    print(f"[verif] ÉCHEC   {nom} : {e}", flush=True)


def _vues(dossier, n=6):
    """Photos de synthèse d'un plan texturé vu depuis n positions (homographie induite par le plan)."""
    import cv2
    import numpy as np

    rng = np.random.default_rng(7)
    tex = (rng.random((900, 1200)) * 255).astype(np.uint8)
    tex = cv2.GaussianBlur(cv2.resize(tex, (2400, 1800), interpolation=cv2.INTER_NEAREST), (0, 0), 1.2)
    for _ in range(400):
        c = tuple(int(v) for v in rng.integers(0, [2400, 1800]))
        cv2.circle(tex, c, int(rng.integers(5, 40)), int(rng.integers(0, 255)), -1)
    tex = cv2.cvtColor(tex, cv2.COLOR_GRAY2BGR)
    # Plan z = 0 de 2,4 m x 1,8 m (1 px = 1 mm), caméras à 2 m, focale 1000 px, image 1200 x 900.
    K = np.array([[1000, 0, 600], [0, 1000, 450], [0, 0, 1.0]])
    S = np.array([[0.001, 0, -1.2], [0, 0.001, -0.9], [0, 0, 1.0]])  # pixel texture -> mètres
    for i in range(n):
        a = (i - (n - 1) / 2) * 0.12
        C = np.array([1.2 * np.sin(a), 0.15 * (i % 2), -2.0 * np.cos(a)])
        z = -C / np.linalg.norm(C)
        x = np.cross([0, 1, 0], z)
        x /= np.linalg.norm(x)
        y = np.cross(z, x)
        R = np.stack([x, y, z])
        t = -R @ C
        H = K @ np.column_stack([R[:, 0], R[:, 1], t]) @ S
        img = cv2.warpPerspective(tex, H, (1200, 900), borderValue=(128, 128, 128))
        cv2.imwrite(os.path.join(dossier, f"vue_{i}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 92])


def _test_colmap_exe(tmp):
    """COLMAP CUDA (colmap.exe) : extraction + appariement par le programme, reconstruction par pycolmap.
    Sur le GPU si une carte NVIDIA est là, sinon le programme est essayé en mode processeur
    (contrôle des options et de la base de données). Renvoie le nombre d'erreurs."""
    from . import colmap_exe as cx
    from .config import load
    exe = cx.chemin(load())
    if not exe:
        print("[verif] -       COLMAP CUDA : non embarqué (normal hors Windows)", flush=True)
        return 0
    cartes = cx.cartes_nvidia()
    print(f"[verif] cartes NVIDIA : {', '.join(cartes) if cartes else 'aucune'}", flush=True)
    d = os.path.join(tmp, "colmap_exe")
    imgs = os.path.join(d, "images")
    os.makedirs(imgs)
    try:
        import pycolmap
        _vues(imgs)
        db = os.path.join(d, "base.db")
        journal = []
        cx.extraire(exe, db, imgs, "RADIAL", "SINGLE", "", "", 4096, journal.append, gpu=bool(cartes))
        cx.apparier_exhaustif(exe, db, journal.append, gpu=bool(cartes))
        sparse = os.path.join(d, "sparse")
        os.makedirs(sparse)
        recs = pycolmap.incremental_mapping(db, imgs, sparse)
        n = max((r.num_reg_images() for r in recs.values()), default=0)
        mode = "GPU" if cartes else "processeur (pas de carte NVIDIA)"
        if n >= 3:
            _ok(f"COLMAP CUDA, {mode}", f"({n}/6 vues alignées)")
            return 0
        _ko(f"COLMAP CUDA, {mode}", f"{n}/6 vues alignées")
    except Exception as e:  # noqa: BLE001
        _ko("COLMAP CUDA (colmap.exe)", e)
    return 1


def verifier():
    """Renvoie 0 si tout fonctionne, 1 sinon."""
    from . import FORMAT_VERSION, __version__

    t0 = time.time()
    print(f"[verif] vcap {__version__}, format .vcap {FORMAT_VERSION}", flush=True)
    print(f"[verif] {platform.system()} {platform.release()} {platform.machine()}, "
          f"Python {platform.python_version()}, "
          f"{'exécutable autonome' if getattr(sys, 'frozen', False) else 'environnement Python'}", flush=True)
    erreurs = 0
    modules = [("numpy", "numpy"), ("OpenCV", "cv2"), ("COLMAP (pycolmap)", "pycolmap"),
               ("trimesh", "trimesh"), ("Pillow", "PIL"), ("HEIC (pillow-heif)", "pillow_heif"),
               ("PDF du plan (pypdfium2)", "pypdfium2"), ("plan DXF (ezdxf)", "ezdxf"), ("PDF des mires (reportlab)", "reportlab"),
               ("dépliage UV du modèle détaillé (xatlas)", "xatlas")]
    import importlib
    for nom, mod in modules:
        try:
            m = importlib.import_module(mod)
            _ok(nom, getattr(m, "__version__", ""))
        except Exception as e:  # noqa: BLE001
            _ko(nom, e)
            erreurs += 1
    try:
        from . import dense
        from .config import load as load_config
        md = load_config()["modele_detaille"]
        cfg_all = load_config()
        b = dense.find_openmvs(md)
        moteur = dense.choose_engine(cfg_all)
        _ok("modèle détaillé", f"moteur {moteur}"
            + (f", OpenMVS dans {b}" if b else ", OpenMVS non trouvé")
            + (", COLMAP CUDA" if dense.colmap_cuda(cfg_all) else ""))
    except Exception as e:  # noqa: BLE001
        _ko("modèle détaillé", e)
        erreurs += 1
    try:
        import cv2
        cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
        _ok("mires ChArUco (cv2.aruco)")
    except Exception as e:  # noqa: BLE001
        _ko("mires ChArUco (cv2.aruco)", e)
        erreurs += 1
    try:
        import pycolmap
        print(f"[verif] calcul  : {'GPU CUDA' if getattr(pycolmap, 'has_cuda', False) else 'processeur (CPU)'}",
              flush=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        import ssl
        ssl.create_default_context().load_default_certs()
        _ok("certificats HTTPS", os.environ.get("SSL_CERT_FILE", ""))
    except Exception as e:  # noqa: BLE001
        _ko("certificats HTTPS", e)
        erreurs += 1

    tmp = tempfile.mkdtemp(prefix="venuecapture_verif_")
    erreurs += _test_colmap_exe(tmp)
    try:
        import pycolmap
        imgs = os.path.join(tmp, "images")
        os.makedirs(imgs)
        _vues(imgs)
        db = os.path.join(tmp, "base.db")
        pycolmap.extract_features(db, imgs, camera_mode=pycolmap.CameraMode.SINGLE,
                                  device=pycolmap.Device.cpu)
        pycolmap.match_exhaustive(db, device=pycolmap.Device.cpu)
        sparse = os.path.join(tmp, "sparse")
        os.makedirs(sparse)
        recs = pycolmap.incremental_mapping(db, imgs, sparse)
        n = max((r.num_reg_images() for r in recs.values()), default=0)
        if n >= 3:
            _ok("alignement COLMAP de test", f"({n}/6 vues alignées)")
        else:
            _ko("alignement COLMAP de test", f"{n}/6 vues alignées")
            erreurs += 1
    except Exception as e:  # noqa: BLE001
        _ko("alignement COLMAP de test", e)
        erreurs += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"[verif] {'TOUT EST OK' if not erreurs else f'{erreurs} PROBLÈME(S)'} "
          f"({time.time() - t0:.0f} s)", flush=True)
    return 1 if erreurs else 0
