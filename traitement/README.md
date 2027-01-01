# Venue Capture — traitement (moteur vcap 0.19.0)

Transforme les photos d'un lieu en paquet `.vcap` pour l'add-on Blender LED Wall,
et en maillage du lieu entier (OBJ, glTF ; FBX via Blender) pour le stage design.

Venue Capture = l'app iPhone (dépôt GitHub de l'app) + ce traitement. Le module Python
s'appelle `vcap` et le paquet produit a l'extension `.vcap`, lue par l'add-on Blender (≥ 0.9.1) ;
`python -m venuecapture` est un alias de `python -m vcap`. Jusqu'à la 0.7.0, le moteur s'appelait
« ledcap » : les anciens paquets `.ledcap`, l'ancien `ledcap.toml` d'un lieu et la variable
`LEDCAP_GARDER_CONTROLE` restent lus.

## Un même scan : iPhone + vidéo du drone (0.16.0)

La vidéo du drone (ou de la GoPro, ou des photos d'appareil) se joint au scan de l'iPhone : tout
est aligné ensemble, et la vidéo prend l'échelle, les mires et la verticale de l'iPhone (plus
besoin de cote connue pour elle). Le drone voit ce que l'iPhone ne voit pas : charpente, haut des
gradins, toits.

- Mettre les vidéos dans un sous-dossier `drone/` (ou `ajouts/`, `gopro/`, `videos/`) de la capture
  de l'app, ou bouton « Vidéos drone / autres caméras » de l'application bureau, ou
  `python -m vcap capture/ --ajout video.mp4 -o lieu.vcap` (répétable).
- **Objectif fisheye** (GoPro du Phantom 2, `vcap/objectif.py`, `[video] objectif`) : reconnu au
  nom de fichier GoPro (GOPR…, GP…, GX…) ou au dossier (`gopro`, `fisheye`, `phantom`) ; étalonné
  par auto-étalonnage sur la vidéo elle-même (parti des mires ChArUco si la vidéo en montre sur tout
  le champ), puis les images sont redressées avant l'alignement. Profil gardé dans le dossier de
  travail (`objectif_<vidéo>.json`), réutilisable (`[video] profil`). Essai :
  `python tests/objectif_test.py` (salle de synthèse, sans Blender).
- **Appariement** : les photos de l'iPhone gardent leurs paires guidées par l'AR ; chaque image de
  vidéo est appariée à ses voisines, une sur six à tout le reste, plus l'arbre de vocabulaire.
- **Aperçu en direct du drone** (application bureau ≥ 0.15.0) : bouton « Drone… » de la fenêtre
  d'aperçu ; DJI Fly envoie son retour en RTMP vers `rtmp://<ordinateur>:1935/live/drone` (même
  réseau), ou récepteur vidéo USB. Images utiles comptées, flou, manque de lumière et vitesse
  signalés (`venuecapture/drone.py`, essai `python tests/drone_test.py`).

## Sans iPhone ni mire : photos d'appareil en vrac, vidéo de drone (0.14.0)

Le moteur accepte maintenant un dossier de **photos et/ou vidéos en vrac** (mode vrac) : appareil
photo, vidéo de drone (Phantom + GoPro) ou de téléphone. Aucun
rangement : toutes les photos (.jpg, .heic…) et vidéos (.mp4, .mov…) du dossier et de ses
sous-dossiers sont lues (sauf les dossiers `plan`, `travail`). Pas de photo maîtresse : paquet
« lieu entier » (mur LED choisi plus tard, `--photo-maitresse`).

- **Vidéos** : une image gardée à chaque fois que la vue a bougé de 6 % de la largeur, la plus nette
  des candidates, les images bougées écartées (`[video]`). Une caméra par vidéo (focale et
  distorsion communes). GoPro en grand angle : redressée (0.16.0, ci-dessus). Essai : `python tests/video_test.py <images>`.
