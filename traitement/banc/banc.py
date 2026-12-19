"""Banc de mesure de la qualité des scans : chaque version du moteur notée sur les mêmes scènes.

    python banc/banc.py preparer --donnees D [--scenes a,b | --court]
    python banc/banc.py lancer   --donnees D --sortie R [--scenes a,b | --court] [--rapide]
    python banc/banc.py comparer R/resultats.json [--md R/resume.md]

preparer : rend les salles de synthèse (Blender en module Python : variable BANC_BLENDER_PY = le
           python qui a `bpy`, sinon celui-ci), les dégrade, télécharge les scènes ETH3D ;
           tout est gardé dans D (cache de la CI) et n'est refait que s'il manque.
lancer   : pour chaque scène, prépare le dossier de capture, lance `python -m vcap`, note le
           paquet (banc/noter.py) ; écrit R/resultats.json.
comparer : tableau de la version mesurée face à la référence du même profil (banc/reference.json
           pour le traitement complet, banc/reference_rapide.json pour --rapide, le profil du
           contrôle rapide sur place, 4 à 5 fois plus court) ; code de sortie 1 si la qualité
           baisse au-delà des tolérances de banc/tolerances.toml.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
import urllib.request

import numpy as np

ICI = os.path.dirname(os.path.abspath(__file__))
TRAITEMENT = os.path.dirname(ICI)
sys.path.insert(0, ICI)
sys.path.insert(0, TRAITEMENT)

ETH3D_URL = "https://www.eth3d.net/data/{scene}_dslr_{partie}.7z"
TAILLE_MAX_ETH3D = 3200   # px, grand côté (appareil photo : 3000 à 4000 px)


def scenes(choix=None, court=False):
    with open(os.path.join(ICI, "scenes.toml"), "rb") as f:
        sc = tomllib.load(f)["scene"]
    if choix:
        noms = set(choix.split(","))
        sc = [s for s in sc if s["nom"] in noms]
    elif court:
        sc = [s for s in sc if s.get("court")]
    return sc


def _lien(src, dst):
    """Lien symbolique, ou copie là où Windows les refuse (sans mode développeur)."""
    try:
        os.symlink(src, dst)
    except OSError:
        (shutil.copytree if os.path.isdir(src) else shutil.copy2)(src, dst)


def journal(*a):
    print("[banc]", *a, flush=True)


# ---------------------------------------------------------------------------
# Préparation des données
# ---------------------------------------------------------------------------

def rendre_synthese(source, env, donnees):
    out = os.path.join(donnees, "synthese", source)
    if os.path.exists(os.path.join(out, "gt.json")) and os.path.exists(os.path.join(out, "gt_mesh.obj")):
        return out
    py = os.environ.get("BANC_BLENDER_PY", sys.executable)
    e = dict(os.environ, **env)
    journal(f"rendu de la salle de synthèse « {source} » (Blender, quelques minutes)")
    subprocess.run([py, os.path.join(TRAITEMENT, "tests", "synth_venue.py"), out], env=e, check=True,
                   stdout=subprocess.DEVNULL)
    return out


def telecharger(url, dst):
    if os.path.exists(dst):
        return dst
    journal("téléchargement", url)
    tmp = dst + ".part"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    os.replace(tmp, dst)
    return dst


def preparer_eth3d(scene, donnees):
    base = os.path.join(donnees, "eth3d")
    d = os.path.join(base, scene)
    if os.path.isdir(os.path.join(d, "dslr_scan_eval")) and os.path.isdir(os.path.join(d, "images")):
        return d
    os.makedirs(base, exist_ok=True)
    for partie in ("undistorted", "scan_eval"):
        a = telecharger(ETH3D_URL.format(scene=scene, partie=partie), os.path.join(base, f"{scene}_{partie}.7z"))
        if shutil.which("7z"):
            subprocess.run(["7z", "x", "-y", f"-o{base}", a], check=True, stdout=subprocess.DEVNULL)
        else:   # Windows sans 7-Zip : py7zr (pip install py7zr)
            import py7zr
            with py7zr.SevenZipFile(a) as z:
                z.extractall(base)
        os.remove(a)
    return d


def preparer(sc, donnees):
    for s in sc:
        if s["type"] == "synthese":
            src = rendre_synthese(s["source"], s.get("env", {}), donnees)
            if s.get("effets"):
                from degrader import degrader
                dst = os.path.join(donnees, "synthese", f"{s['source']}__{'_'.join(s['effets'])}")
                if not os.path.exists(os.path.join(dst, "degradation.json")):
                    journal(f"dégradation {s['effets']} -> {dst}")
                    degrader(src, dst, s["effets"])
        else:
            try:
                preparer_eth3d(s["source"], donnees)
            except Exception as e:  # noqa: BLE001  réseau : la scène sera notée « indisponible »
                journal(f"ETH3D {s['source']} indisponible : {e}")


# ---------------------------------------------------------------------------
# Dossier de capture de chaque scène
# ---------------------------------------------------------------------------

def _cote_synthese(gt_dir, rng):
    """Deux points du sol vus chacun sur au moins 2 photos, éloignés : une cote « mesurée »."""
    import trimesh
    from degrader import camera, projeter

    meta = json.load(open(os.path.join(gt_dir, "gt.json"), encoding="utf-8"))
    mesh = trimesh.load(os.path.join(gt_dir, "gt_mesh.obj"), force="mesh", process=False)
    W, D = meta["W"], meta["D"]
    cands = [np.array([x, y, 0.0]) for x in (-W / 2 + 0.6, W / 2 - 0.6, 0.0) for y in (0.6, D / 2, D - 0.6)]
    vus = []
    for P in cands:
        obs = []
        for s in meta["shots"]:
            R, C, f, w, h = camera(s, meta)
            uv, z = projeter(P, R, C, f, w, h)
            u, v = uv[0]
            if z[0] <= 0.3 or not (50 < u < w - 50 and 50 < v < h - 50):
                continue
            d = P - C
            loc, _, _ = mesh.ray.intersects_location([C], [d / np.linalg.norm(d)], multiple_hits=False)
            if len(loc) and np.linalg.norm(loc[0] - C) < np.linalg.norm(d) - 0.03:
                continue  # caché
            obs.append([s["file"], round(float(u) - 0.5, 1), round(float(v) - 0.5, 1)])
        if len(obs) >= 2:
            vus.append((P, obs))
    best = max(((a, b) for i, a in enumerate(vus) for b in vus[i + 1:]),
               key=lambda ab: np.linalg.norm(ab[0][0] - ab[1][0]), default=None)
    if best is None:
        return None
    (Pa, oa), (Pb, ob) = best
    k = 6
    return dict(nom="cote auto (synthèse)", metres=round(float(np.linalg.norm(Pa - Pb)), 4),
                a=[oa[i] for i in rng.choice(len(oa), min(k, len(oa)), replace=False)],
                b=[ob[i] for i in rng.choice(len(ob), min(k, len(ob)), replace=False)])


def _cote_eth3d(scene_dir, facteur, rng):
    """Deux points de l'alignement de référence ETH3D (pistes longues, éloignés) et leurs pixels."""
    from noter import lire_images_txt, lire_points3d_txt

    cal = os.path.join(scene_dir, "dslr_calibration_undistorted")
    ims = lire_images_txt(os.path.join(cal, "images.txt"))
    pts = lire_points3d_txt(os.path.join(cal, "points3D.txt"))
    obs = {}
    for nom, (_, _, o) in ims.items():
        for x, y, pid in o:
            if pid >= 0:
                obs.setdefault(pid, []).append([os.path.basename(nom), round((x - 0.5) * facteur, 1),
                                                round((y - 0.5) * facteur, 1)])
    bons = [pid for pid, o in obs.items() if len(o) >= 4 and pid in pts]
    if len(bons) < 2:
        return None
    P = np.array([pts[p][0] for p in bons])
    c = P.mean(0)
    # deux points éloignés : le plus loin du centre, puis le plus loin de lui
    i = int(np.argmax(np.linalg.norm(P - c, axis=1)))
    j = int(np.argmax(np.linalg.norm(P - P[i], axis=1)))
    pa, pb = bons[i], bons[j]
    sel = lambda o: [o[k] for k in rng.choice(len(o), min(6, len(o)), replace=False)]  # noqa: E731
    return dict(nom="cote auto (ETH3D)", metres=round(float(np.linalg.norm(P[i] - P[j])), 4),
                a=sel(obs[pa]), b=sel(obs[pb]))


