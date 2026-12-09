# SPDX-License-Identifier: GPL-3.0-or-later
"""Éclairages animés dans la prolongation, calés sur un BPM de base.

Un projecteur est un empty « Projecteur » (pan = rotation Z, tilt = rotation X)
qui porte deux propriétés animables : « intensite » (0 à 1) et « couleur ».
Ses enfants (lampe, faisceau visible, corps) les lisent par des drivers.

Les effets écrivent une boucle exacte de N temps : la plage d'images de la
scène est réglée sur la boucle, et l'export Resolume rend donc un clip qui
boucle sans couture, à recaler au bon BPM dans Resolume (BPM Sync).

La prolongation est en émission pure (la photo contient déjà la lumière). Pour
que les projecteurs l'éclairent, on ajoute à ses matériaux une composante
diffuse de la même texture : sans projecteur (monde noir), l'image est
inchangée ; chaque projecteur ajoute sa lumière par-dessus.
"""

import colorsys
import math

import bmesh
import bpy
from mathutils import Vector

from . import geometry as geo

COLL_LIGHTS = "LED - Éclairages"
DIFFUSE_NODE = "ledwall_diffuse"

FIXTURES = {
    # angle du faisceau (°), longueur du faisceau visible (m), puissance (W)
    "LYRE": {"label": "Lyre", "angle": 14.0, "beam": 9.0, "power": 3000.0},
    "PAR": {"label": "PAR", "angle": 40.0, "beam": 3.0, "power": 1200.0},
    "BARRE": {"label": "Barre LED", "angle": 0.0, "beam": 0.0, "power": 150.0},
}

PIXEL_EFFECTS = ("PIX_CHASE", "PIX_FILL", "PIX_SCINT")


# ---------------------------------------------------------------------------
# Prolongation éclairable
# ---------------------------------------------------------------------------

def make_lightable(mat):
    """Ajoute une composante diffuse (même texture) à un matériau en émission pure."""
    if mat is None or not mat.node_tree:
        return False
    nt = mat.node_tree
    if nt.nodes.get(DIFFUSE_NODE) is not None:
        return False
    out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
    emit = next((n for n in nt.nodes if n.type == "EMISSION"), None)
    if out is None or emit is None:
        return False
    color_in = emit.inputs["Color"]
    gain = nt.nodes.new("ShaderNodeVectorMath")
    gain.operation = "SCALE"
    gain.name = DIFFUSE_NODE + "_gain"
    if color_in.links:
        nt.links.new(color_in.links[0].from_socket, gain.inputs[0])
    else:
        gain.inputs[0].default_value = color_in.default_value[:3]
    drv = gain.inputs["Scale"].driver_add("default_value").driver
    drv.type = "SCRIPTED"
    var = drv.variables.new()
    var.name = "g"
    var.targets[0].id_type = "SCENE"
    var.targets[0].id = bpy.context.scene
    var.targets[0].data_path = "ledwall.light_gain"
    drv.expression = "g"
    diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
    diff.name = DIFFUSE_NODE
    nt.links.new(gain.outputs["Vector"], diff.inputs["Color"])
    add = nt.nodes.new("ShaderNodeAddShader")
    nt.links.new(emit.outputs["Emission"], add.inputs[0])
    nt.links.new(diff.outputs["BSDF"], add.inputs[1])
    nt.links.new(add.outputs["Shader"], out.inputs["Surface"])
    return True


def refresh_lightable(context):
    """Rend éclairables tous les matériaux de la prolongation ; monde noir."""
    coll = bpy.data.collections.get(geo.COLL_EXT)
    n = 0
    if coll is not None:
        for obj in coll.objects:
            if obj.type == "MESH":
                for m in obj.data.materials:
                    n += bool(make_lightable(m))
                # la photo ne doit pas éclairer les surfaces voisines (sinon l'image change
                # même projecteurs éteints) : seuls les projecteurs ajoutent de la lumière
                obj.visible_diffuse = False
                obj.visible_glossy = False
    scene = context.scene
    world = bpy.data.worlds.get("LED - Monde noir")
    if world is None:
        world = bpy.data.worlds.new("LED - Monde noir")
        world.color = (0, 0, 0)
        if hasattr(world, "use_nodes"):
            world.use_nodes = True
        bg = world.node_tree.nodes.get("Background") if world.node_tree else None
        if bg is not None:
            bg.inputs["Color"].default_value = (0, 0, 0, 1)
            bg.inputs["Strength"].default_value = 0.0
    scene.world = world
    return n


