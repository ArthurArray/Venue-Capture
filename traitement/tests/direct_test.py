"""Test de l'aperçu en direct : un faux iPhone parcourt une salle de synthèse et envoie ses paquets.

Salle 24 × 9 × 32 m, murs texturés (damier de couleurs par mur). Le faux iPhone envoie,
comme l'app 0.12.0 : une image allégée par pas (pose ARKit, intrinsèques, points suivis),
une « photo » tous les 4 pas, et les cubes dont l'état change, chiffrés avec la clé de
l'ordinateur (AES-256-GCM). Contrôles :
- refus d'un paquet en clair, d'un iPhone appairé à un autre ordinateur (autre clé), d'un paquet
  modifié en route, d'un paquet rejoué ;
- tous les paquets sont acceptés, les cubes reçus sont ceux envoyés ;
- la couleur des cubes vient de la bonne surface (écart moyen à la vraie couleur) ;
- un serveur relancé demande de tout renvoyer ;
- les PLY sont écrits.

python traitement/tests/direct_test.py [--garder DOSSIER] [--port 8765] [--attendre]
"""
import argparse
import io
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from venuecapture.direct import Cle, Serveur, Tunnel, faire_paquet  # noqa: E402

L, H, P = 24.0, 9.0, 32.0          # salle : x ∈ [-L/2, L/2], y ∈ [0, H], z ∈ [-P/2, P/2]
VOX = 0.25
W, HT, F = 640, 480, 520.0          # image envoyée (déjà réduite)
COULEURS = {  # couleur de base par surface
    "sol": (150, 110, 70), "plafond": (60, 60, 70), "x-": (200, 60, 60), "x+": (60, 160, 70),
    "z-": (60, 90, 200), "z+": (220, 200, 80)}


def texture(nom, a, b):
    base = np.array(COULEURS[nom], dtype=np.float64)
    damier = ((np.floor(a / 2.0) + np.floor(b / 2.0)) % 2)[..., None]
    return np.clip(base * (0.75 + 0.5 * damier), 0, 255)


def couleur_point(p):
    """Vraie couleur d'un point de la surface de la salle."""
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    out = np.zeros((len(p), 3))
    d = np.stack([abs(y), abs(y - H), abs(x + L / 2), abs(x - L / 2), abs(z + P / 2), abs(z - P / 2)], 1)
    s = d.argmin(1)
    for i, (nom, a, b) in enumerate([("sol", x, z), ("plafond", x, z), ("x-", z, y), ("x+", z, y),
                                     ("z-", x, y), ("z+", x, y)]):
        m = s == i
        out[m] = texture(nom, a[m], b[m])
    return out


def rendu(pose):
    """Image de la salle vue par la caméra (lancer de rayons sur la boîte)."""
    T = np.array(pose)
    R, c = T[:3, :3], T[:3, 3]
    u, v = np.meshgrid(np.arange(W) + 0.5, np.arange(HT) + 0.5)
    d_cam = np.stack([(u - W / 2) / F, -(v - HT / 2) / F, -np.ones_like(u)], -1)
    d = d_cam @ R.T
    with np.errstate(divide="ignore", invalid="ignore"):
        ts = []
        for ax, lo, hi in ((0, -L / 2, L / 2), (1, 0.0, H), (2, -P / 2, P / 2)):
            t_lo = (lo - c[ax]) / d[..., ax]
            t_hi = (hi - c[ax]) / d[..., ax]
            ts.append(np.where(d[..., ax] > 0, t_hi, t_lo))
        t = np.nanmin(np.where(np.stack(ts) > 0, np.stack(ts), np.inf), axis=0)
    p = c + d * t[..., None]
    img = couleur_point(p.reshape(-1, 3)).reshape(HT, W, 3)
    return img.astype(np.uint8), p.reshape(-1, 3)