def _ecrire_toml(path, cfg):
    """Petit écrivain TOML (réglages du banc : tables, listes, nombres, textes)."""
    def val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return repr(v)
        if isinstance(v, str):
            return json.dumps(v, ensure_ascii=False)
        return "[" + ", ".join(val(x) for x in v) + "]"
    lignes = []
    for table, contenu in cfg.items():
        simples = {k: v for k, v in contenu.items() if k != "cotes"}
        lignes.append(f"[{table}]")
        lignes += [f"{k} = {val(v)}" for k, v in simples.items()]
        for c in contenu.get("cotes", []):
            lignes.append(f"[[{table}.cotes]]")
            lignes += [f"{k} = {val(v)}" for k, v in c.items()]
        lignes.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes))


def _ar_synthetique(src, cap_json, rng):
    """Ajoute à la capture de synthèse des poses ARKit (bruit de 1 cm / 0,2° par photo) et des
    plans ARKit partiels (60 à 90 % de chaque paroi, décalés de ±2 cm), dans un repère AR tourné
    et décalé comme sur l'iPhone (Y vers le haut)."""
    with open(os.path.join(src, "gt.json"), encoding="utf-8") as f:
        gt = json.load(f)
    with open(cap_json, encoding="utf-8") as f:
        cap = json.load(f)
    W, H, D = gt["W"], gt["H"], gt["D"]

    def rot(axe, a):
        c, s_ = np.cos(a), np.sin(a)
        i, j = [(1, 2), (0, 2), (0, 1)][axe]
        R = np.eye(3)
        R[i, i] = R[j, j] = c
        R[i, j], R[j, i] = -s_, s_
        return R
    # Blender (Z haut) -> AR (Y haut), puis lacet et origine quelconques
    T = rot(1, 0.7) @ np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
    t0 = np.array([1.3, -1.45, 0.8])
    poses = {sh["file"]: np.array(sh["matrix_world"], float) for sh in gt["shots"]}
    for e in cap["images"]:
        M = poses.get(e["file"])
        if M is None:
            continue
        R = T @ M[:3, :3]
        dR = rot(0, rng.normal(0, 0.0035)) @ rot(1, rng.normal(0, 0.0035)) @ rot(2, rng.normal(0, 0.0035))
        A = np.eye(4)
        A[:3, :3] = dR @ R
        A[:3, 3] = T @ M[:3, 3] + t0 + rng.normal(0, 0.01, 3)
        e["ar_transform"] = A.tolist()
        e["ar_frame"] = 0
    w2 = W / 2
    # (point, normale vers la salle, axe 1, longueur 1, axe 2, longueur 2) en repère Blender
    parois = [((-w2, 0, 0), (0, 0, 1), (1, 0, 0), W, (0, 1, 0), D),        # sol
              ((-w2, 0, H), (0, 0, -1), (1, 0, 0), W, (0, 1, 0), D),       # plafond
              ((-w2, 0, 0), (1, 0, 0), (0, 1, 0), D, (0, 0, 1), H),        # mur gauche
              ((w2, 0, 0), (-1, 0, 0), (0, 1, 0), D, (0, 0, 1), H),        # mur droit
              ((-w2, D, 0), (0, -1, 0), (1, 0, 0), W, (0, 0, 1), H),       # mur du fond
              ((-w2, 0, 0), (0, 1, 0), (1, 0, 0), W, (0, 0, 1), H)]        # mur d'entrée
    plans = []
    for k, (o, n, a1, l1, a2, l2) in enumerate(parois):
        o, n, a1, a2 = (np.array(x, float) for x in (o, n, a1, a2))
        f1, f2 = rng.uniform(0.6, 0.9, 2)
        c1, c2 = rng.uniform(0, 1 - f1) * l1, rng.uniform(0, 1 - f2) * l2
        centre = o + a1 * (c1 + f1 * l1 / 2) + a2 * (c2 + f2 * l2 / 2) + n * rng.normal(0, 0.02)
        y = T @ n
        x = T @ a1
        z = np.cross(x, y)
        M = np.eye(4)
        M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = x, y, z, T @ centre + t0
        # contour dans le plan (x, z locaux) : z local = ±a2 selon l'orientation
        sz = float(np.dot(z, T @ a2))
        hx, hz = f1 * l1 / 2, f2 * l2 / 2
        contour = [[-hx, -hz * sz], [hx, -hz * sz], [hx, hz * sz], [-hx, hz * sz]]
        plans.append(dict(ar_frame=0, id=f"synth-{k}", transform=M.tolist(),
                          alignement="horizontal" if abs(n[2]) > 0.5 else "vertical",
                          contour=contour, etendue=[f1 * l1, f2 * l2]))
    cap["plans_ar"] = plans
    with open(cap_json, "w", encoding="utf-8") as f:
        json.dump(cap, f)


