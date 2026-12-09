# SPDX-License-Identifier: GPL-3.0-or-later
"""Barres LED photoréalistes, pixel-mappées, dans la prolongation.

Une barre est un projecteur comme les autres (empty « ledwall_fixture » =
« BARRE », propriétés « intensite » et « couleur ») : tous les effets au BPM
s'y appliquent. Elle porte en plus des propriétés de pixels animables :

- « remplissage » (0 à 1) : pixels allumés depuis le début de la barre ;
- « position » et « largeur » : un segment allumé (chenillard de pixels) ;
- « scintillement » (0 à 1) et « graine » : pixels allumés au hasard.

Le motif est calculé par pixel dans le shader (groupe « LED - Barre ») ;
la lumière que la barre jette sur la prolongation vient de lampes ponctuelles
réparties le long de la barre, dont la puissance suit le même motif (drivers à
expression simple, qui marchent sans autoriser les scripts Python).

Construction : profilé aluminium en U, embouts, et selon le style un diffuseur
opale bombé (« Diffusée ») ou un circuit avec LED visibles (« Pixels »). Le
cœur de la barre tire vers le blanc quand elle est forte, comme à la caméra,
et un halo (glare) se règle au compositing.
"""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import geometry as geo

GROUP = "LED - Barre"
GROUP_VERSION = 2
HALO = "LED - Halo"

PROFILE_W = 0.035    # largeur du profilé (m)
PROFILE_H = 0.022    # hauteur du profilé (m)
DIFF_W = PROFILE_W - 0.005
LIGHT_STEP = 0.25    # une lampe tous les 25 cm

PIXEL_PROPS = {
    # nom : (défaut, min, max, description)
    "remplissage": (1.0, 0.0, 1.0, "Part de la barre allumée depuis son début"),
    "position": (0.5, -1.0, 2.0, "Centre du segment allumé (0 = début, 1 = fin)"),
    "largeur": (0.0, 0.0, 2.0, "Longueur du segment allumé (en barres, 0 = aucun)"),
    "scintillement": (0.0, 0.0, 1.0, "Pixels allumés au hasard (0 = aucun effet)"),
    "graine": (0.0, 0.0, 100000.0, "Tirage du scintillement"),
}

STYLE_ITEMS = [("DIFFUSE", "Diffusée", "Diffuseur opale : trait de lumière continu"),
               ("PIXELS", "Pixels visibles", "LED apparentes, points distincts")]


# ---------------------------------------------------------------------------
# Shader (groupe partagé)
# ---------------------------------------------------------------------------

def _math(nt, op, a, b=None, clamp=False):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = clamp
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, bpy.types.NodeSocket):
            nt.links.new(v, n.inputs[i])
        else:
            n.inputs[i].default_value = v
    return n.outputs[0]


def _mix(nt, a, b, t):
    """a + t (b - a), en flottants."""
    return _math(nt, "ADD", a, _math(nt, "MULTIPLY", t, _math(nt, "SUBTRACT", b, a)))


