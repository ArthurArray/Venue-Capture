"""Convertit une capture synthétique (mode application) en mode dossiers, sans gravité."""
import json, os, shutil, sys
src, dst = sys.argv[1:3]
cap = json.load(open(os.path.join(src, "capture.json")))
for i, e in enumerate(cap["images"]):
    if i >= 97:
        d = "1_echelle"
    elif e["role"] == "hero":
        d = "2_photo_maitresse"
    elif e["role"] == "band":
        d = os.path.join("3_bandes", e["surface"])
    elif e.get("surface") == "mur_entree":
        d = "5_mur_entree"
    else:
        d = "4_liaison"
    os.makedirs(os.path.join(dst, d), exist_ok=True)
    shutil.copy(os.path.join(src, "images", e["file"]), os.path.join(dst, d, e["file"]))
sc = cap["scale"]["charuco"]
open(os.path.join(dst, "ledcap.toml"), "w").write(f"""# Réglages propres à ce lieu (salle de synthèse)
[echelle]
carre_m = {sc['square_m']}
marqueur_m = {sc['marker_m']}

[alignement]
mode_camera = "SINGLE"
modele_camera = "SIMPLE_RADIAL"

[controle]
largeur_m = 6.0
hauteur_m = 3.0
""")
