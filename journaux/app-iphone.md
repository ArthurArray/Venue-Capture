# Journal de l'app iPhone Venue Capture

Version actuelle : `MARKETING_VERSION` de `project.yml`, identique à `AppVersion.app` dans
`Sources/App/Version.swift` (`python3 .github/scripts/versions.py liste`).
Release : tag `ios-v<version>` (IPA non signée, à installer avec Sideloadly).

Compatible avec : écrit le format de capture 2 (champs LiDAR ajoutés), lu par le moteur ≥ 0.3.0 ;
confiance et pose LiDAR utilisées par ≥ 0.5.0 ; couverture_lieu.json lue et reprise.json écrit
par ≥ 0.6.0 ; cotes au télémètre lues par ≥ 0.7.0 ; siège modèle et cote Entraxe lus par ≥ 0.12.0 ; pièces et passages lus par ≥ 0.13.0.

Règle : toute modification de `Sources/`, `Resources/` ou `project.yml` monte la version (les deux
fichiers) et ajoute ici, en haut, un titre `## <version> — <date>`. La CI refuse sinon.

## 0.11.0 — 2026-12-11
- Demande d'Arthur : un lieu a souvent **plusieurs pièces et des cages d'escalier** ; la salle de
  concert avec ses gradins reste l'élément clé. Les zones ont maintenant un type : partie de la
  salle (fosse, gradins : comme avant), **autre pièce** (hall, couloir, loges…), **cage
  d'escalier**. Noms proposés : `zones.modeles_pieces`, `zones.modeles_cages`.
- En changeant de pièce **sans redémarrer le suivi**, l'app note le **passage** (porte, ou
  escalier pour une cage) : position et sens de marche, dans capture.json `passages` (un
  passage déjà noté à moins de 2 m entre les mêmes pièces est repris).
- Un passage est **relié** quand il a, de près (3 m), au moins 3 photos qui visent dans le sens de
  marche (aller) et 3 dans l'autre sens (retour). Tant qu'il ne l'est pas : point de vigilance
  « Porte à relier » / « Escalier à relier », la flèche y conduit ; bilan dans la feuille Zones et
  dans l'écran de fin. Pièce sans passage (commencée après un redémarrage du suivi) : signalée.
- Cage d'escalier : paliers comptés par tranches de 1,5 m de hauteur (4 photos au moins) ; conseil
  tant qu'il y en a moins de 2.
- Réglages : section `pieces` de capture_defaults.json.

