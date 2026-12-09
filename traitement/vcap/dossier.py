"""Lecture d'un dossier de capture.

Deux formes sont acceptées :

1. Mode application : images/ + capture.json, écrits par l'app iPhone
   (rôle de chaque photo, surface visée, gravité mesurée).

2. Mode dossiers (sans app, appareil photo standard) : les photos sont rangées
   par passe, comme dans la fiche de prise de vue P1 :

       ma_salle/
         vcap.toml              réglages propres au lieu (optionnel)
         1_echelle/               mires de près
         2_photo_maitresse/       point de vue du public (la 1re = photo maîtresse)
         3_bandes/sol/            bandes à prolonger, de face
         3_bandes/plafond/
         3_bandes/mur_gauche/
         3_bandes/mur_droit/
         3_bandes/mur_fond/
         4_liaison/               marche de liaison
         5_mur_entree/            demi-tour (optionnel)

   Les noms de dossiers sont reconnus par leur numéro ou leur mot-clé
   (« echelle », « maitresse », « bandes », « liaison », « entree »).
   Gauche et droite s'entendent face au mur LED.

Dans les deux cas, les photos sont préparées dans le dossier de travail :
orientation EXIF appliquée, HEIC converti en JPEG, noms à plat.
"""
import json
import os
import unicodedata

IMG_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff"}
SURFACES = ("sol", "plafond", "mur_gauche", "mur_droit", "mur_fond")

ROLES = (  # (mots-clés du dossier, rôle, surface)
    (("1", "echelle", "mire"), "scale", None),
    (("2", "maitresse", "hero", "point_de_vue"), "hero", None),
    (("3", "bande"), "band", None),
    (("4", "liaison", "link"), "link", None),
    (("5", "entree"), "link", "mur_entree"),
)


