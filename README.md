# Venue Capture — app iPhone 0.13.0

Venue Capture regroupe l'app iPhone (ce dépôt) et le traitement sur le media server
(moteur `vcap`, commande `python -m vcap` ou `python -m venuecapture`). Le paquet produit a
l'extension `.vcap`, lue par l'add-on Blender LED Wall (≥ 0.9.1). Jusqu'à la 0.2.0, l'app
s'appelait « Capture LED Wall » ; jusqu'au moteur 0.7.0, le moteur s'appelait « ledcap » et ses
paquets « .ledcap » (toujours lus).

App de capture guidée pour l'add-on Blender LED Wall. Elle produit un dossier
`images/` + `capture.json` (format de capture 2), lu tel quel par `python -m vcap`
(vcap ≥ 0.3.0 ; le format 1 de l'app 0.1 reste lu).

## Contenu du dépôt
- `Sources/`, `Resources/`, `project.yml` : app iPhone (workflow « Build iOS »).
- `traitement/` : moteur vcap et application bureau Mac/Windows (workflow « Build bureau »).
- `addon/` : add-on Blender LED Wall (workflow « Build add-on Blender », zip installable dans
  les artefacts du run).

## Nouveautés de la 0.12 (aperçu en direct sur l'ordinateur, facultatif)

Pendant le scan, l'iPhone peut envoyer un aperçu allégé à l'ordinateur, qui affiche le lieu en 3D
au fur et à mesure (cubes colorés par les images ou état de couverture, trajet, dernière image).
L'iPhone garde toujours tout le scan en pleine qualité : le calcul précis se fait à la fin, comme
avant. Une coupure réseau ne gêne jamais la capture.

1. Aucun compte ni logiciel à installer. Application bureau ≥ 0.10.0 : le bouton **Aperçu en direct…**
   ouvre une seule fenêtre. Elle montre d'abord la carte « Connecter l'iPhone » (QR code, clé,
   état de la 4G et du Wi-Fi), qui se replie en badge dès que le scan arrive (clic sur le badge
   pour la rouvrir). Fermer cette fenêtre arrête l'aperçu. Un tunnel Cloudflare temporaire (sans
   compte) permet l'iPhone en 4G et l'ordinateur sur n'importe quel Wi-Fi ou partage de connexion.
   L'adresse du tunnel change à chaque ouverture de l'aperçu : rescanner le QR code (la clé reste
   la même, l'app met juste l'adresse à jour).
2. (Facultatif) Tailscale ou le même Wi-Fi marchent aussi : leurs adresses sont dans le QR code.
3. Dans l'app (≥ 0.14.0), écran d'accueil : activer **Aperçu en direct sur ordinateur**, toucher
   **Scanner le QR code de l'ordinateur** et viser le QR code. L'iPhone reçoit la clé secrète de
   cet ordinateur (gardée dans son trousseau) et ses adresses ; vérifier que la clé affichée
   (ex. 2660-4A3C) est la même des deux côtés. (L'appareil photo d'iOS marche aussi.)
4. Lancer la capture. Le
   bandeau en haut indique l'état de l'envoi.