def fixtures(scene=None):
    coll = bpy.data.collections.get(COLL_LIGHTS)
    if coll is None:
        return []
    objs = [o for o in coll.objects if o.get("ledwall_fixture")]
    return sorted(objs, key=lambda o: (o.get("ordre", 0), o.name))


# ---------------------------------------------------------------------------
# Construction d'un projecteur
# ---------------------------------------------------------------------------

def _drive(owner, path, index, fixture, expr, prop="intensite", prop_index=None):
    fc = owner.driver_add(path, index) if index is not None else owner.driver_add(path)
    drv = fc.driver
    drv.type = "SCRIPTED"
    var = drv.variables.new()
    var.name = "v"
    var.targets[0].id = fixture
    var.targets[0].data_path = f'["{prop}"]' + (f"[{prop_index}]" if prop_index is not None else "")
    drv.expression = expr
    return fc


def _beam_mesh(name, angle_deg, length):
    bm = bmesh.new()
    r = math.tan(math.radians(angle_deg) / 2) * length
    bmesh.ops.create_cone(bm, cap_ends=False, segments=24, radius1=r, radius2=0.04,
                          depth=length)
    bmesh.ops.translate(bm, vec=(0, 0, -length / 2), verts=bm.verts)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def _beam_material(name, fixture):
    mat = bpy.data.materials.new(name)
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    elif hasattr(mat, "blend_method"):
        mat.blend_method = "BLEND"
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sep.inputs[0])
    fall = nt.nodes.new("ShaderNodeMath")
    fall.operation = "POWER"
    fall.inputs[1].default_value = 2.5
    nt.links.new(sep.outputs["Z"], fall.inputs[0])      # 1 au projecteur, 0 au bout
    # bords du cône plus transparents (moins d'épaisseur d'air traversée)
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.5
    core = nt.nodes.new("ShaderNodeMath")
    core.operation = "SUBTRACT"
    core.inputs[0].default_value = 1.0
    nt.links.new(lw.outputs["Facing"], core.inputs[1])
    soft = nt.nodes.new("ShaderNodeMath")
    soft.operation = "MULTIPLY"
    nt.links.new(fall.outputs[0], soft.inputs[0])
    nt.links.new(core.outputs[0], soft.inputs[1])
    strength = nt.nodes.new("ShaderNodeMath")
    strength.operation = "MULTIPLY"
    nt.links.new(soft.outputs[0], strength.inputs[0])
    _drive(strength.inputs[1], "default_value", None, fixture, "v * beam", "intensite")
    var = strength.inputs[1].id_data.animation_data.drivers[-1].driver.variables.new()
    var.name = "beam"
    var.targets[0].id = fixture
    var.targets[0].data_path = '["faisceau"]'
    emit = nt.nodes.new("ShaderNodeEmission")
    for i in range(3):
        _drive(emit.inputs["Color"], "default_value", i, fixture, "v", "couleur", i)
    nt.links.new(strength.outputs[0], emit.inputs["Strength"])
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    add = nt.nodes.new("ShaderNodeAddShader")
    nt.links.new(transp.outputs[0], add.inputs[0])
    nt.links.new(emit.outputs[0], add.inputs[1])
    nt.links.new(add.outputs[0], out.inputs["Surface"])
    return mat


def _lens_material(name, fixture):
    mat = bpy.data.materials.new(name)
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    for i in range(3):
        _drive(emit.inputs["Color"], "default_value", i, fixture, "v", "couleur", i)
    _drive(emit.inputs["Strength"], "default_value", None, fixture, "0.05 + v * 8")
    nt.links.new(emit.outputs[0], out.inputs["Surface"])
    return mat


