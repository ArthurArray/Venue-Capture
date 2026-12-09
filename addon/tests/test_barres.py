# Test headless (module pip bpy ≥ 4.2) : python test_barres.py <chemin de addon/>
# Barres LED pixel-mappées, effets de pixels au BPM, 50 im/s, halo.
import sys, os, math
SCR = sys.argv[1]; sys.path.insert(0, SCR)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out", "barres"); os.makedirs(OUT, exist_ok=True)
import bpy, numpy as np
bpy.ops.wm.read_factory_settings(use_empty=True)
import ledwall_extension as addon
addon.register()
from ledwall_extension import geometry as geo, lighting as L, ledbars as B
sc = bpy.context.scene
sc.render.engine = "CYCLES"; sc.cycles.samples = 8; sc.cycles.device = "CPU"
sc.view_settings.view_transform = "Standard"
if hasattr(sc.render, "compositor_device"): sc.render.compositor_device = "CPU"   # headless
# photo : salle sombre (béton gris foncé, damier léger)
N = 256; ii, jj = np.meshgrid(np.arange(N), np.arange(N))
c = 0.06 + 0.03 * ((ii // 32 + jj // 32) % 2)
pix = np.stack([c, c, c, np.ones_like(c)], -1)
img = bpy.data.images.new("photo", N, N); img.pixels = pix.ravel()
img.filepath_raw = os.path.join(OUT, "photo.png"); img.file_format = "PNG"; img.save()
p = sc.ledwall
p.photo = bpy.data.images.load(os.path.join(OUT, "photo.png"))
p.room_width, p.room_height, p.room_depth, p.ext_depth = 6.0, 3.0, 8.0, 12.0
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

# halo sans LED : la photo (sous le seuil) n'est pas touchée
p.halo = False; ref = content("sans_halo.png")
B.set_halo(sc, True, 1.0); halo = content("halo_sans_led.png")
print("halo sans LED : écart", round(np.abs(halo - ref).mean() * 100, 3), "%")
assert np.abs(halo - ref).mean() < 0.003
p.halo = True

# lignes de fuite aux 4 arêtes : 12 barres de 1 m par arête, 50 im/s
r = bpy.ops.ledwall.add_led_bars(layout="FUITE", edges="TOUTES", length=1.0, style="DIFFUSE")
assert r == {"FINISHED"}
bars = [f for f in L.fixtures() if L.is_bar(f)]
print("barres", len(bars)); assert len(bars) == 48
assert sc.render.fps == 50
ranks, n = L._groups(bars); assert n == 12, n
room_inv = p.room_empty.matrix_world.inverted()
for f in bars:
    y = (room_inv @ f.matrix_world.translation).y
    assert p.room_depth < y < p.room_depth + p.ext_depth
    # axe de la barre le long de la profondeur, face vers l'intérieur
    ax = (room_inv.to_3x3() @ f.matrix_world.to_3x3()) @ __import__("mathutils").Vector((1, 0, 0))
    assert abs(abs(ax.y) - 1) < 1e-6
# drivers : expressions simples (pas besoin d'autoriser les scripts)
lamps = [c for f in bars for c in f.children if c.type == "LIGHT"]
for l in lamps:
    for d in l.data.animation_data.drivers:
        assert d.driver.is_simple_expression, d.driver.expression
for f in bars:
    for c in f.children:
        for m in getattr(c.data, "materials", []) or []:
            if m.node_tree.animation_data:
                for d in m.node_tree.animation_data.drivers:
                    assert d.driver.is_simple_expression
# énergie des lampes = puissance quand la barre est pleine, 0 éteinte
f0 = bars[0]; kids = [c for c in f0.children if c.type == "LIGHT"]
def energy():
    f0.update_tag()
    for c in kids: c.data.update_tag()
    bpy.context.view_layer.update()
    return sum(c.data.energy for c in kids)
print("énergie pleine", round(energy(), 2), "puissance", f0["puissance"])
assert abs(energy() - f0["puissance"]) < 1e-3
f0["remplissage"] = 0.5; assert abs(energy() - f0["puissance"] / 2) < 1e-3
f0["remplissage"] = 0.0; assert energy() < 1e-6
f0["largeur"] = 0.25; f0["position"] = 0.5; e = energy(); print("segment 1/4", round(e, 2))
assert 0.1 * f0["puissance"] < e < 0.5 * f0["puissance"]
f0["remplissage"], f0["largeur"] = 1.0, 0.0

# boucle 120 BPM, 8 temps à 50 im/s : 200 images
p.bpm, p.loop_beats = 120.0, 8
n_fr, fpb, bpm = L.loop_frames(sc); print("boucle", n_fr, fpb); assert n_fr == 200 and fpb == 25
# chenillard pixels continu sur la rangée : 1 passage en 8 temps, de l'avant vers le fond
p.fx_scope, p.fx_effect, p.fx_rate, p.fx_offset, p.fx_pix_width = "TOUS", "PIX_CHASE", "8", True, 0.6
assert bpy.ops.ledwall.apply_effect() == {"FINISHED"}
assert (sc.frame_start, sc.frame_end) == (1, 200)
line = sorted([f for f in bars if f.name in {b.name for b in bars[:12]}], key=lambda f: f["groupe"])
prev = -1
for fr in (20, 70, 120, 170):
    sc.frame_set(fr)
    lit = [k for k, f in enumerate(line) if -0.3 <= f["position"] <= 1.3]
    print("image", fr, "barre allumée", lit)
    assert lit and min(lit) >= prev; prev = min(lit)
# remplissage et scintillement : clés présentes, puis effacer les pixels
p.fx_effect, p.fx_rate, p.fx_offset = "PIX_FILL", "2", False
assert bpy.ops.ledwall.apply_effect() == {"FINISHED"}
sc.frame_set(1 + 25); a = bars[3]["remplissage"]; sc.frame_set(1 + 37); b = bars[3]["remplissage"]
print("remplissage", round(a, 3), round(b, 3)); assert abs(a - 0.5) < 0.03 and b > a
p.fx_effect, p.fx_rate = "PIX_SCINT", "0.25"
assert bpy.ops.ledwall.apply_effect() == {"FINISHED"}
seeds = set()
for fr in range(1, 51):
    sc.frame_set(fr); seeds.add(bars[0]["graine"])
print("tirages en 2 temps", len(seeds)); assert len(seeds) == 8
bpy.ops.ledwall.clear_effect(what="PIXELS")
assert bars[0]["scintillement"] == 0.0 and bars[0]["remplissage"] == 1.0
# un effet de pixels sans barre : refusé ; balayage : ne touche pas les barres
p.fx_effect, p.fx_rate = "BALAYAGE", "4"; bpy.ops.ledwall.apply_effect()
assert not (bars[0].animation_data and any(c.data_path == "rotation_euler"
                                           for c in L._fcurves(bars[0].animation_data)))
# portiques en pixels visibles, rouge orangé
r = bpy.ops.ledwall.add_led_bars(layout="PORTIQUES", count=4, style="PIXELS", margin=0.45,
                                 color=(1.0, 0.25, 0.05), pixels_per_m=40)
assert r == {"FINISHED"}
frames = [f for f in L.fixtures() if L.is_bar(f)][48:]
assert len(frames) == 16 and len({f["groupe"] for f in frames}) == 4

# rendus d'exemple du contenu LED (lignes de fuite + portiques)
p.cab_px_w = p.cab_px_h = 168; bpy.ops.ledwall.create_led()
sc.cycles.samples = 64
try:
    sc.cycles.use_denoising = True
except Exception:
    pass
p.fx_scope = "TOUS"; p.fx_effect, p.fx_rate, p.fx_offset = "PIX_CHASE", "4", True
p.fx_pix_width = 1.5
bpy.ops.ledwall.apply_effect()
p.fx_effect, p.fx_rate = "PULSE", "1"; bpy.ops.ledwall.apply_effect()
for i, fr in enumerate((1, 40, 90, 140)):
    sc.frame_set(fr); content(f"barres_image_{fr:03d}.png")
print("BARRES OK")
