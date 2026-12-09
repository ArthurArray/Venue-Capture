# SPDX-License-Identifier: GPL-3.0-or-later
"""Zone public : erreur de perspective pour chaque place, meilleur point de vue,
profondeur conseillée et carte d'erreur au sol.

Principe : le contenu LED est rendu pour un seul œil S (le point de vue).
Un pixel W du mur montre le point virtuel Q que S voit à travers lui. Un
spectateur placé en P voit ce pixel dans la direction P→W, alors que le
point Q devrait lui apparaître dans la direction P→Q. L'angle entre ces deux
directions est l'erreur perçue par ce spectateur pour ce pixel. On en fait
la moyenne sur tout le mur, pour chaque place de la zone public.

Tous les calculs sont faits dans le repère de la salle (empty « Salle »).
"""

import math

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import geometry as geo

WALL_SAMPLES = (24, 12)
DEPTH_CANDIDATES = (1.0, 2.0, 3.0, 4.0, 6.0, 8.0, 10.0, 12.0, 16.0, 20.0)


# ---------------------------------------------------------------------------
# Repères
# ---------------------------------------------------------------------------

def room_matrix(props):
    return props.room_empty.matrix_world.copy() if props.room_empty else Matrix.Identity(4)


def led_local(props):
    """Centre (repère salle), largeur et hauteur du mur LED."""
    led = props.led_object
    inv = room_matrix(props).inverted()
    center = inv @ led.matrix_world.translation
    return np.array(center), float(led["led_width"]), float(led["led_height"])


def wall_points(props, samples=WALL_SAMPLES):
    """Centres des cellules d'une grille sur le mur LED, shape (M, 3)."""
    c, w, h = led_local(props)
    nx, nz = samples
    xs = (np.arange(nx) + 0.5) / nx * w - w / 2 + c[0]
    zs = (np.arange(nz) + 0.5) / nz * h - h / 2 + c[2]
    gx, gz = np.meshgrid(xs, zs)
    return np.stack([gx.ravel(), np.full(gx.size, c[1]), gz.ravel()], axis=1)


# ---------------------------------------------------------------------------
# Géométrie de l'erreur (vectorisée)
# ---------------------------------------------------------------------------

def virtual_points(eye, wall, width, height, back_y):
    """Point de l'extension (boîte) vu par l'œil à travers chaque pixel du mur."""
    d = wall - eye
    ts = []
    with np.errstate(divide="ignore", invalid="ignore"):
        tx = np.where(d[:, 0] > 0, width / 2 - eye[0], -width / 2 - eye[0]) / d[:, 0]
        tz = np.where(d[:, 2] > 0, height - eye[2], -eye[2]) / d[:, 2]
        ty = (back_y - eye[1]) / d[:, 1]
    for t in (tx, ty, tz):
        ts.append(np.where(np.isfinite(t) & (t >= 1.0), t, np.inf))
    t = np.minimum.reduce(ts)
    t = np.where(np.isfinite(t), t, 1.0)
    return eye + d * t[:, None]


def viewer_errors(viewers, wall, virt):
    """Erreur angulaire moyenne (degrés) sur le mur, pour chaque place. shape (N,)."""
    a = wall[None, :, :] - viewers[:, None, :]
    b = virt[None, :, :] - viewers[:, None, :]
    cross = np.linalg.norm(np.cross(a, b), axis=2)
    dot = np.einsum("nmk,nmk->nm", a, b)
    return np.degrees(np.arctan2(cross, dot)).mean(axis=1)


def score(errors, criterion):
    if errors.size == 0:
        return 0.0
    if criterion == "P90":
        return float(np.percentile(errors, 90))
    return float(errors.mean())


# ---------------------------------------------------------------------------
# Zone public
# ---------------------------------------------------------------------------

def _point_in_polys(pts2, polys):
    inside = np.zeros(len(pts2), dtype=bool)
    x, y = pts2[:, 0], pts2[:, 1]
    for poly in polys:
        n = len(poly)
        hit = np.zeros(len(pts2), dtype=bool)
        for i in range(n):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n]
            if y1 == y2:
                continue
            crosses = (y1 > y) != (y2 > y)
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            hit ^= crosses & (x < xi)
        inside |= hit
    return inside


def audience_points(props, spacing):
    """Places de la zone public (repère salle), à hauteur d'œil. shape (N, 3)."""
    zone = props.audience_zone
    mat = room_matrix(props).inverted() @ zone.matrix_world
    verts = [mat @ v.co for v in zone.data.vertices]
    polys = [[(verts[i].x, verts[i].y) for i in p.vertices] for p in zone.data.polygons]
    if not polys:
        return np.zeros((0, 3))
    xs = [v.x for v in verts]
    ys = [v.y for v in verts]
    gx = np.arange(min(xs) + spacing / 2, max(xs), spacing)
    gy = np.arange(min(ys) + spacing / 2, max(ys), spacing)
    if gx.size == 0 or gy.size == 0:
        return np.zeros((0, 3))
    mx, my = np.meshgrid(gx, gy)
    pts2 = np.stack([mx.ravel(), my.ravel()], axis=1)
    pts2 = pts2[_point_in_polys(pts2, polys)]
    return np.column_stack([pts2, np.full(len(pts2), props.eye_height)])


