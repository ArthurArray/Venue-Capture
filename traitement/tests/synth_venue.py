"""Salle de synthèse photographiée selon le protocole de capture guidée.

Usage : python synth_venue.py <dossier_sortie>
Produit images/*.jpg + capture.json (ce que l'app iPhone écrirait),
et gt.json (vérité terrain, pour le test uniquement).

Variables d'environnement (facultatives) :
  SYNTH_VOLUMES=1 : gradins, pilier et régie dans la salle, photos supplémentaires du lieu
                    entier, maillage de vérité terrain gt_mesh.obj (repère salle).
  SYNTH_LIDAR=1   : profondeur simulée 256 x 192 (portée 5 m, bruit 1 %) comme le mode LiDAR
                    de l'app (<photo>_depth.f32).
  SYNTH_DENSE=1   : (avec SYNTH_VOLUMES) capture dense du lieu, comme les passes guidées de
                    l'app 0.4 : tours complets du pilier et de la régie à deux hauteurs, marche
                    le long des gradins, murs de face en marchant, sol vu de haut.
  SYNTH_LIMIT=n   : seulement les n premières photos.
  SYNTH_RES=LxH   : taille des photos (2000x1500 par défaut ; banc de la CI : 1600x1200).
  SYNTH_RAPIDE=1  : rendu rapide (2 échantillons, sans débruitage : la scène n'est faite que de
                    matériaux émissifs, le débruitage n'y apporte rien) ; environ 3 fois plus vite.
  SYNTH_UNI=1     : murs, mur du fond et plafond peints d'une couleur unie (grain très faible,
                    comme une peinture mate) : surfaces sans texture, cas difficile du banc.
  SYNTH_HASARD=n  : (avec SYNTH_VOLUMES) dimensions de la salle, gradin, pilier et régie tirés au
                    sort (graine n), plus une scène et une poutre : salle que personne n'a vue avant
                    l'essai, pour juger honnêtement un modèle dessiné par une IA.
"""
import json
import math
import os
import sys

import bpy
import cv2
import numpy as np
from mathutils import Matrix, Vector

W, H, D = 6.0, 3.0, 8.0
RES = tuple(int(v) for v in os.environ.get("SYNTH_RES", "2000x1500").split("x"))
VOLUMES = os.environ.get("SYNTH_VOLUMES") == "1"
DENSE = os.environ.get("SYNTH_DENSE") == "1"
LIDAR = os.environ.get("SYNTH_LIDAR") == "1"
UNI = os.environ.get("SYNTH_UNI") == "1"
# volumes : (x0, y0, z0, x1, y1, z1) ; gradin : rangs, giron, contremarche, y0, y1
PILIER, REGIE = (-2.1, 3.0, 0, -1.7, 3.4, H), (-1.0, 1.0, 0, 0.2, 1.8, 1.1)
GRADIN = (4, 0.5, 0.35, 1.8, 5.0)
SCENE = POUTRE = None
if os.environ.get("SYNTH_HASARD"):
    _r = np.random.default_rng(int(os.environ["SYNTH_HASARD"]))
    _u = lambda a, b: round(float(_r.uniform(a, b)), 3)  # noqa: E731
    W, H, D = _u(5.7, 6.5), _u(2.85, 3.5), _u(7.8, 8.6)
    _c, _e = (_u(-2.0, -1.8), _u(3.0, 3.4)), (_u(0.12, 0.25), _u(0.12, 0.25))
    PILIER = (_c[0] - _e[0], _c[1] - _e[1], 0, _c[0] + _e[0], _c[1] + _e[1], H)
    REGIE = (_u(-1.15, -0.85), _u(0.85, 1.1), 0, _u(0.05, 0.3), _u(1.65, 1.95), _u(0.8, 1.2))
    _n = int(_r.integers(3, 6))
    GRADIN = (_n, _u(1.6, 2.0) / _n, _u(0.22, 0.4), _u(1.6, 2.1), _u(4.6, 5.1))
    SCENE = (-W / 2, _u(5.5, 5.8), 0, _u(-1.5, -1.1), _u(6.5, 6.9), _u(0.3, 0.7))
    _y, _l = _u(3.6, 5.2), _u(0.15, 0.3)
    POUTRE = (-W / 2, _y, H - _u(0.2, 0.4), W / 2, _y + _l, H)
