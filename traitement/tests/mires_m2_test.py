"""Planche M2 : les 8 mires (A3 50 mm et A4 35 mm mêlées) sont-elles toutes reconnues, sans
confusion, et donnent-elles la bonne échelle ? Vues de synthèse, sans Blender.

Usage : python tests/mires_m2_test.py <dossier_travail>
"""
import os
import sys
import tempfile
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vcap import config, pipeline  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
os.makedirs(out, exist_ok=True)
ec = config.load()["echelle"]
spec = pipeline.spec_mires(ec)
d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, spec["dictionary"]))
ECHELLE_MODELE = 0.37  # le modèle COLMAP est à une échelle arbitraire : 1 unité = 1/0.37 m

# texture du sol (2 x 4,5 m) avec les 8 mires, chacune à sa taille réelle
PX = 0.0005  # texture à 0,5 mm/px (les bits des marqueurs A4 font 3,75 mm)
sol = np.full((int(4.5 / PX), int(2.0 / PX)), 200, np.uint8)
pos = []
for k, (first, sq) in enumerate(zip(spec["boards"], spec["squares_m"])):
    b = cv2.aruco.CharucoBoard((5, 7), sq, sq * 0.75, d, np.arange(first, first + 17))
    img = b.generateImage((int(5 * sq / PX), int(7 * sq / PX)), marginSize=0)
    r, c = divmod([0, 1, 4, 5, 6, 7, 2, 3][k], 2)  # les A4 au milieu du parcours
    y0, x0 = int((0.1 + r * 1.1) / PX), int((0.1 + c * 1.0) / PX)
    sol[y0:y0 + img.shape[0], x0:x0 + img.shape[1]] = img
    pos.append((x0, y0))

W, H, f = 4032, 3024, 3000.0  # iPhone 17 Pro, objectif principal
cams = {}
rng = np.random.default_rng(1)
for i in range(28):  # deux allers, à gauche puis à droite des mires
    C = np.array([0.5 + 1.0 * (i // 14) + rng.uniform(-0.1, 0.1), -0.8 + 4.6 * (i % 14) / 13, 1.6])  # au-dessus, en marchant
    cible = np.array([1.0, min(max(C[1] + 0.5, 0.3), 4.4), 0.0])
    z = cible - C
    z /= np.linalg.norm(z)
    x = np.cross(z, [0, 0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    R = np.stack([x, y, z])  # monde -> caméra
    t = -R @ C
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    # homographie sol (pixels de texture) -> image
    S = np.array([[PX, 0, 0], [0, -PX, sol.shape[0] * PX], [0, 0, 1.0]])  # px texture -> (X, Y) m au sol (Z = 0), vu de dessus
    Hm = K @ np.column_stack([R[:, 0], R[:, 1], t]) @ S
    im = cv2.warpPerspective(sol, Hm, (W, H), flags=cv2.INTER_AREA, borderValue=90)
    nom = f"v{i:02d}.png"
    cv2.imwrite(os.path.join(out, nom), im)
    # pose dans le repère « modèle » (échelle arbitraire)
    cams[i] = SimpleNamespace(name=nom, R=R, t=t * ECHELLE_MODELE, k=0.0, k2=0.0,
                              K_cv=lambda K=K: K)

pipeline.log = lambda *a: print("[test]", *a)
s, resid, n, X = pipeline.charuco_scale(out, cams, spec, 3)
vues = sorted({bi for bi, _ in X})
print(f"échelle {s:.5f} (attendue {1 / ECHELLE_MODELE:.5f}), résidu {resid:.3f} %, coins {n}, mires {vues}")
assert vues == list(range(8)), vues
assert abs(s * ECHELLE_MODELE - 1) < 0.003, s
# chaque mire à part : son côté de carré retrouvé
for bi in range(8):
    dd = [np.linalg.norm(X[(bi, i + 1)] - X[(bi, i)]) * s for i in range(24) if i % 4 < 3 and (bi, i) in X and (bi, i + 1) in X]
    print(f"mire {bi + 1} : carré {np.median(dd) * 1000:.2f} mm (imprimé {spec['squares_m'][bi] * 1000:g} mm)")
    nc = sum(1 for b, _ in X if b == bi)
    print(f"    {nc} coins, {len(dd)} paires")
    if len(dd) >= 4:  # assez de coins pour juger la mire seule
        assert abs(np.median(dd) / spec["squares_m"][bi] - 1) < 0.005  # 0,5 %
print("OK")
