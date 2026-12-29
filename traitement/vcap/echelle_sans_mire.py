"""Verticale et échelle sans mire ni iPhone (vcap ≥ 0.14.0).

Photos d'appareil photo, vidéo de drone : pas de mire ChArUco, pas de
gravité mesurée, pas de poses AR. On s'en sort ainsi :

Verticale : les photos sont presque toujours prises « droites » ; le haut moyen des photos
donne la verticale à quelques degrés près, puis le plus grand plan horizontal du nuage
(le sol) l'affine, et les lignes verticales des photos la rendent exacte.

Échelle (jamais devinée : sans l'une ou l'autre, le traitement s'arrête) :
1. cotes connues ([[echelle.cotes]]) : une distance réelle entre deux points pointés sur les
   photos (vus sur 2 photos ou plus : triangulés ; vus sur une seule : posés sur le sol), ou
   une dimension du lieu (largeur, profondeur, hauteur) ;
2. plan coté ([plan]) : son échelle fait foi (le calage cherche alors l'échelle sur ±35 % autour
   d'une échelle provisoire tirée de la hauteur des photos, supposées prises debout).
"""
import math
import os

import numpy as np


def normaliser(rec, cams, cible_m=4.0):
    """Échelle provisoire : distance médiane photo -> points vus ≈ cible_m (seuils en mètres sensés)."""
    d = []
    P = {pid: p.xyz for pid, p in rec.points3D.items()}
    for iid, img in rec.images.items():
        if iid not in cams:
            continue
        C = cams[iid].C
        ids = [p.point3D_id for p in img.points2D if p.has_point3D()] if hasattr(img, "points2D") else []
        if len(ids) > 200:
            ids = ids[:: len(ids) // 200]
        for pid in ids:
            if pid in P:
                d.append(np.linalg.norm(P[pid] - C))
    if len(d) < 20:
        Cs = np.array([c.C for c in cams.values()])
        span = np.linalg.norm(Cs.max(0) - Cs.min(0)) or 1.0
        return cible_m * 2 / span
    return cible_m / float(np.median(d))


def verticale_lignes(cams, image_dir, Z, ecart_max_deg=8.0):
    """Affine la verticale Z sur les lignes verticales des photos (angles de murs, poteaux, meubles).
    Une ligne vue sur une photo définit, avec l'objectif, un plan ; ceux de toutes les verticales se
    coupent selon la verticale. Renvoie (Z, nombre de lignes, nombre de photos) ou None si trop peu
    de lignes s'accordent."""
    import cv2
    M, W, F = [], [], []
    for f, c in enumerate(cams.values()):
        im = cv2.imread(os.path.join(image_dir, c.name), cv2.IMREAD_GRAYSCALE)
        if im is None:
            continue
        k = min(1.0, 1600.0 / max(im.shape))
        if k < 1:
            im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        L = cv2.createLineSegmentDetector().detect(im)[0]
        if L is None:
            continue
        L = L.reshape(-1, 4)
        lo = np.hypot(L[:, 2] - L[:, 0], L[:, 3] - L[:, 1])
        L, lo = L[lo > 60], lo[lo > 60]
        if not len(L):
            continue
        d = np.array([c.k, c.k2, 0, 0])
        r = cv2.undistortPoints((L.reshape(-1, 1, 2) / k).astype(np.float64), c.K_cv(), d).reshape(-1, 2)
        r = np.c_[r, np.ones(len(r))] @ c.R
        m = np.cross(r[0::2], r[1::2])
        m /= np.linalg.norm(m, axis=1)[:, None]
        M.append(m)
        W.append(lo)
        F.append(np.full(len(m), f))
    if not M:
        return None
    M, W, F = np.concatenate(M), np.concatenate(W), np.concatenate(F)
    Z0 = Z
    for seuil in (6.0, 6.0, 3.0, 3.0, 1.5, 1.0, 0.7, 0.7, 0.7):
        ok = np.abs(M @ Z) < math.sin(math.radians(seuil))
        if ok.sum() < 30:
            return None
        w = W[ok] / np.bincount(F[ok], W[ok])[F[ok]]        # une voix par photo
        val, vec = np.linalg.eigh((M[ok] * w[:, None]).T @ M[ok])
        Z = vec[:, 0] if vec[:, 0] @ Z > 0 else -vec[:, 0]
    if len(set(F[ok])) < 5 or val[1] < 0.05 * val[2] or Z @ Z0 < math.cos(math.radians(ecart_max_deg)):
        return None
    return Z, int(ok.sum()), len(set(F[ok]))


def verticale_photos(rec, cams, s, cfg, ransac_plane, image_dir=None):
    """Verticale sans IMU ni photo maîtresse : haut moyen des photos, plan du sol, puis lignes
    verticales des photos quand il y en a assez."""
    g = cfg["geometrie"]
    ups = np.array([-(c.R.T @ np.array([0.0, 1.0, 0.0])) for c in cams.values()])
    up = ups.mean(0)
    if np.linalg.norm(up) < 0.3:
        # photos dans tous les sens (drone en visée verticale…) : médiane robuste
        up = np.median(ups, 0)
    Z = up / max(1e-9, np.linalg.norm(up))
    # photos en portrait (appareil tourné d'un quart de tour, image non pivotée : ETH3D) : le haut
    # de chaque photo est l'un de ses 4 bords ; on retient celui le plus proche de la verticale
    # courante, puis on recommence (le haut moyen seul penchait de 20-40° sur ETH3D kicker)
    bords = np.array([[c.R.T @ v for v in ((0, -1.0, 0), (0, 1.0, 0), (-1.0, 0, 0), (1.0, 0, 0))]
                      for c in cams.values()])          # (n, 4, 3)
    for _ in range(6):
        k = np.argmax(bords @ Z, axis=1)
        ups = bords[np.arange(len(bords)), k]
        Z1 = ups.mean(0)
        Z1 /= max(1e-9, np.linalg.norm(Z1))
        if Z1 @ Z > 0.99999:
            Z = Z1
            break
        Z = Z1
    haut = Z
    accord = float(np.degrees(np.arccos(np.clip(np.median(ups @ Z), -1, 1))))
    P = np.array([p.xyz for p in rec.points3D.values()]) * s
    methode = "haut moyen des photos"
    if len(P) >= 100:
        c25 = math.cos(math.radians(25))
        rng = np.random.default_rng(0)
        # le sol : plan quasi horizontal le plus peuplé parmi les points sous les photos
        Cz = np.median(np.array([c.C for c in cams.values()]) * s @ Z)
        bas = P[(P @ Z) < Cz]
        if len(bas) >= 100:
            n, c, inl = ransac_plane(bas, g["tolerance_plan_m"] * 2, g["iterations_ransac"],
                                     normal_ok=lambda n: abs(n @ Z) > c25, rng=rng)
            if inl.sum() >= max(50, 0.05 * len(bas)):
                Z = n if n @ Z > 0 else -n
                methode = "haut moyen des photos, puis plan du sol"
    # un dessus de table pris pour le sol penche la salle (ETH3D kicker 2,7°, terrains 10°) : on
    # repart du haut des photos, et du plan du sol seulement si les lignes n'y répondent pas
    lignes = (verticale_lignes(cams, image_dir, haut) or verticale_lignes(cams, image_dir, Z)) if image_dir else None
    if lignes:
        methode = (f"{lignes[1]} lignes verticales sur {lignes[2]} photos (correction de "
                   f"{np.degrees(np.arccos(min(1.0, float(lignes[0] @ Z)))):.1f}°)")
        Z = lignes[0]
    return Z, methode, accord


def _cles_photo(cap):
    """nom donné par l'utilisateur -> nom de la photo préparée."""
    k = {}
    for e in cap["images"]:
        f = e["file"]
        k[f.lower()] = f
        k[os.path.splitext(f)[0].lower()] = f
        src = e.get("source")
        if src and not e.get("video_t"):
            b = os.path.basename(src).lower()
            k.setdefault(b, f)
            k.setdefault(os.path.splitext(b)[0], f)
            k.setdefault(src.replace("\\", "/").lower(), f)
    return k


def _rayon(cam, u, v):
    """Rayon (origine, direction) monde COLMAP d'un pixel OpenCV (distorsion radiale inversée)."""
    xd, yd = (u - (cam.cx - 0.5)) / cam.f, (v - (cam.cy - 0.5)) / cam.f
    x, y = xd, yd
    for _ in range(20):
        r2 = x * x + y * y
        fac = 1 + cam.k * r2 + cam.k2 * r2 * r2
        x, y = xd / fac, yd / fac
    d = cam.R.T @ np.array([x, y, 1.0])
    return cam.C, d / np.linalg.norm(d)


def _point(vues, cams_par_nom, frame):
    """Point 3D (repère salle) d'un point pointé : triangulé si ≥ 2 vues, sinon posé sur le sol."""
    rays = []
    for v in vues:
        cam = cams_par_nom.get(v[0])
        if cam is None:
            continue
        o, d = _rayon(cam, float(v[1]), float(v[2]))
        o = frame.to_room(o[None])[0]
        d = frame.A @ d
        rays.append((o, d / np.linalg.norm(d)))
    if not rays:
        return None, "aucune photo alignée"
    if len(rays) >= 2:
        # point le plus proche de tous les rayons (moindres carrés)
        M, b = np.zeros((3, 3)), np.zeros(3)
        for o, d in rays:
            Pm = np.eye(3) - np.outer(d, d)
            M += Pm
            b += Pm @ o
        X = np.linalg.solve(M, b)
        ecart = max(float(np.linalg.norm((np.eye(3) - np.outer(d, d)) @ (X - o))) for o, d in rays)
        return X, f"triangulé ({len(rays)} photos, écart {ecart * 100:.1f} cm)"
    o, d = rays[0]
    if d[2] > -0.05:
        return None, "une seule photo et le point n'est pas sur le sol"
    k = -o[2] / d[2]
    return o + k * d, "posé sur le sol (1 photo)"


def mesurer_cotes(cotes, cap, cams, frame, dims, log=print):
    """Facteur d'échelle (réel / mesuré) de chaque cote. Renvoie (facteurs, détails)."""
    cles = _cles_photo(cap)
    par_nom = {c.name: c for c in cams.values()}
    facteurs, details = [], []
    for i, c in enumerate(cotes or []):
        nom = c.get("nom") or f"cote {i + 1}"
        vrai = float(c.get("metres") or 0)
        if vrai <= 0:
            details.append(dict(nom=nom, etat="ignorée : pas de distance « metres »"))
            continue
        if c.get("dimension"):
            k = {"largeur": "width", "profondeur": "depth", "longueur": "depth", "hauteur": "height"}.get(
                str(c["dimension"]).lower())
            if k is None or not dims.get(k):
                details.append(dict(nom=nom, etat=f"ignorée : dimension « {c['dimension']} » inconnue"))
                continue
            m = float(dims[k])
            how = f"dimension {c['dimension']} du lieu"
        else:
            pts = []
            for cle in ("a", "b"):
                vues = []
                for v in c.get(cle) or []:
                    f = cles.get(str(v[0]).replace("\\", "/").lower()) or cles.get(
                        os.path.splitext(os.path.basename(str(v[0])))[0].lower())
                    if f:
                        vues.append((f, v[1], v[2]))
                X, how_ = _point(vues, par_nom, frame) if vues else (None, "photo introuvable")
                pts.append((X, how_))
            if pts[0][0] is None or pts[1][0] is None:
                details.append(dict(nom=nom, etat="ignorée : " + "; ".join(h for X, h in pts if X is None)))
                continue
            m = float(np.linalg.norm(pts[0][0] - pts[1][0]))
            how = f"A {pts[0][1]}, B {pts[1][1]}"
        if m <= 1e-6:
            details.append(dict(nom=nom, etat="ignorée : distance mesurée nulle"))
            continue
        facteurs.append(vrai / m)
        details.append(dict(nom=nom, metres=vrai, mesure_avant_m=round(m, 4), facteur=round(vrai / m, 5),
                            etat="utilisée", methode=how))
        log(f"cote d'échelle « {nom} » : {vrai:.3f} m réels, {m:.3f} m avant correction ({how})")
    return facteurs, details


def estimer_par_hauteur(cams, frame, hauteur_m):
    """Amorce du calage du plan coté seulement (jamais une échelle de sortie). Facteur d'échelle si les photos ont été prises debout (hauteur médiane hauteur_m au-dessus
    du sol, z = 0 du repère salle). None si les photos ne sont pas au-dessus du sol."""
    z = np.array([frame.to_room(c.C[None])[0][2] for c in cams.values()])
    z = z[z > 0]
    if len(z) < 3:
        return None, None
    h = float(np.median(z))
    return hauteur_m / h, h
