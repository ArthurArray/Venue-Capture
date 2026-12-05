# Journal des versions

Chaque élément porte son propre numéro. Un changement qui casse la compatibilité
fait monter le chiffre du milieu (0.2 → 0.3) ; une correction, le dernier (0.2.0 → 0.2.1).
Les documents (fiche, mires) prennent une lettre de révision (rév. A, B, C…).

| Élément | Version actuelle | Compatible avec |
| --- | --- | --- |
| Add-on Blender `ledwall_extension` | 0.6.2 | format .ledcap 1 (points d'accroche et plan coté lus) |
| Venue Capture, traitement (`ledcap-build`) | 0.4.1 | lit les formats de capture 1 et 2, produit le format .ledcap 1 |
| Format de paquet `.ledcap` | 1 (champs ajoutés : zones, rigging, plan) | add-on ≥ 0.2.0 ; points d'accroche : add-on ≥ 0.3.0 |
| Fiche de prise de vue | P1 rév. A | ledcap-build ≥ 0.2.0 (mode dossiers) |
| Mires ChArUco | M1 rév. A | réglages par défaut : carré 50 mm (A3) |
| Venue Capture, application bureau (Mac Apple Silicon, Windows x64) | 0.2.1 | embarque ledcap-build 0.4.1 ; Windows : COLMAP CUDA 4.2.1 |
| Venue Capture, app iPhone (ex « Capture LED Wall ») | 0.2.2 (compilée, pas encore essayée sur iPhone) | écrit le format de capture 2, lu par ledcap-build ≥ 0.3.0 |

## Historique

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
