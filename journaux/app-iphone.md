# Journal de l'app iPhone Venue Capture

Version actuelle : `MARKETING_VERSION` de `project.yml`, identique à `AppVersion.app` dans
`Sources/App/Version.swift` (`python3 .github/scripts/versions.py liste`).
Release : tag `ios-v<version>` (IPA non signée, à installer avec Sideloadly).

Compatible avec : écrit le format de capture 2 (champs LiDAR ajoutés), lu par le moteur ≥ 0.3.0 ;
confiance et pose LiDAR utilisées par ≥ 0.5.0 ; couverture_lieu.json lue et reprise.json écrit
par ≥ 0.6.0 ; cotes au télémètre lues par ≥ 0.7.0.

Règle : toute modification de `Sources/`, `Resources/` ou `project.yml` monte la version (les deux
fichiers) et ajoute ici, en haut, un titre `## <version> — <date>`. La CI refuse sinon.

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
