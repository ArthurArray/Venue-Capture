# SPDX-License-Identifier: GPL-3.0-or-later
"""Export du contenu LED pour Resolume Arena : H.264, DXV ou séquence PNG.

- H.264 : encodé directement par Blender (MP4), image clé chaque seconde.
- DXV : rendu en séquence PNG puis encodé par un FFmpeg externe (7.0 ou plus,
  encodeur « dxv », qualité DXT1 « Normal Quality » sans alpha).
- Séquence PNG : à convertir dans Resolume Alley (DXV3 High Quality possible).
"""

import contextlib
import glob
import os
import shutil
import subprocess

import bpy

from . import geometry as geo
from . import operators as ops


@contextlib.contextmanager
def led_render_setup(scene):
    """Caméra LED, résolution du mur, salle réelle et plan LED masqués ; tout est restauré."""
    props = scene.ledwall
    led = props.led_object
    ops.update_led_camera(scene)
    r, ims = scene.render, scene.render.image_settings
    saved = {
        "camera": scene.camera,
        "res": (r.resolution_x, r.resolution_y, r.resolution_percentage),
        "filepath": r.filepath,
        "use_ext": r.use_file_extension,
        "media": getattr(ims, "media_type", None),
        "fmt": ims.file_format,
        "color": (ims.color_mode, ims.color_depth),
        "ff": (r.ffmpeg.format, r.ffmpeg.codec, r.ffmpeg.constant_rate_factor,
               r.ffmpeg.ffmpeg_preset, r.ffmpeg.gopsize, r.ffmpeg.audio_codec),
        "view": scene.view_settings.view_transform,
    }
    frame = scene.frame_current
    auto = props.auto_update
    props.auto_update = False
    baked = bake_led_camera(scene)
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
        r.use_file_extension = True
        scene.view_settings.view_transform = "Standard"
        yield r
    finally:
        for obj in hidden:
            obj.hide_render = False
        if baked:
            clear_led_camera_bake(props.led_camera)
        props.auto_update = auto
        scene.frame_set(frame)
        ops.update_led_camera(scene)
        scene.camera = saved["camera"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = saved["res"]
        r.filepath = saved["filepath"]
        r.use_file_extension = saved["use_ext"]
        if saved["media"] is not None:
            ims.media_type = saved["media"]
        ims.file_format = saved["fmt"]
        with contextlib.suppress(TypeError):
            ims.color_mode, ims.color_depth = saved["color"]
        (r.ffmpeg.format, r.ffmpeg.codec, r.ffmpeg.constant_rate_factor,
         r.ffmpeg.ffmpeg_preset, r.ffmpeg.gopsize, r.ffmpeg.audio_codec) = saved["ff"]
        scene.view_settings.view_transform = saved["view"]


def bake_led_camera(scene):
    """Pose des clés sur la caméra LED, image par image, d'après la position du spectateur.

    Les handlers ne sont pas fiables pendant un rendu d'animation (le moteur
    évalue sa propre copie de la scène) : on fige donc la caméra hors-axe en
    animation avant le rendu. Renvoie False si le spectateur ne bouge pas.
    """
    props = scene.ledwall
    cam_obj, led, viewer = props.led_camera, props.led_object, props.viewer
    positions = []
    for f in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(f)
        positions.append((f, viewer.matrix_world.translation.copy()))
    moving = any((p - positions[0][1]).length > 1e-6 for _, p in positions)
    if not moving and not (led.animation_data and led.animation_data.action):
        scene.frame_set(scene.frame_start)
        ops.update_led_camera(scene)
        return False
    cam = cam_obj.data
    for f, pos in positions:
        scene.frame_set(f)
        params = geo.offaxis_params(led, pos)
        if params is None:
            continue
        geo.apply_offaxis(cam_obj, params)
        cam_obj.keyframe_insert("location", frame=f)
        cam_obj.keyframe_insert("rotation_euler", frame=f)
        for attr in ("lens", "shift_x", "shift_y", "clip_start"):
            cam.keyframe_insert(attr, frame=f)
    for owner in (cam_obj, cam):
        ad = owner.animation_data
        if ad and ad.action:
            _set_linear(ad)
    scene.frame_set(scene.frame_start)
    return True


def _set_linear(ad):
    curves = getattr(ad.action, "fcurves", None)
    if curves is None:  # Blender 5 : actions en couches
        curves = []
        for layer in ad.action.layers:
            for strip in layer.strips:
                bag = strip.channelbag(ad.action_slot)
                if bag:
                    curves.extend(bag.fcurves)
    for fc in curves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"


def clear_led_camera_bake(cam_obj):
    for owner in (cam_obj, cam_obj.data):
        ad = owner.animation_data
        if ad and ad.action:
            act = ad.action
            owner.animation_data_clear()
            if act.users == 0:
                bpy.data.actions.remove(act)


def _set_image(r, fmt):
    ims = r.image_settings
    if hasattr(ims, "media_type"):  # Blender 5.0 et plus
        ims.media_type = "VIDEO" if fmt == "FFMPEG" else "IMAGE"
    ims.file_format = fmt


def fps(scene):
    return scene.render.fps / scene.render.fps_base


def render_png_sequence(scene, folder, name):
    os.makedirs(folder, exist_ok=True)
    with led_render_setup(scene) as r:
        _set_image(r, "PNG")
        r.image_settings.color_mode = "RGB"
        r.image_settings.color_depth = "8"
        r.filepath = os.path.join(folder, name + "_####")
        bpy.ops.render.render(animation=True)
    return sorted(glob.glob(os.path.join(folder, name + "_*.png")))


def render_h264(scene, filepath_base):
    """MP4 H.264, qualité quasi sans perte, image clé chaque seconde (lecture et scrub fluides)."""
    os.makedirs(os.path.dirname(filepath_base) or ".", exist_ok=True)
    before = set(glob.glob(filepath_base + "*.mp4"))
    with led_render_setup(scene) as r:
        _set_image(r, "FFMPEG")
        r.ffmpeg.format = "MPEG4"
        r.ffmpeg.codec = "H264"
        r.ffmpeg.constant_rate_factor = "PERC_LOSSLESS"
        r.ffmpeg.ffmpeg_preset = "GOOD"
        r.ffmpeg.gopsize = max(1, round(fps(scene)))
        r.ffmpeg.audio_codec = "NONE"
        r.filepath = filepath_base
        bpy.ops.render.render(animation=True)
    after = set(glob.glob(filepath_base + "*.mp4")) - before
    return sorted(after)[-1] if after else None


def find_ffmpeg(path_setting):
    path = bpy.path.abspath(path_setting) if path_setting else ""
    if path and os.path.isfile(path):
        return path
    return shutil.which("ffmpeg")


def ffmpeg_has_dxv(ffmpeg):
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-h", "encoder=dxv"],
                             capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return "Resolume DXV" in out.stdout


def encode_dxv(ffmpeg, folder, name, rate, start, out_path):
    """Séquence PNG -> .mov DXV. Les dimensions sont complétées au multiple de 4 (blocs DXT)."""
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", f"{rate:g}", "-start_number", str(start),
        "-i", os.path.join(folder, name + "_%04d.png"),
        "-vf", "pad=ceil(iw/4)*4:ceil(ih/4)*4",
        "-c:v", "dxv", "-pix_fmt", "rgba", out_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "échec FFmpeg")
    return out_path


