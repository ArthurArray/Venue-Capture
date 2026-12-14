"""Essai de l'objectif fisheye et du scan iPhone + vidéo de drone (vcap ≥ 0.16.0).

Usage : python tests/objectif_test.py [dossier_de_sortie]

Sans Blender : une salle (boîte 12 × 9 × 5 m aux murs texturés, une mire ChArUco M2 posée au
sol) est rendue par lancer de rayons :
  - « drone » : 40 images d'un objectif fisheye équidistant (champ ~120°, k1..k4 connus, comme
    une GoPro HERO3/4), le long d'un vol en hauteur, passant au-dessus de la mire ;
  - « iPhone » : 30 photos d'un objectif normal (focale connue, comme ARKit la donne), au sol.

Vérifie :
  1. étalonnage par la mire : refusé si la mire n'est vue qu'au centre de l'image ; sur un film
     d'étalonnage (mire dans chaque coin), écart de redressement au modèle vrai < 2,5 px ;
  2. auto-étalonnage (sans mire) : écart < 1 px ;
  3. scan commun : capture de l'app + vidéo GoPro dans drone/ lue par le moteur (images tirées,
     fisheye reconnu et redressé), alignement COLMAP, une caméra par source : ≥ 95 % des images
     alignées dans UN seul modèle ;
  4. paires « ar » : images de vidéo appariées à leurs voisines et, une sur six, au reste,
     sans tout apparier à tout.
"""
import json
import math
import os
import sys
import tempfile

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vcap import ar as arm  # noqa: E402
from vcap import config  # noqa: E402
from vcap import objectif as objm  # noqa: E402

L, P, H = 12.0, 9.0, 5.0      # salle (x, y, z haut), origine au centre du sol
PX_M = 160                    # résolution des textures (px par mètre)
W, Hh = 800, 600              # images rendues
RNG = np.random.default_rng(3)


