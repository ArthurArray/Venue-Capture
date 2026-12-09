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

## Éclairages animés au BPM (0.10.0)
Panneau « 5. Éclairages animés (BPM) » :
1. **Ajouter une rangée de projecteurs** : lyres, PAR ou barres LED, réparties dans la
   prolongation (derrière le mur LED), au plafond, à mi-hauteur ou au sol, d'un côté ou des
   deux. « … au curseur » place un projecteur au curseur 3D. La prolongation devient
   éclairable : projecteurs éteints, l'image est inchangée ; chaque projecteur ajoute sa
   lumière et son faisceau (réglage « faisceau » = quantité de fumée, dans les propriétés
   de l'objet).
2. **Boucle** : BPM de base et longueur en temps (8 temps = 2 mesures). La plage d'images de
   la scène est réglée sur la boucle exacte (120 BPM, 8 temps, 25 im/s = 100 images).
3. **Effets** : pulse, chase, strobe, respiration, balayage (lyres), couleur, fixe, sur tous
   les projecteurs ou la sélection. Intensité, couleur et mouvement sont trois pistes
   séparées : on peut empiler un chase, un balayage et un tour de couleurs.
4. Panneau 6, **Exporter pour Resolume** : le fichier porte le BPM et le nombre de temps
   (`contenu_led_120bpm_8temps.mp4`). Dans Resolume, régler le clip en BPM Sync sur ce
   nombre de temps : il se recale au tempo réel.
