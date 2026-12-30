"""Arène de synthèse photographiée, inspirée de l'Espace 3000 (Hyères).

Terrain de basket 28 × 15 m sur parquet, tribunes télescopiques en bas et fixes au-dessus d'une
coursive, charpente en lamellé-collé, deux paniers mobiles, mur LED éteint au-dessus d'une scène
et barrières grillagées le long du terrain. Les cotes exactes du vrai lieu ne sont pas publiques :
seuls le programme (2 niveaux, 2 500 à 2 800 places, scène modulable) et le terrain le sont, le
reste est plausible. Les matières sont peu texturées (béton, bois clair, noir), comme en vrai.

    python tests/synth_arene.py <dossier>        (Python 3.11 avec bpy 4.5)

Écrit images/, capture.json (poses AR bruitées comme l'app), gt_mesh.obj, gt_mesh_objets.json et
gt_points.npy (points de la vérité vus par au moins 2 photos : x, y, z). SYNTH_LIDAR=1 ajoute la
profondeur simulée de l'iPhone (portée 5 m) ; SYNTH_RES et SYNTH_RAPIDE comme synth_venue.py.
ARENE_PASSES=1 ajoute un scan en trois passes (loin, moyenne et derrière l'écran, très près) ;
capture.json note la passe de chaque photo, pour essayer chaque combinaison.
"""
import json
import math
import os
import sys
import tempfile

os.environ.setdefault("SYNTH_RES", "1600x1200")
os.environ.setdefault("SYNTH_RAPIDE", "1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bpy  # noqa: E402
import numpy as np  # noqa: E402
import synth_venue as sv  # noqa: E402
from mathutils import Vector  # noqa: E402

W, D, H = 40.0, 44.0, 12.0
YC = 21.0                                    # milieu du terrain
LED = (-4.0, 39.0, 2.2, 4.0, 39.15, 6.7)     # 8 × 4,5 m
SCENE = (-7.0, 38.0, 0.0, 7.0, 43.0, 1.1)


def matiere(nom, c1, c2, echelle, briques=None):
    """Couleur presque unie (grain léger), assombrie selon l'orientation de la face."""
    def build(nt, vec):
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        base = sv._mix(nt, (*c1, 1), (*c2, 1), sv._noise(nt, geo.outputs["Position"], echelle, 4.0).outputs["Fac"])
        # usure : traces, coulures et poussière à toutes les tailles, comme dans un vrai gymnase
        for ech, bas in ((0.9, 0.72), (6.0, 0.80), (38.0, 0.84)):
            u = nt.nodes.new("ShaderNodeMapRange")
            u.inputs["From Min"].default_value, u.inputs["From Max"].default_value = 0.35, 0.65
            u.inputs["To Min"].default_value, u.inputs["To Max"].default_value = bas, 1.0
            nt.links.new(sv._noise(nt, geo.outputs["Position"], ech, 6.0).outputs["Fac"], u.inputs["Value"])
            base = _fois(nt, base, u.outputs["Result"])
        if briques:
            br = nt.nodes.new("ShaderNodeTexBrick")
            br.inputs["Scale"].default_value = 1.0
            br.inputs["Brick Width"].default_value, br.inputs["Row Height"].default_value = briques[:2]
            br.inputs["Mortar Size"].default_value = briques[2]
            br.offset = briques[3]
            br.inputs["Color1"].default_value = (1, 1, 1, 1)
            br.inputs["Color2"].default_value = (0.86, 0.86, 0.86, 1)
            br.inputs["Mortar"].default_value = (0.45, 0.45, 0.45, 1)
            if len(briques) > 4:             # plan vertical : x, z
                sep, com = nt.nodes.new("ShaderNodeSeparateXYZ"), nt.nodes.new("ShaderNodeCombineXYZ")
                nt.links.new(geo.outputs["Position"], sep.inputs[0])
                nt.links.new(sep.outputs["X"], com.inputs["X"])
                nt.links.new(sep.outputs["Z"], com.inputs["Y"])
                nt.links.new(com.outputs[0], br.inputs["Vector"])
            else:
                nt.links.new(geo.outputs["Position"], br.inputs["Vector"])
            base = _fois(nt, base, br.outputs["Color"])
        dot = nt.nodes.new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        nt.links.new(geo.outputs["Normal"], dot.inputs[0])
        dot.inputs[1].default_value = Vector((0.45, 0.25, 0.86)).normalized()
        m = nt.nodes.new("ShaderNodeMapRange")
        m.inputs["From Min"].default_value, m.inputs["From Max"].default_value = -1, 1
        m.inputs["To Min"].default_value, m.inputs["To Max"].default_value = 0.45, 1.0
        nt.links.new(dot.outputs["Value"], m.inputs["Value"])
        return _fois(nt, base, m.outputs["Result"])
    return sv._emit_mat(nom, build)


def _fois(nt, a, b):
    m = nt.nodes.new("ShaderNodeVectorMath")
    m.operation = "MULTIPLY"
    nt.links.new(a, m.inputs[0])
    nt.links.new(b, m.inputs[1])
    return m.outputs["Vector"]


class Tas:
    """Beaucoup de pavés dans un seul objet (sièges, fils de grillage)."""

    def __init__(self):
        self.V, self.F = [], []

    def pave(self, lo, hi):
        x0, y0, z0 = lo
        x1, y1, z1 = hi
        self.prisme([(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                     (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)])

    def prisme(self, S):
        b = len(self.V)
        self.V += S
        self.F += [tuple(b + i for i in f) for f in
                   ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))]

    def poser(self, nom, mat):
        me = bpy.data.meshes.new(nom)
        me.from_pydata(self.V, [], self.F)
        me.materials.append(mat)
        ob = bpy.data.objects.new(nom, me)
        bpy.context.scene.collection.objects.link(ob)
        return ob


