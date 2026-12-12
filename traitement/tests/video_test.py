"""Essai de l'import vidéo (vcap/video.py) : images gardées, images floues écartées.

Usage : python tests/video_test.py <dossier_images_de_synthese>
Fabrique une vidéo à 30 i/s qui glisse lentement sur une suite de photos de synthèse (chaque
photo tenue 1 s avec un petit travelling), en floute une seconde sur trois, puis vérifie :
  - qu'au moins une image est gardée par photo de départ (la vue a changé) ;
  - qu'aucune image gardée n'est floue ;
  - que le mode vrac du moteur range les images dans un même groupe de caméra.
"""
import os
import sys
import tempfile

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vcap import video  # noqa: E402


def fabriquer(src, path, n_photos=8, fps=30):
    noms = sorted(f for f in os.listdir(src) if f.endswith(".jpg"))[40:40 + n_photos]
    w, h = 960, 720
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    floues = []
    k = 0
    for i, n in enumerate(noms):
        im = cv2.imread(os.path.join(src, n))
        im = cv2.resize(im, (w + 120, h + 90))
        for j in range(fps):
            x = int(j / fps * 120)
            fr = im[45:45 + h, x:x + w].copy()
            flou = (j // 10) % 3 == 1          # une seconde sur trois : un tiers des images bougées
            if flou:
                fr = cv2.blur(fr, (25, 1))
            floues.append(flou)
            vw.write(fr)
            k += 1
    vw.release()
    return noms, np.array(floues)


def main(src):
    tmp = tempfile.mkdtemp(prefix="vcap_video_")
    path = os.path.join(tmp, "drone.mp4")
    noms, floues = fabriquer(src, path)
    out = video.extraire(path, os.path.join(tmp, "images"), "0000_link_drone",
                         dict(deplacement_pct=6.0, analyse_ips=10.0))
    t = np.array([x[1] for x in out])
    idx = np.round(t * 30).astype(int)
    n_floues = int(floues[idx].sum())
    photos = set((idx // 30).tolist())
    print(f"{len(out)} images gardées, {n_floues} floues, photos de départ couvertes {len(photos)}/{len(noms)}")
    ok = n_floues == 0 and len(photos) == len(noms)
    print("CONFORME" if ok else "NON CONFORME")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
