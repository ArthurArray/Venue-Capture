# SPDX-License-Identifier: GPL-3.0-or-later
"""Interface : onglet « LED Wall » dans la barre latérale de la vue 3D (touche N)."""

import bpy

from . import geometry as geo


class _Base:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "LED Wall"


class LEDWALL_PT_room(_Base, bpy.types.Panel):
    bl_label = "1. Salle (photo)"
    bl_idname = "LEDWALL_PT_room"

    def draw(self, context):
        p = context.scene.ledwall
        col = self.layout.column()
        col.operator("ledwall.import_capture", icon="IMPORT")
        if p.capture_name:
            box = col.box()
            box.label(text="Capture : " + p.capture_name, icon="CHECKMARK")
            box.label(text=p.capture_info)
        col.separator()
        col.template_ID(p, "photo", open="image.open")
        col.prop(p, "photo_camera")
        if p.photo_camera is None:
            col.label(text="Sans caméra : une caméra sera créée", icon="INFO")
        col.separator()
        col.prop(p, "room_width")
        col.prop(p, "room_height")
        col.prop(p, "room_depth")
        col.prop(p, "subdivisions")
        col.prop(p, "eye_height")
        col.separator()
        col.operator("ledwall.create_room", icon="MESH_CUBE")
        col.operator("ledwall.project_photo", icon="IMAGE_DATA")
        col.label(text="Ajustez W, H, D (ou déplacez l'empty « Salle »)")
        col.label(text="jusqu'à ce que les arêtes collent à la photo.")


class LEDWALL_PT_extension(_Base, bpy.types.Panel):
    bl_label = "2. Extension"
    bl_idname = "LEDWALL_PT_extension"

    def draw(self, context):
        p = context.scene.ledwall
        col = self.layout.column()
        col.prop(p, "ext_source", expand=True)
        col.prop(p, "ext_depth")
        if p.ext_source == "SCAN":
            box = col.box()
            box.prop(p, "scan_collection")
            box.prop(p, "scan_slab")
            box.prop(p, "scan_mode", expand=True)
            box.prop(p, "scan_envelope")
        col.prop(p, "strip_depth")
        col.prop(p, "strip_mode", expand=True)
        col.operator("ledwall.extend_room", icon="FORWARD")


class LEDWALL_PT_led(_Base, bpy.types.Panel):
    bl_label = "3. Mur LED"
    bl_idname = "LEDWALL_PT_led"

    def draw(self, context):
        p = context.scene.ledwall
        col = self.layout.column()
        col.prop(p, "cab_preset")
        custom = col.column()
        custom.enabled = p.cab_preset == "CUSTOM"
        row = custom.row(align=True)
        row.prop(p, "cab_w_mm", text="Dalle L")
        row.prop(p, "cab_h_mm", text="H")
        custom.prop(p, "pitch_mm")
        row = custom.row(align=True)
        row.prop(p, "cab_px_w", text="Px L")
        row.prop(p, "cab_px_h", text="Px H")
        col.prop(p, "auto_fit")
        sub = col.row(align=True)
        sub.enabled = not p.auto_fit
        sub.prop(p, "cols")
        sub.prop(p, "rows")
        col.prop(p, "led_offset_x")
        col.prop(p, "led_bottom")

        lay = geo.led_layout(p)
        box = col.box()
        box.label(text=f"{lay['cols']} x {lay['rows']} dalles = {lay['cols'] * lay['rows']}")
        box.label(text=f"Taille : {lay['width']:.2f} x {lay['height']:.2f} m")
        box.label(text=f"Résolution : {lay['res_x']} x {lay['res_y']} px")
        box.label(text=f"Distance de vision min. ≈ {p.pitch_mm:.1f} m")
        if lay["width"] > p.room_width + 1e-6 or lay["height"] + p.led_bottom > p.room_height + 1e-6:
            box.label(text="Le mur LED dépasse le mur du fond", icon="ERROR")
        col.operator("ledwall.create_led", icon="MESH_GRID")


class LEDWALL_PT_audience(_Base, bpy.types.Panel):
    bl_label = "4. Public et point de vue"
    bl_idname = "LEDWALL_PT_audience"

    def draw(self, context):
        p = context.scene.ledwall
        col = self.layout.column()
        col.operator("ledwall.create_audience_zone", icon="COMMUNITY")
        col.prop(p, "audience_zone")
        if p.audience_zone is not None:
            col.label(text="Ajustez la zone en mode Édition (vue de dessus)")
        col.prop(p, "eye_height")
        col.prop(p, "audience_spacing")
        col.prop(p, "audience_criterion", expand=True)
        col.prop(p, "audience_threshold")
        col.operator("ledwall.best_viewpoint", icon="PIVOT_CURSOR")
        col.operator("ledwall.analyze_audience", icon="VIEWZOOM")
        if p.audience_stats:
            box = col.box()
            for line in p.audience_stats.split("|"):
                box.label(text=line)
            box.label(text=f"Carte au sol : vert 0°, jaune {p.audience_threshold / 2:g}°, "
                           f"rouge {p.audience_threshold:g}° et plus")
        if p.audience_depths:
            box = col.box()
            box.label(text="Décalage pour 90 % du public selon E :")
            for line in p.audience_depths.split("|"):
                box.label(text=line)
            box.label(text=p.audience_advice, icon="INFO")
            box.label(text="Au-delà, plus de profondeur ne coûte presque rien.")


