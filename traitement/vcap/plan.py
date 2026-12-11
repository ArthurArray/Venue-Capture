"""Plan coté vu de dessus (facultatif) : recalage de l'échelle et repère dans Blender.

On décrit le plan dans vcap.toml, section [plan] :

    [plan]
    fichier = "plan.pdf"            # PDF (1re page), PNG ou JPG ; un DWG s'exporte d'abord en PDF
    # échelle du plan : soit deux points et leur distance réelle…
    reference = [[412, 980], [2310, 980], 24.0]   # pixels (x, y) et mètres
    # …soit l'échelle d'impression : 1/100 sur un PDF lu à 200 dpi
    # echelle_1_sur = 100
    # coins de la salle sur le plan, en pixels ; gauche et droite face au mur LED
    fond_gauche = [420, 300]
    fond_droit = [2300, 300]
    entree_gauche = [420, 1900]
    entree_droit = [2300, 1900]

Les pixels se lisent dans l'image rendue par vcap (plan_rendu.png dans le dossier de
travail), ou dans n'importe quel logiciel d'image pour un PNG/JPG.
Avec au moins deux coins, le plan donne la largeur et/ou la profondeur réelles : l'échelle
de la capture est recalée dessus (recaler_echelle), et le plan est posé au sol dans Blender.
"""
import math
import os

import numpy as np

CORNERS = ("entree_gauche", "entree_droit", "fond_gauche", "fond_droit")


