"""Plan coté de la salle de synthèse de la capture de test (tests/synth_venue.py, 6 x 3 x 8 m) :
DXF en mm (plan tourné d'un quart de tour et décalé, comme un plan d'architecte) et PDF à 1/50.

    python tests/synth_plan_salle.py dossier
"""
import math
import os
import sys

import numpy as np

W, D = 6.0, 8.0


def traits():
    T = []

    def rect(cal, x0, y0, x1, y1):
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            T.append((cal, a, b))

    rect("MURS", -W / 2, 0, W / 2, D)
    e = 0.2
    T += [("MURS", (-W / 2 - e, -e), (-0.5, -e)), ("MURS", (0.5, -e), (W / 2 + e, -e)),
          ("MURS", (W / 2 + e, -e), (W / 2 + e, D + e)), ("MURS", (W / 2 + e, D + e), (-W / 2 - e, D + e)),
          ("MURS", (-W / 2 - e, D + e), (-W / 2 - e, -e)),
          ("MURS", (-0.5, -e), (-0.5, 0)), ("MURS", (0.5, -e), (0.5, 0))]
    for k in range(4):                       # nez des 4 rangs du gradin (giron 0,50 m)
        T.append(("GRADIN", (1.0 + 0.5 * k, 1.8), (1.0 + 0.5 * k, 5.0)))
    T += [("GRADIN", (1.0, 1.8), (3.0, 1.8)), ("GRADIN", (1.0, 5.0), (3.0, 5.0))]
    rect("REGIE", -1.0, 1.0, 0.2, 1.8)
    rect("STRUCTURE", -2.1, 3.0, -1.7, 3.4)
    T.append(("AXES", (0.0, -1.0), (0.0, 9.0)))
    return T


def ecrire(dossier, angle_deg=90.0, decal=(52.0, 17.5)):
    import ezdxf
    a = math.radians(angle_deg)
    R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    t = np.array(decal)
    T = [(c, R @ np.array(p) + t, R @ np.array(q) + t) for c, p, q in traits()]
    os.makedirs(dossier, exist_ok=True)
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for c, p, q in T:
        msp.add_line((p * 1000).tolist(), (q * 1000).tolist(), dxfattribs=dict(layer=c))
    msp.add_text("SALLE D'ESSAI", dxfattribs=dict(layer="TEXTE", height=200)).set_placement((t * 1000).tolist())
    dxf = os.path.join(dossier, "plan_salle_test.dxf")
    doc.saveas(dxf)
    # PDF vectoriel à 1/50 sur A3 paysage (cote de 6,00 m dessinée pour pointer l'échelle)
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.pdfgen import canvas
    pdf = os.path.join(dossier, "plan_salle_test_1-50.pdf")
    c = canvas.Canvas(pdf, pagesize=landscape(A3))
    mm = 72 / 25.4
    P = np.array([[p, q] for _, p, q in T]).reshape(-1, 2)
    lo = P.min(0)
    o = np.array([40, 40]) * mm

    def pt(x):
        return o + (x - lo) * 1000 / 50 * mm

    for cal, p, q in T:
        c.setLineWidth(1.4 if cal == "MURS" else 0.5)
        c.line(*pt(p), *pt(q))
    a0, b0 = pt(T[0][1]), pt(T[0][2])          # mur d'entrée (face intérieure) : 6,00 m
    c.setFont("Helvetica", 10)
    c.drawString(*(o + np.array([0, -20 * mm])), "Salle d'essai Venue Capture - 1/50 - cote du mur d'entrée : 6,00 m")
    c.save()
    return dxf, pdf


if __name__ == "__main__":
    print(ecrire(sys.argv[1]))
