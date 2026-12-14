"""Retour vidéo du drone en direct dans l'aperçu (application bureau ≥ 0.15.0), facultatif.

Le drone ne connaît pas sa position dans le scan de l'iPhone : l'aperçu montre son image en
direct et juge, image par image, si la vidéo fera un bon apport au scan, avec la même règle que
le traitement (vcap/video.py) :
  - images utiles : une gardée chaque fois que la vue s'est déplacée de `deplacement_pct` % de
    la largeur, la plus nette des candidates ;
  - floues (bougé), trop sombres, trop rapide (la vue glisse de plus de `vitesse_max_pct_s` %
    de la largeur de l'image par seconde : bougé, raccords fragiles), immobile.
Les images utiles (en 1080p, la qualité du retour) sont gardées dans le dossier de l'aperçu
(drone/) : un dernier recours si la carte SD est perdue. Le modèle final se fait avec la vidéo
pleine qualité de la carte SD, jointe au scan de l'iPhone (« Vidéos drone » de l'appli bureau).

Sources :
  - DJI Fly (Mini 3 Pro, Mini 4 Pro…) : « Diffusion en direct » > RTMP vers
    rtmp://<adresse de l'ordinateur>:1935/live/drone, téléphone et ordinateur sur le même
    réseau (partage de connexion du téléphone ou Wi-Fi). ffmpeg (embarqué) écoute le port 1935.
  - Récepteur vidéo USB (retour analogique du Phantom 2 par un récepteur 5,8 GHz et une clé de
    capture, vu comme une webcam) : numéro du périphérique.
Aucune image ne sort de l'ordinateur ; le port 1935 n'est ouvert que pendant la réception.
"""
import os
import shutil
import subprocess
import sys
import threading
import time

import numpy as np

PORT_RTMP = 1935
CHEMIN_RTMP = "live/drone"
REGLAGES = dict(analyse_ips=4.0, deplacement_pct=6.0, ecart_max_s=4.0, nettete_min_rel=0.45,
                luminance_min=0.04, vitesse_max_pct_s=30.0, immobile_s=6.0)


