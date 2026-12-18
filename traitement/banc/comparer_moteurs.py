"""Compare les moteurs de reconstruction sur les mêmes scènes du banc (PC Windows à carte graphique).

Chaque moteur passe sur les mêmes photos, le même alignement (graine fixe) et la même cote ;
seul le maillage change. Les notes sont celles du banc (noter.py), comparables entre moteurs.

    python banc/comparer_moteurs.py --scenes eth3d_office,eth3d_kicker,eth3d_terrains \\
        --moteurs integre,openmvs,openmvs_pleine,colmap,acmmp,realityscan,combine --sortie moteurs

Un moteur absent de la machine (RealityScan non installé, pas de COLMAP CUDA…) est signalé et
sauté. Si un moteur échoue en cours de route, le traitement passe sur un moteur de secours :
la colonne « moteur réel » le montre, et ce résultat ne compte pas pour le moteur demandé.
Résultat : <sortie>/comparaison.md (tableau) et <sortie>/<moteur>/resultats.json.
"""
import argparse
import json
import os
import subprocess
import sys

ICI = os.path.dirname(os.path.abspath(__file__))
TRAITEMENT = os.path.dirname(ICI)
sys.path.insert(0, TRAITEMENT)

MOTEURS = {
    "integre": {"moteur": "integre"},
    "openmvs": {"moteur": "openmvs"},
    "openmvs_pleine": {"moteur": "openmvs", "stereo_px": 3200, "openmvs_niveau_resolution": 0},
    "colmap": {"moteur": "colmap"},
    "acmmp": {"moteur": "acmmp"},
    "realityscan": {"moteur": "realityscan"},
    # tous les moteurs présents sur la machine, chacun là où il est fort
    "combine": {"moteur": "combine"},
}
COLONNES = [("f_2cm", "F 2 cm"), ("f_5cm", "F 5 cm"), ("f_10cm", "F 10 cm"),
            ("precision_5cm_pct", "précision 5 cm %"), ("completude_5cm_pct", "complétude 5 cm %"),
            ("poses_ecart_median_cm", "poses cm"), ("duree_s", "durée s")]


def disponible(nom):
    """None si le moteur peut tourner ici, sinon la raison."""
    from vcap import dense
    from vcap import config
    cfg = config.load()
    md = dict(cfg["modele_detaille"], **MOTEURS[nom])
    m = md["moteur"]
    if m == "openmvs" and not dense.find_openmvs(md):
        return "OpenMVS introuvable (variable OPENMVS_BIN)"
    if m == "colmap" and not dense.colmap_cuda(cfg):
        return "ni COLMAP CUDA (variable VENUECAPTURE_COLMAP) ni carte NVIDIA"
    if m == "acmmp" and not (dense.find_acmmp(md) and dense._carte_nvidia()):
        return "ACMMP.exe (variable ACMMP_EXE) ou carte NVIDIA introuvable"
    if m == "combine" and not dense.find_openmvs(md):
        return "OpenMVS introuvable (le moteur combiné s'appuie au moins sur lui)"
    if m == "realityscan" and not dense.find_realityscan(md):
        return "RealityScan.exe introuvable (variable REALITYSCAN_EXE)"
    return None


def tableau(res_par_moteur):
    scenes = sorted({s for r in res_par_moteur.values() for s in r.get("scenes", {})})
    lignes = []
    for sc in scenes:
        lignes += [f"### {sc}", "", "| moteur demandé | moteur réel | " + " | ".join(c[1] for c in COLONNES) + " |",
                   "|---|---|" + "---|" * len(COLONNES)]
        for nom, r in res_par_moteur.items():
            n = r.get("scenes", {}).get(sc)
            if n is None:
                continue
            if "echec" in n:
                lignes.append(f"| {nom} | ÉCHEC : {n['echec']} |" + " |" * len(COLONNES))
                continue
            reel = n.get("moteur", "?")
            if reel != MOTEURS[nom]["moteur"]:
                reel = f"**{reel} (secours)**"
            cells = ["—" if n.get(k) is None else f"{n[k]:g}" for k, _ in COLONNES]
            lignes.append(f"| {nom} | {reel} | " + " | ".join(cells) + " |")
        lignes.append("")
    return "\n".join(lignes)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenes", default="eth3d_office,eth3d_kicker,eth3d_terrains")
    ap.add_argument("--moteurs", default=",".join(MOTEURS))
    ap.add_argument("--sortie", default="moteurs")
    ap.add_argument("--donnees", default=os.environ.get("BANC_DONNEES", os.path.expanduser("~/.cache/vcap-banc")))
    a = ap.parse_args()
    banc = os.path.join(ICI, "banc.py")
    subprocess.run([sys.executable, banc, "preparer", "--scenes", a.scenes, "--donnees", a.donnees],
                   cwd=TRAITEMENT, check=True)
    res = {}
    for nom in a.moteurs.split(","):
        pourquoi = disponible(nom)
        if pourquoi:
            print(f"[moteurs] {nom} sauté : {pourquoi}", flush=True)
            continue
        out = os.path.abspath(os.path.join(a.sortie, nom))
        env = dict(os.environ, BANC_REGLAGES=json.dumps({"modele_detaille": MOTEURS[nom]}))
        print(f"[moteurs] {nom} : {a.scenes}", flush=True)
        subprocess.run([sys.executable, banc, "lancer", "--scenes", a.scenes, "--donnees", a.donnees,
                        "--sortie", out], cwd=TRAITEMENT, env=env)
        p = os.path.join(out, "resultats.json")
        if os.path.exists(p):
            res[nom] = json.load(open(p, encoding="utf-8"))
        md = tableau(res)
        with open(os.path.join(a.sortie, "comparaison.md"), "w", encoding="utf-8") as f:
            f.write("# Comparaison des moteurs (banc vcap)\n\n" + md + "\n")
    print(tableau(res))


if __name__ == "__main__":
    main()
