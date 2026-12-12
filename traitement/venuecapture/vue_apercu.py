"""Fenêtre de l'aperçu en direct dans l'application bureau (≥ 0.9.0), sans navigateur.

La vue 3D (direct_viewer.html, servie par le serveur local de l'aperçu) s'affiche dans une
fenêtre native de l'application : WebKit sur Mac, WebView2 (Edge) sur Windows, via pywebview.
Elle tourne dans un processus à part (la fenêtre principale est en Tk, qui veut aussi le fil
principal) : l'exécutable relancé avec « --vue-apercu <adresse> ».

Hors exécutable : python -m venuecapture.vue_apercu http://127.0.0.1:8765/
Fermer la fenêtre arrête l'aperçu (l'application suit ce processus) ; code 3 = repli sur le
navigateur, l'aperçu reste alors ouvert.
Contrôle de l'installation : --vue-apercu --verifier (code de sortie 0 si la fenêtre peut s'ouvrir).
"""
import sys
import webbrowser

TITRE = "Venue Capture — aperçu en direct"
NAVIGATEUR = 3  # code de sortie : vue ouverte dans le navigateur, ne pas tout arrêter


def verifier():
    try:
        import webview  # noqa: F401
        if sys.platform == "darwin":
            import webview.platforms.cocoa  # noqa: F401
        elif sys.platform == "win32":
            import webview.platforms.edgechromium  # noqa: F401,F811
    except Exception as e:  # noqa: BLE001
        print(f"fenêtre d'aperçu indisponible : {e}")
        return 1
    print("fenêtre d'aperçu : OK")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--verifier" in argv:
        return verifier()
    url = argv[0] if argv else "http://127.0.0.1:8765/"
    try:
        import webview
        webview.create_window(TITRE, url, width=1400, height=900, min_size=(800, 560),
                              background_color="#0d1016")
        webview.start()
    except Exception:  # noqa: BLE001 — sans fenêtre native : le navigateur, comme avant
        webbrowser.open(url)
        return NAVIGATEUR  # l'application garde alors l'aperçu ouvert (bouton « Arrêter l'aperçu »)
    return 0


if __name__ == "__main__":
    sys.exit(main())
