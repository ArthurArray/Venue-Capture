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
    ap = argparse.ArgumentParser(prog="python -m ledcap",
                                 description="Capture guidée -> paquet .ledcap pour l'add-on LED Wall")
    ap.add_argument("capture", nargs="?",
                    help="dossier de capture (mode dossiers, ou images/ + capture.json de l'app)")
    ap.add_argument("-o", "--output", help="paquet .ledcap à écrire")
    ap.add_argument("--config", help="fichier de réglages .toml (priorité maximale)")
    ap.add_argument("--work", help="dossier de travail ; un alignement déjà calculé y est réutilisé")
    ap.add_argument("--bande", type=float, help="profondeur des bandes à prolonger (m)")
    ap.add_argument("--photo-maitresse", help="photo face au futur mur LED (mur choisi après la capture)")
    ap.add_argument("--rapide", action="store_true",
                    help="contrôle rapide sur place : traitement allégé pour savoir, avant de quitter "
                         "le lieu, si la capture suffit (verdict, trous, zones à reprendre)")
    ap.add_argument("--version", action="version", version=f"ledcap-build {__version__}")
    ap.add_argument("--afficher-reglages", action="store_true", help="affiche les réglages retenus et quitte")
    ap.add_argument("--verifier", action="store_true",
                    help="vérifie l'installation (bibliothèques et mini-alignement de test) et quitte")
    a = ap.parse_args(argv)
    if a.verifier:
        from .verifier import verifier
        sys.exit(verifier())
    if not a.capture:
        ap.error("indiquez le dossier de capture")
    over = {}
    if a.bande:
        over["textures"] = {"bande_m": a.bande}
    if a.photo_maitresse:
        over["lieu"] = {"photo_maitresse": a.photo_maitresse}
    cfg = config.load(a.capture, a.config, over or None, rapide=a.rapide)
    if a.afficher_reglages:
        print(json.dumps(cfg, indent=1, ensure_ascii=False))
        return
    if not a.output:
        ap.error("indiquez le paquet à écrire (-o lieu.ledcap)")
    from .pipeline import build
    work = a.work
    if a.rapide:
        import os
        import tempfile
        # alignement allégé : jamais réutilisé par le traitement complet
        work = os.path.join(work, "rapide") if work else os.path.join(tempfile.gettempdir(), "ledcap_rapide")
    m = build(a.capture, a.output, cfg, work)
    if a.rapide:
        from .confiance import bilan_sur_place
        print(bilan_sur_place(m, a.output), flush=True)


if __name__ == "__main__":
    main()
