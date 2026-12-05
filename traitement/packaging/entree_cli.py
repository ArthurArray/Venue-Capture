"""Exécutable `venuecapture-cli` : même usage que `python -m ledcap`."""
import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if getattr(sys, "frozen", False):
        import certifi  # certificats HTTPS (arbre de vocabulaire COLMAP)
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    from ledcap.__main__ import main
    main()