- **Verticale** sans gravité mesurée ni photo maîtresse : haut moyen des photos, puis plan du sol.
- **Échelle** sans mire ni app (jamais devinée : sans cote ni plan, le traitement s'arrête) :
  1. **cote connue** : bouton « Cote connue sur une photo… » de l'application bureau (deux points
     AU SOL sur une photo, par exemple les coins du terrain de basket, et leur distance réelle),
     ou à la main dans `vcap.toml` (`[[echelle.cotes]]`, voir `defaults.toml`) : un point vu sur
     2 photos ou plus est triangulé, n'importe où ; vu sur une seule, il doit être au sol ;
     `dimension = "largeur"` / `"profondeur"` / `"hauteur"` donne une dimension du lieu ;
  2. sinon **plan coté** (`[plan]`) : son échelle fait foi, cherchée sur ±35 %.
- **Photos difficiles**, pour l'alignement seulement (les textures gardent les originales) : photos
  sombres éclaircies (CLAHE), zones brûlées (écran LED allumé, projecteurs, reflets) masquées
  (`[alignement] eclaircir_sombres`, `masquer_saturees`).

## Banc de mesure de la qualité (0.14.0)

`banc/` note chaque version du moteur sur les mêmes scènes, avec vérité terrain : salles de
synthèse (capture de l'app ; « difficile » avec écran LED allumé, sol brillant, 30 % de photos
sombres, 20 % de photos bougées ; murs unis ; photos seules sans app ni mire) et vraies salles
ETH3D (photos d'appareil + scan laser). Notes : photos alignées, erreur d'échelle, écart des poses,
précision, complétude et F-score à 2, 5 et 10 cm (façon ETH3D). Le workflow « Banc de qualité »
lance le banc court à chaque push qui touche au moteur, le banc complet chaque lundi, et **échoue
si la qualité baisse** par rapport à `banc/reference.json` au-delà de `banc/tolerances.toml` :
une version moins bonne ne peut donc pas être fusionnée. Une version meilleure met à jour
`banc/reference.json` (le run affiche le fichier à recopier). Détails : `banc/LISEZMOI.md`.

## Lieux complexes : arène, Zénith (0.10.0)

`[lieu] type = "auto"` lit le type choisi dans l'app (section `lieu` de capture.json ; « salle »
sinon). Forcer avec `type = "complexe"` ou `"salle"`. En lieu complexe :

