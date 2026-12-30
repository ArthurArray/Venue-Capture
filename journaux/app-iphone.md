# Journal de l'app iPhone Venue Capture

Version actuelle : `MARKETING_VERSION` de `project.yml`, identique à `AppVersion.app` dans
`Sources/App/Version.swift` (`python3 .github/scripts/versions.py liste`).
Release : tag `ios-v<version>` (IPA non signée, à installer avec Sideloadly).

Compatible avec : écrit le format de capture 2 (champs LiDAR ajoutés), lu par le moteur ≥ 0.3.0 ;
confiance et pose LiDAR utilisées par ≥ 0.5.0 ; couverture_lieu.json lue et reprise.json écrit
par ≥ 0.6.0 ; cotes au télémètre lues par ≥ 0.7.0 ; siège modèle et cote Entraxe lus par ≥ 0.12.0 ; pièces et passages lus par ≥ 0.13.0 ; plans ARKit (plans_ar) lus par ≥ 0.17.0.

Règle : toute modification de `Sources/`, `Resources/` ou `project.yml` monte la version (les deux
fichiers) et ajoute ici, en haut, un titre `## <version> — <date>`. La CI refuse sinon.

## 0.17.0 — 2026-12-30

L'app conduit derrière les obstacles (idée d'Arthur : scanner aussi ce que l'écran cachait).
- Elle repère, vu de dessus, les endroits qu'un objet a cachés sur les photos déjà prises (derrière
  un écran, au bout d'un gradin) alors qu'aucun point AR n'y existe encore. L'intérieur des gradins
  est écarté. Ces endroits sont en violet sur la carte et dans les points de vigilance.
- Passe « Compléter » : la flèche y conduit d'elle-même, l'app compte les photos prises sur place
  (0,6 par m², entre 6 et 24, dans deux sens au moins) et déclenche à chaque pas de 80 cm.
- Bouton « Accès impossible » quand on ne peut pas passer ; on peut revenir sur ce choix dans les
  points de vigilance. Le tout est écrit dans capture.json (`obstacles`), que le moteur ignore encore.
- Réglages : section `obstacles`. Essai : tests/simu_app_obstacles.py lance le vrai code Swift sur
  l'arène de synthèse : l'arrière de l'écran est proposé après les 170 photos de la PR 24, puis
  marqué fait après les 60 photos prises derrière. Pas encore essayé sur iPhone.

## 0.16.0 — 2026-12-15

Plans ARKit exportés pour compléter les murs unis (demande d'Arthur, piste 2 ; moteur ≥ 0.17.0).
- capture.json porte `plans_ar` : chaque plan détecté par ARKit (sol, plafond, murs), avec sa pose
  dans le repère AR, son contour, son orientation et son classement. Les plans fusionnés par ARKit
  sont retirés ; les plans d'un ancien repère AR sont gardés. Une capture rouverte les garde.
- Le traitement s'en sert pour boucher les trous des murs unis que la stéréo ne voit pas ; ces
  morceaux sont marqués « devinés » dans le contrôle de fidélité.

## 0.15.0 — 2026-12-12

Aperçu en direct fidèle (demande d'Arthur ; application bureau ≥ 0.12.0 pour la vérification).
- Chaque photo enregistrée part d'abord en « fiche » (nom, pose, repère) qui n'est jamais
  abandonnée, même quand le réseau sature ; seule la vignette (couleur) peut être sautée.
- Chaque envoi porte le bilan de l'iPhone (photos, cubes par état calculés avec toutes les
  photos en pleine qualité) ; si l'ordinateur ne trouve pas le même, tout est renvoyé (cubes
  et fiches, envoi complet). Badge de l'aperçu : ✓ quand l'ordinateur a confirmé.
- Une annulation de photo est transmise ; les cubes changés partent aussi sans image d'aperçu
  (relocalisation) ; une vignette renvoyée après un échec ne réapplique plus d'anciens états.
- La règle de couverture ne change pas : les images d'aperçu (1 par seconde) ne comptent
  jamais comme des vues, seules les photos enregistrées comptent.

## 0.14.0 — 2026-12-12

