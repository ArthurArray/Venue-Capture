# Add-on Blender « LED Wall - Agrandissement d'espace »

Sources de l'add-on (extension Blender ≥ 4.2), qui importe les paquets `.vcap` de Venue Capture
(et les anciens `.ledcap`). Version : `ledwall_extension/blender_manifest.toml`.

## Zip installable
Le workflow « Build add-on Blender » (onglet Actions) produit `ledwall_extension-<version>.zip`
dans les artefacts du run, à chaque modification de `addon/`. Un tag `addon-v*` crée une release.
Sur `main`, il publie aussi le dépôt d'extensions (voir ci-dessous).

## Installation (une seule fois) et mises à jour automatiques
Chaque build de `main` publie l'add-on dans un dépôt d'extensions Blender : la branche
`blender-extensions` du dépôt (fichier `index.json` + zip). Blender y vérifie lui-même les
mises à jour : plus besoin de réinstaller un zip à chaque version.

Le dépôt GitHub étant privé, Blender a besoin d'un jeton d'accès en lecture :
1. GitHub › Settings › Developer settings › Personal access tokens › **Fine-grained tokens**
   › Generate new token : « Only select repositories » = Venue-Capture,
   permission **Contents : Read-only**, expiration au choix. Copier le jeton.
2. Si l'add-on avait été installé depuis un zip : Préférences › Add-ons › LED Wall ›
   ⌄ › **Uninstall** (sinon Blender voit deux fois la même extension).
3. Blender › Édition › Préférences › **Get Extensions** › menu « Repositories » (⌄ en haut
   à droite) › **+** › **Add Remote Repository** :
   - URL : `https://raw.githubusercontent.com/ArthurArray/Venue-Capture/blender-extensions/index.json`
   - cocher **Check for Updates on Startup**
   - cocher **Requires Access Token** et coller le jeton.
4. Toujours dans Get Extensions : chercher « LED Wall » › **Install**.

Ensuite, à chaque ouverture de Blender, une nouvelle version est signalée dans
Get Extensions (bouton **Update** / « Update All »), ou tout de suite avec ⌄ › Check for
Updates. Blender ne propose la mise à jour que si `version` a augmenté dans
`blender_manifest.toml` : toute modification de l'add-on doit donc monter la version.
GitHub peut garder `index.json` en cache quelques minutes après un build.

Puis vue 3D › touche N › onglet **LED Wall** › panneau « 1. Salle (photo) » ›
**Importer une capture (.vcap)**.

Installation manuelle (dépannage) : Préférences › Add-ons › ⌄ › « Install from Disk… »,
choisir le zip des artefacts du workflow « Build add-on Blender » (sans le dézipper).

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

## Barres LED photoréalistes et 50 im/s (0.11.0)
- **Ajouter des barres LED** (panneau 5) : barres pixel-mappées, profilé alu en U et
  embouts, en style « Diffusée » (diffuseur opale bombé, cœur qui vire au blanc quand la
  barre est forte) ou « Pixels visibles » (LED apparentes). Dispositions : lignes de fuite
  le long des arêtes (plafond, sol ou les quatre), portiques face au public, traverses au
  plafond. Réglages : longueur d'une barre, pixels par mètre, puissance (W/m), couleur.
- Chaque barre éclaire la prolongation par des lampes réparties sur sa longueur, qui
  suivent le motif des pixels. Les drivers sont des expressions simples : rien à autoriser
  à l'ouverture du fichier.
- Effets de pixels au BPM : **chenillard pixels** (longueur du segment réglable),
  **remplissage**, **scintillement**. « Continu sur toute la rangée » : une seule comète,
  ou un seul remplissage, parcourt toute la ligne de fuite, du premier plan vers le fond.
  Les barres d'un même portique ou d'une même tranche de profondeur forment un groupe :
  le chase classique les allume ensemble.
- **Halo des LED** : glare (Bloom) au compositing, seuil 1 : seules les LED brillent, la
  photo n'est pas touchée. En rendu sans interface (ligne de commande), régler le
  compositing sur CPU.
- **Cadence** de la boucle : 50 im/s par défaut (25, 30, 60 au choix), appliquée à la scène
  (120 BPM, 8 temps à 50 im/s = 200 images). Refaire les effets après un changement.
