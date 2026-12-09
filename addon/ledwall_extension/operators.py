# SPDX-License-Identifier: GPL-3.0-or-later
"""Opérateurs : salle, projection photo, extension, mur LED, rendu hors-axe."""

import math
import os

import bpy
from bpy.app.handlers import persistent
from mathutils import Vector

from . import geometry as geo


# ---------------------------------------------------------------------------
# Matériaux
# ---------------------------------------------------------------------------

def _emission_material(name, image=None, uv_name="Photo", fallback=(0.2, 0.2, 0.2, 1.0)):
    """Matériau émissif (sans éclairage) qui affiche une image telle quelle."""
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (400, 0)
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.location = (200, 0)
    emit.inputs["Strength"].default_value = 1.0
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    if image is not None:
        uv = nt.nodes.new("ShaderNodeUVMap")
        uv.location = (-300, 0)
        uv.uv_map = uv_name
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.location = (-100, 0)
        tex.image = image
        tex.extension = "EXTEND"
        tex.interpolation = "Cubic"
        nt.links.new(uv.outputs["UV"], tex.inputs["Vector"])
        nt.links.new(tex.outputs["Color"], emit.inputs["Color"])
    else:
        emit.inputs["Color"].default_value = fallback
    return mat


def _assign_material(obj, mat):
    obj.data.materials.clear()
    obj.data.materials.append(mat)


def _photo_size(props):
    img = props.photo
    if img is None:
        return None
    w, h = img.size[:]
    if w == 0 or h == 0:
        return None
    return w, h


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------

def _ensure_room_empty(context, props, colls):
    room = props.room_empty
    if room is None:
        room = bpy.data.objects.new("Salle", None)
        room.empty_display_type = "ARROWS"
        room.empty_display_size = 0.5
        colls["root"].objects.link(room)
        props.room_empty = room
    return room


def _ensure_photo_camera(context, props, colls):
    cam_obj = props.photo_camera
    if cam_obj is None:
        cam = bpy.data.cameras.new("Caméra photo")
        cam.lens = 24.0
        cam_obj = bpy.data.objects.new("Caméra photo", cam)
        colls["root"].objects.link(cam_obj)
        cam_obj.location = (0.0, 0.3, props.eye_height)
        cam_obj.rotation_euler = (math.pi / 2, 0.0, 0.0)
        props.photo_camera = cam_obj
    if props.photo is not None:
        cam = cam_obj.data
        if not any(bg.image == props.photo for bg in cam.background_images):
            bg = cam.background_images.new()
            bg.image = props.photo
            bg.alpha = 0.6
        cam.show_background_images = True
    return cam_obj


def _make_surface(name, coll, room, origin, u_vec, v_vec, u_params, v_params, role, key):
    mesh = geo.grid_mesh(name, origin, u_vec, v_vec, u_params, v_params)
    obj = bpy.data.objects.new(name, mesh)
    coll.objects.link(obj)
    obj.parent = room
    obj["ledwall_role"] = role
    obj["ledwall_surface"] = key
    return obj


def _extension_depth_params(props):
    """Rangées le long de la profondeur, alignées sur les bandes répétées."""
    ext, strip = props.ext_depth, props.strip_depth
    rows_per_strip = max(2, min(16, math.ceil(props.subdivisions * strip / props.room_depth) + 1))
    ts = [0.0]
    start = 0.0
    while start < ext - 1e-6:
        end = min(start + strip, ext)
        for i in range(1, rows_per_strip + 1):
            ts.append(start + (end - start) * i / rows_per_strip)
        start = end
    return [t / ext for t in ts]


def _apply_surface_texture(obj, role, tex, props, back_y):
    """Extension habillée par la texture orthogonale de la capture (mode Texture dédiée)."""
    if role == "ext_back":
        fn = geo.back_wall_source_fn(back_y)
    else:
        band = geo.band_extent(tex.origin, tex.u, tex.v)
        strip = min(props.strip_depth, band)
        fn = geo.strip_source_fn(None, back_y, back_y, strip, "MIRROR")
    geo.set_texture_uvs(obj, tex.origin, tex.u, tex.v, fn)
    _assign_material(obj, _emission_material("LED - Texture " + tex.key, tex.image))


