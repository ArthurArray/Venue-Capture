"""Endroits cachés derrière un obstacle (app iPhone 0.17.0), rejoués sur l'arène de synthèse.

    python tests/simu_app_obstacles.py [dossier de travail]     (Python 3.11 avec bpy 4.5, et swiftc)

Compile le vrai fichier Sources/AR/Obstacles.swift et lui donne ce que l'app connaîtrait : les
cubes dont au moins deux points sont vus par une photo (lancer de rayons sur l'arène de
synth_arene.py), et la pose des photos. Contrôle :
- scan de la PR 24 (170 photos, personne derrière l'écran LED) : l'arrière de l'écran est
  proposé, même si l'écran noir n'a donné aucun point AR ;
- après les 60 photos prises derrière : il est marqué « fait » ;
- aucun endroit proposé sous les gradins, ni sur le terrain dégagé.
Simplifications : pas de dérive du suivi, matière connue dès qu'une photo la voit.
"""
import json
import math
import os
import re
import subprocess
import sys
import tempfile

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(os.path.dirname(ICI))
sys.path.insert(0, ICI)
import bpy  # noqa: E402
import numpy as np  # noqa: E402
import synth_arene as A  # noqa: E402
import synth_venue as sv  # noqa: E402
from mathutils import Euler, Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

REG = os.path.join(RACINE, "Resources", "capture_defaults.json")
VOX, PORTEE = 0.25, 15.0

SIMD = """
import Foundation
public struct simd_float4x4 {
    public var columns: (SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>)
    public init(columns: (SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>)) { self.columns = columns }
    public var inverse: simd_float4x4 {      // pose rigide
        let (a, b, c, t) = columns
        func d(_ u: SIMD4<Float>, _ v: SIMD4<Float>) -> Float { u.x * v.x + u.y * v.y + u.z * v.z }
        return simd_float4x4(columns: (SIMD4(a.x, b.x, c.x, 0), SIMD4(a.y, b.y, c.y, 0), SIMD4(a.z, b.z, c.z, 0),
                                       SIMD4(-d(a, t), -d(b, t), -d(c, t), 1)))
    }
    public static func * (m: simd_float4x4, v: SIMD4<Float>) -> SIMD4<Float> {
        let (a, b, c, t) = m.columns
        return a * v.x + b * v.y + c * v.z + t * v.w
    }
}
public func simd_dot<V: SIMD>(_ a: V, _ b: V) -> Float where V.Scalar == Float { (a * b).sum() }
public func simd_length<V: SIMD>(_ a: V) -> Float where V.Scalar == Float { (a * a).sum().squareRoot() }
public func simd_normalize<V: SIMD>(_ a: V) -> V where V.Scalar == Float { a / simd_length(a) }
"""


def compiler(d):
    """Le vrai Obstacles.swift, avec les réglages du vrai Settings.swift."""
    with open(os.path.join(RACINE, "Sources", "Model", "Settings.swift"), encoding="utf-8") as f:
        bloc = re.search(r"    struct Obstacles: Codable \{.*?\n    \}\n", f.read(), re.S).group(0)
    with open(os.path.join(ICI, "simu_app_obstacles.swift"), encoding="utf-8") as f:
        banc = f.read().replace("/*OBSTACLES*/", bloc)
    for nom, txt in (("simd.swift", SIMD), ("banc.swift", banc)):
        with open(os.path.join(d, nom), "w", encoding="utf-8") as f:
            f.write(txt)
    sc = os.environ.get("SWIFTC", "swiftc")
    subprocess.run([sc, "-O", "-parse-as-library", "-emit-module", "-emit-object", "-module-name", "simd",
                    "simd.swift", "-o", "simd.o"], cwd=d, check=True)
    subprocess.run([sc, "-O", "-parse-as-library", "-I", d, "banc.swift",
                    os.path.join(RACINE, "Sources", "AR", "Obstacles.swift"), "simd.o", "-o", "banc"], cwd=d, check=True)


def points_ar(d):
    """Points tirés sur l'arène, et photos qui voient chacun."""
    A.construire(d)
    V, F, N = [], [], []
    for ob in bpy.context.scene.objects:
        if ob.type != "MESH" or ob.name.startswith("charuco"):
            continue
        me = ob.data
        me.calc_loop_triangles()
        b = len(V)
        V += [tuple(ob.matrix_world @ v.co) for v in me.vertices]
        t = [tuple(b + i for i in x.vertices) for x in me.loop_triangles]
        F += t
        N += [ob.name] * len(t)
    bvh = BVHTree.FromPolygons(V, F)
    T = np.array(V)[np.array(F)]
    a = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1) / 2
    rng = np.random.default_rng(5)
    n = int(a.sum() * 25)
    f = rng.choice(len(T), n, p=a / a.sum())
    r = rng.random((n, 2))
    r = np.where(r.sum(1, keepdims=True) > 1, 1 - r, r)
    P = T[f, 0] + r[:, :1] * (T[f, 1] - T[f, 0]) + r[:, 1:] * (T[f, 2] - T[f, 0])
    lots = dict(reference=A.prises(), **A.passes())
    vues, foc = {}, sv.LENS / sv.SENSOR * 2
    for nom in ("reference", "loin", "moyenne", "derriere"):
        vu, poses = np.zeros(n, bool), []
        for loc, cap, inc in lots[nom]:
            c = np.array(loc, float)
            R = np.array(Euler((math.radians(90 + inc), 0, math.radians(cap))).to_matrix())
            poses.append((R, c))
            X = P - c
            dist = np.linalg.norm(X, axis=1)
            Y = X @ R
            z = -Y[:, 2]
            ok = (dist < PORTEE) & (z > 0.3) & (abs(Y[:, 0] * foc) < z) & (abs(Y[:, 1] * foc) < z * 0.75) & ~vu
            for i in np.flatnonzero(ok):
                q = bvh.ray_cast(Vector(c), Vector(X[i] / dist[i]), dist[i] + 0.01)
                vu[i] = q[0] is None or q[3] > dist[i] - 0.02
        vues[nom] = (vu, poses)
    return P, np.array(N)[f], vues, foc