def analysis_inputs(props):
    wall = wall_points(props)
    c, _w, _h = led_local(props)
    return wall, c


def errors_for(props, eye, viewers, wall, ext_depth=None):
    e = props.ext_depth if ext_depth is None else ext_depth
    back_y = props.room_depth + e
    virt = virtual_points(np.asarray(eye, float), wall, props.room_width, props.room_height, back_y)
    return viewer_errors(viewers, wall, virt)


def best_eye(props, viewers, wall, wall_y):
    """Point de vue (à hauteur d'œil) qui minimise le critère sur la zone public."""
    z = props.eye_height
    ymax = wall_y - 0.5
    x0, x1 = viewers[:, 0].min(), viewers[:, 0].max()
    y0, y1 = viewers[:, 1].min(), min(viewers[:, 1].max(), ymax)

    def cost(x, y):
        y = min(y, ymax)
        return score(errors_for(props, (x, y, z), viewers, wall), props.audience_criterion)

    best, best_xy = math.inf, (x0, y0)
    n = 11
    for x in np.linspace(x0, x1, n):
        for y in np.linspace(y0, y1, n):
            c = cost(x, y)
            if c < best:
                best, best_xy = c, (float(x), float(y))
    step = max(x1 - x0, y1 - y0, 0.5) / (n - 1)
    x, y = best_xy
    while step > 0.01:
        moved = False
        for dx, dy in ((step, 0), (-step, 0), (0, step), (0, -step)):
            c = cost(x + dx, y + dy)
            if c < best - 1e-9:
                best, x, y, moved = c, x + dx, min(y + dy, ymax), True
        if not moved:
            step /= 2
    return np.array([x, y, z]), best


# ---------------------------------------------------------------------------
# Carte d'erreur
# ---------------------------------------------------------------------------

def _ramp(v, threshold):
    """Vert (0) → jaune (échelle / 2) → rouge (échelle et plus)."""
    t = min(max(v / threshold, 0.0), 1.0) if threshold > 0 else 1.0
    if t < 0.5:
        k = t / 0.5
        return (0.10 + 0.85 * k, 0.70, 0.15, 1.0)
    k = (t - 0.5) / 0.5
    return (0.95, 0.70 * (1 - k) + 0.10 * k, 0.15 * (1 - k), 1.0)