def create_fixture(context, kind, location, name=None, order=0, color=(1.0, 0.85, 0.6),
                   beam_length=None):
    props = context.scene.ledwall
    colls = geo.addon_collections(context.scene)
    coll = geo.get_collection(COLL_LIGHTS, colls["root"])
    spec = FIXTURES[kind]
    name = name or spec["label"]
    if kind == "BARRE":                     # barre LED photoréaliste (ledbars.py)
        from . import ledbars
        return ledbars.create_bar(context, location, (0.0, 0.0, 0.0), length=1.0,
                                  color=color, name=name, order=order)

    fx = bpy.data.objects.new(name, None)
    fx.empty_display_type = "SINGLE_ARROW"
    fx.empty_display_size = 0.4
    coll.objects.link(fx)
    fx.parent = props.room_empty
    fx.location = location
    fx.rotation_euler = (0.0, 0.0, 0.0)   # la lumière part vers -Z : vers le bas
    fx["ledwall_fixture"] = kind
    fx["ordre"] = order
    fx["intensite"] = 1.0
    fx["couleur"] = list(color)
    fx["puissance"] = spec["power"]
    fx["faisceau"] = 0.6
    ui = fx.id_properties_ui("intensite")
    ui.update(min=0.0, max=1.0, description="Intensité animée (0 à 1)")
    fx.id_properties_ui("couleur").update(subtype="COLOR", min=0.0, max=1.0)
    fx.id_properties_ui("puissance").update(min=0.0, description="Puissance de la lampe (W)")
    fx.id_properties_ui("faisceau").update(min=0.0, max=5.0,
                                           description="Visibilité du faisceau (fumée)")

    light = bpy.data.lights.new(name + " - lampe", "SPOT")
    light.spot_size = math.radians(spec["angle"])
    light.spot_blend = 0.25
    light.shadow_soft_size = 0.05
    body = bpy.data.objects.new(name + " - corps", _bar_mesh(name + " - corps", 0.16, 0.16))
    _drive(light, "energy", None, fx, "v * pw", "intensite")
    drv = light.animation_data.drivers[-1].driver
    var = drv.variables.new()
    var.name = "pw"
    var.targets[0].id = fx
    var.targets[0].data_path = '["puissance"]'
    for i in range(3):
        _drive(light, "color", i, fx, "v", "couleur", i)
    lobj = bpy.data.objects.new(name + " - lampe", light)
    coll.objects.link(lobj)
    lobj.parent = fx

    body.data.materials.append(_lens_material(name + " - optique", fx))
    coll.objects.link(body)
    body.parent = fx
    body.location = (0, 0, 0.01)
    body.visible_shadow = False

    if spec["beam"] > 0:
        beam = bpy.data.objects.new(name + " - faisceau",
                                    _beam_mesh(name + " - faisceau", spec["angle"],
                                               beam_length or spec["beam"]))
        beam.data.materials.append(_beam_material(name + " - faisceau", fx))
        coll.objects.link(beam)
        beam.parent = fx
        beam.visible_shadow = False
        for attr in ("visible_diffuse", "visible_glossy", "visible_transmission",
                     "visible_volume_scatter"):
            if hasattr(beam, attr):
                setattr(beam, attr, False)
        beam.hide_select = True
    for child in fx.children:
        child.hide_select = child.hide_select or child.type == "LIGHT"
    return fx


def _bar_mesh(name, sx, sy):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(sx, sy, 0.04), verts=bm.verts)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def row_positions(props, count, side, height):
    """Positions (repère salle) d'une rangée répartie dans la prolongation."""
    d, e, w, h = props.room_depth, props.ext_depth, props.room_width, props.room_height
    z = {"PLAFOND": h - 0.25, "SOL": 0.15, "MI": h / 2}[height]
    ys = [d + e * (i + 0.5) / count for i in range(count)]
    xs = {"CENTRE": [0.0], "GAUCHE": [-w / 2 + 0.4], "DROITE": [w / 2 - 0.4],
          "DEUX": [-w / 2 + 0.4, w / 2 - 0.4]}[side]
    return [Vector((x, y, z)) for y in ys for x in xs]


# ---------------------------------------------------------------------------
# Boucle et effets
# ---------------------------------------------------------------------------

def set_fps(scene):
    """Cadence de travail (50 im/s par défaut) appliquée à la scène."""
    scene.render.fps = int(scene.ledwall.loop_fps)
    scene.render.fps_base = 1.0


def loop_frames(scene):
    """(images de la boucle, images par temps réelles, BPM effectif)."""
    p = scene.ledwall
    fps = scene.render.fps / scene.render.fps_base
    fpb = fps * 60.0 / p.bpm
    n = max(1, round(p.loop_beats * fpb))
    return n, n / p.loop_beats, 60.0 * fps * p.loop_beats / n


