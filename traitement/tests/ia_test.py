"""AI enhance, sans IA ni réseau : calage des volumes sur des photos dessinées ici, états mesuré /
deviné, surface vue, et dialogue du serveur d'outils.   python tests/ia_test.py   (~20 s)"""
import io
import json
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from vcap import ia, ia_geometrie as geo  # noqa: E402
from vcap.pipeline import Cam, Frame  # noqa: E402

L, H, F = 640, 480, 420.0
SALLE = [[-3, 0], [3, 0], [3, 7], [-3, 7]]
VRAI = dict(Scene=([[-1.5, 4.5], [1.2, 4.5], [1.2, 6.0], [-1.5, 6.0]], 0.0, 0.8),
            Pilier=([[-2.2, 2.0], [-1.8, 2.0], [-1.8, 2.4], [-2.2, 2.4]], 0.0, 3.0))


def camera(nom, C, vers):
    z = np.array(vers, float) - C
    z /= np.linalg.norm(z)
    x = np.cross(z, [0, 0, 1.0])
    x /= np.linalg.norm(x)
    c = Cam.__new__(Cam)
    c.R = np.stack([x, np.cross(z, x), z])
    c.C = np.array(C, float)
    c.t = -c.R @ c.C
    c.f, c.cx, c.cy, c.k, c.k2, c.w, c.h, c.name = F, L / 2, H / 2, 0.0, 0.0, L, H, nom
    return c


def dessiner(c, modele):
    """Couleur unie par face : lancer de rayons."""
    T, ob, fa = modele.triangles()
    u, v = np.meshgrid(np.arange(L), np.arange(H))
    d = np.stack([(u - c.cx + 0.5) / F, (v - c.cy + 0.5) / F, np.ones_like(u, float)], -1).reshape(-1, 3) @ c.R
    best, idf = np.full(len(d), np.inf), np.zeros(len(d), int)
    for t, o, f in zip(T, ob, fa):
        n = np.cross(t[1] - t[0], t[2] - t[0])
        den = d @ n
        s = np.where(np.abs(den) > 1e-9, ((t[0] - c.C) @ n) / np.where(np.abs(den) > 1e-9, den, 1), -1)
        X = c.C + s[:, None] * d
        ok = (s > 1e-3) & (s < best)
        for i in range(3):
            ok &= np.cross(t[(i + 1) % 3] - t[i], X - t[i]) @ n >= -1e-9
        best[ok], idf[ok] = s[ok], 7 * o + f
    g = 60 + (np.arange(100) * 47) % 170
    return cv2.GaussianBlur(np.repeat(g[idf].reshape(H, L, 1), 3, 2).astype(np.uint8), (0, 0), 0.7)


