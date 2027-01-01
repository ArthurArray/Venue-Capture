"""Points faux, fusion scan + AI enhance et étagères, sur des scènes calculées.

    python tests/nettoyage_test.py   (~10 s)"""
import os
import sys
import tempfile
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ia_test import SALLE, camera, dessiner  # noqa: E402
from vcap import ia_etagere as etg, ia_geometrie as geo, nettoyage as net  # noqa: E402
from vcap.pipeline import Frame  # noqa: E402

REPERE = Frame(1.0, np.eye(3), np.zeros(3))


def plaque(x0, x1, y, z0, z1, pas=0.05):
    """Mur vertical en petits carreaux, normale vers -Y."""
    nx, nz = int(round((x1 - x0) / pas)) + 1, int(round((z1 - z0) / pas)) + 1
    x, z = np.meshgrid(np.linspace(x0, x1, nx), np.linspace(z0, z1, nz))
    V = np.c_[x.ravel(), np.full(x.size, y), z.ravel()]
    i = np.arange(nx * nz).reshape(nz, nx)
    a, b, c, d = (q.ravel() for q in (i[:-1, :-1], i[:-1, 1:], i[1:, 1:], i[1:, :-1]))
    return V, np.r_[np.c_[a, b, c], np.c_[a, c, d]]


def coller(*M):
    V, F, n = [], [], 0
    for v, f in M:
        V.append(v)
        F.append(f + n)
        n += len(v)
    return np.concatenate(V), np.concatenate(F)


def carte(C, y=5.0, lidar=False):
    """Profondeur d'un mur plan vu de face depuis C : partout y - C[1]."""
    c = camera("c", C, (C[0], 9, C[2]))
    return net.Carte(np.full((c.h, c.w), y - C[1], np.float32), c.f, c.f, c.cx, c.cy, c.R, c.t, lidar)


def test_points_faux():
    # un mur, un éclat volant à 2 m devant, un éclat posé sur le mur, un pan que personne n'a photographié
    M = [plaque(-2, 2, 5.0, 0, 3), plaque(0, 0.2, 3.0, 1, 1.2), plaque(-1, -0.8, 4.99, 1, 1.2), plaque(30, 32, 5.0, 0, 3)]
    V, F = coller(*M)
    qui = np.repeat(np.arange(4), [len(f) for _, f in M])
    cartes = [carte((x, 0, 1.5)) for x in (-1, -0.3, 0.3, 1)]
    oui, non, n = net.voix(V[F].mean(1), REPERE, cartes)
    assert n == 4 and (oui[qui == 0] >= 2).mean() > 0.95 and (non[qui == 1] >= 3).all()
    md = dict(points_faux_loin_m=0.25, points_faux_morceau_m2=0.1)
    faux = net.faces_fausses(V, F, oui, non, V[np.unique(F[qui != 1])], md)
    assert faux[qui == 1].all() and not faux[qui != 1].any(), [faux[qui == k].mean() for k in range(4)]
    # le LiDAR pèse plus qu'une photo ; les cartes gardées sur disque se relisent telles quelles
    with tempfile.TemporaryDirectory() as d:
        c = cartes[0]
        cam = SimpleNamespace(f=c.K[0], cx=c.K[2], cy=c.K[3], R=c.R, t=c.t)
        net.enregistrer(d, {"a.jpg": c.D}, {"a.jpg": cam}, lidar=True)
        net.enregistrer(d, {"a.jpg": c.D}, {"a.jpg": cam})
        assert [x.lidar for x in net.cartes(d)] == [False, True] or [x.lidar for x in net.cartes(d)] == [True, False]
        o2, _, _ = net.voix(V[F].mean(1), REPERE, net.cartes(d))
        assert o2.max() == 1 + net.LIDAR_VOIX
        P, N = net.points_lidar(d, REPERE)
        assert len(P) > 100 and np.abs(P[:, 1] - 5).max() < 1e-3 and (N[:, 1] < -0.99).all()


def test_fusion():
    # le scan ne couvre que la moitié gauche du mur ; l'IA a posé le mur 5 cm trop loin
    salle = geo.Prisme("Salle", SALLE, 0, 3, salle=True)
    V, F = plaque(-3, 0, 6.95, 0, 3)
    Vm, Fm = plaque(-3, 3, 7.0, 0, 3, 0.04)
    oui, non = np.full(len(F), 5), np.zeros(len(F), int)
    m = geo.Modele(salle, [])
    Vf, Ff, ia, q = geo.fusionner(V, F, Vm, Fm, np.zeros(len(Fm), int), m, oui, non)
    c = Vf[Ff].mean(1)
    assert (~ia).sum() == len(F), "tout le scan sûr est gardé"
    assert c[ia][:, 0].min() > -0.1, "l'IA ne double pas le scan"
    assert abs(q["ia_ajoute_m2"] - 9) < 0.5, q
    pres = ia & (c[:, 0] < 0.3)
    assert abs(np.median(c[pres][:, 1]) - 6.95) < 0.01, "la surface de l'IA rejoint le scan"
    # scan peu sûr au même endroit : remplacé ; objet sûr devant le mur, inconnu de l'IA : gardé
    V2, F2 = coller((V, F), plaque(-1, 0, 4.0, 1, 2))
    oui = np.r_[np.zeros(len(F), int), np.full(len(F2) - len(F), 5)]
    Vf, Ff, ia, q = geo.fusionner(V2, F2, Vm, Fm, np.zeros(len(Fm), int), m, oui, np.zeros(len(F2), int))
    assert (~ia).sum() == len(F2) - len(F) and abs(q["ia_ajoute_m2"] - 18) < 0.5, q


