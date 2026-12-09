# SPDX-License-Identifier: GPL-3.0-or-later
"""Extension « depuis le scan » : prolonge le vrai maillage texturé du lieu.

On découpe dans le modèle détaillé (Venue Capture) une tranche de profondeur s
juste devant le mur du fond, et on la répète au-delà du mur (en miroir, ou à
l'identique pour un motif régulier : travées, poutres). Le mur du fond du scan
est repoussé au bout de l'extension. Au raccord, la géométrie et la texture
affichées sur le LED sont donc celles de la salle elle-même.

Tous les calculs sont faits dans le repère de la salle (empty « Salle »).
"""

import math

import bmesh
import bpy
from mathutils import Matrix

from . import geometry as geo

DETAILED_COLLECTION = "LED - Lieu détaillé (capture)"
BACK_EPS = 0.08        # épaisseur (m) devant le plan du fond où l'on cherche le mur du fond
BACKING_OFFSET = 0.02  # la boîte de secours est repoussée de 2 cm derrière le scan


def source_objects(props):
    coll = props.scan_collection or bpy.data.collections.get(DETAILED_COLLECTION)
    if coll is None:
        return []
    return [o for o in coll.all_objects if o.type == "MESH" and len(o.data.polygons)]


# ---------------------------------------------------------------------------
# Matériaux : la texture du scan contient déjà la lumière -> émission pure
# ---------------------------------------------------------------------------

def emission_copy(mat):
    if mat is None:
        return None
    name = "LED scan - " + mat.name
    out_mat = bpy.data.materials.get(name)
    if out_mat is not None:
        return out_mat
    image, color = None, (0.5, 0.5, 0.5, 1.0)
    if mat.node_tree:
        for n in mat.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image is not None:
                image = n.image
                break
        for n in mat.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                color = tuple(n.inputs["Base Color"].default_value)
    else:
        color = tuple(mat.diffuse_color)
    out_mat = bpy.data.materials.new(name)
    if hasattr(out_mat, "use_nodes") and not out_mat.use_nodes:
        out_mat.use_nodes = True
    nt = out_mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    if image is not None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.interpolation = "Cubic"
        nt.links.new(tex.outputs["Color"], emit.inputs["Color"])
    else:
        emit.inputs["Color"].default_value = color
    return out_mat


# ---------------------------------------------------------------------------
# Découpe et répétition
# ---------------------------------------------------------------------------

def _bisect(bm, y, keep_above):
    geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
    bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-6, plane_co=(0, y, 0), plane_no=(0, 1, 0),
                           clear_inner=keep_above, clear_outer=not keep_above)


def _is_back_face(f, back_y):
    c = f.calc_center_median()
    return c.y > back_y - BACK_EPS and abs(f.normal.y) > 0.7


def _envelope_dist(c, w, h):
    return min(abs(c.z), abs(c.z - h), abs(c.x + w / 2), abs(c.x - w / 2))


def split_source(mesh, mat_local, d, s, w, h, envelope):
    """Renvoie (tranche, fond) : deux maillages temporaires, en repère salle."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.transform(mat_local)
    bm.normal_update()

    back = bm.copy()
    bmesh.ops.delete(back, geom=[f for f in back.faces if not _is_back_face(f, d)],
                     context="FACES")

    _bisect(bm, d - s, keep_above=True)
    _bisect(bm, d, keep_above=False)
    bm.normal_update()
    drop = [f for f in bm.faces if _is_back_face(f, d)]
    if envelope > 0:
        drop += [f for f in bm.faces
                 if _envelope_dist(f.calc_center_median(), w, h) > envelope]
    bmesh.ops.delete(bm, geom=list(set(drop)), context="FACES")

    slab_mesh = bpy.data.meshes.new("_ledwall_tranche")
    back_mesh = bpy.data.meshes.new("_ledwall_fond")
    bm.to_mesh(slab_mesh)
    back.to_mesh(back_mesh)
    bm.free()
    back.free()
    return slab_mesh, back_mesh


def tile(slab_mesh, back_mesh, d, s, e, mode):
    """Maillage d'extension : copies de la tranche de D à D + E, puis le fond repoussé."""
    bm = bmesh.new()
    n = max(1, math.ceil(e / s - 1e-6))
    for k in range(n):
        start = len(bm.verts)
        start_f = len(bm.faces)
        bm.from_mesh(slab_mesh)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        new_verts = bm.verts[start:]
        if mode == "MIRROR" and k % 2 == 0:
            m = Matrix(((1, 0, 0, 0), (0, -1, 0, 2 * d + k * s), (0, 0, 1, 0), (0, 0, 0, 1)))
            bmesh.ops.transform(bm, matrix=m, verts=new_verts)
            bmesh.ops.reverse_faces(bm, faces=bm.faces[start_f:])
        else:
            bmesh.ops.translate(bm, vec=(0, (k + 1) * s, 0), verts=new_verts)
    if len(bm.faces):
        _bisect(bm, d + e, keep_above=False)
    start = len(bm.verts)
    bm.from_mesh(back_mesh)
    bm.verts.ensure_lookup_table()
    bmesh.ops.translate(bm, vec=(0, e, 0), verts=bm.verts[start:])
    out = bpy.data.meshes.new("Ext. scan")
    bm.to_mesh(out)
    bm.free()
    return out


def build_scan_extension(context, room, coll_ext):
    """Crée un objet d'extension par objet du scan. Renvoie (objets, faces)."""
    props = context.scene.ledwall
    room_inv = room.matrix_world.inverted() if room else Matrix.Identity(4)
    d, e, s = props.room_depth, props.ext_depth, props.scan_slab
    w, h = props.room_width, props.room_height
    made, faces = [], 0
    for src in source_objects(props):
        mat_local = room_inv @ src.matrix_world
        slab, back = split_source(src.data, mat_local, d, s, w, h, props.scan_envelope)
        mesh = tile(slab, back, d, s, e, props.scan_mode)
        bpy.data.meshes.remove(slab)
        bpy.data.meshes.remove(back)
        if not len(mesh.polygons):
            bpy.data.meshes.remove(mesh)
            continue
        mesh.materials.clear()
        for m in src.data.materials:
            mesh.materials.append(emission_copy(m))
        obj = bpy.data.objects.new("Ext. scan - " + src.name, mesh)
        coll_ext.objects.link(obj)
        obj.parent = room
        obj["ledwall_role"] = "ext_scan"
        made.append(obj)
        faces += len(mesh.polygons)
    return made, faces


def push_box_backing(coll_ext):
    """Recule la boîte d'extension de quelques cm : le scan passe devant, la boîte bouche les trous."""
    off = BACKING_OFFSET
    shift = {"sol": (0, 0, -off), "plafond": (0, 0, off), "mur_gauche": (-off, 0, 0),
             "mur_droit": (off, 0, 0), "mur_fond": (0, off, 0)}
    for obj in coll_ext.objects:
        if obj.get("ledwall_role") in ("ext", "ext_back"):
            obj.location = shift.get(obj.get("ledwall_surface"), (0, 0, 0))