def render(path, dpi, out_png):
    """Image du plan (PNG/JPG tel quel, PDF rendu à dpi) ; renvoie le chemin de l'image."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        import pypdfium2 as pdfium
        page = pdfium.PdfDocument(path)[0]
        page.render(scale=dpi / 72).to_pil().convert("RGB").save(out_png)
        return out_png
    if ext in (".dwg", ".dxf"):
        raise SystemExit("Plan DWG/DXF : exportez-le d'abord en PDF (ou PNG) depuis le logiciel de CAO")
    return path


def metres_per_px(pc):
    ref = pc.get("reference")
    if ref and len(ref) == 3:
        (x1, y1), (x2, y2), d = ref
        return float(d) / math.hypot(x2 - x1, y2 - y1)
    if pc.get("echelle_1_sur"):
        return pc["echelle_1_sur"] * 0.0254 / pc["dpi"]
    return None


def room_corners(W, D):
    w2 = W / 2
    return {"entree_gauche": (-w2, 0.0), "entree_droit": (w2, 0.0),
            "fond_gauche": (-w2, D), "fond_droit": (w2, D)}


def scale_factor(pc, mpp, W, D):
    """Facteur à appliquer aux dimensions de la capture pour retrouver celles du plan."""
    pts = {k: np.array(pc[k], float) * mpp for k in CORNERS if pc.get(k)}
    ratios, details = [], {}
    for a, b, calc, name in (("entree_gauche", "entree_droit", W, "largeur entrée"),
                             ("fond_gauche", "fond_droit", W, "largeur fond"),
                             ("entree_gauche", "fond_gauche", D, "profondeur gauche"),
                             ("entree_droit", "fond_droit", D, "profondeur droite")):
        if a in pts and b in pts:
            plan_d = float(np.linalg.norm(pts[a] - pts[b]))
            ratios.append(plan_d / calc)
            details[name] = dict(plan_m=round(plan_d, 3), capture_m=round(calc, 3),
                                 ecart_pct=round((calc - plan_d) / plan_d * 100, 2))
    return (float(np.median(ratios)) if ratios else None), details


def place(pc, mpp, W, D, img_size):
    """Pose le plan dans le repère de la salle (similitude 2D sur les coins).

    Renvoie (origin, u, v, résidus par coin en m) ; origin = coin bas-gauche de l'image.
    """
    rc = room_corners(W, D)
    keys = [k for k in CORNERS if pc.get(k)]
    if len(keys) < 2:
        return None
    # pixels -> mètres, axe y vers le haut
    P = np.array([[pc[k][0] * mpp, -pc[k][1] * mpp] for k in keys])
    Q = np.array([rc[k] for k in keys])
    mp, mq = P.mean(0), Q.mean(0)
    H = (Q - mq).T @ (P - mp)
    U, _, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(U @ Vt))
    R = U @ np.diag([1, d]) @ Vt  # rotation seule : l'échelle vient du plan
    t = mq - R @ mp
    res = {k: round(float(np.linalg.norm(R @ p + t - q)), 3) for k, p, q in zip(keys, P, Q)}
    w, h = img_size

    def to_room(px, py):
        return R @ np.array([px * mpp, -py * mpp]) + t

    o = to_room(0, h)
    u = to_room(w, h) - o
    v = to_room(0, 0) - o
    return [float(o[0]), float(o[1]), 0.002], [float(u[0]), float(u[1]), 0.0], [float(v[0]), float(v[1]), 0.0], res


# ---------------------------------------------------------------------------
# vcap ≥ 0.9.0 : plan lu en traits (DXF, PDF, image) et calé automatiquement sur le scan
# ---------------------------------------------------------------------------
#
# Le plan devient un ensemble de segments en mètres (repère du plan, Y vers le haut), calés
# sur le scan par une similitude 2D (rotation, échelle, translation) : recherche globale par
# corrélation (FFT) de l'image du plan avec la vue de dessus des surfaces verticales du scan,
# puis affinage point-droite (Gauss-Newton robuste). Si le plan fait foi (recaler_echelle),
# l'échelle de la capture est corrigée sur lui avant tout export (Blender, Depence).

import fnmatch

UNITES_DXF = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 14: 0.1}
UNITES_NOM = {"mm": 0.001, "cm": 0.01, "dm": 0.1, "m": 1.0, "in": 0.0254, "ft": 0.3048}
TYPES_IGNORES = {"TEXT", "MTEXT", "DIMENSION", "HATCH", "SOLID", "LEADER", "MULTILEADER", "MLEADER",
                 "ATTRIB", "ATTDEF", "POINT", "IMAGE", "WIPEOUT", "VIEWPORT", "TOLERANCE", "3DFACE"}


def _calque_ok(nom, pc):
    nom = (nom or "0").upper()
    inc = [c.upper() for c in pc.get("calques", [])]
    exc = [c.upper() for c in pc.get("calques_exclus", [])]
    if inc and not any(fnmatch.fnmatch(nom, c) for c in inc):
        return False
    return not any(fnmatch.fnmatch(nom, c) for c in exc)


def lire_dxf(path, pc):
    """Segments (n, 2, 2) en mètres et calque de chaque segment. Garde aussi, dans
    lire_dxf.symboles, les blocs insérés (nom, centre de chaque insertion en unités du dessin,
    taille) : les sièges d'un plan de salle sont presque toujours un bloc répété (vcap ≥ 0.12.0)."""
    import ezdxf
    from ezdxf import path as epath
    from ezdxf import recover
    doc, _aud = recover.readfile(path)
    msp = doc.modelspace()
    unite = str(pc.get("dxf_unite", "auto")).lower()
    if unite in UNITES_NOM:
        k = UNITES_NOM[unite]
    else:
        k = UNITES_DXF.get(int(doc.header.get("$INSUNITS", 0) or 0))
    segs, calques = [], []
    fleche = pc.get("arc_fleche_m", 0.01)
    symboles, boites = {}, {}

    def noter_bloc(e):
        nom = e.dxf.name
        if nom not in boites:
            try:
                from ezdxf import bbox
                bb = bbox.extents(doc.blocks[nom])
                boites[nom] = None if not bb.has_data else (
                    np.array([(bb.extmin.x + bb.extmax.x) / 2, (bb.extmin.y + bb.extmax.y) / 2, 0.0]),
                    float(max(bb.extmax.x - bb.extmin.x, bb.extmax.y - bb.extmin.y)))
            except Exception:
                boites[nom] = None
        if boites[nom] is None:
            return
        c, taille = boites[nom]
        try:
            m = e.matrix44()
            w = m.transform(c)
            ech = max(abs(float(e.dxf.get("xscale", 1.0))), abs(float(e.dxf.get("yscale", 1.0))))
        except Exception:
            return
        symboles.setdefault(nom, []).append((float(w.x), float(w.y), taille * ech, e.dxf.layer))

    def ajouter(e, calque, prof):
        t = e.dxftype()
        if t in TYPES_IGNORES:
            return
        if t == "INSERT":
            noter_bloc(e)
            if pc.get("dxf_blocs", True) and prof < 4:
                c_ins = e.dxf.layer
                try:
                    for v in e.virtual_entities():
                        lay = v.dxf.layer
                        ajouter(v, c_ins if lay == "0" else lay, prof + 1)
                except Exception:  # bloc mal formé : ignoré
                    pass
            return
        if not _calque_ok(calque, pc):
            return
        try:
            p = epath.make_path(e)
        except Exception:
            return
        try:
            pts = np.array([(q.x, q.y) for q in p.flattening(distance=fleche / (k or 0.001))], float)
        except Exception:
            return
        for a, b in zip(pts[:-1], pts[1:]):
            if np.any(a != b):
                segs.append((a, b))
                calques.append(calque)

    for e in msp:
        ajouter(e, e.dxf.layer if e.dxf.hasattr("layer") else "0", 0)
    if not segs:
        raise SystemExit(f"Plan DXF : aucun trait lu dans {os.path.basename(path)} (calques filtrés ?)")
    S = np.array(segs, float)
    if k is None:  # sans unité : un plan de salle de plus de 500 unités est en mm
        ext = float(np.ptp(S.reshape(-1, 2), axis=0).max())
        k = 0.001 if ext > 500 else (0.01 if ext > 150 else 1.0)
    lire_dxf.symboles = [dict(nom=n, points=(np.array([q[:2] for q in v]) * k), taille_m=float(np.median([q[2] for q in v])) * k,
                              calques=sorted({q[3] for q in v})) for n, v in symboles.items()]
    return S * k, calques, k