def ffmpeg_exe():
    """ffmpeg embarqué (imageio-ffmpeg) ou celui du système ; None si aucun."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        for n in ("ffmpeg.exe", "ffmpeg"):
            p = os.path.join(base, "ffmpeg", n)
            if os.path.isfile(p):
                return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return shutil.which("ffmpeg")


class Juge:
    """Choix des images utiles au fil de l'eau (règle de vcap/video.py) et alertes."""

    def __init__(self, reglages=None):
        self.r = dict(REGLAGES, **(reglages or {}))
        self.prev = None
        self.nets = []
        self.cumul = 0.0
        self.t_dern = None
        self.cand = None          # (netteté relative, image, temps)
        self.utiles = 0
        self.floues = 0
        self.sombres = 0
        self.vues = 0
        self.alerte = ""
        self.t_mouv = time.time()
        self.vitesse = 0.0        # % de largeur par seconde

    def voir(self, im, t, garder):
        """im : image BGR ; t : secondes ; garder(im, t) appelé pour chaque image utile."""
        import cv2
        from vcap.video import _deplacement, _nettete
        h, w = im.shape[:2]
        k = 640.0 / max(w, h)
        g = cv2.cvtColor(cv2.resize(im, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        self.vues += 1
        net = _nettete(g)
        lum = float(g.mean()) / 255.0
        self.nets = (self.nets + [net])[-21:]
        rel = net / max(1e-6, float(np.median(self.nets)))
        dt = 1.0 / self.r["analyse_ips"]
        # déplacement mesuré en 320 px : le retour n'est analysé que 4 fois par seconde, la vue
        # peut avoir beaucoup glissé entre deux images (le suivi en 640 px le sous-estime)
        p = cv2.resize(g, (g.shape[1] // 2, g.shape[0] // 2), interpolation=cv2.INTER_AREA)
        mv = _deplacement(self.prev, p) if self.prev is not None else 0.0
        if self.prev is not None:
            # glissement d'ensemble par corrélation de phase : tient les grands déplacements que
            # le suivi de points perd ; on garde la plus grande des deux mesures fiables
            fen = cv2.createHanningWindow(p.shape[::-1], cv2.CV_32F)
            (dx, dy), rep = cv2.phaseCorrelate(np.float32(self.prev), np.float32(p), fen)
            if rep > 0.05:
                mv = max(mv or 0.0, float(np.hypot(dx, dy)))
        self.prev = p
        dep = (mv if mv is not None else p.shape[1] * 0.5) / p.shape[1] * 100
        self.vitesse = 0.7 * self.vitesse + 0.3 * dep / dt
        self.cumul += dep
        if dep > 0.5:
            self.t_mouv = t
        alertes = []
        if lum < self.r["luminance_min"]:
            self.sombres += 1
            alertes.append("trop sombre")
        elif rel < self.r["nettete_min_rel"]:
            self.floues += 1
            alertes.append("image floue (bougé)")
        else:
            if self.cand is None or rel > self.cand[0]:
                self.cand = (rel, im, t)
        # vue qui traverse l'image en moins de ~3 s : bougé, peu d'images pour choisir la plus
        # nette, raccords fragiles ; il faut ralentir
        if self.vitesse > self.r["vitesse_max_pct_s"]:
            alertes.append("trop rapide : ralentir")
        if t - self.t_mouv > self.r["immobile_s"]:
            alertes.append("immobile")
        if self.cand is not None and (self.t_dern is None or self.cumul >= self.r["deplacement_pct"]
                                      or t - self.t_dern >= self.r["ecart_max_s"]):
            garder(self.cand[1], self.cand[2])
            self.utiles += 1
            self.t_dern, self.cumul, self.cand = t, 0.0, None
        self.alerte = ", ".join(alertes)

    def etat(self):
        return dict(images_vues=self.vues, utiles=self.utiles, floues=self.floues, sombres=self.sombres,
                    vitesse_pct_s=round(self.vitesse, 1), alerte=self.alerte)


class RecepteurDrone:
    """Reçoit le retour vidéo (RTMP de DJI Fly ou périphérique de capture) dans un fil à part."""

    def __init__(self, dossier=None, source="rtmp", port=PORT_RTMP, peripherique=0, reglages=None):
        self.dossier = os.path.join(dossier, "drone") if dossier else None
        self.source = source
        self.port = port
        self.peripherique = int(peripherique)
        self.juge = Juge(reglages)
        self.lock = threading.Lock()
        self.derniere = None        # JPEG de la dernière image
        self.etat_txt = "arrêté"
        self.erreur = ""
        self.recu = False
        self.t0 = None
        self.proc = None
        self.actif = False
        self.fil = None

    # --- réception -----------------------------------------------------------
    def url(self, adresse="0.0.0.0"):
        return f"rtmp://{adresse}:{self.port}/{CHEMIN_RTMP}"

    def demarrer(self):
        if self.actif:
            return self
        self.actif = True
        self.erreur = ""
        self.fil = threading.Thread(target=self._boucle, daemon=True)
        self.fil.start()
        return self

    def arreter(self):
        self.actif = False
        p = self.proc
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
        self.etat_txt = "arrêté"

    def _boucle(self):
        while self.actif:
            try:
                if self.source == "usb":
                    self._lire_usb()
                else:
                    self._lire_rtmp()
            except Exception as e:  # noqa: BLE001
                self.erreur = str(e)
            if self.actif:
                # flux coupé (drone posé, diffusion arrêtée) : on se remet à l'écoute
                self.etat_txt = "en attente du drone"
                time.sleep(1.0)

    def _lire_rtmp(self):
        exe = ffmpeg_exe()
        if not exe:
            self.erreur = "ffmpeg introuvable : réception du drone impossible"
            self.actif = False
            return
        ips = self.juge.r["analyse_ips"]
        # ffmpeg écoute en serveur RTMP ; sort des JPEG à `ips` images par seconde (taille du retour)
        args = [exe, "-hide_banner", "-loglevel", "error", "-listen", "1", "-timeout", "-1",
                "-i", self.url(), "-an", "-vf", f"fps={ips}", "-f", "image2pipe", "-c:v", "mjpeg",
                "-q:v", "3", "pipe:1"]
        self.etat_txt = "en attente du drone"
        cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=cf)
        buf = b""
        while self.actif:
            morceau = self.proc.stdout.read1(1 << 16) if hasattr(self.proc.stdout, "read1") else self.proc.stdout.read(1 << 16)
            if not morceau:
                break
            buf += morceau
            while True:
                a = buf.find(b"\xff\xd8")
                b = buf.find(b"\xff\xd9", a + 2)
                if a < 0 or b < 0:
                    break
                self._image_jpeg(buf[a:b + 2])
                buf = buf[b + 2:]
        if self.proc.poll() is None:
            self.proc.terminate()

    def _lire_usb(self):
        import cv2
        cap = cv2.VideoCapture(self.peripherique)
        if not cap.isOpened():
            self.erreur = f"récepteur vidéo n° {self.peripherique} introuvable"
            time.sleep(2)
            return
        pas = 1.0 / self.juge.r["analyse_ips"]
        t_suiv = 0.0
        while self.actif:
            ok, im = cap.read()
            if not ok:
                break
            t = time.time()
            if t >= t_suiv:
                t_suiv = t + pas
                ok, jpg = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 90])
                if ok:
                    self._image(im, jpg.tobytes())
        cap.release()

    def _image_jpeg(self, jpg):
        import cv2
        im = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        if im is not None:
            self._image(im, jpg)

    def _image(self, im, jpg):
        if self.t0 is None:
            self.t0 = time.time()
        t = time.time() - self.t0
        self.recu = True
        self.etat_txt = "reçu"
        with self.lock:
            self.derniere = jpg
            self.juge.voir(im, t, self._garder)

    def _garder(self, im, t):
        if not self.dossier:
            return
        import cv2
        os.makedirs(self.dossier, exist_ok=True)
        cv2.imwrite(os.path.join(self.dossier, f"drone_t{t:08.2f}.jpg".replace(".", "_", 1)), im,
                    [cv2.IMWRITE_JPEG_QUALITY, 92])

    def etat(self):
        with self.lock:
            e = self.juge.etat()
        e.update(actif=self.actif, etat=self.etat_txt, erreur=self.erreur, source=self.source,
                 port=self.port, chemin=CHEMIN_RTMP, dossier=self.dossier, recu=self.recu)
        return e
