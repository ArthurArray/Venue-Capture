"""Essai du retour vidéo du drone en direct (application bureau ≥ 0.15.0).

Usage : python tests/drone_test.py

Un « drone » (ffmpeg) envoie en RTMP, comme DJI Fly, une vidéo 1280×720 qui glisse sur une
image texturée, avec une seconde floue sur trois et une fin trop rapide. L'aperçu (serveur
de l'aperçu en direct, commandes locales comme la fenêtre) doit :
  - recevoir les images et montrer la dernière (/api/drone/image) ;
  - compter des images utiles, gardées dans le dossier drone/ de l'aperçu ;
  - écarter des images floues et signaler « trop rapide » sur la fin ;
  - s'arrêter proprement (port libéré).
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from venuecapture import direct as dm  # noqa: E402
from venuecapture import drone as drm  # noqa: E402


def port_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def video(path, fps=30, s=12):
    r = np.random.default_rng(1)
    big = (r.random((900, 6000)) * 255).astype(np.uint8)
    big = cv2.GaussianBlur(big, (0, 0), 2)
    big = cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)
    for _ in range(3000):
        c = tuple(int(x) for x in r.integers(0, 255, 3))
        cv2.circle(big, (int(r.integers(0, 6000)), int(r.integers(0, 900))), int(r.integers(4, 20)), c, -1)
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (1280, 720))
    x = 0.0
    for i in range(fps * s):
        t = i / fps
        v = 60 if t < s - 3 else 700          # px/s ; les 3 dernières secondes : bien trop vite
        x += v / fps
        fr = big[90:810, int(x):int(x) + 1280].copy()
        if int(t) % 3 == 1 and t < s - 3:
            fr = cv2.blur(fr, (31, 1))         # bougé
        vw.write(fr)
    vw.release()


def get(url, local=True):
    req = urllib.request.Request(url, headers={"X-VC-Local": "1"} if local else {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read()


def post(url):
    req = urllib.request.Request(url, data=b"", method="POST", headers={"X-VC-Local": "1"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def main():
    tmp = tempfile.mkdtemp(prefix="vcap_drone_")
    src = os.path.join(tmp, "drone.mp4")
    video(src)
    srv = dm.Serveur(port=0, cle=dm.Cle.nouvelle("essai"), dossier=tmp).demarrer()
    base = srv.url_locale
    rtmp = port_libre()
    drm.PORT_RTMP = rtmp
    # démarrage comme la fenêtre (le port RTMP de l'essai remplace 1935)
    orig = drm.RecepteurDrone.__init__

    def init(self, *a, **k):
        k["port"] = rtmp
        orig(self, *a, **k)
    drm.RecepteurDrone.__init__ = init
    post(base + "api/drone/demarrer?source=rtmp")
    time.sleep(1.5)
    e = json.loads(get(base + "api/drone"))
    print("avant envoi :", e["etat"], e["urls"][:1])
    ff = drm.ffmpeg_exe()
    p = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-re", "-i", src, "-c:v", "libx264",
                          "-preset", "ultrafast", "-tune", "zerolatency", "-f", "flv",
                          f"rtmp://127.0.0.1:{rtmp}/{drm.CHEMIN_RTMP}"])
    alertes = set()
    vu_image = False
    t0 = time.time()
    while p.poll() is None and time.time() - t0 < 60:
        time.sleep(0.5)
        e = json.loads(get(base + "api/drone"))
        if e.get("alerte"):
            alertes.update(a.strip() for a in e["alerte"].split(","))
        try:
            vu_image |= get(base + "api/drone/image")[:2] == b"\xff\xd8"
        except Exception:  # noqa: BLE001
            pass
    time.sleep(1.0)
    e = json.loads(get(base + "api/drone"))
    gardees = sorted(os.listdir(os.path.join(tmp, "drone"))) if os.path.isdir(os.path.join(tmp, "drone")) else []
    print(f"reçues {e['images_vues']}, utiles {e['utiles']} (fichiers {len(gardees)}), floues {e['floues']}, "
          f"alertes {sorted(alertes)}, dernière image {vu_image}")
    # refus hors de l'ordinateur (en-têtes du tunnel)
    try:
        req = urllib.request.Request(base + "api/drone/demarrer", data=b"", method="POST",
                                     headers={"X-VC-Local": "1", "Cf-Ray": "x"})
        urllib.request.urlopen(req, timeout=5)
        refuse = False
    except urllib.error.HTTPError as err:
        refuse = err.code == 403
    post(base + "api/drone/arreter")
    srv.arreter()
    time.sleep(0.5)
    with socket.socket() as s:
        try:
            s.bind(("0.0.0.0", rtmp))
            libere = True
        except OSError:
            libere = False
    ok = (vu_image and e["utiles"] >= 8 and len(gardees) == e["utiles"] and e["floues"] >= 3
          and "trop rapide : ralentir" in alertes and refuse and libere)
    print(f"commande par le tunnel refusée {refuse}, port libéré {libere}")
    print("CONFORME" if ok else "NON CONFORME")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