def main():
    vrai = geo.Modele(geo.Prisme("Salle", SALLE, 0, 3, salle=True), [geo.Prisme(n, *v) for n, v in VRAI.items()])
    cams = [camera(f"p{i}.jpg", (x, y, 1.6), v) for i, (x, y, v) in enumerate([
        (0, 0.5, (0, 5, 1)), (2, 0.6, (-1, 5, 1)), (-1, 0.6, (1, 5, 0.6)), (2.5, 3, (-1, 5, 0.6)), (-2.6, 3.4, (0.5, 5.2, 0.5)),
        (0, 3.5, (-2, 2, 1.5)), (2, 2, (-2, 2.2, 1.2)), (-0.5, 1, (-2.5, 3, 2)), (0, 3, (0, 0, 1.5)), (2.4, 6.4, (0, 4, 0.6)),
        (1.8, 6.6, (-1.5, 5, 0.6)), (0, 2.5, (2.8, 4, 2.6)), (-2.7, 6.6, (0, 4.6, 0.6))])]
    ph = geo.Photos(cams, Frame(1.0, np.eye(3), np.zeros(3)), "")
    # un coin pointé retient ses trois faces, et elles seules
    q = geo.ancrer(vrai, [[1.21, 4.5, 0.8]])
    lien = {vrai.lien[(1, i)]: v for i, v in ((1, 1.21), (0, -4.5), (4, 0.8))}
    assert set(q) == set(lien) and all(abs(q[i] - v) < 1e-6 for i, v in lien.items()), (q, lien)
    img = {c.name: dessiner(c, vrai) for c in cams}
    ph.image = lambda q: img[ph.cams[q].name].copy()

    # coin pointé sur deux photos
    P = np.array([-1.5, 4.5, 0.8])
    vues = [(c.name, *ph.projeter(ph.indice(c.name), P[None])[0][0]) for c in (cams[0], cams[3])]
    X, s, e = geo.trianguler_reperes(ph, vues)
    assert np.linalg.norm(X - P) < 1e-3 and e.max() < 0.1, (X, e)

    # volumes proposés à ±4 cm : retrouvés
    rng = np.random.default_rng(0)
    obj = [geo.Prisme(n, np.array(c) + rng.uniform(-0.04, 0.04, 2), b, h + (0 if h == 3 else 0.03))
           for n, (c, b, h) in VRAI.items()]
    m = geo.Modele(geo.Prisme("Salle", np.array(SALLE) + 0.03, 0.02, 2.97, salle=True), obj)
    b = geo.caler(m, ph)
    for p, (n, (c, bas, haut)) in zip(m.prismes[1:], VRAI.items()):
        err = max(np.abs(p.coins() - np.array(c)).max(), abs(p.haut - haut), abs(p.bas - bas))
        print(f"{n} : erreur max {1000 * err:.0f} mm, {b['objets'][m.prismes.index(p)]['etat']}")
        assert err < 0.03, (n, p.json())      # photos de 640 px : 1 px = 7 mm à 3 m
    assert abs(m.prismes[0].haut - 3) < 0.01 and m.prismes[2].haut == m.prismes[0].haut   # pilier collé au plafond

    # un volume qui n'existe pas n'est jamais dit mesuré
    faux = geo.Modele(geo.Prisme("Salle", SALLE, 0, 3, salle=True),
                      [geo.Prisme("Fantôme", [[1.6, 1.8], [2.4, 1.8], [2.4, 2.6], [1.6, 2.6]], 0, 1.1)])
    etat = geo.caler(faux, ph)["objets"][1]["etat"]
    assert etat != "mesuré", etat

    # surface vue : ni dessous de la scène, ni sol sous la scène
    V, T, _ = geo.surface_vue(m, ph)
    c = V[T].mean(1)
    dessous = (np.abs(c[:, 2] - m.prismes[0].bas) < 1e-6) & geo.cv2_dans(c[:, :2], m.prismes[1].coins(), 0.05)
    assert not dessous.any() and len(T) > 1000

    # serveur d'outils : protocole, outil inconnu, erreur d'argument
    class S(ia.Session):
        def __init__(self, *a):
            self.cfg = dict(image_px=600, photos_debut=4, volumes_max=5)
            self.photos, self.scan = ph, None
            self.man = dict(room=dict(width=6, depth=7, height=3))
            self.etat = dict(salle=None, volumes={}, fini=None, appels=0, images=0)
            self._modele = self._bilan = None

        def charger(self):
            return self

        def sauver(self):
            pass

    req = [("initialize", {}), ("tools/list", {}), ("tools/call", dict(name="commencer", arguments={})),
           ("tools/call", dict(name="photo", arguments=dict(photo="p0", zone=[100, 100, 300, 250]))),
           ("tools/call", dict(name="comparer", arguments=dict(photos=["p0"]))),
           ("tools/call", dict(name="sauver", arguments={})),
           ("tools/call", dict(name="modeliser", arguments=dict(salle=dict(contour=[[0, 0], [1, 0]], sol=0, plafond=3))))]
    ent = io.StringIO("".join(json.dumps(dict(jsonrpc="2.0", id=i, method=a, params=p)) + "\n"
                              for i, (a, p) in enumerate(req)))
    sor, vraie = io.StringIO(), ia.Session
    ia.Session = S
    try:
        ia.servir_mcp("", "", {}, ent, sor)
    finally:
        ia.Session = vraie
    r = [json.loads(x)["result"] for x in sor.getvalue().splitlines()]
    assert len(r) == len(req) and {t["name"] for t in r[1]["tools"]} >= {"commencer", "modeliser", "terminer"}
    assert any(c["type"] == "image" for c in r[2]["content"]) and not r[3]["isError"]
    assert r[4]["isError"] and r[5]["isError"] and r[6]["isError"], "erreurs attendues"
    print("AI enhance : OK")


if __name__ == "__main__":
    main()
