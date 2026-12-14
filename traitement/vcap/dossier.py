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

3. Mode vrac (vcap ≥ 0.14.0) : des photos et/ou des vidéos sans rangement particulier
   (appareil photo, vidéo de drone ou de GoPro), dans le dossier ou ses sous-dossiers. Pas de
   photo maîtresse : paquet « lieu entier ». Sans mire ni app, l'échelle vient d'une cote
   connue ([echelle] cotes) ou d'un plan coté.

Les vidéos (.mp4, .mov…) sont acceptées dans les deux derniers modes : une image est gardée à
chaque fois que la vue a assez changé, la plus nette (vcap/video.py) ; les images d'une même
vidéo partagent une caméra.

Dans les deux cas, les photos sont préparées dans le dossier de travail :
orientation EXIF appliquée, HEIC converti en JPEG, noms à plat.
"""
import json
import os
import unicodedata

from . import objectif as objm
from .video import VIDEO_EXT, est_video, extraire as extraire_video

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
                  if os.path.splitext(f)[1].lower() in IMG_EXT | VIDEO_EXT and not f.startswith("."))


# dossiers jamais lus comme photos en mode vrac (plan coté, sorties, travail)
VRAC_EXCLUS = ("plan", "plans", "travail", "work", "sortie", "fidelite", "rapide")


def scan_vrac(cap_dir):
    """Toutes les photos et vidéos du dossier et de ses sous-dossiers (mode vrac)."""
    items = []
    for root, dirs, files in os.walk(cap_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith((".", "_")) and _norm(d) not in VRAC_EXCLUS)
        for f in sorted(files):
            if f.startswith(".") or os.path.splitext(f)[1].lower() not in IMG_EXT | VIDEO_EXT:
                continue
            if _norm(os.path.splitext(f)[0]).startswith("plan"):
                continue
            items.append((os.path.join(root, f), "link", None))
    return items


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


# sous-dossiers d'une capture de l'app lus comme apports d'autres caméras (drone, GoPro, appareil)
DOSSIERS_AJOUTS = ("ajouts", "ajout", "drone", "gopro", "videos", "video")


def sources_ajouts(cap_dir, cfg):
    """Dossiers ou fichiers d'autres caméras à joindre au même scan (vcap ≥ 0.16.0) :
    sous-dossiers ajouts/, drone/… de la capture, et [ajouts] sources (option --ajout)."""
    out = []
    if os.path.isdir(cap_dir):
        for d in sorted(os.listdir(cap_dir)):
            if os.path.isdir(os.path.join(cap_dir, d)) and _norm(d) in DOSSIERS_AJOUTS:
                out.append(os.path.join(cap_dir, d))
    for s in (cfg.get("ajouts") or {}).get("sources") or []:
        s = os.path.abspath(os.path.expanduser(s))
        if s not in out:
            out.append(s)
    return out


def items_ajouts(sources):
    items = []
    for s in sources:
        if os.path.isfile(s):
            if os.path.splitext(s)[1].lower() in IMG_EXT | VIDEO_EXT:
                items.append((s, "link", None))
        elif os.path.isdir(s):
            items += scan_vrac(s)
        else:
            raise SystemExit(f"Apport introuvable : {s}")
    return items


def _spec_mires(cfg, cap=None):
    from .pipeline import spec_mires
    return spec_mires(cfg["echelle"], ((cap or {}).get("scale") or {}).get("charuco"))


def preparer_items(items, cap_dir, img_out, work, cfg, log=print, debut=0, ajout=False, cap=None):
    """Photos et vidéos -> entrées de capture (photos préparées, images tirées des vidéos,
    objectif fisheye redressé). `debut` numérote les noms à la suite d'autres photos."""
    images = []
    from . import avancement as av
    vcfg = cfg.get("video") or {}
    spec = None
    for k, (src, role, surface) in enumerate(items):
        i = debut + k
        av.progres(k, len(items))
        tag = role if surface is None else f"{role}_{surface}"
        if ajout:
            tag = "ajout"
        stem = _norm(os.path.splitext(os.path.basename(src))[0]).replace(".", "_")
        try:
            rel = os.path.relpath(src, cap_dir)
        except ValueError:  # autre disque (Windows)
            rel = src
        if rel.startswith(".."):
            rel = src
        if est_video(src):
            # images tirées de la vidéo : une caméra commune (groupe), rôle de son dossier
            pref = f"{i:04d}_{tag}_{stem}"
            marque = os.path.join(img_out, f".{pref}.fait")
            if os.path.exists(marque):
                with open(marque, encoding="utf-8") as f:
                    fait = json.load(f)
            else:
                tirees = extraire_video(src, img_out, pref, vcfg, log)
                fait = dict(images=tirees, objectif=None)
                if objm.est_fisheye(src, vcfg.get("objectif", "auto")) and tirees:
                    if spec is None:
                        spec = _spec_mires(cfg, cap)
                    fait["objectif"] = objm.traiter_video([os.path.join(img_out, n) for n, _, _ in tirees],
                                                          spec, vcfg, work, pref, log)
                with open(marque, "w", encoding="utf-8") as f:
                    json.dump(fait, f)
            if isinstance(fait, list):  # marque d'avant 0.16.0
                fait = dict(images=fait, objectif=None)
            obj = fait.get("objectif")
            for nom, t, _ in fait["images"]:
                e = dict(file=nom, role="link" if role in ("scale", "hero") else role,
                         source=rel, video_t=t, groupe_camera=pref)
                if obj:
                    e["intrinsics"], e["size"], e["objectif"] = obj["intrinsics"], obj["size"], "fisheye redressé"
                if surface:
                    e["surface"] = surface
                if ajout:
                    e["ajout"] = True
                images.append(e)
            continue
        name = f"{i:04d}_{tag}_{os.path.splitext(os.path.basename(src))[0]}.jpg"
        dst = os.path.join(img_out, name)
        if not os.path.exists(dst):
            _prepare_image(src, dst)
        e = dict(file=name, role="link" if role == "scale" else role, source=rel)
        if role == "scale":
            e["pass"] = "echelle"
        if surface:
            e["surface"] = surface
        if ajout:
            e["ajout"] = True
        images.append(e)
    return images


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
        ajouts = items_ajouts(sources_ajouts(cap_dir, cfg))
        if ajouts:
            # autres caméras (vidéo de drone, GoPro, appareil photo) jointes au scan de l'iPhone :
            # alignées avec lui, elles prennent son échelle et ses mires
            log(f"apports d'autres caméras : {len(ajouts)} photo(s) ou vidéo(s)")
            plus = preparer_items(ajouts, cap_dir, img_out, work, cfg, log, debut=len(cap["images"]),
                                  ajout=True, cap=cap)
            n_vid = len({e["groupe_camera"] for e in plus if e.get("groupe_camera")})
            log(f"apports : {len(plus)} image(s) ajoutée(s) au scan de l'iPhone"
                + (f", dont {sum(1 for e in plus if e.get('groupe_camera'))} tirées de {n_vid} vidéo(s)" if n_vid else ""))
            cap["images"] += plus
        return img_out, cap

    items, unknown = scan_folders(cap_dir)
    mode = "dossiers"
    if not items:
        items, unknown = scan_vrac(cap_dir), []
        mode = "vrac"
        if items:
            log(f"mode vrac : {len(items)} photo(s) ou vidéo(s) sans rangement par passe")
    if mode == "dossiers":
        # sous-dossiers ajouts/, drone/… : apports d'autres caméras (lus en vrac)
        unknown = [u for u in unknown if _norm(u) not in DOSSIERS_AJOUTS]
    extra = items_ajouts(sources_ajouts(cap_dir, cfg) if mode == "dossiers"
                         else [s for s in sources_ajouts(cap_dir, cfg) if not s.startswith(os.path.abspath(cap_dir))])
    connus = {os.path.abspath(p) for p, _, _ in items}
    items += [x for x in extra if os.path.abspath(x[0]) not in connus]
    if unknown:
        log("dossiers ignorés (nom non reconnu) :", ", ".join(unknown))
    if not items:
        raise SystemExit("Aucune photo trouvée : ni capture.json, ni dossiers 1_echelle, "
                         "2_photo_maitresse, 3_bandes/..., 4_liaison, ni photos ou vidéos en vrac")
    images = preparer_items(items, cap_dir, img_out, work, cfg, log)
    counts = {}
    for e in images:
        k = e.get("surface") or e.get("pass") or ("vidéo" if e.get("groupe_camera") else e["role"])
        counts[k] = counts.get(k, 0) + 1
    log("photos par passe :", ", ".join(f"{k} {v}" for k, v in counts.items()))
    if mode == "dossiers" and not any(e["role"] == "hero" for e in images):
        log("pas de photo maîtresse (dossier 2_photo_maitresse) : paquet « lieu entier » seulement")
    sc = cfg["echelle"]
    cap = dict(format="vcap-capture", version=1, mode=mode, led_wall=cfg["lieu"]["mur_led"],
               scale=dict(charuco=dict(squares=sc["carres"], square_m=sc["carre_m"],
                                       marker_m=sc["marqueur_m"], dictionary=sc["dictionnaire"],
                                       boards=sc["mires"])),
               images=images)
    with open(os.path.join(work, "capture_generee.json"), "w", encoding="utf-8") as f:
        json.dump(cap, f, indent=1, ensure_ascii=False)
    return img_out, cap