def build_error_map(props, viewers, errors, spacing, eye):
    coll = geo.addon_collections(bpy.context.scene)["led"]
    old = bpy.data.objects.get("Carte d'erreur")
    if old is not None:
        mesh = old.data
        bpy.data.objects.remove(old, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    half = spacing * 0.46
    verts, faces = [], []
    for i, (x, y, _z) in enumerate(viewers):
        b = 4 * i
        verts += [(x - half, y - half, 0.01), (x + half, y - half, 0.01),
                  (x + half, y + half, 0.01), (x - half, y + half, 0.01)]
        faces.append((b, b + 1, b + 2, b + 3))
    # repère du point de vue : un losange blanc
    b = len(verts)
    ex, ey = float(eye[0]), float(eye[1])
    r = max(spacing * 0.6, 0.15)
    verts += [(ex, ey - r, 0.02), (ex + r, ey, 0.02), (ex, ey + r, 0.02), (ex - r, ey, 0.02)]
    faces.append((b, b + 1, b + 2, b + 3))

    mesh = bpy.data.meshes.new("Carte d'erreur")
    mesh.from_pydata(verts, [], faces)
    attr = mesh.color_attributes.new("Erreur", "FLOAT_COLOR", "CORNER")
    for poly in mesh.polygons:
        col = _ramp(float(errors[poly.index]), props.audience_threshold) \
            if poly.index < len(errors) else (1.0, 1.0, 1.0, 1.0)
        for li in poly.loop_indices:
            attr.data[li].color = col
    mesh.color_attributes.active_color = attr
    mesh.update()
    obj = bpy.data.objects.new("Carte d'erreur", mesh)
    coll.objects.link(obj)
    obj.parent = props.room_empty
    obj.hide_render = True
    obj.hide_select = True

    mat = bpy.data.materials.get("LED - Carte d'erreur") or bpy.data.materials.new("LED - Carte d'erreur")
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    attr_node = nt.nodes.new("ShaderNodeVertexColor")
    attr_node.layer_name = "Erreur"
    nt.links.new(attr_node.outputs["Color"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    mat.diffuse_color = (1, 1, 1, 1)
    mesh.materials.append(mat)
    return obj


# ---------------------------------------------------------------------------
# Opérateurs
# ---------------------------------------------------------------------------

class LEDWALL_OT_create_audience_zone(bpy.types.Operator):
    bl_idname = "ledwall.create_audience_zone"
    bl_label = "Créer la zone public"
    bl_description = ("Crée un rectangle au sol à ajuster (mode Édition) sur la surface "
                      "occupée par le public pendant la diffusion")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.ledwall
        colls = geo.addon_collections(context.scene)
        if props.audience_zone is None:
            w = max(props.room_width - 1.0, 0.5)
            y0 = min(1.0, props.room_depth * 0.2)
            y1 = max(props.room_depth - 3.0, y0 + 0.5)
            mesh = bpy.data.meshes.new("Zone public")
            mesh.from_pydata([(-w / 2, y0, 0), (w / 2, y0, 0), (w / 2, y1, 0), (-w / 2, y1, 0)],
                             [], [(0, 1, 2, 3)])
            obj = bpy.data.objects.new("Zone public", mesh)
            colls["led"].objects.link(obj)
            obj.parent = props.room_empty
            obj.display_type = "WIRE"
            obj.hide_render = True
            props.audience_zone = obj
        return {"FINISHED"}


def _run_analysis(op, context, move_viewer):
    scene = context.scene
    props = scene.ledwall
    if props.audience_zone is None or props.led_object is None:
        op.report({"ERROR"}, "Il faut le mur LED et la zone public")
        return {"CANCELLED"}
    if props.viewer is None or props.led_camera is None:
        bpy.ops.ledwall.create_viewer()
    context.view_layer.update()
    spacing = props.audience_spacing
    viewers = audience_points(props, spacing)
    if len(viewers) == 0:
        op.report({"ERROR"}, "La zone public est vide (elle doit avoir au moins une face)")
        return {"CANCELLED"}
    wall, center = analysis_inputs(props)
    if viewers[:, 1].max() >= center[1]:
        op.report({"WARNING"}, "Une partie de la zone public est derrière le mur LED : ignorée")
        viewers = viewers[viewers[:, 1] < center[1] - 0.1]
        if len(viewers) == 0:
            return {"CANCELLED"}

    rm = room_matrix(props)
    if move_viewer:
        eye, _ = best_eye(props, viewers, wall, center[1])
        props.viewer.matrix_world.translation = rm @ Vector(eye)
        context.view_layer.update()
    eye = np.array(rm.inverted() @ props.viewer.matrix_world.translation)

    errors = errors_for(props, eye, viewers, wall)
    build_error_map(props, viewers, errors, spacing, eye)

    props.audience_stats = "|".join([
        f"{len(viewers)} places analysées",
        f"Décalage moyen : {errors.mean():.2f}°",
        f"90 % du public sous : {np.percentile(errors, 90):.2f}°",
        f"Pire place : {errors.max():.2f}°",
    ])
    rows, p90s = [], []
    cands = sorted(set(DEPTH_CANDIDATES) | {round(props.ext_depth, 2)})
    for e in cands:
        p90 = float(np.percentile(errors_for(props, eye, viewers, wall, e), 90))
        p90s.append(p90)
        mark = "  ← actuelle" if abs(e - props.ext_depth) < 1e-3 else ""
        rows.append(f"E = {e:g} m : {p90:.2f}°{mark}")
    props.audience_depths = "|".join(rows)
    knee = next(e for e, v in zip(cands, p90s) if v >= 0.9 * p90s[-1])
    props.audience_advice = f"90 % du maximum atteint dès E = {knee:g} m"
    op.report({"INFO"}, f"Erreur moyenne {errors.mean():.2f}°, 90 % sous "
                        f"{np.percentile(errors, 90):.2f}°")
    return {"FINISHED"}


class LEDWALL_OT_best_viewpoint(bpy.types.Operator):
    bl_idname = "ledwall.best_viewpoint"
    bl_label = "Placer le meilleur point de vue"
    bl_description = ("Cherche le point de vue (à hauteur d'œil) qui minimise l'erreur sur "
                      "la zone public, y place le spectateur et affiche la carte d'erreur")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        return _run_analysis(self, context, move_viewer=True)


class LEDWALL_OT_analyze_audience(bpy.types.Operator):
    bl_idname = "ledwall.analyze_audience"
    bl_label = "Analyser le point de vue actuel"
    bl_description = "Calcule la carte d'erreur pour la position actuelle du spectateur"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        return _run_analysis(self, context, move_viewer=False)


classes = (LEDWALL_OT_create_audience_zone, LEDWALL_OT_best_viewpoint, LEDWALL_OT_analyze_audience)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
