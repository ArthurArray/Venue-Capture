# SPDX-License-Identifier: GPL-3.0-or-later
"""Paramètres de l'add-on, stockés dans la scène (sauvegardés avec le .blend)."""

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)


def _is_camera(self, obj):
    return obj.type == "CAMERA"


def _is_empty(self, obj):
    return obj.type == "EMPTY"


def _is_mesh(self, obj):
    return obj.type == "MESH"



CAB_PRESETS = {
    "P29_500": (500.0, 500.0, 2.976, 168, 168),
    "P29_1000": (500.0, 1000.0, 2.976, 168, 336),
}


def _apply_preset(self, context):
    vals = CAB_PRESETS.get(self.cab_preset)
    if vals:
        self.cab_w_mm, self.cab_h_mm, self.pitch_mm, self.cab_px_w, self.cab_px_h = vals
    else:  # personnalisée : pixels recalculés depuis la taille et le pitch
        self.cab_px_w = self.cab_px_h = 0

class LEDWALL_PG_surface_tex(bpy.types.PropertyGroup):
    """Texture orthogonale d'une surface, issue d'une capture Venue Capture (.vcap)."""

    key: StringProperty(name="Surface")
    image: PointerProperty(name="Texture", type=bpy.types.Image)
    origin: FloatVectorProperty(name="Origine", size=3, unit="LENGTH")
    u: FloatVectorProperty(name="Axe U", size=3, unit="LENGTH")
    v: FloatVectorProperty(name="Axe V", size=3, unit="LENGTH")


def _apply_fps(scene):
    from . import lighting
    lighting.set_fps(scene)