def ar(v):
    """Repère de l'arène (Z haut) vers repère AR (Y haut)."""
    return [float(v[0]), float(v[2]), float(-v[1])]


def entree(P, noms, vues, lots, foc, chemin, sans=()):
    vu = np.logical_or.reduce([vues[x][0] for x in lots]) & ~np.isin(noms, list(sans))
    k, n = np.unique(np.floor(P[vu] / VOX).astype(int), axis=0, return_counts=True)
    poses = [p for x in lots for p in vues[x][1]]
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(dict(sol=0.0, plafond=A.H, voxel=VOX, charpente=2.5, fx=foc / 2 * 4032, w=4032, h=3024,
                       cubes=[ar(c) for c in (k[n >= 2] + 0.5) * VOX],
                       cams=[sum((ar(R[:, i]) for i in range(3)), []) + ar(c) for R, c in poses]), f)
    return chemin


def main(d):
    compiler(d)
    P, noms, vues, foc = points_ar(d)
    ok = True

    def essai(titre, etapes, **kw):
        fs = [entree(P, noms, vues, x, foc, os.path.join(d, f"e{i}.json"), **kw) for i, x in enumerate(etapes)]
        p = subprocess.run([os.path.join(d, "banc"), REG, *fs], capture_output=True, text=True, check=True)
        print(f"\n{titre} (calcul : {', '.join(p.stderr.split(chr(10))[:-1])})")
        out = []
        for lots, ligne in zip(etapes, p.stdout.splitlines()):
            zs = json.loads(ligne)
            print("  " + " + ".join(lots))
            for z in zs:
                c = np.array(z["carres"])
                z["x"], z["y"], z["z"] = c[:, 0], -c[:, 2], c[:, 1]
                print(f"    {z['etat']:9s} {z['surface_m2']:5.1f} m2, milieu ({z['x'].mean():.1f}, {z['y'].mean():.1f}), sol {z['z'].mean():.1f} m, "
                      f"photos {z['photos']}/{z['photos_voulues']}")
            out.append(zs)
        return out

    def controle(nom, vrai):
        nonlocal ok
        ok &= bool(vrai)
        print(f"  {'OK  ' if vrai else 'NON '} {nom}")

    def ecran(zs):
        return [z for z in zs if abs(z["x"].mean()) < 5 and z["y"].mean() > A.LED[4]]

    def dessous(z):          # part des carrés à l'intérieur des tribunes, sous les marches
        x = abs(z["x"])
        haut = np.where(x < 15.8, 0.35 * np.ceil((x - 10.2) / 0.7), 3.4)
        return float(np.mean((x > 10.2) & (abs(z["y"] - A.YC) < 13.5) & (z["z"] < haut - 0.6)))

    for titre, sans in (("Scan de la PR 24", ()), ("Le même, écran noir sans aucun point AR", ("mur_led",))):
        a, b = essai(titre, [["reference"], ["reference", "derriere"]], sans=sans)
        controle("l'arrière de l'écran est proposé", any(z["etat"] == "a_faire" for z in ecran(a)))
        controle("il est fait après les 60 photos prises derrière", ecran(b) and all(z["etat"] == "fait" for z in ecran(b)))
        controle("rien sous les gradins ni au milieu du terrain", all(
            dessous(z) < 0.3 and not (abs(z["x"].mean()) < 9 and abs(z["y"].mean() - A.YC) < 14) for z in a + b))
    for titre, etapes in (("De loin, puis à distance moyenne", [["loin"], ["loin", "moyenne"]]),):
        a, b = essai(titre, etapes)
        controle("rien sous les gradins ni au milieu du terrain", all(
            dessous(z) < 0.3 and not (abs(z["x"].mean()) < 9 and abs(z["y"].mean() - A.YC) < 14) for z in a + b))
    print("\nCONFORME" if ok else "\nNON CONFORME")
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) > 1:
        os.makedirs(sys.argv[1], exist_ok=True)
        sys.exit(main(os.path.abspath(sys.argv[1])))
    with tempfile.TemporaryDirectory() as t:
        sys.exit(main(t))