- **contrôle de fidélité sans boîte** : le pourtour (les parois) est trouvé par tranches de 50 cm
  de hauteur (vue de dessus, fermeture, remplissage depuis l'extérieur) ; les trous sont cherchés
  par rayons lancés depuis des points de station du lieu ; plein air reconnu (`plein_air_pct`) ;
- dimensions de salle par percentile du nuage (`[geometrie] percentile_enveloppe`) ;
- **modèle propre** : une face de la boîte n'est gardée en plan que si le scan l'appuie à ≥ 85 %
  (`enveloppe_appui_min_complexe_pct`), sinon le scan est gardé ; les accroches sont cherchées hors
  des parois.

Essais (`tests/lieux_complexes_test.py`, synthèse `tests/synth_lieux_complexes.py`) : Zénith
(7 murs dont un arc, gradin en éventail), méthode boîte 32 % des murs reconnus et faux trous ;
pourtour 99,7 %, aucun faux trou, 5/5 trous trouvés. Salle et arène : résultats identiques aux
deux méthodes. Simulation de l'app (`tests/simu_app_lieu_complexe.py`) : arène type Espace 3000,
90 % du lieu couvert après « Compléter » guidé par zone.

Limites : gradin en éventail pas encore en marches paramétriques en arc ; une coursive au niveau
du dernier rang peut être prise pour un rang de plus (signalé « écart »).

## Avancement (0.8.4)
Le traitement se découpe en 12 étapes (préparation, points, appariement, alignement, repère,
surfaces, profondeurs, fusion et maillage, texture, contrôle, modèle propre, paquet). Le
journal en marque le début (« ── Étape 4/12 : Alignement des photos (global 19 %, reste ~12 min) »).
L'application bureau montre l'étape, sa barre et son %, la barre globale, le temps écoulé et
restant. Le global pèse chaque étape par `[avancement] poids` (defaults.toml) : à ajuster si
l'estimation se trompe régulièrement.

## Mires ChArUco M2 (0.8.2)
Planche M2 rév. A : 8 mires toutes différentes (`impression/mires_charuco_M2_A3.pdf`,
n° 1 à 6, carré 50 mm ; `impression/mires_charuco_M2_A4.pdf`, n° 7 et 8, carré 35 mm).
Les mires 1 et 2 sont les deux A3 de l'ancienne planche M1 ; l'ancienne M1 A4 (mêmes
identifiants que les A3, carré 35 mm) n'est plus à utiliser. On pose celles qu'on veut :
une mire absente est ignorée. Le traitement cherche les 8 dans chaque photo (une seule
détection des marqueurs), et chaque mire a son côté de carré (`[echelle] carres_m_par_mire`,
à corriger après mesure à la règle). Essai : `python tests/mires_m2_test.py` (8 mires
retrouvées, échelle à 0,002 % près, chaque carré à 0,01 mm près sur vues de synthèse).

## Poisson sur Mac Apple Silicon (0.8.3) et maillage sans Poisson (0.8.2)
PoissonRecon a une course de données dans son calcul parallèle que révèlent les processeurs
ARM (« Failed to close loop ») : sur ARM, Poisson tourne sur un seul fil (`poisson_fils`).
Si PoissonRecon s'arrête quand même, après `poisson_essais`
essais le traitement maille autrement : distance signée aux points orientés sur une grille
de `secours_voxel_m` (2 cm), surface par tétraèdres, en numpy seul. `maillage = "secours"`
saute Poisson. Le bilan sur place distingue un échec du logiciel d'un défaut de capture.

## Application bureau (Mac Apple Silicon, Windows)
Exécutables autonomes, sans Python : zips produits par le workflow « Build bureau » (onglet
Actions du dépôt, ou release `desktop-v*`). Notice : `packaging/LISEZMOI.txt`.
Fenêtre : `Venue Capture.app` / `VenueCapture.exe` ; ligne de commande : `venuecapture-cli`.
Compiler soi-même : `pip install -r requirements-build.txt` puis `pyinstaller packaging/venuecapture.spec`.
`--verifier` contrôle l'installation (bibliothèques + mini-alignement de test).

GPU sous Windows : pycolmap n'a pas CUDA sous Windows ; la version Windows embarque donc COLMAP
CUDA officiel (`colmap/bin/colmap.exe`, même version que pycolmap) pour l'extraction et
l'appariement sur la carte NVIDIA (`vcap/colmap_exe.py`). Sans carte NVIDIA, ou si colmap.exe
échoue, tout repasse sur le processeur. Depuis les sources : `VENUECAPTURE_COLMAP=chemin\colmap.exe`
ou `[alignement] colmap_exe = "…"`.

## Installation (depuis les sources)
    python -m venv .venv && .venv/bin/pip install -r requirements.txt

## Utilisation
    python -m vcap <dossier_du_lieu> -o lieu.vcap [--config atelier.toml] [--work travail/]
    python -m vcap <dossier_du_lieu> -o x --afficher-reglages     # réglages retenus
    python tools/mires_pdf.py sortie/                               # mires M2 à imprimer (A3 + A4)

`--work` garde l'alignement : relancer avec d'autres réglages de textures ne refait pas COLMAP.

## Captures de l'app 0.2 (format de capture 2)
- **Poses AR** : chaque repère AR de l'app est recalé sur l'alignement photo. Ces poses servent
  à choisir les paires de photos à comparer (`appariement = "ar"`, automatique au-delà de
  300 photos), à contrôler l'échelle des mires, et à donner l'échelle si aucune mire n'est vue.
- **Zones** : toutes les zones sont alignées ensemble ; le rapport indique les photos alignées
  par zone et signale une zone mal reliée.
- **Points d'accroche et IPN** : les visées de l'app sont ramenées dans le repère de la salle et
  triangulées ensemble (manifeste : `rigging`) ; l'add-on 0.3 les importe.

## Mur LED facultatif (lieu seul, ou mur choisi plus tard)

On peut scanner un lieu sans désigner de mur LED : pour Depence seulement, ou avant que le
mur soit installé. Sans photo maîtresse ni surfaces étiquetées, le repère de la salle est
trouvé par les plans dominants du nuage (sol, plafond, murs) et le paquet contient le lieu
entier (`content: "lieu"`, `led_wall: null`, pas de textures de bandes).

Pour choisir le mur plus tard, sans refaire de capture : `--photo-maitresse img_042.jpg`
(ou `[lieu] photo_maitresse` dans `vcap.toml`). La photo choisie, prise de niveau et face
au futur mur, devient la photo maîtresse ; les textures des murs sont calculées avec toutes
les photos alignées. On peut aussi reprendre la capture dans l'app et faire la photo
maîtresse une fois le mur connu.

## Modèle détaillé (0.5)
En plus de la boîte du lieu entier (6 faces), le paquet contient un **vrai maillage** du lieu
(gradins, piliers, scène, régie, balcons…), texturé par les photos, en mètres dans le repère de
la salle : `venue/lieu_detaille/` (version pleine, Blender) et `venue/lieu_leger/` (version
allégée, Depence), chacun en OBJ + MTL + PNG et en glTF (.glb). Add-on Blender ≥ 0.8.0 pour l'import.

Étapes : photos redressées, cartes de profondeur, fusion des profondeurs cohérentes entre photos,
maillage de Poisson, nettoyage, **plans redressés** (murs, sol, marches, faces de scène rendus
parfaitement plans, les axes de la salle exacts), dépliage UV, texture cuite depuis les photos
les plus nettes et frontales (personnes masquées, bandes ramenées à l'exposition de la photo
maîtresse), version allégée.

Moteurs (`[modele_detaille] moteur`, « auto » choisit le meilleur disponible) :

| Moteur | Qualité | Où | Installation |
| --- | --- | --- | --- |
| `openmvs` | la meilleure (PatchMatch multi-vues + affinage du maillage) | Windows (CUDA : RTX 3090), Linux, Mac (CPU) | binaires OpenMVS (release GitHub cdcseacave/openMVS) ; dossier dans `openmvs_dossier` ou variable `OPENMVS_BIN` |
| `colmap` | très bonne | Linux ou WSL2 avec CUDA | `pip install pycolmap-cuda12` à la place de pycolmap |
| `integre` | correcte sur les surfaces texturées | partout, CPU | rien (OpenCV) |

La profondeur **LiDAR** de l'app (mode LiDAR, portée ~5 m) est ajoutée aux cartes des moteurs
`colmap` et `integre` : elle complète les murs unis où les photos ne trouvent pas de points.
Le rapport donne le moteur, le nombre de faces, la résolution de texture et la part de surface
sans photo nette. `--verifier` indique le moteur qui sera utilisé.

## Contrôle de fidélité (0.6)
Sur un vrai lieu, il n'y a pas de vérité terrain. Le traitement dit donc lui-même, partie par
partie (sol, murs, plafond, volumes), ce qui a été **mesuré** et ce qui a été **deviné**, avec
trois contrôles indépendants, et donne un verdict dans le rapport : « fiable », « réserves » ou
« à reprendre ».

1. **Carte de confiance** : le maillage de Poisson bouche les trous, une surface peut donc
   paraître complète sans qu'aucune photo ne l'ait mesurée. Chaque sommet est « mesuré » (points
   denses confirmés par plusieurs photos à moins de 1,5 cm, au moins 4 à moins de 3 cm), « peu sûr » (à moins de 5 cm) ou
   « deviné ». Modèle coloré `fidelite/confiance.glb` (vert, orange, rouge ; Blender : affichage
   Solide > Attribut), cartes `fidelite/carte_dessus.png` (sans le plafond) et
   `fidelite/carte_plafond.png` (vu d'en dessous).
   **Trous** : sur chaque face de la boîte de la salle, part de la surface où le modèle n'a
   rien du tout (ni la face, ni un objet posé devant), en gris foncé sur les cartes.
2. **Points de contrôle** : les points 3D de l'alignement (une autre méthode que la stéréo
   dense) sont comparés au modèle : écart médian et à 90 %, et points sans surface autour
   (trou dans le modèle).
3. **Photos témoins** : 4 % des photos (12 au plus) ne servent pas à la texture ; le modèle est
   rendu depuis leur point de vue et comparé à la vraie photo bloc par bloc. Une géométrie
   fausse décale les textures venues des autres photos. Planches `fidelite/temoin_*.jpg`
   (photo | modèle vu du même endroit | blocs concordants en vert, en écart en rouge).

Les zones non mesurées sont regroupées dans `reprise.json` (dans le paquet, et à côté :
`<paquet>_reprise.json`), en repère salle et dans les repères AR de l'app. Sur place, dans
l'app iPhone ≥ 0.6.0 : bouton ↩︎ de la capture, choisir ce fichier, reprendre la capture (▶︎) :
les zones apparaissent en rouge et la passe « Compléter le lieu » y conduit.

Si la capture vient de l'app ≥ 0.6.0, `couverture_lieu.json` (cubes de 25 cm, état, précision
attendue) est comparé au modèle : part de la surface des cubes verts réellement mesurée.
Réglages : `[controle_fidelite]` de `defaults.toml`.