def pose_vers(pos, cible):
    z = np.array(pos) - np.array(cible)
    z /= np.linalg.norm(z)
    x = np.cross([0, 1, 0], z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    T = np.eye(4)
    T[:3, 0], T[:3, 1], T[:3, 2], T[:3, 3] = x, y, z, pos
    return T.tolist()


def jpeg(img, q=60):
    b = io.BytesIO()
    Image.fromarray(img).save(b, "JPEG", quality=q)
    return b.getvalue()


COMPTEUR = [0]


def chiffre(cle, meta, data=None):
    COMPTEUR[0] += 1
    meta = dict(meta, compteur=meta.get("compteur", COMPTEUR[0]), heure=meta.get("heure", time.time()))
    return cle.chiffrer(faire_paquet(meta, data))


def poster(url, corps):
    req = urllib.request.Request(url, data=corps, method="POST",
                                 headers={"Content-Type": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def envoyer(url, cle, meta, data=None):
    return json.loads(cle.dechiffrer(poster(url, chiffre(cle, meta, data)), b"VCR2"))


def refuse(url, corps):
    try:
        poster(url, corps)
        return None
    except urllib.error.HTTPError as e:
        return e.code


class FauxIphone:
    def __init__(self, url, cle):
        self.url, self.cle = url, cle
        self.vues: dict[tuple, int] = {}
        self.envoye: dict[tuple, int] = {}
        self.session = "test-" + str(time.time())
        self.octets = 0

    def pas(self, i, pos, cible, photo):
        pose = pose_vers(pos, cible)
        img, pts = rendu(pose)
        rng = np.random.default_rng(i)
        echant = pts[rng.choice(len(pts), 300, replace=False)]
        # cubes : chaque pixel touché compte une vue pour son cube (comme la couverture de l'app)
        cles = {tuple(k) for k in np.floor(pts[::7] / VOX).astype(int)}
        for k in cles:
            self.vues[k] = self.vues.get(k, 0) + 1
        delta = []
        for k, n in self.vues.items():
            etat = 3 if n >= 3 else 2
            if self.envoye.get(k) != etat:
                self.envoye[k] = etat
                cx, cy, cz = ((np.array(k) + 0.5) * VOX).round(3)
                delta.append([float(cx), float(cy), float(cz), etat, 0])
        meta = {"type": "photo" if photo else "image", "t": i * 1.0, "passe": "tours", "repere": 1,
                "zone": 0, "pose": pose, "K": [F * 3, F * 3, W * 1.5, HT * 1.5],
                "taille_capteur": [W * 3, HT * 3], "echelle": 1 / 3, "taille": [W, HT], "suivi_ok": True,
                "points": echant.round(3).ravel().tolist(), "capture": "Salle de synthèse",
                "session": self.session, "voxel_m": VOX, "voxels": delta}
        if photo:
            meta["fichier"] = f"{i:04d}_tours.jpg"
        data = jpeg(img)
        self.octets += len(data)
        return envoyer(self.url, self.cle, meta, data)


def trajet(n):
    """Tour de la salle en crabe, face aux murs, à 1,6 m puis 4 m de haut."""
    out = []
    for i in range(n):
        a = 2 * np.pi * i / n * 1.5
        h = 1.6 if i < n * 0.6 else 4.0
        pos = [7 * np.cos(a), h, 10 * np.sin(a)]
        cible = [11 * np.cos(a + 0.2), h * 0.6, 15 * np.sin(a + 0.2)]
        out.append((pos, cible))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--garder", help="dossier de la session (sinon temporaire)")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--pas", type=int, default=60)
    ap.add_argument("--attendre", action="store_true", help="laisser le serveur ouvert à la fin")
    a = ap.parse_args()
    dossier = a.garder or tempfile.mkdtemp(prefix="vc_direct_")
    cle = Cle.nouvelle("PC de test")
    srv = Serveur(a.port, cle, dossier).demarrer()
    url = f"http://127.0.0.1:{srv.port}/api/paquet"
    ok = True

    # 1. sécurité
    lien = cle.lien(["100.64.1.2", "192.168.1.20"], srv.port)
    print("lien d'appairage :", lien[:60] + "…", "empreinte", cle.empreinte)
    m = {"type": "voxels", "session": "s1", "capture": "x", "repere": 1}
    autre = Cle.nouvelle("autre ordinateur")
    vrai = chiffre(cle, m)
    modifie = bytearray(chiffre(cle, m))
    modifie[40] ^= 1
    codes = {"en clair": refuse(url, faire_paquet(m)),
             "autre clé": refuse(url, chiffre(autre, m)),
             "même identifiant, autre secret": refuse(url, Cle(cle.ident, autre.secret).chiffrer(faire_paquet(dict(m, compteur=99, heure=time.time())))),
             "modifié en route": refuse(url, bytes(modifie)),
             "heure ancienne": refuse(url, chiffre(cle, dict(m, heure=time.time() - 3600)))}
    rep = json.loads(cle.dechiffrer(poster(url, vrai), b"VCR2"))
    codes["rejoué"] = refuse(url, vrai)
    print("refus :", codes, "; bon paquet :", rep)
    ok &= all(c == 401 for c in codes.values()) and rep.get("ok") is True
    try:
        autre.dechiffrer(poster(url, chiffre(cle, dict(m, session="s2"))), b"VCR2")
        ok = False
    except PermissionError:
        print("réponse illisible sans la clé : OK")

    # 2. parcours
    tel = FauxIphone(url, cle)
    t0 = time.time()
    for i, (pos, cible) in enumerate(trajet(a.pas)):
        rep = tel.pas(i, pos, cible, photo=(i % 4 == 0))
        if not rep.get("ok"):
            print("ÉCHEC : paquet refusé", rep)
            ok = False
    dt = time.time() - t0
    s = srv.direct.courante
    print(f"{a.pas} paquets en {dt:.1f} s ({1000 * dt / a.pas:.0f} ms/paquet côté serveur+test), "
          f"{tel.octets / a.pas / 1024:.0f} ko par image")
    print(f"scène « {s.id} » : {s.n_images} images, {s.n_photos} photos, {s.vox.n} cubes, {s.pts.n} points")
    ok &= s.vox.n == len(tel.envoye) and s.n_photos == (a.pas + 3) // 4

    # 3. couleurs : écart à la vraie couleur de la surface
    V = s.vox.v
    colores = V[:, 8] > 0
    vrai = couleur_point(V[colores, :3].astype(np.float64))
    err = np.abs(V[colores, 5:8] - vrai).mean(1)
    bon = (err < 40).mean()
    print(f"cubes colorés : {colores.mean():.1%} ; couleur juste (écart < 40/255) : {bon:.1%} ; "
          f"écart médian {np.median(err):.1f}")
    ok &= colores.mean() > 0.9 and bon > 0.8
    P = s.pts.v
    errp = np.abs(P[:, 3:6] - couleur_point(P[:, :3].astype(np.float64))).mean(1)
    print(f"points : {len(P)}, couleur juste : {(errp < 40).mean():.1%}")
    ok &= (errp < 40).mean() > 0.9

    # 4. page et état pour la visualisation
    with urllib.request.urlopen(f"http://127.0.0.1:{srv.port}/api/etat?depuis=0", timeout=10) as r:
        d = json.loads(r.read())
    print(f"/api/etat : {len(d['cubes']['i'])} cubes, {len(d['points']['i'])} points, "
          f"{len(d['trajet'])} positions, couverture {d['resume']['etats']}")
    with urllib.request.urlopen(f"http://127.0.0.1:{srv.port}/", timeout=10) as r:
        ok &= b"WebGL" in r.read()
    # requête arrivée par le tunnel Cloudflare (de 127.0.0.1 aussi) : vue refusée
    for chemin in ("/", "/api/etat", "/api/image"):
        req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{chemin}", headers={"Cf-Ray": "abc", "Cf-Connecting-Ip": "1.2.3.4"})
        try:
            urllib.request.urlopen(req, timeout=10)
            print("ÉCHEC : vue servie à travers le tunnel", chemin)
            ok = False
        except urllib.error.HTTPError as e:
            ok &= e.code == 403
    print("vue 3D refusée à travers le tunnel : OK")

    # carte « Connecter l'iPhone » : QR code et clé réservés à la fenêtre d'aperçu de cet ordinateur
    base = f"http://127.0.0.1:{srv.port}"

    def appel(chemin, entetes, methode="GET"):
        req = urllib.request.Request(base + chemin, headers=entetes, method=methode,
                                     data=b"" if methode == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""
    loc = {"X-VC-Local": "1"}
    for chemin, meth in (("/api/appairage", "GET"), ("/api/qr.png", "GET"), ("/api/nouvelle-cle", "POST"),
                         ("/api/ouvrir-dossier", "POST")):
        sans = appel(chemin, {}, meth)[0]
        tun = appel(chemin, dict(loc, **{"Cf-Ray": "abc", "Cf-Connecting-Ip": "1.2.3.4"}), meth)[0]
        ok &= sans == 403 and tun == 403
        print(f"{chemin} sans en-tête {sans}, par le tunnel {tun}")
    st, corps = appel("/api/appairage", loc)
    info = json.loads(corps)
    ok &= st == 200 and info["empreinte"] == cle.empreinte and info["lien"].startswith("venuecapture://apparier")
    ok &= info["dernier_paquet_s"] is not None and info["tunnel"]["etat"] == "absent"
    st, png = appel("/api/qr.png", loc)
    ok &= st == 200 and png[:8] == b"\x89PNG\r\n\x1a\n"
    print("appairage :", {k: info[k] for k in ("empreinte", "tunnel", "dernier_paquet_s")}, "; QR", len(png), "octets")
    srv.direct.fichier_cle = os.path.join(dossier, "cle_test.json")
    st, _ = appel("/api/nouvelle-cle", loc, "POST")
    nouvelle = srv.direct.cle
    ok &= st == 200 and nouvelle.empreinte != cle.empreinte and os.path.exists(srv.direct.fichier_cle)
    ok &= refuse(url, chiffre(cle, dict(m, session="s9"))) == 401
    print(f"nouvelle clé {nouvelle.empreinte} : l'ancienne est refusée")
    srv.direct.changer_cle(cle)  # retour à la clé du test pour la suite

    # tunnel : adresse lue dans la sortie de cloudflared (faux cloudflared)
    faux = os.path.join(dossier, "faux_cloudflared.py")
    with open(faux, "w") as fh:
        fh.write("import sys, time\nprint('INF Requesting new quick Tunnel', flush=True)\n"
                 "print('INF |  https://exemple-mots-au-hasard.trycloudflare.com  |', flush=True)\ntime.sleep(30)\n")
    exe = os.path.join(dossier, "faux_cloudflared")
    with open(exe, "w") as fh:
        fh.write(f"#!/bin/sh\nexec {sys.executable} {faux} \"$@\"\n")
    os.chmod(exe, 0o755)
    t = Tunnel(srv.port, exe=exe, delai_s=10).demarrer()
    url = t.attendre()
    t.arreter()
    print("tunnel (faux cloudflared) :", url)
    ok &= url == "https://exemple-mots-au-hasard.trycloudflare.com"
    lien = cle.lien([url, "192.168.1.20"], srv.port)
    ok &= "trycloudflare.com" in urllib.parse.unquote(lien)
    t2 = Tunnel(srv.port, exe=None, delai_s=2)
    t2.exe = None
    t2.demarrer()
    print("sans cloudflared :", t2.erreur)

    # 5. serveur relancé : l'iPhone doit tout renvoyer
    if a.attendre:
        print(f"page : http://127.0.0.1:{srv.port}/  (Ctrl-C pour finir)")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    fichiers = srv.arreter()
    srv2 = Serveur(0, cle, None).demarrer()
    rep = envoyer(f"http://127.0.0.1:{srv2.port}/api/paquet", cle,
                  {"type": "image", "session": tel.session, "capture": "x", "repere": 1})
    print("serveur relancé, réponse :", rep)
    ok &= rep.get("tout_renvoyer") is True
    srv2.arreter()
    print("PLY écrits :", [os.path.basename(f) for f in fichiers])
    ok &= len(fichiers) == 2 and all(os.path.getsize(f) > 1000 for f in fichiers)
    ok &= os.path.exists(os.path.join(dossier, "photos", "0000_tours.jpg"))
    print("RÉSULTAT :", "OK" if ok else "ÉCHEC")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