class LEDWALL_PT_lights(_Base, bpy.types.Panel):
    bl_label = "5. Éclairages animés (BPM)"
    bl_idname = "LEDWALL_PT_lights"

    def draw(self, context):
        from . import lighting
        p = context.scene.ledwall
        col = self.layout.column()
        col.operator("ledwall.add_led_bars", icon="LIGHT_AREA")
        col.operator("ledwall.add_fixture_row", icon="LIGHT_SPOT")
        row = col.row(align=True)
        row.operator("ledwall.add_fixture", text="Lyre au curseur").kind = "LYRE"
        row.operator("ledwall.add_fixture", text="PAR").kind = "PAR"
        row.operator("ledwall.add_fixture", text="Barre").kind = "BARRE"
        fxs = lighting.fixtures()
        col.label(text=f"{len(fxs)} projecteur(s)")
        col.prop(p, "light_gain")
        col.operator("ledwall.refresh_lightable", icon="SHADING_RENDERED")
        row = col.row(align=True)
        row.prop(p, "halo")
        sub = row.row(align=True)
        sub.active = p.halo
        sub.prop(p, "halo_strength", text="Force")
        row.operator("ledwall.set_halo", text="", icon="CHECKMARK")

        box = col.box()
        box.label(text="Boucle", icon="TIME")
        row = box.row(align=True)
        row.prop(p, "bpm")
        row.prop(p, "loop_beats")
        box.prop(p, "loop_fps")
        n, _fpb, bpm = lighting.loop_frames(context.scene)
        sc = context.scene
        fps = sc.render.fps / sc.render.fps_base
        box.label(text=f"{n} images à {fps:g} im/s"
                  + (f", BPM effectif {bpm:.2f}" if abs(bpm - p.bpm) > 0.01 else ""))

        box = col.box()
        box.label(text="Effet", icon="MOD_WAVE")
        box.prop(p, "fx_scope", expand=True)
        box.prop(p, "fx_effect")
        box.prop(p, "fx_rate")
        if p.fx_effect in ("FONDU", "BALAYAGE", "COULEUR"):
            box.prop(p, "fx_offset")
        elif p.fx_effect in ("PIX_CHASE", "PIX_FILL"):
            box.prop(p, "fx_offset", text="Continu sur toute la rangée")
        if p.fx_effect == "PIX_CHASE":
            box.prop(p, "fx_pix_width")
        if p.fx_effect == "BALAYAGE":
            box.prop(p, "fx_amplitude")
        box.operator("ledwall.apply_effect", icon="PLAY")
        box.operator("ledwall.clear_effect", icon="X")
        col.label(text="Les effets s'additionnent : intensité, couleur et")
        col.label(text="mouvement sont trois pistes séparées.")


class LEDWALL_PT_render(_Base, bpy.types.Panel):
    bl_label = "6. Spectateur et rendu"
    bl_idname = "LEDWALL_PT_render"

    def draw(self, context):
        p = context.scene.ledwall
        col = self.layout.column()
        col.operator("ledwall.create_viewer", icon="HIDE_OFF")
        col.prop(p, "viewer")
        col.prop(p, "auto_update")
        col.operator("ledwall.update_camera", icon="FILE_REFRESH")

        led, viewer = p.led_object, p.viewer
        if led and viewer:
            params = geo.offaxis_params(led, viewer.matrix_world.translation)
            box = col.box()
            if params is None:
                box.label(text="Le spectateur est derrière le mur LED", icon="ERROR")
            else:
                d, e = params["distance"], p.ext_depth
                box.label(text=f"Distance œil-mur d : {d:.2f} m")
                box.label(text=f"Focale : {params['lens']:.1f} mm (capteur 36 mm)")
                box.label(text=f"Erreur du fond pour 1 m de déplacement : {e / (d + e):.2f} m")

        row = col.row(align=True)
        row.operator("ledwall.view_from", text="Vue photo").which = "PHOTO"
        row.operator("ledwall.view_from", text="Vue caméra LED").which = "LED"
        col.separator()
        col.prop(p, "output_path")
        col.operator("ledwall.render_content", icon="RENDER_STILL")

        box = col.box()
        box.label(text="Export Resolume Arena", icon="SEQUENCE")
        box.prop(p, "export_format", expand=True)
        box.prop(p, "export_path")
        if p.export_format == "DXV":
            box.prop(p, "ffmpeg_path")
            box.prop(p, "keep_png")
        sc = context.scene
        rate = sc.render.fps / sc.render.fps_base
        box.label(text=f"Images {sc.frame_start} à {sc.frame_end}, {rate:g} im/s")
        box.operator("ledwall.export_resolume", icon="RENDER_ANIMATION")


classes = (LEDWALL_PT_room, LEDWALL_PT_extension, LEDWALL_PT_led, LEDWALL_PT_audience,
           LEDWALL_PT_lights, LEDWALL_PT_render)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