## Contrôle rapide sur place (0.6)
Avant de quitter le lieu, sur le MacBook : `python -m vcap <dossier> -o controle.vcap --rapide`
(appli bureau : bouton « Contrôle rapide sur place »). Même chaîne que le traitement complet,
allégée (`vcap/rapide.toml` : appariement guidé par les poses AR dès 60 photos, modèle détaillé
grossier, pas de boîte texturée ni de photos témoins), dans `<travail>/rapide`. Le journal se
termine par un bilan : photos alignées, zones ou repères AR non reliés, verdict, les plus grandes
zones à reprendre (position en mètres depuis le mur d'entrée) et `controle_reprise.json` à
importer dans l'app. Salle de synthèse (145 photos) : mêmes trous et même verdict que le
traitement complet (sol 32 % / 35 %, plafond 23 % / 29 %, murs 10 % / 9 %), en 17 min sur
4 cœurs sans carte graphique contre 26 min ; l'alignement en prend la moitié.

## Modèle propre pour Depence (0.7)
Le modèle détaillé est un scan : fidèle mais bruité, lourd, sans objets. Le modèle propre en
tire une maquette à objets nommés, dans `venue/modele_propre/` du paquet (OBJ et glb, un
matériau par catégorie, `modele_propre.json` avec toutes les cotes, vue de dessus) :

| Objet | Ce qui est ajusté |
| --- | --- |
| Sol, plafond, murs | plans exacts recalés sur le scan, seulement si le scan les confirme |
| Gradin A, B… | escalier paramétrique : giron, contremarche, hauteur du 1er rang, largeur de chaque rang, direction ; allées à demi-marches à part ; sièges gardés en scan sous le bloc |
| Plateforme 1, 2… | scène, régie, coursive : hauteur du dessus, emprise (bords recalés sur les faces vues), épaisseur si le dessous est vu |
| Accroche 1, 2… | poutres, IPN, ponts : position, longueur, hauteur sous poutre ; rapprochées des repères visés avec l'app |
| Volumes (scan) | tout le reste, en maillage scanné (piliers, sièges, mobilier) |

Chaque objet porte son écart au scan : part de sa surface que le scan voit, écart à 90 % (par
plaques de 50 cm : le bruit du scan se moyenne), et un état : conforme (±2 cm enveloppe et
accroches, ±5 cm volumes), à vérifier (peu vu : forme déduite), écart (hors tolérance). Le
rapport en a une section, les objets à reprendre sont dans les avertissements.

**Cotes au télémètre** (app ≥ 0.7.0, passe « Accroches, IPN et cotes ») : chaque cote est visée
puis tapée dans l'app ; le manifeste les garde à part (`cotes`). Le modèle propre les compare :
distance entre les deux points visés (posés sur la surface scannée) et hauteur d'un point à
±2 cm (hauteur sous poutre si le point est sur une poutre trouvée), giron et contremarche du
gradin visé à ±1 cm, d'après l'ajustement libre, puis imposés à ce gradin. Si plusieurs
distances de plus de 5 m concordent, l'écart d'échelle du modèle est annoncé. Section
« Cotes au télémètre » de `modele_propre.json`, avertissements pour les cotes hors tolérance.

Refaire le modèle propre d'un paquet existant, par exemple avec des cotes prises au télémètre :

```
python -m vcap --modele-propre lieu.vcap --config cotes.toml [--dans-paquet] [-o dossier]
```

avec, dans `cotes.toml` :

```
[modele_propre]
gradins_giron_impose_m = 0.80
gradins_contremarche_impose_m = 0.40
```

(appli bureau : bouton « Modèle propre (Depence) »). Quelques secondes, sans refaire le scan.
Essai : `python tests/propre_test.py` (arène d'essai construite sans rendu, vérité comparée).

## Surfaces nettes, tribunes et paniers (0.22, sans IA)

Fait d'office en traitement complet, avant la texture : sol, murs et scène redessinés à plat, marches et
sièges des tribunes retrouvés un par un, paniers de basket aux cotes officielles. Pour les désactiver :
`actif = false` dans `[nettete]` (tout), `[tribunes]` ou `[paniers]`. Essai : `python tests/nettete_test.py`.

## Barrières et grilles (0.21, sans IA)

Fait d'office en traitement complet. Les barreaux et les fils, trop fins pour la stéréo, sont mesurés
directement sur les photos et ajoutés au modèle détaillé (`grille_1_cadre`, `grille_1_fils`…), et à part
dans `venue/grilles/`. Pour qu'une barrière soit trouvée : passer devant à moins de 6 m (2 à 4 m, c'est
mieux) et prendre au moins 4 photos à peu près en face. Réglages : `[grilles]`. Sur un paquet déjà traité :

    python -m vcap --grilles-paquet lieu.vcap --work <dossier de travail>

Essai : `python tests/grilles_test.py`.

## AI enhance : volumes propres posés par une IA (0.19, facultatif)

Désactivé par défaut. Envoie des photos du lieu à Claude, avec le compte Claude Code connecté sur
le poste (`claude` doit être installé).

    python -m vcap <capture> -o lieu.vcap --ai-enhance
    python -m vcap --ai-enhance-paquet lieu.vcap --work <dossier de travail>

L'IA propose des volumes simples (murs, marches, scène, régie, piliers, poutres), le code les cale
sur les photos et classe chaque objet : mesuré, estimé ou deviné. Résultat dans
`venue/modele_ia/` ; `modele_ia.json` donne aussi les tokens et le coût. Réglages : `[ai_enhance]`
(modèle, plafond de dépense, durée). Un objet « mesuré » se vérifie quand même avant un montage.

## Plan coté vu de dessus (0.9, facultatif)

Si vous avez le plan du lieu, donnez-le au traitement : il passe **avant tout export**, donc
avant Blender et Depence.

    python -m vcap capture/ -o lieu.vcap --plan plan.dxf
    python -m vcap capture/ -o lieu.vcap --plan plan.pdf --plan-echelle "412,980,2310,980,24.0"

- **DXF** de préférence (un DWG s'enregistre en DXF depuis AutoCAD, BricsCAD, DraftSight, ou
  avec ODA File Converter, gratuit) : traits exacts, unité lue dans le fichier, calques de
  cotes, textes, hachures et axes ignorés (`calques_exclus`), blocs éclatés.
- **PDF ou image** : traits trouvés par OpenCV ; il faut l'échelle, par deux points et leur
  distance réelle (`--plan-echelle`, pixels du PDF rendu à 200 dpi ; l'application bureau les
  fait pointer à la loupe) ou `echelle_1_sur = 100`. Précision : quelques cm.
- **Calage automatique**, sans coins à pointer : le plan est superposé aux surfaces verticales
  du scan vues de dessus (rotation, échelle, position), puis affiné au mm près. Il est ignoré
  (avertissement) si moins de 25 % des murs du scan tombent sur ses traits.
- **Le plan fait foi** : l'échelle de la capture est recalée sur lui (si l'écart est ≤ 5 %),
  et le modèle propre pour Depence s'aimante à ses traits : murs (si plan et scan s'accordent à
  10 cm, sinon le désaccord est signalé et le mur du scan est gardé), nez des rangs et giron,
  fond du dernier rang, joues et allées des gradins, bords de la scène, de la régie et des
  coursives. Les hauteurs restent celles du scan (et des cotes au télémètre). Les traits du plan
  sont exportés au sol (objet « Plan coté ») ; l'add-on pose `plan.png` au sol comme avant.
