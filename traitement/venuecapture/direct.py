"""Aperçu en direct du scan (application bureau ≥ 0.8.0, app iPhone ≥ 0.12.0), facultatif.

L'iPhone garde toute la capture en pleine qualité ; pendant le scan, il envoie en plus un aperçu
allégé : environ une image par seconde avec sa pose ARKit et ses points (suivis, LiDAR), une
vignette de chaque photo prise, et les cubes du lieu dont l'état de couverture a changé.

Fidélité (bureau ≥ 0.12.0, app ≥ 0.15.0) : la couverture affichée est celle que l'iPhone calcule
avec TOUTES ses photos enregistrées (celles du modèle final). Chaque photo arrive en « fiche »
(nom, pose) même si sa vignette est perdue ; une photo renvoyée ne compte qu'une fois, une photo
annulée disparaît. Chaque paquet porte le bilan de l'iPhone (photos, cubes par état) : en cas
d'écart, l'ordinateur demande de tout renvoyer (renvoi complet : les cubes absents sont retirés).

Ce module reçoit ces paquets (serveur HTTP, port 8765 par défaut), colore les cubes avec les
images (vue la plus proche et la plus frontale, cubes cachés écartés par un tampon de profondeur
grossier) et sert une page de visualisation 3D dans le navigateur : lieu en cubes colorés ou
état de couverture, nuage de points, trajet, dernière image.

Réseau : l'iPhone en 4G et l'ordinateur sur un autre réseau ne se voient pas directement
(l'opérateur et la box bloquent les connexions entrantes). Sans aucun compte, l'ordinateur ouvre
un tunnel Cloudflare temporaire (« quick tunnel », programme cloudflared embarqué) : adresse
https://<mots>.trycloudflare.com, mise dans le QR code, nouvelle à chaque démarrage (l'iPhone
rescanne alors le QR code, la clé ne change pas). Cloudflare ne voit que des paquets chiffrés
par notre clé. Sur un même Wi-Fi, l'adresse locale suffit ; Tailscale (100.x) marche aussi.

Sécurité et appairage : chaque ordinateur a sa propre clé secrète (256 bits, tirée au hasard,
gardée dans ~/.venuecapture/apercu_cle.json). L'application bureau la montre en QR code ; l'iPhone
la reçoit en scannant ce QR code depuis l'app (ou l'appareil photo) et la garde dans son trousseau. Chaque
envoi est chiffré et signé avec cette clé (AES-256-GCM) : un iPhone qui n'a pas la clé de CET
ordinateur (une autre copie de l'app, un autre lieu) est refusé, personne sur le réseau ne peut
lire ni modifier les images, un envoi rejoué est refusé (compteur par session, heure à ± 10 min).
La réponse de l'ordinateur est chiffrée de même. La vue 3D n'est servie qu'à l'ordinateur
lui-même (127.0.0.1). « Nouvelle clé » révoque tous les iPhones appairés.

Paquet chiffré : b"VCD2", identifiant de la clé (8 octets), nonce (12), texte chiffré + étiquette
(16). En clair dedans : b"VCD1", longueur du JSON (uint32 gros-boutiste), JSON, puis JPEG éventuel.
Réponse : b"VCR2", identifiant, nonce, JSON chiffré. Données associées : les 12 premiers octets.

Ligne de commande : python -m venuecapture.direct [--port 8765] [--dossier D] [--nouvelle-cle]
"""
import argparse
import base64
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import numpy as np
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PORT = 8765
TAILLE_MAX = 16 * 1024 * 1024
ETATS = ["hors", "sombre", "faible", "ok", "masque", "lisse"]
# Réglages du coloriage : distance maximale d'une vue utile, taille du tampon de profondeur,
# tolérance de profondeur (en cubes), grille des points.
DISTANCE_MAX_M = 25.0
ZBUF = (96, 72)
ZBUF_TOL_CUBES = 2.5
POINTS_PAS_M = 0.05
IMAGES_GARDEES = 40
# Écart entre l'aperçu et le bilan de l'iPhone : nouvel envoi complet au plus toutes les 20 s.
RESYNC_S = 20.0


