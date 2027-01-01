import argparse
import json
import sys

from . import __version__, config


def _sorties_utf8():
    # Windows : sortie redirigée en cp1252 par défaut ; les accents et flèches du journal
    # ne doivent jamais faire échouer un traitement. Ligne par ligne pour l'application.
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    _sorties_utf8()
    args = sys.argv[1:] if argv is None else list(argv)
    if args[:1] == ["--poisson-enfant"]:  # usage interne : un essai de Poisson isolé (dense.poisson)
        from .dense import _poisson_enfant
        _poisson_enfant(*args[1:])
        return
    if args[:1] == ["--ia-serveur"]:      # usage interne : outils de l'IA (ia.servir_mcp)
        import os
        from .ia import servir_mcp
        with open(os.path.join(args[2], "ia", "reglages.json"), encoding="utf-8") as f:
            reglages = json.load(f)
        servir_mcp(args[1], args[2], reglages)
        return
    ap = argparse.ArgumentParser(prog="python -m vcap",
                                 description="Capture guidée -> paquet .vcap pour l'add-on LED Wall")
    ap.add_argument("capture", nargs="?",
                    help="dossier de capture (mode dossiers, ou images/ + capture.json de l'app)")
    ap.add_argument("-o", "--output", help="paquet .vcap à écrire")
    ap.add_argument("--config", help="fichier de réglages .toml (priorité maximale)")
    ap.add_argument("--work", help="dossier de travail ; un alignement déjà calculé y est réutilisé")
    ap.add_argument("--bande", type=float, help="profondeur des bandes à prolonger (m)")
    ap.add_argument("--photo-maitresse", help="photo face au futur mur LED (mur choisi après la capture)")
    ap.add_argument("--rapide", action="store_true",
                    help="contrôle rapide sur place : traitement allégé pour savoir, avant de quitter "
                         "le lieu, si la capture suffit (verdict, trous, zones à reprendre)")
    ap.add_argument("--modele-propre", metavar="PAQUET",
                    help="refait seulement le modèle propre (Depence) d'un paquet .vcap existant, par ex. "
                         "avec des cotes prises au télémètre (--config) ; sortie dans -o (dossier) ou à côté du paquet")
    ap.add_argument("--dans-paquet", action="store_true",
                    help="avec --modele-propre : met aussi à jour le paquet (venue/modele_propre, manifeste)")
    ap.add_argument("--plan", metavar="FICHIER",
                    help="plan coté vu de dessus (DXF de préférence, ou PDF, PNG, JPG) : calé automatiquement "
                         "sur le scan, il corrige l'échelle et sert au modèle propre (Depence)")
    ap.add_argument("--plan-echelle", metavar="x1,y1,x2,y2,metres",
                    help="échelle d'un plan PDF ou image : deux points (pixels, PDF rendu à 200 dpi) et leur "
                         "distance réelle")
    ap.add_argument("--ajout", action="append", metavar="DOSSIER_OU_VIDEO",
                    help="autre caméra à joindre au même scan (vidéo de drone ou de GoPro, photos "
                         "d'appareil) ; répétable. Les sous-dossiers ajouts/, drone/ de la capture sont "
                         "lus d'office")
    ap.add_argument("--ai-enhance", action=argparse.BooleanOptionalAction, default=None,
                    help="active ou désactive AI enhance : une IA redessine la salle en volumes propres "
                         "(envoie des photos du lieu à Claude, via Claude Code connecté sur ce poste)")
    ap.add_argument("--ai-enhance-paquet", metavar="PAQUET",
                    help="AI enhance seulement, sur un paquet déjà traité (avec son dossier --work)")
    ap.add_argument("--grilles-paquet", metavar="PAQUET",
                    help="cherche seulement les barrières et grilles, sur un paquet déjà traité (avec son dossier --work)")
    ap.add_argument("--version", action="version", version=f"Venue Capture, moteur vcap {__version__}")
    ap.add_argument("--afficher-reglages", action="store_true", help="affiche les réglages retenus et quitte")
    ap.add_argument("--verifier", action="store_true",
                    help="vérifie l'installation (bibliothèques et mini-alignement de test) et quitte")
    a = ap.parse_args(argv)
    over = {}
    if a.plan:
        import os
        over["plan"] = {"fichier": os.path.abspath(a.plan)}
        if a.plan_echelle:
            try:
                x1, y1, x2, y2, d = [float(x) for x in a.plan_echelle.replace(";", ",").split(",")]
            except ValueError:
                ap.error("--plan-echelle : x1,y1,x2,y2,metres")
            over["plan"].update(reference=[[x1, y1], [x2, y2], d], dpi=200)
    if a.verifier:
        from .verifier import verifier
        sys.exit(verifier())
    if a.ai_enhance is not None:
        over["ai_enhance"] = {"actif": a.ai_enhance}
    if a.ai_enhance_paquet:
        from .ia import ErreurIA, enrichir
        try:
            enrichir(a.ai_enhance_paquet, a.work, config.load(None, a.config, over or None))
        except ErreurIA as e:
            sys.exit(f"[vcap] AI enhance : {e}")
        return
    if a.grilles_paquet:
        from .grilles import enrichir as grilles
        if not a.work:
            ap.error("--grilles-paquet : indiquer aussi --work, il contient la position des photos")
        grilles(a.grilles_paquet, a.work, config.load(None, a.config, over or None))
        return
    if a.modele_propre:
        import os
        from .propre import depuis_paquet
        cfg = config.load(None, a.config, over or None)
        sortie = a.output or os.path.splitext(a.modele_propre)[0] + "_modele_propre"
        files, res = depuis_paquet(a.modele_propre, sortie, cfg, a.dans_paquet)
        print(json.dumps(dict(sortie=sortie, fichiers=files, etats=res["etats"],
                              gradins=[{k: g[k] for k in ("nom", "rangs", "giron_m", "contremarche_m",
                                                          "premier_rang_m")} for g in res["gradins"]]),
                         indent=1, ensure_ascii=False))
        return
    if not a.capture:
        ap.error("indiquez le dossier de capture")
    if a.ajout:
        import os
        over["ajouts"] = {"sources": [os.path.abspath(x) for x in a.ajout]}
    if a.bande:
        over["textures"] = {"bande_m": a.bande}
    if a.photo_maitresse:
        over["lieu"] = {"photo_maitresse": a.photo_maitresse}
    cfg = config.load(a.capture, a.config, over or None, rapide=a.rapide)
    if a.afficher_reglages:
        print(json.dumps(cfg, indent=1, ensure_ascii=False))
        return
    if not a.output:
        ap.error("indiquez le paquet à écrire (-o lieu.vcap)")
    from .pipeline import build
    work = a.work
    if a.rapide:
        import os
        import tempfile
        # alignement allégé : jamais réutilisé par le traitement complet
        work = os.path.join(work, "rapide") if work else os.path.join(tempfile.gettempdir(), "vcap_rapide")
    ia = cfg["ai_enhance"]["actif"] and not a.rapide
    grilles = cfg["grilles"]["actif"] and not a.rapide
    if (ia or grilles) and not work:       # ces étapes relisent les photos alignées
        import tempfile
        provisoire = tempfile.TemporaryDirectory(prefix="vcap_", ignore_cleanup_errors=True)   # effacé à la fin
        work = provisoire.name
    m = build(a.capture, a.output, cfg, work)
    if grilles:
        from .grilles import enrichir as ajouter_grilles
        try:
            ajouter_grilles(a.output, work, cfg)
        except Exception as e:             # le paquet est déjà écrit : il reste valable sans les grilles
            print(f"[vcap] grilles non ajoutées : {e}", flush=True)
    if ia:
        from .ia import enrichir
        try:
            enrichir(a.output, work, cfg)
        except Exception as e:             # le paquet est déjà écrit : il reste valable sans l'IA
            print(f"[vcap] AI enhance non appliqué : {e}", flush=True)
    if a.rapide:
        from .confiance import bilan_sur_place
        print(bilan_sur_place(m, a.output), flush=True)


if __name__ == "__main__":
    main()