def shader_group():
    ng = bpy.data.node_groups.get(GROUP)
    if ng is not None and ng.get("version") == GROUP_VERSION:
        return ng
    if ng is None:
        ng = bpy.data.node_groups.new(GROUP, "ShaderNodeTree")
    ng.nodes.clear()
    ng.interface.clear()
    ng["version"] = GROUP_VERSION
    sock = {}
    for name, typ, default in (
            ("Intensité", "NodeSocketFloat", 1.0),
            ("Couleur", "NodeSocketColor", (1.0, 1.0, 1.0, 1.0)),
            ("Remplissage", "NodeSocketFloat", 1.0),
            ("Position", "NodeSocketFloat", 0.5),
            ("Largeur", "NodeSocketFloat", 0.0),
            ("Scintillement", "NodeSocketFloat", 0.0),
            ("Graine", "NodeSocketFloat", 0.0),
            ("Pixels", "NodeSocketFloat", 60.0),
            ("Pixels visibles", "NodeSocketFloat", 0.0),
            ("Longueur", "NodeSocketFloat", 1.0),
            ("Luminance", "NodeSocketFloat", 4.0)):
        s = ng.interface.new_socket(name, in_out="INPUT", socket_type=typ)
        s.default_value = default
        sock[name] = s
    ng.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    nt = ng
    gin = nt.nodes.new("NodeGroupInput")
    gout = nt.nodes.new("NodeGroupOutput")
    I = gin.outputs

    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sep.inputs[0])
    u, v = sep.outputs["X"], sep.outputs["Y"]

    # pixel courant et son centre
    un = _math(nt, "MULTIPLY", u, I["Pixels"])
    idx = _math(nt, "FLOOR", un)
    uq = _math(nt, "DIVIDE", _math(nt, "ADD", idx, 0.5), I["Pixels"])
    # remplissage
    fill = _math(nt, "LESS_THAN", uq, I["Remplissage"])
    # segment (chenillard) : 1 au centre, 0 au-delà de la demi-largeur
    d = _math(nt, "ABSOLUTE", _math(nt, "SUBTRACT", uq, I["Position"]))
    half = _math(nt, "MAXIMUM", _math(nt, "MULTIPLY", I["Largeur"], 0.5), 1e-5)
    seg = _math(nt, "SUBTRACT", 1.0, _math(nt, "DIVIDE", d, half), clamp=True)
    seg = _math(nt, "POWER", seg, 0.5)
    lit = _math(nt, "ADD", fill, seg, clamp=True)
    # scintillement : un tirage par pixel et par graine
    comb = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(idx, comb.inputs[0])
    nt.links.new(I["Graine"], comb.inputs[1])
    wn = nt.nodes.new("ShaderNodeTexWhiteNoise")
    wn.noise_dimensions = "2D"
    nt.links.new(comb.outputs[0], wn.inputs["Vector"])
    keep = _math(nt, "LESS_THAN", wn.outputs["Value"],
                 _math(nt, "SUBTRACT", 1.0, _math(nt, "MULTIPLY", I["Scintillement"], 0.7)))
    lit = _math(nt, "MULTIPLY", lit, keep)
    level = _math(nt, "MULTIPLY", lit, I["Intensité"])

    # profil en travers : diffuseur (doux, cœur chaud) ou points LED
    c = _math(nt, "SUBTRACT", 1.0,
              _math(nt, "ABSOLUTE", _math(nt, "SUBTRACT", _math(nt, "MULTIPLY", v, 2.0), 1.0)),
              clamp=True)
    prof = _math(nt, "POWER", c, 0.5)
    core_d = _math(nt, "POWER", c, 4.0)
    pitch = _math(nt, "DIVIDE", I["Longueur"], I["Pixels"])
    dx = _math(nt, "MULTIPLY", _math(nt, "SUBTRACT", _math(nt, "FRACT", un), 0.5), pitch)
    dy = _math(nt, "MULTIPLY", _math(nt, "SUBTRACT", v, 0.5), DIFF_W)
    r = _math(nt, "SQRT", _math(nt, "ADD", _math(nt, "MULTIPLY", dx, dx),
                               _math(nt, "MULTIPLY", dy, dy)))
    rd = _math(nt, "MINIMUM", _math(nt, "MULTIPLY", pitch, 0.25), 0.0035)
    dot = _math(nt, "DIVIDE", _math(nt, "SUBTRACT", rd, r),
                _math(nt, "MULTIPLY", rd, 0.5), clamp=True)
    style = I["Pixels visibles"]
    mask = _mix(nt, prof, dot, style)
    core = _mix(nt, core_d, _math(nt, "POWER", dot, 3.0), style)

    # couleur : vire au blanc au cœur quand la barre est forte (saturation caméra)
    white = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", core, level, clamp=True), 0.8)
    mixc = nt.nodes.new("ShaderNodeMix")
    mixc.data_type = "RGBA"
    nt.links.new(white, mixc.inputs["Factor"])
    nt.links.new(I["Couleur"], mixc.inputs["A"])
    mixc.inputs["B"].default_value = (1.0, 1.0, 1.0, 1.0)
    strength = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", level, mask), I["Luminance"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    base = _mix(nt, 0.75, 0.03, style)            # opale laiteux / circuit noir
    comb_b = nt.nodes.new("ShaderNodeCombineXYZ")
    for i in range(3):
        nt.links.new(base, comb_b.inputs[i])
    nt.links.new(comb_b.outputs[0], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.3
    nt.links.new(mixc.outputs["Result"], bsdf.inputs["Emission Color"])
    nt.links.new(strength, bsdf.inputs["Emission Strength"])
    nt.links.new(bsdf.outputs["BSDF"], gout.inputs["Shader"])
    return ng


def _simple_mat(name, color, metallic, roughness):
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name)
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    mat.diffuse_color = (*color, 1.0)
    return mat