Chaque envoi est chiffré et signé avec la clé de l'ordinateur appairé (AES-256-GCM) : une autre
copie de l'app, dans un autre lieu, ne peut ni envoyer à votre ordinateur ni lire votre aperçu.
« Nouvelle clé… » (dans la carte « Connecter l'iPhone ») révoque tous les iPhones appairés.

Débit : environ 15 ko par image, une image par seconde (~0,1 Mbit/s en montée). Réglages :
`apercu_direct` de capture_defaults.json. Chaque session est gardée sur l'ordinateur dans
`~/VenueCapture/apercu_direct/` (vignettes des photos, PLY à l'arrêt).
## Nouveautés de la 0.10 (siège modèle : un siège scanné de près, dupliqué partout)

- Passe **« Siège modèle »** : touchez l'assise d'un siège représentatif (en bout de rang si
  possible), puis faites-en trois tours de près (moins de 1,8 m) : accroupi, debout, bras levé.
  Les anneaux verts montrent les secteurs faits ; un tour est fait à la moitié des secteurs.
- Cote au télémètre **« Entraxe »** : du bord d'un siège au même bord d'un siège éloigné du même
  rang (10 places ou plus).
- Le traitement (vcap ≥ 0.12.0) densifie la zone du siège au voxel de 2 mm, le maille finement,
  trouve l'entraxe et la position des sièges rang par rang sur chaque gradin, et le pose sur
  chaque place (glb à instances, `sieges.json`, `siege_modele_1.obj`).

## Nouveautés de la 0.9 (points de vigilance : savoir où le maillage va souffrir)

L'app repère pendant le scan ce qui gênera la photogrammétrie et s'y attarde :

- **cubes à risque**, en jaune tant qu'il leur manque des vues : relief (marches, sièges,
  arêtes), éléments fins (garde-corps, tubes, poutres), motif répété (sièges identiques, bardage,
  repéré dans l'image), reflets (sol verni, vitres : la luminosité change avec l'angle). Ils
  exigent plus de vues, plus écartées et plus proches, et comptent double pour la flèche et le
  déclenchement automatique ;
- **raccords entre zones** (lieu complexe) : chaque bloc, chaque niveau, le terrain et la
  charpente doivent être vus ensemble par quelques photos, sinon le traitement risque d'en faire
  des morceaux séparés. Raccords faibles et zones isolées sont listés, « Y aller » y conduit ;
- **mires reconnues par l'iPhone** : position de chaque mire, photos par mire, niveaux sans mire,
  dérive du suivi mesurée à chaque nouveau passage devant une mire (fermer chaque tour dessus) ;
- **éclairage qui scintille** (lampes PWM, écrans LED) ;
- tout est dans la liste « Points de vigilance » (bouton ⚠︎ en haut, ligne en bas, bilan de fin),
  avec ce qu'il faut faire. Le rapport du traitement (vcap ≥ 0.11.0) compare ces prédictions au
  modèle obtenu, risque par risque, pour régler les seuils sur de vrais lieux.

## Nouveautés de la 0.8 (lieux complexes : arène, Zénith)

Type de lieu **automatique** par défaut : l'app part en **lieu complexe** (Zénith, arène, plusieurs
murs, partie en arc, gradins tout autour) et passe en **salle** si la préparation ne montre qu'un
sol et des murs plans à angle droit, sans gradins ni coursive. Le choix et sa raison s'affichent
en préparation (bouton « Changer ») et sont écrits dans capture.json. En lieu complexe :

- protocole en passes : Préparation (6 mires A3 sur le terrain, 2 A4 sur les coursives, bouton
  « Centre ici » au centre du terrain), Échelle, **Tours par niveau** (en crabe, face aux
  tribunes : tour 1 sur le terrain à 4 m ou plus des tribunes, tour 2 au bas des gradins, puis un
  depuis chaque coursive ; l'app conseille des tours de plus quand les tribunes montent de plus de
  8 m au-dessus du dernier tour, par exemple 4 tours pour un Zénith), **Escaliers** (monter chaque
  escalier de dégagement en visant le long des rangs), **Charpente** (depuis la coursive haute, en
  visant vers le haut), Compléter, Accroches ;
- couverture **par zone** et non plus par face de boîte : Terrain, « Bloc n · niveau » (12
  secteurs autour du centre × niveaux séparés par les coursives), Charpente et plafond. Compléter
  propose des puces de zone et guide vers la zone en retard ;
- normales locales par cube : les murs non plans et les arcs sont bien jugés (angle de vue) ;
- cotes au télémètre nommées par bloc.

## 0.7.1 (build 11)
Renommage seulement : capture.json porte `format = "vcap-capture"` et les textes de l'app
parlent de Venue Capture et des paquets `.vcap`. Rien d'autre ne change.

## Nouveautés de la 0.7 (cotes au télémètre, modèle propre pour Depence)

