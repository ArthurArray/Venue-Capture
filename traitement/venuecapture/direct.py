"""Aperçu en direct du scan (application bureau ≥ 0.8.0, app iPhone ≥ 0.11.0), facultatif.

L'iPhone garde toute la capture en pleine qualité ; pendant le scan, il envoie en plus un aperçu
allégé : environ une image par seconde avec sa pose ARKit et ses points (suivis, LiDAR), une
vignette de chaque photo prise, et les cubes du lieu dont l'état de couverture a changé.

Ce module reçoit ces paquets (serveur HTTP, port 8765 par défaut), colore les cubes avec les
images (vue la plus proche et la plus frontale, cubes cachés écartés par un tampon de profondeur
grossier) et sert une page de visualisation 3D dans le navigateur : lieu en cubes colorés ou
état de couverture, nuage de points, trajet, dernière image.

Réseau : l'iPhone en 4G et l'ordinateur sur un autre réseau ne se voient pas directement ;
Tailscale (gratuit, iPhone + ordinateur sur le même compte) les relie, et l'iPhone vise
l'adresse Tailscale de l'ordinateur (100.x.y.z). Sur un même Wi-Fi, l'adresse locale suffit.

Paquet : b"VCD1", longueur du JSON (uint32 gros-boutiste), JSON, puis JPEG éventuel.

Ligne de commande : python -m venuecapture.direct [--port 8765] [--code ABC123] [--dossier D]
"""
import argparse
import io
import ipaddress
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

PORT = 8765
TAILLE_MAX = 16 * 1024 * 1024
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ETATS = ["hors", "sombre", "faible", "ok", "masque", "lisse"]
# Réglages du coloriage : distance maximale d'une vue utile, taille du tampon de profondeur,
# tolérance de profondeur (en cubes), grille des points.
DISTANCE_MAX_M = 25.0
ZBUF = (96, 72)
ZBUF_TOL_CUBES = 2.5
POINTS_PAS_M = 0.05
IMAGES_GARDEES = 40


def nouveau_code(n=6):
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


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
        self.photos = []      # {fichier, pose, t, passe, n}
        self.images = []      # [(n, jpeg bytes, meta)]
        self.n_images = 0
        self.n_photos = 0
        self.derniere = None
        self.dernier_paquet = 0.0
        self.octets = 0
        self.debut = time.time()

    # --- entrées ---------------------------------------------------------------
    def cubes(self, rows, voxel_m):
        if voxel_m:
            self.voxel_m = float(voxel_m)
        self.rev += 1
        nouveaux = []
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
        etats = {}
        if self.vox.n:
            vals, nb = np.unique(self.vox.v[:, 3].astype(int), return_counts=True)
            etats = {ETATS[int(a)] if 0 <= a < len(ETATS) else str(a): int(b) for a, b in zip(vals, nb)}
        dt = max(1.0, time.time() - self.debut)
        return {"id": self.id, "capture": self.capture, "repere": self.repere,
                "images": self.n_images, "photos": self.n_photos, "cubes": self.vox.n,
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
                        "c": V[:, 5:8].astype(int).ravel().tolist()}
        m = self.pts.rev[:self.pts.n] > depuis
        i = np.nonzero(m)[0]
        P = self.pts.a[i]
        out["points"] = {"i": i.tolist(), "p": np.round(P[:, :3], 3).ravel().tolist(),
                         "c": P[:, 3:6].astype(int).ravel().tolist()}
        out["trajet"] = self.trajet[-5000:]
        out["photos"] = [{k: p[k] for k in ("fichier", "pos", "passe", "n")} for p in self.photos]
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

    def __init__(self, code=None, dossier=None):
        self.code = code or nouveau_code()
        self.lock = threading.Lock()
        self.scenes: dict[tuple, Scene] = {}
        self.courante = None
        self.sessions = set()
        self.erreurs = 0
        self.dossier = dossier
        if dossier:
            os.makedirs(os.path.join(dossier, "photos"), exist_ok=True)

    def scene(self, sid=None):
        if sid:
            for s in self.scenes.values():
                if s.id == sid:
                    return s
        return self.courante

    def recevoir(self, data: bytes) -> dict:
        meta, jpeg = lire_paquet(data)
        img = None
        if jpeg is not None and meta.get("type") in ("image", "photo"):
            try:
                img = decoder_jpeg(jpeg)
            except Exception:  # noqa: BLE001 — image illisible : on garde la pose et les points
                img = None
        rep = {"ok": True}
        with self.lock:
            sess = meta.get("session")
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
            if meta.get("voxels"):
                s.cubes(meta["voxels"], meta.get("voxel_m"))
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
                n = s.n_images + s.n_photos
                if meta["type"] == "photo":
                    s.n_photos += 1
                    s.photos.append({"fichier": meta.get("fichier"), "pos": pos, "passe": meta.get("passe"),
                                     "n": n, "pose": pose})
                else:
                    s.n_images += 1
                s.derniere = {"n": n, "type": meta["type"], "passe": meta.get("passe"),
                              "suivi_ok": meta.get("suivi_ok", True), "pose": pose, "K": K,
                              "taille": list(taille) if taille else None, "recu": time.time()}
                if jpeg:
                    s.images.append((n, jpeg, meta["type"]))
                    del s.images[:-IMAGES_GARDEES]
            rep["cubes"] = s.vox.n
        self._enregistrer(meta, jpeg)
        return rep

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

        def _autorise(self, q):
            if _local(self.client_address[0]):
                return True
            c = self.headers.get("X-VC-Code") or (q.get("code") or [""])[0]
            return secrets.compare_digest(c.strip().upper(), direct.code)

        def do_POST(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            if u.path != "/api/paquet":
                return self._json({"erreur": "inconnu"}, 404)
            if n <= 0 or n > TAILLE_MAX:
                return self._json({"erreur": "taille"}, 413)
            data = self.rfile.read(n)
            c = (self.headers.get("X-VC-Code") or "").strip().upper()
            if not secrets.compare_digest(c, direct.code):
                return self._json({"erreur": "code"}, 401)
            try:
                rep = direct.recevoir(data)
            except Exception as e:  # noqa: BLE001
                direct.erreurs += 1
                return self._json({"erreur": str(e)}, 400)
            self._json(rep)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                return self._envoyer(200, page_viewer(), "text/html; charset=utf-8")
            if u.path == "/api/ping":
                return self._json({"ok": True, "app": "Venue Capture", "apercu": 1})
            if not self._autorise(q):
                return self._json({"erreur": "code"}, 401)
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


class Serveur:
    """Serveur d'aperçu dans un fil à part (utilisé par la fenêtre et la ligne de commande)."""

    def __init__(self, port=PORT, code=None, dossier=None):
        self.direct = Direct(code=code, dossier=dossier)
        self.httpd = ThreadingHTTPServer(("0.0.0.0", port), faire_handler(self.direct))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def demarrer(self):
        self.fil.start()
        return self

    def arreter(self):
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
    ap.add_argument("--code", help="code à saisir dans l'app (par défaut : tiré au hasard)")
    ap.add_argument("--dossier", help="dossier où garder le journal, les vignettes et les PLY")
    ap.add_argument("--sans-navigateur", action="store_true")
    a = ap.parse_args(argv)
    d = a.dossier or dossier_session()
    srv = Serveur(a.port, (a.code or "").upper() or None, d).demarrer()
    print(f"Aperçu en direct : port {srv.port}, code {srv.direct.code}")
    for nom, ip in adresses():
        print(f"  adresse {nom} : {ip}")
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