def _intensity(effect, b, k, n, rate, frame, fpb, offset):
    """Valeur d'intensité au temps b (en temps), projecteur k sur n."""
    if effect == "PULSE":
        ph = (b / rate) % 1.0
        return math.exp(-5.0 * ph)
    if effect == "CHASE":
        local = (b / rate - k) % n
        return math.exp(-4.0 * local) if local < 1.0 else 0.0
    if effect == "STROBE":
        step = rate * fpb
        on = math.floor(frame / step) != math.floor((frame - 1) / step) or frame == 0
        return 1.0 if on else 0.0
    if effect == "FONDU":
        phase = k / n if offset else 0.0
        return 0.5 - 0.5 * math.cos(2 * math.pi * (b / rate - phase))
    if effect == "FIXE":
        return 1.0
    return None


def is_bar(fx):
    return fx.get("ledwall_fixture") == "BARRE" and fx.get("remplissage") is not None


def _groups(fxs):
    """Rang de chaque projecteur dans la rangée : les barres d'un même groupe (un portique,
    une tranche de profondeur) partagent un rang."""
    keys = [("g", f["groupe"]) if f.get("groupe") is not None else ("o", f.get("ordre", i))
            for i, f in enumerate(fxs)]
    order = {k: i for i, k in enumerate(sorted(set(keys)))}
    return [order[k] for k in keys], len(order)


def _pixel_values(effect, b, g, n, rate, offset, width):
    """(remplissage, position, largeur, scintillement, graine) au temps b."""
    t = (b / rate) % 1.0
    if effect == "PIX_CHASE":
        if offset:      # une seule comète qui parcourt toute la rangée, groupe après groupe
            pos = (t * (1 + width / n) - width / (2 * n)) * n - g
        else:
            pos = t * (1 + width) - width / 2
        return 0.0, pos, width, 0.0, 0.0
    if effect == "PIX_FILL":
        fill = min(1.0, max(0.0, t * n - g)) if offset else t
        return fill, 0.5, 0.0, 0.0, 0.0
    # scintillement : nouveau tirage à chaque division
    return 1.0, 0.5, 0.0, 1.0, float(math.floor(b / rate) % 997 + 1)


def apply_effect(scene, fxs, effect, rate, offset, amplitude, width=0.25):
    """Écrit les clés de l'effet sur la boucle. Renvoie le nombre de clés."""
    if effect in PIXEL_EFFECTS:
        fxs = [f for f in fxs if is_bar(f)]
    elif effect == "BALAYAGE":
        fxs = [f for f in fxs if not is_bar(f)]
    n_frames, fpb, _bpm = loop_frames(scene)
    start = scene.frame_start
    ranks, n = _groups(fxs)
    count = 0
    for fx, k in zip(fxs, ranks):
        if effect == "BALAYAGE" and fx.get("rot_base") is None:
            fx["rot_base"] = list(fx.rotation_euler)
        for f in range(n_frames):
            b = f / fpb
            frame = start + f
            if effect == "COULEUR":
                hue = (b / rate + (k / n if offset else 0.0)) % 1.0
                fx["couleur"] = list(colorsys.hsv_to_rgb(hue, 1.0, 1.0))
                fx.keyframe_insert('["couleur"]', frame=frame)
            elif effect == "BALAYAGE":
                phase = k / n if offset else 0.0
                a = math.radians(amplitude)
                t = 2 * math.pi * (b / rate - phase)
                base = fx["rot_base"]
                fx.rotation_euler.y = base[1] + a * math.sin(t)             # gauche-droite
                fx.rotation_euler.x = base[0] + 0.3 * a * math.sin(2 * t)   # en huit
                fx.keyframe_insert("rotation_euler", frame=frame)
            elif effect in PIXEL_EFFECTS:
                vals = _pixel_values(effect, b, k, n, rate, offset, width)
                for prop, val in zip(PIXEL_KEYS, vals):
                    fx[prop] = float(val)
                    fx.keyframe_insert(f'["{prop}"]', frame=frame)
            else:
                v = _intensity(effect, b, k, n, rate, f, fpb, offset)
                fx["intensite"] = float(v)
                fx.keyframe_insert('["intensite"]', frame=frame)
            count += 1
        _linear(fx)
    scene.frame_end = start + n_frames - 1
    scene.ledwall.loop_active = True
    return count


