"""Plan coté vu de dessus (facultatif) : recalage de l'échelle et repère dans Blender.

On décrit le plan dans ledcap.toml, section [plan] :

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

Les pixels se lisent dans l'image rendue par ledcap (plan_rendu.png dans le dossier de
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
