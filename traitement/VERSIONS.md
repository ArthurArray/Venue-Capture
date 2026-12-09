# Journal des versions

Chaque élément porte son propre numéro. Un changement qui casse la compatibilité
fait monter le chiffre du milieu (0.2 → 0.3) ; une correction, le dernier (0.2.0 → 0.2.1).
Les documents (fiche, mires) prennent une lettre de révision (rév. A, B, C…).

| Élément | Version actuelle | Compatible avec |
| --- | --- | --- |
| Add-on Blender `ledwall_extension` | 0.11.0 | format .vcap 1 (et ancien .ledcap), paquets « mur_led » et « lieu » (points d'accroche, plan coté et modèle détaillé lus) ; extension depuis le scan détaillé ; éclairages animés au BPM, barres LED pixel-mappées |
| Venue Capture, traitement (moteur `vcap`, ex `ledcap-build`) | 0.10.0 (lieux complexes ; 0.9.0 = plan coté) | lit les formats de capture 1 et 2, produit le format .vcap 1 (contrôle de fidélité, reprise.json, modèle propre pour Depence, plan coté calé) ; lit les plans DXF, PDF et image ; lit encore les anciens .ledcap et ledcap.toml |
| Format de paquet `.vcap` (ex `.ledcap`) | 1 (champs ajoutés : zones, rigging, plan, plan_lignes.json, venue.detailed, venue.detailed.confiance, fidelite/, reprise.json, venue.propre) | add-on ≥ 0.9.1 pour .vcap (≥ 0.2.0 pour un ancien .ledcap) ; points d'accroche : add-on ≥ 0.3.0 |
| Fiche de prise de vue | P1 rév. A | moteur ≥ 0.2.0 (mode dossiers) |
| Mires ChArUco | M2 rév. A (8 mires : n° 1-6 A3 carré 50 mm, n° 7-8 A4 carré 35 mm) | moteur ≥ 0.8.2 ; n° 1-2 = mires A3 de M1 rév. A ; M1 A4 retirée |
| Venue Capture, application bureau (Mac Apple Silicon, Windows x64) | 0.7.0 | embarque le moteur vcap 0.9.0 ; icône C4, paquets .vcap associés ; Windows : COLMAP CUDA 4.2.1 (alignement et modèle détaillé) |
| Venue Capture, app iPhone (ex « Capture LED Wall ») | 0.8.0 build 14 (lieu complexe, icône C4 ; compilée, pas encore essayée sur iPhone) | écrit le format de capture 2 (champs LiDAR ajoutés), lu par le moteur ≥ 0.3.0 ; confiance et pose LiDAR utilisées par ≥ 0.5.0 ; couverture_lieu.json lue et reprise.json écrit par ≥ 0.6.0 ; cotes au télémètre lues par ≥ 0.7.0 |

## Historique

### 2026-12-09 (lieux complexes : arène, Zénith)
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
- Moteur vcap 0.10.0 : `[lieu] type = "auto"` (lu dans la capture). En lieu complexe, le contrôle
  de fidélité ne suppose plus de boîte : pourtour par tranches de hauteur (`Pourtour`), trous par
  rayons lancés depuis des points de station (plein air reconnu) ; dimensions de salle par
  percentile du nuage ; modèle propre : faces de boîte gardées en plans seulement si appui ≥ 85 %,
  accroches hors des parois du pourtour.
- Essais de synthèse (`tests/synth_lieux_complexes.py`, `lieux_complexes_test.py`,
  `simu_app_lieu_complexe.py`) : Zénith, méthode boîte 32 % des murs reconnus et faux trous ;
  méthode pourtour 99,7 %, 0 faux trou, 5/5 trous trouvés. Arène type Espace 3000 : app simulée
  90 % de couverture après « Compléter » guidé par zone.
- Limites : gradin en éventail (Zénith) pas encore en marches paramétriques en arc (découpé en
  petits blocs droits) ; une coursive au niveau du dernier rang peut compter comme un rang de plus.
### 2026-12-09 (barres LED photoréalistes, 50 im/s)
- Add-on 0.11.0 (sur la 0.10.0, demande d'Arthur, vidéo de référence) : **barres LED
  pixel-mappées** (`ledbars.py`) : profilé alu, diffuseur opale ou pixels visibles, cœur qui
  vire au blanc, lampes réparties qui suivent le motif ; dispositions lignes de fuite,
  portiques, traverses ; effets chenillard pixels, remplissage, scintillement (continus sur
  la rangée en option) ; halo (glare Bloom, seuil 1) ; cadence 50 im/s par défaut. PR 6.

### 2026-12-09 (éclairages animés dans la prolongation)
- Add-on 0.10.0 (sur la 0.9.1, demande d'Arthur) : panneau « 5. Éclairages animés (BPM) » :
  rangées de lyres, PAR ou barres LED dans la prolongation (faisceau visible, surfaces éclairées),
  effets en boucle sur un BPM de base (pulse, chenillard, strobe, fondu, balayage, couleur, fixe),
  boucle calée sur un nombre de temps ; export Resolume nommé `_<bpm>bpm_<temps>temps` (BPM Sync
  dans Resolume). Panneau rendu renuméroté « 6 ». PR 6 du dépôt Venue-Capture.

### 2026-12-09 (plan coté avant Blender et Depence, icône)
- Moteur vcap 0.9.0 / application bureau 0.7.0 (demande d'Arthur : le plan coté doit servir
  avant Blender, pour un export parfait vers Depence) :
  - plan lu en **traits** : DXF (ezdxf ; unité du fichier, calques de cotes/textes/hachures
    ignorés, blocs éclatés), PDF ou image (détecteur de segments LSD, échelle par deux points
    pointés ou 1/N) ; un DWG s'enregistre en DXF ;
  - **calage automatique** sur le scan, sans coins à pointer : recherche globale (quart de tour,
    échelle à 0,25 % près, translation par corrélation FFT de la vue de dessus des surfaces
    verticales) puis affinage point-droite robuste ; plan rejeté si moins de 25 % des murs du
    scan tombent sur ses traits (`accord_min_pct`) ;
  - le plan fait foi pour l'échelle (`recaler_echelle`, ±5 %) : la capture est recalée AVANT
    tout export ; paquet : `plan.png` posé au sol (add-on, inchangé) et `plan_lignes.json`
    (traits en repère salle) ;
  - **modèle propre aimanté au plan** (`[modele_propre] plan_*`) : murs (si plan et scan
    s'accordent à 10 cm, sinon désaccord signalé), nez des rangs et giron, fond du dernier rang,
    joues et allées des gradins, bords des plateformes ; traits du plan exportés en rubans au
    sol (objet « Plan coté ») ; section « Plan coté » du rapport ;
  - ligne de commande `--plan FICHIER [--plan-echelle x1,y1,x2,y2,m]`, aussi avec
    `--modele-propre` (calage complet sur le maillage) ;
  - application : ligne « Plan coté vu de dessus », pointage de l'échelle d'un PDF/image en deux
    clics affinés à la loupe ;
  - essais : `tests/plan_test.py` (arène, scan faux de 1,5 %, bruit 1,5 cm, 100 trous) : échelle
    retrouvée à 0,001 % (DXF), témoins à 0,1 cm (DXF) / 4 cm (image 1/100 à 200 dpi) ; modèle
    propre : écarts max sans plan 9 cm (coursive), 1,4 cm (nez) → avec plan 0,1 cm et 0,0 cm.
- Icône Venue Capture (choix C4) : app iPhone 0.7.2 build 12 (AppIcon), application bureau
  (Mac .icns, Windows .ico), icône des paquets .vcap (Mac : type de document déclaré ;
  Windows : bouton « Associer les .vcap », clés de l'utilisateur seulement).

### 2026-12-09 (avancement du traitement)
- Moteur vcap 0.8.4 / application bureau 0.6.4 (demande d'Arthur) : **avancement** en 12 étapes
  (`vcap/avancement.py`) : « Étape x/12 », % de l'étape, % global pondéré par la durée habituelle
  de chaque étape (`[avancement] poids`), temps écoulé et restant estimé. Journal : une ligne
  « ── Étape x/12 » par étape ; application : deux barres (étape, global), lignes
  `@@VCAP {json}` (VCAP_AVANCEMENT=json) et, pour les calculs COLMAP d'un seul tenant, lecture
  de « Processed file [i/n] » / « Processing block [i/n] ». Boutons sur deux rangées.
- glb du modèle propre écrit sans scipy (matériau uni par objet) : il manquait dans les
  exécutables (« No module named 'scipy' »).

### 2026-12-09 (cause de l'échec de Poisson sur Mac)
- Moteur vcap 0.8.3 / application bureau 0.6.3 : cause trouvée. PoissonRecon (dans COLMAP /
  pycolmap 4.2.1) a une course de données dans l'extraction parallèle de la surface, que les
  processeurs x86 masquent et que les ARM (Apple Silicon) révèlent : « Failed to close loop »
  (colmap/colmap#4335, mkazhdan/PoissonRecon#332). Réglage `poisson_fils = "auto"` : un seul
  fil sur ARM, tous ailleurs ; essais suivants à 1 fil, maillage de secours en dernier recours.
  Diagnostic sur Mac ARM : workflow « Diagnostic Poisson (Mac ARM) », `tests/poisson_arm64.py`.

### 2026-12-09 (maillage sans Poisson, mires M2)
- Moteur vcap 0.8.2 / application bureau 0.6.2 :
  - sur le Mac d'Arthur, Poisson (pycolmap) s'arrêtait à chaque essai, même allégé : après
    `poisson_essais` (3) essais, **maillage de secours** sans PoissonRecon (distance signée aux
    points orientés, grille `secours_voxel_m` 2 cm, tétraèdres, numpy seul) ; `maillage = "secours"`
    pour sauter Poisson ; boîte d'essai bruitée à 0,5 mm en médiane ;
  - bilan sur place : un modèle non produit par échec du logiciel n'envoie plus rescanner ;
  - **mires M2 rév. A** : 8 mires toutes différentes (DICT_5X5_250, premiers ids 0, 17 … 119),
    n° 1-6 A3 (50 mm), n° 7-8 A4 (35 mm), côté de carré par mire (`carres_m_par_mire`),
    réglages du traitement + mires déclarées par l'app réunis (`spec_mires`), une seule détection
    des marqueurs par photo ; essai `tests/mires_m2_test.py`.

### 2026-12-09 (Poisson protégé)
- Moteur vcap 0.8.1 / application bureau 0.6.1 : sur le Mac d'Arthur, le contrôle rapide de la
  capture de test s'arrêtait net dans le maillage de Poisson (PoissonRecon de pycolmap,
  « Failed to close loop », SIGABRT). Poisson tourne désormais dans un processus à part
  (`--poisson-enfant`, usage interne) ; s'il s'arrête, nouvel essai avec les points nettoyés
  (un par cube de 4 mm, normales unitaires), puis profondeur -1 et -2 (réglages
  `poisson_essais`, `poisson_pas_nettoyage_m`). Essai de mise au point : `VCAP_TEST_POISSON_ECHEC=n`
  fait échouer les n premiers essais.

### 2026-12-09 (nom « Venue Capture » partout, paquets .vcap)
- Décision d'Arthur : abandon du nom « ledcap ». Moteur de traitement 0.8.0 (sur la 0.7.0, même
  calcul) : module `vcap` (`python -m vcap`, alias `python -m venuecapture`), journal `[vcap]`,
  paquets **`.vcap`** (manifeste `format = "vcap"`, FORMAT_VERSION 1 inchangé), réglages du lieu
  `vcap.toml`, capture.json `format = "vcap-capture"`, variable `VCAP_GARDER_CONTROLE`, cache
  `~/.cache/vcap`. Toujours lus : anciens paquets `.ledcap`, `ledcap.toml`, `LEDCAP_GARDER_CONTROLE`,
  cache `~/.cache/ledcap`, capture.json « ledcap-capture ».
- Application bureau 0.6.0 (moteur 0.8.0) ; app iPhone 0.7.1 build 11 (textes et capture.json
  renommés, rien d'autre). Zip du moteur : `venue-capture-traitement-0.8.0.zip`.
- Dossier de capture de test « salle de synthèse 0.7 » rév. A (`test/`), au format de l'app 0.7.
- Les entrées ci-dessous gardent les noms de l'époque (ledcap-build, .ledcap).

### 2026-12-09 (add-on)
- Add-on 0.9.0 (2026-12-07, sur la 0.8.0) : extension « depuis le scan détaillé » (tranche du maillage répétée en miroir ou à la travée, fond repoussé, boîte en secours, éléments loin des parois exclus) ; écart à une vraie salle longue 0,25 % contre 1,49 % avec la boîte.
- Add-on 0.9.1 : paquets `.vcap` (manifeste format = "vcap") acceptés, anciens `.ledcap` toujours lus ; sélecteur *.vcap;*.ledcap ; libellés « .vcap ».

### 2026-12-09 (modèle propre pour Depence)
- ledcap-build 0.7.0 (sur la 0.6.0) : **modèle propre** (`ledcap/propre.py`, réglages
  `[modele_propre]`), tiré du modèle détaillé, dans `venue/modele_propre/` (OBJ à objets et
  matériaux nommés, glb, `modele_propre.json`, vue de dessus) et `venue.propre` du manifeste :
  - enveloppe : sol, plafond, murs en plans exacts recalés sur le scan, seulement si le scan
    les confirme (sinon la paroi reste scannée) ;
  - gradins : blocs reconnus à leur pente régulière (direction calée sur les axes de la salle,
    ou libre au quart de degré pour un bloc de coin), escalier paramétrique ajusté (giron,
    contremarche, hauteur du 1er rang ; une mesure au-dessus du modèle, un siège, coûte peu),
    morceaux d'un même bloc réunis, palier ou coursive devant le 1er rang reconnu, joues
    recalées sur les faces vues, **allées à demi-marches** modélisées à part, sièges gardés en
    maillage scanné sous le bloc (« Gradin A - sièges et objets (scan) ») ; deux passes : une
    tribune en surplomb au-dessus d'une autre est trouvée ;
  - plateformes (scène, régie, coursive) : dessus plat, emprise rectangle ou polygone, bords
    recalés sur les faces verticales, épaisseur si le dessous est vu ;
  - accroches : poutres, IPN et ponts sous le plafond (position, longueur, hauteur sous poutre),
    prolongés jusqu'au mur ; les repères visés avec l'app y sont rapprochés (écart de hauteur) ;
  - tout le reste en « Volumes (scan) » ;
  - écart de chaque objet au scan (part vue, écart à 90 % par plaques de 50 cm, le bruit du scan
    se moyenne) et état : conforme (±2 cm enveloppe et accroches, ±5 cm volumes), à vérifier
    (peu vu), écart ; section du rapport et avertissements.
  - `python -m ledcap --modele-propre paquet.ledcap [--config cotes.toml] [--dans-paquet]` refait
    le modèle propre d'un paquet existant en quelques secondes ; `gradins_giron_impose_m` et
    `gradins_contremarche_impose_m` imposent des cotes prises au télémètre.
- App iPhone 0.7.0 (build 10) : **cotes au télémètre** dans la passe « Accroches, IPN et
  cotes » (Distance, Hauteur, Giron, Contremarche : visée comme un point d'accroche, valeur
  tapée), écrites dans `points` de `capture.json` (`kind` = `cote_distance`…, `valeur_m`) ;
  bilan de fin. Format de capture inchangé (2). ledcap 0.7.0 les met à part dans le
  manifeste (`cotes`, l'add-on ne lit que `rigging`), les compare au modèle propre (distance et
  hauteur ±2 cm, giron et contremarche ±1 cm, réglages `cotes_*`), impose giron et
  contremarche au gradin visé, et annonce un écart d'échelle si plusieurs distances de plus de
  5 m concordent. Essai (arène, visées à 3 cm près) : terrain de 20 m à 2 mm, hauteur sous IPN
  à 3 mm, une cote fausse de 3 cm signalée.
- Application bureau 0.5.0 : embarque ledcap-build 0.7.0 ; bouton « Modèle propre (Depence) »
  (sort le modèle à côté du paquet, ou le refait avec les réglages du moment).
- Mesures : arène d'essai sans rendu photo (`tests/synth_propre.py`, `tests/propre_test.py` :
  30 × 40 × 12 m, gradin de 10 rangs avec sièges et allée, bloc de coin tourné de 30°,
  coursive en surplomb et tribune haute, scène, régie, 3 IPN, un pont). Bruit 5 mm, 40 trous :
  tous les objets retrouvés, girons et contremarches au mm, emprises au cm, hauteurs sous poutre
  à 3 mm, 17 objets conformes sur 17, 56 s. Bruit 15 mm, 120 trous : mêmes objets, rangs à
  ±1 cm, bloc de coin à 0,9°, 17/17 conformes. Salle de synthèse scannée (LiDAR + photos) :
  gradin (4 rangs 0,50 × 0,35) et régie retrouvés au mm. Photos seules, moteur intégré (CPU) :
  gradin mal reconstruit par le moteur (1er rang manquant), signalé « écart » ; avec les cotes
  imposées, rangs au bon pas, 1er rang toujours manquant (non mesuré par le scan).
- Limites : gradins pleins jusqu'à leur appui (dessous non modélisé), allées repérées par
  bandes de 20 cm, garde-corps et rambardes vitrées non reconnus (restent scannés s'ils le
  sont), murs non plans gardés en maillage.

### 2026-12-07 (confiance du scan)
- App iPhone 0.6.0 (build 8, sur la 0.5.0) : **précision attendue** de chaque cube (distance,
  écart entre les vues, résolution de la stéréo du traitement), vert seulement à ± 2 cm
  (`precision_cible_mm`) ; **surfaces unies ou trop sombres en bleu** (détail de chaque photo
  mesuré par blocs, `detail_min`, `luminance_min`) ; sol, plafond et murs vus à plus de 60° de
  leur normale ne comptent plus ; bilan « Prêt pour Depence » ; `couverture_lieu.json` (cubes,
  état, précision) écrit avec la capture ; **reprise** : import de `<paquet>_reprise.json`
  (bouton ↩︎ d'une capture), zones remises en rouge, seules les nouvelles photos les valident.
  Réglages `modele` (`_aide_confiance`). Format de capture inchangé (2, fichiers ajoutés).
  Build 9 : lieux sur plusieurs hauteurs (plafond = plan vu d'en dessous seulement, sol = plus
  grand plan vu d'au-dessus, photo de raccord tous les 30 cm de hauteur, sauts du suivi AR
  détectés et comptés, `sauts_de_suivi` dans `venue_coverage`). Réglages `niveaux`.
- ledcap-build 0.6.0 (sur la 0.5.0) : **contrôle de fidélité** du modèle détaillé, sans vérité
  terrain : surface mesurée / peu sûre / devinée (points denses sous chaque sommet), trous sur
  les faces de la salle, points de contrôle de l'alignement, photos témoins (4 %, 12 au plus,
  retirées de la texture, modèle rendu depuis leur point de vue et comparé bloc par bloc),
  verdict par partie (« fiable », « réserves », « à reprendre ») dans le rapport, modèle coloré
  `fidelite/confiance.glb`, cartes vue de dessus et plafond, planches des témoins,
  `reprise.json` (zones à reprendre, repère salle et repères AR de l'app). Accord avec
  `couverture_lieu.json` de l'app ≥ 0.6.0. Réglages `[controle_fidelite]`.
- Application bureau 0.4.0 : embarque ledcap-build 0.6.0 ; « Voir le rapport » extrait aussi
  les images du contrôle.
- Contrôle rapide sur place (`--rapide`, `ledcap/rapide.toml`, bouton de l'appli bureau) : bilan
  en fin de journal (photos alignées, zones non reliées, verdict, zones à reprendre). Salle de
  synthèse : mêmes trous et même verdict que le traitement complet, 17 min contre 26 min sur 4
  cœurs CPU. Nouveau réglage `[alignement] taille_max_px` (0 par défaut ; 1 600 px dégrade
  l'alignement : à éviter).
- Mesures, salle de synthèse (145 photos), moteur intégré (CPU) :

  | Classe annoncée par le traitement | Photos seules : surface | à moins de 2 cm | faux de plus de 5 cm | LiDAR + photos : surface | à moins de 2 cm | faux de plus de 5 cm |
  | --- | --- | --- | --- | --- | --- | --- |
  | Mesurée | 114 m² | 99,2 % | 0,3 % | 175 m² | 99,6 % | 0,0 % |
  | Peu sûre | 21 m² | 81,1 % | 6,0 % | 18 m² | 94,7 % | 2,1 % |
  | Devinée | 14 m² | 27,3 % | 39,8 % | 3 m² | 25,9 % | 36,8 % |

  95 % de la surface réellement fausse (> 5 cm) est signalée (peu sûre ou devinée), dans les
  deux cas. Photos seules : trous sol 35 %, plafond 29 %, murs 9 %, verdict « à reprendre ».
  LiDAR + photos : trous sol 0,4 %, plafond 4,8 %, murs 2,9 %, verdict « réserves » (plafond
  troué, volumes devinés à 7 %). Photos témoins : 97 % et 99 % de concordance.
  Règles de l'app rejouées sur les vraies poses (`tests/simu_app_confiance.py`) : la vraie
  surface des cubes verts est reconstruite à 91 % (murs) et 94 % (plafond) à moins de 2 cm, mais
  à 55 % (sol) et 28 % (volumes) avec le moteur intégré (CPU) : l'app garantit la couverture,
  pas la qualité du moteur ; c'est le contrôle du traitement qui tranche.

### 2026-12-06 (relief en mode photos seules)
- App iPhone 0.4.0 (build 6, sur la 0.3.0) : passe **« Marche dans la salle »** (déclenchement
  tous les 60 cm de déplacement de côté par rapport à la visée ou à chaque rotation de 20°,
  conseil « en crabe » si l'on avance vers le sujet, carte vue de dessus des endroits
  parcourus, compteurs de vues vers le plafond et vers le sol) et passe **« Tour d'objet »**
  (on touche l'objet, deux anneaux de 24 secteurs à remplir, déclenchement quand l'objet est au
  centre ; `object` et `object_center` écrits dans capture.json). Réglages `volumes`.
  Format de capture inchangé (2, champs ajoutés ignorés par ledcap-build).
- Salle de synthèse complète (`SYNTH_DENSE=1`) : gradins avec 80 sièges et dossiers, scène et
  nez de scène, 2 IPN 200, pont (2 tubes, barreaux, élingues), enceinte accrochée, pilier,
  régie ; passes de la 0.4 en plus de la capture actuelle ; `SYNTH_CRABE=1` ajoute la marche
  en crabe sous le plafond ; `SYNTH_GT_ONLY=1` réécrit la vérité terrain seule.
  `tests/fidelite.py` mesure aussi par objet (sièges, gradins, scène, pilier et régie, accroches).
- Mesures, photos seules, moteur intégré (CPU), part de la vraie surface vue à moins de 2 cm :

  | Zone | 145 photos (capture actuelle) | 291 photos (+ tours, marche) | 314 photos (+ plafond en crabe) |
  | --- | --- | --- | --- |
  | Sol | 51 % | 95 % | 94 % |
  | Murs | 93 % | 97 % | 96 % |
  | Plafond | 59 % | 56 % | 81 % |
  | Sièges | 21 % | 64 % | 64 % |
  | Gradins (marches) | 4 % | 38 % | 31 % |
  | Scène | 59 % | 79 % | 78 % |
  | Pilier et régie | 13 % | 72 % | 73 % |
  | Accroches (IPN, pont, enceinte) | 22 % | 19 % | 48 % (64 % à 5 cm) |

  En avançant en visant le plafond, la stéréo rejette toutes les paires (déplacement dans
  l'axe de visée) : d'où la marche en crabe de l'app 0.4.0. Précision médiane 0,2 à 1,5 cm
  selon les zones. Les gradins restent à 31-38 % : les marches sont cachées par les sièges.
  Image : fidelite/relief_photos_seules.jpg (fichiers du projet).

### 2026-12-05 (nuit, fidélité des modèles 3D)
- ledcap-build 0.5.0 (sur la 0.4.1) : **modèle détaillé** du lieu, vrai maillage texturé en plus
  de la boîte de 6 faces (`venue/lieu_detaille/` et version allégée `venue/lieu_leger/`, OBJ +
  glb, manifeste `venue.detailed`). Moteurs : OpenMVS (binaires externes), COLMAP CUDA
  (colmap.exe de l'application bureau Windows ou pycolmap CUDA), stéréo intégrée OpenCV (CPU).
  Profondeur LiDAR de l'app fusionnée (confiance ≥ haute, pose de la trame de profondeur).
  Plans dominants redressés (murs, sol, marches exacts), simplification après redressement,
  dépliage UV par blocs (xatlas, 7 × plus rapide), texture cuite depuis les photos les plus
  nettes et frontales (personnes masquées), version allégée. Réglages `[modele_detaille]`.
  Nouvelle dépendance : xatlas.
  Salle de synthèse avec gradins, pilier et régie (`SYNTH_VOLUMES=1`, `SYNTH_LIDAR=1`),
  mesure `tests/fidelite.py` sur la surface vue : moteur intégré + LiDAR, volumes à 97,7 %
  à moins de 2 cm (boîte : 0,7 %), précision médiane 1 à 2 mm, 95 % à 3,6 cm sur les volumes,
  surfaces planes à 1 mm ; 400 000 faces, texture 4880² à 4 mm/px, 19 min sur 4 cœurs.
  Photos seules, moteur intégré (CPU) : murs à 90 % à moins de 2 cm, sol 56 %, volumes 30 %
  seulement (trous) ; les moteurs colmap (GPU) et openmvs n'ont pas pu être essayés dans le
  cloud (pas de carte NVIDIA).
- App iPhone 0.3.0 (build 5, sur la 0.2.2) : une zone du lieu ne passe au vert qu'avec deux
  bonnes vues écartées d'au moins 10° (`lieu_parallaxe_min_deg`) ; mode LiDAR : carte de
  confiance (`_conf.u8`) et pose de la trame de profondeur (`depth_ar_transform`) enregistrées ;
  qualité JPEG réglable (0,95 au lieu de 0,92).
- Add-on 0.8.0 (sur la 0.7.0) : import du modèle détaillé (complet ou allégé), collection
  « LED - Lieu détaillé (capture) » ; paquet « lieu seul » : il remplace la boîte à l'écran.
- Application bureau 0.3.0 : embarque ledcap-build 0.5.0 et xatlas.

### 2026-12-05 (add-on, soir)
- Add-on 0.7.0 : import des paquets « lieu seul » (`content: lieu`, sans héros ni mur LED) : lieu entier visible, plan coté et points d'accroche, sans salle projetée, extension ni caméra hors-axe. Paquets « mur_led » inchangés.

### 2026-12-05 (nuit, application bureau 0.2.1)
- Application bureau 0.2.1 : embarque ledcap-build 0.4.1 ; champ « Photo maîtresse (facultatif) »
  dans la fenêtre (= `--photo-maitresse`, mur LED choisi après la capture ; vide = paquet « lieu
  seul » s'il n'y a pas de photo maîtresse dans la capture).

### 2026-12-05 (nuit, mur LED facultatif)
- App iPhone 0.2.2 (build 4) : désigner le mur LED devient facultatif (scan pour Depence seul,
  ou lieu scanné avant l'installation du mur). Passe « Détail du lieu » quand aucun mur n'est
  choisi, déclenchement automatique sans mur, bilan adapté (mur LED « non désigné » en info).
- ledcap-build 0.4.1 (sur la 0.4.0) : sans photo maîtresse ni surfaces étiquetées, repère de la
  salle par les plans dominants du nuage et paquet « lieu seul » (`content: "lieu"`,
  `led_wall: null`, `heroes` vide). Option `--photo-maitresse` / `[lieu] photo_maitresse` :
  choisir le mur LED après la capture. Salle de synthèse sans mur désigné : 6,003 × 3,001 ×
  8,005 m, accroche P1 à 1 cm près ; non-régression du cas étiqueté : 6,003 × 3,001 × 7,994 m.

### 2026-12-05 (soir, GPU sous Windows)
- ledcap-build 0.4.0 : calcul GPU sous Windows par COLMAP CUDA officiel (colmap.exe, même version
  4.2.1 que pycolmap, donc même base) pour l'extraction et l'appariement ; reconstruction par pycolmap.
  Carte NVIDIA détectée par nvidia-smi ; sans carte, ou si colmap.exe échoue, repli automatique sur
  le processeur. Nouveaux réglages `[alignement] colmap_exe` et `gpu_index`. `--verifier` essaie
  colmap.exe (sur le GPU s'il y en a un). Choix d'Arthur : rester 100 % Windows (pas de WSL2).
- Application bureau 0.2.0 : la version Windows embarque COLMAP CUDA 4.2.1 (dossier colmap\,
  sans les tests ni le moteur ONNX CUDA). Mac inchangé à part le numéro (pas de CUDA sur Mac).

### 2026-12-05 (application bureau)
- Venue Capture, application bureau 0.1.0 : exécutables autonomes (sans Python) pour Mac Apple Silicon
  (M1 à M4 et suivants, macOS 13+) et Windows 10/11 x64, compilés et vérifiés par GitHub Actions
  (`build-desktop.yml`). Fenêtre : dossier de capture, paquet, dossier de travail, réglages, bande ;
  lancer / arrêter, journal en direct (copié dans journal.txt), vérification, mires, rapport.
  Ligne de commande `venuecapture-cli` identique à `python -m ledcap`.
- ledcap-build 0.3.2 (correction, résultats identiques) : option `--verifier` ; message clair
  quand un mur n'a aucune photo alignée (au lieu d'une erreur KeyError) ;
  fichiers texte écrits en UTF-8 (sous Windows, le manifeste partait en cp1252) ; le traitement
  entre dans le dépôt GitHub (dossier traitement/).
- Limite : pycolmap n'existe pas en version CUDA pour Windows ni Mac, l'alignement y tourne sur CPU.

### 2026-12-05 (nom)
- L'ensemble app iPhone + traitement s'appelle désormais **Venue Capture** (choix d'Arthur).
  App : nom affiché, projet Xcode et IPA « VenueCapture », identifiant fr.venuecapture.app
  (à partir de la 0.2.1 ; la 0.1.0 garde l'ancien nom). Traitement : module `ledcap` et format
  `.ledcap` inchangés pour la compatibilité, alias `python -m venuecapture`.

### 2026-12-05 (add-on, matinée)
- Add-on 0.6.2 : libellés « Venue Capture » pour l'import .ledcap (aucun changement de format).
- Add-on 0.6.1 : import du plan coté du manifeste (collection « LED - Plan coté (capture) »,
  posé au sol, non rendu ; réimport sans doublon).
- Add-on 0.6.0 : panneau « 4. Public et point de vue » : zone public, décalage apparent par
  place, meilleur point de vue (moyenne ou 90 % du public), carte d'erreur au sol, décalage
  selon la profondeur E.
- Add-on 0.5.0 : export Resolume Arena (H.264 par Blender, DXV via FFmpeg ≥ 7.0, séquence PNG
  pour Alley), à la résolution du mur.
- Add-on 0.4.1 : calcul des ports Novastar retiré (hors du rôle de l'add-on).
- Add-on 0.4.0 : presets de dalles P2.9 500 × 500 et 500 × 1000 (pitch réel 2,976 mm).

### 2026-12-05 (matin)
- App Capture 0.2.1 : zones masquées (violet, « faire le tour de l'objet ») par les surfaces
  détectées et, sur iPhone à LiDAR, par la profondeur en direct ; légende de la carte (non
  couvert, à compléter, couvert, masqué) ; masque des personnes (segmentation ARKit) enregistré
  avec chaque photo, alerte « Personne dans le champ », déclenchement automatique suspendu.
- ledcap-build 0.3.1 : plan coté facultatif (`[plan]`) : échelle recalée sur ses cotes, plan
  posé au sol ; personnes ignorées (alignement et textures). Synthèse : erreur d'échelle de 2 %
  corrigée par le plan ; personne simulée présente sur 7,3 % de la texture du sol sans masque,
  0 % avec.

### 2026-12-05 (nuit)
- App Capture 0.2.0 (format de capture 2) : reprise d'une capture interrompue (carte AR
  enregistrée, recalage, couverture restaurée) ; zones pour les lieux sur plusieurs niveaux,
  avec redémarrage du suivi (repères AR numérotés) ; passe « Accroches » : points d'accroche et
  poutres IPN visés depuis deux endroits ; distance visée enregistrée par photo. Compilée par
  GitHub Actions (Xcode 26.6), branche v0.2 du dépôt capture-led-wal.
- ledcap-build 0.3.0 : poses AR recalées par repère (échelle de contrôle, échelle de secours
  sans mire) ; appariement « ar » guidé par les poses, raccord entre repères par images
  semblables (arbre de vocabulaire COLMAP) ; focale ARKit utilisée pour les photos de l'app ;
  points d'accroche et IPN triangulés dans le repère de la salle ; zones dans le rapport.
  Salle de synthèse, deux repères AR, poses bruitées (1 cm, 0,2°) : 102/103 photos alignées,
  W/H/D à 0,1 % près, échelle AR à 0,09 % des mires, points d'accroche à 22 mm près au plus.
- Add-on 0.3.0 : import des points d'accroche (empties) et des IPN (poutre 200 × 100 mm et
  extrémités), collection « LED - Points d'accroche (capture) ».
- App Capture 0.1.0 compilée sans erreur (Xcode 26.6), IPA installable avec Sideloadly.

### 2026-12-05 (suite)
- App iPhone Capture 0.1.0 : passes guidées, carte de couverture en direct (sombre / orange / vert),
  déclenchement automatique, contrôles qualité, mode LiDAR facultatif, export zip. Réglages dans
  capture_defaults.json, surchargeables sur le téléphone par capture_settings.json.

### 2026-12-05
- ledcap-build 0.2.0 : réglages dans des fichiers `.toml` (defaults.toml < ledcap.toml du lieu < --config) ;
  mode dossiers pour l'essai sans app ; verticale sans IMU (photo maîtresse de niveau + plan du sol) ;
  photos HEIC et orientation EXIF ; modèle de distorsion RADIAL par défaut ; appariement séquentiel
  pour les grands lieux ; GPU (CUDA) si disponible ; cotes de contrôle ; version et réglages
  recopiés dans le manifeste.
- Fiche de prise de vue P1 rév. A et mires M1 rév. A (PDF A3 et A4).

### 2026-12-04
- ledcap-build 0.1.0 (script unique) et add-on 0.2.0 : import .ledcap, mode « Texture dédiée ».
  Testés sur salle de synthèse : netteté de l'extension 95 % (v0.1 : ~50 %).

### 2026-12-03
- Add-on 0.1.0 : salle par photo calibrée fSpy, extension par bande répétée, rendu hors-axe.
