# -*- mode: python ; coding: utf-8 -*-
# Exécutables Venue Capture : `pyinstaller packaging/venuecapture.spec` depuis traitement/.
#   Mac     : dist/Venue Capture.app (fenêtre) ; ligne de commande dans Contents/MacOS/venuecapture-cli
#   Windows : dist/VenueCapture/VenueCapture.exe (fenêtre) et venuecapture-cli.exe
import os
import sys

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, ROOT)
from venuecapture.packaging_info import APP_VERSION  # noqa: E402

datas = [(os.path.join(ROOT, "vcap", "defaults.toml"), "vcap"),
         (os.path.join(ROOT, "vcap", "rapide.toml"), "vcap"),
         (os.path.join(ROOT, "impression", "*.pdf"), "impression"),
         (os.path.join(ROOT, "venuecapture", "direct_viewer.html"), "venuecapture"),
         (os.path.join(ROOT, "packaging", "icones", "VenueCapture-256.png"), "icones")]
ICONES = os.path.join(ROOT, "packaging", "icones")
if sys.platform == "darwin":  # icône des paquets .vcap dans le Finder (Contents/Resources)
    datas.append((os.path.join(ICONES, "vcap-document.icns"), "."))
else:
    datas.append((os.path.join(ICONES, "vcap-document.ico"), "icones"))
binaries, hidden = [], ["vcap.pipeline", "vcap.verifier", "vcap.plan", "vcap.ar", "vcap.dossier",
                     "vcap.dense", "vcap.confiance", "vcap.propre", "vcap.avancement", "vcap.ia", "vcap.ia_geometrie", "vcap.grilles", "vcap.nettete", "vcap.tribunes", "vcap.paniers",
                     "ezdxf"]
for pkg in ("ezdxf", "pycolmap", "cv2", "pillow_heif", "pypdfium2", "pypdfium2_raw", "trimesh", "reportlab", "certifi", "xatlas"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h

excludes = ["matplotlib", "IPython", "pytest", "scipy", "torch", "PyQt5", "PyQt6", "PySide6"]
MAC = sys.platform == "darwin"
arch = "arm64" if MAC else None


def analyse(script, extra_hidden=()):
    return Analysis([os.path.join(ROOT, script)], pathex=[ROOT], binaries=binaries, datas=datas,
                    hiddenimports=hidden + list(extra_hidden), excludes=excludes, noarchive=False)


# fenêtre de l'aperçu en direct : pywebview (WebKit sur Mac, WebView2 sur Windows)
VUE = ["venuecapture.vue_apercu", "webview"]
# retour vidéo du drone en direct (RTMP de DJI Fly) : ffmpeg d'imageio-ffmpeg, programme à part
VUE.append("venuecapture.drone")
for pkg in ["webview", "imageio_ffmpeg"] + (["pythonnet", "clr_loader"] if os.name == "nt" else []):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    VUE += h
a_app = analyse("packaging/entree_app.py", ["tkinter", "venuecapture.app", "venuecapture.direct"] + VUE)
a_cli = analyse("packaging/entree_cli.py")

exe_app = EXE(PYZ(a_app.pure), a_app.scripts, [], exclude_binaries=True,
              name="VenueCapture", console=False, target_arch=arch, upx=False,
              icon=os.path.join(ICONES, "VenueCapture.icns" if MAC else "VenueCapture.ico"))
exe_cli = EXE(PYZ(a_cli.pure), a_cli.scripts, [], exclude_binaries=True,
              name="venuecapture-cli", console=True, target_arch=arch, upx=False,
              icon=None if MAC else os.path.join(ICONES, "VenueCapture.ico"))

coll = COLLECT(exe_app, a_app.binaries, a_app.datas,
               exe_cli, a_cli.binaries, a_cli.datas,
               name="VenueCapture", upx=False)

if MAC:
    app = BUNDLE(coll, name="Venue Capture.app", bundle_identifier="fr.venuecapture.desktop",
                 version=APP_VERSION, icon=os.path.join(ICONES, "VenueCapture.icns"),
                 info_plist={"CFBundleShortVersionString": APP_VERSION, "CFBundleVersion": APP_VERSION,
                             "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True,
                             "LSArchitecturePriority": ["arm64"],
                             # paquets .vcap (et anciens .ledcap) : icône et ouverture par l'application
                             "UTExportedTypeDeclarations": [{
                                 "UTTypeIdentifier": "fr.venuecapture.vcap",
                                 "UTTypeDescription": "Paquet Venue Capture",
                                 "UTTypeConformsTo": ["public.data", "public.zip-archive"],
                                 "UTTypeIconFile": "vcap-document.icns",
                                 "UTTypeTagSpecification": {"public.filename-extension": ["vcap", "ledcap"]}}],
                             "CFBundleDocumentTypes": [{
                                 "CFBundleTypeName": "Paquet Venue Capture",
                                 "CFBundleTypeRole": "Viewer", "LSHandlerRank": "Owner",
                                 "CFBundleTypeIconFile": "vcap-document.icns",
                                 "LSItemContentTypes": ["fr.venuecapture.vcap"]}]})