## 0.10.0 — 2026-12-10
- Idée d'Arthur : scanner très précisément UN siège, qui servira pour tous les autres. Nouvelle
  passe **« Siège modèle »** (lieu complexe : après Charpente ; salle : après Tour d'objet) : on
  touche l'assise d'un siège représentatif (en bout de rang si possible) ; l'app note un point
  `siege_modele` (capture.json, `points`) et guide **trois tours de près** (moins de 1,8 m, siège
  au centre) : accroupi à hauteur d'assise, debout, puis bras levé en vue plongeante. 24 secteurs
  par tour, un tour est fait à 12 secteurs (les voisins cachent les côtés) ; déclenchement
  automatique comme le Tour d'objet. Réglages `volumes.siege_*` de capture_defaults.json.
- Nouvelle cote au télémètre **« Entraxe »** (passe Accroches et cotes) : mesurée du bord d'un
  siège au même bord d'un siège éloigné du même rang (10 places ou plus), deux visées ; le
  traitement la ramène à une place.
- Bilan : ligne « Siège modèle » (photos de près) et rappel de la cote Entraxe.
- Lu par vcap ≥ 0.12.0 (plus ancien : le point `siege_modele` est pris pour un repère).

## 0.9.0 — 2026-12-10
- Demande d'Arthur : le lieu complexe sera le cas principal ; l'app doit « savoir » ce qui posera
  problème au maillage et sur quels points s'attarder. App iPhone 0.9.0 build 15 : **points de
  vigilance** (`Sources/AR/Vigilance.swift`, réglages `vigilance` de capture_defaults.json).
  - Risques par cube : **relief** (cube non plan : marches, sièges, arêtes), **élément fin**
    (cubes voisins alignés : garde-corps, tube, poutre), **motif répété** (autocorrélation de
    l'image : sièges identiques, bardage) et **reflet** (luminance relative qui change avec
    l'angle : sol verni, vitres). Un cube à risque n'est vert qu'avec plus de vues (3), plus
    écartées (15 à 25°), une précision de 1,5 cm pour le relief et une vue à 4 mm/px pour les
    éléments fins ; il s'affiche en **jaune**, compte double pour la flèche et pour le
    déclenchement automatique de Compléter.
  - **Raccords entre zones** (lieu complexe) : photos qui voient à la fois deux zones voisines
    (blocs côte à côte, niveaux superposés, terrain et bas des tribunes, charpente et tribunes) ;
    raccord faible sous 6 photos, zones isolées (reliées à rien). « Y aller » conduit la flèche
    entre les deux zones et l'app déclenche dès que les deux sont dans le cadre.
  - **Mires reconnues par l'iPhone** (images ARKit des mires M2, `Resources/mires/`) : position,
    photos par mire, niveaux sans mire, **dérive du suivi** mesurée à chaque nouveau passage
    devant une mire (après 15 m de marche ; alerte au-delà de 10 cm). Consigne des Tours :
    commencer et finir chaque tour devant une mire.
  - **Éclairage qui scintille** (PWM, écrans LED, tubes) : deux images successives, téléphone
    immobile, bandes qui défilent.
  - Liste « Points de vigilance » (bouton ⚠︎, ligne en bas de l'écran, bilan de fin) avec ce qu'il
    faut faire pour chacun ; plafond hors de portée ; sauts du suivi répétés.
  - capture.json : `venue_coverage.vigilance`, `mires_ar` ; couverture_lieu.json : 7e colonne
    `risques` (relief 1, fin 2, motif répété 4, reflet 8) ; detail/<photo>.u8 : motif répété.
    Réglages `mires` : planche M2 (8 mires, DICT_5X5_250).
  - Essais : `traitement/tests/vigilance_images_test.py` (motif répété et scintillement sur
    images de synthèse : tous conformes), `traitement/tests/simu_app_vigilance.py` (arène et
    Zénith). Seuils à vérifier sur un vrai iPhone ; compilé par la CI, pas encore essayé.

## 0.8.0 — 2026-12-09
- Demande d'Arthur : un lieu n'est pas toujours une boîte (Zénith : plus de 4 murs, gradin,
  partie en arc de cercle). App iPhone 0.8.0 build 14 : type de lieu « Salle » ou
  « Lieu complexe / arène », choisi **automatiquement** par défaut (lieu complexe sauf si la
  préparation ne montre qu'une salle à 4 murs à angle droit). En lieu complexe : passes **Tours par
  niveau** (en crabe face aux tribunes : un tour sur le terrain, un au bas des gradins, puis un
  depuis chaque coursive, et des tours
  conseillés en plus quand les tribunes montent de plus de `tours_ecart_max_m` = 8 m au-dessus du
  dernier tour : 3 tours pour l'arène de synthèse, 4 pour le Zénith), Escaliers (montée en visant
  le long des rangs), Charpente ;
  mires 6 A3 terrain + 2 A4 coursives ; bouton « Centre ici » ; couverture **par zone** (Terrain,
  Bloc n · niveau, Charpente et plafond) au lieu des faces de la boîte ; normales locales par cube
  (murs non plans, arcs) ; pourtour détecté par azimut ; cotes télémètre nommées par bloc.
  capture.json : section `lieu`, couverture_lieu.json : `lieu_type`, `par_zone`.

## 0.7.2 — 2026-12-09
- Icône Venue Capture (choix C4) : AppIcon, build 12.

## 0.7.1 — 2026-12-09
- App iPhone 0.7.1 build 11 : nom « Venue Capture », textes et capture.json renommés
  (`format = "vcap-capture"`), rien d'autre. Compilée, pas encore essayée sur iPhone.

## 0.7.0 — 2026-12-09
- App iPhone 0.7.0 (build 10) : **cotes au télémètre** dans la passe « Accroches, IPN et
  cotes » (Distance, Hauteur, Giron, Contremarche : visée comme un point d'accroche, valeur
  tapée), écrites dans `points` de `capture.json` (`kind` = `cote_distance`…, `valeur_m`) ;
  bilan de fin. Format de capture inchangé (2). ledcap 0.7.0 les met à part dans le
  manifeste (`cotes`, l'add-on ne lit que `rigging`), les compare au modèle propre (distance et
  hauteur ±2 cm, giron et contremarche ±1 cm, réglages `cotes_*`), impose giron et

## Versions antérieures
Voir [archive-2026-12-09.md](archive-2026-12-09.md) (ancien VERSIONS.md commun, inchangé).