def project_all(context):
    """Recalcule les UV photo de toutes les surfaces (salle réelle et extension)."""
    props = context.scene.ledwall
    size = _photo_size(props)
    cam_obj = props.photo_camera
    if size is None or cam_obj is None:
        return False
    context.view_layer.update()
    res_x, res_y = size
    mat = _emission_material("LED - Photo", props.photo)
    back_y = props.room_depth
    textures = {t.key: t for t in props.surface_textures if t.image is not None}
    use_tex = props.strip_mode == "TEXTURE" and textures
    for coll_name in (geo.COLL_REAL, geo.COLL_EXT):
        coll = bpy.data.collections.get(coll_name)
        if coll is None:
            continue
        for obj in coll.objects:
            role = obj.get("ledwall_role")
            key = obj.get("ledwall_surface")
            tex_key = "mur_fond" if role == "ext_back" else key
            if use_tex and role in ("ext", "ext_back") and tex_key in textures:
                _apply_surface_texture(obj, role, textures[tex_key], props, back_y)
                continue
            if role == "real":
                fn = None
            elif role == "ext":
                mode = "MIRROR" if props.strip_mode == "TEXTURE" else props.strip_mode
                fn = geo.strip_source_fn(None, back_y, back_y, props.strip_depth, mode)
            elif role == "ext_back":
                fn = geo.back_wall_source_fn(back_y)
            else:
                continue
            geo.set_projected_uvs(obj, cam_obj, res_x, res_y, fn)
            _assign_material(obj, mat)
    return True


class LEDWALL_OT_create_room(bpy.types.Operator):
    bl_idname = "ledwall.create_room"
    bl_label = "Créer la salle"
    bl_description = "Crée la boîte W x H x D, la caméra photo et projette la photo"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        props = scene.ledwall
        colls = geo.addon_collections(scene)
        room = _ensure_room_empty(context, props, colls)
        cam_obj = _ensure_photo_camera(context, props, colls)

        size = _photo_size(props)
        if size:
            scene.render.resolution_x, scene.render.resolution_y = size
            scene.render.resolution_percentage = 100
        scene.camera = cam_obj
        scene.view_settings.view_transform = "Standard"

        geo.clear_collection_meshes(colls["real"])
        n = props.subdivisions
        grid = geo.linspace(n)
        for key, (origin, u, v, _axis) in geo.room_surfaces(
            props.room_width, props.room_height, 0.0, props.room_depth
        ).items():
            obj = _make_surface(
                geo.SURFACE_LABELS[key], colls["real"], room, origin, u, v,
                grid, grid, "real", key,
            )
            _assign_material(obj, _emission_material("LED - Photo", props.photo))

        if not project_all(context):
            self.report({"WARNING"}, "Salle créée sans photo : choisissez une photo puis « Projeter la photo »")
        else:
            self.report({"INFO"}, "Salle créée et photo projetée")
        return {"FINISHED"}


class LEDWALL_OT_project_photo(bpy.types.Operator):
    bl_idname = "ledwall.project_photo"
    bl_label = "Projeter la photo"
    bl_description = "Recalcule la projection de la photo depuis la caméra photo sur toutes les surfaces"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if not project_all(context):
            self.report({"ERROR"}, "Il faut une photo et une caméra photo")
            return {"CANCELLED"}
        return {"FINISHED"}


def _relight_if_needed(context):
    from . import lighting
    if lighting.fixtures():
        lighting.refresh_lightable(context)