def capture_de(s, donnees, dossier):
    """Dossier de capture donné au moteur + description de la vérité terrain."""
    rng = np.random.default_rng(0)
    cap = os.path.join(dossier, "capture")
    shutil.rmtree(cap, ignore_errors=True)
    os.makedirs(cap)
    reglages = {}
    if s["type"] == "synthese":
        src = os.path.join(donnees, "synthese", s["source"])
        if s.get("effets"):
            src = os.path.join(donnees, "synthese", f"{s['source']}__{'_'.join(s['effets'])}")
        gt = dict(type="synthese", gt=src)
        if s["mode"] == "app":
            _lien(os.path.join(src, "images"), os.path.join(cap, "images"))
            shutil.copy(os.path.join(src, "capture.json"), cap)
            if s.get("cote") == "auto":   # secours si les mires ne sont pas retrouvées
                c = _cote_synthese(src, rng)
                if c:
                    reglages["echelle"] = dict(cotes=[c])
            if s.get("ar"):               # poses et plans ARKit simulés (app ≥ 0.16.0)
                _ar_synthetique(src, os.path.join(cap, "capture.json"), np.random.default_rng(1))
        else:
            os.makedirs(os.path.join(cap, "photos"))
            for f in sorted(os.listdir(os.path.join(src, "images"))):
                if f.endswith(".jpg"):
                    _lien(os.path.join(src, "images", f), os.path.join(cap, "photos", f))
            reglages["echelle"] = dict(source="cotes")   # mires ignorées (photos d'appareil sans mire)
            if s.get("cote") == "auto":
                c = _cote_synthese(src, rng)
                if c:
                    reglages["echelle"]["cotes"] = [c]
    else:
        import cv2
        d = os.path.join(donnees, "eth3d", s["source"])
        gt = dict(type="eth3d", gt=d)
        im_dir = os.path.join(d, "images", "dslr_images_undistorted")
        os.makedirs(os.path.join(cap, "photos"))
        facteur = 1.0
        for f in sorted(os.listdir(im_dir)):
            im = cv2.imread(os.path.join(im_dir, f))
            k = min(1.0, TAILLE_MAX_ETH3D / max(im.shape[:2]))
            facteur = k
            if k < 1:
                im = cv2.resize(im, (round(im.shape[1] * k), round(im.shape[0] * k)), interpolation=cv2.INTER_AREA)
            cv2.imwrite(os.path.join(cap, "photos", f), im, [cv2.IMWRITE_JPEG_QUALITY, 95])
        reglages["echelle"] = dict(source="cotes")
        if s.get("cote") == "auto":
            c = _cote_eth3d(d, facteur, rng)
            if c:
                reglages["echelle"]["cotes"] = [c]
    # alignement reproductible : deux passages du même moteur donnent la même note
    reglages.setdefault("alignement", {})["graine"] = 0
    reglages.setdefault("modele_detaille", {})["poisson_fils"] = 1   # Poisson parallèle : non déterministe
    # essais de réglages (mise au point) : BANC_REGLAGES = {"table": {"clé": valeur}} en JSON
    for table, kv in json.loads(os.environ.get("BANC_REGLAGES") or "{}").items():
        reglages.setdefault(table, {}).update(kv)
    _ecrire_toml(os.path.join(cap, "vcap.toml"), reglages)
    return cap, gt


