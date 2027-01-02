# Journal du traitement : moteur `vcap`, application bureau, format .vcap, mires, fiche

Versions actuelles : moteur dans `traitement/vcap/__init__.py` (`__version__`), application
bureau dans `traitement/venuecapture/packaging_info.py` (`APP_VERSION`)
(`python3 .github/scripts/versions.py liste`). Release : tag `desktop-v<version bureau>`
(exécutables Mac Apple Silicon et Windows x64, moteur embarqué).

| Élément | Version actuelle | Compatible avec |
| --- | --- | --- |
| Venue Capture, traitement (moteur `vcap`, ex `ledcap-build`) | 0.22.0 (sol et murs plats, tribunes et sièges un par un, paniers de basket ; 0.21.0 = barrières et grilles mesurées fil par fil sur les photos ; 0.20.0 = points faux retirés du scan, « AI enhance » limité aux trous, étagères détaillées, LiDAR pour l'IA ; 0.19.0 = « AI enhance » facultatif : volumes propres posés par une IA ; 0.18.0 = moteurs RealityScan, ACMMP et combiné au choix, banc des moteurs sur PC ; 0.17.0 = maillage OpenMVS (Poisson en secours), murs unis complétés par les plans ARKit ; 0.16.0 = vidéo de drone jointe au scan de l'iPhone, GoPro fisheye redressée ; 0.15.0 = stéréo sur murs peu texturés, ETH3D ; 0.14.0 = photos en vrac, vidéos, échelle sans mire, banc de mesure ; 0.13.0 = bilan des pièces et passages ; 0.12.0 = sièges dupliqués depuis un siège modèle ; 0.11.0 = points de vigilance de l'app ; 0.10.0 = lieux complexes) | lit les formats de capture 1 et 2, produit le format .vcap 1 (contrôle de fidélité, reprise.json, modèle propre pour Depence, plan coté calé) ; lit les plans DXF, PDF et image ; lit encore les anciens .ledcap et ledcap.toml |
| Format de paquet `.vcap` (ex `.ledcap`) | 1 (champs ajoutés : zones, rigging, plan, plan_lignes.json, venue.detailed, venue.detailed.confiance, fidelite/, reprise.json, venue.propre) | add-on ≥ 0.9.1 pour .vcap (≥ 0.2.0 pour un ancien .ledcap) ; points d'accroche : add-on ≥ 0.3.0 |
| Fiche de prise de vue | P1 rév. A | moteur ≥ 0.2.0 (mode dossiers) |
| Mires ChArUco | M2 rév. A (8 mires : n° 1-6 A3 carré 50 mm, n° 7-8 A4 carré 35 mm) | moteur ≥ 0.8.2 ; n° 1-2 = mires A3 de M1 rév. A ; M1 A4 retirée |
| Venue Capture, application bureau (Mac Apple Silicon, Windows x64) | 0.21.0 | embarque le moteur vcap 0.22.0 ; case « AI enhance » (Claude Code installé et connecté sur le poste) ; moteur RealityScan si installé et ACMMP embarqué (Windows, carte NVIDIA) ; vidéos drone jointes au scan ; retour vidéo du drone en direct (DJI Fly en RTMP, ffmpeg embarqué) ; cote connue pointée sur une photo ; aperçu en direct (app iPhone ≥ 0.12.0, couverture vérifiée avec l'app ≥ 0.15.0) ; icône C4, paquets .vcap associés ; Windows : COLMAP CUDA 4.2.1 (alignement et modèle détaillé) |

Règle : toute modification du code du traitement (`traitement/vcap/`, `traitement/venuecapture/`,
`traitement/packaging/`, `requirements*.txt`) monte la version de l'application bureau, et celle
du moteur si `traitement/vcap/` change ; ajouter ici, en haut, un titre qui cite les nouveaux
numéros, par ex. `## bureau 0.6.5 · vcap 0.8.5 — <date>`. La CI refuse sinon (voir CLAUDE.md).
Mettre à jour le tableau ci-dessus si une compatibilité change.

## bureau 0.21.0 · vcap 0.22.0 — 2027-01-01

Demande d'Arthur, après le compte rendu des barrières : le sol a des artéfacts là où il devrait être plat, les
gradins font « un pâté arrondi » au lieu des vrais sièges, il faut les paniers de basket, et tout le reste de la
salle est brouillon. Le tout sans IA, dans le modèle détaillé, avant la texture (`[nettete]`, `[tribunes]`, `[paniers]`).
- **Surfaces nettes** (`vcap/nettete.py`) : sol, murs et scène, parallèles aux axes du lieu, sont redessinés en
  panneaux plats aux bords francs, de niveau avec le plus grand sol. Trous bouchés si les photos voient la surface, ou si le trou est entouré et fait
  moins de 6 m² (surface comptée à part, `plans_combles_m2`) ; coupures de moins de 1,5 m des devants de scène fermées. Un relief de moins de 6 cm posé dessus peut être aplati.
- **Tribunes et sièges** (`vcap/tribunes.py`) : les points du scan, regardés dans l'axe des rangs, donnent la marche,
  le giron et le dossier ; l'écart entre sièges se lit sur les photos ; chaque place présente est dessinée, les
  allées restent libres. Cote non visible dans le scan : valeur courante (`[tribunes]`). La largeur du jeu entre
  deux sièges est toujours supposée (10 % de l'écart).
- **Paniers de basket** (`vcap/paniers.py`) : planche officielle trouvée dans le scan et calée sur ses bords dans les
  photos, gardée seulement si le cercle y est visible ; bras et socle mesurés sur le scan. Le filet n'est pas dessiné.
- **Sol du repère** (`pipeline.py`) : si aucun plan horizontal n'est sous les appareils (parquet brillant), le sol est
  pris dans la couche de points la plus fournie sous eux. Avant, l'arène arrivait avec son sol 7 à 12 m sous le zéro.
- Les barrières se cherchent sur le scan d'avant ces surfaces (`scan_brut.npz`, dossier de travail).
- Après redessin, seuls les éclats de moins de 0,3 m² collés à une surface redessinée sont effacés ; un petit morceau
  ailleurs peut être un objet et reste. Sans cette règle, la pièce « terrains » du banc perdait 3,5 points de F à 5 cm
  (rejoué sur les mêmes scans, sans puis avec l'étape : terrains 60,9 → 60,6 ; kicker 40,0 → 39,5).
- Bilan dans `quality.detailed_model.nettete` du paquet. Pas fait en contrôle rapide sur place.
- Limites : au moins 3 rangs droits avec dossiers, parallèles à un mur ; paniers aux cotes officielles ; plans de
  biais et poutres seulement lissés. Jamais essayé sur de vraies photos de salle de sport.
- Mesuré sur l'arène de synthèse, part des surfaces justes à 5 cm près, avant puis après, 230 photos : tout 65 et
  77 %, gradins 18 et 68 %, sièges 41 et 60 %, scène 33 et 43 %, paniers 51 et 78 % ; note F à 5 cm 74,3 et 82,2.
  Une marche au sol de moins de 6 cm (parquet posé sur la dalle) peut être perdue.
- Essai : `tests/nettete_test.py`.

## bureau 0.20.0 · vcap 0.21.0 — 2026-12-31

Demande d'Arthur : « trouve une solution pour avoir ces barrières » (barrières grillagées absentes du modèle).
- **Barrières et grilles dans le modèle détaillé** (`vcap/grilles.py`, `[grilles]`, actif d'office, sans IA) : la
  stéréo perd un fil de 5 mm, car elle voit le fond au travers. Le moteur cherche les plans verticaux où les traits
  de plusieurs photos tombent au même endroit à intervalle régulier, puis mesure chaque barreau, les poteaux et les
  lisses. Une surface pleine, un trait qui continue hors de la grille ou un pas irrégulier sont écartés.
- Paquet : objets `grille_n_cadre` et `grille_n_fils` ajoutés à `lieu_detaille` et `lieu_leger` (OBJ et GLB) ;
  aussi à part dans `venue/grilles/` (`grilles.json` : cotes, part de barreaux mesurés et devinés). L'add-on actuel les importe tels quels.
  Le modèle propre et « AI enhance » continuent de se caler sur le scan seul ; `lieu_complete.glb` reçoit les grilles.
- `python -m vcap --grilles-paquet lieu.vcap --work travail` : sur un paquet déjà traité.
- Essai sur l'arène de synthèse (une seule salle, simulée ; 230 photos, 210 alignées) : fils justes à 2 cm près,
  0,4 % avant, 99 % après ; cadres 8 % avant, 87 % après ; les 18 panneaux des deux barrières sont là ; 2 à 5 min.
- Limites : au moins 4 photos à moins de 6 m, à peu près en face, sinon la barrière reste absente ; barreaux
  verticaux réguliers, de 2,5 à 20 cm d'écart, sur un plan droit parallèle à un mur. Garde-corps à lisses seules
  et bras de paniers : pas traités. De deux grilles parallèles à moins de 1,5 m, une seule est gardée.
  Largeur du fil à 1 ou 2 mm près. Jamais essayé sur de vraies photos.
- Essai : `tests/grilles_test.py` (grille, traits peints sur un mur, mur nu).

## bureau 0.19.0 · vcap 0.20.0 — 2026-12-30

Demandes d'Arthur : enlever les points faux, garder le scan là où il est bon, étagères détaillées,
photos d'origine et LiDAR pour l'IA, salle d'essai façon Espace 3000.
- **Points faux retirés du modèle détaillé** (`vcap/nettoyage.py`, `points_faux`) : chaque face est
  confrontée à la profondeur vue par toutes les photos. Partent celles à travers lesquelles les
  photos voient, celles que rien ne confirme loin de tout point mesuré, et les petits morceaux
  isolés que presque rien ne confirme. `points_faux = false` rend l'ancien résultat.
- **« AI enhance » ne remplit que les trous** (`fusionner`) : le scan reste tel quel partout où les
  photos le confirment ; les surfaces de l'IA sont d'abord ramenées sur le scan voisin.
- **Étagères** (`vcap/ia_etagere.py`, outil `detailler`) : l'IA pointe tablettes, montants et rangées
  sur une photo ; le code les recale à quelques millimètres près et compte les photos qui les
  confirment. Moins de deux photos : « deviné ». Avant, un rayonnage devenait un bloc plein.
- **Photos d'origine** : les zooms de l'IA sont pris dans la photo en pleine résolution.
- **LiDAR, s'il y en a** : ses points servent au tri des points faux et au calage des volumes de
  l'IA. Rien ne change pour un scan en photos seules.
- **Correctif des lieux complexes** : dans une arène, des sièges et barrières identiques créaient de
  faux points très loin (salle annoncée de 608 m, puis arrêt faute de mémoire). Les dimensions
  viennent maintenant des points vus par au moins trois photos.
- Tests : `tests/nettoyage_test.py`, `tests/ia_test.py`. Salle d'essai : `tests/synth_arene.py`
  (terrain 28 × 15 m, tribunes sur deux niveaux, charpente bois, paniers, mur LED, barrières
  grillagées ; dimensions supposées, ce n'est pas un relevé de l'Espace 3000).
- Calage et remplissage des trous plus rapides sur les grands lieux (carreaux limités à 1,5 million, photos
  traitées en parallèle) ; un volume très mince ne bloque plus la reprise du modèle.
- ETH3D (mêmes scans et mêmes volumes, IA jouée par Claude), F 2 cm avant puis après : office 36,2 →
  47,0, kicker 37,2 → 44,0, terrains 23,0 → 29,5. F 5 cm : 81,5 → 81,4, 71,5 → 74,6, 58,3 → 58,4.
  Nettoyage seul, part du scan juste à 5 cm : 73,5 → 76,7, 81,9 → 84,2 et 87,3 → 88,7 %.
- Arène d'essai (161 photos sur 170, IA jouée par Claude, salle connue de lui : pas à l'aveugle), F 5 cm :
  scan 79,1, complété par l'IA 84,5 ; avec LiDAR simulé 79,2 puis 85,0. Barrières grillagées et bras de
  paniers absents du modèle.
- Limites : les surfaces lointaines posées par l'IA restent moins justes que le scan (terrains) ;
  charpente courbe ou en pente, grillages et sièges ne sont pas dessinés par l'IA.

## bureau 0.18.0 · vcap 0.19.0 — 2026-12-29

« AI enhance » (demande d'Arthur, idée venue de blender-anything ; aucun code repris) : une IA
reconnaît murs, marches, scène, régie, piliers et poutres sur les photos déjà alignées et les
pose en volumes simples ; notre code les cale sur les photos et le scan. Désactivé par défaut.
- **Étape facultative** (`vcap/ia.py`, `[ai_enhance]`) : case dans l'application bureau (décochée
  à chaque lancement, car des photos du lieu partent chez Claude), `--ai-enhance` /
  `--no-ai-enhance`, ou `--ai-enhance-paquet p.vcap --work travail` sur un scan déjà traité.
  Plafonds : dépense (`plafond_usd`), durée (`duree_max_min`). En cas d'échec, le paquet scanné
  reste tel quel.
- **Appel à l'IA isolé** (`MOTEURS`) : aujourd'hui Claude Code et le compte connecté sur le poste ;
  un compte API ou un serveur à nous s'ajoute sans toucher au reste. Tokens et coût de chaque
  salle sont écrits dans `modele_ia.json`.
- **Calage sans IA** (`vcap/ia_geometrie.py`) : chaque face est ajustée sur les arêtes visibles de
  toutes les photos et sur le scan. Les coins pointés placent ensemble les faces de leur volume,
  même pris de presque un seul endroit, et corrigent la direction d'un volume de biais. Les zones
  sombres des photos sont relevées avant la recherche des arêtes. Une face que les photos ne
  confirment pas reste où elle a été posée. Une arête très loin de l'axe d'une photo n'est plus
  repliée en son milieu par la distorsion. Les murs de longs couloirs se traitent plus vite. C'est le code, pas l'IA, qui classe chaque objet :
  mesuré, estimé ou deviné.
- **Sorties** dans `venue/modele_ia/` : `modele_ia.obj` (objets nommés), `lieu_complete.glb` (scan
  complété par ces surfaces), `modele_ia.json`. Le modèle détaillé d'origine n'est pas modifié.
- **Verticale sans iPhone** : elle est affinée sur les lignes verticales des photos (angles de murs,
  poteaux, meubles). Un mauvais plan pris pour le sol penchait les salles ETH3D kicker de
  2,7° et terrains de 10°.
- **Correctif du repère de salle** : sans plan ni lignes utilisables, une marche ou une régie très
  texturée pouvait être prise pour un mur (salle annoncée de plusieurs mètres trop petite). Si
  plus de 5 % des photos tombent hors de la boîte, les murs sont repris au plus loin.
- Photos dont la pose contredit l'iPhone de plus de 12 cm : écartées pour l'étape IA
  (`photos_douteuses.json`).
- Test : `tests/ia_test.py`. `SYNTH_HASARD=<graine>` : salle d'essai aux dimensions tirées au sort.
- Limites : prismes droits seulement (ni courbes ni rampes, ni gaines rondes) ; la salle est
  toujours fermée, donc un long couloir reçoit un mur au bout du modèle ; mesuré sur une salle de
  synthèse et des pièces ETH3D, jamais encore sur un vrai lieu de spectacle.
- Banc ETH3D, F 5 cm scan seul puis complété (IA jouée par Claude, à l'aveugle) : office 46,3 → 81,5,
  kicker 55,8 → 71,5, terrains 59,5 → 58,3. L'IA complète beaucoup, mais ses surfaces lointaines
  sont moins justes que le scan : pour une cote, garder le modèle détaillé d'origine.

## bureau 0.17.0 · vcap 0.18.0 — 2026-12-17

Comparer notre moteur aux meilleures solutions existantes (demande d'Arthur : « il n'existe pas
déjà des solutions extra performantes ? »). Au banc ETH3D, à 5 cm, nous sommes à 46,6 / 56,4 /
61,3 (office / kicker / terrains) ; les chiffres publiés vont de 80 (COLMAP) à 92-93 (ACMMP,
MP-MVS). Nos poses (0,5-0,9 cm) et notre précision (75-93 %) sont bonnes : c'est la complétude
qui manque (34-46 %). Arthur a choisi de brancher RealityScan à côté de notre moteur et de
trancher au banc.
- **Moteur `realityscan`** (`dense.py`, `[modele_detaille] moteur = "realityscan"`) :
  RealityScan (Epic Games, Windows + carte graphique, gratuit sous 1 M$ de chiffre d'affaires)
  maille les photos redressées avec NOS poses (import COLMAP) : mires, échelle et repère restent
  les nôtres. Contrôle : au moins 25 % des points de notre alignement doivent toucher le
  maillage, sinon RealityScan est déclaré en échec et OpenMVS, COLMAP ou le moteur intégré
  prennent le relais (noté dans le manifeste). Jamais choisi par « auto » tant que le banc ne
  l'a pas départagé. Réglages : `realityscan_exe`, `realityscan_qualite`,
  `realityscan_triangles`, `realityscan_repere_min_pct`.
- **Moteur `acmmp`** (`dense.py`, `moteur = "acmmp"`) : ACMMP (Xu et al., TPAMI 2022, MIT),
  la famille de méthodes en tête d'ETH3D sur les murs unis grâce à ses a priori de plans (ACMP :
  office 75,8 à 2 cm, nous ~27). CUDA 13 : Windows + carte NVIDIA RTX 20xx ou plus récente. Il reçoit nos photos redressées et
  nos poses (voisines choisies comme MVSNet) ; son nuage passe par Poisson et le rognage. Compilé
  par la CI Windows (`packaging/acmmp`, commit fixé) et embarqué dans `acmmp/bin`. En échec :
  COLMAP CUDA ou moteur intégré.
- **Moteur `combine`** (`moteur = "combine"`, demande d'Arthur : « utiliser les points forts de
  chaque algo pour combler les points faibles des autres ») : lance chaque moteur de `combiner`
  présent sur la machine. Les moteurs précis (OpenMVS, ACMMP, COLMAP, RealityScan) sont gardés
  en entier ; la stéréo intégrée, plus complète mais moins précise, ne comble que là où elle ne
  contredit pas un moteur précis (un point vu DEVANT une surface sûre sur au moins 2 photos est
  dans le vide et part). Banc ETH3D F5 (office / kicker / terrains) : 51,6 / 52,6 / 62,2,
  contre 48,3 / 58,0 / 61,3 pour OpenMVS seul : la stéréo intégrée comble mal les murs unis, c'est
  le rôle d'ACMMP (à mesurer sur le PC). Variante « trous seulement » (`combiner_rayon_m`) moins
  bonne, désactivée. Puis Poisson et rognage loin des points.
- Banc du 17-18/12 (OpenMVS) : pleine résolution moins bonne (kicker F5 56,4 → 42,9) ; région
  d'intérêt d'OpenMVS désactivée : +1 à +2 points ; nuage OpenMVS d'office : précision 94,7 %,
  complétude 33 % alors que 99,8 % de la vérité est vue par 2 photos. La note du banc donne
  désormais les étapes OpenMVS brutes et cette part de vérité visible.
- **Banc des moteurs sur le PC à la 3090** (`banc/banc_pc.ps1`, `banc/comparer_moteurs.py`) :
  installe Python, OpenMVS et COLMAP CUDA dans `%USERPROFILE%\vcap-banc`, puis passe intégré,
  OpenMVS, OpenMVS pleine résolution, COLMAP CUDA et RealityScan sur les mêmes salles ETH3D ;
  tableau dans `moteurs\comparaison.md`, avec le moteur réellement utilisé (secours visible).
- Options OpenMVS réglables pour les essais au banc (`openmvs_densifier_options`,
  `openmvs_maillage_options`), vides par défaut.
- Banc : lisible sous Windows (encodage UTF-8, copie si les liens symboliques sont refusés,
  py7zr sans 7-Zip) ; la note donne le moteur et le maillage réellement utilisés.

## bureau 0.16.0 · vcap 0.17.0 — 2026-12-15

Monter encore le score des vraies pièces (demande d'Arthur, pistes 1, 2 et 4). Méthode actuelle :
la stéréo intégrée voit mal les murs unis et Poisson invente des surfaces entre les points
(ETH3D : précision du nuage 75-80 %, du maillage 55-60 %). Nouvelle méthode : maillage OpenMVS
tiré des points et des lignes de vue, Poisson gardé pour boucher ses trous et en secours, plans
ARKit de l'iPhone pour compléter les murs unis.
- **Maillage OpenMVS, Poisson en secours** (`dense.py`, `openmvs_combler`) : le nuage dense
  d'OpenMVS est gardé (normales estimées ; lecteur PLY qui saute les listes de vues). Trois
  variantes mesurées au banc ETH3D complet (F5 cm office / kicker / terrains) : OpenMVS seul
  46,3 / 57,5 / 60,4 (réglage par défaut `"non"`), OpenMVS + Poisson qui bouche ses trous
  46,0 / 54,3 / 61,1 (`"poisson"` : seuls les morceaux de Poisson qui bordent le maillage mesuré
  et font au plus `combler_trous_max_m2` sont ajoutés), Poisson seul sur ce nuage
  (`"poisson_seul"`) ; moteur intégré 47,7 / 40,8 / 61,6. Si OpenMVS échoue, le modèle est refait
  par COLMAP CUDA ou le moteur intégré avec Poisson. Plus de rognage à 3 cm des points sur ce
  maillage ; contrôle de la boîte et contrôle de fidélité reprennent le nuage OpenMVS.
- **Murs unis complétés par les plans ARKit** (`ar.plans_ar`, `dense.combler_plans_ar`,
  `plans_ar*`) : app iPhone ≥ 0.16.0 (capture.json `plans_ar`). Dans le contour de chaque plan
  ARKit d'au moins 1 m², les carreaux de 5 cm où le maillage n'a rien sont ajoutés à plat, sur
  le plan recalé sur la surface mesurée voisine. Marqués devinés par le contrôle de fidélité.
- **OpenMVS embarqué dans l'application bureau** (Mac et Windows) : OpenMVS 2.4.0 de conda-forge,
  version CPU, seulement les 4 outils et leurs bibliothèques (`packaging/openmvs_bundle.py`).
  Le moteur le trouve à côté de l'exécutable ; en « auto », il passe avant COLMAP CUDA et le
  moteur intégré pour le modèle complet. Le contrôle rapide garde le moteur intégré.
  Durée du modèle complet sur 4 cœurs : 2,5 à 3,7 fois celle du moteur intégré. Licence AGPL-3.0 (programme à part, licence et lien vers la source fournis).
- **Banc** : étape OpenMVS (conda-forge, version CPU) quand l'essai de réglages le demande ;
  scène `salle_unie_ar` (murs unis, poses et plans ARKit simulés).

## bureau 0.15.0 · vcap 0.16.0 — 2026-12-14

Un même scan avec l'iPhone et la vidéo du drone, et le retour du drone en direct (demande
d'Arthur). Méthode actuelle : une vidéo de drone ne se traitait qu'en vrac, seule, avec une cote
connue pour l'échelle, et la GoPro en grand angle était mal corrigée (modèle RADIAL). Nouvelle
méthode : la vidéo se joint au scan de l'iPhone et en prend l'échelle ; le fisheye est étalonné
puis redressé avant l'alignement.
- **Apports d'autres caméras** (`dossier.py`, `[ajouts]`, option `--ajout`, bouton « Vidéos drone /
  autres caméras » de l'appli bureau) : vidéos et photos des sous-dossiers `drone/`, `ajouts/`,
  `gopro/`, `videos/` de la capture de l'app ou désignées à part, ajoutées au scan (`ajout: true`).
  Les intrinsèques ARKit ne s'appliquent plus qu'aux photos de l'iPhone ; extraction par lots avec
  des paramètres de départ propres à chaque lot (aussi avec colmap.exe CUDA).
- **Objectif fisheye** (`objectif.py`, `[video] objectif`, défaut `auto` : nom GoPro ou dossier
  gopro/fisheye/phantom) : auto-étalonnage OPENCV_FISHEYE (focale, centre, k1..k4) sur la vidéo,
  parti des mires ChArUco si elles couvrent ≥ 60 % du champ ; sinon mires ; sinon profil générique
  « à vérifier ». Images redressées (champ gardé ≤ 110°), focale connue pour l'alignement.
  Synthèse (`tests/objectif_test.py`) : auto-étalonnage 0,14 px d'écart au vrai redressement ;
  mires sur un film d'étalonnage 1,8 px ; mires vues au centre seulement : refusées.
- **Appariement « ar » avec vidéo** (`ar.py`) : avant, une image sans pose AR était appariée à
  toutes les autres (400 images de drone × tout le scan) ; maintenant ses `recouvrement_sequentiel`
  voisines, et une sur `video_raccord_pas` (6) avec tout le reste ; mode « ar » gardé quand ≥ 80 %
  des photos de l'iPhone ont une pose. Synthèse : capture de l'app (30 photos) + vidéo GoPro fisheye dans drone/ (87 images
  tirées et redressées), 117/117 alignées
  dans un seul modèle.
- **Retour du drone en direct** (`venuecapture/drone.py`, bouton « Drone… » de la fenêtre
  d'aperçu) : ffmpeg (imageio-ffmpeg, embarqué) écoute en RTMP `rtmp://<ordinateur>:1935/live/drone`
  (DJI Fly, Diffusion en direct), ou récepteur vidéo USB (Phantom 2 en analogique). Image en
  direct, images utiles (même règle que `video.py`, gardées dans `drone/` de l'aperçu), flou,
  trop sombre, trop rapide (> 30 % de l'image par seconde). Commandes locales seulement (refusées
  à travers le tunnel). Essai `tests/drone_test.py` conforme.
- Limites : non essayé sur une vraie vidéo de Phantom ni avec DJI Fly ; le drone n'est pas placé
  dans la vue 3D de l'aperçu (pas de pose en direct) ; ffmpeg d'imageio-ffmpeg est un programme à
  part (licence GPL/LGPL de FFmpeg).

## bureau 0.14.0 · vcap 0.15.0 — 2026-12-13

Monter le score sur les vraies pièces ETH3D (demande d'Arthur : c'est ce qui ressemble le plus à
un vrai lieu, où l'on se déplacera à l'iPhone). Profil rapide, F-score à 5 cm : office (murs
blancs) 12,6 → 47,9 ; kicker 23,3 → 35,6 ; terrains 5,5 → 60,3.
- **Stéréo intégrée : rectification sans réduction** (`rectification_alpha = -1`) : avec
  alpha = 1, deux vues qui tournent l'une par rapport à l'autre étaient réduites jusqu'à × 0,24
  avant SGBM, qui ne trouvait presque rien sur les murs peu texturés. Paires dont la
  rectification change trop la focale écartées (`rectification_focale_max`).
- Secours à échelle réduite (`sgbm_echelles_secours = [0.5, 0.25]`) là où la pleine résolution
  ne trouve rien ; une profondeur sur laquelle deux paires de la même photo s'accordent est déjà
  confirmée (`paires_concordantes_confirment`) ; SGBM réglable (`sgbm_unicite`, `sgbm_p2`).
- **Découpe à la boîte de la salle** seulement si le repère est sûr et si la boîte contient au
  moins `boite_points_min_pct` des points denses (la boîte tirée du nuage clairsemé coupait de
  vraies surfaces : ETH3D terrains, salle unie de synthèse 4,7 → 35).
- Verticale des photos en vrac : photos prises en portrait reconnues (haut = l'un des 4 bords).
- Maillage : faces à plus de `rognage_points_m` (3 cm) des points denses retirées (surfaces
  inventées par Poisson), sauf prolongement d'un plan mesuré quand le repère est sûr ; comblement
  à plat des trous des grands plans disponible mais désactivé (`combler_plans = false` : gain
  faible et instable d'un passage à l'autre) ; Poisson sans les points isolés lointains, profondeur selon
  l'étendue (`poisson_cellule_m`, `poisson_profondeur_max`).
- Alignement reproductible au choix (`[alignement] graine`, -1 = libre) : graine des RANSAC et
  de la reconstruction, appariement et reconstruction sur un seul fil (sur plusieurs fils, le
  résultat variait : salle difficile, précision 84 à 91 avec le même moteur ; l'appariement
  exact, essayé d'abord, prenait 3 h 47 par salle en CI). Le banc fixe la graine à 0 et Poisson
  sur un fil (choix d'Arthur : banc fiable, plus lent : environ 1 h pour le banc court).
- Banc : note de chaque étape (nuage fusionné, Poisson, rognages) dans `etapes`, essais de
  réglages en CI (`reglages` du lancement manuel → BANC_REGLAGES).

## bureau 0.13.0 · vcap 0.14.0 — 2026-12-13

Améliorer les scans sans iPhone (demande d'Arthur) : photos d'appareil en vrac, vidéo de drone,
échelle sans mire, photos difficiles, et un banc de mesure qui note chaque version. Photos
trouvées sur internet écartées (Arthur : jamais à la précision voulue) : l'échelle n'est jamais
devinée.
- **Mode vrac** (`dossier.py`) : un dossier de photos et/ou vidéos sans rangement (appareil
  photo, drone) est accepté ; sans photo maîtresse, paquet « lieu entier » (aussi en mode
  dossiers, qui l'exigeait).
- **Vidéos** (`video.py`, `[video]`) : images gardées tous les 6 % de déplacement (flux optique),
  la plus nette des candidates, images bougées écartées ; une caméra par vidéo (`groupe_camera`,
  extraction COLMAP par lots, aussi avec colmap.exe CUDA : `--ImageReader.image_list_path`).
- **Verticale sans IMU ni photo maîtresse** (`echelle_sans_mire.py`) : haut moyen des photos puis
  plan du sol (avant : arrêt « impossible de trouver la verticale »).
- **Échelle sans mire ni app** : cotes connues `[[echelle.cotes]]` (points triangulés sur 2 photos
  ou plus, ou posés au sol sur une seule ; ou une dimension du lieu), sinon plan coté (échelle
  cherchée sur ±35 %), sinon arrêt « Échelle introuvable » (comme avant). Manifeste :
  `scale.sure`, `scale.cotes`, `scale.repere` (passage COLMAP -> salle). `source = "cotes"` ignore
  mires et poses AR.
- **Photos difficiles** (`preparer_sfm`) : pour l'alignement seulement, photos sombres éclaircies
  (CLAHE) et zones brûlées (écran LED, projecteurs, reflets) masquées (`[alignement]`
  `eclaircir_sombres`, `masquer_saturees`).
- Application bureau : bouton « Cote connue sur une photo… » (deux points au sol pointés à la
  loupe, distance réelle, ajoutés au `vcap.toml` du dossier de capture).
- **Banc de mesure** (`banc/`, workflow « Banc de qualité ») : scènes de synthèse (app, difficile,
  murs unis, photos seules) et ETH3D (office, kicker, terrains) ; notes : photos alignées, échelle,
  poses, précision / complétude / F-score à 2, 5, 10 cm ; échec si baisse au-delà de
  `banc/tolerances.toml` par rapport à `banc/reference.json`. Synthèse : `SYNTH_UNI`, `SYNTH_RES`,
  `SYNTH_RAPIDE` (rendu 10 fois plus rapide, sans débruitage). Dégradations : `banc/degrader.py`.
- Corrigé grâce au banc : (1) sans poses AR, le contrôle rapide appariait en séquentiel dès
  60 photos et perdait 26 % des photos : exhaustif jusqu'à 300 photos (`seuil_exhaustif_vrac`) ;
  (2) sans photo maîtresse (vrac, lieu seul), le plan vertical le plus proche du centre faisait le
  mur, un gradin coupait la salle (6 x 3,2 m au lieu de 6 x 8) : la paroi la plus éloignée fait le
  mur, F-score à 5 cm de 24 à 79 sur les photos seules (comme avec l'app).
- Sans plan horizontal ou vertical dans le nuage clairsemé (murs unis, ETH3D kicker : « Sol ou murs
  introuvables »), le repère se replie sur le bas du nuage (sol) et ses axes vus de dessus au lieu
  de s'arrêter ; jusqu'à 20 plans cherchés (10 avant).
- Référence du banc court (profil rapide, CI 4 cœurs, `banc/reference_rapide.json`) : salle de
  l'app F-score 79 à 5 cm, échelle −0,12 % ; salle difficile 73 ; photos seules + cote 79, échelle
  0,0 % ; ETH3D kicker (vraie pièce, 31 photos, murs unis) 97 % des photos, échelle −0,5 % avec une
  cote, poses 1,3 cm, mais F-score 19 à 5 cm (complétude 11 %) : le point faible à travailler.
- Essais : `tests/video_test.py` conforme (34 images gardées sur 8 s, aucune floue, 8/8 vues).
  Salle difficile (profil rapide) : masques des zones brûlées + éclaircissement 120/145 photos
  alignées, modèle complet (F-score 74 à 5 cm) ; sans eux 101/145 et traitement arrêté (« sol ou
  murs introuvables »).
## bureau 0.12.0 · vcap 0.13.0 — 2026-12-12

Aperçu en direct fidèle à l'iPhone (demande d'Arthur : ne pas faire repasser à un endroit parce
que l'ordinateur n'a pas reçu les photos, sans pour autant flatter la prédiction).
- La couverture affichée est celle que l'iPhone calcule avec TOUTES les photos enregistrées en
  pleine qualité. Nouveau : chaque photo arrive en « fiche » (nom, pose, quelques centaines
  d'octets) même si sa vignette est perdue ; « Photos enregistrées » et le trajet les comptent
  toutes, « Vignettes reçues » à part (elles ne servent qu'à colorer).
- Une photo renvoyée après une réponse perdue ne compte plus deux fois ; une photo annulée sur
  l'iPhone disparaît de l'aperçu.
- Bilan de l'iPhone dans chaque paquet (photos, cubes par état) : la fenêtre affiche « ✓ Même
  couverture que l'iPhone » ou l'écart ; en cas d'écart l'ordinateur demande un renvoi complet
  (au plus toutes les 20 s) qui retire aussi les cubes que l'iPhone n'a plus.
- « Couleurs du lieu » ne flatte plus : un cube à compléter, non vu, masqué ou uni garde sa
  teinte d'état mêlée à sa couleur ; un cube sans couleur reçue prend la couleur de sa couverture
  au lieu d'un gris qui faisait croire à un trou. Les cubes retirés ne sont plus dessinés ni
  comptés dans les pourcentages.
- Test : traitement/tests/direct_test.py (fiches sans vignette, doublons, annulation, écart de
  bilan, renvoi complet).

## bureau 0.10.0 · vcap 0.13.0 — 2026-12-12

Aperçu en direct en UNE fenêtre (demande d'Arthur : les fenêtres QR code et 3D s'ouvraient en
même temps, sans ordre clair).
- La fenêtre Tk « Aperçu en direct du scan » (QR code) disparaît. Le bouton de la fenêtre
  principale démarre le serveur et le tunnel puis ouvre la vue 3D ; il devient « Arrêter
  l'aperçu ». Fermer la vue 3D arrête tout et écrit les PLY (message dans le journal).
- Vue 3D : carte « Connecter l'iPhone » au centre (QR code, clé, 4G, Wi-Fi, étapes, état de
  l'iPhone, envoi refusé ; étapes avec le scanner de l'app iPhone ≥ 0.14.0) ; repliée automatiquement en badge au premier envoi reçu, rouverte d'un
  clic ; « Nouvelle clé… » avec confirmation et « Dossier de l'aperçu » dedans.
- Serveur (`direct.py`) : `/api/appairage`, `/api/qr.png`, POST `/api/nouvelle-cle` et
  `/api/ouvrir-dossier`, réservés à cet ordinateur ET à l'en-tête `X-VC-Local: 1` (refusés à
  travers le tunnel et aux pages d'autres sites) ; `Serveur(tunnel=True)` gère le tunnel.
- `vue_apercu.py` : code de sortie 3 si la vue a dû s'ouvrir dans le navigateur (l'aperçu reste
  alors ouvert jusqu'à « Arrêter l'aperçu »).
- Essai : `tests/direct_test.py` conforme (nouvelles commandes refusées sans en-tête et par le
  tunnel, nouvelle clé révoque l'ancienne).

## bureau 0.9.0 · vcap 0.13.0 — 2026-12-12
- Arthur : l'aperçu en direct ne doit demander aucun compte tiers ; choix du tunnel Cloudflare
  sans compte. Application bureau 0.9.0 : au démarrage de l'aperçu, l'ordinateur lance
  **cloudflared** (« quick tunnel », Apache 2.0, version 2026.11.2 embarquée dans les exécutables :
  `Contents/MacOS/cloudflared/` sur Mac, `cloudflared\` sur Windows) vers son serveur local ;
  l'adresse `https://<mots>.trycloudflare.com` est lue dans la sortie de cloudflared et mise en
  tête du QR code (avant Tailscale et le réseau local). Elle change à chaque démarrage : l'iPhone
  rescanne le QR code (même clé). Cloudflare ne voit que les paquets chiffrés par notre clé.
- La vue 3D et les images restent réservées à l'ordinateur : une requête qui arrive par le tunnel
  (de 127.0.0.1 elle aussi, mais avec les en-têtes `Cf-Ray` / `Cf-Connecting-Ip` /
  `X-Forwarded-For`) est refusée (403).
- Ligne de commande : `python -m venuecapture.direct` ouvre le tunnel (`--sans-tunnel` sinon) ;
  cloudflared pris dans l'exécutable ou sur le PATH.
- Limites : service d'essai de Cloudflare, sans garantie de disponibilité ; une requête au plus
  100 Mo (nos envois font ~15 ko). Essai (`tests/direct_test.py`) : adresse lue avec un faux
  cloudflared, vue refusée à travers le tunnel ; vrai tunnel non essayé ici (réseau fermé).
- Arthur : l'aperçu doit s'ouvrir dans une fenêtre de l'application, pas dans le navigateur.
  **Fenêtre d'aperçu 3D** native (`venuecapture/vue_apercu.py`, pywebview : WebKit sur Mac,
  WebView2 d'Edge sur Windows), même page et même design ; processus à part (l'exécutable relancé
  avec `--vue-apercu <adresse>`, car Tk garde le fil principal), fermée avec l'aperçu. Sans
  pywebview (hors exécutable), le navigateur reste le repli. La CI vérifie
  `--vue-apercu --verifier` dans chaque exécutable. Dépendance ajoutée : `pywebview`.
- Embarque le moteur vcap 0.13.0, inchangé.

## bureau 0.8.0 · vcap 0.13.0 — 2026-12-12
- Demande d'Arthur : voir le scan se construire sur l'ordinateur pendant la capture, comme un
  scanner dentaire, l'iPhone en 4G et l'ordinateur sur un autre réseau (Wi-Fi ou partage) ;
  fonction facultative, l'iPhone garde tout le scan en pleine qualité pour la fin.
- Application bureau 0.8.0 : bouton **Aperçu en direct…** (`venuecapture/direct.py`,
  `direct_viewer.html`). Serveur HTTP sur le port 8765 ; reçoit les paquets chiffrés de l'app
  iPhone ≥ 0.12.0 ; colore les
  cubes du lieu avec les images (vue la plus proche et la plus frontale, cubes cachés écartés par
  un tampon de profondeur 96 × 72) ; points suivis et LiDAR colorés par leur image. Vue 3D dans
  le navigateur (WebGL, sans dépendance) : couleurs du lieu ou couverture (mêmes couleurs que
  l'app), trajet, photos, dernière image, hauteur de coupe, suivi de l'iPhone, export PLY.
  Chaque session est gardée dans `~/VenueCapture/apercu_direct/<date>/` (journal des paquets,
  vignettes des photos, PLY des cubes et des points à l'arrêt).
- **Sécurité et appairage** (demande d'Arthur : sécuriser la liaison et associer « mon » iPhone à
  « mon » ordinateur sans gêner une autre copie de l'app ailleurs) : chaque ordinateur a sa clé
  secrète de 256 bits (`~/.venuecapture/apercu_cle.json`, droits 600), montrée en **QR code**
  dans la fenêtre avec ses adresses ; l'iPhone la reçoit en scannant ce QR code. Chaque envoi est
  chiffré et signé (AES-256-GCM, paquet `VCD2` + identifiant de clé + nonce) ; refusés : paquet en
  clair, autre clé, paquet modifié, rejoué (compteur par session) ou d'heure à plus de 10 min ; la
  réponse est chiffrée de même (`VCR2`). La vue 3D et les images ne sont servies qu'à
  l'ordinateur lui-même. Empreinte de clé (ex. `2660-4A3C`) affichée des deux côtés ; « Nouvelle
  clé… » révoque les iPhones appairés ; envois refusés comptés dans la fenêtre. Dépendances
  ajoutées : `cryptography`, `qrcode` (requirements-build.txt).
- Réseau : Tailscale (gratuit, chiffré aussi de son côté) sur l'iPhone et l'ordinateur ; le QR
  code contient l'adresse Tailscale (100.x) et celle du réseau local. Hors exécutable :
  `python -m venuecapture.direct` (QR code écrit dans le dossier de la session).
- Essai (`tests/direct_test.py`, faux iPhone dans une salle de synthèse 24 × 9 × 32 m, 60 pas) :
  6 refus attendus (en clair, autre clé, même identifiant et autre secret, modifié, heure
  ancienne, rejoué) et réponse illisible sans la clé ; 60/60 paquets reçus, 21 477 cubes, 96 % colorés, 87 % à la bonne couleur (les
  autres sur les arêtes du damier et les angles), points 100 % ; 13 ko par image 640 × 480,
  soit environ 0,1 Mbit/s en montée à une image par seconde ; serveur relancé → l'iPhone renvoie
  tout. Non essayé avec un vrai iPhone ni en 4G.
- Embarque le moteur vcap 0.13.0 (pièces et passages, PR #14), inchangé par cette version.
## bureau 0.7.3 · vcap 0.13.0 — 2026-12-11
- Moteur vcap 0.13.0 : **pièces et passages** (`vcap/pieces.py`), avec l'app ≥ 0.11.0. Les zones
  ont un type (partie de la salle, autre pièce, cage d'escalier) et l'app note les passages
  (porte, escalier : position et sens de marche). Après l'alignement : pour chaque passage, photos
  de près dans chaque sens (aller / retour) et combien sont alignées ; il est **relié** avec au
  moins 3 photos alignées dans chaque sens (réglages `pieces` de l'app, lus dans capture.json).
  Une pièce est reliée quand ses photos sont alignées avec la salle ; si aucun chemin de passages
  reliés n'y mène, le raccord est signalé comme fragile. Cage d'escalier : paliers photographiés.
  Rapport : une ligne par porte, escalier et cage ; avertissements pour un passage à reprendre ou
  une pièce manquante ; manifeste `quality.pieces`, `zones` avec leur type.
- Essai `tests/pieces_test.py` (salle, couloir, loges, cage à 3 paliers, bar sans passage) :
  conforme.

## bureau 0.7.2 · vcap 0.12.0 — 2026-12-10
- Moteur vcap 0.12.0 : **sièges dupliqués depuis un siège modèle** (`vcap/siege.py`, réglages
  `sieges_*` de `[modele_propre]`). Avec l'app ≥ 0.10.0 (passe « Siège modèle ») :
  - la zone du siège modèle est densifiée à part, au voxel de 2 mm (le lieu reste à 1 cm) ;
  - sur chaque gradin du modèle propre : **entraxe** trouvé par la périodicité des sièges le long
    des rangs (affiné sur les points : 0,1 mm), ou imposé par la cote « Entraxe » ; position des
    sièges **rang par rang** (sièges en quinconce), hors allées ; une place dont la marche est vue
    sans rien au-dessus reste vide (place PMR), une place jamais photographiée garde son siège ;
  - le siège modèle est découpé entre deux demi-entraxes au-dessus de son rang et maillé
    finement, puis posé sur chaque place : glb = un seul maillage, une instance par place ;
    `sieges.json` = position et rotation de chaque place (Blender, Depence) ;
    `siege_modele_1.obj` = le siège seul ; OBJ du modèle propre = version allégée par bloc ;
  - les sièges scannés remplacés ne restent plus en « volumes (scan) » ; bloc sans sièges
    reconnu ; rapport : section Sièges ; manifeste : `sieges_modeles`.
- Essai (`tests/siege_test.py`, arène de synthèse à vrais sièges : joues partagées, quinconce,
  allée, 3 places vides, trous) : entraxe 0,500 m exact, 634 sièges placés sur 652 à 7-14 mm
  près (90 %), 0 sur le gradin sans sièges ; siège modèle à 4,5 mm (médiane) du vrai, 95 % de sa
  surface retrouvée à 1 cm. Manqués : bouts de rang que le gradin modélisé ne couvre pas, et
  quelques places prises pour vides au bord d'un trou du scan (signalées dans le rapport).
- Sièges espacés différemment selon le rang (demande d'Arthur, 2026-12-11 : x sièges sur le rang A,
  y sur le rang B) : **écart propre à chaque rang**, cherché à ± 25 % de celui du bloc
  (`sieges_ecart_par_rang`, `sieges_ecart_rang_max_pct`) ; le siège modèle prend l'écart de son
  propre rang. Essai `--variable` (écarts de 0,46 à 0,55 m) : les 10 écarts retrouvés au mm,
  644 sièges sur 662, 0 en trop, 90 % à 0,9 cm.
- **Sièges lus dans le plan DXF du lieu** : les blocs insérés répétés (≥ 20 fois, 0,3-1 m vus de
  dessus, ou nommés siège/fauteuil/seat/chair, ou sur un calque ainsi nommé) donnent la position
  de chaque siège ; calés avec le plan, ils **font foi** sur chaque gradin où il y en a ≥ 10 ; le
  scan les contrôle rang par rang (désaccord signalé au-delà d'une place sur la partie du rang
  modélisée) ; sièges du plan hors gradins signalés. Essai `--plan` : 662 sièges sur 662,
  90 % à 0,3-0,7 cm, 2 rangs signalés (places prises pour vides par le scan).
- Application bureau 0.7.2 : embarque vcap 0.12.0, rien d'autre.

## bureau 0.7.1 · vcap 0.11.0 — 2026-12-10
- Moteur vcap 0.11.0 : le contrôle de fidélité compare les **points de vigilance** de l'app
  (app ≥ 0.9.0, 7e colonne `risques` de couverture_lieu.json) au modèle obtenu : surface mesurée
  des cubes verts à risque (relief, élément fin, motif répété, reflet) contre celle des cubes
  verts sans risque (`fidelite.accord_app.vigilance`, tableau du rapport). C'est la mesure qui
  permettra de régler les exigences de l'app sur de vrais lieux. Le rapport reprend aussi les
  mires repérées par l'iPhone, la dérive du suivi et la liste des points de vigilance de la
  capture (`quality.app_vigilance`).
- Application bureau 0.7.1 : embarque vcap 0.11.0, rien d'autre.

## bureau 0.7.0 · vcap 0.10.0 — 2026-12-09
- Note : vcap 0.10.0 est arrivé sur main sans nouvelle version de l'application bureau ; la
  release `desktop-v0.7.0` embarque donc le moteur 0.10.0 (lieux complexes) en plus du plan coté.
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

## bureau 0.7.0 · vcap 0.9.0 — 2026-12-09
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

## bureau 0.6.4 · vcap 0.8.4 — 2026-12-09
- Moteur vcap 0.8.4 / application bureau 0.6.4 (demande d'Arthur) : **avancement** en 12 étapes
  (`vcap/avancement.py`) : « Étape x/12 », % de l'étape, % global pondéré par la durée habituelle
  de chaque étape (`[avancement] poids`), temps écoulé et restant estimé. Journal : une ligne
  « ── Étape x/12 » par étape ; application : deux barres (étape, global), lignes
  `@@VCAP {json}` (VCAP_AVANCEMENT=json) et, pour les calculs COLMAP d'un seul tenant, lecture
  de « Processed file [i/n] » / « Processing block [i/n] ». Boutons sur deux rangées.
- glb du modèle propre écrit sans scipy (matériau uni par objet) : il manquait dans les
  exécutables (« No module named 'scipy' »).


## bureau 0.6.3 · vcap 0.8.3 — 2026-12-09
- Moteur vcap 0.8.3 / application bureau 0.6.3 : cause trouvée. PoissonRecon (dans COLMAP /
  pycolmap 4.2.1) a une course de données dans l'extraction parallèle de la surface, que les
  processeurs x86 masquent et que les ARM (Apple Silicon) révèlent : « Failed to close loop »
  (colmap/colmap#4335, mkazhdan/PoissonRecon#332). Réglage `poisson_fils = "auto"` : un seul
  fil sur ARM, tous ailleurs ; essais suivants à 1 fil, maillage de secours en dernier recours.
  Diagnostic sur Mac ARM : workflow « Diagnostic Poisson (Mac ARM) », `tests/poisson_arm64.py`.

## bureau 0.6.2 · vcap 0.8.2 — 2026-12-09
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


## bureau 0.6.1 · vcap 0.8.1 — 2026-12-09
- Moteur vcap 0.8.1 / application bureau 0.6.1 : sur le Mac d'Arthur, le contrôle rapide de la
  capture de test s'arrêtait net dans le maillage de Poisson (PoissonRecon de pycolmap,
  « Failed to close loop », SIGABRT). Poisson tourne désormais dans un processus à part
  (`--poisson-enfant`, usage interne) ; s'il s'arrête, nouvel essai avec les points nettoyés
  (un par cube de 4 mm, normales unitaires), puis profondeur -1 et -2 (réglages
  `poisson_essais`, `poisson_pas_nettoyage_m`). Essai de mise au point : `VCAP_TEST_POISSON_ECHEC=n`
  fait échouer les n premiers essais.

## bureau 0.6.0 · vcap 0.8.0 — 2026-12-09
- Décision d'Arthur : abandon du nom « ledcap ». Moteur de traitement 0.8.0 (sur la 0.7.0, même
  calcul) : module `vcap` (`python -m vcap`, alias `python -m venuecapture`), journal `[vcap]`,
  paquets **`.vcap`** (manifeste `format = "vcap"`, FORMAT_VERSION 1 inchangé), réglages du lieu
  `vcap.toml`, capture.json `format = "vcap-capture"`, variable `VCAP_GARDER_CONTROLE`, cache
  `~/.cache/vcap`. Toujours lus : anciens paquets `.ledcap`, `ledcap.toml`, `LEDCAP_GARDER_CONTROLE`,
  cache `~/.cache/ledcap`, capture.json « ledcap-capture ».
- Application bureau 0.6.0 (moteur 0.8.0).

## Versions antérieures
Voir [archive-2026-12-09.md](archive-2026-12-09.md) (ancien VERSIONS.md commun, inchangé).