- **Cotes au télémètre**, dans la passe « Accroches, IPN et cotes » : Distance (deux points
  visés, ex. longueur du terrain), Hauteur (un point visé : dessous de poutre, dessus de
  coursive), Giron et Contremarche (nez d'une marche du gradin mesuré). Visez comme un point
  d'accroche, puis tapez la valeur lue (« 28,02 »). Écrites dans `capture.json` (`points`,
  `kind` = `cote_…`, `valeur_m`). Le bilan de fin les compte.
- Le traitement ≥ 0.7.0 en tire le **modèle propre** (OBJ à objets nommés pour Depence :
  murs, sol, plafond en plans, gradins en marches, allées, scène, coursives, poutres, le reste
  en scan) et compare chaque cote au modèle : distance et hauteur à ±2 cm, giron et
  contremarche à ±1 cm (imposés ensuite au gradin visé), écart d'échelle si plusieurs grandes
  distances concordent. Voir `traitement/README.md`, section « Modèle propre pour Depence ».

## Nouveautés de la 0.6 (confiance : savoir dès le scan si le modèle sera fidèle)

- **Précision attendue** de chaque cube : d'après la distance des photos, l'écart d'angle entre
  elles et la résolution de la stéréo du traitement, l'app calcule à quelle précision le relief
  sera mesuré. Un cube ne passe au vert que si elle est d'au moins 2 cm (`precision_cible_mm`,
  pour l'implantation Depence). Affichée en passe « Compléter » : « Précision attendue ≈ x cm,
  y % à ± 2 cm », avec le conseil de se rapprocher ou d'écarter davantage les vues.
- **Surfaces unies ou trop sombres (bleu)** : chaque photo est analysée par blocs ; un cube vu
  de près mais toujours sans motif (mur peint uni, rideau noir) ou dans le noir est marqué bleu :
  la photo seule ne le mesurera pas, le modèle le devinerait. Conseil : s'approcher, éclairer,
  poser une mire, ou mode LiDAR (qui mesure ces surfaces à moins de 5 m).
- **Bilan « Prêt pour Depence »** en tête de l'écran Terminer : lieu couvert, mesurable à la
  précision voulue, peu de surfaces unies.
- **Couverture exportée** (`couverture_lieu.json` : cubes, état, précision attendue) : le
  traitement ≥ 0.6.0 vérifie que les cubes verts ont bien été mesurés.
- **Reprise sur place** : le traitement écrit `<paquet>_reprise.json` (zones devinées ou peu
  sûres). Dans l'accueil, bouton ↩︎ d'une capture → choisir ce fichier, puis ▶︎ pour reprendre :
  après recalage, ces zones repartent en rouge (les anciennes photos ne comptent plus pour
  elles) et la passe « Compléter le lieu » y conduit, avec le compte des cubes refaits.
- Réglages dans la section `modele` de `capture_defaults.json` (`_aide_confiance`).
- **Plusieurs hauteurs (escaliers, gradins, fosse, balcons)** : seul un plan vu d'en dessous
  compte comme plafond (avant, une marche ou le dessus de la scène devenait « plafond ») ; le sol
  du lieu est le plus grand plan vu d'au-dessus. Une photo de raccord part à chaque changement de
  hauteur de 30 cm (passes Liaison, Marche, Compléter) pour relier les niveaux. Un **saut du suivi
  AR** (recalage brusque d'ARKit) est détecté : déclenchement suspendu 2 s, message, compteur dans
  le bilan. Conseil de sécurité dans les escaliers. Réglages : section `niveaux`.

## Nouveautés de la 0.5 (lieu entier : voir ce qui est modélisé, compléter jusqu'au bout)

- **Couverture 3D du lieu entier** : l'espace est découpé en cubes de 25 cm. Un cube existe dès
  que l'AR y voit de la matière (points suivis, et profondeur LiDAR s'il y en a) : sol, murs,
  plafond, mais aussi gradins, sièges, scène, régie, ponts. Il passe au vert quand au moins deux
  photos le voient de près sous des angles assez écartés pour mesurer le relief ; orange = à
  compléter, violet = caché derrière un objet, rouge = jamais photographié.
