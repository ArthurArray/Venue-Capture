# SPDX-License-Identifier: GPL-3.0-or-later
"""Géométrie : maillages en grille, projection caméra, calcul hors-axe.

Convention (repère local de la salle, en mètres) :
  X = largeur (centrée sur 0), Y = profondeur (0 = mur d'entrée, D = mur du fond),
  Z = hauteur (0 = sol). Le spectateur regarde vers +Y.
"""

import math

import bpy
from mathutils import Matrix, Vector


# ---------------------------------------------------------------------------
# Collections et objets
# ---------------------------------------------------------------------------

COLL_ROOT = "LED Wall"
COLL_REAL = "LED - Salle réelle"
COLL_EXT = "LED - Extension"
COLL_LED = "LED - Mur et caméras"


def get_collection(name, parent=None):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
    parent = parent or bpy.context.scene.collection
    if coll.name not in parent.children:
        parent.children.link(coll)
    return coll


def addon_collections(scene):
    root = get_collection(COLL_ROOT, scene.collection)
    return {
        "root": root,
        "real": get_collection(COLL_REAL, root),
        "ext": get_collection(COLL_EXT, root),
        "led": get_collection(COLL_LED, root),
    }


def clear_collection_meshes(coll):
    """Supprime les objets maillage d'une collection gérée par l'add-on."""
    for obj in list(coll.objects):
        if obj.type == "MESH":
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)


def link_only(obj, coll):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    coll.objects.link(obj)


# ---------------------------------------------------------------------------
# Maillages en grille
# ---------------------------------------------------------------------------

def grid_mesh(name, origin, u_vec, v_vec, u_params, v_params):
    """Grille de quads : sommet(i, j) = origin + u_vec*u_params[i] + v_vec*v_params[j].

    u_params / v_params sont des listes croissantes dans [0, 1].
    La normale des faces est u_vec x v_vec.
    """
    origin, u_vec, v_vec = Vector(origin), Vector(u_vec), Vector(v_vec)
    nu, nv = len(u_params), len(v_params)
    verts = [origin + u_vec * u + v_vec * v for v in v_params for u in u_params]
    faces = []
    for j in range(nv - 1):
        for i in range(nu - 1):
            a = j * nu + i
            faces.append((a, a + 1, a + 1 + nu, a + nu))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [], faces)
    mesh.update()
    return mesh


def linspace(n):
    return [i / n for i in range(n + 1)]


def room_surfaces(width, height, y0, y1, with_back=True):
    """Surfaces d'un tronçon de salle entre y0 et y1 (normales vers l'intérieur).

    Renvoie {clé: (origin, u_vec, v_vec, axe_profondeur)}, où axe_profondeur
    vaut 'u', 'v' ou None selon le vecteur qui porte la profondeur Y.
    """
    w2, length = width / 2.0, y1 - y0
    surf = {
        "sol": ((-w2, y0, 0.0), (width, 0, 0), (0, length, 0), "v"),
        "plafond": ((-w2, y0, height), (0, length, 0), (width, 0, 0), "u"),
        "mur_gauche": ((-w2, y0, 0.0), (0, length, 0), (0, 0, height), "u"),
        "mur_droit": ((w2, y0, 0.0), (0, 0, height), (0, length, 0), "v"),
    }
    if with_back:
        surf["mur_fond"] = ((-w2, y1, 0.0), (width, 0, 0), (0, 0, height), None)
    return surf


SURFACE_LABELS = {
    "sol": "Sol",
    "plafond": "Plafond",
    "mur_gauche": "Mur gauche",
    "mur_droit": "Mur droit",
    "mur_fond": "Mur du fond",
}


# ---------------------------------------------------------------------------
# Projection caméra (identique au calcul interne de Blender)
# ---------------------------------------------------------------------------