def paves(nom, mat, *L):
    t = Tas()
    for b in L:
        t.pave(b[:3], b[3:])
    return t.poser(nom, mat)


def panneaux(dossier):
    """Panneaux de partenaires, issues et affiches sur les murs : ce qui permet de se repérer."""
    import cv2
    rng = np.random.default_rng(3000)
    mots = ("HYERES", "BASKET", "SORTIE", "VAR", "ARENA", "CLUB", "SPORT", "BUVETTE", "TRIBUNE", "ACCES", "VESTIAIRE", "SECOURS")
    x1 = W / 2 - 0.02
    L = [((s * x1, y + 1.6 * (1 + s), 7.6), (0, -3.2 * s, 0)) for s in (-1, 1) for y in (3, 9, 15, 21, 27, 33, 39)]
    L += [((x + 3.2, 0.02, z), (-3.2, 0, 0)) for z in (2.0, 6.5) for x in (-17, -11, -5, 1, 7, 13)]
    L += [((x, D - 0.02, 7.6), (3.2, 0, 0)) for x in (-17, -11, -5, 1, 7, 13)]
    L += [((x, D - 0.02, 2.0), (3.2, 0, 0)) for x in (-17, -11, 8, 14)]
    for k, (o, u) in enumerate(L):
        f = os.path.join(dossier, f"panneau_{k:02d}.png")
        if not os.path.exists(f):
            c = [int(v) for v in rng.integers(30, 230, 3)]
            im = np.full((320, 1024, 3), c, np.uint8)
            enc = (255, 255, 255) if sum(c) < 380 else (20, 20, 20)
            for _ in range(9):
                cv2.circle(im, [int(v) for v in rng.integers(0, 1024, 2) * (1, 0.3)], int(rng.integers(12, 70)),
                           [int(v) for v in rng.integers(0, 255, 3)], -1)
            cv2.putText(im, f"{mots[k % len(mots)]} {rng.integers(10, 99)}", (30, 210), 0, 4.2, enc, 18, cv2.LINE_AA)
            cv2.imwrite(f, im)
        sv._plane(f"panneau_{k:02d}", o, u, (0, 0, 1.0), image(f"panneau_{k:02d}", f, "Linear"))


def image(nom, fichier, lissage):
    mat = bpy.data.materials.new(nom)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    o, em, tex = (nt.nodes.new(n) for n in ("ShaderNodeOutputMaterial", "ShaderNodeEmission", "ShaderNodeTexImage"))
    tex.image, tex.interpolation = bpy.data.images.load(fichier), lissage
    nt.links.new(tex.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], o.inputs["Surface"])
    em.inputs["Strength"].default_value = 0.9
    return mat


