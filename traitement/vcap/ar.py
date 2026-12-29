"""Poses de réalité augmentée (app iPhone, format de capture 2) : a priori pour COLMAP.

Chaque photo de l'app porte sa pose ARKit (ar_transform) et le numéro de son repère AR
(ar_frame). Les poses d'un même repère sont cohérentes entre elles, en mètres, à
quelques centimètres près ; deux repères (ascenseur, reprise sans recalage) n'ont
aucun lien direct entre eux.

Usages dans vcap :
  - appariement guidé : chaque photo n'est comparée qu'à ses voisines (position et visée),
    plus des paires de raccord entre repères ; indispensable au-delà de quelques
    centaines de photos (arène) ;
  - échelle de secours (sans mires) et contrôle de l'échelle des mires ;
  - points d'accroche et IPN : les visées de l'app, ramenées dans le repère de la salle.
"""
import math

import numpy as np

# repère caméra ARKit (x droite, y haut, -z avant) -> repère caméra COLMAP (x droite, y bas, z avant)
FLIP = np.diag([1.0, -1.0, -1.0])


def ar_poses(cap):
    """{fichier: (ar_frame, centre (3,), rotation caméra->monde (3, 3))} des photos qui ont une pose AR."""
    out = {}
    for e in cap.get("images", []):
        m = e.get("ar_transform")
        if not m:
            continue
        M = np.array(m, float)
        if M.shape != (4, 4) or not np.isfinite(M).all():
            continue
        out[e["file"]] = (int(e.get("ar_frame") or 0), M[:3, 3].copy(), M[:3, :3].copy())
    return out