def project_to_camera(cam_obj, res_x, res_y, co_world):
    """Projette un point monde dans l'image d'une caméra perspective.

    Renvoie (u, v, profondeur) avec u, v dans [0, 1] sur le cadre de l'image
    (origine en bas à gauche), pour une image de res_x * res_y pixels.
    Tient compte du sensor fit et du décentrement (shift), comme Blender.
    """
    cam = cam_obj.data
    local = cam_obj.matrix_world.inverted() @ Vector(co_world)
    depth = -local.z
    if depth <= 1e-9:
        depth = 1e-9  # derrière la caméra : valeur bornée

    fit = cam.sensor_fit
    if fit == "AUTO":
        fit = "HORIZONTAL" if res_x >= res_y else "VERTICAL"
        sensor = cam.sensor_width
    elif fit == "HORIZONTAL":
        sensor = cam.sensor_width
    else:
        sensor = cam.sensor_height

    if fit == "HORIZONTAL":
        width_n, height_n = 1.0, res_y / res_x
    else:
        width_n, height_n = res_x / res_y, 1.0

    x = local.x / depth * cam.lens / sensor
    y = local.y / depth * cam.lens / sensor
    u = (x - cam.shift_x) / width_n + 0.5
    v = (y - cam.shift_y) / height_n + 0.5
    return u, v, depth


def set_projected_uvs(obj, cam_obj, res_x, res_y, source_fn=None):
    """Calcule les UV de chaque coin de face en projetant dans la caméra photo.

    source_fn(co_local, face_center_local) -> co_local à échantillonner
    (permet de répéter une bande de photo sur l'extension). Par défaut, le
    point lui-même.
    """
    mesh = obj.data
    uv_layer = mesh.uv_layers.get("Photo") or mesh.uv_layers.new(name="Photo")
    mesh.uv_layers.active = uv_layer
    mw = obj.matrix_world
    for poly in mesh.polygons:
        center = poly.center
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            src = source_fn(co, center) if source_fn else co
            u, v, _ = project_to_camera(cam_obj, res_x, res_y, mw @ Vector(src))
            uv_layer.data[li].uv = (u, v)


def set_texture_uvs(obj, origin, u_vec, v_vec, source_fn=None):
    """UV dans une texture orthogonale (coordonnées métriques, repère salle).

    Le point (éventuellement ramené dans la bande par source_fn) s'écrit
    origin + a·u + b·v ; (a, b) sont ses UV. La correspondance est affine,
    donc exacte entre sommets, sans correction de perspective.
    """
    o, u, v = Vector(origin), Vector(u_vec), Vector(v_vec)
    uu, vv = u.dot(u), v.dot(v)
    mesh = obj.data
    uv_layer = mesh.uv_layers.get("Photo") or mesh.uv_layers.new(name="Photo")
    mesh.uv_layers.active = uv_layer
    for poly in mesh.polygons:
        center = poly.center
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            src = Vector(source_fn(co, center) if source_fn else co)
            d = src - o
            uv_layer.data[li].uv = (d.dot(u) / uu, d.dot(v) / vv)


def band_extent(origin, u_vec, v_vec):
    """Profondeur (axe Y) couverte par une texture de bande."""
    ys = [origin[1], origin[1] + u_vec[1], origin[1] + v_vec[1], origin[1] + u_vec[1] + v_vec[1]]
    return max(ys) - min(ys)