DEPTH_RES = (256, 192)
LENS, SENSOR = 24.0, 36.0
SQUARE, MARKER = 0.06, 0.045


# ---------------------------------------------------------------------------
# Matériaux procéduraux (coordonnées monde, émission pure)
# ---------------------------------------------------------------------------

def _emit_mat(name, build):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    col = build(nt, tc.outputs["Object"])
    nt.links.new(col, em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _noise(nt, vec, scale, detail=8.0):
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = scale
    n.inputs["Detail"].default_value = detail
    nt.links.new(vec, n.inputs["Vector"])
    return n


def _mix(nt, a, b, fac):
    m = nt.nodes.new("ShaderNodeMix")
    m.data_type = "RGBA"
    nt.links.new(fac, m.inputs["Factor"])
    if isinstance(a, tuple):
        m.inputs["A"].default_value = a
    else:
        nt.links.new(a, m.inputs["A"])
    if isinstance(b, tuple):
        m.inputs["B"].default_value = b
    else:
        nt.links.new(b, m.inputs["B"])
    return m.outputs["Result"]


def floor_color(nt, vec):
    # parquet : briques étroites + veinage
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.inputs["Scale"].default_value = 4.0
    br.inputs["Mortar Size"].default_value = 0.004
    br.inputs["Brick Width"].default_value = 1.2
    br.inputs["Row Height"].default_value = 0.18
    br.inputs["Color1"].default_value = (0.45, 0.25, 0.12, 1)
    br.inputs["Color2"].default_value = (0.30, 0.16, 0.07, 1)
    br.inputs["Mortar"].default_value = (0.05, 0.03, 0.02, 1)
    nt.links.new(vec, br.inputs["Vector"])
    n = _noise(nt, vec, 40.0)
    return _mix(nt, br.outputs["Color"], (0.12, 0.06, 0.03, 1), n.outputs["Fac"])


def _uni(nt, vec, color):
    # peinture mate : une couleur, un grain à peine visible (± 1,5 %)
    n = _noise(nt, vec, 80.0, 2.0)
    dark = tuple(c * 0.97 for c in color[:3]) + (1,)
    return _mix(nt, dark, color, n.outputs["Fac"])


def wall_color(nt, vec):
    if UNI:
        return _uni(nt, vec, (0.78, 0.76, 0.72, 1))
    n1 = _noise(nt, vec, 6.0)
    n2 = _noise(nt, vec, 60.0)
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = 9.0
    nt.links.new(vec, vor.inputs["Vector"])
    base = _mix(nt, (0.75, 0.72, 0.65, 1), (0.35, 0.45, 0.55, 1), n1.outputs["Fac"])
    base = _mix(nt, base, vor.outputs["Color"], n2.outputs["Fac"])
    return base


def ceiling_color(nt, vec):
    if UNI:
        return _uni(nt, vec, (0.85, 0.85, 0.84, 1))
    chk = nt.nodes.new("ShaderNodeTexChecker")
    chk.inputs["Scale"].default_value = 3.3
    chk.inputs["Color1"].default_value = (0.85, 0.85, 0.82, 1)
    chk.inputs["Color2"].default_value = (0.55, 0.55, 0.6, 1)
    nt.links.new(vec, chk.inputs["Vector"])
    n = _noise(nt, vec, 30.0)
    return _mix(nt, chk.outputs["Color"], (0.2, 0.2, 0.25, 1), n.outputs["Fac"])


def back_color(nt, vec):
    if UNI:
        return _uni(nt, vec, (0.30, 0.30, 0.33, 1))
    n = _noise(nt, vec, 3.0)
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = 2.0
    wave.inputs["Distortion"].default_value = 6.0
    wave.inputs["Detail"].default_value = 6.0
    nt.links.new(vec, wave.inputs["Vector"])
    return _mix(nt, (0.6, 0.2, 0.2, 1), (0.9, 0.8, 0.4, 1),
                _mix(nt, n.outputs["Color"], wave.outputs["Color"], n.outputs["Fac"]))


# ---------------------------------------------------------------------------
# Construction de la salle
# ---------------------------------------------------------------------------

def _plane(name, origin, u, v, mat, n=1):
    o, u, v = Vector(origin), Vector(u), Vector(v)
    verts, faces = [], []
    for j in range(n + 1):
        for i in range(n + 1):
            verts.append(o + u * (i / n) + v * (j / n))
    for j in range(n):
        for i in range(n):
            a = j * (n + 1) + i
            faces.append((a, a + 1, a + n + 2, a + n + 1))
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(x) for x in verts], [], faces)
    uv = me.uv_layers.new(name="UV")
    for poly in me.polygons:
        for li in poly.loop_indices:
            vi = me.loops[li].vertex_index
            uv.data[li].uv = ((vi % (n + 1)) / n, (vi // (n + 1)) / n)
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def volume_color(nt, vec):
    n1 = _noise(nt, vec, 4.0)
    n2 = _noise(nt, vec, 35.0)
    base = _mix(nt, (0.2, 0.35, 0.25, 1), (0.8, 0.6, 0.3, 1), n1.outputs["Fac"])
    return _mix(nt, base, (0.05, 0.05, 0.08, 1), n2.outputs["Fac"])


def seat_color(nt, vec):
    n1 = _noise(nt, vec, 8.0)
    n2 = _noise(nt, vec, 50.0)
    base = _mix(nt, (0.55, 0.08, 0.1, 1), (0.85, 0.3, 0.2, 1), n1.outputs["Fac"])
    return _mix(nt, base, (0.1, 0.02, 0.02, 1), n2.outputs["Fac"])


def steel_color(nt, vec):
    n1 = _noise(nt, vec, 12.0)
    n2 = _noise(nt, vec, 90.0)
    base = _mix(nt, (0.15, 0.15, 0.17, 1), (0.6, 0.6, 0.62, 1), n1.outputs["Fac"])
    return _mix(nt, base, (0.9, 0.85, 0.3, 1), n2.outputs["Fac"])


def _box(name, lo, hi, mat):
    """Pavé (x0, y0, z0) - (x1, y1, z1), coordonnées salle."""
    bpy.ops.mesh.primitive_cube_add(size=1)
    ob = bpy.context.active_object
    ob.name = name
    ob.scale = [h - l for l, h in zip(lo, hi)]
    ob.location = [(l + h) / 2 for l, h in zip(lo, hi)]
    ob.data.materials.append(mat)
    return ob


def build_volumes():
    """Gradins (4 marches le long du mur droit), pilier, régie."""
    mat = _emit_mat("volumes", volume_color)
    w2 = W / 2
    n, giron, haut, y0, y1 = GRADIN
    for k in range(n):
        _box(f"gradin_{k}", (w2 - giron * (n - k), y0, 0), (w2, y1, haut * (k + 1)), mat)
    for nom, b in (("pilier", PILIER), ("regie", REGIE), ("scene", SCENE), ("poutre", POUTRE)):
        if b:
            _box(nom, b[:3], b[3:], mat)
    if not DENSE:
        return
    # salle « complète » (SYNTH_DENSE) : sièges sur les gradins, scène, accroches au plafond
    seat = _emit_mat("sieges", seat_color)
    for k in range(4):
        x0 = w2 - 2.0 + 0.5 * k
        z0 = 0.35 * (k + 1)
        for j, y in enumerate(np.arange(2.0, 4.9, 0.55)):
            _box(f"siege_{k}_{j}", (x0 + 0.05, y, z0), (x0 + 0.40, y + 0.45, z0 + 0.42), seat)
            _box(f"dossier_{k}_{j}", (x0 + 0.40, y, z0 + 0.42), (x0 + 0.47, y + 0.45, z0 + 0.85), seat)
    _box("scene", (-W / 2, 5.4, 0), (-0.8, 6.4, 0.6), mat)
    _box("nez_de_scene", (-0.8, 5.4, 0), (-0.75, 6.4, 0.6), seat)
    steel = _emit_mat("acier", steel_color)
    # deux IPN 200 en travers de la salle (semelles 100 x 12, âme 8 mm)
    for i, y in enumerate((3.0, 5.6)):
        _box(f"ipn_{i}_haut", (-w2, y - 0.05, H - 0.012), (w2, y + 0.05, H), steel)
        _box(f"ipn_{i}_ame", (-w2, y - 0.004, H - 0.188), (w2, y + 0.004, H - 0.012), steel)
        _box(f"ipn_{i}_bas", (-w2, y - 0.05, H - 0.2), (w2, y + 0.05, H - 0.188), steel)
    # pont échelle (truss) dans l'axe, accroché sous les IPN : deux tubes et des barreaux
    zt = H - 0.45
    for i, x in enumerate((-0.15, 0.15)):
        _box(f"truss_tube_{i}", (x - 0.025, 1.2, zt), (x + 0.025, 7.0, zt + 0.05), steel)
    for j, y in enumerate(np.arange(1.25, 7.0, 0.5)):
        _box(f"truss_barreau_{j}", (-0.15, y - 0.015, zt + 0.01), (0.15, y + 0.015, zt + 0.04), steel)
    for i, y in enumerate((3.0, 5.6)):
        _box(f"elingue_{i}", (-0.01, y - 0.01, zt + 0.05), (0.01, y + 0.01, H - 0.2), steel)
    # enceinte suspendue
    _box("enceinte", (1.3, 6.0, H - 0.9), (1.7, 6.4, H - 0.3), seat)


def export_gt_mesh(path):
    """Maillage de vérité terrain (sans les mires), repère salle, Z haut."""
    import bmesh
    verts, faces, names = [], [], []
    for ob in bpy.context.scene.objects:
        if ob.type != "MESH" or ob.name.startswith("charuco"):
            continue
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        bm.transform(ob.matrix_world)
        bmesh.ops.triangulate(bm, faces=bm.faces)
        base = len(verts)
        verts += [tuple(v.co) for v in bm.verts]
        faces += [tuple(base + v.index for v in f.verts) for f in bm.faces]
        names += [ob.name] * len(bm.faces)
        bm.free()
    with open(path, "w") as f:
        f.writelines("v %.5f %.5f %.5f\n" % v for v in verts)
        f.writelines("f %d %d %d\n" % tuple(i + 1 for i in t) for t in faces)
    # objet de chaque face : zones fines de la mesure de fidélité (sièges, scène, accroches…)
    with open(os.path.splitext(path)[0] + "_objets.json", "w") as f:
        json.dump(names, f)


def lidar_depth(cam_obj, path):
    """Profondeur le long de l'axe optique (comme ARKit sceneDepth), 0 au-delà de 5 m."""
    sc = bpy.context.scene
    dg = bpy.context.evaluated_depsgraph_get()
    w, h = DEPTH_RES
    M = cam_obj.matrix_world
    R = M.to_3x3()
    o = M.translation
    f = LENS / SENSOR * w
    rng = np.random.default_rng(abs(hash(path)) % 2**32)
    out = np.zeros((h, w), np.float32)
    fwd = R @ Vector((0, 0, -1))
    for j in range(h):
        for i in range(w):
            d = R @ Vector(((i + 0.5 - w / 2) / f, -(j + 0.5 - h / 2) / f, -1)).normalized()
            hit, loc, *_ = sc.ray_cast(dg, o, d)
            if hit:
                z = (loc - o).dot(fwd)
                if z < 5.0:
                    out[j, i] = z * (1 + 0.01 * rng.normal())
    out.tofile(path)


def charuco_image(path, first_id):
    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
    board = cv2.aruco.CharucoBoard((5, 7), SQUARE, MARKER, d, np.arange(first_id, first_id + 17))
    img = board.generateImage((1000, 1400), marginSize=0)
    img = cv2.copyMakeBorder(img, 100, 100, 100, 100, cv2.BORDER_CONSTANT, value=255)
    cv2.imwrite(path, img)
    return 1200 / 1000 * 5 * SQUARE, 1600 / 1400 * 7 * SQUARE  # taille avec marge


def build_venue(depth, workdir, boards=True):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 4
    sc.cycles.device = "CPU"
    if os.environ.get("SYNTH_RAPIDE") == "1":
        sc.cycles.samples = 2
        sc.cycles.use_denoising = False
    sc.view_settings.view_transform = "Standard"
    sc.render.resolution_x, sc.render.resolution_y = RES
    sc.render.resolution_percentage = 100
    w2 = W / 2
    _plane("sol", (-w2, 0, 0), (W, 0, 0), (0, depth, 0), _emit_mat("sol", floor_color))
    _plane("plafond", (-w2, 0, H), (0, depth, 0), (W, 0, 0), _emit_mat("plafond", ceiling_color))
    wm = _emit_mat("murs", wall_color)
    _plane("mur_gauche", (-w2, 0, 0), (0, depth, 0), (0, 0, H), wm)
    _plane("mur_droit", (w2, 0, 0), (0, 0, H), (0, depth, 0), wm)
    _plane("mur_fond", (-w2, depth, 0), (W, 0, 0), (0, 0, H), _emit_mat("fond", back_color))
    _plane("mur_entree", (w2, 0, 0), (-W, 0, 0), (0, 0, H), wm)
    if boards:
        for k, (bx, first) in enumerate(((-1.5, 0), (1.5, 17))):
            p = os.path.join(workdir, f"charuco_{k}.png")
            bw, bh = charuco_image(p, first)
            mat = bpy.data.materials.new(f"charuco_{k}")
            mat.use_nodes = True
            nt = mat.node_tree
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            em = nt.nodes.new("ShaderNodeEmission")
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.image = bpy.data.images.load(p)
            tex.interpolation = "Closest"
            nt.links.new(tex.outputs["Color"], em.inputs["Color"])
            nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
            em.inputs["Strength"].default_value = 0.9
            _plane(f"charuco_{k}", (bx - bw / 2, 4.5 - bh / 2, 0.002), (bw, 0, 0), (0, bh, 0), mat)
    if VOLUMES:
        build_volumes()
    return sc


# ---------------------------------------------------------------------------
# Plan de prise de vue (les 4 passes)
# ---------------------------------------------------------------------------

def shot_plan():
    r = math.radians
    shots = []
    # passe 2 : photo maîtresse
    shots.append(dict(role="hero", loc=(0.3, 0.8, 1.6), rot=(r(87), 0, r(-3))))
    # passe 3 : bandes à prolonger, de face
    for i, x in enumerate((-2.4, -1.6, -0.8, 0.0, 0.8, 1.6, 2.4)):
        shots.append(dict(role="band", surface="sol", loc=(x, 7.2, 1.4), rot=(0, 0, r(4 * (i % 3 - 1)))))
        shots.append(dict(role="band", surface="plafond", loc=(x, 7.2, 1.6), rot=(r(180), 0, r(4 * (i % 3 - 1)))))
    for y in (6.4, 7.1):
        for z in (0.8, 2.2):
            shots.append(dict(role="band", surface="mur_gauche", loc=(-1.6, y, z), rot=(r(90), 0, r(90))))
            shots.append(dict(role="band", surface="mur_droit", loc=(1.6, y, z), rot=(r(90), 0, r(-90))))
    for x in (-2.1, -0.7, 0.7, 2.1):
        for z in (0.8, 2.2):
            shots.append(dict(role="band", surface="mur_fond", loc=(x, 6.4, z), rot=(r(90), 0, 0)))
    # passe 4 : liaison (marche du sweet spot vers le fond, regards variés)
    k = 0
    for y in np.arange(1.2, 6.3, 0.6):
        for yaw, pitch in ((0, 85), (30, 70), (-30, 70), (55, 100), (-55, 100)):
            x = 0.3 * math.sin(k)
            shots.append(dict(role="link", loc=(x, float(y), 1.55), rot=(r(pitch), 0, r(yaw))))
            k += 1
    # vues obliques sur les bandes (relient bandes et vue d'ensemble)
    for x in (-2.0, 0.0, 2.0):
        shots.append(dict(role="link", loc=(x, 5.8, 1.6), rot=(r(45), 0, 0)))
        shots.append(dict(role="link", loc=(x, 5.8, 1.5), rot=(r(130), 0, 0)))
    # demi-tour : mur d'entrée
    for x in (-1.5, 0.0, 1.5):
        for yaw in (160, 180, 200):
            shots.append(dict(role="link", surface="mur_entree", loc=(x, 4.0, 1.6), rot=(r(88), 0, r(yaw))))
    for y in (2.5, 3.2):
        for yaw in (150, 180, 210):
            shots.append(dict(role="link", loc=(0.0, y, 1.6), rot=(r(80), 0, r(yaw))))
    # étape « Échelle » de l'app : chaque mire de près, sous trois angles
    for bx in (-1.5, 1.5):
        for dy, tilt in ((-0.6, 25), (0.0, 0), (0.6, -25)):
            shots.append(dict(role="link", loc=(bx, 4.5 + dy, 1.3), rot=(r(tilt), 0, r(10))))
    if VOLUMES:
        # passe « lieu entier » : murs latéraux et volumes, pas de 0,7 m (parallaxe ~15°)
        for y in np.arange(0.6, 6.0, 0.7):
            for yaw, pitch in ((90, 75), (90, 100), (-90, 75), (-90, 100)):
                shots.append(dict(role="link", loc=(0.0, float(y), 1.6), rot=(r(pitch), 0, r(yaw))))
        # tour du pilier et de la régie
        for cx, cy, rad in ((-1.9, 3.2, 1.3), (-0.4, 1.4, 1.6)):
            for a in range(0, 360, 45):
                x, y = cx + rad * math.cos(r(a)), cy + rad * math.sin(r(a))
                if abs(x) > W / 2 - 0.3 or not 0.3 < y < D - 0.3:
                    continue
                shots.append(dict(role="link", loc=(x, y, 1.5),
                                  rot=(r(70), 0, r(a + 90))))
    if VOLUMES and DENSE:
        shots += dense_shots()
        if os.environ.get("SYNTH_CRABE") == "1":
            shots += crab_ceiling_shots()
    return shots


def crab_ceiling_shots():
    """Plafond et accroches en marchant de côté (en crabe) : la visée reste perpendiculaire
    au déplacement, ce qui donne la parallaxe dont la stéréo a besoin. En avançant dans
    l'axe de visée (passe « plafond » de dense_shots), les paires sont rejetées."""
    r = math.radians
    out = []
    for x, yaw in ((-1.2, 90), (-1.2, -90), (0.6, -90)):
        for y in np.arange(0.8, 7.3, 0.6):
            if _free(x, float(y)):
                out.append(dict(role="link", loc=(x, float(y), 1.6), rot=(r(145), 0, r(yaw))))
    return out


def _free(x, y):
    """Position de prise de vue hors des volumes et à 30 cm des murs."""
    if abs(x) > W / 2 - 0.3 or not 0.3 < y < D - 0.3:
        return False
    for x0, x1, y0, y1 in ((W / 2 - 2.0, W / 2, 1.8, 5.0), (-2.1, -1.7, 3.0, 3.4), (-1.0, 0.2, 1.0, 1.8),
                           (-W / 2, -0.75, 5.4, 6.4)):
        if x0 - 0.25 < x < x1 + 0.25 and y0 - 0.25 < y < y1 + 0.25:
            return False
    return True


def dense_shots():
    """Passes guidées « Tour d'objet » et « Marche dans la salle » (app 0.4)."""
    r = math.radians
    out = []
    # tour d'objet : 24 vues (15°) à deux hauteurs, visée vers l'axe de l'objet
    for cx, cy, rad, rings in ((-1.9, 3.2, 1.0, ((1.0, 85), (2.1, 60))),
                               (-0.4, 1.4, 1.4, ((1.6, 60), (1.0, 75)))):
        for h, pitch in rings:
            for a in range(0, 360, 15):
                x, y = cx + rad * math.cos(r(a)), cy + rad * math.sin(r(a))
                if _free(x, y):
                    out.append(dict(role="link", loc=(x, y, h), rot=(r(pitch), 0, r(a + 90))))
    # gradins : marche parallèle, de face et en biais, puis leurs deux extrémités
    for y in np.arange(1.4, 5.5, 0.4):
        for x, pitch in ((0.6, 65), (-0.6, 80)):
            out.append(dict(role="link", loc=(x, float(y), 1.7), rot=(r(pitch), 0, r(-90))))
    for y, yaw in ((1.2, -40), (1.2, -70), (5.6, -110), (5.6, -140)):
        out.append(dict(role="link", loc=(1.0, y, 1.6), rot=(r(70), 0, r(yaw))))
    # murs de face en marchant (mur gauche, mur d'entrée), pas de 0,6 m
    for y in np.arange(0.8, 7.5, 0.6):
        if _free(-1.0, float(y)):
            out.append(dict(role="link", loc=(-1.0, float(y), 1.6), rot=(r(90), 0, r(90))))
    for x in np.arange(-2.4, 2.5, 0.6):
        if _free(float(x), 2.2):
            out.append(dict(role="link", loc=(float(x), 2.2, 1.6), rot=(r(90), 0, r(180))))
    # scène : face avant en marchant, plateau vu de biais
    for x in np.arange(-2.6, -0.7, 0.5):
        out.append(dict(role="link", loc=(float(x), 4.4, 1.6), rot=(r(70), 0, 0)))
    for y, yaw in ((5.9, 90), (4.9, 50), (6.9, 130)):
        out.append(dict(role="link", loc=(0.3, y, 1.7), rot=(r(65), 0, r(yaw))))
    # plafond et accroches : marche en regardant vers le haut (55° au-dessus de l'horizon),
    # le long de l'axe et de part et d'autre, deux directions
    for x in (-1.2, 0.6):
        for y in np.arange(0.8, 7.3, 0.6):
            if _free(x, float(y)):
                out.append(dict(role="link", loc=(x, float(y), 1.6), rot=(r(145), 0, r(0 if x < 0 else 180))))
    # sol vu de haut : grille, visée à 50° vers le bas, quatre directions
    k = 0
    for x in (-1.5, 0.0, 1.5):
        for y in np.arange(0.8, 7.0, 1.2):
            if _free(x, float(y)):
                out.append(dict(role="link", loc=(x, float(y), 1.7), rot=(r(40), 0, r(90 * (k % 4)))))
                k += 1
    return out


def gravity_cam(cam_obj):
    """Gravité dans le repère caméra COLMAP (x droite, y bas, z avant), comme l'IMU."""
    R_bw = cam_obj.matrix_world.to_3x3()
    R_wc = R_bw @ Matrix.Diagonal((1, -1, -1))
    g = R_wc.transposed() @ Vector((0, 0, -1))
    return [g.x, g.y, g.z]


def main(out):
    img_dir = os.path.join(out, "images")
    os.makedirs(img_dir, exist_ok=True)
    sc = build_venue(D, out)
    if os.environ.get("SYNTH_GT_ONLY") == "1":
        # vérité terrain seule (pas de rendu), pour un dossier déjà rendu
        export_gt_mesh(os.path.join(out, "gt_mesh.obj"))
        return
    cam = bpy.data.cameras.new("cam")
    cam.lens, cam.sensor_width, cam.sensor_fit = LENS, SENSOR, "HORIZONTAL"
    co = bpy.data.objects.new("cam", cam)
    sc.collection.objects.link(co)
    sc.camera = co
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 94
    entries, gt = [], []
    shots = shot_plan()
    limit = int(os.environ.get("SYNTH_LIMIT", "0")) or len(shots)
    shots = shots[:limit]
    for i, s in enumerate(shots):
        name = f"img_{i:03d}.jpg"
        co.location = s["loc"]
        co.rotation_euler = s["rot"]
        bpy.context.view_layer.update()
        # bandes photographiées avec une autre exposition : teste le raccord colorimétrique
        sc.view_settings.exposure = -0.35 if s["role"] == "band" else 0.0
        path = os.path.join(img_dir, name)
        if not os.path.exists(path):
            sc.render.filepath = path
            bpy.ops.render.render(write_still=True)
        e = dict(file=name, role=s["role"], gravity_cam=gravity_cam(co))
        if LIDAR:
            dn = name[:-4] + "_depth.f32"
            if not os.path.exists(os.path.join(img_dir, dn)):
                lidar_depth(co, os.path.join(img_dir, dn))
            e["depth"], e["depth_size"] = dn, list(DEPTH_RES)
        if "surface" in s:
            e["surface"] = s["surface"]
        entries.append(e)
        gt.append(dict(file=name, matrix_world=[list(r) for r in co.matrix_world]))
        print(f"[synth] {i + 1}/{len(shots)} {name} {s['role']}", flush=True)
    capture = dict(
        format="vcap-capture", version=1, device="synthetique",
        led_wall="mur_fond",
        scale=dict(charuco=dict(squares=[5, 7], square_m=SQUARE, marker_m=MARKER,
                                dictionary="DICT_5X5_100", boards=[0, 17]),
                   tapes=[]),
        images=entries,
    )
    with open(os.path.join(out, "capture.json"), "w") as f:
        json.dump(capture, f, indent=1)
    if VOLUMES:
        export_gt_mesh(os.path.join(out, "gt_mesh.obj"))
    with open(os.path.join(out, "gt.json"), "w") as f:
        json.dump(dict(W=W, H=H, D=D, lens=LENS, sensor=SENSOR, res=RES, shots=gt), f)


if __name__ == "__main__":
    main(sys.argv[1])