def symboles_sieges(symboles, pc):
    """Blocs du plan qui sont des sièges : répétés au moins sieges_plan_repetitions_min fois,
    de la taille d'un siège (sieges_plan_taille_m), ou nommés comme tels (siège, fauteuil…)."""
    import re
    lo, hi = pc.get("sieges_plan_taille_m", [0.3, 1.0])
    motif = re.compile(pc.get("sieges_plan_noms", r"si[eè]ge|fauteuil|seat|chair|place"), re.I)
    out = []
    for s_ in symboles:
        n = len(s_["points"])
        nomme = bool(motif.search(s_["nom"])) or any(motif.search(c) for c in s_["calques"])
        if n >= pc.get("sieges_plan_repetitions_min", 20) and (lo <= s_["taille_m"] <= hi or nomme):
            out.append(s_)
    return out


def lignes_image(img_path, mpp, pc):
    """Segments d'un plan en image (PDF rendu, scan, photo à plat) : détecteur LSD d'OpenCV.
    Repère du plan : x = px · mpp, y = -py · mpp (Y vers le haut)."""
    import cv2
    g = cv2.imread(img_path, cv2.IMREAD_GRAYSCALE)
    if g is None:
        raise SystemExit(f"Plan illisible : {img_path}")
    lsd = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
    L = lsd.detect(g)[0]
    if L is None:
        raise SystemExit("Plan : aucun trait trouvé dans l'image")
    L = L.reshape(-1, 2, 2).astype(float)
    S = np.stack([L[..., 0] * mpp, -L[..., 1] * mpp], -1)
    return S