def construire(dossier):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device, sc.cycles.samples, sc.cycles.use_denoising = "CPU", 3, False
    sc.view_settings.view_transform = "Standard"
    sc.render.resolution_x, sc.render.resolution_y = sv.RES
    parquet = matiere("parquet", (0.62, 0.42, 0.24), (0.50, 0.32, 0.17), 14, (1.8, 0.12, 0.004, 0.4))
    beton = matiere("beton", (0.52, 0.52, 0.50), (0.42, 0.42, 0.41), 5)
    mur = matiere("mur", (0.80, 0.79, 0.76), (0.74, 0.73, 0.70), 3)
    toit = matiere("toit", (0.70, 0.71, 0.72), (0.62, 0.63, 0.64), 4, (3.0, 1.0, 0.012, 0.0))
    lamelle = matiere("lamelle", (0.66, 0.45, 0.26), (0.50, 0.32, 0.17), 9)
    siege = matiere("siege", (0.72, 0.53, 0.33), (0.58, 0.40, 0.23), 12)
    noir = matiere("noir", (0.05, 0.05, 0.055), (0.03, 0.03, 0.035), 8)
    led = matiere("led", (0.055, 0.055, 0.06), (0.045, 0.045, 0.05), 30, (0.5, 0.5, 0.006, 0.0, True))
    acier = matiere("acier", (0.60, 0.61, 0.62), (0.42, 0.43, 0.44), 20)
    bleu = matiere("bleu", (0.08, 0.16, 0.42), (0.06, 0.12, 0.33), 10)
    blanc = matiere("blanc", (0.88, 0.88, 0.88), (0.82, 0.82, 0.82), 10)
    rouge = matiere("rouge", (0.75, 0.16, 0.06), (0.65, 0.12, 0.05), 10)
    x1 = W / 2
    e = 0.2
    paves("sol", beton, (-x1, 0, -e, x1, D, 0))
    paves("parquet", parquet, (-9.0, YC - 15.5, 0, 9.0, YC + 15.5, 0.03))
    paves("murs", mur, (-x1 - e, 0, 0, -x1, D, H), (x1, 0, 0, x1 + e, D, H), (-x1, -e, 0, x1, 0, H), (-x1, D, 0, x1, D + e, H))
    paves("toit", toit, (-x1, 0, H, x1, D, H + e))
    # lignes du terrain (5 cm)
    L = [(-7.5, YC - 14, 7.5, YC - 13.95), (-7.5, YC + 13.95, 7.5, YC + 14), (-7.5, YC - 14, -7.45, YC + 14),
         (7.45, YC - 14, 7.5, YC + 14), (-7.5, YC - 0.025, 7.5, YC + 0.025)]
    for s in (-1, 1):
        a, b = sorted((YC + s * 14, YC + s * 8.2))
        L += [(-2.45, a, -2.40, b), (2.40, a, 2.45, b), (-2.45, YC + s * 8.2 - 0.025, 2.45, YC + s * 8.2 + 0.025)]
    lignes = [(x0, y0, 0.0305, x, y, 0.0315) for x0, y0, x, y in L]
    paves("lignes", blanc, *lignes)
    rond = Tas()
    for k in range(48):
        a, b = 2 * math.pi * k / 48, 2 * math.pi * (k + 1) / 48
        q = [(r * math.cos(t), YC + r * math.sin(t)) for r, t in ((1.775, a), (1.825, a), (1.825, b), (1.775, b))]
        rond.prisme([(*p, 0.0305) for p in q] + [(*p, 0.0315) for p in q])
    rond.poser("rond", blanc)
    # tribunes : 8 rangs télescopiques, coursive à 3,4 m, 5 rangs fixes
    marches, assises, dalles, hautes = [], Tas(), [], []
    for s in (-1, 1):
        def bloc(xa, xb, y0, y1, z0, z1, s=s):
            a, b = sorted((s * xa, s * xb))
            return (a, y0, z0, b, y1, z1)
        y0, y1 = YC - 14, YC + 14
        for k in range(8):
            z = 0.35 * (k + 1)
            marches.append(bloc(10.2 + 0.7 * k, 15.8, y0, y1, z - 0.35 if k else 0.0, z))
            for y in np.arange(y0 + 0.1, y1 - 0.4, 0.5):
                if min(abs(y - YC + 5 + 0.25), abs(y - YC - 5 + 0.25)) < 0.75:      # deux escaliers
                    continue
                xa = 10.2 + 0.7 * k
                assises.pave(*np.split(np.array(bloc(xa + 0.28, xa + 0.66, y, y + 0.45, z + 0.38, z + 0.42)), 2))
                assises.pave(*np.split(np.array(bloc(xa + 0.62, xa + 0.66, y, y + 0.45, z + 0.42, z + 0.80)), 2))
        dalles.append(bloc(15.8, x1, y0, y1, 0.0, 3.4))
        for k in range(3):
            xa, z = 17.6 + 0.8 * k, 3.4 + 0.42 * (k + 1)
            hautes.append(bloc(xa, x1, y0, y1, z - 0.42, z))
            for y in np.arange(y0 + 0.1, y1 - 0.4, 0.5):
                if abs(y - YC + 0.25) < 0.75:
                    continue
                assises.pave(*np.split(np.array(bloc(xa + 0.34, xa + 0.74, y, y + 0.45, z + 0.38, z + 0.42)), 2))
                assises.pave(*np.split(np.array(bloc(xa + 0.70, xa + 0.74, y, y + 0.45, z + 0.42, z + 0.80)), 2))
    paves("gradins_bas", noir if False else beton, *marches)
    paves("coursives", beton, *dalles)
    paves("gradins_hauts", beton, *hautes)
    V = [tuple(float(c) for c in v) for v in assises.V]
    assises.V = V
    assises.poser("sieges", siege)
    # garde-corps de coursive : lisses et poteaux
    gc = []
    for s in (-1, 1):
        x = s * 15.85
        gc += [(x - 0.02, YC - 14, 3.4 + z, x + 0.02, YC + 14, 3.44 + z) for z in (0.5, 1.0)]
        gc += [(x - 0.02, y - 0.02, 3.4, x + 0.02, y + 0.02, 4.44) for y in np.arange(YC - 14 + 0.02, YC + 14.01, 2.0)]
    paves("garde_corps", acier, *gc)
    # charpente : arbalétriers en deux pentes douces et pannes
    arb = Tas()
    for y in np.arange(4.0, D, 6.0):
        for s in (-1, 1):
            q = [(0, y - 0.11), (s * x1, y - 0.11), (s * x1, y + 0.11), (0, y + 0.11)]
            q = q if s > 0 else [q[1], q[0], q[3], q[2]]
            bas = [H - 0.9 if abs(p[0]) < 1 else H - 2.2 for p in q]
            arb.prisme([(*p, z) for p, z in zip(q, bas)] + [(*p, H) for p in q])
    arb.poser("charpente", lamelle)
    paves("pannes", lamelle, *[(x - 0.06, 0, H - 0.25, x + 0.06, D, H) for x in (-15, -10, -5, 5, 10, 15)])
    # scène, mur LED et ses deux mâts
    paves("scene", noir, SCENE)
    paves("mur_led", led, LED)
    paves("mats_led", acier, *[(x - 0.15, 39.2, 1.1, x + 0.15, 39.5, 7.2) for x in (-3.0, 3.0)], (-4.2, 39.2, 7.0, 4.2, 39.5, 7.3))
    # paniers mobiles : socle, bras incliné, planche, arceau
    for n, s in (("sud", -1), ("nord", 1)):
        yb = YC + s * 14                       # ligne de fond ; planche à 1,20 m à l'intérieur
        a, b = sorted((yb + s * 0.9, yb + s * 3.0))
        paves(f"panier_{n}_socle", bleu, (-0.75, a, 0.03, 0.75, b, 0.95))
        t = Tas()
        p0, p1 = np.array([yb + s * 1.6, 0.9]), np.array([yb - s * 1.0, 3.5])
        for x in (-0.25, 0.25):
            d = (p1 - p0) / np.linalg.norm(p1 - p0)
            m = np.array([-d[1], d[0]]) * 0.08
            c = [p0 - m, p1 - m, p1 + m, p0 + m]
            if s < 0:
                c = c[::-1]
            t.prisme([(x - 0.08, *map(float, k)) for k in c] + [(x + 0.08, *map(float, k)) for k in c])
        t.poser(f"panier_{n}_bras", bleu)
        yp = yb - s * 1.2
        paves(f"panier_{n}_planche", blanc, (-0.9, min(yp, yp + s * 0.05), 2.9, 0.9, max(yp, yp + s * 0.05), 3.95))
        yr = yp - s * 0.02
        paves(f"panier_{n}_cible", noir, *[(x0, min(yr, yp), z0, x, max(yr, yp) , z) for x0, z0, x, z in
              ((-0.295, 3.05, 0.295, 3.10), (-0.295, 3.45, 0.295, 3.50), (-0.295, 3.05, -0.245, 3.5), (0.245, 3.05, 0.295, 3.5))])
        t = Tas()
        for k in range(24):
            u, v = 2 * math.pi * k / 24, 2 * math.pi * (k + 1) / 24
            q = [(r * math.cos(w), yp - s * 0.375 + r * math.sin(w)) for r, w in ((0.225, u), (0.245, u), (0.245, v), (0.225, v))]
            t.prisme([(*p, 3.04) for p in q] + [(*p, 3.06) for p in q])
        t.pave((-0.05, min(yp, yp - s * 0.15), 3.03), (0.05, max(yp, yp - s * 0.15), 3.06))
        t.poser(f"panier_{n}_arceau", rouge)
    # barrières grillagées : panneaux de 2,5 × 1,1 m, maille 5 × 20 cm, fil de 5 mm
    cadre, fils = Tas(), Tas()
    for s in (-1, 1):
        x = s * 9.4
        for y in np.arange(YC - 13.75, YC + 11.3, 2.6):
            if abs(y + 1.25 - YC) < 1.4:       # passage au milieu
                continue
            y2 = y + 2.5
            for z in (0.08, 1.07):
                cadre.pave((x - 0.015, y, z), (x + 0.015, y2, z + 0.03))
            for yy in (y, y2 - 0.03):
                cadre.pave((x - 0.015, yy, 0.0), (x + 0.015, yy + 0.03, 1.1))
                cadre.pave((x - 0.3, yy, 0.0), (x + 0.3, yy + 0.03, 0.03))
            for yy in np.arange(y + 0.08, y2 - 0.04, 0.05):
                fils.pave((x - 0.0025, yy, 0.1), (x + 0.0025, yy + 0.005, 1.08))
            for z in np.arange(0.28, 1.0, 0.2):
                fils.pave((x - 0.0025, y, z), (x + 0.0025, y2, z + 0.005))
    cadre.V = [tuple(float(c) for c in v) for v in cadre.V]
    fils.V = [tuple(float(c) for c in v) for v in fils.V]
    cadre.poser("barrieres_cadre", acier)
    fils.poser("barrieres_grillage", acier)
    # mires d'échelle au sol
    for k, (bx, by, first) in enumerate(((-1.2, YC - 3, 0), (1.2, YC - 3, 17))):
        p = os.path.join(tempfile.mkdtemp(), f"charuco_{k}.png")  # à part : plusieurs rendus à la fois
        bw, bh = sv.charuco_image(p, first)
        sv._plane(f"charuco_{k}", (bx - bw / 2, by - bh / 2, 0.034), (bw, 0, 0), (0, bh, 0), image(f"charuco_{k}", p, "Closest"))
    panneaux(dossier)
    return sc


