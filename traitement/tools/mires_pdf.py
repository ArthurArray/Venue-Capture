"""Génère les mires ChArUco à imprimer (PDF à l'échelle 1:1).

Usage : python mires_pdf.py <dossier_sortie>            planche M2 (8 mires, A3 + A4)
        python mires_pdf.py <dossier_sortie> --format A3 ancienne planche M1 (2 mires)
Les valeurs correspondent à defaults.toml (section [echelle]).
Après impression, mesurer un carré à la règle et reporter la valeur dans vcap.toml.
"""
import argparse
import io
import os

import cv2
import numpy as np
from reportlab.lib.pagesizes import A3, A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

FORMATS = {"A3": (A3, 50.0), "A4": (A4, 35.0)}  # page, côté de carré (mm)
REVISION = "M1 rév. A"
# Planche M2 rév. A : 8 mires toutes différentes (premier id, format). Mires 1 et 2 = M1 A3.
M2 = [(0, "A3"), (17, "A3"), (34, "A3"), (51, "A3"), (68, "A3"), (85, "A3"), (102, "A4"), (119, "A4")]
REVISION_M2 = "M2 rév. A"


def board_png(first_id, squares=(5, 7), dictionary="DICT_5X5_250", px_per_square=200):
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary))
    n = squares[0] * squares[1] // 2
    b = cv2.aruco.CharucoBoard(squares, 1.0, 0.75, d, np.arange(first_id, first_id + n))
    img = b.generateImage((squares[0] * px_per_square, squares[1] * px_per_square), marginSize=0)
    ok, buf = cv2.imencode(".png", img)
    return ImageReader(io.BytesIO(buf.tobytes()))


def make(out_dir, fmt="A3", firsts=(0, 17), squares=(5, 7), numeros=None, total=None, revision=REVISION,
         nom=None):
    page, sq = FORMATS[fmt]
    path = os.path.join(out_dir, nom or f"mires_charuco_{fmt}.pdf")
    c = canvas.Canvas(path, pagesize=page)
    pw, ph = page
    bw, bh = squares[0] * sq * mm, squares[1] * sq * mm
    numeros = numeros or list(range(1, len(firsts) + 1))
    total = total or len(firsts)
    for k, first in enumerate(firsts):
        bas, haut = 20 * mm, ph - 24 * mm  # sous l'en-tête, au-dessus de la règle et du pied de page
        x0, y0 = (pw - bw) / 2, bas + max(0.0, (haut - bas - bh) / 2)
        c.drawImage(board_png(first, squares), x0, y0, bw, bh)
        # règle de contrôle : 100 mm
        c.setLineWidth(0.6)
        c.line(x0, y0 - 5 * mm, x0 + 100 * mm, y0 - 5 * mm)
        for t in range(0, 101, 10):
            c.line(x0 + t * mm, y0 - 5 * mm, x0 + t * mm, y0 - (7 if t % 50 else 9) * mm)
        c.setFont("Helvetica", 9)
        c.drawString(x0 + 102 * mm, y0 - 6 * mm, "100 mm : vérifier à la règle")
        c.setFont("Helvetica-Bold", 12)
        c.drawString(x0, ph - 14 * mm, f"Mire n° {numeros[k]} / {total}  ·  ChArUco {squares[0]}x{squares[1]}, "
                                       f"DICT_5X5, ids {first}-{first + squares[0] * squares[1] // 2 - 1}")
        c.setFont("Helvetica", 9)
        c.drawString(x0, ph - 20 * mm, f"Carré {sq:g} mm, marqueur {sq * 0.75:g} mm. Imprimer à 100 % "
                                       f"(pas « ajuster »), papier mat, sur carton rigide.")
        c.drawString(x0, 6 * mm, f"{revision}  ·  Si le carré mesuré diffère, reporter la valeur dans "
                                  f"vcap.toml : [echelle] carres_m_par_mire (position {numeros[k]})")
        c.showPage()
    c.save()
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--format", choices=FORMATS, help="ancienne planche M1 dans ce format")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    if a.format:
        print(make(a.out, a.format))
    else:
        for fmt in FORMATS:
            sel = [(n + 1, f) for n, (f, ff) in enumerate(M2) if ff == fmt]
            print(make(a.out, fmt, [f for _, f in sel], numeros=[n for n, _ in sel], total=len(M2),
                       revision=REVISION_M2, nom=f"mires_charuco_M2_{fmt}.pdf"))
