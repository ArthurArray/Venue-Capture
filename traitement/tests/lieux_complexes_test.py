"""Contrôle de fidélité sans boîte (vcap ≥ 0.10.0) : arène, Zénith et salle « boîte ».

Pour chaque lieu de synthèse (tests/synth_lieux_complexes.py, tests/synth_propre.py) :
- murs : part de la vraie surface des parois reconnue « murs », et part des « murs » qui
  sont vraiment des parois, avec l'ancienne méthode (faces de la boîte) et la nouvelle
  (pourtour par tranches) ;
- trous : sur le modèle intact (fausses alertes) et percé de trous (trous retrouvés à
  moins de leur rayon + 1,5 m), ancienne méthode (faces de la boîte) et nouvelle (rayons).

    python tests/lieux_complexes_test.py [sortie.json]
Dépendances : numpy, opencv, trimesh (comme vcap).
"""
import json
import os
import sys
import time

import numpy as np

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
sys.path.insert(0, os.path.dirname(ICI))
import synth_lieux_complexes as SL  # noqa: E402
import synth_propre as SP  # noqa: E402
from vcap import confiance as C  # noqa: E402
from vcap.config import load as load_config  # noqa: E402


def normales(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    a = np.linalg.norm(n, axis=1)
    return n / np.maximum(a, 1e-12)[:, None], a / 2


def vraies_parois(nom, V, F, ver):
    """Faces des parois (vérité) : verticales, sur le contour du lieu."""
    n, _ = normales(V, F)
    Cf = V[F].mean(1)
    vert = np.abs(n[:, 2]) < 0.2
    d = ver["dims"]
    if nom in ("arene", "salle"):
        W, D = d["width"], d["depth"]
        bord = (np.abs(np.abs(Cf[:, 0]) - W / 2) < 0.05) | (np.abs(Cf[:, 1]) < 0.05) | (np.abs(Cf[:, 1] - D) < 0.05)
    else:
        m, _ = SL.zenith()
        # contour de la salle en éventail : on le refait depuis la vérité
        import math
        O = np.array(ver["foyer"])
        a_max = math.radians(65)
        arc = [O + ver["arc_rayon_m"] * np.array([math.sin(a), math.cos(a)]) for a in np.linspace(-a_max, a_max, 53)]
        poly = np.array([[-14.0, 0.0], [14.0, 0.0], [14.0, 6.0], [arc[-1][0], O[1] + 2.0]] + arc[::-1]
                        + [[arc[0][0], O[1] + 2.0], [-14.0, 6.0]])
        dmin = np.full(len(Cf), np.inf)
        for i in range(len(poly)):
            a, b = poly[i], poly[(i + 1) % len(poly)]
            ab = b - a
            t = np.clip(((Cf[:, :2] - a) @ ab) / (ab @ ab), 0, 1)
            dmin = np.minimum(dmin, np.linalg.norm(Cf[:, :2] - (a + t[:, None] * ab), axis=1))
        bord = dmin < 0.3   # arc polygonal à 53 côtés : flèche < 0,1 m
    H = d["height"]
    return vert & bord & (Cf[:, 2] > 0.1) & (Cf[:, 2] < H - 0.1)


def eval_murs(lab_f, vrai, aire):
    m = lab_f == "murs"
    rappel = aire[vrai & m].sum() / max(aire[vrai].sum(), 1e-9)
    precision = aire[vrai & m].sum() / max(aire[m].sum(), 1e-9)
    return round(100 * rappel, 1), round(100 * precision, 1)


def trous_retrouves(P_t, ver, pourtour):
    """Trous retrouvés, parmi ceux qui ouvrent sur l'extérieur (percés dans le pourtour :
    parois, sol, toit) ; un trou dans un gradin creux ne se voit pas de dehors, le modèle
    le signale par sa surface « devinée » et les points de contrôle sans surface."""
    if not ver.get("trous"):
        return None
    ok = n = 0
    H = ver["dims"]["height"]
    for t in ver["trous"]:
        c = np.array(t["centre"])
        ext = pourtour.est_mur(c[None])[0] or c[2] > H - 0.3
        if not ext:
            continue
        n += 1
        if len(P_t) and np.min(np.linalg.norm(P_t - c, axis=1)) < t["rayon_m"] + 1.5:
            ok += 1
    return f"{ok}/{n} trous ouverts sur l'extérieur ({len(ver['trous'])} percés)"


def densifier(V, F, arete=0.08):
    """Maillage aussi fin qu'un maillage Poisson réel (l'ancienne méthode lit les sommets)."""
    import trimesh
    V2, F2 = trimesh.remesh.subdivide_to_size(V, F, max_edge=arete, max_iter=12)
    return np.asarray(V2), np.asarray(F2)


def lieu(nom, trous):
    if nom == "salle":
        V, F, v0 = SP.construire(0.005, trous=0, graine=2)
        ver = dict(dims=dict(width=SP.W, height=SP.H, depth=SP.D), trous=[])
        if trous:
            rng = np.random.default_rng(3)
            Cf = V[F].mean(1)
            cand = np.nonzero(Cf[:, 2] > 0.5)[0]
            garde = np.ones(len(F), bool)
            for _ in range(trous):
                c = Cf[cand[rng.integers(len(cand))]]
                r = rng.uniform(0.8, 1.6)
                garde &= np.linalg.norm(Cf - c, axis=1) > r
                ver["trous"].append(dict(centre=c.tolist(), rayon_m=r))
            F = F[garde]
        return V, F, ver
    return SL.construire(nom, 0.005, trous, graine=2)


def main(out=None):
    cc = load_config(None)["controle_fidelite"]
    res = {}
    for nom in ("salle", "arene", "zenith"):
        res[nom] = {}
        for trous in (0, 12):
            V, F, ver = lieu(nom, trous)
            V, F = densifier(V, F)
            dims = ver["dims"]
            n, aire = normales(V, F)
            Cf = V[F].mean(1)
            vrai = vraies_parois(nom, V, F, ver)
            r = dict(faces=int(len(F)))
            t0 = time.time()
            r["murs_boite_rappel_precision_pct"] = eval_murs(C.parties(Cf, dims), vrai, aire)
            tb, Pb = C.trous(V, dims, cc)
            t1 = time.time()
            pt = C.Pourtour(V, F, dims, cc["pourtour_cellule_m"], cc["pourtour_tranche_m"],
                            cc["pourtour_fermeture_m"], cc["pourtour_marge_m"])
            r["trous_boite_pct"] = tb
            r["trous_boite_retrouves"] = trous_retrouves(Pb, ver, pt)
            r["murs_pourtour_rappel_precision_pct"] = eval_murs(C.parties_lieu(Cf, dims, pt), vrai, aire)
            tr, Pt, Lt, inf = C.trous_rayons(V, F, dims, cc, pt)
            r["trous_rayons_pct"] = tr
            r["trous_rayons_retrouves"] = trous_retrouves(Pt, ver, pt)
            r["trous_rayons_infos"] = inf
            r["duree_boite_s"] = round(t1 - t0, 1)
            r["duree_sans_boite_s"] = round(time.time() - t1, 1)
            res[nom]["perce" if trous else "intact"] = r
            print(nom, "percé" if trous else "intact", json.dumps(r, ensure_ascii=False))
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, ensure_ascii=False)
    return res


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