def umeyama(src, dst, scale=True):
    """dst ≈ s R src + t (moindres carrés)."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    xs, xd = src - mu_s, dst - mu_d
    cov = xd.T @ xs / len(src)
    U, S, Vt = np.linalg.svd(cov)
    D = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        D[2, 2] = -1
    R = U @ D @ Vt
    var = (xs ** 2).sum() / len(src)
    s = float(np.trace(np.diag(S) @ D) / var) if scale else 1.0
    t = mu_d - s * R @ mu_s
    return s, R, t


class Sim3:
    """p_colmap = s R p_ar + t, pour un repère AR."""

    def __init__(self, s, R, t, n=0, rms_m=0.0, inliers=0):
        self.s, self.R, self.t = s, R, t
        self.n, self.rms_m, self.inliers = n, rms_m, inliers

    def to_colmap(self, P):
        return self.s * (np.asarray(P) @ self.R.T) + self.t

    def dir_to_colmap(self, d):
        return np.asarray(d) @ self.R.T

    @property
    def metres_per_unit(self):
        return 1.0 / self.s


def align_frames(cams, poses, min_images=5, thresh_m=0.15, iters=300, rng=None):
    """Sim3 AR -> COLMAP par repère AR, robuste (RANSAC puis moindres carrés sur les inliers).

    cams : {id: Cam} (centres COLMAP), poses : ar_poses(cap).
    """
    rng = rng or np.random.default_rng(0)
    by_frame = {}
    for cam in cams.values():
        p = poses.get(cam.name)
        if p is not None:
            by_frame.setdefault(p[0], []).append((p[1], cam.C))
    out = {}
    for f, pairs in sorted(by_frame.items()):
        if len(pairs) < min_images:
            continue
        A = np.array([a for a, _ in pairs])
        B = np.array([b for _, b in pairs])
        if np.linalg.svd(A - A.mean(0), compute_uv=False)[1] < 0.05:
            continue  # positions presque alignées : rotation indéterminée
        best = None
        for _ in range(iters):
            idx = rng.choice(len(A), 3, replace=False)
            s, R, t = umeyama(A[idx], B[idx])
            if not np.isfinite(s) or s <= 0:
                continue
            err = np.linalg.norm((B - (s * A @ R.T + t)) / s, axis=1)  # en mètres AR
            inl = err < thresh_m
            if best is None or inl.sum() > best.sum():
                best = inl
        if best is None or best.sum() < max(3, min_images // 2):
            continue
        for _ in range(3):
            s, R, t = umeyama(A[best], B[best])
            err = np.linalg.norm((B - (s * A @ R.T + t)) / s, axis=1)
            best = err < max(thresh_m, 3 * np.median(err[best]))
        rms = float(np.sqrt(np.mean(err[best] ** 2)))
        out[f] = Sim3(s, R, t, n=len(A), rms_m=rms, inliers=int(best.sum()))
    return out


def photos_douteuses(cams, poses, sims, mini_m=0.12):
    """Photos que l'alignement place loin de la position donnée par l'iPhone (murs unis, motifs
    répétés : quelques photos peuvent finir à plusieurs mètres). {nom: écart en mètres}."""
    out = {}
    for cam in cams.values():
        p = poses.get(cam.name)
        m = sims.get(p[0]) if p is not None else None
        if m is None:
            continue
        e = float(np.linalg.norm(cam.C - m.to_colmap(p[1])) * m.metres_per_unit)
        if e > max(mini_m, 4 * m.rms_m):
            out[cam.name] = round(e, 3)
    return out


def ar_scale(sims):
    """Mètres par unité COLMAP, moyenne pondérée des repères AR (None sans repère)."""
    if not sims:
        return None
    w = np.array([m.inliers for m in sims.values()], float)
    v = np.array([m.metres_per_unit for m in sims.values()])
    return float((w * v).sum() / w.sum())


# ---------------------------------------------------------------------------
# Appariement guidé par les poses AR
# ---------------------------------------------------------------------------

def ar_pairs(cap, poses, neighbours=20, max_angle_deg=100.0, seq_overlap=5, junction=15,
             video_overlap=15, video_raccord_pas=6):
    """Liste de paires (nom1, nom2) à apparier.

    - même repère AR : pour chaque photo, les `neighbours` photos qui regardent la même zone
      (points visés proches, à plusieurs distances possibles, ou à la distance mesurée par l'AR
      au moment de la photo : aim_m), et les `neighbours` // 2 photos prises le plus près,
      dont la visée diffère de moins de max_angle_deg ;
    - ordre de prise de vue : chaque photo avec les seq_overlap suivantes ;
    - raccords : toutes les paires entre photos de mires (passe Échelle), et entre les
      `junction` premières et dernières photos de chaque repère AR et tous les autres repères ;
    - photos sans pose AR : appariées à toutes les autres ;
    - images d'une vidéo (drone, GoPro, vcap ≥ 0.16.0) : chacune avec les `video_overlap`
      suivantes de la même vidéo, et une sur `video_raccord_pas` avec toutes les photos de
      l'iPhone et des autres vidéos (le reste du raccord passe par l'arbre de vocabulaire).
    """
    names = [e["file"] for e in cap["images"]]
    idx = {n: i for i, n in enumerate(names)}
    aim = {e["file"]: e.get("aim_m") for e in cap["images"]}
    pairs = set()

    def add(a, b):
        if a != b:
            pairs.add((a, b) if idx[a] < idx[b] else (b, a))

    # 1. voisins par repère
    frames = {}
    for n in names:
        if n in poses:
            frames.setdefault(poses[n][0], []).append(n)
    cosmax = math.cos(math.radians(max_angle_deg))
    default_depths = np.array([1.0, 2.0, 4.0, 8.0])
    for f, lst in frames.items():
        C = np.array([poses[n][1] for n in lst])
        fwd = np.array([-poses[n][2][:, 2] for n in lst])  # -z ARKit = visée
        fwd /= np.linalg.norm(fwd, axis=1, keepdims=True)
        # points visés possibles : (N, k, 3)
        L = []
        for i, n in enumerate(lst):
            d = np.array([0.7, 1.0, 1.4]) * float(aim[n]) if aim.get(n) else default_depths
            L.append(C[i] + d[:, None] * fwd[i])
        for i, n in enumerate(lst):
            ok = (fwd @ fwd[i]) > cosmax
            ok[i] = False
            cand = np.where(ok)[0]
            if not len(cand):
                continue
            # distance entre zones visées, relative à la distance de visée
            score = np.array([np.min(np.linalg.norm(L[i][:, None, :] - L[j][None, :, :], axis=2)
                                     / np.minimum(np.linalg.norm(L[i] - C[i], axis=1)[:, None],
                                                  np.linalg.norm(L[j] - C[j], axis=1)[None, :]))
                              for j in cand])
            for j in cand[np.argsort(score)][:neighbours]:
                add(n, lst[j])
            dist = np.linalg.norm(C[cand] - C[i], axis=1)
            for j in cand[np.argsort(dist)][:max(1, neighbours // 2)]:
                add(n, lst[j])
    # 2. ordre de prise de vue
    for i, n in enumerate(names):
        for m in names[i + 1:i + 1 + seq_overlap]:
            add(n, m)
    # 3. raccords
    scale = [e["file"] for e in cap["images"] if e.get("pass") == "echelle"]
    for i, a in enumerate(scale):
        for b in scale[i + 1:]:
            add(a, b)
    if len(frames) > 1:
        ends = {f: set(lst[:junction] + lst[-junction:]) for f, lst in frames.items()}
        for f, js in ends.items():
            others = [n for g, lst in frames.items() if g != f for n in lst]
            for a in js:
                for b in others:
                    add(a, b)
    groupe = {e["file"]: e.get("groupe_camera") for e in cap["images"]}
    videos = {}
    for n in names:
        if n not in poses and groupe.get(n):
            videos.setdefault(groupe[n], []).append(n)
    for g, lst in videos.items():
        lst.sort(key=lambda n: idx[n])
        for i, a in enumerate(lst):
            for b in lst[i + 1:i + 1 + video_overlap]:
                add(a, b)
        for a in lst[::max(1, video_raccord_pas)]:
            for b in names:
                if groupe.get(b) != g:
                    add(a, b)
    no_pose = [n for n in names if n not in poses and not groupe.get(n)]
    for a in no_pose:
        for b in names:
            add(a, b)
    return sorted(pairs, key=lambda p: (idx[p[0]], idx[p[1]]))


# ---------------------------------------------------------------------------
# Points d'accroche et IPN
# ---------------------------------------------------------------------------

def triangulate_rays(O, D):
    """Point le plus proche de rayons (O, D unitaires) ; écart moyen ; plus grand angle (°)."""
    O, D = np.asarray(O, float), np.asarray(D, float)
    D = D / np.linalg.norm(D, axis=1, keepdims=True)
    A = np.zeros((3, 3))
    b = np.zeros(3)
    for o, d in zip(O, D):
        M = np.eye(3) - np.outer(d, d)
        A += M
        b += M @ o
    p = np.linalg.lstsq(A, b, rcond=None)[0]
    w = p - O
    miss = np.linalg.norm(w - (w * D).sum(1)[:, None] * D, axis=1)
    ang = 0.0
    for i in range(len(D)):
        for j in range(i + 1, len(D)):
            ang = max(ang, math.degrees(math.acos(max(-1.0, min(1.0, float(D[i] @ D[j]))))))
    ahead = bool(((w * D).sum(1) > 0).all())
    return p, float(miss.mean()), ang, ahead


def rig_points(cap, sims, frame, angle_min_deg=3.0):
    """Points d'accroche de l'app -> repère de la salle (m).

    Toutes les visées d'une extrémité, de tous les repères AR alignés, sont ramenées dans
    le repère de la salle puis triangulées ensemble. À défaut (une seule visée), on
    garde le point touché par l'AR.
    """
    out, warnings = [], []
    for p in cap.get("points", []):
        ends = []
        for k, e in enumerate(p.get("ends", [])):
            O, D, hits = [], [], []
            for s in e.get("sightings", []):
                sim = sims.get(int(s.get("ar_frame", 0)))
                if sim is None:
                    continue
                o = frame.to_room(sim.to_colmap(np.array(s["origin"], float))[None])[0]
                d = frame.A @ sim.dir_to_colmap(np.array(s["dir"], float))
                O.append(o)
                D.append(d / np.linalg.norm(d))
                if s.get("hit"):
                    hits.append(frame.to_room(sim.to_colmap(np.array(s["hit"], float))[None])[0])
            res = dict(sightings=len(O))
            if len(O) >= 2:
                q, miss, ang, ahead = triangulate_rays(O, D)
                if ahead and ang >= angle_min_deg:
                    res.update(position=q.round(4).tolist(), miss_m=round(miss, 4), angle_deg=round(ang, 2),
                               method="visées")
            if "position" not in res and hits:
                res.update(position=np.mean(hits, 0).round(4).tolist(), method="surface touchée")
            if "position" not in res:
                warnings.append(f"{p.get('name', '?')} : extrémité {k + 1} non située "
                                f"({len(O)} visée(s) exploitable(s))")
            ends.append(res)
        r = dict(name=p.get("name"), kind=p.get("kind", "point"), zone=p.get("zone"),
                 note=p.get("note", ""), ends=ends)
        if p.get("valeur_m") is not None:      # cote prise au télémètre (app ≥ 0.7.0)
            r["valeur_m"] = float(p["valeur_m"])
        out.append(r)
    return out, warnings


def plans_ar(cap, sims, frame, aire_min_m2=1.0):
    """Plans détectés par ARKit (capture.json plans_ar, app ≥ 0.16.0) en repère salle :
    [(normale (3,), contour (k, 3), classe, alignement)]. Seuls les repères AR recalés comptent."""
    out = []
    for pl in cap.get("plans_ar", []) if cap else []:
        sim = sims.get(int(pl.get("ar_frame", 0)))
        M = np.array(pl.get("transform") or [], float)
        c = np.array(pl.get("contour") or [], float)
        if sim is None or M.shape != (4, 4) or c.ndim != 2 or len(c) < 3 or not np.isfinite(M).all():
            continue
        x, z = c[:, 0], c[:, 1]
        aire = 0.5 * abs(float(np.dot(x, np.roll(z, -1)) - np.dot(z, np.roll(x, -1))))
        if aire < aire_min_m2:
            continue
        loc = np.column_stack([x, np.zeros(len(c)), z, np.ones(len(c))])
        Pw = (loc @ M.T)[:, :3]                           # repère AR
        Pr = frame.to_room(sim.to_colmap(Pw))
        n = frame.A @ sim.dir_to_colmap(M[:3, 1])         # y local du plan = normale
        n = n / max(np.linalg.norm(n), 1e-12)
        out.append((n, Pr, pl.get("classe"), pl.get("alignement")))
    return out