def _drv_var(drv, name, fixture, prop, index=None):
    var = drv.variables.new()
    var.name = name
    var.targets[0].id = fixture
    var.targets[0].data_path = f'["{prop}"]' + (f"[{index}]" if index is not None else "")


def _bar_material(name, fx, n_pixels, length, style):
    mat = bpy.data.materials.new(name)
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    grp = nt.nodes.new("ShaderNodeGroup")
    grp.node_tree = shader_group()
    nt.links.new(grp.outputs["Shader"], out.inputs["Surface"])
    grp.inputs["Pixels"].default_value = float(n_pixels)
    grp.inputs["Longueur"].default_value = length
    grp.inputs["Pixels visibles"].default_value = 1.0 if style == "PIXELS" else 0.0
    grp.inputs["Luminance"].default_value = 8.0 if style == "PIXELS" else 4.0
    for sock, prop in (("Intensité", "intensite"), ("Remplissage", "remplissage"),
                       ("Position", "position"), ("Largeur", "largeur"),
                       ("Scintillement", "scintillement"), ("Graine", "graine")):
        drv = grp.inputs[sock].driver_add("default_value").driver
        drv.type = "SCRIPTED"
        _drv_var(drv, "v", fx, prop)
        drv.expression = "v"
    for i in range(3):
        drv = grp.inputs["Couleur"].driver_add("default_value", i).driver
        drv.type = "SCRIPTED"
        _drv_var(drv, "v", fx, "couleur", i)
        drv.expression = "v"
    if hasattr(mat, "cycles") and hasattr(mat.cycles, "emission_sampling"):
        mat.cycles.emission_sampling = "NONE"    # la lumière vient des lampes
    return mat


# ---------------------------------------------------------------------------
# Géométrie
# ---------------------------------------------------------------------------

def _box(bm, center, size):
    geom = bmesh.ops.create_cube(bm, size=1.0)
    verts = geom["verts"]
    bmesh.ops.scale(bm, vec=size, verts=verts)
    bmesh.ops.translate(bm, vec=center, verts=verts)


def _profile_mesh(name, length):
    """Profilé en U le long de X, ouvert vers -Z, et deux embouts (2 matériaux)."""
    bm = bmesh.new()
    t = 0.0018
    W, H = PROFILE_W, PROFILE_H
    _box(bm, (0, 0, H / 2 - t / 2), (length, W, t))                  # dos
    for s in (-1, 1):
        _box(bm, (0, s * (W / 2 - t / 2), 0), (length, t, H))         # flancs
    n_alu = len(bm.faces)
    for s in (-1, 1):
        _box(bm, (s * (length / 2 + 0.003), 0, 0), (0.006, W + 0.001, H + 0.001))
    for i, f in enumerate(bm.faces):
        f.material_index = 0 if i < n_alu else 1
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(_simple_mat("LED - Profilé alu", (0.62, 0.63, 0.65), 1.0, 0.32))
    me.materials.append(_simple_mat("LED - Embout", (0.02, 0.02, 0.02), 0.0, 0.5))
    return me


def _diffuser_mesh(name, length, style):
    """Diffuseur bombé (ou circuit plat) le long de X, face vers -Z."""
    bm = bmesh.new()
    r = DIFF_W / 2
    L2 = length / 2
    if style == "PIXELS":
        z = -PROFILE_H / 2 + 0.006
        vs = [bm.verts.new((x, y, z)) for x, y in ((-L2, -r), (L2, -r), (L2, r), (-L2, r))]
        bm.faces.new(vs[::-1])
    else:
        zc = -PROFILE_H / 2 + 0.004
        seg = 12
        rows = []
        for i in range(seg + 1):
            a = math.pi * i / seg
            y, z = r * math.cos(a), zc - 0.6 * r * math.sin(a)
            rows.append((bm.verts.new((-L2, y, z)), bm.verts.new((L2, y, z))))
        for i in range(seg):
            a0, b0 = rows[i]
            a1, b1 = rows[i + 1]
            bm.faces.new((a0, a1, b1, b0))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    return me


# ---------------------------------------------------------------------------
# Une barre
# ---------------------------------------------------------------------------