PIXEL_KEYS = ("remplissage", "position", "largeur", "scintillement", "graine")
PIXEL_DEFAULTS = (1.0, 0.5, 0.0, 0.0, 0.0)


def _fcurves(ad):
    if ad is None or ad.action is None:
        return []
    curves = getattr(ad.action, "fcurves", None)
    if curves is not None:
        return list(curves)
    out = []
    for layer in ad.action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(ad.action_slot)
            if bag:
                out.extend(bag.fcurves)
    return out


def _linear(fx):
    for fc in _fcurves(fx.animation_data):
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"


def clear_effect(fx, what):
    paths = {"INTENSITE": ['["intensite"]'], "COULEUR": ['["couleur"]'],
             "MOUVEMENT": ["rotation_euler"], "TOUT": None,
             "PIXELS": [f'["{k}"]' for k in PIXEL_KEYS]}[what]
    ad = fx.animation_data
    for fc in list(_fcurves(ad)):
        if paths is None or fc.data_path in paths:
            _remove_fcurve(ad, fc)
    if what in ("MOUVEMENT", "TOUT") and fx.get("rot_base") is not None:
        fx.rotation_euler = fx["rot_base"]
        del fx["rot_base"]
    if what in ("PIXELS", "TOUT") and is_bar(fx):
        for k, v in zip(PIXEL_KEYS, PIXEL_DEFAULTS):
            fx[k] = v


def _remove_fcurve(ad, fc):
    curves = getattr(ad.action, "fcurves", None)
    if curves is not None:
        curves.remove(fc)
        return
    for layer in ad.action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(ad.action_slot)
            if bag and fc in list(bag.fcurves):
                bag.fcurves.remove(fc)
                return


# ---------------------------------------------------------------------------
# Opérateurs
# ---------------------------------------------------------------------------

KIND_ITEMS = [(k, v["label"], "") for k, v in FIXTURES.items()]


class LEDWALL_OT_add_fixture_row(bpy.types.Operator):
    bl_idname = "ledwall.add_fixture_row"
    bl_label = "Ajouter une rangée de projecteurs"
    bl_description = ("Répartit des projecteurs dans la prolongation (derrière le mur LED), "
                      "rend la prolongation éclairable")
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(name="Type", items=KIND_ITEMS, default="LYRE")
    count: bpy.props.IntProperty(name="Nombre en profondeur", default=4, min=1, max=64)
    side: bpy.props.EnumProperty(
        name="Position",
        items=[("CENTRE", "Centre", ""), ("GAUCHE", "Gauche", ""), ("DROITE", "Droite", ""),
               ("DEUX", "Deux côtés", "")],
        default="DEUX")
    height: bpy.props.EnumProperty(
        name="Hauteur", items=[("PLAFOND", "Plafond", ""), ("MI", "Mi-hauteur", ""),
                               ("SOL", "Sol (contre-plongée)", "")],
        default="PLAFOND")
    color: bpy.props.FloatVectorProperty(name="Couleur", subtype="COLOR", size=3,
                                         min=0.0, max=1.0, default=(1.0, 0.85, 0.6))

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        props = context.scene.ledwall
        if props.room_empty is None:
            self.report({"ERROR"}, "Créez d'abord la salle et la prolongation")
            return {"CANCELLED"}
        start = len(fixtures())
        made = []
        set_fps(context.scene)
        for i, pos in enumerate(row_positions(props, self.count, self.side, self.height)):
            vertical = self.height in ("PLAFOND", "SOL")
            fx = create_fixture(context, self.kind, pos,
                                name=f"{FIXTURES[self.kind]['label']} {start + i + 1}",
                                order=start + i, color=tuple(self.color),
                                beam_length=props.room_height * 1.15 if vertical else None)
            if self.height == "SOL":
                fx.rotation_euler.x = math.pi               # vers le haut
            elif self.height == "MI" and self.kind != "BARRE":
                fx.rotation_euler.x = math.radians(-100)   # vers le public, un peu levé
            made.append(fx)
        refresh_lightable(context)
        self.report({"INFO"}, f"{len(made)} projecteur(s) ajouté(s) dans la prolongation")
        return {"FINISHED"}