class LEDWALL_OT_extend_room(bpy.types.Operator):
    bl_idname = "ledwall.extend_room"
    bl_label = "Prolonger la salle"
    bl_description = "Crée l'extension virtuelle de D à D + E et la texture avec la photo"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.ledwall
        colls = geo.addon_collections(context.scene)
        room = _ensure_room_empty(context, props, colls)
        geo.clear_collection_meshes(colls["ext"])

        d, e = props.room_depth, props.ext_depth
        depth_params = _extension_depth_params(props)
        cross = geo.linspace(props.subdivisions)
        for key, (origin, u, v, axis) in geo.room_surfaces(
            props.room_width, props.room_height, d, d + e
        ).items():
            label = "Ext. " + geo.SURFACE_LABELS[key]
            if key == "mur_fond":
                label = "Ext. Fond virtuel"
                _make_surface(label, colls["ext"], room, origin, u, v, cross, cross, "ext_back", key)
            elif axis == "u":
                _make_surface(label, colls["ext"], room, origin, u, v, depth_params, cross, "ext", key)
            else:
                _make_surface(label, colls["ext"], room, origin, u, v, cross, depth_params, "ext", key)

        textured = project_all(context)
        _relight_if_needed(context)
        if props.ext_source == "SCAN":
            from . import scan_extension as scx
            if not scx.source_objects(props):
                self.report({"WARNING"}, "Pas de modèle détaillé : extension par la boîte")
            else:
                made, faces = scx.build_scan_extension(context, room, colls["ext"])
                scx.push_box_backing(colls["ext"])
                _relight_if_needed(context)
                self.report({"INFO"}, f"Extension depuis le scan : {len(made)} objet(s), "
                                      f"{faces} faces, boîte en secours derrière")
                return {"FINISHED"}
        if not textured:
            self.report({"WARNING"}, "Extension créée sans texture : il manque la photo ou la caméra photo")
        return {"FINISHED"}


class LEDWALL_OT_create_led(bpy.types.Operator):
    bl_idname = "ledwall.create_led"
    bl_label = "Créer / ajuster le mur LED"
    bl_description = "Crée le plan LED aux dimensions des dalles, sur le mur du fond"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.ledwall
        colls = geo.addon_collections(context.scene)
        room = _ensure_room_empty(context, props, colls)
        lay = geo.led_layout(props)
        w, h = lay["width"], lay["height"]

        old = props.led_object
        if old is not None:
            mesh = old.data
            bpy.data.objects.remove(old, do_unlink=True)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)

        mesh = geo.grid_mesh(
            "Mur LED", (-w / 2, 0.0, -h / 2), (w, 0, 0), (0, 0, h),
            geo.linspace(lay["cols"]), geo.linspace(lay["rows"]),
        )
        uv = mesh.uv_layers.new(name="LED")
        for loop in mesh.loops:
            co = mesh.vertices[loop.vertex_index].co
            uv.data[loop.index].uv = (co.x / w + 0.5, co.z / h + 0.5)
        obj = bpy.data.objects.new("Mur LED", mesh)
        colls["led"].objects.link(obj)
        obj.parent = room
        # 2 mm devant le mur réel pour rester visible dans l'aperçu
        obj.location = (props.led_offset_x, props.room_depth - 0.002, props.led_bottom + h / 2)
        obj.show_wire = True
        obj.show_all_edges = True
        for k, val in (
            ("led_width", w), ("led_height", h), ("res_x", lay["res_x"]),
            ("res_y", lay["res_y"]), ("cols", lay["cols"]), ("rows", lay["rows"]),
        ):
            obj[k] = val
        content = bpy.data.images.get("Contenu LED")
        _assign_material(obj, _emission_material("LED - Contenu", content, uv_name="LED",
                                                 fallback=(0.02, 0.02, 0.02, 1.0)))
        props.led_object = obj
        context.view_layer.update()
        if props.led_camera and props.viewer:
            update_led_camera(context.scene)
        self.report({"INFO"}, f"Mur LED {lay['cols']} x {lay['rows']} dalles, "
                              f"{w:.2f} x {h:.2f} m, {lay['res_x']} x {lay['res_y']} px")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Spectateur et caméra hors-axe
# ---------------------------------------------------------------------------

def update_led_camera(scene):
    props = scene.ledwall
    led, viewer, cam = props.led_object, props.viewer, props.led_camera
    if not (led and viewer and cam):
        return False
    params = geo.offaxis_params(led, viewer.matrix_world.translation)
    if params is None:
        return False
    return geo.apply_offaxis(cam, params)