- **Nuage de points coloré** dans l'image (passes Liaison, Entrée, Marche, Tour, Compléter) et
  **carte vue de dessus** du lieu avec votre position.
- **Passe « Compléter le lieu »** (à faire en dernier, autant de fois que nécessaire) : flèche
  vers la zone à compléter la plus intéressante, « Lieu modélisé : x % » avec le détail sol /
  murs / plafond / volumes, conseil de la prochaine chose à faire, estimation des photos restantes.
- **Nombre de photos adapté au lieu** : dans cette passe, l'app ne déclenche que si la vue apporte
  au moins 25 cubes à compléter (après 30 cm de déplacement ou 12° de rotation). Une petite salle
  finit avec peu de photos, une arène avec beaucoup, sans réglage à changer.
- Bilan : « Lieu modélisé » avec l'objectif (90 % par défaut) et les parties en retard ;
  résumé écrit dans capture.json (`venue_coverage`, pour information).
- Réglages : section `modele` de capture_defaults.json.

## Nouveautés de la 0.4 (relief en mode photos seules)
- **Passe « Marche »** : on parcourt toute la salle (allées, rangées de gradins, scène) en alternant
  la visée devant, vers le sol et vers le plafond, en se déplaçant **de côté (en crabe)** face à ce
  que l'on photographie. Déclenchement automatique tous les 60 cm de déplacement latéral ou à
  chaque rotation de 20° ; en avançant droit vers le sujet, l'app ne déclenche pas et conseille
  le pas de côté (mesuré sur la salle de synthèse : en avançant en visant le plafond, la stéréo
  rejette toutes les paires). Une carte vue de dessus montre les endroits déjà parcourus, avec les
  compteurs de vues vers le plafond (ponts, IPN, enceintes) et vers le sol (marches, sièges).
- **Passe « Tour d'objet »** : on touche un objet (poteau, régie, nez de scène, bout de gradin,
  pied de pont), puis on en fait le tour en le gardant au centre. Deux anneaux de 24 secteurs
  s'affichent autour de l'objet (tour à sa hauteur, tour plus haut en vue plongeante) et se
  remplissent en vert ; la photo part seule quand l'objet est au centre et le secteur vide.
  Le nom de l'objet et son centre sont écrits dans `capture.json` (`object`, `object_center`).
- Réglages dans la section `volumes` de `capture_defaults.json`.

## Nouveautés de la 0.3 (fidélité des modèles 3D)
- **Parallaxe exigée** : une zone du lieu ne passe au vert que si deux bonnes photos la voient
  sous des angles écartés d'au moins 10° (`couverture.lieu_parallaxe_min_deg`). Sans cet écart,
  le traitement ne peut pas mesurer le relief (gradins, piliers, régie, scène) : il faut se
  déplacer d'un pas entre deux photos d'une même zone, pas seulement tourner sur place.
- **Mode LiDAR** : la carte de confiance ARKit (`<photo>_conf.u8`) et la pose de la trame de
  profondeur (`depth_ar_transform`) sont enregistrées avec chaque photo ; le traitement
  (vcap ≥ 0.5.0) fusionne cette profondeur dans le modèle détaillé, utile sur les murs unis.
- Qualité JPEG réglable (`qualite.qualite_jpeg`, 0,95 par défaut au lieu de 0,92).

