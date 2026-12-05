"""Test de bout en bout : .ledcap -> add-on 0.2 -> contenu LED, comparé à la vérité terrain.

Usage : python test_e2e.py <addon_parent_dir> <paquet.ledcap> <sortie> <gt.json>
Rend le contenu LED en mode v0.1 (bande de la photo maîtresse, 0,5 m, miroir)
et en mode Texture dédiée, puis la vraie salle prolongée (vérité terrain)
depuis la même caméra hors-axe.
"""
import json
import math
import os
import subprocess
import sys

ADDON_DIR, LEDCAP, OUT, GT_JSON = sys.argv[1:5]
os.makedirs(OUT, exist_ok=True)

import bpy  # noqa: E402

sys.path.insert(0, ADDON_DIR)
bpy.ops.wm.read_factory_settings(use_empty=True)
import ledwall_extension as addon  # noqa: E402

addon.register()
from ledwall_extension import operators as ops  # noqa: E402

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 8
scene.cycles.device = "CPU"
p = scene.ledwall
gt = json.load(open(GT_JSON))

res = bpy.ops.ledwall.import_capture(filepath=LEDCAP, import_venue=True)
print("[e2e] import:", res, p.capture_info)
print("[e2e] W H D =", round(p.room_width, 3), round(p.room_height, 3), round(p.room_depth, 3))
hero_gt = gt["shots"][0]["matrix_world"]
c = p.photo_camera.matrix_world.translation
err = math.dist(c, [hero_gt[0][3], hero_gt[1][3], hero_gt[2][3]])
print(f"[e2e] position caméra photo : écart {err * 1000:.1f} mm, focale {p.photo_camera.data.lens:.3f} mm")

p.ext_depth = 8.0
p.auto_fit = True
bpy.ops.ledwall.create_led()
bpy.ops.ledwall.create_viewer()
# même œil pour tous les rendus : la position réelle de la photo maîtresse
p.viewer.location = (hero_gt[0][3], hero_gt[1][3], hero_gt[2][3])
ops.update_led_camera(scene)

results = {}
for label, mode, strip in (("v01_bande_photo", "MIRROR", 0.5), ("v02_texture_dediee", "TEXTURE", 1.5)):
    p.strip_mode = mode
    p.strip_depth = strip
    bpy.ops.ledwall.extend_room()
    path = os.path.join(OUT, label + ".png")
    ops.render_led_content(bpy.context, path)
    results[label] = path
    print("[e2e] rendu", label)

cam = p.led_camera
cd = cam.data
led = p.led_object
params = dict(matrix_world=[list(r) for r in cam.matrix_world], lens=cd.lens, shift_x=cd.shift_x,
              shift_y=cd.shift_y, sensor_fit=cd.sensor_fit, clip_start=cd.clip_start,
              res=[int(led["res_x"]), int(led["res_y"])], depth=gt["D"] + p.ext_depth)
json.dump(params, open(os.path.join(OUT, "led_camera.json"), "w"))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scene_v02.blend"))

# export FBX du lieu entier (pour le stage design)
vcoll = bpy.data.collections.get("LED - Lieu entier (capture)")
if vcoll is not None:
    lc = ops._find_layer_collection(bpy.context.view_layer.layer_collection, vcoll.name)
    lc.exclude = False
    bpy.ops.object.select_all(action="DESELECT")
    for o in vcoll.objects:
        o.select_set(True)
    bpy.ops.export_scene.fbx(filepath=os.path.join(OUT, "lieu_entier.fbx"), use_selection=True,
                             path_mode="COPY", embed_textures=True)
    print("[e2e] FBX du lieu exporté")
