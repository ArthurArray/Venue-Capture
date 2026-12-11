"""Siège modèle (vcap ≥ 0.12.0) sur l'arène d'essai du modèle propre, avec de vrais sièges.

L'arène de tests/synth_propre.py reçoit des sièges détaillés (pieds-joues partagés entre deux
places, assise, dossier) : gradin A avec allée et 3 places vides, gradin C en quinconce
(sièges décalés d'un demi-entraxe un rang sur deux), gradin B sans sièges. Le siège modèle
est « scanné de près » (points fins à 2 mm autour de lui, comme la zone densifiée par le
traitement) ; le reste a le bruit et les trous du scan général.

Vérifie : entraxe, nombre de sièges par bloc, position de chaque siège, places vides et
allée respectées, dimensions du siège modèle, et écart du siège dupliqué au vrai siège.

    python tests/siege_test.py [sortie] [--sans-fins] [--cote]
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from vcap import config, propre  # noqa: E402
import synth_propre  # noqa: E402

E = 0.5          # entraxe
VERITE = []      # (bloc, centre salle (x, y), z du rang, angle)


def boite(lo, hi):
    """Pavé (repère local) : sommets, faces vers l'extérieur."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    V = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], float)
    F = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                  [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]])
    return V, F


def subdiviser(V, F, pas):
    """Triangles coupés jusqu'à ce que leurs côtés fassent moins de pas (bruit réaliste)."""
    for _ in range(8):
        T = V[F]
        L = np.max(np.linalg.norm(T[:, [1, 2, 0]] - T, axis=2), 1)
        if L.max() <= pas:
            break
        grand = L > pas
        Fg = F[grand]
        n = len(V)
        M01 = (V[Fg[:, 0]] + V[Fg[:, 1]]) / 2
        M12 = (V[Fg[:, 1]] + V[Fg[:, 2]]) / 2
        M20 = (V[Fg[:, 2]] + V[Fg[:, 0]]) / 2
        k = len(Fg)
        V = np.concatenate([V, M01, M12, M20])
        a, b, c = Fg[:, 0], Fg[:, 1], Fg[:, 2]
        m01, m12, m20 = n + np.arange(k), n + k + np.arange(k), n + 2 * k + np.arange(k)
        Fn = np.concatenate([np.c_[a, m01, m20], np.c_[m01, b, m12], np.c_[m20, m12, c], np.c_[m01, m12, m20]])
        F = np.concatenate([F[~grand], Fn])
    return V, F


def siege_local(giron=0.8, E=E):
    """Siège dans son repère : X le long du rang (centre de la place), Y vers le dossier depuis
    le nez du rang, Z au-dessus du rang. La joue de droite (x = +E/2) est partagée."""
    gb = giron
    parts = [boite((E / 2 - 0.02, gb - 0.55, 0.0), (E / 2 + 0.02, gb - 0.05, 0.65)),   # joue / accoudoir
             boite((-0.21, gb - 0.50, 0.40), (0.21, gb - 0.12, 0.46)),                  # assise
             boite((-0.22, gb - 0.12, 0.45), (0.22, gb - 0.06, 0.86)),                  # dossier
             boite((-0.05, gb - 0.40, 0.0), (0.05, gb - 0.30, 0.40))]                   # pied central
    Vs, Fs, n = [], [], 0
    for V, F in parts:
        Vs.append(V)
        Fs.append(F + n)
        n += len(V)
    V, F = np.concatenate(Vs), np.concatenate(Fs)
    return subdiviser(V, F, 0.03)


def joue_bout(giron=0.8, E=E):
    """Joue de bout de rang (côté -X de la première place)."""
    return subdiviser(*boite((-E / 2 - 0.02, giron - 0.55, 0.0), (-E / 2 + 0.02, giron - 0.05, 0.65)), 0.03)


ECARTS = None    # écart par rang du gradin A (--variable), sinon E partout