def lire(pc, base_dir, work):
    """Lit le plan de [plan] : renvoie dict(segments en m, calques, image, passage plan -> pixels)."""
    src = pc["fichier"] if os.path.isabs(pc["fichier"]) else os.path.join(base_dir or "", pc["fichier"])
    if not os.path.isfile(src):
        raise SystemExit(f"Plan introuvable : {src}")
    ext = os.path.splitext(src)[1].lower()
    os.makedirs(work, exist_ok=True)
    if ext == ".dwg":
        raise SystemExit("Plan DWG : enregistrez-le en DXF (AutoCAD, BricsCAD, DraftSight : « Enregistrer "
                         "sous… DXF » ; ou ODA File Converter, gratuit) puis indiquez le .dxf")
    if ext == ".dxf":
        S, calques, k = lire_dxf(src, pc)
        source = dict(type="dxf", unite_m=k)
        sg = symboles_sieges(getattr(lire_dxf, "symboles", []), pc)
        if sg:
            source["sieges"] = np.concatenate([x["points"] for x in sg])
            source["sieges_blocs"] = [dict(nom=x["nom"], nombre=len(x["points"]), taille_m=round(x["taille_m"], 3))
                                      for x in sg]
        # image de contrôle (add-on, rapport) : traits noirs sur blanc
        mpp_img = pc.get("dxf_px_m", 0.02)
        lo, hi = S.reshape(-1, 2).min(0) - 1.0, S.reshape(-1, 2).max(0) + 1.0
        w, h = (np.ceil((hi - lo) / mpp_img)).astype(int)
        r = max(1.0, max(w, h) / 12000)  # image raisonnable même pour un très grand plan
        mpp_img *= r
        w, h = int(np.ceil((hi[0] - lo[0]) / mpp_img)), int(np.ceil((hi[1] - lo[1]) / mpp_img))
        import cv2
        im = np.full((h, w), 255, np.uint8)
        for a, b in S:
            pa = (int(round((a[0] - lo[0]) / mpp_img)), int(round((hi[1] - a[1]) / mpp_img)))
            pb = (int(round((b[0] - lo[0]) / mpp_img)), int(round((hi[1] - b[1]) / mpp_img)))
            cv2.line(im, pa, pb, 0, 1, cv2.LINE_AA)
        img = os.path.join(work, "plan_rendu.png")
        cv2.imwrite(img, im)
        pix = dict(mpp=mpp_img, ox=float(lo[0]), oy=float(hi[1]), w=w, h=h)
    else:
        img = render(src, pc["dpi"], os.path.join(work, "plan_rendu.png"))
        mpp = metres_per_px(pc)
        if mpp is None:
            raise SystemExit("Plan en image ou PDF : donnez son échelle ([plan] reference = [[x1, y1], [x2, y2], "
                             "distance_m] ou echelle_1_sur = 100), ou utilisez le bouton « Plan coté » de "
                             "l'application bureau pour la pointer")
        S = lignes_image(img, mpp, pc)
        calques = ["image"] * len(S)
        from PIL import Image
        with Image.open(img) as im_:
            w, h = im_.size
        pix = dict(mpp=mpp, ox=0.0, oy=0.0, w=w, h=h)
        source = dict(type="pdf" if ext == ".pdf" else "image", metres_par_pixel=mpp)
    L = np.linalg.norm(S[:, 1] - S[:, 0], axis=1)
    keep = L >= pc.get("segment_min_m", 0.2)
    S = S[keep]
    calques = [c for c, k_ in zip(calques, keep) if k_]
    if len(S) < 4:
        raise SystemExit("Plan : trop peu de traits utilisables (segment_min_m ?)")
    return dict(segments=S, calques=calques, image=img, pixels=pix, fichier=os.path.basename(src), **source)


# --- similitude 2D --------------------------------------------------------