def prises():
    """Tours guidés de l'app en lieu complexe : (position, cap en degrés, inclinaison)."""
    P = []
    # mires, de près
    for a in range(0, 360, 60):
        x, y = 1.8 * math.cos(math.radians(a)), YC - 3 + 1.8 * math.sin(math.radians(a))
        P.append(((x, y, 1.6), a + 90, -45))
    # tour du terrain en crabe, face aux tribunes, à deux inclinaisons
    for s in (-1, 1):
        for k, y in enumerate(np.arange(YC - 13, YC + 13.1, 1.5)):
            P.append(((s * 3.5, y, 1.6), -90 * s, 6))
            P.append(((s * 5.5, y + 1.0, 1.6), -90 * s + (18 if k % 2 else -18), 28 if k % 2 else -8))
    # petits côtés : scène et mur LED au nord, mur d'entrée au sud
    for x in np.arange(-6, 6.1, 2.0):
        P.append(((x, YC + 9.0, 1.6), 0, 10))
        P.append(((x, YC + 4.0, 1.6), 0, 18))
        P.append(((x, YC - 9.5, 1.6), 180, 10))
    for x in (-8, -5, 5, 8):
        P.append(((x, 36.8, 1.6), -20 if x > 0 else 20, 12))
        P.append(((x, 5.0, 1.6), 160 if x < 0 else 200, 15))
    # tour complet au centre, vers la charpente
    for a in range(0, 360, 30):
        P.append(((2.0 * math.cos(math.radians(a)), YC + 2.0 * math.sin(math.radians(a)), 1.7), a - 90, 35))
    # coursives : face à la salle, et le long
    for s in (-1, 1):
        for y in np.arange(YC - 12, YC + 12.1, 3.0):
            P.append(((s * 16.6, y, 5.0), 90 * s, -10))
        P.append(((s * 16.6, YC - 13, 5.0), 0, -5))
        P.append(((s * 16.6, YC + 13, 5.0), 180, -5))
    # tour des paniers
    for s in (-1, 1):
        yb = YC + s * 13.5
        for a in range(0, 360, 45):
            x, y = 3.6 * math.cos(math.radians(a)), yb + 3.6 * math.sin(math.radians(a))
            if y < SCENE[1] - 0.4:
                P.append(((x, y, 1.6), a + 90, 12))
    # le long des barrières, de près
    for s in (-1, 1):
        for y in np.arange(YC - 12, YC + 12.1, 4.0):
            P.append(((s * 7.4, y, 1.4), -90 * s, -12))
    return P