def sieges(m, P, rangs, s0, s1, allee=None, quinconce=False, vides=(), nom="?"):
    o = P(0, 0, 0)
    u = P(1, 0, 0) - o
    v = P(0, 1, 0) - o
    for i, (ta, tb, z) in enumerate(rangs):
        E = ECARTS[i] if (ECARTS and nom == "A") else globals()["E"]
        Vs, Fs = siege_local(E=E)
        Vj, Fj = joue_bout(E=E)
        ph = E / 2 if (quinconce and i % 2) else 0.0
        c = s0 + 0.05 + E / 2 + ph
        prems = True
        while c + E / 2 <= s1 - 0.03:
            if allee and c + E / 2 > allee[0] - 0.05 and c - E / 2 < allee[1] + 0.05:
                c += E
                prems = True
                continue
            if (nom, i, round(c, 2)) in vides:
                c += E
                continue
            M = np.eye(4)
            M[:3, 0], M[:3, 1], M[:3, 3] = -v, u, o + ta * u + c * v + np.array([0, 0, z])
            for Vl, Fl in ([(Vs, Fs)] + ([(Vj, Fj)] if prems else [])):
                m.ajouter((np.c_[Vl, np.ones(len(Vl))] @ M.T)[:, :3], Fl)
            prems = False
            VERITE.append((nom, (o + ta * u + c * v)[:2].tolist(), z, M))
            c += E


def construire(bruit, trous):
    orig = synth_propre.sieges
    appels = iter([dict(nom="A", vides={("A", 3, 9.30), ("A", 3, 9.80), ("A", 6, 25.30)}),
                   dict(nom="C", quinconce=True)])

    def remplace(m, P, rangs, s0, s1, allee=None, **_):
        sieges(m, P, rangs, s0, s1, allee=allee, **next(appels))

    synth_propre.sieges = remplace
    try:
        return synth_propre.construire(bruit, trous)
    finally:
        synth_propre.sieges = orig