def sim(p):
    """p = (theta, echelle, tx, ty) -> (M 2x2, t)."""
    c, s_ = math.cos(p[0]), math.sin(p[0])
    return p[1] * np.array([[c, -s_], [s_, c]]), np.array(p[2:4], float)


def appliquer(p, X):
    M, t = sim(p)
    return X @ M.T + t


def echantillonner_segments(S, pas):
    out = []
    for a, b in S:
        n = max(1, int(np.linalg.norm(b - a) / pas))
        tt = (np.arange(n) + 0.5) / n
        out.append(a + tt[:, None] * (b - a))
    return np.concatenate(out) if out else np.zeros((0, 2))


def direction_dominante(S):
    """Angle (rad, modulo 90°) dominant des traits, pondéré par leur longueur."""
    d = S[:, 1] - S[:, 0]
    L = np.linalg.norm(d, axis=1)
    a = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90
    h, _ = np.histogram(a, bins=180, range=(0, 90), weights=L)
    h = h + np.roll(h, 1) + np.roll(h, -1)
    a0 = (np.argmax(h) + 0.5) * 0.5
    dd = (a - a0 + 45) % 90 - 45
    m = np.abs(dd) < 1.5
    return math.radians(a0 + (np.average(dd[m], weights=L[m]) if m.any() else 0.0))


def _image_scan(Q, cel, lo, shape):
    import cv2
    img = np.zeros(shape, np.float32)
    i = np.clip(((Q[:, 1] - lo[1]) / cel).astype(int), 0, shape[0] - 1)
    j = np.clip(((Q[:, 0] - lo[0]) / cel).astype(int), 0, shape[1] - 1)
    np.add.at(img, (i, j), 1.0)
    cap = max(1.0, float(np.percentile(img[img > 0], 90))) if (img > 0).any() else 1.0
    img = np.minimum(img, cap) / cap
    return cv2.GaussianBlur(img, (0, 0), 1.0)


