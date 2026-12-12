"""Calcul GPU (CUDA) par le programme COLMAP officiel (colmap.exe), quand pycolmap n'a pas CUDA.

pycolmap n'existe en version CUDA que pour Linux. Sous Windows, l'application bureau embarque
la version CUDA officielle de COLMAP (même version que pycolmap, donc même base de données) :
l'extraction des points et l'appariement, les étapes lourdes, passent par elle sur la carte
NVIDIA ; la reconstruction reste faite par pycolmap. Sans carte NVIDIA, ou si colmap.exe
échoue, le traitement repasse sur le processeur (pycolmap), sans rien perdre.

Réglages ([alignement]) : calcul = "auto" | "cuda" | "cpu" ; colmap_exe = chemin (vide = auto).
"""
import os
import shutil
import subprocess
import sys

CAMERA_MODE = {"SINGLE": "--ImageReader.single_camera", "PER_FOLDER": "--ImageReader.single_camera_per_folder",
               "PER_IMAGE": "--ImageReader.single_camera_per_image"}


def _nom():
    return "colmap.exe" if os.name == "nt" else "colmap"


def chemin(cfg):
    """Chemin du programme COLMAP CUDA, ou None."""
    p = (cfg["alignement"].get("colmap_exe") or "").strip() or os.environ.get("VENUECAPTURE_COLMAP", "")
    if p:
        return p if os.path.isfile(p) else None
    if getattr(sys, "frozen", False):
        # exécutable PyInstaller : dossier colmap/ à côté de VenueCapture.exe
        p = os.path.join(os.path.dirname(sys.executable), "colmap", "bin", _nom())
        return p if os.path.isfile(p) else None
    return None


def cartes_nvidia():
    """Noms des cartes NVIDIA vues par le pilote (nvidia-smi), liste vide sinon."""
    smi = shutil.which("nvidia-smi")
    if not smi and os.name == "nt":
        p = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        smi = p if os.path.isfile(p) else None
    if not smi:
        return []
    try:
        out = subprocess.run([smi, "-L"], capture_output=True, text=True, timeout=20,
                             creationflags=0x08000000 if os.name == "nt" else 0).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [ligne.split(":", 1)[1].split("(UUID")[0].strip() for ligne in out.splitlines()
            if ligne.startswith("GPU ") and ":" in ligne]


def choisir(cfg, log):
    """Renvoie le chemin de colmap.exe à utiliser pour le GPU, ou None (processeur / pycolmap)."""
    want = cfg["alignement"]["calcul"]
    if want == "cpu":
        return None
    exe = chemin(cfg)
    if not exe:
        if want == "cuda":
            log("calcul « cuda » demandé mais COLMAP CUDA introuvable : processeur")
        return None
    cartes = cartes_nvidia()
    if not cartes and want != "cuda":
        log("pas de carte NVIDIA détectée : calcul sur le processeur")
        return None
    log(f"calcul GPU : {', '.join(cartes) or 'carte NVIDIA'} (COLMAP CUDA)")
    return exe


def lancer(exe, commande, args, log):
    cmd = [exe, commande] + [str(a) for a in args]
    log("colmap " + commande)
    env = dict(os.environ)
    # les DLL de COLMAP (Qt, plugins) sont dans son propre dossier bin/
    env["PATH"] = os.path.dirname(exe) + os.pathsep + env.get("PATH", "")
    env["QT_QPA_PLATFORM"] = "offscreen"
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         env=env, creationflags=0x08000000 if os.name == "nt" else 0)
    for raw in iter(p.stdout.readline, b""):
        print(raw.decode("utf-8", errors="replace").rstrip(), flush=True)
    code = p.wait()
    if code != 0:
        raise RuntimeError(f"colmap {commande} : code {code}")


def extraire(exe, db, image_dir, camera_model, camera_mode, camera_params, mask_path, max_features, log,
             gpu_index=0, gpu=True, image_list=""):
    args = ["--database_path", db, "--image_path", image_dir,
            "--ImageReader.camera_model", camera_model,
            "--FeatureExtraction.use_gpu", int(gpu), "--FeatureExtraction.gpu_index", gpu_index,
            "--SiftExtraction.max_num_features", max_features]
    if camera_mode in CAMERA_MODE:
        args += [CAMERA_MODE[camera_mode], 1]
    if camera_params:
        args += ["--ImageReader.camera_params", camera_params]
    if mask_path:
        args += ["--ImageReader.mask_path", mask_path]
    if image_list:  # seulement ces photos (une caméra par vidéo, vcap ≥ 0.14.0)
        args += ["--ImageReader.image_list_path", image_list]
    lancer(exe, "feature_extractor", args, log)


def _match(gpu_index, gpu=True):
    return ["--FeatureMatching.use_gpu", int(gpu), "--FeatureMatching.gpu_index", gpu_index]


def apparier_exhaustif(exe, db, log, gpu_index=0, gpu=True):
    lancer(exe, "exhaustive_matcher", ["--database_path", db] + _match(gpu_index, gpu), log)


def apparier_sequentiel(exe, db, overlap, quadratic, log, gpu_index=0):
    lancer(exe, "sequential_matcher", ["--database_path", db, "--SequentialMatching.overlap", overlap,
                                       "--SequentialMatching.quadratic_overlap", int(bool(quadratic))]
           + _match(gpu_index), log)


def apparier_paires(exe, db, liste, log, gpu_index=0):
    lancer(exe, "matches_importer", ["--database_path", db, "--match_list_path", liste, "--match_type", "pairs"]
           + _match(gpu_index), log)


def apparier_semblables(exe, db, arbre, n, log, gpu_index=0):
    lancer(exe, "vocab_tree_matcher", ["--database_path", db, "--VocabTreeMatching.vocab_tree_path", arbre,
                                       "--VocabTreeMatching.num_images", n] + _match(gpu_index), log)