def passes():
    """Scan en trois passes, {passe: [(position, cap, inclinaison)]}. « derriere » est la part de
    la distance moyenne prise derrière le mur LED (sur la scène, puis en revenant par les côtés)."""
    loin, moyenne, derriere, pres = [], [], [], []
    mires = prises()[:6]
    # LOIN : chaque tribune depuis le bord opposé du terrain, les bouts, puis la charpente
    loin += mires
    for s in (-1, 1):
        for k, y in enumerate(np.arange(8.0, 34.1, 2.0)):
            loin.append(((s * 8.4, y, 1.6), 90 * s, 8 if k % 2 else 24))
    for x in np.arange(-6, 6.1, 3.0):
        loin.append(((x, 9.5, 1.6), 0, 10))
        loin.append(((x, 32.5, 1.6), 180, 10))
    for a in range(0, 360, 30):
        loin.append(((2.0 * math.cos(math.radians(a)), YC + 2.0 * math.sin(math.radians(a)), 1.7), a - 90, 35))
    for sx in (-1, 1):
        for y, base in ((3.0, 0), (36.5, 180)):
            for d in (15, 40, 65):
                loin.append(((sx * 8.6, y, 1.6), base + (sx * d if base == 0 else -sx * d), 10))
    # DISTANCE MOYENNE (3 à 6 m) : en crabe devant chaque surface
    for s in (-1, 1):
        for k, y in enumerate(np.arange(8.0, 34.1, 1.5)):
            moyenne.append(((s * 6.5, y, 1.6), -90 * s, 0 if k % 2 else 18))
        for k, y in enumerate(np.arange(8.0, 34.1, 2.0)):          # coursive : mur, puis salle
            moyenne.append(((s * 16.4, y, 5.0), -90 * s, 5 if k % 2 else 35))
            moyenne.append(((s * 16.6, y, 5.0), 90 * s, -22 if k % 2 else 12))
        for x in np.arange(9.0, 18.6, 2.3):                        # murs du fond et bouts de tribune
            moyenne += [((s * x, 39.3, 1.6), 0, 8), ((s * x, 39.0, 1.6), 0, 34), ((s * x, 39.6, 1.6), 180, 6)]
            moyenne.append(((s * x, 2.8, 1.6), 0, 6))
        for y in (1.5, 3.5, 5.5, 36.5, 39.0, 41.5):                # murs de côté, aux deux bouts
            moyenne += [((s * 15.6, y, 1.6), -90 * s, 6), ((s * 15.2, y, 1.6), -90 * s, 36)]
        for y in (36.8, 38.8, 40.8, 42.8):                         # côtés de la scène
            moyenne.append(((s * 10.5, y, 1.6), 90 * s, 10))
    for k, x in enumerate(np.arange(-18, 18.1, 2.0)):              # mur d'entrée
        moyenne += [((x, 4.6 if abs(x) > 1.6 else 3.4, 1.6), 180, 6), ((x + 0.6, 4.4 if abs(x + 0.6) > 1.6 else 3.4, 1.6), 180, 34)]
    for x in np.arange(-6, 6.1, 1.5):                              # scène et mur LED de face
        moyenne.append(((x, 34.2, 1.6), 0, 12))
    # DERRIÈRE le mur LED : le mur du fond, le dos de l'écran, et le raccord par les deux côtés
    for x in np.arange(-6.3, 6.4, 1.4):
        derriere += [((x, 40.2, 2.7), 0, 4), ((x, 40.0, 2.7), 0, 36), ((x, 42.7, 2.7), 180, 0), ((x, 42.8, 2.7), 180, 30)]
    for s in (-1, 1):
        for x, y, z, c in ((8.2, 36.9, 1.6, 20), (8.2, 38.2, 1.6, 35), (8.2, 39.6, 1.6, 55), (8.0, 41.0, 1.6, 75),
                           (6.6, 40.2, 2.7, 60), (6.6, 41.2, 2.7, 90), (6.6, 42.4, 2.7, 125), (8.2, 43.4, 1.6, 110)):
            derriere.append(((s * x, y, z), s * c, 6))
        derriere += [((s * x, 43.5, 1.6), s * 90, 4) for x in (6.0, 3.0)]
    # TRÈS PRÈS (1 à 2 m) : barrières, paniers, un bloc de sièges, bas de l'écran
    for s in (-1, 1):
        for y in np.arange(7.8, 34.3, 1.0):
            pres.append(((s * 8.1, y, 1.2), -90 * s, -22))
        for z, inc in ((1.6, 22), (2.4, 8)):
            yb = YC + s * 14.0
            for a in range(0, 360, 30):
                x, y = 2.1 * math.cos(math.radians(a)), yb + 2.1 * math.sin(math.radians(a))
                if y < SCENE[1] - 0.4:
                    pres.append(((x, y, z), a + 90, inc))
    for k in range(4):                                             # un bloc de tribune, rang par rang
        xa, z = 10.2 + 1.4 * k, 0.35 * (2 * k + 1)
        pres += [((xa + 0.1, y, z + 1.45), -90, -32) for y in np.arange(17.4, 24.7, 0.9)]
    for x in np.arange(-4.5, 4.6, 1.0):
        pres.append(((x, 37.2 if abs(x) > 1.2 else 35.0, 1.6), 0, 28))
    # TRÈS PRÈS, bien reliée : on s'approche par étapes (4,4 m, 2,4 m, 1,3 m), pas serré, visée
    # presque à l'horizontale pour garder le fond de la salle ; côté droit seulement (témoin : gauche)
    approche = [((5.0, y, 1.6), -90, -4) for y in np.arange(8.0, 34.1, 1.5)]
    approche += [((7.0, y, 1.5), -90, -8) for y in np.arange(8.0, 34.1, 0.8)]
    approche += [((8.1, y, 1.4), -90, -12) for y in np.arange(8.0, 34.1, 0.5)]
    for xa, z in ((10.3, 0.35), (12.4, 1.4)):
        approche += [((xa, y, z + 1.6), -90, -12) for y in np.arange(17.4, 24.7, 0.45)]
    return dict(loin=loin, moyenne=moyenne, derriere=derriere, pres=pres, approche=approche)


