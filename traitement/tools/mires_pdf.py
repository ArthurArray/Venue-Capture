"""Génère les mires ChArUco à imprimer (PDF à l'échelle 1:1).

Usage : python mires_pdf.py <dossier_sortie> [--format A3|A4]
Les valeurs par défaut correspondent à defaults.toml (section [echelle]).
Après impression, mesurer un carré à la règle et reporter la valeur dans ledcap.toml.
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


def board_png(first_id, squares=(5, 7), dictionary="DICT_5X5_100", px_per_square=200):
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary))
    n = squares[0] * squares[1] // 2
    b = cv2.aruco.CharucoBoard(squares, 1.0, 0.75, d, np.arange(first_id, first_id + n))
    img = b.generateImage((squares[0] * px_per_square, squares[1] * px_per_square), marginSize=0)
    ok, buf = cv2.imencode(".png", img)
    return ImageReader(io.BytesIO(buf.tobytes()))


def make(out_dir, fmt="A3", firsts=(0, 17), squares=(5, 7)):
    page, sq = FORMATS[fmt]
    path = os.path.join(out_dir, f"mires_charuco_{fmt}.pdf")
    c = canvas.Canvas(path, pagesize=page)
    pw, ph = page
    bw, bh = squares[0] * sq * mm, squares[1] * sq * mm
    for k, first in enumerate(firsts):
        x0, y0 = (pw - bw) / 2, (ph - bh) / 2 + 8 * mm
        c.drawImage(board_png(first, squares), x0, y0, bw, bh)
        # règle de contrôle : 100 mm
        c.setLineWidth(0.6)
        c.line(x0, y0 - 10 * mm, x0 + 100 * mm, y0 - 10 * mm)
        for t in range(0, 101, 10):
            c.line(x0 + t * mm, y0 - 10 * mm, x0 + t * mm, y0 - (12 if t % 50 else 14) * mm)
        c.setFont("Helvetica", 9)
        c.drawString(x0 + 102 * mm, y0 - 11 * mm, "100 mm : vérifier à la règle")
        c.setFont("Helvetica-Bold", 12)
        c.drawString(x0, ph - 14 * mm, f"Mire {k + 1} / {len(firsts)}  ·  ChArUco {squares[0]}x{squares[1]}, "
                                       f"DICT_5X5_100, ids {first}-{first + squares[0] * squares[1] // 2 - 1}")
        c.setFont("Helvetica", 9)
        c.drawString(x0, ph - 20 * mm, f"Carré {sq:g} mm, marqueur {sq * 0.75:g} mm. Imprimer à 100 % "
                                       f"(sans « ajuster à la page »), sur papier mat, coller sur carton rigide.")
        c.drawString(x0, 10 * mm, f"{REVISION}  ·  Si le carré mesuré diffère, reporter la valeur dans "
                                  f"ledcap.toml : [echelle] carre_m = ...")
        c.showPage()
    c.save()
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--format", default="A3", choices=FORMATS)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    print(make(a.out, a.format))
