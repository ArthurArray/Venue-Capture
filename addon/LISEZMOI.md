# Add-on Blender « LED Wall - Agrandissement d'espace »

Sources de l'add-on (extension Blender ≥ 4.2), qui importe les paquets `.vcap` de Venue Capture
(et les anciens `.ledcap`). Version : `ledwall_extension/blender_manifest.toml`.

## Zip installable
Le workflow « Build add-on Blender » (onglet Actions) produit `ledwall_extension-<version>.zip`
dans les artefacts du run, à chaque modification de `addon/`. Un tag `addon-v*` crée une release.

## Installation
Blender › Édition › Préférences › Add-ons › menu ⌄ en haut à droite › « Install from Disk… »,
choisir le zip (sans le dézipper). Puis vue 3D › touche N › onglet **LED Wall** › panneau
« 1. Salle (photo) » › **Importer une capture (.vcap)**.

## Modèle propre (Depence) dans Blender
L'add-on n'importe pas encore le modèle propre : Fichier › Importer › Wavefront (.obj),
`modele_propre.obj` (sorti par l'application bureau, bouton « Modèle propre (Depence) »),
avec « Up Axis » = Z et « Forward Axis » = Y.
