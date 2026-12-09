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

datas = [(os.path.join(ROOT, "ledcap", "defaults.toml"), "ledcap"),
         (os.path.join(ROOT, "ledcap", "rapide.toml"), "ledcap"),
         (os.path.join(ROOT, "impression", "*.pdf"), "impression")]
binaries, hidden = [], ["ledcap.pipeline", "ledcap.verifier", "ledcap.plan", "ledcap.ar", "ledcap.dossier",
                     "ledcap.dense", "ledcap.confiance", "ledcap.propre"]
for pkg in ("pycolmap", "cv2", "pillow_heif", "pypdfium2", "pypdfium2_raw", "trimesh", "reportlab", "certifi", "xatlas"):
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


a_app = analyse("packaging/entree_app.py", ["tkinter", "venuecapture.app"])
a_cli = analyse("packaging/entree_cli.py")

exe_app = EXE(PYZ(a_app.pure), a_app.scripts, [], exclude_binaries=True,
              name="VenueCapture", console=False, target_arch=arch, upx=False)
exe_cli = EXE(PYZ(a_cli.pure), a_cli.scripts, [], exclude_binaries=True,
              name="venuecapture-cli", console=True, target_arch=arch, upx=False)

coll = COLLECT(exe_app, a_app.binaries, a_app.datas,
               exe_cli, a_cli.binaries, a_cli.datas,
               name="VenueCapture", upx=False)

if MAC:
    app = BUNDLE(coll, name="Venue Capture.app", bundle_identifier="fr.venuecapture.desktop",
                 version=APP_VERSION,
                 info_plist={"CFBundleShortVersionString": APP_VERSION, "CFBundleVersion": APP_VERSION,
                             "LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True,
                             "LSArchitecturePriority": ["arm64"]})
