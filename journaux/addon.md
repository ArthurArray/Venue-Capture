# Journal de l'add-on Blender (`ledwall_extension`)

Version actuelle : lue dans `addon/ledwall_extension/blender_manifest.toml`
(`python3 .github/scripts/versions.py liste`). Release : tag `addon-v<version>`.

Compatible avec : format .vcap 1 (et ancien .ledcap), paquets « mur_led » et « lieu » (points
d'accroche, plan coté et modèle détaillé lus) ; Blender ≥ 4.2.

Règle : toute modification de `addon/ledwall_extension/` monte la version (manifeste) et ajoute
ici, en haut, un titre `## <version> — <date>`. La CI refuse sinon (voir CLAUDE.md).

## 0.11.0 — 2026-12-09
- Add-on 0.11.0 (sur la 0.10.0, demande d'Arthur, vidéo de référence) : **barres LED
  pixel-mappées** (`ledbars.py`) : profilé alu, diffuseur opale ou pixels visibles, cœur qui
  vire au blanc, lampes réparties qui suivent le motif ; dispositions lignes de fuite,
  portiques, traverses ; effets chenillard pixels, remplissage, scintillement (continus sur
  la rangée en option) ; halo (glare Bloom, seuil 1) ; cadence 50 im/s par défaut. PR 6.


## 0.10.0 — 2026-12-09
- Add-on 0.10.0 (sur la 0.9.1, demande d'Arthur) : panneau « 5. Éclairages animés (BPM) » :
  rangées de lyres, PAR ou barres LED dans la prolongation (faisceau visible, surfaces éclairées),
  effets en boucle sur un BPM de base (pulse, chenillard, strobe, fondu, balayage, couleur, fixe),
  boucle calée sur un nombre de temps ; export Resolume nommé `_<bpm>bpm_<temps>temps` (BPM Sync
  dans Resolume). Panneau rendu renuméroté « 6 ». PR 6 du dépôt Venue-Capture.


## 0.9.1 — 2026-12-09
- Add-on 0.9.1 : paquets `.vcap` (manifeste format = "vcap") acceptés, anciens `.ledcap` toujours lus ; sélecteur *.vcap;*.ledcap ; libellés « .vcap ».

## 0.9.0 — 2026-12-07
- Add-on 0.9.0 (2026-12-07, sur la 0.8.0) : extension « depuis le scan détaillé » (tranche du maillage répétée en miroir ou à la travée, fond repoussé, boîte en secours, éléments loin des parois exclus) ; écart à une vraie salle longue 0,25 % contre 1,49 % avec la boîte.

## Versions antérieures
Voir [archive-2026-12-09.md](archive-2026-12-09.md) (ancien VERSIONS.md commun, inchangé).