def points_fins(V, F, centre, rayon, dens, bruit, rng):
    """Points denses « scannés de près » autour du siège modèle (normales comprises)."""
    C = V[F].mean(1)
    sel = np.linalg.norm(C - centre, axis=1) < rayon
    P, N, _, _ = propre.echantillonner(V, F[sel], dens, 2_000_000, rng)
    return P + rng.normal(0, bruit, P.shape), N


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = args[0] if args else "/tmp/sieges/arene"
    rng = np.random.default_rng(3)
    global ECARTS
    if "--variable" in sys.argv:   # gradin A : 22 à 24 sièges selon le rang, répartis sur le rang
        ECARTS = [0.52, 0.48, 0.50, 0.53, 0.47, 0.51, 0.55, 0.49, 0.50, 0.46]
    VERITE.clear()
    t0 = time.time()
    V, F, ver = construire(0.004, 0)
    # trous : zones jamais photographiées (boules de 0,4 à 1,2 m) ; une face disparaît dès qu'un
    # de ses sommets est dans la boule (marches et sièges disparaissent ensemble, comme sur place)
    C = V[F].mean(1)
    garde = np.ones(len(F), bool)
    for _ in range(40):
        c = C[rng.integers(len(C))]
        r = rng.uniform(0.4, 1.2)
        garde &= ~(np.linalg.norm(V[F] - c, axis=2) < r).any(1)
    F = F[garde]
    print(f"arène : {len(F)} faces, {len(VERITE)} vrais sièges ({time.time() - t0:.0f} s)")
    W, H, D = ver["dims"]
    # siège modèle : gradin A, rang 3, place vers s = 14,3 m ; visée sur l'assise, 8 cm à côté du milieu
    nom, xy, z, M = [x for x in VERITE if x[0] == "A" and abs(x[2] - (1.0 + 2 * 0.4)) < 1e-6][12]
    graine = (M @ np.array([0.08, 0.5, 0.46, 1]))[:3]
    fins = None
    if "--sans-fins" not in sys.argv:
        Vv, Fv = construire(0.0, 0)[:2]          # mêmes sièges, sans bruit ni trou
        VERITE[:] = VERITE[:len(VERITE) // 2]
        fins = [points_fins(Vv, Fv, M[:3, 3] + np.array([0, 0, 0.4]), 1.2, 250_000, 0.002, rng)]
        print(f"points fins autour du siège modèle : {len(fins[0][0])}")
    cotes = []
    if "--cote" in sys.argv:   # entraxe au télémètre sur 10 places du rang 2 du gradin A
        p0 = np.array([7.0 + 0.8 + 0.4, 10.3, 1.4 + 0.5])
        cotes.append(dict(name="E1", kind="cote_entraxe", valeur_m=5.002,
                          ends=[dict(position=p0.tolist()), dict(position=(p0 + [0, 5, 0]).tolist())]))
    pc = config.load()["modele_propre"]
    pts_plan = None
    if "--plan" in sys.argv:   # plan DXF du lieu : un bloc « FAUTEUIL » inséré à chaque vrai siège
        import ezdxf
        from vcap import plan as planm
        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 4      # mm
        blk = doc.blocks.new("FAUTEUIL")
        blk.add_lwpolyline([(-230, 0), (230, 0), (230, 480), (-230, 480)], close=True)
        msp = doc.modelspace()
        msp.add_lwpolyline([(0, 0), (W * 1000, 0), (W * 1000, D * 1000), (0, D * 1000)], close=True)
        for nom, xy, z, M in VERITE:
            ang = np.degrees(np.arctan2(M[1, 1], M[0, 1])) - 90   # Y local (vers l'arrière) = u
            msp.add_blockref("FAUTEUIL", (xy[0] * 1000, xy[1] * 1000), dxfattribs=dict(rotation=ang, layer="SIEGES"))
        fdxf = os.path.join(out, "plan_sieges.dxf")
        os.makedirs(out, exist_ok=True)
        doc.saveas(fdxf)
        pp = config.load()["plan"]
        planm.lire_dxf(fdxf, pp)
        sg = planm.symboles_sieges(planm.lire_dxf.symboles, pc)
        pts_plan = np.concatenate([x["points"] for x in sg]) if sg else None
        print(f"plan DXF : {[(x['nom'], len(x['points']), round(x['taille_m'], 2)) for x in sg]}")
        if pts_plan is None or len(pts_plan) != len(VERITE):
            print("ÉCHEC lecture des sièges du plan")
            sys.exit(1)
    t0 = time.time()
    obj, res = propre.construire(V, F, dict(width=W, height=H, depth=D), pc, cotes=cotes,
                                 sieges=dict(graines=[graine.tolist()], fins=fins, plan=pts_plan))
    files = propre.exporter(obj, res, out)
    print("durée", round(time.time() - t0, 1), "s", files)
    sr = res["sieges"]
    print(json.dumps({k: v for k, v in sr.items() if k != "blocs"}, ensure_ascii=False, indent=1))
    ok = True
    # nombre et position des sièges par bloc
    vrais = {}
    for nom, xy, z, M in VERITE:
        vrais.setdefault(nom, []).append(np.r_[xy, z])
    for b in sr["blocs"]:
        print("bloc", b["nom"], {k: v for k, v in b.items() if k not in ("rangs", "nom")})
    for o in obj:
        if not o.get("instances"):
            continue
        g = o["nom"].split(" - ")[0]
        # bloc de vérité : celui dont les sièges sont les plus proches
        Q = np.array([M[:3, 3] for M in o["instances"]["T"]])
        best = None
        for nv, X in vrais.items():
            X = np.array(X)
            d = np.linalg.norm(Q[:, None, :] - X[None], axis=2)
            dm = d.min(1)
            if best is None or np.median(dm) < best[1]:
                best = (nv, np.median(dm), d)
        nv, _, d = best
        X = np.array(vrais[nv])
        dm = d.min(1)
        manques = int((d.min(0) > 0.1).sum())
        # sièges manqués parce que le gradin modélisé est plus court que le vrai (bout de rang
        # jamais photographié) : défaut du gradin, pas des sièges
        g_ = next(x for x in res["gradins"] if x["nom"] == g)
        v_ = np.array(g_["v"])
        hors = 0
        for q in np.nonzero(d.min(0) > 0.1)[0]:
            s_ = X[q, :2] @ v_
            rg = min(g_["rangs_detail"], key=lambda r: abs(r["z_m"] - X[q, 2]))
            if s_ - E / 2 < rg["s"][0] - 0.03 or s_ + E / 2 > rg["s"][1] + 0.03:
                hors += 1
        interieur = manques - hors
        faux = int((dm > 0.1).sum())
        p90 = float(np.percentile(dm[dm <= 0.1], 90)) if (dm <= 0.1).any() else float("nan")
        # tolérance : 1 % de sièges manqués (place prise pour vide au bord d'un trou du scan) ou
        # en trop (place vide dont il reste des morceaux)
        bon = interieur <= 0.01 * len(X) and faux <= 0.01 * len(X) and p90 < 0.02
        if os.environ.get("SIEGES_DETAIL"):
            for q in np.nonzero(d.min(0) > 0.1)[0]:
                print("   manqué", X[q].round(2))
            for q in np.nonzero(dm > 0.1)[0]:
                print("   en trop", Q[q].round(2))
        ok &= bon
        print(f"{g} (vrai {nv}) : {len(Q)} trouvés / {len(X)} vrais, {manques} manqués ({hors} hors du gradin modélisé), {faux} en trop, "
              f"position à 90 % : {100 * p90:.1f} cm -> {'conforme' if bon else 'ÉCART'}")
    if not any(b["nom"] for b in sr["blocs"] if b.get("sieges")):
        ok = False
    for b in sr["blocs"]:
        if b.get("sieges") == 0:
            print("sans sièges :", b["nom"], b.get("remarque"))
    md = sr["modeles"][0] if sr["modeles"] else None
    if md:
        e_ok = abs(md["entraxe_m"] - E) < 0.003
        ok &= e_ok
        print(f"entraxe {md['entraxe_m']} m ({md['entraxe_source']}) -> {'conforme' if e_ok else 'ÉCART'}")
        dims = md["dimensions_m"]
        print("siège modèle :", md["maillage"], md["faces"], "faces, dimensions", dims, "(vrai 0,54 × 0,50 × 0,86 ; découpé à ±E/2)")
        # écart du siège modèle au vrai siège (dans son repère)
        mo = next(o for o in obj if o["categorie"] == "siege_modele")
        Vt, Ft = siege_local()
        Vj, Fj = joue_bout()                     # joue gauche : celle du voisin, partagée
        Vt, Ft = np.concatenate([Vt, Vj]), np.concatenate([Ft, Fj + len(Vt)])
        Pt, _, _, _ = propre.echantillonner(Vt, Ft, 40000, 200000, rng)
        Pt = Pt[np.abs(Pt[:, 0]) <= E / 2]
        Pm, _, _, _ = propre.echantillonner(mo["V"], mo["F"], 40000, 200000, rng)
        from vcap.confiance import Voisins
        d1 = Voisins(Pt).query(Pm, 1)[0][:, 0]
        d2 = Voisins(Pm).query(Pt, 1)[0][:, 0]
        print(f"siège modèle -> vrai : médian {1000 * np.median(d1):.1f} mm, 90 % {1000 * np.percentile(d1, 90):.1f} mm ; "
              f"vrai couvert à 1 cm : {100 * np.mean(d2 < 0.01):.0f} %")
        g_ok = np.percentile(d1, 90) < (0.008 if fins else 0.02) and np.mean(d2 < 0.01) > (0.85 if fins else 0.6)
        ok &= bool(g_ok)
    else:
        ok = False
    print("volumes scan %", res["volumes_scan_pct"])
    print("RÉSULTAT :", "conforme" if ok else "ÉCART")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