def light_expression(j, n_lights):
    """Part allumée autour de la lampe j (même motif que le shader, moyenné)."""
    S = n_lights
    a, u, h = j / S, (j + 0.5) / S, 0.5 / S
    return (f"v*pw*{1.0 / S:.6g}*min(1,clamp((f-{a:.6g})*{S})"
            f"+clamp(1-abs({u:.6g}-p)/(w*0.5+{h:.6g}))*min(1,w*{S}))*(1-0.7*s)")


def create_bar(context, location, rotation, length=1.0, style="DIFFUSE", color=(0.0, 1.0, 0.25),
               pixels_per_m=60.0, watts_per_m=200.0, name=None, order=0, group=None):
    from . import lighting
    props = context.scene.ledwall
    colls = geo.addon_collections(context.scene)
    coll = geo.get_collection(lighting.COLL_LIGHTS, colls["root"])
    name = name or "Barre LED"

    fx = bpy.data.objects.new(name, None)
    fx.empty_display_type = "PLAIN_AXES"
    fx.empty_display_size = 0.15
    coll.objects.link(fx)
    fx.parent = props.room_empty
    fx.location = location
    fx.rotation_euler = rotation
    fx["ledwall_fixture"] = "BARRE"
    fx["ordre"] = order
    fx["groupe"] = order if group is None else group
    fx["longueur"] = length
    fx["intensite"] = 1.0
    fx["couleur"] = list(color)
    fx["puissance"] = watts_per_m * length
    fx.id_properties_ui("intensite").update(min=0.0, max=1.0, description="Intensité animée")
    fx.id_properties_ui("couleur").update(subtype="COLOR", min=0.0, max=1.0)
    fx.id_properties_ui("puissance").update(min=0.0, description="Puissance des lampes (W)")
    for prop, (default, lo, hi, desc) in PIXEL_PROPS.items():
        fx[prop] = default
        fx.id_properties_ui(prop).update(min=lo, max=hi, description=desc)

    n_pix = max(1, round(pixels_per_m * length))
    prof = bpy.data.objects.new(name + " - profilé", _profile_mesh(name + " - profilé", length))
    diff = bpy.data.objects.new(name + " - diffuseur",
                                _diffuser_mesh(name + " - diffuseur", length, style))
    diff.data.materials.append(_bar_material(name + " - LED", fx, n_pix, length, style))
    for o in (prof, diff):
        coll.objects.link(o)
        o.parent = fx
        o.hide_select = True
    # le diffuseur ne fait pas d'ombre aux lampes et n'éclaire pas lui-même
    diff.visible_shadow = False
    if hasattr(diff, "visible_diffuse"):
        diff.visible_diffuse = False

    S = max(2, round(length / LIGHT_STEP))
    for j in range(S):
        light = bpy.data.lights.new(f"{name} - lampe {j + 1}", "POINT")
        light.shadow_soft_size = 0.008
        fc = light.driver_add("energy")
        drv = fc.driver
        drv.type = "SCRIPTED"
        for var, prop in (("v", "intensite"), ("pw", "puissance"), ("f", "remplissage"),
                          ("p", "position"), ("w", "largeur"), ("s", "scintillement")):
            _drv_var(drv, var, fx, prop)
        drv.expression = light_expression(j, S)
        for i in range(3):
            d2 = light.driver_add("color", i).driver
            d2.type = "SCRIPTED"
            _drv_var(d2, "v", fx, "couleur", i)
            d2.expression = "v"
        lobj = bpy.data.objects.new(light.name, light)
        coll.objects.link(lobj)
        lobj.parent = fx
        lobj.location = (-length / 2 + (j + 0.5) * length / S, 0.0, -PROFILE_H / 2 + 0.002)
        lobj.hide_select = True
        if hasattr(lobj, "visible_camera"):
            lobj.visible_camera = False
            lobj.visible_glossy = False
    return fx


def orientation(axis, emit):
    """Euler qui pose l'axe X de la barre sur « axis » et sa face (-Z) vers « emit »."""
    x = Vector(axis).normalized()
    z = -Vector(emit)
    z = (z - z.dot(x) * x).normalized()
    y = z.cross(x)
    return Matrix((x, y, z)).transposed().to_euler()


# ---------------------------------------------------------------------------
# Dispositions dans la prolongation
# ---------------------------------------------------------------------------