class LEDWALL_OT_export_resolume(bpy.types.Operator):
    bl_idname = "ledwall.export_resolume"
    bl_label = "Exporter pour Resolume"
    bl_description = ("Rend la plage d'images de la scène depuis la caméra LED, à la résolution "
                      "du mur, en H.264, DXV ou séquence PNG")

    @classmethod
    def poll(cls, context):
        p = context.scene.ledwall
        return p.led_object is not None and p.led_camera is not None and p.viewer is not None

    def execute(self, context):
        scene = context.scene
        p = scene.ledwall
        if geo.offaxis_params(p.led_object, p.viewer.matrix_world.translation) is None:
            self.report({"ERROR"}, "Le spectateur doit être devant le mur LED")
            return {"CANCELLED"}
        base = bpy.path.abspath(p.export_path)
        if base.startswith("//") or not os.path.isabs(base):
            self.report({"ERROR"}, "Enregistrez le .blend ou donnez un chemin absolu")
            return {"CANCELLED"}
        folder, name = os.path.split(base)
        name = name or "contenu_led"
        from . import lighting
        if p.loop_active and lighting.fixtures():
            lighting.refresh_lightable(context)
            name += f"_{p.bpm:g}bpm_{p.loop_beats}temps"
        rx, ry = int(p.led_object["res_x"]), int(p.led_object["res_y"])

        if p.export_format == "H264":
            if rx % 2 or ry % 2:
                self.report({"ERROR"}, f"H.264 exige des dimensions paires ({rx} x {ry})")
                return {"CANCELLED"}
            out = render_h264(scene, os.path.join(folder, name + "_"))
            if out is None:
                self.report({"ERROR"}, "Aucun fichier vidéo produit")
                return {"CANCELLED"}
            msg = out
        elif p.export_format == "PNG":
            frames = render_png_sequence(scene, os.path.join(folder, name + "_png"), name)
            msg = f"{len(frames)} images dans {os.path.join(folder, name + '_png')}"
        else:  # DXV
            ffmpeg = find_ffmpeg(p.ffmpeg_path)
            if not ffmpeg or not ffmpeg_has_dxv(ffmpeg):
                self.report({"ERROR"}, "DXV : il faut FFmpeg 7.0 ou plus (encodeur dxv). "
                            "Indiquez son chemin, ou exportez en PNG pour Resolume Alley")
                return {"CANCELLED"}
            tmp = os.path.join(folder, name + "_dxv_tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            render_png_sequence(scene, tmp, name)
            out = os.path.join(folder, name + "_dxv.mov")
            try:
                encode_dxv(ffmpeg, tmp, name, fps(scene), scene.frame_start, out)
            except RuntimeError as err:
                self.report({"ERROR"}, f"FFmpeg : {err}")
                return {"CANCELLED"}
            if not p.keep_png:
                shutil.rmtree(tmp, ignore_errors=True)
            msg = out
        n = scene.frame_end - scene.frame_start + 1
        self.report({"INFO"}, f"Export Resolume {rx} x {ry}, {n} image(s) : {msg}")
        return {"FINISHED"}


classes = (LEDWALL_OT_export_resolume,)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