- Paquet existant : `python -m vcap --modele-propre lieu.vcap --plan plan.dxf --dans-paquet`
  (calage complet sur le maillage ; l'échelle du scan n'est pas changée, l'écart est indiqué).
- Réglages : sections `[plan]` et `[modele_propre] plan_*` de `vcap/defaults.toml`.
- Les anciens réglages (coins `entree_gauche`… en pixels) servent encore de point de départ.

## Personnes
Les masques de personnes de l'app (0.2) sont appliqués : zones ignorées par l'alignement et
par les textures (`[personnes]`). Le rapport prévient si la photo maîtresse en contient.

## Réglages
Tous les seuils sont dans `vcap/defaults.toml`, commentés. Ne pas modifier ce fichier :
mettre les valeurs à changer dans `vcap.toml` à la racine du dossier du lieu, ou dans un
fichier passé par `--config`. Les réglages utilisés sont recopiés dans le manifeste du paquet.

## Organisation du code
| Fichier | Rôle |
| --- | --- |
| `vcap/__init__.py` | numéros de version (logiciel, format) |
| `vcap/defaults.toml` | tous les réglages par défaut |
| `vcap/config.py` | fusion des réglages |
| `vcap/dossier.py` | lecture de la capture (mode app ou mode dossiers), préparation des photos |
| `vcap/plan.py` | plan coté : lecture DXF/PDF/image en traits, calage automatique, pose au sol |
| `vcap/ar.py` | poses AR de l'app : recalage, paires guidées, points d'accroche |
| `vcap/colmap_exe.py` | calcul GPU par COLMAP CUDA (colmap.exe) quand pycolmap n'a pas CUDA |
| `vcap/pipeline.py` | alignement, échelle, repère, géométrie, textures, export, rapport |
| `vcap/confiance.py` | contrôle de fidélité (0.6) : confiance des sommets, trous, points de contrôle, photos témoins, verdict, reprise |
| `vcap/dense.py` | modèle détaillé : profondeurs, fusion, maillage, plans, texture, versions |
| `vcap/propre.py` | modèle propre (0.7) : enveloppe, gradins paramétriques, plateformes, accroches, écarts au scan, export Depence |
| `tools/mires_pdf.py` | mires ChArUco à imprimer |
| `tests/` | salle de synthèse (volumes et LiDAR simulé : `SYNTH_VOLUMES=1 SYNTH_LIDAR=1`), poses AR simulées (`ajout_ar.py`), fidélité géométrique (`fidelite.py`), confiance annoncée contre erreur réelle (`confiance_verite.py`), règles de couverture de l'app rejouées (`simu_app_confiance.py`), arène d'essai du modèle propre (`synth_propre.py`, `propre_test.py`), tests de bout en bout |

Voir `../journaux/traitement.md` pour la numérotation et l'historique (versions : `python3 .github/scripts/versions.py liste`).
