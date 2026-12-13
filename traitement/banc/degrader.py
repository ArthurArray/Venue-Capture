"""Rend une capture de synthèse plus dure, comme une vraie salle (banc de mesure).

Usage : python degrader.py <capture_source> <capture_sortie> effet[,effet...] [--graine N]

Effets (tous calculés avec la vraie pose de chaque photo, gt.json, donc cohérents en 3D) :
  led      un écran LED allumé sur le mur du fond (4 x 2 m), dont le contenu CHANGE à chaque
           photo (une vidéo qui défile) et qui éblouit autour de lui ;
  reflets  sol brillant : les luminaires du plafond s'y reflètent en taches brûlées qui se
           déplacent avec le point de vue (reflets spéculaires) ;
  sombre   30 % des photos prises dans la pénombre (3 diaphs de moins, bruit du capteur
           remonté par l'appareil, compression plus forte) ;
  flou     20 % des photos bougées (flou de mouvement de 12 à 40 px dans une direction).
Le reste du dossier (capture.json, gt.json, gt_mesh.obj, profondeurs) est recopié tel quel.
"""
import json
import math
import os
import shutil
import sys

import cv2
import numpy as np

EFFETS = ("led", "reflets", "sombre", "flou")


def camera(shot, meta):
    """Pose Blender -> (R monde->caméra OpenCV, centre, f px, w, h)."""
    M = np.array(shot["matrix_world"])
    R = (M[:3, :3] @ np.diag([1, -1, -1])).T
    w, h = meta["res"]
    f = meta["lens"] / meta["sensor"] * w
    return R, M[:3, 3], f, w, h


def projeter(P, R, C, f, w, h):
    X = (np.atleast_2d(P) - C) @ R.T
    z = X[:, 2]
    zs = np.where(z > 1e-6, z, 1e-6)
    return np.stack([f * X[:, 0] / zs + w / 2, f * X[:, 1] / zs + h / 2], 1), z