# ---------------------------------------------------------------------------
# Lancement et notes
# ---------------------------------------------------------------------------

def version_moteur():
    import vcap
    return vcap.__version__


def lancer(sc, donnees, sortie, rapide=False):
    os.makedirs(sortie, exist_ok=True)
    res_path = os.path.join(sortie, "resultats.json")
    res = json.load(open(res_path, encoding="utf-8")) if os.path.exists(res_path) else {}
    res.update(version=version_moteur(), date=time.strftime("%Y-%m-%d"), profil="rapide" if rapide else "complet")
    res.setdefault("scenes", {})
    from noter import noter
    for s in sc:
        d = os.path.join(sortie, s["nom"])
        if s["type"] == "eth3d" and not os.path.isdir(os.path.join(donnees, "eth3d", s["source"], "dslr_scan_eval")):
            res["scenes"][s["nom"]] = dict(echec="données indisponibles (téléchargement ETH3D)")
            journal(f"scène {s['nom']} : données indisponibles")
            continue
        cap, gt = capture_de(s, donnees, d)
        out = os.path.join(d, "paquet.vcap")
        work = os.path.join(d, "travail")
        if os.environ.get("BANC_GARDER_TRAVAIL") != "1":   # 1 : réutilise l'alignement (mise au point)
            shutil.rmtree(work, ignore_errors=True)
        cmd = [sys.executable, "-m", "vcap", cap, "-o", out, "--work", work]
        if rapide or s.get("rapide"):
            cmd.append("--rapide")
        journal(f"scène {s['nom']} : {' '.join(cmd)}")
        t0 = time.time()
        with open(os.path.join(d, "journal.txt"), "w", encoding="utf-8") as lg:
            p = subprocess.run(cmd, cwd=TRAITEMENT, stdout=lg, stderr=subprocess.STDOUT)
        duree = round(time.time() - t0)
        if p.returncode != 0 or not os.path.exists(out):
            fin = open(os.path.join(d, "journal.txt"), encoding="utf-8", errors="replace").read()[-1500:]
            journal(f"scène {s['nom']} : ÉCHEC du moteur (code {p.returncode})\n{fin}")
            res["scenes"][s["nom"]] = dict(echec=f"moteur en échec (code {p.returncode})", duree_s=duree)
        else:
            try:
                n = noter(gt, out, work, os.path.join(d, "note"))
                n["duree_s"] = duree
                res["scenes"][s["nom"]] = n
                journal(f"scène {s['nom']} : " + json.dumps(n, ensure_ascii=False))
                if os.environ.get("BANC_APERCU") == "1":   # vues 3D pour les comptes rendus
                    try:
                        from apercu import apercu
                        from noter import lire_paquet
                        _, mp = lire_paquet(out, os.path.join(d, "note", "paquet"))
                        if mp:
                            apercu(mp, os.path.join(d, "apercu.png"), f"{s['nom']} : F5 cm {n.get('f_5cm')}")
                    except Exception as e:  # noqa: BLE001
                        journal(f"aperçu impossible : {e}")
            except Exception as e:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                res["scenes"][s["nom"]] = dict(echec=f"note impossible : {e}", duree_s=duree)
        with open(res_path, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, ensure_ascii=False)
    return res


