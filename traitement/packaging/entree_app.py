"""Application « Venue Capture » : la fenêtre de traitement.

Relancée avec « --vue-apercu <adresse> », elle ouvre la fenêtre de l'aperçu en direct
(processus à part, voir venuecapture/vue_apercu.py)."""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if getattr(sys, "frozen", False):
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    if len(sys.argv) > 1 and sys.argv[1] == "--vue-apercu":
        from venuecapture.vue_apercu import main as vue
        sys.exit(vue(sys.argv[2:]))
    from venuecapture.app import main
    main()