def layout(props, kind, count, edges, length, margin):
    """Liste de (position, rotation, longueur, groupe) en repère salle."""
    d, e, w, h = props.room_depth, props.ext_depth, props.room_width, props.room_height
    out = []
    if kind == "FUITE":
        nb = max(1, int(e // length))
        step = e / nb
        corners = {"PLAFOND": [(-1, 1), (1, 1)], "SOL": [(-1, -1), (1, -1)],
                   "TOUTES": [(-1, 1), (1, 1), (-1, -1), (1, -1)]}[edges]
        for sx, sz in corners:
            x = sx * (w / 2 - margin)
            z = h - margin if sz > 0 else margin
            rot = orientation((0, 1, 0), (-sx, 0, -sz))
            for i in range(nb):
                out.append((Vector((x, d + (i + 0.5) * step, z)), rot, step - 0.03, i))
    elif kind == "PORTIQUES":
        for i in range(count):
            y = d + e * (i + 0.5) / count
            lw, lh = w - 2 * margin, h - 2 * margin
            face = (0, -1, 0)
            out.append((Vector((0, y, h - margin)), orientation((1, 0, 0), face), lw, i))
            out.append((Vector((0, y, margin)), orientation((1, 0, 0), face), lw, i))
            for sx in (-1, 1):
                out.append((Vector((sx * (w / 2 - margin), y, h / 2)),
                            orientation((0, 0, 1), face), lh - PROFILE_W * 1.2, i))
    else:   # TRAVERSES au plafond
        for i in range(count):
            y = d + e * (i + 0.5) / count
            out.append((Vector((0, y, h - margin)), orientation((1, 0, 0), (0, 0, -1)),
                        w - 2 * margin, i))
    return out


# ---------------------------------------------------------------------------
# Halo (glare) au compositing
# ---------------------------------------------------------------------------

def set_halo(scene, on, strength=1.0):
    """Halo autour des LED : seules les valeurs > 1 (LED) brillent, pas la photo."""
    if hasattr(scene, "compositing_node_group"):          # Blender ≥ 5.0
        ng = bpy.data.node_groups.get(HALO)
        if not on:
            if scene.compositing_node_group == ng and ng is not None:
                scene.compositing_node_group = None
            return
        if ng is None:
            ng = bpy.data.node_groups.new(HALO, "CompositorNodeTree")
            ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
            rl = ng.nodes.new("CompositorNodeRLayers")
            gl = ng.nodes.new("CompositorNodeGlare")
            gl.name = HALO
            go = ng.nodes.new("NodeGroupOutput")
            ng.links.new(rl.outputs["Image"], gl.inputs["Image"])
            ng.links.new(gl.outputs["Image"], go.inputs[0])
        for n in ng.nodes:
            if n.type == "R_LAYERS":
                n.scene = scene
        gl = ng.nodes[HALO]
        _glare_settings(gl, strength)
        scene.compositing_node_group = ng
        scene.render.use_compositing = True
        return
    # Blender 4.x
    scene.use_nodes = on or scene.use_nodes
    tree = scene.node_tree
    if tree is None:
        return
    gl = tree.nodes.get(HALO)
    if gl is None:
        if not on:
            return
        rl = next((n for n in tree.nodes if n.type == "R_LAYERS"), None) \
            or tree.nodes.new("CompositorNodeRLayers")
        comp = next((n for n in tree.nodes if n.type == "COMPOSITE"), None) \
            or tree.nodes.new("CompositorNodeComposite")
        gl = tree.nodes.new("CompositorNodeGlare")
        gl.name = HALO
        tree.links.new(rl.outputs["Image"], gl.inputs["Image"])
        tree.links.new(gl.outputs["Image"], comp.inputs["Image"])
    gl.mute = not on
    _glare_settings(gl, strength)
    scene.render.use_compositing = True


def _glare_settings(gl, strength):
    if "Type" in gl.inputs:                               # 5.x : réglages en entrées
        for t in ("Bloom", "Fog Glow"):
            try:
                gl.inputs["Type"].default_value = t
                break
            except (TypeError, ValueError):
                pass
        gl.inputs["Threshold"].default_value = 1.0
        gl.inputs["Strength"].default_value = strength
        gl.inputs["Size"].default_value = 0.7
        if "Quality" in gl.inputs:
            gl.inputs["Quality"].default_value = "High"
        return
    for t in ("BLOOM", "FOG_GLOW"):
        try:
            gl.glare_type = t
            break
        except TypeError:
            pass
    gl.threshold = 1.0
    gl.size = 8
    if hasattr(gl, "strength"):
        gl.strength = strength
    else:
        gl.mix = max(-1.0, min(1.0, strength - 1.0))


# ---------------------------------------------------------------------------
# Opérateur
# ---------------------------------------------------------------------------

class LEDWALL_OT_add_led_bars(bpy.types.Operator):
    bl_idname = "ledwall.add_led_bars"
    bl_label = "Ajouter des barres LED"
    bl_description = ("Barres LED photoréalistes pixel-mappées dans la prolongation : lignes de "
                      "fuite le long des arêtes, portiques ou traverses")
    bl_options = {"REGISTER", "UNDO"}

    layout: bpy.props.EnumProperty(
        name="Disposition",
        items=[("FUITE", "Lignes de fuite", "Le long des arêtes, vers le fond"),
               ("PORTIQUES", "Portiques", "Cadres en travers de la prolongation, face au public"),
               ("TRAVERSES", "Traverses", "En travers du plafond, vers le bas")],
        default="FUITE")
    edges: bpy.props.EnumProperty(
        name="Arêtes", items=[("PLAFOND", "Plafond", ""), ("SOL", "Sol", ""),
                              ("TOUTES", "Les quatre", "")], default="TOUTES")
    count: bpy.props.IntProperty(name="Nombre en profondeur", default=6, min=1, max=64)
    length: bpy.props.FloatProperty(name="Longueur d'une barre", default=1.0, min=0.2, max=4.0,
                                    unit="LENGTH")
    margin: bpy.props.FloatProperty(name="Retrait des parois", default=0.12, min=0.0, max=2.0,
                                    unit="LENGTH")
    style: bpy.props.EnumProperty(name="Style", items=STYLE_ITEMS, default="DIFFUSE")
    pixels_per_m: bpy.props.FloatProperty(name="Pixels par mètre", default=60.0, min=4.0,
                                          max=240.0)
    watts_per_m: bpy.props.FloatProperty(name="Puissance (W/m)", default=200.0, min=0.0,
                                         description="Lumière jetée sur la prolongation")
    color: bpy.props.FloatVectorProperty(name="Couleur", subtype="COLOR", size=3, min=0.0,
                                         max=1.0, default=(0.0, 1.0, 0.25))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "layout")
        if self.layout == "FUITE":
            col.prop(self, "edges")
            col.prop(self, "length")
        else:
            col.prop(self, "count")
        col.prop(self, "margin")
        col.prop(self, "style")
        col.prop(self, "pixels_per_m")
        col.prop(self, "watts_per_m")
        col.prop(self, "color")

    def execute(self, context):
        from . import lighting
        props = context.scene.ledwall
        if props.room_empty is None:
            self.report({"ERROR"}, "Créez d'abord la salle et la prolongation")
            return {"CANCELLED"}
        existing = lighting.fixtures()
        start = len(existing)
        g0 = 1 + max((f.get("groupe", f.get("ordre", 0)) for f in existing), default=-1)
        made = 0
        for i, (pos, rot, length, grp) in enumerate(
                layout(props, self.layout, self.count, self.edges, self.length, self.margin)):
            create_bar(context, pos, rot, length=length, style=self.style,
                       color=tuple(self.color), pixels_per_m=self.pixels_per_m,
                       watts_per_m=self.watts_per_m, name=f"Barre LED {start + i + 1}",
                       order=start + i, group=g0 + grp)
            made += 1
        lighting.refresh_lightable(context)
        lighting.set_fps(context.scene)
        if props.halo:
            set_halo(context.scene, True, props.halo_strength)
        self.report({"INFO"}, f"{made} barre(s) LED ajoutée(s)")
        return {"FINISHED"}


class LEDWALL_OT_set_halo(bpy.types.Operator):
    bl_idname = "ledwall.set_halo"
    bl_label = "Appliquer le halo"
    bl_description = "Règle le halo (glare) des LED au compositing"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        p = context.scene.ledwall
        set_halo(context.scene, p.halo, p.halo_strength)
        return {"FINISHED"}


classes = (LEDWALL_OT_add_led_bars, LEDWALL_OT_set_halo)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
