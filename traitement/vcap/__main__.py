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
    ap.add_argument("--version", action="version", version=f"Venue Capture, moteur vcap {__version__}")
    ap.add_argument("--afficher-reglages", action="store_true", help="affiche les réglages retenus et quitte")
    ap.add_argument("--verifier", action="store_true",
                    help="vérifie l'installation (bibliothèques et mini-alignement de test) et quitte")
    a = ap.parse_args(argv)
    if a.verifier:
        from .verifier import verifier
        sys.exit(verifier())
    if a.modele_propre:
        import os
        from .propre import depuis_paquet
        cfg = config.load(None, a.config)
        sortie = a.output or os.path.splitext(a.modele_propre)[0] + "_modele_propre"
        files, res = depuis_paquet(a.modele_propre, sortie, cfg, a.dans_paquet)
        print(json.dumps(dict(sortie=sortie, fichiers=files, etats=res["etats"],
                              gradins=[{k: g[k] for k in ("nom", "rangs", "giron_m", "contremarche_m",
                                                          "premier_rang_m")} for g in res["gradins"]]),
                         indent=1, ensure_ascii=False))
        return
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
        ap.error("indiquez le paquet à écrire (-o lieu.vcap)")
    from .pipeline import build
    work = a.work
    if a.rapide:
        import os
        import tempfile
        # alignement allégé : jamais réutilisé par le traitement complet
        work = os.path.join(work, "rapide") if work else os.path.join(tempfile.gettempdir(), "vcap_rapide")
    m = build(a.capture, a.output, cfg, work)
    if a.rapide:
        from .confiance import bilan_sur_place
        print(bilan_sur_place(m, a.output), flush=True)


if __name__ == "__main__":
    main()