ECART_HEURE_MAX_S = 600
FICHIER_CLE = os.path.join(os.path.expanduser("~"), ".venuecapture", "apercu_cle.json")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _deb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Cle:
    """Clé secrète de cet ordinateur pour l'aperçu en direct (une seule, partagée par ses iPhones)."""

    def __init__(self, ident: bytes, secret: bytes, nom=""):
        if len(ident) != 8 or len(secret) != 32:
            raise ValueError("clé invalide")
        self.ident, self.secret, self.nom = ident, secret, nom
        self._aead = AESGCM(secret)

    @classmethod
    def nouvelle(cls, nom=None):
        return cls(secrets.token_bytes(8), secrets.token_bytes(32), nom or socket.gethostname())

    @classmethod
    def charger(cls, fichier=FICHIER_CLE, nouvelle=False):
        """Clé gardée sur l'ordinateur ; créée au premier usage (ou si nouvelle=True)."""
        if not nouvelle:
            try:
                with open(fichier, encoding="utf-8") as fh:
                    d = json.load(fh)
                return cls(bytes.fromhex(d["id"]), _deb64(d["cle"]), d.get("nom", ""))
            except (OSError, ValueError, KeyError):
                pass
        c = cls.nouvelle()
        os.makedirs(os.path.dirname(fichier), exist_ok=True)
        tmp = fichier + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"id": c.ident.hex(), "cle": _b64(c.secret), "nom": c.nom,
                       "cree": time.strftime("%Y-%m-%d %H:%M:%S")}, fh)
        os.replace(tmp, fichier)
        return c

    @property
    def empreinte(self):
        """Empreinte courte, affichée des deux côtés pour vérifier l'appairage (pas secrète)."""
        h = hashlib.sha256(b"venuecapture-apercu" + self.secret).hexdigest()[:8].upper()
        return f"{h[:4]}-{h[4:]}"

    def lien(self, adresses, port):
        """Lien d'appairage, mis dans le QR code : lu par le scanner de l'app (≥ 0.14.0) ou par l'appareil photo."""
        q = urlencode({"v": 1, "id": self.ident.hex(), "k": _b64(self.secret),
                       "a": ",".join(adresses), "p": port, "n": self.nom})
        return "venuecapture://apparier?" + q

    def chiffrer(self, en_clair: bytes, magie=b"VCD2") -> bytes:
        nonce = secrets.token_bytes(12)
        tete = magie + self.ident
        return tete + nonce + self._aead.encrypt(nonce, en_clair, tete)

    def dechiffrer(self, data: bytes, magie=b"VCD2") -> bytes:
        if len(data) < 4 + 8 + 12 + 16 or data[:4] != magie:
            raise PermissionError("paquet non chiffré")
        if not secrets.compare_digest(data[4:12], self.ident):
            raise PermissionError("autre clé (iPhone appairé à un autre ordinateur)")
        try:
            return self._aead.decrypt(data[12:24], data[24:], data[:12])
        except InvalidTag:
            raise PermissionError("signature invalide") from None


def qr_image(texte, taille_module=6):
    """QR code (image PIL) du lien d'appairage."""
    import qrcode
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=taille_module, border=3)
    q.add_data(texte)
    q.make(fit=True)
    return q.make_image(fill_color="black", back_color="white").get_image().convert("RGB")


def lire_paquet(data: bytes):
    if len(data) < 8 or data[:4] != b"VCD1":
        raise ValueError("paquet inconnu")
    (n,) = struct.unpack(">I", data[4:8])
    if 8 + n > len(data):
        raise ValueError("paquet tronqué")
    meta = json.loads(data[8:8 + n].decode("utf-8"))
    jpeg = data[8 + n:] or None
    return meta, jpeg


def faire_paquet(meta: dict, jpeg: bytes | None = None) -> bytes:
    j = json.dumps(meta).encode("utf-8")
    return b"VCD1" + struct.pack(">I", len(j)) + j + (jpeg or b"")


def decoder_jpeg(jpeg: bytes):
    from PIL import Image
    with Image.open(io.BytesIO(jpeg)) as im:
        return np.asarray(im.convert("RGB"))


def projeter(pts, pose, K, taille):
    """Projette des points monde dans l'image (convention ARKit). Renvoie u, v, profondeur, valide."""
    T = np.asarray(pose, dtype=np.float64)
    R, t = T[:3, :3], T[:3, 3]
    pc = (pts - t) @ R  # = R^T (p - t)
    z = -pc[:, 2]
    fx, fy, cx, cy = K
    with np.errstate(divide="ignore", invalid="ignore"):
        u = fx * pc[:, 0] / z + cx
        v = cy - fy * pc[:, 1] / z
    w, h = taille
    ok = (z > 0.15) & (z < DISTANCE_MAX_M) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
    return u, v, z, ok


class Tableau:
    """Tableau numpy qui grandit, avec la révision de la dernière modification de chaque ligne."""

    def __init__(self, cols, dtype=np.float32):
        self.n = 0
        self.a = np.zeros((1024, cols), dtype=dtype)
        self.rev = np.zeros(1024, dtype=np.int64)

    def ajouter(self, k):
        if self.n + k > len(self.a):
            cap = max(len(self.a) * 2, self.n + k)
            a = np.zeros((cap, self.a.shape[1]), dtype=self.a.dtype)
            a[:self.n] = self.a[:self.n]
            r = np.zeros(cap, dtype=np.int64)
            r[:self.n] = self.rev[:self.n]
            self.a, self.rev = a, r
        i = np.arange(self.n, self.n + k)
        self.n += k
        return i

    @property
    def v(self):
        return self.a[:self.n]