def strip_source_fn(depth_axis, back_y, ext_y0, strip, mode):
    """Fabrique la fonction source pour répéter une bande de photo.

    Les coordonnées passées sont locales à l'objet d'extension, dont l'origine
    est le repère de la salle. Un point à la profondeur y >= back_y est
    échantillonné dans la bande [back_y - strip, back_y].
    """
    def fn(co, center):
        co = Vector(co)
        t = co.y - ext_y0
        seg = int(max(0.0, center.y - ext_y0) // strip)
        local_t = t - seg * strip
        if mode == "MIRROR" and seg % 2 == 0:
            src_y = back_y - local_t
        elif mode == "MIRROR":
            src_y = back_y - strip + local_t
        else:  # REPEAT
            src_y = back_y - strip + local_t
        return Vector((co.x, src_y, co.z))
    return fn


def back_wall_source_fn(back_y):
    def fn(co, center):
        return Vector((co.x, back_y, co.z))
    return fn


# ---------------------------------------------------------------------------
# Mur LED
# ---------------------------------------------------------------------------

def led_pixels_per_cabinet(props):
    px_w = props.cab_px_w or max(1, round(props.cab_w_mm / props.pitch_mm))
    px_h = props.cab_px_h or max(1, round(props.cab_h_mm / props.pitch_mm))
    return px_w, px_h


def led_layout(props):
    """Colonnes, rangées, taille physique (m) et résolution (px) du mur."""
    cab_w, cab_h = props.cab_w_mm / 1000.0, props.cab_h_mm / 1000.0
    if props.auto_fit:
        cols = max(1, int(math.floor(props.room_width / cab_w + 1e-6)))
        avail_h = props.room_height - props.led_bottom
        rows = max(1, int(math.floor(avail_h / cab_h + 1e-6)))
    else:
        cols, rows = props.cols, props.rows
    px_w, px_h = led_pixels_per_cabinet(props)
    return {
        "cols": cols,
        "rows": rows,
        "width": cols * cab_w,
        "height": rows * cab_h,
        "res_x": cols * px_w,
        "res_y": rows * px_h,
    }


def led_basis(led_obj):
    """Centre et axes orthonormés (X largeur, Y vers le fond, Z haut) du mur LED."""
    mw = led_obj.matrix_world
    center = mw.translation.copy()
    rot = mw.to_3x3().normalized()
    return center, rot.col[0].normalized(), rot.col[1].normalized(), rot.col[2].normalized()


def offaxis_params(led_obj, eye_world):
    """Paramètres de la caméra hors-axe pour un œil donné.

    Renvoie un dict (matrix_world, lens, shift_x, shift_y, clip_start,
    distance, sensor_fit) ou None si l'œil est derrière le mur.
    """
    width = led_obj.get("led_width")
    height = led_obj.get("led_height")
    if not width or not height:
        return None
    center, ax, ay, az = led_basis(led_obj)
    rel = Vector(eye_world) - center
    ex, ey, ez = rel.dot(ax), rel.dot(ay), rel.dot(az)
    d = -ey  # le spectateur est du côté -Y du mur
    if d <= 1e-3:
        return None
    big = max(width, height)
    cam_rot = Matrix((ax, az, -ay)).transposed()  # colonnes : X=ax, Y=az, Z=-ay
    mat = cam_rot.to_4x4()
    mat.translation = Vector(eye_world)
    return {
        "matrix_world": mat,
        "lens": 36.0 * d / big,
        "shift_x": -ex / big,
        "shift_y": -ez / big,
        "clip_start": d + 1e-3,
        "distance": d,
        "sensor_fit": "HORIZONTAL" if width >= height else "VERTICAL",
    }


def apply_offaxis(cam_obj, params):
    """Applique les paramètres ; ne réécrit que ce qui a changé."""
    cam = cam_obj.data
    changed = False

    def setv(owner, attr, value, tol=1e-7):
        nonlocal changed
        cur = getattr(owner, attr)
        if isinstance(value, str):
            if cur != value:
                setattr(owner, attr, value)
                changed = True
        elif abs(cur - value) > tol:
            setattr(owner, attr, value)
            changed = True

    setv(cam, "sensor_fit", params["sensor_fit"])
    setv(cam, "sensor_width", 36.0)
    setv(cam, "sensor_height", 36.0)
    setv(cam, "lens", params["lens"])
    setv(cam, "shift_x", params["shift_x"])
    setv(cam, "shift_y", params["shift_y"])
    setv(cam, "clip_start", params["clip_start"])
    if cam.clip_end < params["clip_start"] + 100.0:
        cam.clip_end = params["clip_start"] + 1000.0
        changed = True

    cur = cam_obj.matrix_world
    target = params["matrix_world"]
    if any(abs(cur[i][j] - target[i][j]) > 1e-7 for i in range(4) for j in range(4)):
        cam_obj.matrix_world = target
        changed = True
    return changed

