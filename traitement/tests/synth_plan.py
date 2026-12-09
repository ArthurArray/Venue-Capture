"""Plan coté de la salle d'essai type arène (tests/synth_propre.py), en DXF (mm, repère du plan
tourné et décalé, comme un vrai plan d'architecte) et en image (PDF imprimé à 1/100, 200 dpi).

    python tests/synth_plan.py dossier [angle_deg=23]

Écrit plan_arene.dxf, plan_arene.png et plan_verite.json (similitude salle -> plan).
"""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
import synth_propre as sp  # noqa: E402


def traits(ver):
    """Traits du plan dans le repère salle (m) : (calque, [(x1, y1), (x2, y2)])."""
    W, H, D = ver["dims"]
    T = []

    def rect(cal, x0, y0, x1, y1):
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            T.append((cal, a, b))

    # murs : face intérieure et face extérieure (épaisseur 30 cm), porte dans le mur d'entrée
    rect("MURS", -W / 2, 0, W / 2, D)
    e = 0.3
    T += [("MURS", (-W / 2 - e, -e), (-2, -e)), ("MURS", (2, -e), (W / 2 + e, -e)),
          ("MURS", (W / 2 + e, -e), (W / 2 + e, D + e)), ("MURS", (W / 2 + e, D + e), (-W / 2 - e, D + e)),
          ("MURS", (-W / 2 - e, D + e), (-W / 2 - e, -e))]
    # gradin A : nez de chaque rang, joues, allée
    for k in range(11):
        T.append(("GRADINS", (7.0 + 0.8 * k, 8.0), (7.0 + 0.8 * k, 32.0)))
    T += [("GRADINS", (7.0, 8.0), (15.0, 8.0)), ("GRADINS", (7.0, 32.0), (15.0, 32.0)),
          ("GRADINS", (7.0, 19.4), (15.0, 19.4)), ("GRADINS", (7.0, 20.6), (15.0, 20.6))]
    # gradin B (tourné de 150°)
    a = math.radians(150.0)
    u, v, o = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)]), np.array([-7.0, 31.0])
    for k in range(7):
        T.append(("GRADINS", tuple(o + 0.85 * k * u - 2.5 * v), tuple(o + 0.85 * k * u + 2.5 * v)))
    for s in (-2.5, 2.5):
        T.append(("GRADINS", tuple(o + s * v), tuple(o + 0.85 * 6 * u + s * v)))
    # coursive et gradin haut C (vu de dessus : nez des rangs)
    rect("COURSIVE", -11.0, 5.0, -9.0, 28.0)
    for k in range(6):
        T.append(("GRADINS", (-11.0 - 0.8 * k, 5.0), (-11.0 - 0.8 * k, 28.0)))
    # scène, régie, piliers
    rect("SCENE", -6.0, 34.0, 2.0, 40.0)
    rect("REGIE", -2.0, 4.0, 1.0, 6.0)
    for y in (10.0, 20.0, 30.0):
        rect("STRUCTURE", -6.2, y - 0.2, -5.8, y + 0.2)
    # fouillis d'un vrai plan : sièges, marquages au sol, axes
    for k in range(10):
        for s in np.arange(8.3, 31.5, 0.5):
            if 19.4 < s < 20.6:
                continue
            rect("SIEGES", 7.0 + 0.8 * k + 0.3, s, 7.0 + 0.8 * k + 0.75, s + 0.45)
    rect("MARQUAGE", -7.0, 6.0, 7.0, 34.0)
    T.append(("AXES", (0.0, -2.0), (0.0, 42.0)))
    return T


def ecrire(dossier, angle_deg=23.0, decal=(1234.5, -567.8)):
    import ezdxf
    ver = sp.construire(0.0, 0)[2]
    T = traits(ver)
    a = math.radians(angle_deg)
    R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    t = np.array(decal)
    os.makedirs(dossier, exist_ok=True)
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4  # mm
    msp = doc.modelspace()
    for cal, p, q in T:
        P = (R @ np.array(p) + t) * 1000
        Q = (R @ np.array(q) + t) * 1000
        msp.add_line(P.tolist(), Q.tolist(), dxfattribs=dict(layer=cal))
    # cotes et textes (ignorés)
    msp.add_text("ESPACE D'ESSAI", dxfattribs=dict(layer="TEXTE", height=500)).set_placement(
        ((R @ np.array([0, 20]) + t) * 1000).tolist())
    dim = msp.add_linear_dim(base=((R @ np.array([0, -3]) + t) * 1000).tolist(),
                             p1=((R @ np.array([-15, 0]) + t) * 1000).tolist(),
                             p2=((R @ np.array([15, 0]) + t) * 1000).tolist(), angle=angle_deg,
                             dxfattribs=dict(layer="COTATION"))
    dim.render()
    dxf = os.path.join(dossier, "plan_arene.dxf")
    doc.saveas(dxf)
    # image « imprimée à 1/100, scannée à 200 dpi » (repère du plan, Y vers le haut)
    import cv2
    mpp = 100 * 0.0254 / 200
    pts = np.array([[(R @ np.array(p) + t), (R @ np.array(q) + t)] for _, p, q in T])
    lo, hi = pts.reshape(-1, 2).min(0) - 2, pts.reshape(-1, 2).max(0) + 2
    w, h = ((hi - lo) / mpp).astype(int)
    im = np.full((h, w), 255, np.uint8)
    for (P, Q), (cal, _, _) in zip(pts, T):
        ep = 3 if cal == "MURS" else 1
        cv2.line(im, (int((P[0] - lo[0]) / mpp), int((hi[1] - P[1]) / mpp)),
                 (int((Q[0] - lo[0]) / mpp), int((hi[1] - Q[1]) / mpp)), 0, ep, cv2.LINE_AA)
    cv2.putText(im, "ESPACE D'ESSAI 1/100", (100, 200), cv2.FONT_HERSHEY_SIMPLEX, 4, 0, 6)
    png = os.path.join(dossier, "plan_arene.png")
    cv2.imwrite(png, im)
    # repère image : x = px*mpp, y = -py*mpp  <=>  plan = (x + lo_x, y + hi_y)
    verite = dict(angle_deg=angle_deg, decalage_m=list(decal), mpp_image=mpp,
                  image_origine_plan_m=[float(lo[0]), float(hi[1])],
                  reference_image=[[int((pts[0, 0, 0] - lo[0]) / mpp), int((hi[1] - pts[0, 0, 1]) / mpp)],
                                   [int((pts[0, 1, 0] - lo[0]) / mpp), int((hi[1] - pts[0, 1, 1]) / mpp)],
                                   30.0])
    with open(os.path.join(dossier, "plan_verite.json"), "w", encoding="utf-8") as f:
        json.dump(verite, f, indent=1)
    return dxf, png, verite


if __name__ == "__main__":
    d = sys.argv[1]
    ang = float(sys.argv[2]) if len(sys.argv) > 2 else 23.0
    print(ecrire(d, ang))