def points_vus(cams, n=400_000):
    """Points de la vérité vus par au moins 2 photos."""
    sc = bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    rng = np.random.default_rng(0)
    T = []
    for ob in sc.objects:
        if ob.type != "MESH" or ob.name.startswith("charuco"):
            continue
        me = ob.data
        me.calc_loop_triangles()
        v = np.array([ob.matrix_world @ x.co for x in me.vertices])
        T.append(v[np.array([t.vertices[:] for t in me.loop_triangles])])
    T = np.concatenate(T)
    a = np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    f = rng.choice(len(T), n, p=a / a.sum())
    r = rng.random((n, 2))
    r = np.where(r.sum(1, keepdims=True) > 1, 1 - r, r)
    P = T[f, 0] + r[:, :1] * (T[f, 1] - T[f, 0]) + r[:, 1:] * (T[f, 2] - T[f, 0])
    vu = np.zeros(n, int)
    foc = sv.LENS / sv.SENSOR * 2
    asp = sv.RES[1] / sv.RES[0]
    for M in cams:
        C = M[:3, 3]
        X = (P - C) @ M[:3, :3]
        z = -X[:, 2]
        ok = (z > 0.3) & (vu < 2) & (np.abs(X[:, 0] * foc) < z) & (np.abs(X[:, 1] * foc) < z * asp)
        for i in np.flatnonzero(ok):
            d = P[i] - C
            L = float(np.linalg.norm(d))
            hit, loc, *_ = sc.ray_cast(dg, Vector(C), Vector(d / L))
            vu[i] += (not hit) or (loc - Vector(C)).length > L - 0.004 * max(1.0, L / 5)
    return P[vu >= 2]


