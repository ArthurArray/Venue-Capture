"""Images tirées d'une vidéo (drone, GoPro, téléphone) pour l'alignement (vcap ≥ 0.14.0).

Une vidéo contient des centaines d'images presque identiques et beaucoup d'images floues
(bougé, mise au point). On en garde une à chaque fois que la vue a assez changé, et parmi les
candidates, la plus nette :

1. la vidéo est lue à `analyse_ips` images par seconde, en petit (640 px) ;
2. le déplacement de l'image (flux optique médian, en % de la largeur) est cumulé ;
3. quand il dépasse `deplacement_pct`, ou après `ecart_max_s` secondes, la plus nette des images
   lues depuis la dernière gardée l'est à son tour (netteté = variance du laplacien) ;
4. les images bien plus floues que leurs voisines (< `nettete_min_rel` × la médiane) ne sont
   jamais gardées ; une image presque noire non plus.

Toutes les images d'une vidéo partagent le même objectif : l'alignement leur donne une seule
caméra (focale et distorsion communes, plus robustes qu'une par image).
"""
import os

import numpy as np

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".mts", ".lrv"}

DEFAUTS = dict(analyse_ips=4.0, deplacement_pct=6.0, ecart_max_s=4.0, nettete_min_rel=0.45,
               images_max=400, taille_max_px=0, luminance_min=0.04, qualite_jpeg=95)


def est_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXT


def _nettete(g):
    import cv2
    return float(cv2.Laplacian(g, cv2.CV_32F).var())


def _deplacement(prev, g):
    """Déplacement médian (px) entre deux petites images en gris, par flux optique."""
    import cv2
    pts = cv2.goodFeaturesToTrack(prev, 300, 0.01, 8)
    if pts is None or len(pts) < 10:
        return None
    nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts, None, winSize=(21, 21), maxLevel=3)
    ok = st.reshape(-1) == 1
    if ok.sum() < 10:
        return None
    d = np.linalg.norm((nxt - pts).reshape(-1, 2)[ok], axis=1)
    return float(np.median(d))


def extraire(path, dst_dir, prefixe, reglages=None, log=print):
    """Écrit les images gardées dans dst_dir (JPEG), renvoie la liste [(nom, temps_s, netteté)]."""
    import cv2

    r = dict(DEFAUTS)
    r.update(reglages or {})
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise SystemExit(f"Vidéo illisible : {path} (format non pris en charge par OpenCV)")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_tot = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    pas = max(1, int(round(fps / max(0.1, r["analyse_ips"]))))
    # 1er passage : netteté et déplacement à basse résolution
    lus, prev, i = [], None, 0
    while True:
        ok = cap.grab()
        if not ok:
            break
        if i % pas == 0:
            ok, im = cap.retrieve()
            if not ok:
                break
            h, w = im.shape[:2]
            k = 640.0 / max(w, h)
            sm = cv2.resize(im, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
            g = cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY)
            mv = _deplacement(prev, g) if prev is not None else 0.0
            lus.append(dict(i=i, t=i / fps, net=_nettete(g), lum=float(g.mean()) / 255.0,
                            dep=(mv if mv is not None else 640.0 * 0.5) / g.shape[1] * 100))
            prev = g
        i += 1
    cap.release()
    if not lus:
        raise SystemExit(f"Vidéo vide : {path}")
    nets = np.array([x["net"] for x in lus])
    # netteté relative à une médiane glissante (une scène sombre est moins « nette » partout)
    rel = np.empty(len(lus))
    for j in range(len(lus)):
        a, b = max(0, j - 10), min(len(lus), j + 11)
        rel[j] = nets[j] / max(1e-6, np.median(nets[a:b]))
    choix, cumul, t_dern, cands = [], 0.0, -1e9, []
    for j, x in enumerate(lus):
        cumul += x["dep"]
        if rel[j] >= r["nettete_min_rel"] and x["lum"] >= r["luminance_min"]:
            cands.append(j)
        if not choix and cands:
            choix.append(cands[0])
            t_dern, cumul, cands = lus[cands[0]]["t"], 0.0, []
            continue
        if cands and (cumul >= r["deplacement_pct"] or x["t"] - t_dern >= r["ecart_max_s"]):
            best = max(cands, key=lambda c: rel[c])
            choix.append(best)
            # le déplacement repart de l'image gardée
            cumul = sum(lus[c]["dep"] for c in range(best + 1, j + 1))
            t_dern, cands = lus[best]["t"], [c for c in cands if c > best]
    if len(choix) > r["images_max"]:
        garde = np.linspace(0, len(choix) - 1, r["images_max"]).round().astype(int)
        choix = [choix[k] for k in sorted(set(garde))]
    # 2e passage : images gardées en pleine résolution
    voulus = {lus[c]["i"]: lus[c] for c in choix}
    cap = cv2.VideoCapture(path)
    out, i = [], 0
    os.makedirs(dst_dir, exist_ok=True)
    while voulus and i <= max(voulus):
        ok = cap.grab()
        if not ok:
            break
        if i in voulus:
            ok, im = cap.retrieve()
            if ok:
                if r["taille_max_px"] and max(im.shape[:2]) > r["taille_max_px"]:
                    k = r["taille_max_px"] / max(im.shape[:2])
                    im = cv2.resize(im, (int(im.shape[1] * k), int(im.shape[0] * k)), interpolation=cv2.INTER_AREA)
                nom = f"{prefixe}_t{voulus[i]['t']:08.2f}.jpg".replace(".", "_", 1)
                cv2.imwrite(os.path.join(dst_dir, nom), im, [cv2.IMWRITE_JPEG_QUALITY, int(r["qualite_jpeg"])])
                out.append((nom, round(voulus[i]["t"], 2), round(float(voulus[i]["net"]), 1)))
        i += 1
    cap.release()
    dur = (n_tot / fps) if n_tot else lus[-1]["t"]
    log(f"vidéo {os.path.basename(path)} : {dur:.0f} s, {len(lus)} images analysées, {len(out)} gardées "
        f"(une tous les {r['deplacement_pct']:.0f} % de déplacement, floues écartées)")
    return out
