"""Copie dans l'application bureau les outils OpenMVS (environnement conda-forge, version CPU)
et seulement les bibliothèques dont ils dépendent (environ 250 Mo au lieu de 1,4 Go).

    python packaging/openmvs_bundle.py <environnement conda> <dossier de destination>

Mac / Linux : <dest>/bin (outils) et <dest>/lib (bibliothèques, trouvées par @rpath ou
$ORIGIN/../lib comme dans l'environnement). Windows : tout dans <dest>/bin (DLL à côté des .exe).
Dépendances lues par otool -L (Mac), readelf (Linux) ou les imports PE (Windows, module pefile).
"""
import os
import re
import shutil
import subprocess
import sys

OUTILS = ("InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "RefineMesh")


def deps_mac(path, lib_dir):
    out = subprocess.run(["otool", "-L", path], capture_output=True, text=True, check=True).stdout
    res = []
    for line in out.splitlines()[1:]:
        name = line.strip().split(" ")[0]
        base = os.path.basename(name)
        if name.startswith(("@rpath/", "@loader_path/")) or name.startswith(os.path.dirname(lib_dir)):
            p = os.path.join(lib_dir, base)
            if os.path.isfile(p):
                res.append(p)
    return res


def deps_linux(path, lib_dir):
    # NEEDED de chaque fichier (ldd saute un nom déjà chargé sous un autre : libcblas = openblas)
    out = subprocess.run(["readelf", "-d", path], capture_output=True, text=True).stdout
    return [os.path.join(lib_dir, n) for n in re.findall(r"\(NEEDED\).*\[(.+)\]", out)
            if os.path.isfile(os.path.join(lib_dir, n))]


def deps_win(path, dirs):
    import pefile
    pe = pefile.PE(path, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                                           pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
    res = []
    for attr in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
        for e in getattr(pe, attr, []):
            nom = e.dll.decode()
            for d in dirs:   # Library/bin, puis la racine (vcruntime140.dll… de vc14_runtime)
                p = os.path.join(d, nom)
                if os.path.isfile(p):
                    res.append(p)
                    break
            else:
                sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
                if not nom.lower().startswith(("api-ms-", "ext-ms-")) and not os.path.isfile(os.path.join(sysdir, nom)):
                    print(f"  introuvable : {nom} (importé par {os.path.basename(path)})")
    return res


def main(prefix, dest, outils=None):
    global OUTILS
    if outils:   # autre programme du même environnement conda (ACMMP)
        OUTILS = tuple(outils)
    prefix = os.path.realpath(prefix)
    win = os.name == "nt"
    bin_dir = os.path.join(prefix, "Library", "bin") if win else os.path.join(prefix, "bin")
    lib_dir = bin_dir if win else os.path.join(prefix, "lib")
    ext = ".exe" if win else ""
    todo = [os.path.join(bin_dir, t + ext) for t in OUTILS]
    vus = set()
    while todo:
        p = todo.pop()
        if p in vus:
            continue
        vus.add(p)
        if win:
            todo += deps_win(p, [bin_dir, prefix])
        elif sys.platform == "darwin":
            todo += deps_mac(p, lib_dir)
        else:
            todo += deps_linux(p, lib_dir)
    os.makedirs(os.path.join(dest, "bin"), exist_ok=True)
    if not win:
        os.makedirs(os.path.join(dest, "lib"), exist_ok=True)
    taille = 0
    for p in sorted(vus):
        outil = os.path.basename(p).replace(ext, "") in OUTILS
        sous = "bin" if (win or outil) else "lib"
        cible = os.path.join(dest, sous, os.path.basename(p))
        shutil.copy2(os.path.realpath(p), cible)
        taille += os.path.getsize(cible)
    print(f"{OUTILS[0]} : {len(vus)} fichiers, {taille / 1e6:.0f} Mo -> {dest}")
    for t in OUTILS:
        if not os.path.isfile(os.path.join(dest, "bin", t + ext)):
            sys.exit(f"outil manquant : {t}")


if __name__ == "__main__":
    # openmvs_bundle.py <environnement> <destination> [outil,outil…] (défaut : outils OpenMVS)
    main(sys.argv[1], sys.argv[2], sys.argv[3].split(",") if len(sys.argv) > 3 else None)