def recherche_globale(S, Q, pc, log=print):
    """Rotation (4 quarts de tour autour de la direction dominante), échelle et translation qui
    superposent le mieux les traits du plan aux surfaces verticales du scan (corrélation FFT)."""
    cel = pc.get("calage_cellule_m", 0.1)
    X = echantillonner_segments(S, cel / 2)
    lo_s, hi_s = Q.min(0) - 2, Q.max(0) + 2
    phi = direction_dominante(S)
    ext_p = float(np.ptp(X, axis=0).max())
    ext_s = float((hi_s - lo_s).max())
    n = 1
    while n < (ext_p * 1.1 + ext_s) / cel + 8:
        n *= 2
    if n > 4096:
        cel *= n / 4096
        n = 4096
        X = echantillonner_segments(S, cel / 2)
    shape = (n, n)
    Sc = _image_scan(Q, cel, lo_s, shape)
    FS = np.fft.rfft2(Sc)
    emax = pc.get("ecart_max_pct", 5.0) / 100
    cache = {}

    def score(th, e):
        key = (round(th, 7), round(e, 6))
        if key in cache:
            return cache[key]
        Y = appliquer((th, e, 0.0, 0.0), X)
        lo_p = Y.min(0)
        Pm = np.zeros(shape, np.float32)
        i = ((Y[:, 1] - lo_p[1]) / cel).astype(int)
        j = ((Y[:, 0] - lo_p[0]) / cel).astype(int)
        ok = (i < n) & (j < n)
        np.add.at(Pm, (i[ok], j[ok]), 1.0)
        C = np.fft.irfft2(FS * np.conj(np.fft.rfft2(Pm)), s=shape)
        q = int(np.argmax(C))
        di, dj = divmod(q, n)
        di = di - n if di > n // 2 else di
        dj = dj - n if dj > n // 2 else dj
        t = lo_s + np.array([dj, di]) * cel - lo_p
        cache[key] = (float(C.flat[q]), (th, e, float(t[0]), float(t[1])))
        return cache[key]

    # Pour chaque quart de tour (une salle presque symétrique répond à plusieurs) : rotation fine
    # à échelle 1, échelle par pas de 1 % puis 0,25 %, rotation fine. Les meilleurs de chaque quart
    # de tour, et les autres pics d'échelle du meilleur (face extérieure d'un mur épais…), sont
    # départagés après affinage (caler).
    pas_e = pc.get("calage_pas_echelle_pct", 0.25) / 100
    par_k = []
    for k in range(4):
        b = max((score(-phi + k * math.pi / 2 + math.radians(da), 1.0) for da in (-1, -0.5, 0, 0.5, 1)),
                key=lambda r: r[0])
        th = b[1][0]
        for e in np.arange(1 - emax, 1 + emax + 1e-9, 0.01):
            r_ = score(th, float(e))
            b = r_ if r_[0] > b[0] else b
        e0 = b[1][1]
        for e in np.arange(e0 - 0.01, e0 + 0.01 + 1e-9, pas_e):
            r_ = score(th, float(e))
            b = r_ if r_[0] > b[0] else b
        e1 = b[1][1]
        for da in np.arange(-0.5, 0.51, 0.1):
            r_ = score(th + math.radians(da), e1)
            b = r_ if r_[0] > b[0] else b
        par_k.append((b, th))
    par_k.sort(key=lambda r: -r[0][0])
    best, th_e = par_k[0]
    log(f"plan : calage grossier rotation {math.degrees(best[1][0]) % 360:.1f}°, échelle {best[1][1]:.3f}")
    cands = [best[1]] + [b[1] for b, _ in par_k[1:] if b[0] >= 0.5 * best[0]]
    par_e = sorted((r_ for (t_, e_), r_ in cache.items() if abs(t_ - round(th_e, 7)) < 1e-9),
                   key=lambda r: -r[0])
    n_e = 0
    for sc, p_ in par_e:
        if n_e >= pc.get("calage_candidats", 3) - 1:
            break
        if sc >= 0.5 * best[0] and all(abs(p_[1] - c[1]) > 0.008 or abs(p_[0] - c[0]) > 0.1 for c in cands):
            cands.append(p_)
            n_e += 1
    for b, th_k in par_k:   # échelle 1 pour chaque quart de tour retenu (capture déjà à l'échelle)
        if b[0] >= 0.5 * best[0] and all(abs(c[1] - 1.0) > 0.004 or abs(c[0] - th_k) > 0.1 for c in cands):
            cands.append(score(th_k, 1.0)[1])
    return [np.array(c, float) for c in cands]


def _dist_segments(Qc, A, B):
    """Distance de chaque point de Qc au plus proche segment [A, B] ; renvoie (dist, indice, t)."""
    AB = B - A
    L2 = np.maximum((AB ** 2).sum(1), 1e-12)
    best = np.full(len(Qc), np.inf)
    idx = np.zeros(len(Qc), int)
    for c0 in range(0, len(A), 512):
        a, ab, l2 = A[c0:c0 + 512], AB[c0:c0 + 512], L2[c0:c0 + 512]
        rel = Qc[:, None, :] - a[None]
        tt = np.clip((rel * ab[None]).sum(-1) / l2[None], 0, 1)
        d = np.linalg.norm(rel - tt[..., None] * ab[None], axis=-1)
        j = np.argmin(d, 1)
        dj = d[np.arange(len(Qc)), j]
        m = dj < best
        best[m] = dj[m]
        idx[m] = j[m] + c0
    return best, idx