class LEDWALL_PG_settings(bpy.types.PropertyGroup):
    # --- 1. Salle -----------------------------------------------------------
    photo: PointerProperty(
        name="Photo",
        type=bpy.types.Image,
        description="Photo de la salle, prise depuis le point de vue du public",
    )
    photo_camera: PointerProperty(
        name="Caméra photo",
        type=bpy.types.Object,
        poll=_is_camera,
        description="Caméra calibrée sur la photo (fSpy ou réglage manuel). "
        "Vide : une caméra est créée",
    )
    room_width: FloatProperty(name="Largeur (W)", default=6.0, min=0.5, unit="LENGTH")
    room_height: FloatProperty(name="Hauteur (H)", default=3.0, min=0.5, unit="LENGTH")
    room_depth: FloatProperty(
        name="Profondeur (D)",
        default=8.0,
        min=0.5,
        unit="LENGTH",
        description="Distance du mur d'entrée au mur du fond (où se trouve le LED)",
    )
    subdivisions: IntProperty(
        name="Subdivisions",
        default=32,
        min=2,
        max=256,
        description="Finesse des grilles ; plus c'est fin, plus la reprojection "
        "perspective est exacte",
    )

    # --- 2. Extension -------------------------------------------------------
    ext_depth: FloatProperty(
        name="Profondeur ajoutée (E)",
        default=8.0,
        min=0.1,
        unit="LENGTH",
        description="Profondeur virtuelle ajoutée derrière le mur du fond",
    )
    strip_depth: FloatProperty(
        name="Bande échantillonnée",
        default=0.5,
        min=0.05,
        unit="LENGTH",
        description="Profondeur de la bande de photo, devant le mur du fond, "
        "répétée sur toute l'extension",
    )
    strip_mode: EnumProperty(
        name="Répétition",
        items=[
            ("MIRROR", "Miroir", "Répète la bande en miroir (sans couture)"),
            ("REPEAT", "Répéter", "Répète la bande telle quelle (motifs réguliers)"),
            ("TEXTURE", "Texture dédiée",
             "Utilise les textures orthogonales nettes d'une capture Venue Capture (.vcap), "
             "répétées en miroir"),
        ],
        default="MIRROR",
    )

    # --- Extension depuis le scan détaillé ----------------------------------
    ext_source: EnumProperty(
        name="Source de l'extension",
        items=[
            ("BOX", "Boîte", "Prolonge la boîte de 6 faces (photo, bande ou texture dédiée)"),
            ("SCAN", "Scan détaillé", "Prolonge le vrai maillage texturé du lieu "
             "(moulures, poutres, piliers, relief), la boîte bouche les trous"),
        ],
        default="BOX",
    )
    scan_collection: PointerProperty(
        name="Scan", type=bpy.types.Collection,
        description="Collection du modèle détaillé ; vide = « LED - Lieu détaillé (capture) »",
    )
    scan_slab: FloatProperty(
        name="Tranche répétée", default=1.0, min=0.1, unit="LENGTH",
        description="Profondeur de scan, devant le mur du fond, répétée sur toute l'extension. "
        "En mode Répéter, donnez la travée du lieu (écart entre deux poutres ou piliers)",
    )
    scan_mode: EnumProperty(
        name="Répétition du scan",
        items=[
            ("MIRROR", "Miroir", "Sans couture au raccord, pour un lieu sans rythme marqué"),
            ("REPEAT", "Répéter", "Garde le rythme des travées (poutres, piliers, fenêtres)"),
        ],
        default="MIRROR",
    )
    scan_envelope: FloatProperty(
        name="Garder près des parois", default=0.75, min=0.0, unit="LENGTH",
        description="Ne prolonge que ce qui est à moins de cette distance des murs, sol et "
        "plafond (exclut sièges, régie, public). 0 = tout prolonger",
    )

    # --- Capture Venue Capture (.vcap) -------------------------------------------
    surface_textures: CollectionProperty(type=LEDWALL_PG_surface_tex)
    capture_name: StringProperty(name="Capture importée", default="")
    capture_info: StringProperty(name="Qualité de la capture", default="")

    # --- 3. Mur LED ---------------------------------------------------------
    cab_preset: EnumProperty(
        name="Dalle",
        items=[
            ("P29_500", "P2.9 500 x 500 (168 x 168 px)", "Dalle P2.9 (pitch réel 2,976 mm), 500 x 500 mm"),
            ("P29_1000", "P2.9 500 x 1000 (168 x 336 px)", "Dalle P2.9 (pitch réel 2,976 mm), 500 x 1000 mm"),
            ("CUSTOM", "Personnalisée", "Saisir taille, pitch et pixels à la main"),
        ],
        default="P29_500",
        update=_apply_preset,
    )
    cab_w_mm: FloatProperty(name="Largeur dalle (mm)", default=500.0, min=50.0)
    cab_h_mm: FloatProperty(name="Hauteur dalle (mm)", default=500.0, min=50.0)
    pitch_mm: FloatProperty(name="Pitch (mm)", default=2.976, min=0.3, precision=3)
    cab_px_w: IntProperty(
        name="Px / dalle (larg.)",
        default=168,
        min=0,
        description="Valeur fabricant ; 0 = calculé depuis la taille et le pitch",
    )
    cab_px_h: IntProperty(
        name="Px / dalle (haut.)",
        default=168,
        min=0,
        description="Valeur fabricant ; 0 = calculé depuis la taille et le pitch",
    )
    auto_fit: BoolProperty(
        name="Ajuster au mur du fond",
        default=True,
        description="Le plus grand nombre de dalles entières qui tient dans le mur du fond",
    )
    cols: IntProperty(name="Colonnes", default=10, min=1)
    rows: IntProperty(name="Rangées", default=6, min=1)
    led_offset_x: FloatProperty(name="Décalage X", default=0.0, unit="LENGTH")
    led_bottom: FloatProperty(
        name="Bas du mur LED", default=0.0, min=0.0, unit="LENGTH",
        description="Hauteur du bas du mur LED par rapport au sol",
    )

    # --- 4. Rendu -----------------------------------------------------------
    eye_height: FloatProperty(name="Hauteur d'œil (public)", default=1.6, min=0.1, unit="LENGTH")
    auto_update: BoolProperty(
        name="Suivre le spectateur",
        default=True,
        description="Recalcule la caméra hors-axe dès que le spectateur bouge",
    )
    export_format: EnumProperty(
        name="Format Resolume",
        items=[
            ("H264", "H.264", "MP4 H.264 encodé par Blender, quasi sans perte"),
            ("DXV", "DXV", "Codec natif Resolume (DXT1), via FFmpeg 7 ou plus"),
            ("PNG", "PNG", "Séquence d'images, à convertir dans Resolume Alley"),
        ],
        default="H264",
    )
    export_path: StringProperty(
        name="Export",
        default="//resolume/contenu_led",
        subtype="FILE_PATH",
        description="Dossier et nom de base des fichiers exportés",
    )
    ffmpeg_path: StringProperty(
        name="FFmpeg",
        default="",
        subtype="FILE_PATH",
        description="Exécutable FFmpeg 7 ou plus, pour le DXV ; vide = celui du système",
    )
    keep_png: BoolProperty(
        name="Garder les PNG",
        default=False,
        description="Conserver la séquence PNG intermédiaire après l'encodage DXV",
    )
    output_path: StringProperty(
        name="Fichier de sortie",
        default="//ledwall_contenu.png",
        subtype="FILE_PATH",
    )

    # --- Zone public -------------------------------------------------------
    audience_zone: PointerProperty(name="Zone public", type=bpy.types.Object, poll=_is_mesh)
    audience_spacing: FloatProperty(
        name="Espacement des places", default=0.5, min=0.1, max=5.0, unit="LENGTH",
        description="Distance entre deux places analysées dans la zone public",
    )
    audience_criterion: EnumProperty(
        name="Critère",
        items=[
            ("MEAN", "Moyenne", "Minimise l'erreur moyenne sur toute la zone"),
            ("P90", "90 % du public", "Minimise l'erreur que dépassent seulement 10 % des places"),
        ],
        default="MEAN",
    )
    audience_threshold: FloatProperty(
        name="Échelle de la carte (°)", default=6.0, min=0.1, max=45.0, precision=1,
        description="Décalage affiché en rouge sur la carte (vert = 0°, jaune = moitié)",
    )
    audience_stats: StringProperty(default="")
    audience_depths: StringProperty(default="")
    audience_advice: StringProperty(default="")

    # --- Éclairages animés (BPM) -------------------------------------------
    light_gain: FloatProperty(
        name="Réponse à la lumière", default=1.0, min=0.0, max=5.0,
        description="Force avec laquelle la prolongation renvoie la lumière des projecteurs",
    )
    bpm: FloatProperty(name="BPM de base", default=120.0, min=20.0, max=300.0, precision=1,
                       description="Tempo de travail ; Resolume recale ensuite au BPM réel")
    loop_beats: IntProperty(name="Boucle (temps)", default=8, min=1, max=128,
                            description="Longueur de la boucle en temps (8 = 2 mesures en 4/4)")
    loop_active: BoolProperty(default=False)
    fx_scope: EnumProperty(
        name="Projecteurs",
        items=[("TOUS", "Tous", "Tous les projecteurs"),
               ("SELECTION", "Sélection", "Les projecteurs sélectionnés")],
        default="TOUS")
    fx_effect: EnumProperty(
        name="Effet",
        items=[("PULSE", "Pulse", "Flash à chaque division, qui retombe"),
               ("CHASE", "Chase", "Un projecteur après l'autre, dans l'ordre"),
               ("STROBE", "Strobe", "Éclair d'une image à chaque division"),
               ("FONDU", "Respiration", "Montée et descente douces sur la période"),
               ("BALAYAGE", "Balayage", "Mouvement gauche-droite en huit (lyres)"),
               ("COULEUR", "Couleur", "Tour du cercle des couleurs sur la période"),
               ("FIXE", "Fixe", "Allumé en continu"),
               ("PIX_CHASE", "Chenillard pixels", "Barres LED : un segment de pixels court "
                "le long des barres"),
               ("PIX_FILL", "Remplissage", "Barres LED : les pixels s'allument du début à la fin"),
               ("PIX_SCINT", "Scintillement", "Barres LED : pixels au hasard, nouveau tirage "
                "à chaque division")],
        default="PULSE")
    fx_rate: EnumProperty(
        name="Division",
        items=[("0.25", "1/4 temps", ""), ("0.5", "1/2 temps", ""), ("1", "1 temps", ""),
               ("2", "2 temps", ""), ("4", "4 temps", ""), ("8", "8 temps", ""),
               ("16", "16 temps", "")],
        default="1",
        description="Pas de l'effet (pulse, chase, strobe) ou période (respiration, "
        "balayage, couleur)")
    fx_offset: BoolProperty(name="Décaler entre projecteurs", default=True,
                            description="Respiration, balayage, couleur : décalés le long "
                            "de la rangée (vague)")
    fx_amplitude: FloatProperty(name="Amplitude (°)", default=25.0, min=1.0, max=90.0)
    fx_pix_width: FloatProperty(name="Longueur du segment", default=0.25, min=0.02, max=2.0,
                                description="Chenillard pixels : longueur allumée, en barres")
    loop_fps: EnumProperty(
        name="Cadence",
        items=[("25", "25 im/s", ""), ("30", "30 im/s", ""), ("50", "50 im/s", ""),
               ("60", "60 im/s", "")],
        default="50",
        description="Cadence de travail, appliquée à la scène (refaire les effets après un "
        "changement)",
        update=lambda self, context: _apply_fps(context.scene))
    halo: BoolProperty(name="Halo des LED", default=True,
                       description="Halo (glare) autour des LED au compositing ; la photo, "
                       "plus sombre que le seuil, n'est pas touchée")
    halo_strength: FloatProperty(name="Force du halo", default=1.0, min=0.0, max=4.0)

    # --- Objets gérés -------------------------------------------------------
    room_empty: PointerProperty(name="Salle", type=bpy.types.Object, poll=_is_empty)
    led_object: PointerProperty(name="Mur LED", type=bpy.types.Object, poll=_is_mesh)
    viewer: PointerProperty(name="Spectateur", type=bpy.types.Object, poll=_is_empty)
    led_camera: PointerProperty(name="Caméra LED", type=bpy.types.Object, poll=_is_camera)


classes = (LEDWALL_PG_surface_tex, LEDWALL_PG_settings)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.ledwall = PointerProperty(type=LEDWALL_PG_settings)


def unregister():
    del bpy.types.Scene.ledwall
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