def main(out):
    img = os.path.join(out, "images")
    os.makedirs(img, exist_ok=True)
    sc = construire(out)
    cam = bpy.data.cameras.new("cam")
    cam.lens, cam.sensor_width, cam.sensor_fit = sv.LENS, sv.SENSOR, "HORIZONTAL"
    co = bpy.data.objects.new("cam", cam)
    sc.collection.objects.link(co)
    sc.camera = co
    sc.render.image_settings.file_format, sc.render.image_settings.quality = "JPEG", 94
    # ARENE_PASSES=1 : trois passes en plus des tours habituels ; chaque photo porte sa passe
    lots = dict(reference=prises(), **(passes() if os.environ.get("ARENE_PASSES") == "1" else {}))
    P = [(nom, *p) for nom, L in lots.items() for p in L]
    seule = os.environ.get("ARENE_SEULES")
    entries, gt, cams = [], [], []
    for i, (passe, loc, cap, inc) in enumerate(P):
        nom = f"img_{i:03d}.jpg"
        co.location = [float(v) for v in loc]
        co.rotation_euler = (math.radians(90 + inc), 0, math.radians(cap))
        bpy.context.view_layer.update()
        cams.append(np.array(co.matrix_world))
        f = os.path.join(img, nom)
        if not os.path.exists(f) and (not seule or str(i) in seule.split(",")):
            sc.render.filepath = f
            bpy.ops.render.render(write_still=True)
        e = dict(file=nom, role="link", passe=passe, gravity_cam=sv.gravity_cam(co))
        if os.environ.get("SYNTH_LIDAR") == "1":
            dn = nom[:-4] + "_depth.f32"
            if not os.path.exists(os.path.join(img, dn)):
                sv.lidar_depth(co, os.path.join(img, dn))
            e["depth"], e["depth_size"] = dn, list(sv.DEPTH_RES)
        entries.append(e)
        gt.append(dict(file=nom, matrix_world=cams[-1].tolist()))
    with open(os.path.join(out, "capture.json"), "w") as f:
        json.dump(dict(format="vcap-capture", version=1, device="synthetique", lieu=dict(type="complexe"),
                       scale=dict(charuco=dict(squares=[5, 7], square_m=sv.SQUARE, marker_m=sv.MARKER,
                                               dictionary="DICT_5X5_100", boards=[0, 17]), tapes=[]), images=entries), f, indent=1)
    with open(os.path.join(out, "gt.json"), "w") as f:
        json.dump(dict(W=W, H=H, D=D, lens=sv.LENS, sensor=sv.SENSOR, res=sv.RES, shots=gt), f)
    if not seule:
        sv.export_gt_mesh(os.path.join(out, "gt_mesh.obj"))
        np.save(os.path.join(out, "gt_points.npy"), points_vus(cams).astype(np.float32))
    print(f"[synth] {len(P)} photos")


if __name__ == "__main__":
    main(sys.argv[1])