class LEDWALL_OT_add_fixture(bpy.types.Operator):
    bl_idname = "ledwall.add_fixture"
    bl_label = "Ajouter un projecteur au curseur"
    bl_description = "Ajoute un projecteur à la position du curseur 3D (à placer derrière le mur LED)"
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(name="Type", items=KIND_ITEMS, default="LYRE")

    def execute(self, context):
        props = context.scene.ledwall
        if props.room_empty is None:
            self.report({"ERROR"}, "Créez d'abord la salle")
            return {"CANCELLED"}
        loc = props.room_empty.matrix_world.inverted() @ context.scene.cursor.location
        n = len(fixtures())
        fx = create_fixture(context, self.kind, loc,
                            name=f"{FIXTURES[self.kind]['label']} {n + 1}", order=n)
        refresh_lightable(context)
        if loc.y < props.room_depth:
            self.report({"WARNING"}, "Projecteur devant le mur LED : il ne sera pas dans le "
                                     "contenu LED (seule la prolongation est rendue)")
        for o in context.selected_objects:
            o.select_set(False)
        fx.select_set(True)
        context.view_layer.objects.active = fx
        return {"FINISHED"}


def _targets(context, scope):
    all_fx = fixtures()
    if scope == "TOUS":
        return all_fx
    sel = set(context.selected_objects or [])
    chosen = [f for f in all_fx if f in sel or any(c in sel for c in f.children)]
    return chosen


class LEDWALL_OT_apply_effect(bpy.types.Operator):
    bl_idname = "ledwall.apply_effect"
    bl_label = "Appliquer l'effet"
    bl_description = ("Écrit l'effet sur une boucle exacte de N temps au BPM de base et règle "
                      "la plage d'images de la scène sur cette boucle")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        p = scene.ledwall
        fxs = _targets(context, p.fx_scope)
        if not fxs:
            self.report({"ERROR"}, "Aucun projecteur (sélectionnez-en, ou choisissez « Tous »)")
            return {"CANCELLED"}
        rate = float(p.fx_rate)
        if p.fx_effect in ("FONDU", "BALAYAGE", "COULEUR") and \
                abs(p.loop_beats / rate - round(p.loop_beats / rate)) > 1e-6:
            self.report({"WARNING"}, "La période ne divise pas la boucle : raccord visible")
        if p.fx_effect in PIXEL_EFFECTS and not any(is_bar(f) for f in fxs):
            self.report({"ERROR"}, "Effet de pixels : il faut des barres LED")
            return {"CANCELLED"}
        if scene.frame_start < 1:
            scene.frame_start = 1
        set_fps(scene)
        apply_effect(scene, fxs, p.fx_effect, rate, p.fx_offset, p.fx_amplitude,
                     p.fx_pix_width)
        n, _fpb, bpm = loop_frames(scene)
        msg = f"Boucle de {p.loop_beats} temps = {n} images"
        if abs(bpm - p.bpm) > 0.01:
            msg += f" (BPM effectif {bpm:.2f}, recalé par Resolume)"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class LEDWALL_OT_clear_effect(bpy.types.Operator):
    bl_idname = "ledwall.clear_effect"
    bl_label = "Effacer l'animation"
    bl_options = {"REGISTER", "UNDO"}

    what: bpy.props.EnumProperty(
        items=[("TOUT", "Tout", ""), ("INTENSITE", "Intensité", ""), ("COULEUR", "Couleur", ""),
               ("MOUVEMENT", "Mouvement", ""), ("PIXELS", "Pixels (barres)", "")],
        default="TOUT")

    def execute(self, context):
        for fx in _targets(context, context.scene.ledwall.fx_scope):
            clear_effect(fx, self.what)
            if self.what in ("TOUT", "INTENSITE"):
                fx["intensite"] = 1.0
        return {"FINISHED"}


class LEDWALL_OT_refresh_lightable(bpy.types.Operator):
    bl_idname = "ledwall.refresh_lightable"
    bl_label = "Rendre la prolongation éclairable"
    bl_description = ("Ajoute une composante diffuse aux matériaux de la prolongation, pour que "
                      "les projecteurs l'éclairent (à refaire après « Prolonger la salle »)")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        n = refresh_lightable(context)
        self.report({"INFO"}, f"{n} matériau(x) rendus éclairables")
        return {"FINISHED"}


classes = (LEDWALL_OT_add_fixture_row, LEDWALL_OT_add_fixture, LEDWALL_OT_apply_effect,
           LEDWALL_OT_clear_effect, LEDWALL_OT_refresh_lightable)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