Appairage de l'aperçu en direct : le QR code se scanne DANS l'app (demande d'Arthur), plus avec
l'appareil photo d'iOS.
- Écran d'accueil, section « Aperçu en direct sur ordinateur » : bouton « Scanner le QR code de
  l'ordinateur » (ou « Rescanner le QR code (nouvelle adresse) » une fois appairé) ; feuille
  caméra plein écran avec cadre de visée, vibration à la lecture, retour automatique.
- `Sources/UI/QRScannerView.swift` (AVFoundation, iOS 16) : ne garde que les liens
  `venuecapture://`, tout autre QR code est ignoré avec un message ; accès caméra refusé → bouton
  vers les Réglages. Le lien est traité à la fermeture de la feuille (alerte de confirmation avec
  la clé, comme avant). L'appareil photo d'iOS et le lien collé marchent toujours.
- Compatible avec l'application bureau ≥ 0.9.0 (textes de la carte « Connecter l'iPhone » à
  jour en bureau 0.10.0).

## 0.13.0 — 2026-12-12
- Arthur : l'aperçu en direct ne doit demander **aucun compte tiers** (Tailscale écarté, même
  intégré). Il choisit le **tunnel Cloudflare sans compte** ouvert par l'ordinateur (application
  bureau ≥ 0.9.0). App iPhone 0.13.0 build 20 :
  - adresses du QR code essayées dans l'ordre tunnel (`https://….trycloudflare.com`), puis
    Tailscale (100.x), puis réseau local ;
  - rescanner le QR code avec la même clé met seulement l'adresse à jour (message « Adresse …
    mise à jour ») : à faire quand l'ordinateur relance l'aperçu, car l'adresse du tunnel change ;
  - tunnel injoignable : le bandeau propose de rescanner le QR code ;
  - textes de l'écran d'accueil sans Tailscale.
- Non essayé sur un vrai iPhone (compilé par la CI seulement).

## 0.12.0 — 2026-12-12
- Demande d'Arthur : aperçu du scan en direct sur l'ordinateur, iPhone en 4G ; fonction
  facultative, l'iPhone garde tout le scan en pleine qualité pour la fin. App iPhone 0.12.0
  build 19 (0.10.0 = siège modèle, 0.11.0 = pièces et passages) : **aperçu en direct**
  (`Sources/Live/LiveLink.swift`, `Sources/UI/LiveViews.swift`, réglages `apercu_direct` de
  capture_defaults.json), désactivé par défaut.
  - **Appairage** (`Sources/Live/LivePairing.swift`) : l'appareil photo de l'iPhone scanne le QR
    code de l'application bureau ≥ 0.8.0 (lien `venuecapture://apparier?…`, schéma d'URL de
    l'app) ; la clé de 256 bits de l'ordinateur va dans le trousseau de l'iPhone (jamais sur le
    réseau), ses adresses dans les réglages. Écran d'accueil : interrupteur, ordinateur appairé,
    empreinte de clé à comparer avec l'ordinateur, « Oublier cet ordinateur », lien à coller si
    besoin, autre adresse facultative.
  - **Chiffrement** : chaque envoi est chiffré et signé avec cette clé (AES-256-GCM, CryptoKit),
    avec un compteur et l'heure contre le rejeu ; une réponse qui n'est pas chiffrée avec la même
    clé est ignorée. Une autre copie de l'app, appairée à un autre ordinateur, ne peut pas envoyer
    à celui-ci ni lire son aperçu. Adresses du QR code essayées tour à tour, Tailscale d'abord.
  - Pendant la capture : une image par seconde réduite à 640 px (JPEG 0,5, ~15 ko) avec la pose
    ARKit, les intrinsèques, 400 points suivis et 1 500 points LiDAR au plus ; une vignette
    1 024 px de chaque photo prise ; toutes les 2 s les cubes du lieu dont l'état ou les risques
    ont changé. Une seule requête à la fois, délai 6 s : si le réseau ne suit pas, les images de
    l'aperçu sont sautées, les vignettes attendent (30 au plus), les cubes non reçus repartent
    avec l'envoi suivant ; ordinateur relancé → tout est renvoyé. La capture n'en dépend jamais.
  - Bandeau en haut de l'écran de capture : état de l'aperçu, délai, images et photos envoyées.
  - Info.plist : HTTP permis vers le réseau local et `*.ts.net` (les adresses IP le sont déjà),
    message d'accès au réseau local.
- Non essayé sur un vrai iPhone ni en 4G (compilé par la CI seulement).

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