def contenu_led(rng, w=800, h=400):
    """Image d'écran LED : aplats saturés, dégradés, formes et texte qui changent à chaque photo."""
    im = np.zeros((h, w, 3), np.uint8)
    c1, c2 = rng.integers(0, 256, 3), rng.integers(0, 256, 3)
    t = np.linspace(0, 1, w)[None, :, None]
    im[:] = (c1 * (1 - t) + c2 * t).astype(np.uint8)
    for _ in range(int(rng.integers(6, 16))):
        col = tuple(int(v) for v in rng.integers(0, 256, 3))
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        if rng.random() < 0.5:
            cv2.circle(im, (x, y), int(rng.integers(10, 120)), col, -1)
        else:
            cv2.rectangle(im, (x, y), (x + int(rng.integers(20, 300)), y + int(rng.integers(10, 150))), col, -1)
    cv2.putText(im, "LIVE %03d" % rng.integers(0, 999), (int(rng.integers(0, w // 2)), int(rng.integers(60, h))),
                cv2.FONT_HERSHEY_SIMPLEX, 3, (255, 255, 255), 8)
    # très lumineux : une LED brûle souvent la photo
    return np.clip(im.astype(np.float32) * 1.4 + 40, 0, 255).astype(np.uint8)


def ajouter_led(img, cam, meta, rng):
    R, C, f, w, h = cam
    y = meta["D"] - 0.01
    coins = np.array([[-2.0, y, 2.4], [2.0, y, 2.4], [2.0, y, 0.4], [-2.0, y, 0.4]])
    uv, z = projeter(coins, R, C, f, w, h)
    if (z <= 0.1).any():
        return img
    if uv[:, 0].max() < 0 or uv[:, 0].min() > w or uv[:, 1].max() < 0 or uv[:, 1].min() > h:
        return img
    cont = contenu_led(rng)
    ch, cw = cont.shape[:2]
    H = cv2.getPerspectiveTransform(np.float32([[0, 0], [cw, 0], [cw, ch], [0, ch]]), uv.astype(np.float32))
    warp = cv2.warpPerspective(cont, H, (w, h))
    m = cv2.warpPerspective(np.full((ch, cw), 255, np.uint8), H, (w, h))
    out = img.copy()
    out[m > 0] = warp[m > 0]
    # halo autour de l'écran (éblouissement)
    halo = cv2.GaussianBlur(warp.astype(np.float32), (0, 0), 25) * 0.6
    return np.clip(out.astype(np.float32) + halo, 0, 255).astype(np.uint8)


def ajouter_reflets(img, cam, meta):
    R, C, f, w, h = cam
    W, H, D = meta["W"], meta["H"], meta["D"]
    out = img.astype(np.float32)
    for lx in (-1.5, 1.5):
        for ly in np.arange(1.0, D, 2.0):
            Lp = np.array([lx, ly, -H + 0.05])      # image du luminaire dans le sol miroir
            # le reflet n'existe que si le rayon caméra -> image coupe le sol dans la salle
            d = Lp - C
            k = -C[2] / d[2] if d[2] < 0 else -1
            if not 0 < k < 1:
                continue
            Pf = C + k * d
            if abs(Pf[0]) > W / 2 or not 0 < Pf[1] < D:
                continue
            uv, z = projeter(Lp, R, C, f, w, h)
            if z[0] <= 0.2:
                continue
            u, v = uv[0]
            if not (-100 < u < w + 100 and -100 < v < h + 100):
                continue
            r = max(6.0, 0.25 * f / np.linalg.norm(d))
            yy, xx = np.ogrid[:h, :w]
            g = np.exp(-(((xx - u) / (r * 1.6)) ** 2 + ((yy - v) / r) ** 2))
            out += 255 * 1.3 * g[..., None]
    return np.clip(out, 0, 255).astype(np.uint8)


def assombrir(img, rng):
    lin = (img.astype(np.float32) / 255) ** 2.2 * 0.125            # 3 diaphs de moins
    lin += rng.normal(0, 0.0035, lin.shape).astype(np.float32)      # bruit du capteur
    lin = np.clip(lin * 2.5, 0, 1)                                  # gain remonté par l'appareil
    return (lin ** (1 / 2.2) * 255).astype(np.uint8)


def bouger(img, rng):
    n = int(rng.integers(12, 41))
    a = rng.uniform(0, math.pi)
    k = np.zeros((n, n), np.float32)
    c = (n - 1) / 2
    for s in np.linspace(-c, c, 3 * n):
        k[int(round(c + s * math.sin(a))), int(round(c + s * math.cos(a)))] = 1
    return cv2.filter2D(img, -1, k / k.sum())


def degrader(src, dst, effets, graine=0):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*.jpg"))
    meta = json.load(open(os.path.join(src, "gt.json")))
    rng = np.random.default_rng(graine)
    n = len(meta["shots"])
    sombres = set(rng.choice(n, int(0.3 * n), replace=False).tolist()) if "sombre" in effets else set()
    floues = set(rng.choice(n, int(0.2 * n), replace=False).tolist()) if "flou" in effets else set()
    bilan = dict(effets=list(effets), sombres=len(sombres), floues=len(floues), photos=n)
    for i, shot in enumerate(meta["shots"]):
        p = os.path.join(src, "images", shot["file"])
        img = cv2.imread(p)
        cam = camera(shot, meta)
        if "reflets" in effets:
            img = ajouter_reflets(img, cam, meta)
        if "led" in effets:
            img = ajouter_led(img, cam, meta, rng)
        if i in floues:
            img = bouger(img, rng)
        q = 94
        if i in sombres:
            img = assombrir(img, rng)
            q = 85
        cv2.imwrite(os.path.join(dst, "images", shot["file"]), img, [cv2.IMWRITE_JPEG_QUALITY, q])
    with open(os.path.join(dst, "degradation.json"), "w") as f:
        json.dump(bilan, f)
    return bilan


if __name__ == "__main__":
    eff = [e for e in sys.argv[3].split(",") if e]
    bad = [e for e in eff if e not in EFFETS]
    if bad:
        raise SystemExit(f"effets inconnus : {bad} (connus : {', '.join(EFFETS)})")
    g = int(sys.argv[sys.argv.index("--graine") + 1]) if "--graine" in sys.argv else 0
    print(degrader(sys.argv[1], sys.argv[2], eff, g))