def affiner(S, Q, p0, pc, echelle_libre=True, log=print):
    """Affinage point-droite : chaque point du scan tiré vers le trait du plan le plus proche
    (rayon décroissant), similitude par moindres carrés pondérés (Huber)."""
    p = np.array(p0, float)
    L = np.linalg.norm(S[:, 1] - S[:, 0], axis=1)
    S = S[L >= pc.get("calage_segment_min_m", 0.5)]
    rng = np.random.default_rng(0)
    if len(Q) > pc.get("calage_points_max", 40000):
        Q = Q[rng.choice(len(Q), pc.get("calage_points_max", 40000), replace=False)]
    stats = {}
    for r in pc.get("calage_rayons_m", [0.6, 0.3, 0.15, 0.08, 0.05]):
        for _ in range(4):
            Sm = appliquer(p, S.reshape(-1, 2)).reshape(-1, 2, 2)
            A, B = Sm[:, 0], Sm[:, 1]
            # présélection : points assez près de l'emprise du plan
            d, j = _dist_segments(Q, A, B)
            m = d < r
            if m.sum() < 30:
                break
            q, jj = Q[m], j[m]
            # droite (dans le repère du plan) de chaque segment retenu
            a0, b0 = S[jj, 0], S[jj, 1]
            u = (b0 - a0) / np.linalg.norm(b0 - a0, axis=1)[:, None]
            nrm = np.c_[-u[:, 1], u[:, 0]]

            def resid(pp):
                M, t = sim(pp)
                Mi = np.linalg.inv(M)
                x = (q - t) @ Mi.T              # point du scan ramené dans le repère du plan
                return ((x - a0) * nrm).sum(1) * pp[1]   # en mètres de la salle

            r0 = resid(p)
            sig = max(0.01, 1.4826 * float(np.median(np.abs(r0))))
            w = np.minimum(1.0, 2.0 * sig / np.maximum(np.abs(r0), 1e-9))
            J = np.zeros((len(q), 4))
            for k, h in enumerate((1e-5, 1e-5, 1e-4, 1e-4)):
                dp = np.zeros(4)
                dp[k] = h
                J[:, k] = (resid(p + dp) - r0) / h
            if not echelle_libre:
                J[:, 1] = 0
            JW = J * w[:, None]
            Hm = JW.T @ J + 1e-9 * np.eye(4)
            if not echelle_libre:
                Hm[1, 1] = 1.0
            step = -np.linalg.solve(Hm, JW.T @ r0)
            p = p + step
            if np.abs(step[2:]).max() < 1e-4 and abs(step[0]) < 1e-6:
                break
        stats = dict(rayon_m=r, points=int(m.sum()), residu_median_cm=round(100 * float(np.median(np.abs(r0))), 2))
    # accord : part des points de structure du scan à moins de 5 cm d'un trait du plan
    Sm = appliquer(p, S.reshape(-1, 2)).reshape(-1, 2, 2)
    d, _ = _dist_segments(Q, Sm[:, 0], Sm[:, 1])
    stats["scan_sur_plan_pct"] = round(100 * float(np.mean(d < 0.05)), 1)
    stats["scan_sur_plan_10cm_pct"] = round(100 * float(np.mean(d < 0.10)), 1)
    log(f"plan : calage affiné, résidu médian {stats.get('residu_median_cm', '?')} cm, "
        f"{stats['scan_sur_plan_10cm_pct']:.0f} % des surfaces verticales du scan à moins de 10 cm d'un trait")
    return p, stats


def init_coins(pc, W, D):
    """Similitude initiale par les coins pointés (réglage d'avant 0.9.0), si présents."""
    mpp = metres_per_px(pc)
    keys = [k for k in CORNERS if pc.get(k)]
    if mpp is None or len(keys) < 2:
        return None
    rc = room_corners(W, D)
    P = np.array([[pc[k][0] * mpp, -pc[k][1] * mpp] for k in keys])
    Qc = np.array([rc[k] for k in keys])
    mp, mq = P.mean(0), Qc.mean(0)
    Hh = (Qc - mq).T @ (P - mp)
    U, sv, Vt = np.linalg.svd(Hh)
    R = U @ np.diag([1, np.sign(np.linalg.det(U @ Vt))]) @ Vt
    e = float(np.linalg.norm(Qc - mq) / max(np.linalg.norm(P - mp), 1e-9))
    th = math.atan2(R[1, 0], R[0, 0])
    t = mq - e * R @ mp
    return np.array([th, e, t[0], t[1]])