class LEDWALL_OT_create_viewer(bpy.types.Operator):
    bl_idname = "ledwall.create_viewer"
    bl_label = "Créer le spectateur et la caméra LED"
    bl_description = "Crée l'œil du spectateur (sweet spot) et la caméra hors-axe qui le suit"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.scene.ledwall.led_object is not None

    def execute(self, context):
        props = context.scene.ledwall
        colls = geo.addon_collections(context.scene)
        if props.viewer is None:
            viewer = bpy.data.objects.new("Spectateur", None)
            viewer.empty_display_type = "SPHERE"
            viewer.empty_display_size = 0.12
            colls["led"].objects.link(viewer)
            if props.photo_camera is not None:
                viewer.location = props.photo_camera.matrix_world.translation
            else:
                room_mw = props.room_empty.matrix_world if props.room_empty else None
                loc = Vector((0.0, props.room_depth * 0.25, props.eye_height))
                viewer.location = room_mw @ loc if room_mw else loc
            props.viewer = viewer
        if props.led_camera is None:
            cam = bpy.data.cameras.new("Caméra LED")
            cam_obj = bpy.data.objects.new("Caméra LED", cam)
            colls["led"].objects.link(cam_obj)
            props.led_camera = cam_obj
        context.view_layer.update()
        if not update_led_camera(context.scene) and geo.offaxis_params(
            props.led_object, props.viewer.matrix_world.translation
        ) is None:
            self.report({"WARNING"}, "Le spectateur doit être devant le mur LED")
        return {"FINISHED"}


class LEDWALL_OT_update_camera(bpy.types.Operator):
    bl_idname = "ledwall.update_camera"
    bl_label = "Recalculer la caméra LED"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.ledwall
        if not (props.led_object and props.viewer and props.led_camera):
            self.report({"ERROR"}, "Créez d'abord le mur LED et le spectateur")
            return {"CANCELLED"}
        if geo.offaxis_params(props.led_object, props.viewer.matrix_world.translation) is None:
            self.report({"ERROR"}, "Le spectateur doit être devant le mur LED")
            return {"CANCELLED"}
        update_led_camera(context.scene)
        return {"FINISHED"}


class LEDWALL_OT_view_from(bpy.types.Operator):
    bl_idname = "ledwall.view_from"
    bl_label = "Regarder depuis"
    bl_description = "Active la caméra choisie et la résolution qui va avec"
    bl_options = {"REGISTER", "UNDO"}

    which: bpy.props.EnumProperty(
        items=[("PHOTO", "Caméra photo", ""), ("LED", "Caméra LED", "")]
    )

    def execute(self, context):
        scene = context.scene
        props = scene.ledwall
        if self.which == "PHOTO":
            cam, size = props.photo_camera, _photo_size(props)
        else:
            cam = props.led_camera
            led = props.led_object
            size = (int(led["res_x"]), int(led["res_y"])) if led else None
        if cam is None:
            self.report({"ERROR"}, "Caméra absente")
            return {"CANCELLED"}
        scene.camera = cam
        if size:
            scene.render.resolution_x, scene.render.resolution_y = size
            scene.render.resolution_percentage = 100
        for area in context.screen.areas if context.screen else []:
            if area.type == "VIEW_3D":
                area.spaces.active.region_3d.view_perspective = "CAMERA"
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Rendu du contenu LED
# ---------------------------------------------------------------------------