def texture(w, h, seed):
    r = np.random.default_rng(seed)
    t = np.zeros((h, w), np.float32)
    for o in (4, 16, 64, 256):  # bruit à plusieurs échelles
        n = r.random((max(2, h // o), max(2, w // o))).astype(np.float32)
        t += cv2.resize(n, (w, h), interpolation=cv2.INTER_CUBIC) * (o / 256.0) ** 0.3
    t = (t - t.min()) / (t.max() - t.min())
    im = cv2.cvtColor((t * 200 + 30).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    for _ in range(w * h // 4000):  # taches et rectangles : de bons points pour SIFT
        c = tuple(int(x) for x in r.integers(0, 255, 3))
        x, y = int(r.integers(0, w)), int(r.integers(0, h))
        if r.random() < 0.5:
            cv2.circle(im, (x, y), int(r.integers(3, 18)), c, -1)
        else:
            cv2.rectangle(im, (x, y), (x + int(r.integers(4, 30)), y + int(r.integers(4, 30))), c, -1)
    return im


def mire_image(spec):
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, spec["dictionary"]))
    sx, sy = spec["squares"]
    b = cv2.aruco.CharucoBoard((sx, sy), spec["square_m"], spec["marker_m"], d,
                               np.arange(spec["boards"][0], spec["boards"][0] + sx * sy // 2))
    px = 800  # px par mètre de la mire
    im = b.generateImage((int(sx * spec["square_m"] * px), int(sy * spec["square_m"] * px)), marginSize=0)
    return cv2.cvtColor(im, cv2.COLOR_GRAY2BGR), sx * spec["square_m"], sy * spec["square_m"]


def echantillonner(tex, x, y, interp=cv2.INTER_LINEAR):
    """tex aux points (x, y) (remap limité à 32767 de côté : points rangés en lignes de 1024)."""
    n = len(x)
    m = -(-n // 1024) * 1024
    mx = np.zeros(m, np.float32)
    my = np.zeros(m, np.float32)
    mx[:n], my[:n] = x, y
    c = cv2.remap(tex, mx.reshape(-1, 1024), my.reshape(-1, 1024), interp, borderMode=cv2.BORDER_REFLECT)
    return c.reshape(-1, 3)[:n]


class Salle:
    def __init__(self, spec):
        # faces : (origine, axe u, axe v, normale vers l'intérieur, largeur, hauteur)
        self.faces = [
            (np.array([-L / 2, -P / 2, 0.]), np.array([1., 0, 0]), np.array([0, 1., 0]), L, P),   # sol
            (np.array([-L / 2, -P / 2, H]), np.array([1., 0, 0]), np.array([0, 1., 0]), L, P),    # plafond
            (np.array([-L / 2, -P / 2, 0.]), np.array([1., 0, 0]), np.array([0, 0, 1.]), L, H),   # mur y-
            (np.array([-L / 2, P / 2, 0.]), np.array([1., 0, 0]), np.array([0, 0, 1.]), L, H),    # mur y+
            (np.array([-L / 2, -P / 2, 0.]), np.array([0, 1., 0]), np.array([0, 0, 1.]), P, H),   # mur x-
            (np.array([L / 2, -P / 2, 0.]), np.array([0, 1., 0]), np.array([0, 0, 1.]), P, H),    # mur x+
        ]
        self.tex = [texture(int(a * PX_M), int(b * PX_M), 10 + k) for k, (_, _, _, a, b) in enumerate(self.faces)]
        # mire ChArUco au sol, au centre (texture du sol remplacée)
        m, mw, mh = mire_image(spec)
        t = self.tex[0]
        x0, y0 = int((L / 2 - mw / 2) * PX_M), int((P / 2 - mh / 2) * PX_M)
        mm = cv2.resize(m, (int(mw * PX_M * 4), int(mh * PX_M * 4)), interpolation=cv2.INTER_AREA)
        # sol en surrésolution sous la mire : on garde la mire nette en la plaçant dans un calque
        self.mire = (mm, x0 / PX_M, y0 / PX_M, mw, mh)

    def rendre(self, R, C, dirs_cam):
        """dirs_cam (N,3) rayons caméra (x droite, y bas, z avant) ; R monde<-caméra."""
        D = dirs_cam @ R.T
        best = np.full(len(D), np.inf)
        col = np.zeros((len(D), 3), np.float32)
        for k, (O, u, v, a, b) in enumerate(self.faces):
            n = np.cross(u, v)
            den = D @ n
            with np.errstate(divide="ignore", invalid="ignore"):
                t = ((O - C) @ n) / den
            ok = (t > 1e-6) & (t < best)
            Pt = C + D * t[:, None]
            su, sv = (Pt - O) @ u, (Pt - O) @ v
            ok &= (su >= 0) & (su <= a) & (sv >= 0) & (sv <= b)
            if not ok.any():
                continue
            tex = self.tex[k]
            c = echantillonner(tex, su[ok] * PX_M, sv[ok] * PX_M)
            if k == 0:
                mm, x0, y0, mw, mh = self.mire
                inm = (su[ok] >= x0) & (su[ok] < x0 + mw) & (sv[ok] >= y0) & (sv[ok] < y0 + mh)
                if inm.any():
                    s = mm.shape[1] / mw
                    # vue de dessus : lignes de la mire vers -y (sinon image miroir, marqueurs illisibles)
                    c[inm] = echantillonner(mm, (su[ok][inm] - x0) * s, (y0 + mh - sv[ok][inm]) * s)
            col[ok] = c
            best[ok] = t[ok]
        return col.reshape(Hh, W, 3).astype(np.uint8)


def regarder(C, cible, haut=np.array([0, 0, 1.])):
    z = cible - C
    z /= np.linalg.norm(z)
    x = np.cross(z, haut)
    if np.linalg.norm(x) < 1e-6:
        x = np.array([1., 0, 0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    return np.stack([x, y, z], 1)  # colonnes = axes caméra dans le monde


def rayons_fisheye(K, D):
    uu, vv = np.meshgrid(np.arange(W, dtype=np.float64), np.arange(Hh, dtype=np.float64))
    pts = np.stack([uu.ravel(), vv.ravel()], 1).reshape(-1, 1, 2)
    xy = cv2.fisheye.undistortPoints(pts, K, D).reshape(-1, 2)
    d = np.concatenate([xy, np.ones((len(xy), 1))], 1)
    return d / np.linalg.norm(d, axis=1, keepdims=True)


def rayons_pinhole(f):
    uu, vv = np.meshgrid(np.arange(W, dtype=np.float64), np.arange(Hh, dtype=np.float64))
    d = np.stack([(uu.ravel() - (W - 1) / 2) / f, (vv.ravel() - (Hh - 1) / 2) / f, np.ones(W * Hh)], 1)
    return d / np.linalg.norm(d, axis=1, keepdims=True)


def ecart_redressement(vrai, profil):
    """Écart (px, max sur une grille) entre les images redressées par le modèle vrai et estimé."""
    K1, D1 = np.array(vrai["K"]), np.array(vrai["D"]).reshape(4, 1)
    K2, D2 = np.array(profil["K"]), np.array(profil["D"]).reshape(4, 1)
    Kn = objm.nouvelle_camera(vrai, W, Hh)
    uu, vv = np.meshgrid(np.linspace(0, W - 1, 30), np.linspace(0, Hh - 1, 25))
    p = np.stack([uu.ravel(), vv.ravel()], 1).reshape(-1, 1, 2)
    a = cv2.fisheye.undistortPoints(p, K1, D1, P=Kn).reshape(-1, 2)
    b = cv2.fisheye.undistortPoints(p, K2, D2, P=Kn).reshape(-1, 2)
    # seulement la partie gardée après redressement
    ok = (a[:, 0] >= 0) & (a[:, 0] < W) & (a[:, 1] >= 0) & (a[:, 1] < Hh)
    return float(np.max(np.linalg.norm(a[ok] - b[ok], axis=1)))


def main(out=None):
    out = out or tempfile.mkdtemp(prefix="vcap_objectif_")
    os.makedirs(out, exist_ok=True)
    cfg = config.load()
    from vcap.pipeline import spec_mires
    spec = spec_mires(cfg["echelle"])
    # une mire agrandie (carré 50 cm) : vue de loin par le drone de synthèse
    spec1 = dict(spec, boards=spec["boards"][:1], square_m=0.5, marker_m=0.375, squares_m=[0.5])
    salle = Salle(spec1)
    # objectif fisheye « GoPro » : champ horizontal ~120°, distorsion k1..k4
    f_fe = (W / 2) / math.radians(60)
    vrai = dict(K=[[f_fe, 0, W / 2 + 6], [0, f_fe, Hh / 2 - 4], [0, 0, 1]], D=[0.06, -0.03, 0.012, -0.002],
                taille=[W, Hh])
    Kf, Df = np.array(vrai["K"]), np.array(vrai["D"]).reshape(4, 1)
    rf = rayons_fisheye(Kf, Df)
    drone = os.path.join(out, "drone")
    os.makedirs(drone, exist_ok=True)
    imgs_drone = []
    for i in range(40):
        a = i / 40 * 2 * math.pi
        C = np.array([3.6 * math.cos(a), 2.6 * math.sin(a), 2.2 + 0.4 * math.sin(3 * a)])
        cible = np.array([-1.5 * math.cos(a), -1.0 * math.sin(a), 0.3]) if i % 2 else np.array([0, 0, 0.0])
        R = regarder(C, cible)
        p = os.path.join(drone, f"GOPR0001_{i:03d}.jpg")
        cv2.imwrite(p, salle.rendre(R, C, rf), [cv2.IMWRITE_JPEG_QUALITY, 95])
        imgs_drone.append(p)
    ok_all = True
    # 1. mires : vues pendant le vol (au centre de l'image seulement) -> refusées ;
    #    film d'étalonnage (mire passée dans chaque coin de l'image) -> retenues
    vues = objm.coins_mires(imgs_drone, spec1, 12)
    p_vol = objm.etalonner_mires(vues, W, Hh, 120)
    etal = os.path.join(out, "etalonnage")
    os.makedirs(etal, exist_ok=True)
    imgs_etal = []
    for i in range(32):
        b = i / 32 * 2 * math.pi
        d = (0.8, 1.3, 1.8, 2.2)[i % 4]
        C = np.array([0.4 * math.cos(3 * b), 0.4 * math.sin(3 * b), 2.2])
        R = regarder(C, np.array([d * math.cos(b), d * math.sin(b), 0.0]), haut=np.array([math.cos(2 * b), math.sin(2 * b), 0.3]))
        p = os.path.join(etal, f"GOPR0002_{i:03d}.jpg")
        cv2.imwrite(p, salle.rendre(R, C, rf), [cv2.IMWRITE_JPEG_QUALITY, 95])
        imgs_etal.append(p)
    vues_e = objm.coins_mires(imgs_etal, spec1, 12)
    pm = objm.etalonner_mires(vues_e, W, Hh, 120)
    e1 = ecart_redressement(vrai, pm) if pm else float("inf")
    print(f"1. mires : en vol {len(vues)} vues, couverture {objm.couverture_mires(vues, W, Hh)} -> "
          f"{'refusées' if p_vol is None else 'RETENUES'} ; film d'étalonnage {len(vues_e)} vues, "
          f"couverture {objm.couverture_mires(vues_e, W, Hh)}, erreur {pm and pm['erreur_px']} px, "
          f"écart de redressement {e1:.2f} px")
    ok_all &= e1 < 2.5 and p_vol is None
    # 2. auto-étalonnage
    pa = objm.auto_etalonner(imgs_drone, W, Hh, os.path.join(out, "auto"), 120)
    e2 = ecart_redressement(vrai, pa) if pa else float("inf")
    print(f"2. auto-étalonnage : {pa and pa['vues']} vues, erreur {pa and pa['erreur_px']} px, "
          f"écart de redressement {e2:.2f} px")
    ok_all &= e2 < 1.0
    # 3. scan commun : capture de l'app (images/ + capture.json) et vidéo GoPro dans drone/,
    #    lue par le moteur comme un apport (vidéo -> images, fisheye reconnu au nom GOPR…, redressé)
    cap_dir = os.path.join(out, "capture")
    os.makedirs(os.path.join(cap_dir, "images"), exist_ok=True)
    os.makedirs(os.path.join(cap_dir, "drone"), exist_ok=True)
    vw = cv2.VideoWriter(os.path.join(cap_dir, "drone", "GOPR0001.MP4"), cv2.VideoWriter_fourcc(*"mp4v"), 30, (W, Hh))
    for p in imgs_drone:  # chaque vue tenue 0,4 s
        im = cv2.imread(p)
        for _ in range(12):
            vw.write(im)
    vw.release()
    f_ip = 0.85 * W
    rp = rayons_pinhole(f_ip)
    app = []
    for i in range(30):
        a = i / 30 * 2 * math.pi + 0.3
        C = np.array([2.0 * math.cos(a), 1.5 * math.sin(a), 1.5])
        cible = C + np.array([math.cos(a), math.sin(a), -0.15]) * 3
        R = regarder(C, cible)
        n = f"IMG_{i:04d}.jpg"
        cv2.imwrite(os.path.join(cap_dir, "images", n), salle.rendre(R, C, rp), [cv2.IMWRITE_JPEG_QUALITY, 95])
        app.append(dict(file=n, role="link", intrinsics=[f_ip, f_ip, (W - 1) / 2, (Hh - 1) / 2], size=[W, Hh]))
    with open(os.path.join(cap_dir, "capture.json"), "w", encoding="utf-8") as f:
        json.dump(dict(format="ledcap-capture", version=2, images=app), f)
    cfg = config.load(cap_dir)
    cfg["video"].update(analyse_ips=10.0)
    cfg["echelle"].update(carre_m=0.5, marqueur_m=0.375, carres_m_par_mire=[0.5])
    work = os.path.join(out, "travail")
    from vcap.dossier import load_capture
    img_dir, cap = load_capture(cap_dir, work, cfg)
    images = cap["images"]
    noms_d = [e["file"] for e in images if e.get("ajout")]
    red = [e for e in images if e.get("objectif") == "fisheye redressé"]
    prof = [f for f in os.listdir(work) if f.startswith("objectif_") and f.endswith(".json")]
    print(f"3. capture lue : {len(app)} photos iPhone + {len(noms_d)} images de la vidéo "
          f"({len(red)} redressées, profil {prof})")
    ok_all &= len(noms_d) >= 30 and len(red) == len(noms_d) and len(prof) == 1
    from vcap import pipeline
    cfg["alignement"]["masquer_saturees"] = False
    cfg["alignement"]["eclaircir_sombres"] = False
    rec = pipeline.run_sfm(img_dir, work, cfg, cap)
    n_reg = rec.num_reg_images()
    cams = {rec.cameras[im.camera_id].camera_id for im in rec.images.values()}
    print(f"3. scan commun : {n_reg}/{len(images)} images alignées, {len(cams)} caméra(s), "
          f"erreur {rec.compute_mean_reprojection_error():.2f} px")
    ok_all &= n_reg >= 0.95 * len(images)
    # 4. paires « ar » : poses AR fictives pour les photos iPhone
    poses = {}
    for i, e in enumerate(images[:len(app)]):
        a = i / 30 * 2 * math.pi + 0.3
        poses[e["file"]] = (0, np.array([2.0 * math.cos(a), 1.5, 1.5 * math.sin(a)]), np.eye(3))
    pairs = arm.ar_pairs(cap, poses, 10, 100, 5, 15, video_overlap=10, video_raccord_pas=6)
    n = len(images)
    vd = set(noms_d)
    voisines = all(any((a == noms_d[k] and b == noms_d[k + 1]) for a, b in pairs) for k in range(len(noms_d) - 1))
    raccord = sum(1 for a, b in pairs if (a in vd) != (b in vd))
    print(f"4. paires : {len(pairs)} (exhaustif {n * (n - 1) // 2}), vidéo suivie {voisines}, raccords iPhone-vidéo {raccord}")
    # une image sur six avec les 30 photos iPhone, plus les voisines dans l'ordre de prise de vue
    ok_all &= voisines and 0 < raccord <= (len(noms_d) // 6 + 1) * 30 + 15 and len(pairs) < n * (n - 1) // 2
    with open(os.path.join(out, "resultat.json"), "w", encoding="utf-8") as f:
        json.dump(dict(mires=e1, auto=e2, alignees=n_reg, total=len(images)), f)
    print("CONFORME" if ok_all else "NON CONFORME")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