def structure_scan(P, N=None, z_sol=0.0, pc=None):
    """Points 2D des surfaces verticales du scan (murs, contremarches, nez de scène…)."""
    pc = pc or {}
    m = P[:, 2] > z_sol + pc.get("coupe_min_m", 0.15)
    if pc.get("coupe_max_m"):
        m &= P[:, 2] < z_sol + pc["coupe_max_m"]
    if N is not None:
        m &= np.abs(N[:, 2]) < 0.3
    return P[m, :2]


def caler(lu, Q, pc, init=None, echelle_libre=True, log=print):
    """Calage complet : recherche globale (sauf init), puis affinage. Renvoie (p, stats)."""
    S = lu["segments"]
    if init is not None:
        return affiner(S, Q, init, pc, echelle_libre, log)
    cands = recherche_globale(S, Q, pc, log)
    res = []
    # tri des candidats sur un sous-ensemble du scan ; affinage complet du retenu
    pc_tri = dict(pc, calage_points_max=min(pc.get("calage_points_max", 40000), 8000))
    for c in cands:
        p, st = affiner(S, Q, c, pc_tri, echelle_libre, log=lambda *a: None)
        res.append((p, st))
        log(f"plan : candidat {math.degrees(c[0]) % 360:.1f}° échelle {c[1]:.4f} -> {p[1]:.4f}, "
            f"{st['scan_sur_plan_pct']:.0f} % du scan "
            f"à moins de 5 cm, résidu {st.get('residu_median_cm', '?')} cm")
    # le plus de scan sur les traits ; à 2 points près, l'échelle la plus proche de 1 (la capture
    # est déjà à l'échelle : mires, poses AR)
    top = max(st["scan_sur_plan_pct"] for _, st in res)
    proches = [r for r in res if r[1]["scan_sur_plan_pct"] >= top - pc.get("calage_egalite_pct", 2.0)]
    p, st = min(proches, key=lambda r: abs(r[0][1] - 1))
    p, st = affiner(S, Q, p, pc, echelle_libre, log=lambda *a: None)
    log(f"plan : calage retenu échelle {p[1]:.4f}, résidu médian {st.get('residu_median_cm', '?')} cm, "
        f"{st['scan_sur_plan_10cm_pct']:.0f} % des surfaces verticales du scan à moins de 10 cm d'un trait")
    return p, st


def placement_image(lu, p):
    """origin, u, v (repère salle) de l'image du plan pour l'add-on (même format qu'avant 0.9.0)."""
    px = lu["pixels"]
    mpp, ox, oy, w, h = px["mpp"], px["ox"], px["oy"], px["w"], px["h"]

    def to_room(i, j):
        return appliquer(p, np.array([[ox + i * mpp, oy - j * mpp]]))[0]

    o = to_room(0, h)
    u = to_room(w, h) - o
    v = to_room(0, 0) - o
    return [float(o[0]), float(o[1]), 0.002], [float(u[0]), float(u[1]), 0.0], [float(v[0]), float(v[1]), 0.0]


def composer(p2, p1):
    """Similitude p2 ∘ p1 (p1 d'abord)."""
    M1, t1 = sim(p1)
    M2, t2 = sim(p2)
    M = M2 @ M1
    e = float(np.sqrt(abs(np.linalg.det(M))))
    return np.array([math.atan2(M[1, 0], M[0, 0]), e, *(M2 @ t1 + t2)])


def segments_salle(lu, p):
    return appliquer(p, lu["segments"].reshape(-1, 2)).reshape(-1, 2, 2)