class Scene:
    """Un repère AR d'une capture : cubes, points, trajet, images."""

    def __init__(self, capture, repere):
        self.capture = capture
        self.repere = repere
        self.id = f"{capture or 'capture'} · repère {repere}"
        self.rev = 0
        self.voxel_m = 0.25
        self.vox_index: dict[tuple, int] = {}
        # x, y, z, état, risques, r, g, b, score de la couleur
        self.vox = Tableau(9)
        self.pts_index: dict[tuple, int] = {}
        self.pts = Tableau(7)  # x, y, z, r, g, b, lidar
        self.trajet = []      # [x, y, z, t]
        self.photos = {}      # fichier -> {fichier, pos, passe, n, pose} : toutes les photos ENREGISTRÉES
        self.vignettes = set()  # fichiers dont la vignette est arrivée (couleur seulement)
        self.images = []      # [(n, jpeg bytes, meta)]
        self.n_images = 0
        # Bilan envoyé par l'iPhone (app ≥ 0.15.0) : photos enregistrées, cubes par état d'après
        # TOUTES les photos en pleine qualité. Sert à vérifier que l'aperçu dit la même chose.
        self.iphone = None
        self.synchro = None   # {"identique": bool, "ecart_cubes": n, "verifie": heure}
        self.dernier_resync = 0.0
        self.derniere = None
        self.dernier_paquet = 0.0
        self.octets = 0
        self.debut = time.time()

    # --- entrées ---------------------------------------------------------------
    def cubes(self, rows, voxel_m, complet=False):
        """Cubes dont l'état a changé. complet : l'iPhone renvoie tous ses cubes, ceux qui
        manquent n'existent plus chez lui (annulation, nouveau repère) et sont retirés."""
        if voxel_m:
            self.voxel_m = float(voxel_m)
        self.rev += 1
        nouveaux = []
        if complet and self.vox.n:
            garder = {(round(r[0], 3), round(r[1], 3), round(r[2], 3)) for r in rows if len(r) >= 4}
            for k, i in self.vox_index.items():
                if k not in garder and self.vox.a[i, 3] >= 0:
                    self.vox.a[i, 3] = -1
                    self.vox.rev[i] = self.rev
        for r in rows:
            if len(r) < 4:
                continue
            k = (round(r[0], 3), round(r[1], 3), round(r[2], 3))
            i = self.vox_index.get(k)
            if i is None:
                if r[3] < 0:
                    continue
                nouveaux.append((k, r))
                continue
            self.vox.a[i, 3] = r[3]
            self.vox.a[i, 4] = r[4] if len(r) > 4 else 0
            self.vox.rev[i] = self.rev
        if nouveaux:
            idx = self.vox.ajouter(len(nouveaux))
            for i, (k, r) in zip(idx, nouveaux):
                self.vox_index[k] = int(i)
                self.vox.a[i] = (k[0], k[1], k[2], r[3], r[4] if len(r) > 4 else 0, 128, 128, 128, 0)
                self.vox.rev[i] = self.rev

    def points(self, flat, img, pose, K, taille, lidar):
        p = np.asarray(flat, dtype=np.float64).reshape(-1, 3)
        if not len(p):
            return
        col = np.full((len(p), 3), 160.0)
        if img is not None:
            u, v, _, ok = projeter(p, pose, K, taille)
            col[ok] = img[v[ok].astype(int), u[ok].astype(int)]
        self.rev += 1
        cles = np.floor(p / POINTS_PAS_M).astype(np.int64)
        nouveaux = []
        for j, c in enumerate(map(tuple, cles)):
            i = self.pts_index.get(c)
            if i is None:
                nouveaux.append((c, j))
            elif lidar and not self.pts.a[i, 6]:
                self.pts.a[i] = (*p[j], *col[j], 1)
                self.pts.rev[i] = self.rev
        if nouveaux:
            idx = self.pts.ajouter(len(nouveaux))
            for i, (c, j) in zip(idx, nouveaux):
                self.pts_index[c] = int(i)
                self.pts.a[i] = (*p[j], *col[j], 1 if lidar else 0)
                self.pts.rev[i] = self.rev

    def ajouter_photo(self, meta):
        """Photo enregistrée sur l'iPhone (avec ou sans vignette). Une seule fois par fichier :
        un envoi répété après une réponse perdue ne la compte pas deux fois."""
        f = str(meta.get("fichier") or "")
        pose = meta.get("pose")
        if not f or not pose or f in self.photos:
            return False
        pos = [round(pose[0][3], 3), round(pose[1][3], 3), round(pose[2][3], 3)]
        self.photos[f] = {"fichier": f, "pos": pos, "passe": meta.get("passe"), "n": len(self.photos),
                          "pose": pose}
        self.rev += 1
        return True

    def retirer_photo(self, fichier):
        if self.photos.pop(str(fichier), None) is not None:
            self.vignettes.discard(str(fichier))
            self.rev += 1

    def etats_cubes(self):
        """Nombre de cubes par état (codes 0-5), cubes retirés exclus."""
        n = [0] * len(ETATS)
        if self.vox.n:
            e = self.vox.v[:, 3].astype(int)
            e = e[(e >= 0) & (e < len(ETATS))]
            n = np.bincount(e, minlength=len(ETATS)).tolist()
        return n

    def colorer(self, img, pose, K, taille):
        """Couleur des cubes vus par cette image : vue proche et frontale, cubes cachés écartés."""
        if not self.vox.n:
            return
        V = self.vox.v
        pts = V[:, :3].astype(np.float64)
        u, v, z, ok = projeter(pts, pose, K, taille)
        if not ok.any():
            return
        idx = np.nonzero(ok)[0]
        w, h = taille
        gx = np.clip((u[idx] / w * ZBUF[0]).astype(int), 0, ZBUF[0] - 1)
        gy = np.clip((v[idx] / h * ZBUF[1]).astype(int), 0, ZBUF[1] - 1)
        cell = gy * ZBUF[0] + gx
        zmin = np.full(ZBUF[0] * ZBUF[1], np.inf)
        np.minimum.at(zmin, cell, z[idx])
        vis = z[idx] <= zmin[cell] + ZBUF_TOL_CUBES * self.voxel_m
        idx = idx[vis]
        if not len(idx):
            return
        # score : proche du centre de l'image et proche de l'iPhone
        fx = K[0]
        ru = (u[idx] - w / 2) / fx
        rv = (v[idx] - h / 2) / fx
        score = 1.0 / (z[idx] * (1.0 + ru * ru + rv * rv))
        mieux = score >= 0.8 * V[idx, 8]
        idx, score = idx[mieux], score[mieux]
        if not len(idx):
            return
        self.rev += 1
        c = img[v[idx].astype(int), u[idx].astype(int)].astype(np.float32)
        self.vox.a[idx, 5:8] = c
        self.vox.a[idx, 8] = np.maximum(score, self.vox.a[idx, 8])
        self.vox.rev[idx] = self.rev

    # --- sorties -----------------------------------------------------------------
    def resume(self):
        n = self.etats_cubes()
        etats = {ETATS[i]: c for i, c in enumerate(n) if c}
        dt = max(1.0, time.time() - self.debut)
        iph = self.iphone or {}
        return {"id": self.id, "capture": self.capture, "repere": self.repere,
                "images": self.n_images, "photos": len(self.photos), "vignettes": len(self.vignettes),
                "photos_iphone": iph.get("photos_capture", iph.get("photos")), "synchro": self.synchro,
                "cubes": int(sum(n)),
                "points": self.pts.n, "etats": etats, "voxel_m": self.voxel_m,
                "dernier_paquet_s": round(time.time() - self.dernier_paquet, 1) if self.dernier_paquet else None,
                "debit_ko_s": round(self.octets / dt / 1024, 1),
                "derniere": self.derniere}

    def delta(self, depuis):
        out = {"rev": self.rev, "voxel_m": self.voxel_m}
        m = self.vox.rev[:self.vox.n] > depuis
        i = np.nonzero(m)[0]
        V = self.vox.a[i]
        out["cubes"] = {"i": i.tolist(),
                        "p": np.round(V[:, :3], 3).ravel().tolist(),
                        "e": V[:, 3].astype(int).tolist(),
                        "r": V[:, 4].astype(int).tolist(),
                        "c": V[:, 5:8].astype(int).ravel().tolist(),
                        # 1 = couleur vue sur une image reçue ; 0 = pas encore de couleur
                        "s": (V[:, 8] > 0).astype(int).tolist()}
        m = self.pts.rev[:self.pts.n] > depuis
        i = np.nonzero(m)[0]
        P = self.pts.a[i]
        out["points"] = {"i": i.tolist(), "p": np.round(P[:, :3], 3).ravel().tolist(),
                         "c": P[:, 3:6].astype(int).ravel().tolist()}
        out["trajet"] = self.trajet[-5000:]
        out["photos"] = [{k: p[k] for k in ("fichier", "pos", "passe", "n")} for p in self.photos.values()]
        return out

    def ply(self, quoi="cubes"):
        """Nuage coloré au format PLY (ASCII) : cubes (centres) ou points."""
        if quoi == "points":
            P = self.pts.v
            rows = [(p[0], p[1], p[2], int(p[3]), int(p[4]), int(p[5])) for p in P]
        else:
            V = self.vox.v
            rows = [(p[0], p[1], p[2], int(p[5]), int(p[6]), int(p[7])) for p in V if p[3] >= 0]
        head = ("ply\nformat ascii 1.0\ncomment Venue Capture, apercu en direct (repere ARKit, metres)\n"
                f"element vertex {len(rows)}\nproperty float x\nproperty float y\nproperty float z\n"
                "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
        return head + "".join(f"{x:.3f} {y:.3f} {z:.3f} {r} {g} {b}\n" for x, y, z, r, g, b in rows)


class Direct:
    """État partagé du serveur : scènes, sessions connues, enregistrement sur disque."""

    def __init__(self, cle: Cle, dossier=None):
        self.cle = cle
        self.compteurs: dict[str, int] = {}
        self.refus = 0
        self.lock = threading.Lock()
        self.scenes: dict[tuple, Scene] = {}
        self.courante = None
        self.sessions = set()
        self.dernier_refus = None
        self.tunnel = None
        self.adresses = []
        self.port = PORT
        self.fichier_cle = FICHIER_CLE
        self.erreurs = 0
        self.dossier = dossier
        self.drone = None  # retour vidéo du drone (drone.RecepteurDrone), facultatif
        if dossier:
            os.makedirs(os.path.join(dossier, "photos"), exist_ok=True)

    def changer_cle(self, cle):
        """Nouvelle clé : les iPhones appairés à l'ancienne sont refusés dès maintenant."""
        with self.lock:
            self.cle = cle
            self.compteurs.clear()
            self.sessions.clear()

    def appairage(self):
        """État de la connexion pour la fenêtre d'aperçu (lien du QR code compris : secret)."""
        t = self.tunnel
        if t is None:
            tun = {"etat": "absent"}
        elif t.url:
            tun = {"etat": "pret", "url": t.url}
        elif t.erreur:
            tun = {"etat": "erreur", "erreur": t.erreur}
        else:
            tun = {"etat": "ouverture"}
        urls = [t.url] if t is not None and t.url else []
        adr = [ip for _, ip in self.adresses]
        dr = self.dernier_refus
        with self.lock:
            recu = max((s.dernier_paquet for s in self.scenes.values()), default=0)
        return {"nom": self.cle.nom, "empreinte": self.cle.empreinte, "tunnel": tun,
                "adresses": [{"type": n, "ip": ip} for n, ip in self.adresses],
                "lien": self.cle.lien(urls + adr, self.port), "refus": self.refus,
                "dernier_refus": {"il_y_a_s": round(time.time() - dr[0]), "raison": dr[2]} if dr else None,
                "dernier_paquet_s": round(time.time() - recu, 1) if recu else None,
                "dossier": self.dossier}

    def scene(self, sid=None):
        if sid:
            for s in self.scenes.values():
                if s.id == sid:
                    return s
        return self.courante

    def recevoir(self, data: bytes) -> dict:
        """Paquet chiffré de l'iPhone. PermissionError si la clé, la signature ou le compteur ne vont pas."""
        meta, jpeg = lire_paquet(self.cle.dechiffrer(data))
        sess = str(meta.get("session") or "")
        n = int(meta.get("compteur") or 0)
        if abs(float(meta.get("heure") or 0) - time.time()) > ECART_HEURE_MAX_S:
            raise PermissionError("heure de l'iPhone trop éloignée (envoi rejoué ?)")
        with self.lock:
            if n <= self.compteurs.get(sess, 0):
                raise PermissionError("envoi rejoué")
            self.compteurs[sess] = n
        img = None
        if jpeg is not None and meta.get("type") in ("image", "photo"):
            try:
                img = decoder_jpeg(jpeg)
            except Exception:  # noqa: BLE001 — image illisible : on garde la pose et les points
                img = None
        rep = {"ok": True}
        rep["compteur"] = n
        with self.lock:
            if sess and sess not in self.sessions:
                self.sessions.add(sess)
                if not meta.get("voxels"):
                    rep["tout_renvoyer"] = True
            cle = (meta.get("capture") or "", int(meta.get("repere") or 0))
            s = self.scenes.get(cle)
            if s is None:
                s = self.scenes[cle] = Scene(*cle)
            self.courante = s
            s.dernier_paquet = time.time()
            s.octets += len(data)
            if meta.get("voxels") or meta.get("voxels_complet"):
                s.cubes(meta.get("voxels") or [], meta.get("voxel_m"), bool(meta.get("voxels_complet")))
            # toutes les photos enregistrées, vignette ou pas (app ≥ 0.15.0) ; chacune dans son repère
            for pm in meta.get("photos_meta") or []:
                cp = (cle[0], int(pm.get("repere", cle[1]) or 0))
                sp = self.scenes.get(cp)
                if sp is None:
                    sp = self.scenes[cp] = Scene(*cp)
                sp.ajouter_photo(pm)
            if meta.get("photos_complet"):
                # liste complète des photos de l'iPhone : celles qui n'y sont plus ont été annulées
                garder = {str(pm.get("fichier")) for pm in meta.get("photos_meta") or []}
                for (cap, _), sp in self.scenes.items():
                    if cap == cle[0]:
                        for f in [f for f in sp.photos if f not in garder]:
                            sp.retirer_photo(f)
            for f in meta.get("photos_retirees") or []:
                for (cap, _), sp in self.scenes.items():
                    if cap == cle[0]:
                        sp.retirer_photo(f)
            pose = meta.get("pose")
            if pose and meta.get("type") in ("image", "photo"):
                ech = float(meta.get("echelle") or 1)
                K = [k * ech for k in meta.get("K", [1, 1, 0, 0])]
                taille = meta.get("taille")
                if img is not None:
                    taille = (img.shape[1], img.shape[0])
                pos = [round(pose[0][3], 3), round(pose[1][3], 3), round(pose[2][3], 3)]
                s.trajet.append(pos + [round(float(meta.get("t") or 0), 2)])
                if taille:
                    if meta.get("points"):
                        s.points(meta["points"], img, pose, K, taille, False)
                    if meta.get("points_lidar"):
                        s.points(meta["points_lidar"], img, pose, K, taille, True)
                    if img is not None:
                        s.colorer(img, pose, K, taille)
                n = s.n_images + len(s.vignettes)
                if meta["type"] == "photo":
                    # vignette d'une photo : couleur et image ; la photo compte même sans elle
                    s.ajouter_photo(meta)
                    if img is not None and meta.get("fichier"):
                        s.vignettes.add(str(meta["fichier"]))
                else:
                    s.n_images += 1
                s.derniere = {"n": n, "type": meta["type"], "passe": meta.get("passe"),
                              "suivi_ok": meta.get("suivi_ok", True), "pose": pose, "K": K,
                              "taille": list(taille) if taille else None, "recu": time.time()}
                if jpeg:
                    s.images.append((n, jpeg, meta["type"]))
                    del s.images[:-IMAGES_GARDEES]
            rep["cubes"] = s.vox.n
            if isinstance(meta.get("bilan"), dict):
                self._verifier(s, meta["bilan"], cle[0], rep)
        self._enregistrer(meta, jpeg)
        return rep

    def _verifier(self, s, bilan, capture, rep):
        """Compare l'aperçu au bilan de l'iPhone, une fois ce paquet appliqué (il porte tous les
        changements en attente). Écart : on demande à l'iPhone de tout renvoyer, au plus toutes
        les RESYNC_S secondes. Rien n'est jamais « arrondi » en faveur de la couverture."""
        s.iphone = bilan
        attendu = [int(x) for x in (bilan.get("etats") or [])][:len(ETATS)]
        attendu += [0] * (len(ETATS) - len(attendu))
        ecart = int(sum(abs(a - b) for a, b in zip(attendu, s.etats_cubes())))
        photos = sum(len(x.photos) for (cap, _), x in self.scenes.items() if cap == capture)
        ecart_photos = int(bilan.get("photos", photos)) - photos
        identique = ecart == 0 and ecart_photos == 0
        s.synchro = {"identique": identique, "ecart_cubes": ecart, "ecart_photos": ecart_photos,
                     "verifie": time.time()}
        if not identique and time.time() - s.dernier_resync > RESYNC_S:
            s.dernier_resync = time.time()
            rep["tout_renvoyer"] = True

    def _enregistrer(self, meta, jpeg):
        """Journal des paquets et vignettes des photos (l'aperçu n'est jamais la seule copie)."""
        if not self.dossier:
            return
        try:
            m = {k: v for k, v in meta.items() if k not in ("points", "points_lidar")}
            with open(os.path.join(self.dossier, "paquets.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(m, ensure_ascii=False) + "\n")
            if jpeg and meta.get("type") == "photo" and meta.get("fichier"):
                nom = os.path.basename(str(meta["fichier"]))
                with open(os.path.join(self.dossier, "photos", nom), "wb") as fh:
                    fh.write(jpeg)
        except OSError:
            pass

    def exporter(self):
        """Écrit un PLY par scène dans le dossier de la session. Renvoie les fichiers écrits."""
        if not self.dossier:
            return []
        out = []
        with self.lock:
            for s in self.scenes.values():
                if not s.vox.n and not s.pts.n:
                    continue
                base = f"{(s.capture or 'capture').replace(os.sep, '_')}_repere{s.repere}"
                for quoi in ("cubes", "points"):
                    p = os.path.join(self.dossier, f"{base}_{quoi}.ply")
                    with open(p, "w", encoding="ascii", errors="replace") as fh:
                        fh.write(s.ply(quoi))
                    out.append(p)
        return out


def ouvrir_dossier(path):
    if sys.platform == "darwin":
        subprocess.Popen(["open", path])
    elif os.name == "nt":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", path])


def page_viewer():
    here = os.path.dirname(os.path.abspath(__file__))
    base = getattr(sys, "_MEIPASS", None)
    for d in ([os.path.join(base, "venuecapture")] if base else []) + [here]:
        p = os.path.join(d, "direct_viewer.html")
        if os.path.exists(p):
            with open(p, "rb") as fh:
                return fh.read()
    return b"<p>direct_viewer.html introuvable</p>"


def _local(addr):
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def faire_handler(direct: Direct):
    class H(BaseHTTPRequestHandler):
        server_version = "VenueCaptureDirect"
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):  # silencieux : le journal est dans la fenêtre
            pass

        def _envoyer(self, code, corps: bytes, type_="application/json", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(corps)

        def _json(self, obj, code=200):
            self._envoyer(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

        def _local(self):
            # Le tunnel Cloudflare arrive aussi de 127.0.0.1 : ses en-têtes le trahissent.
            if any(self.headers.get(h) for h in ("Cf-Connecting-Ip", "Cf-Ray", "X-Forwarded-For", "Forwarded")):
                return False
            return _local(self.client_address[0])

        def _autorise(self, q):
            # la vue 3D et les images ne sortent pas de l'ordinateur
            return self._local()

        def _commande_locale(self):
            # Commandes de la fenêtre d'aperçu : sur cet ordinateur, et avec un en-tête qu'une page
            # web d'un autre site ne peut pas envoyer sans autorisation (CORS jamais accordé ici).
            return self._local() and self.headers.get("X-VC-Local") == "1"

        def do_POST(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            if u.path in ("/api/drone/demarrer", "/api/drone/arreter"):
                if n:
                    self.rfile.read(min(n, 4096))
                if not self._commande_locale():
                    return self._json({"erreur": "réservé à cet ordinateur"}, 403)
                from .drone import RecepteurDrone
                q = parse_qs(u.query)
                if direct.drone:
                    direct.drone.arreter()
                    if u.path.endswith("arreter"):
                        return self._json({"ok": True})
                if u.path.endswith("demarrer"):
                    src = (q.get("source") or ["rtmp"])[0]
                    direct.drone = RecepteurDrone(direct.dossier, source="usb" if src == "usb" else "rtmp",
                                                  peripherique=int((q.get("n") or ["0"])[0] or 0)).demarrer()
                return self._json({"ok": True})
            if u.path in ("/api/nouvelle-cle", "/api/ouvrir-dossier"):
                if n:
                    self.rfile.read(min(n, 4096))
                if not self._commande_locale():
                    return self._json({"erreur": "réservé à cet ordinateur"}, 403)
                if u.path == "/api/nouvelle-cle":
                    direct.changer_cle(Cle.charger(direct.fichier_cle, nouvelle=True))
                elif direct.dossier:
                    ouvrir_dossier(direct.dossier)
                return self._json({"ok": True})
            if u.path != "/api/paquet":
                return self._json({"erreur": "inconnu"}, 404)
            if n <= 0 or n > TAILLE_MAX:
                return self._json({"erreur": "taille"}, 413)
            data = self.rfile.read(n)
            try:
                rep = direct.recevoir(data)
            except PermissionError as e:
                direct.refus += 1
                direct.dernier_refus = (time.time(), self.client_address[0], str(e))
                return self._json({"erreur": "refusé"}, 401)
            except Exception:  # noqa: BLE001
                direct.erreurs += 1
                return self._json({"erreur": "paquet illisible"}, 400)
            corps = direct.cle.chiffrer(json.dumps(rep).encode("utf-8"), b"VCR2")
            self._envoyer(200, corps, "application/octet-stream")

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                if not self._local():
                    return self._json({"erreur": "vue réservée à cet ordinateur"}, 403)
                return self._envoyer(200, page_viewer(), "text/html; charset=utf-8")
            if not self._autorise(q):
                return self._json({"erreur": "vue réservée à cet ordinateur"}, 403)
            if u.path in ("/api/appairage", "/api/qr.png"):
                # contient la clé secrète : jamais pour une autre page web
                if not self._commande_locale():
                    return self._json({"erreur": "réservé à cet ordinateur"}, 403)
                info = direct.appairage()
                if u.path == "/api/appairage":
                    return self._json(info)
                buf = io.BytesIO()
                qr_image(info["lien"], 8).save(buf, "PNG")
                return self._envoyer(200, buf.getvalue(), "image/png")
            if u.path == "/api/drone":
                d = direct.drone
                e = d.etat() if d else {"actif": False, "etat": "arrêté"}
                port = d.port if d else 1935
                from .drone import CHEMIN_RTMP
                e["urls"] = [f"rtmp://{ip}:{port}/{CHEMIN_RTMP}" for _, ip in direct.adresses]
                return self._json(e)
            if u.path == "/api/drone/image":
                d = direct.drone
                if not d or not d.derniere:
                    return self._json({"erreur": "aucune image"}, 404)
                return self._envoyer(200, d.derniere, "image/jpeg")
            sid = (q.get("scene") or [None])[0]
            with direct.lock:
                s = direct.scene(sid)
                if u.path == "/api/scenes":
                    return self._json({"scenes": [x.resume() for x in direct.scenes.values()],
                                       "courante": direct.courante.id if direct.courante else None,
                                       "erreurs": direct.erreurs})
                if s is None:
                    return self._json({"attente": True, "scenes": []})
                if u.path == "/api/etat":
                    depuis = int((q.get("depuis") or ["0"])[0])
                    d = s.delta(depuis)
                    d["resume"] = s.resume()
                    return self._json(d)
                if u.path == "/api/image":
                    if not s.images:
                        return self._json({"erreur": "aucune image"}, 404)
                    n = (q.get("n") or [None])[0]
                    im = next((x for x in s.images if str(x[0]) == n), s.images[-1])
                    return self._envoyer(200, im[1], "image/jpeg")
                if u.path == "/api/ply":
                    quoi = (q.get("quoi") or ["cubes"])[0]
                    nom = f"apercu_{s.repere}_{quoi}.ply"
                    return self._envoyer(200, s.ply(quoi).encode("ascii", "replace"), "application/octet-stream",
                                         {"Content-Disposition": f'attachment; filename="{nom}"'})
            return self._json({"erreur": "inconnu"}, 404)

    return H


def adresses():
    """Adresses de l'ordinateur : Tailscale (100.64.0.0/10) d'abord, puis réseau local."""
    vues = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            vues.add(info[4][0])
    except OSError:
        pass
    for cible in ("8.8.8.8", "100.100.100.100"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as so:
                so.connect((cible, 80))
                vues.add(so.getsockname()[0])
        except OSError:
            pass
    ts = _tailscale_ip()
    if ts:
        vues.add(ts)
    cgnat = ipaddress.ip_network("100.64.0.0/10")
    out = []
    for a in vues:
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local:
            continue
        out.append(("Tailscale" if ip in cgnat else "réseau local", a))
    out.sort(key=lambda x: (x[0] != "Tailscale", x[1]))
    return out


def _tailscale_ip():
    exe = ["tailscale"]
    if sys.platform == "darwin" and os.path.exists("/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        exe = ["/Applications/Tailscale.app/Contents/MacOS/Tailscale"]
    try:
        r = subprocess.run(exe + ["ip", "-4"], capture_output=True, text=True, timeout=3,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        a = r.stdout.strip().splitlines()
        return a[0].strip() if r.returncode == 0 and a else None
    except (OSError, subprocess.SubprocessError):
        return None


TUNNEL_URL = re.compile(r"https://[-a-z0-9]+\.trycloudflare\.com")


def cloudflared_exe():
    """cloudflared embarqué (application bureau) ou installé sur l'ordinateur ; None sinon."""
    nom = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    bases = []
    if getattr(sys, "frozen", False):
        bases.append(os.path.join(os.path.dirname(sys.executable), "cloudflared"))
        if getattr(sys, "_MEIPASS", None):
            bases.append(os.path.join(sys._MEIPASS, "cloudflared"))
    for b in bases:
        p = os.path.join(b, nom)
        if os.path.exists(p):
            return p
    return shutil.which("cloudflared")


class Tunnel:
    """Tunnel Cloudflare temporaire sans compte vers le serveur local (cloudflared « quick tunnel »)."""

    def __init__(self, port, exe=None, delai_s=45):
        self.port = port
        self.exe = exe or cloudflared_exe()
        self.delai_s = delai_s
        self.url = None
        self.erreur = None
        self.proc = None
        self._pret = threading.Event()
        self.journal = []

    def demarrer(self, quand_pret=None):
        """Lance cloudflared ; quand_pret(url ou None) est appelé dans un autre fil."""
        if not self.exe:
            self.erreur = "cloudflared introuvable"
            if quand_pret:
                quand_pret(None)
            return self
        cmd = [self.exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            self.erreur = f"cloudflared ne démarre pas : {e}"
            if quand_pret:
                quand_pret(None)
            return self

        def lire():
            for ligne in self.proc.stdout:
                self.journal.append(ligne.rstrip())
                del self.journal[:-200]
                m = TUNNEL_URL.search(ligne)
                if m and not self.url:
                    self.url = m.group(0)
                    self._pret.set()
                    if quand_pret:
                        quand_pret(self.url)
            if not self.url:
                self.erreur = "cloudflared s'est arrêté sans adresse : " + " | ".join(self.journal[-3:])
                self._pret.set()
                if quand_pret:
                    quand_pret(None)

        def garde():
            if not self._pret.wait(self.delai_s):
                self.erreur = f"pas d'adresse de tunnel après {self.delai_s} s (réseau ?)"
                if quand_pret:
                    quand_pret(None)

        threading.Thread(target=lire, daemon=True).start()
        threading.Thread(target=garde, daemon=True).start()
        return self

    def attendre(self):
        self._pret.wait(self.delai_s)
        return self.url

    def arreter(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class Serveur:
    """Serveur d'aperçu dans un fil à part (utilisé par la fenêtre et la ligne de commande)."""

    def __init__(self, port=PORT, cle=None, dossier=None, tunnel=False, tunnel_exe=None):
        self.direct = Direct(cle or Cle.charger(), dossier=dossier)
        self.httpd = ThreadingHTTPServer(("0.0.0.0", port), faire_handler(self.direct))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.direct.port = self.port
        self.fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.avec_tunnel = tunnel
        self.tunnel_exe = tunnel_exe

    def demarrer(self):
        self.fil.start()
        self.direct.adresses = adresses()
        if self.avec_tunnel:
            self.direct.tunnel = Tunnel(self.port, exe=self.tunnel_exe).demarrer()
        return self

    def arreter(self):
        if self.direct.drone:
            self.direct.drone.arreter()
        if self.direct.tunnel:
            self.direct.tunnel.arreter()
        self.httpd.shutdown()
        self.httpd.server_close()
        return self.direct.exporter()

    @property
    def url_locale(self):
        return f"http://127.0.0.1:{self.port}/"


RACINE = os.path.join(os.path.expanduser("~"), "VenueCapture", "apercu_direct")


def dossier_session(racine=None):
    racine = racine or RACINE
    d = os.path.join(racine, time.strftime("%Y-%m-%d_%H-%M-%S"))
    os.makedirs(d, exist_ok=True)
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(description="Aperçu en direct du scan Venue Capture (iPhone → ordinateur)")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--nouvelle-cle", action="store_true",
                    help="nouvelle clé : les iPhones déjà appairés devront scanner le nouveau QR code")
    ap.add_argument("--dossier", help="dossier où garder le journal, les vignettes et les PLY")
    ap.add_argument("--sans-navigateur", action="store_true")
    ap.add_argument("--sans-tunnel", action="store_true", help="pas de tunnel Cloudflare (même Wi-Fi seulement)")
    a = ap.parse_args(argv)
    d = a.dossier or dossier_session()
    srv = Serveur(a.port, Cle.charger(nouvelle=a.nouvelle_cle), d, tunnel=not a.sans_tunnel).demarrer()
    adr = srv.direct.adresses
    cle = srv.direct.cle
    print(f"Aperçu en direct : port {srv.port}, clé {cle.empreinte}")
    for nom, ip in adr:
        print(f"  adresse {nom} : {ip}")
    urls = []
    tunnel = srv.direct.tunnel
    if tunnel:
        if tunnel.attendre():
            urls.append(tunnel.url)
            print(f"  tunnel Internet (4G) : {tunnel.url}")
        else:
            print(f"  pas de tunnel : {tunnel.erreur}")
    lien = cle.lien(urls + [ip for _, ip in adr], srv.port)
    qr = os.path.join(d, "appairage_qr.png")
    try:
        qr_image(lien).save(qr)
        print(f"  QR code d'appairage (à scanner depuis l'app : « Scanner le QR code de l'ordinateur ») : {qr}")
    except ImportError:
        print(f"  lien d'appairage (module qrcode absent) : {lien}")
    print(f"  page : {srv.url_locale}   (enregistrement : {d})")
    if not a.sans_navigateur:
        webbrowser.open(srv.url_locale)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        for p in srv.arreter():
            print("écrit :", p)


if __name__ == "__main__":
    main()
