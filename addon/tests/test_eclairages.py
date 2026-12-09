# Test headless (module pip bpy ≥ 4.2) : python test_eclairages.py <chemin de addon/>
import sys, os, math
SCR = sys.argv[1]; sys.path.insert(0, SCR)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "lights"); os.makedirs(OUT, exist_ok=True)
import bpy, numpy as np
bpy.ops.wm.read_factory_settings(use_empty=True)
import ledwall_extension as addon
addon.register()
from ledwall_extension import geometry as geo, lighting as L
sc = bpy.context.scene
sc.render.engine = "CYCLES"; sc.cycles.samples = 16; sc.cycles.device = "CPU"
sc.view_settings.view_transform = "Standard"
sc.render.fps = 25; sc.ledwall.loop_fps = "25"
# photo : damier gris
N = 256; ii, jj = np.meshgrid(np.arange(N), np.arange(N))
c = 0.25 + 0.2 * ((ii // 32 + jj // 32) % 2)
pix = np.stack([c, c, c, np.ones_like(c)], -1)
img = bpy.data.images.new("photo", N, N); img.pixels = pix.ravel()
img.filepath_raw = os.path.join(OUT, "photo.png"); img.file_format = "PNG"; img.save()
p = sc.ledwall
p.photo = bpy.data.images.load(os.path.join(OUT, "photo.png"))
p.room_width, p.room_height, p.room_depth, p.ext_depth = 6.0, 3.0, 8.0, 8.0
assert bpy.ops.ledwall.create_room() == {"FINISHED"}
assert bpy.ops.ledwall.extend_room() == {"FINISHED"}
assert bpy.ops.ledwall.create_led() == {"FINISHED"}
p.cab_px_w = p.cab_px_h = 48; bpy.ops.ledwall.create_led()
p.photo_camera.location = (0, 1.0, 1.6)
assert bpy.ops.ledwall.create_viewer() == {"FINISHED"}

def content(name):
    p.output_path = os.path.join(OUT, name)
    assert bpy.ops.ledwall.render_content() == {"FINISHED"}
    im = bpy.data.images.load(p.output_path); im.colorspace_settings.name = "Non-Color"
    return np.array(im.pixels[:]).reshape(im.size[1], im.size[0], 4)[..., :3]

ref = content("sans_projecteur.png")
# rangée de lyres, deux côtés, 4 en profondeur
r = bpy.ops.ledwall.add_fixture_row(kind="LYRE", count=4, side="DEUX", height="PLAFOND")
assert r == {"FINISHED"}
fxs = L.fixtures(); assert len(fxs) == 8
assert all(p.room_depth < (p.room_empty.matrix_world.inverted() @ f.matrix_world.translation).y < p.room_depth + p.ext_depth for f in fxs)
assert bpy.data.worlds["LED - Monde noir"] == sc.world
# éteints : image inchangée (prolongation éclairable mais sans lumière)
for f in fxs: f["intensite"] = 0.0
off = content("eteints.png")
print("écart éteints vs sans projecteur", round(np.abs(off - ref).mean() * 100, 3), "%")
assert np.abs(off - ref).mean() < 0.01
for f in fxs: f["intensite"] = 1.0
on = content("allumes.png")
print("gain de lumière allumés", round((on.mean() - ref.mean()) * 100, 2), "%")
assert on.mean() > ref.mean() + 0.01
# boucle : 120 BPM, 8 temps, 25 im/s -> 100 images
p.bpm, p.loop_beats = 120.0, 8
n, fpb, bpm = L.loop_frames(sc); print("boucle", n, fpb, bpm); assert n == 100 and abs(fpb - 12.5) < 1e-9
p.fx_effect, p.fx_rate = "CHASE", "1"
assert bpy.ops.ledwall.apply_effect() == {"FINISHED"}
assert (sc.frame_start, sc.frame_end) == (1, 100)
# chase : au temps k (image 1 + k*12.5), le projecteur k est le plus fort
for k in range(8):
    sc.frame_set(1 + math.ceil(k * 12.5))
    vals = [f["intensite"] for f in fxs]
    assert max(range(8), key=lambda i: vals[i]) == k, (k, vals)
# boucle sans couture : clé image 1 == valeur calculée à 101 (début de boucle suivante)
p.fx_effect, p.fx_rate, p.fx_offset = "BALAYAGE", "4", True
assert bpy.ops.ledwall.apply_effect() == {"FINISHED"}
p.fx_effect, p.fx_rate = "COULEUR", "8"
assert bpy.ops.ledwall.apply_effect() == {"FINISHED"}
sc.frame_set(1); a = fxs[0].rotation_euler.copy(); ca = list(fxs[0]["couleur"])
sc.frame_set(100); b = fxs[0].rotation_euler.copy()
sc.frame_set(2); c2 = fxs[0].rotation_euler.copy()
jump = (a.to_matrix().to_quaternion().rotation_difference(b.to_matrix().to_quaternion())).angle
step = (a.to_matrix().to_quaternion().rotation_difference(c2.to_matrix().to_quaternion())).angle
print("raccord de boucle", round(jump, 4), "pas normal", round(step, 4))
assert jump < 1.5 * step + 1e-6
# 1 temps = 12,5 images : l'intensité (chase) est restée, le mouvement s'ajoute
sc.frame_set(1); assert fxs[0]["intensite"] > 0.9
# 128 BPM à 25 im/s : 93,75 -> 94 images, BPM effectif annoncé
p.bpm = 128.0; n, fpb, bpm = L.loop_frames(sc); print("128 bpm ->", n, round(bpm, 2)); assert n == 94
p.bpm = 120.0
# strobe : un éclair d'une image par 1/4 temps
p.fx_effect, p.fx_rate = "STROBE", "0.25"; bpy.ops.ledwall.apply_effect()
flashes = 0
for f in range(1, 101):
    sc.frame_set(f); flashes += fxs[0]["intensite"] > 0.5
print("éclairs strobe", flashes); assert flashes == 32
# effacer le mouvement
bpy.ops.ledwall.clear_effect(what="MOUVEMENT")
sc.frame_set(50); assert abs(fxs[0].rotation_euler.y) < 1e-6
# re-prolonger : les matériaux restent éclairables
bpy.ops.ledwall.extend_room()
mats = {m for o in bpy.data.collections[geo.COLL_EXT].objects for m in o.data.materials}
assert all(m.node_tree.nodes.get(L.DIFFUSE_NODE) for m in mats), "matériaux non éclairables"
# rendu illustratif d'une image de chase avec faisceaux
p.fx_effect, p.fx_rate = "CHASE", "1"; bpy.ops.ledwall.apply_effect()
p.fx_effect, p.fx_rate = "BALAYAGE", "4"; bpy.ops.ledwall.apply_effect()
p.fx_effect, p.fx_rate = "COULEUR", "8"; bpy.ops.ledwall.apply_effect()
p.fx_effect, p.fx_rate = "FONDU", "2"; bpy.ops.ledwall.apply_effect()
p.cab_px_w = p.cab_px_h = 160; bpy.ops.ledwall.create_led()
sc.cycles.samples = 48
for f in (1, 14, 26, 39):
    sc.frame_set(f); content(f"chase_image_{f:03d}.png")
# export : nom avec BPM et temps, boucle de 100 images
sc.cycles.samples = 4; p.cab_px_w = p.cab_px_h = 24; bpy.ops.ledwall.create_led()
p.export_format = "PNG"; p.export_path = os.path.join(OUT, "resolume", "contenu")
assert bpy.ops.ledwall.export_resolume() == {"FINISHED"}
d = os.path.join(OUT, "resolume", "contenu_120bpm_8temps_png")
print("export", d, len(os.listdir(d))); assert len(os.listdir(d)) == 100
print("LIGHTS OK")
