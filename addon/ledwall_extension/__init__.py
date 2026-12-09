# SPDX-License-Identifier: GPL-3.0-or-later
"""LED Wall - Agrandissement d'espace (prototype).

Trompe-l'œil : prolonger une salle photographiée derrière son mur du fond,
couvert de dalles LED, et rendre le contenu LED en projection hors-axe depuis
le point de vue du spectateur.
"""

bl_info = {
    "name": "LED Wall - Agrandissement d'espace",
    "description": "Trompe-l'œil LED : prolonger une salle derrière le mur du fond",
    "author": "Outil Ledwall (prototype)",
    "version": (0, 11, 0),
    "blender": (4, 2, 0),
    "location": "Vue 3D > Barre latérale (N) > LED Wall",
    "category": "Render",
}

if "bpy" in locals():
    import importlib

    importlib.reload(geometry)  # noqa: F821
    importlib.reload(properties)  # noqa: F821
    importlib.reload(operators)  # noqa: F821
    importlib.reload(export_resolume)  # noqa: F821
    importlib.reload(audience)  # noqa: F821
    importlib.reload(lighting)  # noqa: F821
    importlib.reload(ledbars)  # noqa: F821
    importlib.reload(panels)  # noqa: F821
else:
    from . import (audience, export_resolume, geometry, ledbars, lighting, operators,  # noqa
                   panels, properties)

import bpy  # noqa: E402,F401

_modules = (properties, operators, export_resolume, audience, lighting, ledbars, panels)


def register():
    for m in _modules:
        m.register()


def unregister():
    for m in reversed(_modules):
        m.unregister()