def render_led_content(context, filepath):
    """Rend l'extension vue par la caméra LED, à la résolution du mur.

    La salle réelle et le mur LED sont masqués pendant le rendu ; le clip start
    de la caméra coupe de toute façon tout ce qui est devant le plan LED.
    """
    scene = context.scene
    props = scene.ledwall
    led = props.led_object
    update_led_camera(scene)
    r = scene.render
    saved = {
        "camera": scene.camera,
        "res": (r.resolution_x, r.resolution_y, r.resolution_percentage),
        "filepath": r.filepath,
        "format": (r.image_settings.file_format, r.image_settings.color_mode,
                   r.image_settings.color_depth),
        "view": scene.view_settings.view_transform,
    }
    hidden = []
    real = bpy.data.collections.get(geo.COLL_REAL)
    for obj in list(real.objects if real else []) + [led]:
        if not obj.hide_render:
            obj.hide_render = True
            hidden.append(obj)
    try:
        scene.camera = props.led_camera
        r.resolution_x, r.resolution_y = int(led["res_x"]), int(led["res_y"])
        r.resolution_percentage = 100
        r.filepath = filepath
        r.image_settings.file_format = "PNG"
        r.image_settings.color_mode = "RGB"
        r.image_settings.color_depth = "16"
        scene.view_settings.view_transform = "Standard"
        bpy.ops.render.render(write_still=True)
    finally:
        for obj in hidden:
            obj.hide_render = False
        scene.camera = saved["camera"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = saved["res"]
        r.filepath = saved["filepath"]
        (r.image_settings.file_format, r.image_settings.color_mode,
         r.image_settings.color_depth) = saved["format"]
        scene.view_settings.view_transform = saved["view"]


def show_content_on_led(props, filepath):
    img = bpy.data.images.get("Contenu LED")
    if img is None or bpy.path.abspath(img.filepath) != filepath:
        if img is not None:
            bpy.data.images.remove(img)
        img = bpy.data.images.load(filepath)
        img.name = "Contenu LED"
    else:
        img.reload()
    _assign_material(props.led_object,
                     _emission_material("LED - Contenu", img, uv_name="LED"))
    return img


class LEDWALL_OT_render_content(bpy.types.Operator):
    bl_idname = "ledwall.render_content"
    bl_label = "Rendre le contenu LED"
    bl_description = ("Rend l'image à envoyer au mur LED (résolution exacte du mur), "
                      "puis l'affiche sur le plan LED pour vérifier la continuité")

    @classmethod
    def poll(cls, context):
        p = context.scene.ledwall
        return p.led_object is not None and p.led_camera is not None and p.viewer is not None

    def execute(self, context):
        props = context.scene.ledwall
        if geo.offaxis_params(props.led_object, props.viewer.matrix_world.translation) is None:
            self.report({"ERROR"}, "Le spectateur doit être devant le mur LED")
            return {"CANCELLED"}
        filepath = bpy.path.abspath(props.output_path)
        if filepath.startswith("//") or not os.path.isabs(filepath):
            self.report({"ERROR"}, "Enregistrez le .blend ou donnez un chemin absolu")
            return {"CANCELLED"}
        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        render_led_content(context, filepath)
        show_content_on_led(props, filepath)
        led = props.led_object
        self.report({"INFO"}, f"Contenu LED {int(led['res_x'])} x {int(led['res_y'])} px : {filepath}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Handlers : la caméra LED suit le spectateur
# ---------------------------------------------------------------------------

_updating = False


@persistent
def _follow_viewer(scene, depsgraph=None):
    global _updating
    if _updating:
        return
    props = getattr(scene, "ledwall", None)
    if props is None or not props.auto_update:
        return
    _updating = True
    try:
        update_led_camera(scene)
    except Exception:  # un handler ne doit jamais casser l'interface
        pass
    finally:
        _updating = False


# ---------------------------------------------------------------------------
# Import d'une capture Venue Capture (.vcap, ancien .ledcap)
# ---------------------------------------------------------------------------

def _load_image(path, name):
    img = bpy.data.images.get(name)
    if img is not None:
        bpy.data.images.remove(img)
    img = bpy.data.images.load(path)
    img.name = name
    img.pack()
    return img


class LEDWALL_OT_import_capture(bpy.types.Operator):
    bl_idname = "ledwall.import_capture"
    bl_label = "Importer une capture (.vcap)"
    bl_description = ("Charge le paquet Venue Capture (.vcap, ou ancien .ledcap) : photo maîtresse et sa caméra, "
                      "dimensions, textures nettes des bandes, puis crée la salle et l'extension. "
                      "Un paquet « lieu seul » importe le lieu, le plan et les accroches, sans mur LED")
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.vcap;*.ledcap;*.zip", options={"HIDDEN"})
    import_venue: bpy.props.BoolProperty(
        name="Importer le lieu entier",
        default=True,
        description="Ajoute le maillage texturé du lieu (collection masquée), "
        "à exporter en FBX/OBJ pour le stage design",
    )
    import_detailed: bpy.props.EnumProperty(
        name="Modèle détaillé",
        items=[("FULL", "Complet", "Maillage dense texturé, pleine résolution (Blender, rendus)"),
               ("LIGHT", "Allégé", "Version allégée (Depence, aperçus)"),
               ("NONE", "Aucun", "Ne pas importer le modèle détaillé")],
        default="FULL",
        description="Vrai maillage du lieu (gradins, piliers, scène…) reconstruit par "
        "Venue Capture (traitement ≥ 0.5.0)",
    )

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        import json
        import tempfile
        import zipfile

        from mathutils import Matrix

        path = bpy.path.abspath(self.filepath)
        if not os.path.isfile(path):
            self.report({"ERROR"}, "Fichier introuvable")
            return {"CANCELLED"}
        stem = os.path.splitext(os.path.basename(path))[0]
        dest = os.path.join(tempfile.gettempdir(), "vcap_" + stem)
        with zipfile.ZipFile(path) as z:
            z.extractall(dest)
        with open(os.path.join(dest, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        if m.get("format") not in ("vcap", "ledcap"):
            self.report({"ERROR"}, "Ce fichier n'est pas un paquet Venue Capture (.vcap)")
            return {"CANCELLED"}

        scene = context.scene
        props = scene.ledwall
        colls = geo.addon_collections(scene)
        room = _ensure_room_empty(context, props, colls)
        room_mw = room.matrix_world.copy()

        r = m["room"]
        props.room_width, props.room_height, props.room_depth = r["width"], r["height"], r["depth"]

        heroes = m.get("heroes") or []
        venue_only = m.get("content") == "lieu" or not heroes
        if venue_only:
            return self._import_venue_only(context, m, dest, stem, room, colls)

        hero = heroes[0]
        props.photo = _load_image(os.path.join(dest, hero["image"]), "Capture - " + hero["id"])
        cam_obj = props.photo_camera
        if cam_obj is None:
            cam_obj = bpy.data.objects.new("Caméra photo", bpy.data.cameras.new("Caméra photo"))
            colls["root"].objects.link(cam_obj)
            props.photo_camera = cam_obj
        cam = cam_obj.data
        cam.lens = hero["lens_mm"]
        cam.sensor_width = hero["sensor_width_mm"]
        cam.sensor_fit = hero.get("sensor_fit", "HORIZONTAL")
        cam.shift_x, cam.shift_y = hero.get("shift", (0.0, 0.0))
        cam.background_images.clear()
        cam_obj.matrix_world = room_mw @ Matrix(hero["matrix_world"])
        props.eye_height = hero["matrix_world"][2][3]

        props.surface_textures.clear()
        for key, s in m.get("surfaces", {}).items():
            t = props.surface_textures.add()
            t.key = key
            t.image = _load_image(os.path.join(dest, s["image"]), "Capture - texture " + key)
            t.origin, t.u, t.v = s["origin"], s["u"], s["v"]
        if props.surface_textures:
            props.strip_mode = "TEXTURE"
            props.strip_depth = m.get("band_depth", props.strip_depth)

        q = m.get("quality", {})
        props.capture_name = stem
        props.capture_info = "Échelle ±{:.2f} %, {} / {} photos, {}".format(
            q.get("scale_residual_pct", float("nan")), q.get("images_aligned", "?"),
            q.get("images_total", "?"), q.get("status", "?"))

        if props.viewer is not None:
            props.viewer.location = cam_obj.matrix_world.translation

        bpy.ops.ledwall.create_room()
        bpy.ops.ledwall.extend_room()

        self._import_extras(context, m, dest, room, colls, self.import_venue, hide_venue=True)
        from . import scan_extension as scx
        if scx.source_objects(props):
            props.ext_source = "SCAN"
            bpy.ops.ledwall.extend_room()
        self.report({"INFO"}, "Capture « %s » importée : %s" % (stem, props.capture_info))
        return {"FINISHED"}

    def _import_venue_only(self, context, m, dest, stem, room, colls):
        """Paquet « lieu seul » (pas de mur LED désigné) : scan pour Depence, ou lieu
        scanné avant l'installation du mur. Ni salle projetée, ni extension, ni mur LED."""
        props = context.scene.ledwall
        q = m.get("quality", {})
        props.capture_name = stem
        props.capture_info = "Lieu seul, échelle ±{:.2f} %, {} / {} photos, {}".format(
            q.get("scale_residual_pct", float("nan")), q.get("images_aligned", "?"),
            q.get("images_total", "?"), q.get("status", "?"))
        props.surface_textures.clear()
        n_venue = self._import_extras(context, m, dest, room, colls, True, hide_venue=False)
        if not n_venue:
            self.report({"WARNING"}, "Paquet « lieu seul » sans maillage du lieu")
        self.report({"INFO"}, "Lieu « %s » importé (sans mur LED) : %s"
                    % (stem, props.capture_info))
        return {"FINISHED"}

    def _import_extras(self, context, m, dest, room, colls, with_venue, hide_venue):
        """Lieu entier, plan coté et points d'accroche. Renvoie le nombre d'objets du lieu."""
        props = context.scene.ledwall
        n_venue = 0
        venue = m.get("venue") or {}
        box = None
        if with_venue and venue.get("obj"):
            box, n = _import_obj(context, os.path.join(dest, venue["obj"]), "LED - Lieu entier (capture)",
                                 room, colls, dest, hide_venue)
            n_venue += n
        detailed = venue.get("detailed") or {}
        key = {"FULL": "obj", "LIGHT": "leger_obj"}.get(getattr(self, "import_detailed", "FULL"))
        if key and not detailed.get(key):
            key = "obj" if detailed.get("obj") else None
        if with_venue and key:
            _, n = _import_obj(context, os.path.join(dest, detailed[key]), DETAILED_COLLECTION,
                               room, colls, dest, hide_venue)
            n_venue += n
            props.capture_info += ", modèle détaillé"
            if box is not None and not hide_venue:
                # lieu seul : le modèle détaillé remplace la boîte à l'écran
                lc = _find_layer_collection(context.view_layer.layer_collection, box.name)
                if lc is not None:
                    lc.exclude = True

        if _import_plan(m.get("plan"), dest, room, colls):
            props.capture_info += ", plan coté"

        n_rig = _import_rigging(m.get("rigging") or [], room, colls)
        if n_rig:
            props.capture_info += ", %d point(s) d'accroche" % n_rig
        return n_venue


PLAN_COLLECTION = "LED - Plan coté (capture)"
DETAILED_COLLECTION = "LED - Lieu détaillé (capture)"


def _import_obj(context, path, coll_name, room, colls, dest, hide):
    """Importe un OBJ du paquet (repère salle, Z haut) dans sa collection, sans doublon.
    hide : collection exclue de la vue et objets non rendus (on l'active pour le stage design
    ou l'export FBX vers Depence). Renvoie (collection, nombre d'objets)."""
    coll = geo.get_collection(coll_name, colls["root"])
    for o in list(coll.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    before = set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=path, forward_axis="Y", up_axis="Z")
    n = 0
    for o in set(bpy.data.objects) - before:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        coll.objects.link(o)
        o.parent = room
        o.hide_render = hide
        n += 1
    for img in bpy.data.images:
        if img.filepath and bpy.path.abspath(img.filepath).startswith(dest) and not img.packed_file:
            img.pack()
    layer_coll = _find_layer_collection(context.view_layer.layer_collection, coll.name)
    if layer_coll is not None:
        layer_coll.exclude = hide
    return coll, n


def _import_plan(plan, dest, room, colls):
    """Plan coté posé au sol, dans le repère de la salle (repère visuel, non rendu)."""
    if not plan or not plan.get("origin"):
        return False
    from mathutils import Vector

    coll = geo.get_collection(PLAN_COLLECTION, colls["root"])
    for old in list(coll.objects):
        old_mesh = old.data
        bpy.data.objects.remove(old, do_unlink=True)
        if old_mesh is not None and old_mesh.users == 0:
            bpy.data.meshes.remove(old_mesh)
    old_mat = bpy.data.materials.get("Plan coté")
    if old_mat is not None and old_mat.users == 0:
        bpy.data.materials.remove(old_mat)
    o, u, v = (Vector(plan[k]) for k in ("origin", "u", "v"))
    mesh = bpy.data.meshes.new("Plan coté")
    mesh.from_pydata([tuple(o), tuple(o + u), tuple(o + u + v), tuple(o + v)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new()
    for loop, c in zip(mesh.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
        uv.data[loop.index].uv = c
    mat = bpy.data.materials.new("Plan coté")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = _load_image(os.path.join(dest, plan["image"]), "Capture - plan coté")
    if bsdf is not None:
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Alpha"].default_value = 0.6
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    mesh.materials.append(mat)
    ob = bpy.data.objects.new("Plan coté", mesh)
    ob["fichier"] = plan.get("fichier", "")
    ob["metres_par_pixel"] = plan.get("metres_par_pixel", 0.0)
    coll.objects.link(ob)
    ob.parent = room
    ob.hide_render = True
    ob.hide_select = True
    return True


RIG_COLLECTION = "LED - Points d'accroche (capture)"


def _import_rigging(rigging, room, colls):
    """Points d'accroche (empties) et IPN (poutre pleine + empties aux extrémités), repère salle."""
    from mathutils import Vector

    if not rigging:
        return 0
    coll = geo.get_collection(RIG_COLLECTION, colls["root"])
    for o in list(coll.objects):
        bpy.data.objects.remove(o, do_unlink=True)

    def empty(name, pos, size, info):
        o = bpy.data.objects.new(name, None)
        o.empty_display_type = "SPHERE"
        o.empty_display_size = size
        o.location = pos
        for k, v in info.items():
            if v is not None and isinstance(v, (int, float, str)):
                o[k] = v
        coll.objects.link(o)
        o.parent = room
        return o

    count = 0
    for r in rigging:
        ends = [e for e in r.get("ends", [])]
        pos = [Vector(e["position"]) if e.get("position") else None for e in ends]
        base = dict(zone=r.get("zone"), note=r.get("note", ""))
        if r.get("kind") == "poutre" and len(pos) == 2:
            for tag, p, e in zip("AB", pos, ends):
                if p is not None:
                    empty("%s.%s" % (r["name"], tag), p, 0.1,
                          dict(base, ecart_m=e.get("miss_m"), methode=e.get("method", "")))
            if pos[0] is not None and pos[1] is not None:
                a, b = pos
                axis = b - a
                if axis.length > 0.01:
                    mesh = bpy.data.meshes.new(r["name"])
                    h, w = 0.2, 0.1  # section d'un IPN 200, à ajuster
                    x = axis.normalized()
                    up = Vector((0, 0, 1))
                    y = up.cross(x)
                    if y.length < 1e-3:
                        y = Vector((0, 1, 0)).cross(x)
                    y.normalize()
                    z = x.cross(y)
                    verts = []
                    for p in (a, b):
                        for sy, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                            verts.append(p + y * (sy * w / 2) + z * (sz * h / 2))
                    faces = [(0, 1, 2, 3), (7, 6, 5, 4), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
                    mesh.from_pydata([tuple(v) for v in verts], [], faces)
                    mesh.update()
                    o = bpy.data.objects.new(r["name"], mesh)
                    o["longueur_m"] = round(axis.length, 3)
                    o["zone"] = r.get("zone") if r.get("zone") is not None else -1
                    coll.objects.link(o)
                    o.parent = room
                    o.hide_render = True
            count += 1
        elif pos and pos[0] is not None:
            e = ends[0]
            empty(r["name"], pos[0], 0.15, dict(base, ecart_m=e.get("miss_m"), methode=e.get("method", "")))
            count += 1
    return count


def _find_layer_collection(lc, name):
    if lc.collection.name == name:
        return lc
    for child in lc.children:
        found = _find_layer_collection(child, name)
        if found is not None:
            return found
    return None


classes = (
    LEDWALL_OT_import_capture,
    LEDWALL_OT_create_room,
    LEDWALL_OT_project_photo,
    LEDWALL_OT_extend_room,
    LEDWALL_OT_create_led,
    LEDWALL_OT_create_viewer,
    LEDWALL_OT_update_camera,
    LEDWALL_OT_view_from,
    LEDWALL_OT_render_content,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.app.handlers.depsgraph_update_post.append(_follow_viewer)
    bpy.app.handlers.frame_change_post.append(_follow_viewer)


def unregister():
    for h in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.frame_change_post):
        if _follow_viewer in h:
            h.remove(_follow_viewer)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
