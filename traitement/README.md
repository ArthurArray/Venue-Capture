# Venue Capture — traitement (ledcap-build 0.4.0)

Transforme les photos d'un lieu en paquet `.ledcap` pour l'add-on Blender LED Wall (≥ 0.2.0),
et en maillage du lieu entier (OBJ, glTF ; FBX via Blender) pour le stage design.

Venue Capture = l'app iPhone (dépôt GitHub de l'app) + ce traitement. Le module Python
garde le nom `ledcap` et le paquet produit l'extension `.ledcap`, lue par l'add-on Blender ;
`python -m venuecapture` est un alias de `python -m ledcap`.

## Application bureau (Mac Apple Silicon, Windows)
Exécutables autonomes, sans Python : zips produits par le workflow « Build bureau » (onglet
Actions du dépôt, ou release `desktop-v*`). Notice : `packaging/LISEZMOI.txt`.
Fenêtre : `Venue Capture.app` / `VenueCapture.exe` ; ligne de commande : `venuecapture-cli`.
Compiler soi-même : `pip install -r requirements-build.txt` puis `pyinstaller packaging/venuecapture.spec`.
`--verifier` contrôle l'installation (bibliothèques + mini-alignement de test).

GPU sous Windows : pycolmap n'a pas CUDA sous Windows ; la version Windows embarque donc COLMAP
CUDA officiel (`colmap/bin/colmap.exe`, même version que pycolmap) pour l'extraction et
l'appariement sur la carte NVIDIA (`ledcap/colmap_exe.py`). Sans carte NVIDIA, ou si colmap.exe
échoue, tout repasse sur le processeur. Depuis les sources : `VENUECAPTURE_COLMAP=chemin\colmap.exe`
ou `[alignement] colmap_exe = "…"`.

## Installation (depuis les sources)
    python -m venv .venv && .venv/bin/pip install -r requirements.txt

## Utilisation
    python -m ledcap <dossier_du_lieu> -o lieu.ledcap [--config atelier.toml] [--work travail/]
    python -m ledcap <dossier_du_lieu> -o x --afficher-reglages     # réglages retenus
    python tools/mires_pdf.py sortie/ --format A3                   # mires à imprimer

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
(ou `[lieu] photo_maitresse` dans `ledcap.toml`). La photo choisie, prise de niveau et face
au futur mur, devient la photo maîtresse ; les textures des murs sont calculées avec toutes
les photos alignées. On peut aussi reprendre la capture dans l'app et faire la photo
maîtresse une fois le mur connu.

## Plan coté (facultatif)
Un plan vu de dessus (PDF, PNG ou JPG ; un DWG s'exporte d'abord en PDF) recale l'échelle sur
ses cotes et se retrouve posé au sol dans Blender. Dans le `ledcap.toml` du lieu :

    [plan]
    fichier = "plan.pdf"
    reference = [[412, 980], [2310, 980], 24.0]   # deux points du plan (pixels) et leur distance (m)
    fond_gauche = [420, 300]                       # coins de la salle en pixels, face au mur LED
    fond_droit = [2300, 300]
    entree_gauche = [420, 1900]
    entree_droit = [2300, 1900]

Les pixels se lisent sur `plan_rendu.png` (dossier de travail) pour un PDF. Deux coins suffisent.
Au-delà de 5 % d'écart, le plan est jugé faux et l'échelle n'est pas recalée (rapport).

## Personnes
Les masques de personnes de l'app (0.2) sont appliqués : zones ignorées par l'alignement et
par les textures (`[personnes]`). Le rapport prévient si la photo maîtresse en contient.

## Réglages
Tous les seuils sont dans `ledcap/defaults.toml`, commentés. Ne pas modifier ce fichier :
mettre les valeurs à changer dans `ledcap.toml` à la racine du dossier du lieu, ou dans un
fichier passé par `--config`. Les réglages utilisés sont recopiés dans le manifeste du paquet.

## Organisation du code
| Fichier | Rôle |
| --- | --- |
| `ledcap/__init__.py` | numéros de version (logiciel, format) |
| `ledcap/defaults.toml` | tous les réglages par défaut |
| `ledcap/config.py` | fusion des réglages |
| `ledcap/dossier.py` | lecture de la capture (mode app ou mode dossiers), préparation des photos |
| `ledcap/plan.py` | plan coté : échelle, pose au sol |
| `ledcap/ar.py` | poses AR de l'app : recalage, paires guidées, points d'accroche |
| `ledcap/colmap_exe.py` | calcul GPU par COLMAP CUDA (colmap.exe) quand pycolmap n'a pas CUDA |
| `ledcap/pipeline.py` | alignement, échelle, repère, géométrie, textures, export, rapport |
| `tools/mires_pdf.py` | mires ChArUco à imprimer |
| `tests/` | salle de synthèse, poses AR simulées (`ajout_ar.py`), tests de bout en bout |

Voir `VERSIONS.md` pour la numérotation et l'historique.