def _norm(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return s.replace(" ", "_").replace("-", "_")


def _role_of(dirname):
    n = _norm(dirname)
    for keys, role, surface in ROLES:
        if any(n == k or n.startswith(k + "_") or (len(k) > 1 and k in n) for k in keys):
            return role, surface
    return None, None


def _surface_of(dirname):
    n = _norm(dirname)
    for s in SURFACES:
        if n == s or n.replace("_", "") == s.replace("_", ""):
            return s
    if n in ("fond", "mur_led"):
        return "mur_fond"
    if n in ("gauche",):
        return "mur_gauche"
    if n in ("droit", "droite", "mur_droite"):
        return "mur_droit"
    return None


def _images_in(d):
    return sorted(f for f in os.listdir(d)
                  if os.path.splitext(f)[1].lower() in IMG_EXT and not f.startswith("."))


def scan_folders(cap_dir):
    """Liste (chemin, rôle, surface) des photos du mode dossiers."""
    items, unknown = [], []
    for d in sorted(os.listdir(cap_dir)):
        p = os.path.join(cap_dir, d)
        if not os.path.isdir(p) or d.startswith((".", "_")):
            continue
        role, surface = _role_of(d)
        if role is None:
            unknown.append(d)
            continue
        if role == "band":
            for sd in sorted(os.listdir(p)):
                sp = os.path.join(p, sd)
                if not os.path.isdir(sp):
                    continue
                s = _surface_of(sd)
                if s is None:
                    unknown.append(os.path.join(d, sd))
                    continue
                items += [(os.path.join(sp, f), "band", s) for f in _images_in(sp)]
        else:
            items += [(os.path.join(p, f), role, surface) for f in _images_in(p)]
    return items, unknown


def _prepare_image(src, dst):
    """Copie une photo en JPEG, orientation appliquée, EXIF (focale) conservé."""
    from PIL import Image, ImageOps

    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    with Image.open(src) as im:
        exif = im.getexif()
        im = ImageOps.exif_transpose(im)
        exif[0x0112] = 1
        im.convert("RGB").save(dst, "JPEG", quality=95, exif=exif.tobytes(), subsampling=0)


def _people_mask(src, image_path, dst, margin_pct):
    """Masque COLMAP (0 = ignoré) à la taille de la photo, personnes élargies d'une marge."""
    import cv2
    import numpy as np

    if os.path.exists(dst):
        return
    m = cv2.imread(src, cv2.IMREAD_GRAYSCALE)
    from PIL import Image
    with Image.open(image_path) as im:
        w, h = im.size
    people = cv2.resize((m > 127).astype(np.uint8) * 255, (w, h), interpolation=cv2.INTER_LINEAR) > 64
    r = max(1, int(w * margin_pct / 100))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    people = cv2.dilate(people.astype(np.uint8), k) > 0
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cv2.imwrite(dst, np.where(people, 0, 255).astype(np.uint8))


def load_capture(cap_dir, work, cfg, log=print):
    """Renvoie (dossier d'images préparées, description de capture)."""
    img_out = os.path.join(work, "images")
    os.makedirs(img_out, exist_ok=True)
    app_json = os.path.join(cap_dir, "capture.json")
    if os.path.isfile(app_json):
        with open(app_json, encoding="utf-8") as f:
            cap = json.load(f)
        src_dir = os.path.join(cap_dir, "images")
        pc = cfg.get("personnes", {})
        n_masks = 0
        from . import avancement as av
        for i, e in enumerate(cap["images"]):
            av.progres(i, len(cap["images"]))
            dst = os.path.join(img_out, os.path.splitext(e["file"])[0] + ".jpg")
            if not os.path.exists(dst):
                _prepare_image(os.path.join(src_dir, e["file"]), dst)
            e["file"] = os.path.basename(dst)
            if pc.get("ignorer", True) and e.get("people_mask"):
                _people_mask(os.path.join(src_dir, e["people_mask"]), dst,
                             os.path.join(work, "masques", e["file"] + ".png"), pc.get("marge_pct", 2.0))
                n_masks += 1
        if n_masks:
            log(f"personnes masquées sur {n_masks} photo(s)")
        cap["mode"] = "application"
        return img_out, cap

    items, unknown = scan_folders(cap_dir)
    if unknown:
        log("dossiers ignorés (nom non reconnu) :", ", ".join(unknown))
    if not items:
        raise SystemExit("Aucune photo trouvée : ni capture.json, ni dossiers 1_echelle, "
                         "2_photo_maitresse, 3_bandes/..., 4_liaison")
    images = []
    from . import avancement as av
    for i, (src, role, surface) in enumerate(items):
        av.progres(i, len(items))
        tag = role if surface is None else f"{role}_{surface}"
        name = f"{i:04d}_{tag}_{os.path.splitext(os.path.basename(src))[0]}.jpg"
        dst = os.path.join(img_out, name)
        if not os.path.exists(dst):
            _prepare_image(src, dst)
        e = dict(file=name, role="link" if role == "scale" else role, source=os.path.relpath(src, cap_dir))
        if role == "scale":
            e["pass"] = "echelle"
        if surface:
            e["surface"] = surface
        images.append(e)
    counts = {}
    for e in images:
        k = e.get("surface") or e.get("pass") or e["role"]
        counts[k] = counts.get(k, 0) + 1
    log("photos par passe :", ", ".join(f"{k} {v}" for k, v in counts.items()))
    if not any(e["role"] == "hero" for e in images):
        raise SystemExit("Il manque la photo maîtresse (dossier 2_photo_maitresse)")
    sc = cfg["echelle"]
    cap = dict(format="vcap-capture", version=1, mode="dossiers", led_wall=cfg["lieu"]["mur_led"],
               scale=dict(charuco=dict(squares=sc["carres"], square_m=sc["carre_m"],
                                       marker_m=sc["marqueur_m"], dictionary=sc["dictionnaire"],
                                       boards=sc["mires"])),
               images=images)
    with open(os.path.join(work, "capture_generee.json"), "w", encoding="utf-8") as f:
        json.dump(cap, f, indent=1, ensure_ascii=False)
    return img_out, cap
