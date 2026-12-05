"""Salle de synthèse photographiée selon le protocole de capture guidée.

Usage : python synth_venue.py <dossier_sortie>
Produit images/*.jpg + capture.json (ce que l'app iPhone écrirait),
et gt.json (vérité terrain, pour le test uniquement).

Variables d'environnement (facultatives) :
  SYNTH_VOLUMES=1 : gradins, pilier et régie dans la salle, photos supplémentaires du lieu
                    entier, maillage de vérité terrain gt_mesh.obj (repère salle).
  SYNTH_LIDAR=1   : profondeur simulée 256 x 192 (portée 5 m, bruit 1 %) comme le mode LiDAR
                    de l'app (<photo>_depth.f32).
  SYNTH_LIMIT=n   : seulement les n premières photos.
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
RES = (2000, 1500)
VOLUMES = os.environ.get("SYNTH_VOLUMES") == "1"
LIDAR = os.environ.get("SYNTH_LIDAR") == "1"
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


def wall_color(nt, vec):
    n1 = _noise(nt, vec, 6.0)
    n2 = _noise(nt, vec, 60.0)
    vor = nt.nodes.new("ShaderNodeTexVoronoi")
    vor.inputs["Scale"].default_value = 9.0
    nt.links.new(vec, vor.inputs["Vector"])
    base = _mix(nt, (0.75, 0.72, 0.65, 1), (0.35, 0.45, 0.55, 1), n1.outputs["Fac"])
    base = _mix(nt, base, vor.outputs["Color"], n2.outputs["Fac"])
    return base


def ceiling_color(nt, vec):
    chk = nt.nodes.new("ShaderNodeTexChecker")
    chk.inputs["Scale"].default_value = 3.3
    chk.inputs["Color1"].default_value = (0.85, 0.85, 0.82, 1)
    chk.inputs["Color2"].default_value = (0.55, 0.55, 0.6, 1)
    nt.links.new(vec, chk.inputs["Vector"])
    n = _noise(nt, vec, 30.0)
    return _mix(nt, chk.outputs["Color"], (0.2, 0.2, 0.25, 1), n.outputs["Fac"])


def back_color(nt, vec):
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
    for k in range(4):
        _box(f"gradin_{k}", (w2 - 2.0 + 0.5 * k, 1.8, 0), (w2, 5.0, 0.35 * (k + 1)), mat)
    _box("pilier", (-2.1, 3.0, 0), (-1.7, 3.4, H), mat)
    _box("regie", (-1.0, 1.0, 0), (0.2, 1.8, 1.1), mat)


def export_gt_mesh(path):
    """Maillage de vérité terrain (sans les mires), repère salle, Z haut."""
    import bmesh
    verts, faces = [], []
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
        bm.free()
    with open(path, "w") as f:
        f.writelines("v %.5f %.5f %.5f\n" % v for v in verts)
        f.writelines("f %d %d %d\n" % tuple(i + 1 for i in t) for t in faces)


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
    return shots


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
        format="ledcap-capture", version=1, device="synthetique",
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