def test_etagere():
    # rayonnage ouvert de 2 m : deux travées, tablettes à des hauteurs différentes
    ep, x0, x1, y0, y1, h = 0.03, -1.0, 1.0, 5.0, 5.4, 2.0

    def b(nom, a, c, d, e, z0, z1):
        return geo.Prisme(nom, [[a, d], [c, d], [c, e], [a, e]], z0, z1)
    vraies = [b("fond", x0, x1, y1 - 0.02, y1, 0, h), b("g", x0, x0 + ep, y0, y1 - 0.02, 0, h), b("d", x1 - ep, x1, y0, y1 - 0.02, 0, h),
              b("m", 0.2 - ep / 2, 0.2 + ep / 2, y0, y1 - 0.02, 0, h), b("t", x0, x1, y0, y1 - 0.02, h - ep, h),
              b("e1", x0, 0.2, y0, y1 - 0.02, 0.8 - ep / 2, 0.8 + ep / 2), b("e2", 0.2, x1, y0, y1 - 0.02, 1.2 - ep / 2, 1.2 + ep / 2)]
    salle = geo.Prisme("Salle", SALLE, 0, 3, salle=True)
    scene = geo.Modele(salle, vraies)
    cams = [camera(f"p{i}.jpg", C, (0, 5, 1.0)) for i, C in enumerate([(0, 3.2, 1.3), (-0.6, 3.3, 1.2), (0.6, 3.3, 1.4), (0.3, 3.4, 1.0), (0, 0.6, 1.5)])]
    ph = geo.Photos(cams, REPERE, "")
    gris = 60 + (np.arange(100) * 47) % 100
    gris[14::7] = 230  # chants clairs vus de face, comme du bois devant l'ombre du meuble
    for q, c in enumerate(cams):
        ph._gris[q] = dessiner(c, scene, gris)[..., 0]
    meuble = b("Rayonnage", x0, x1, y0, y1, 0, h)
    m = geo.Modele(salle, [meuble])

    def px(x, z, dx=0, dz=0):
        return ph.projeter(0, np.array([[x + dx, y0, z + dz]]))[0][0].tolist()
    # pointés à 2 cm près sur une seule photo ; la tablette à 1,6 m n'existe pas
    e = etg.detailler(m, ph, "Rayonnage", "p0", [px(-0.4, 0.8, dz=0.02), px(0.6, 1.2, dz=-0.02)], [px(0.2, 0.4, dx=0.02)],
                      [dict(bas_gauche=px(-0.9, 0.82), haut_droite=px(-0.3, 1.1))], epaisseur=ep)
    z = {round(t["s0"], 1): t for t in e["tablettes"]}
    assert len(z) == 2 and all(t["photos"] >= 3 for t in e["tablettes"]), e
    assert sorted(round(abs(t["z"] - v), 3) <= 0.006 for t, v in zip(e["tablettes"], (0.8, 1.2))) == [True, True], e["tablettes"]
    s = e["montants"][0]["s"]
    assert min(abs(s - 1.2), abs(s - 0.8)) < 0.006 and e["montants"][0]["photos"] >= 3, e["montants"]
    r = e["rangees"][0]
    assert abs(r["z0"] - 0.815) < 0.01 and abs(r["s1"] - r["s0"] - 0.6) < 0.02 and not r["mesure"], r
    # recul lu dans les profondeurs : des livres à 6 cm derrière la façade
    etg.reculs(meuble, e, REPERE, [carte(C, y0 + 0.06) for C in ((-0.6, 2, 1), (-0.5, 1.5, 1.1), (-0.7, 2.2, 0.9))])
    assert r["mesure"] and abs(r["recul"] - 0.06) <= 0.011, r
    meuble.etagere = e
    V, F, _ = geo.surface_vue(m, ph)
    c = V[F].mean(1)
    dedans = (np.abs(c[:, 0]) < 0.9) & (c[:, 1] > y0 + 0.1) & (c[:, 1] < y1 - 0.1) & (c[:, 2] < h) & (c[:, 2] > 0.1)
    assert dedans.sum() > 50, "on voit l'intérieur du meuble"
    try:
        etg.detailler(m, ph, "Rayonnage", "p0", [px(2.5, 1.0)])
        raise AssertionError("un pointage hors du meuble doit être refusé")
    except ValueError:
        pass


if __name__ == "__main__":
    for f in (test_points_faux, test_fusion, test_etagere):
        f()
        print(f.__name__, "OK")
