"""Vérité terrain : la vraie salle prolongée, vue par la caméra hors-axe du test."""
import json, os, sys
import bpy
from mathutils import Matrix
sys.path.insert(0, os.path.dirname(__file__))
import synth_venue as sv
P = json.load(open(sys.argv[1])); out = sys.argv[2]
sc = sv.build_venue(P["depth"], os.path.dirname(out), boards=False)
sc.cycles.samples = 8
cam = bpy.data.cameras.new("gt"); co = bpy.data.objects.new("gt", cam); sc.collection.objects.link(co)
cam.lens, cam.shift_x, cam.shift_y = P["lens"], P["shift_x"], P["shift_y"]
cam.sensor_fit = P["sensor_fit"]; cam.sensor_width = cam.sensor_height = 36.0
cam.clip_start, cam.clip_end = P["clip_start"], P["clip_start"] + 1000
co.matrix_world = Matrix(P["matrix_world"]); sc.camera = co
sc.render.resolution_x, sc.render.resolution_y = P["res"]
sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_depth = "16"
sc.render.filepath = out
bpy.ops.render.render(write_still=True)