# ---------------------------------------------------------------------------
# Comparaison à la référence
# ---------------------------------------------------------------------------

COLONNES = [("photos_alignees_pct", "photos alignées %", +1), ("echelle_erreur_pct", "échelle %", 0),
            ("poses_ecart_median_cm", "poses cm", -1), ("f_2cm", "F 2 cm", +1), ("f_5cm", "F 5 cm", +1),
            ("f_10cm", "F 10 cm", +1), ("precision_5cm_pct", "précision 5 cm %", +1),
            ("completude_5cm_pct", "complétude 5 cm %", +1), ("duree_s", "durée s", -1)]


def comparer(res, ref, tol):
    lignes = [f"Moteur vcap {res.get('version')} ({res.get('date')}, profil {res.get('profil', 'complet')}) "
              f"face à la référence vcap {ref.get('version', '—')} ({ref.get('date', '—')})", "",
              "| scène | " + " | ".join(c[1] for c in COLONNES) + " |",
              "|---|" + "---|" * len(COLONNES)]
    baisses = []
    for nom, n in res.get("scenes", {}).items():
        r = (ref.get("scenes") or {}).get(nom, {})
        if "echec" in n:
            lignes.append(f"| {nom} | ÉCHEC : {n['echec']} |" + " |" * (len(COLONNES) - 1))
            if r and "echec" not in r:
                baisses.append(f"{nom} : {n['echec']}")
            continue
        cells = []
        for k, _, sens in COLONNES:
            v, v0 = n.get(k), r.get(k)
            if v is None:
                cells.append("—")
                # une note qui disparaît (maillage absent…) est une baisse, pas une case vide
                if v0 is not None and "echec" not in r and tol.get(k) is not None:
                    cells[-1] = "**absent** ⚠"
                    baisses.append(f"{nom} : {k} {v0} → absent ({n.get('maillage', '?')})")
                continue
            txt = f"{v:+.2f}" if k == "echelle_erreur_pct" else f"{v:g}"
            if v0 is not None and "echec" not in r:
                d = (abs(v) - abs(v0)) if k == "echelle_erreur_pct" else v - v0
                if abs(d) >= 0.05:
                    txt += f" ({d:+.1f})"
                t = tol.get(k)
                if t is not None:
                    pire = (d > t) if (sens <= 0) else (d < -t)
                    if pire:
                        txt = f"**{txt}** ⚠"
                        baisses.append(f"{nom} : {k} {v0} → {v}")
            cells.append(txt)
        lignes.append(f"| {nom} | " + " | ".join(cells) + " |")
    lignes.append("")
    if baisses:
        lignes.append("**Baisse de qualité au-delà des tolérances :** " + " ; ".join(baisses))
    else:
        lignes.append("Aucune baisse au-delà des tolérances (banc/tolerances.toml)."
                      if ref else "Pas encore de référence pour ce profil : ce run la fournit.")
    return "\n".join(lignes), baisses


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("commande", choices=["preparer", "lancer", "comparer"])
    ap.add_argument("fichiers", nargs="*")
    ap.add_argument("--donnees", default=os.environ.get("BANC_DONNEES", os.path.expanduser("~/.cache/vcap-banc")))
    ap.add_argument("--sortie", default="banc_resultats")
    ap.add_argument("--scenes")
    ap.add_argument("--court", action="store_true", help="seulement les scènes « court = true »")
    ap.add_argument("--rapide", action="store_true", help="(lancer) profil du contrôle rapide sur place")
    ap.add_argument("--md", help="(comparer) écrit le tableau en Markdown dans ce fichier")
    a = ap.parse_args()
    if a.commande == "preparer":
        preparer(scenes(a.scenes, a.court), a.donnees)
    elif a.commande == "lancer":
        lancer(scenes(a.scenes, a.court), a.donnees, a.sortie, a.rapide)
    else:
        res = json.load(open(a.fichiers[0], encoding="utf-8"))
        ref_path = a.fichiers[1] if len(a.fichiers) > 1 else os.path.join(
            ICI, "reference_rapide.json" if res.get("profil") == "rapide" else "reference.json")
        ref = json.load(open(ref_path, encoding="utf-8")) if os.path.exists(ref_path) else {}
        if ref and ref.get("profil", "complet") != res.get("profil", "complet"):
            raise SystemExit(f"référence {ref_path} d'un autre profil ({ref.get('profil')})")
        with open(os.path.join(ICI, "tolerances.toml"), "rb") as f:
            tol = tomllib.load(f)
        md, baisses = comparer(res, ref, tol)
        print(md)
        if a.md:
            with open(a.md, "w", encoding="utf-8") as f:
                f.write(md + "\n")
        sys.exit(1 if baisses else 0)


if __name__ == "__main__":
    main()