## Nouveautés de la 0.2
- **Mur LED facultatif** : on peut scanner un lieu avant l'installation du mur LED, ou seulement
  pour Depence. Sans mur désigné, la passe « Bandes » devient « Détail du lieu » : toutes les
  surfaces sont jugées avec les critères de détail, et le déclenchement automatique fonctionne.
  Le mur LED se choisit ensuite au traitement : `python -m vcap <dossier> -o lieu.vcap
  --photo-maitresse <photo face au futur mur>` (une photo de niveau, prise à hauteur d'œil).
  Sans photo maîtresse, le paquet ne contient que le lieu entier.
- **Reprise d'une capture interrompue** : bouton ▶︎ à côté d'une capture enregistrée. L'app
  enregistre sa carte AR toutes les 10 photos et à chaque pause ; à la reprise, retournez là où
  vous étiez et filmez lentement : elle se recale et restaure la carte de couverture. Si le
  recalage échoue, « Nouveau repère » repart de zéro pour la couverture, les photos déjà prises
  restent utilisées.
- **Zones** (lieux sur plusieurs niveaux : fosse, scène, gradins, grill, passerelles…) : bouton de
  zone en haut de l'écran. En marchant d'une zone à l'autre, on continue simplement. Après un
  ascenseur, cocher « Redémarrer le suivi » : un nouveau repère AR commence, relié aux autres
  au traitement par les mires et les photos communes.
- **Points d'accroche et IPN** (passe « Accroches ») : on vise un point avec la croix depuis deux
  endroits distants d'au moins 1 m ; l'app calcule sa position et affiche l'angle et l'écart entre
  les visées (vert = bon). Une poutre IPN = deux extrémités visées. Les repères sont nommés (P1,
  IPN1…, modifiables) et exportés jusqu'à Blender et Depence.
- La couverture tient compte des surfaces détectées après les photos, et « Annuler » la recalcule.
- **Zones masquées (violet)** : une zone dans le champ d'une photo mais cachée par un objet
  (pilier, enceinte, régie…) passe en violet tant qu'aucune photo ne la voit vraiment : il faut
  faire le tour de l'objet. Les surfaces détectées servent toujours d'écran ; sur un iPhone à
  LiDAR, la profondeur mesurée en direct repère aussi les objets (portée ~5 m, rien n'est
  enregistré hors mode LiDAR ; réglage `occultation_profondeur`).
- Légende de la carte : non couvert (sombre), à compléter (orange), couvert (vert), masqué (violet).
- **Personnes** : avec chaque photo, l'app enregistre un masque des personnes (segmentation
  ARKit, iPhone XS et plus récents). Le traitement ignore ces zones pour l'alignement et les
  textures. « Personne dans le champ » s'affiche au viseur et le déclenchement automatique
  attend que le champ soit libre. Une personne immobile longtemps au même endroit cache ce qui
  est derrière elle : il faut photographier cette zone une fois libre. Réglages : `personnes`.

## Ce que fait la 0.1.0
- Réalité augmentée ARKit : chaque photo est située (position, orientation, gravité).
- Préparation : détection des surfaces, choix du mur LED d'une touche (facultatif), verrouillage de l'exposition.
- Passes guidées : Échelle, Photo maîtresse (niveau à l'écran), Bandes à prolonger, Liaison, Mur d'entrée.
- Carte de couverture en direct, peinte sur les murs, le sol et le plafond :
  sombre = pas encore photographié, orange = vu mais trop loin ou trop en biais, vert = ok.
  En passe « Bandes », seule la bande le long du mur LED est jugée, avec des critères plus stricts.
- Déclenchement automatique (bandes, liaison, mur d'entrée) quand le téléphone est stable,
  que l'angle et la distance sont bons, et qu'on s'est assez déplacé.
- Contrôles : flou (rejet automatique), zones brûlées, suivi AR, niveau pour la photo maîtresse.
- Mode LiDAR facultatif (iPhone Pro) : enregistre aussi la profondeur. Désactivé par défaut.
- Export : zip du dossier, partage AirDrop ou Fichiers.

## Compiler et installer (Mac + Xcode)
1. Installer Xcode (App Store) et XcodeGen : `brew install xcodegen`.
2. Dans ce dossier : `xcodegen` → ouvre `VenueCapture.xcodeproj`.
3. Cible VenueCapture > Signing & Capabilities : choisir votre équipe (un Apple ID gratuit suffit ;
   l'app doit alors être réinstallée tous les 7 jours). Changer l'identifiant `fr.venuecapture.app` si Xcode le refuse.
4. Brancher l'iPhone, activer le mode développeur (Réglages > Confidentialité et sécurité), lancer (⌘R).

Sans XcodeGen : créer un projet iOS App SwiftUI nommé VenueCapture, y glisser `Sources/` et
`Resources/`, et recopier les clés Info.plist listées dans `project.yml`.

## Réglages
Tous les seuils sont dans `Resources/capture_defaults.json`. Sur le téléphone, on les surcharge
sans recompiler : app Fichiers > Sur mon iPhone > Venue Capture, renommer
`capture_settings_exemple.json` en `capture_settings.json` et modifier les valeurs voulues.
Les réglages utilisés sont recopiés dans chaque `capture.json`.

## Organisation du code
| Fichier | Rôle |
| --- | --- |
| `App/Version.swift` | version de l'app et du format de capture |
| `Model/Settings.swift` | lecture et fusion des réglages |
| `Model/Passes.swift` | passes, consignes, surfaces |
| `Model/Rigging.swift` | points d'accroche, visées, triangulation, zones |
| `AR/Coverage.swift` | grille de couverture par surface, repère du mur LED, bandes |
| `AR/ARCaptureController.swift` | session AR, visée, déclenchement, carte de couverture |
| `Capture/CaptureStore.swift` | photos, capture.json, zip |
| `Capture/FrameQuality.swift` | netteté, écrêtage, détail de l'image par blocs |
| `AR/VenueCoverage.swift` | couverture 3D du lieu entier, risques et exigences par cube, raccords |
| `AR/Vigilance.swift` | points de vigilance : motif répété, scintillement, mires ARKit, liste |
| `UI/` | écrans (accueil, capture, bilan) |

## Limites connues

- Siège modèle (0.10) : un seul type de siège par bloc ; places vides et sièges supposés à
  vérifier dans le rapport ; essayé sur une arène de synthèse seulement.
- Compilé (Xcode 26.6) mais pas encore essayé sur un iPhone.
- Points de vigilance (0.9) : seuils réglés sur des images et des lieux de synthèse ; un pont en
  treillis serré (membrures à 30 cm) est vu comme du relief, pas comme un élément fin ; la
  reconnaissance des mires par ARKit (damier très régulier) reste à vérifier sur place.
- Sans LiDAR, seuls les murs, sols et plafonds détectés masquent : un pilier isolé n'est pas vu.
- La carte ne se peint que sur les surfaces qu'ARKit détecte, à environ 5 m au plus : un plafond
  d'arène ne s'affiche pas depuis la fosse (le photographier reste utile au traitement).
- Les surfaces sont celles qu'ARKit détecte en plans ; un mur peu texturé peut tarder à apparaître.
- La reprise dépend du recalage ARKit : il faut revenir dans une partie déjà filmée, avec la même lumière.
- Les points d'accroche très hauts (> 15 m) demandent des visées espacées de plusieurs mètres.
- L'interface reste en portrait ; pour la photo maîtresse on tourne le téléphone à l'horizontale.

## Installer sans Xcode (compilation GitHub + Sideloadly)

Chaque push sur le dépôt compile l'app sur un Mac de GitHub (macOS 26, Xcode 26) et produit une IPA non signée.

1. Dans l'onglet **Actions** du dépôt, ouvrir la dernière compilation verte et télécharger l'artefact `VenueCapture-ipa` (un zip contenant l'IPA). Dézipper.
2. Installer [Sideloadly](https://sideloadly.io) sur le Mac.
3. Brancher l'iPhone en USB, le déverrouiller et accepter « Faire confiance à cet ordinateur ».
4. Dans Sideloadly : glisser l'IPA, choisir l'iPhone, saisir son identifiant Apple (un compte gratuit suffit), cliquer sur Start.
5. Sur l'iPhone : Réglages > Confidentialité et sécurité > **Mode développeur** : activer, redémarrer. Puis Réglages > Général > VPN et gestion de l'appareil : faire confiance à son identifiant Apple.

Avec un compte gratuit, l'app expire au bout de 7 jours : relancer l'étape 4 pour la réinstaller (les captures enregistrées sont conservées si l'app n'est pas supprimée).
