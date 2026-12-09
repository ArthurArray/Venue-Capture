"""Diagnostic : PoissonRecon (pycolmap) sur processeur ARM, tous les fils contre 1 seul fil.

Nuage de synthèse type salle (6 x 3 x 8 m, gradin, régie, bruit 5 mm), quelques millions de
points, profondeur 10 comme le contrôle rapide. Chaque essai dans un processus à part (un
abort de PoissonRecon ne tue pas le diagnostic).

Usage : python tests/poisson_arm64.py [essais=3] [points=3000000]
"""
import os
import platform
import subprocess
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vcap.dense import write_ply  # noqa: E402

ESSAIS = int(sys.argv[1]) if len(sys.argv) > 1 else 3
NPTS = int(sys.argv[2]) if len(sys.argv) > 2 else 3_000_000
rng = np.random.default_rng(0)


def boite(lo, hi, n, dedans):
    """Points sur les faces d'une boîte ; normales vers l'intérieur (salle) ou l'extérieur (objet)."""
    lo, hi = np.array(lo, float), np.array(hi, float)
    ext = hi - lo
    aires = np.array([ext[1] * ext[2], ext[1] * ext[2], ext[0] * ext[2], ext[0] * ext[2],
                      ext[0] * ext[1], ext[0] * ext[1]])
    k = rng.multinomial(n, aires / aires.sum())
    P, N = [], []
    for f in range(6):
        ax, cote = f // 2, f % 2
        q = lo + rng.random((k[f], 3)) * ext
        q[:, ax] = hi[ax] if cote else lo[ax]
        nrm = np.zeros((k[f], 3))
        nrm[:, ax] = (-1 if cote else 1) * (1 if dedans else -1)
        P.append(q)
        N.append(nrm)
    return np.concatenate(P), np.concatenate(N)


parts = [boite([-3, 0, 0], [3, 8, 3], int(NPTS * 0.75), True),
         boite([1.3, 5.6, 0], [2.5, 6.4, 1.1], int(NPTS * 0.03), False)]  # régie
for r in range(4):  # gradin de 4 rangs le long du mur droit
    parts.append(boite([1.0 + 0.5 * r, 1.0, 0], [3.0, 5.0, 0.35 * (r + 1)], int(NPTS * 0.055), False))
P = np.concatenate([p for p, _ in parts])
N = np.concatenate([n for _, n in parts])
P += rng.normal(0, 0.005, P.shape)
C = np.full((len(P), 3), 128, np.uint8)
work = tempfile.mkdtemp()
pin = os.path.join(work, "points.ply")
write_ply(pin, P.astype(np.float32), N.astype(np.float32), C)
print(f"{platform.system()} {platform.machine()}, {os.cpu_count()} cœurs, {len(P)} points", flush=True)

ENFANT = """
import sys, pycolmap
po = pycolmap.PoissonMeshingOptions()
po.depth = 10; po.trim = 7.0; po.point_weight = 1.0; po.num_threads = int(sys.argv[3])
pycolmap.poisson_meshing(sys.argv[1], sys.argv[2], po)
"""
res = {}
for fils in (-1, 1):
    ok = 0
    for e in range(ESSAIS):
        pout = os.path.join(work, f"m_{fils}_{e}.ply")
        t = time.time()
        r = subprocess.run([sys.executable, "-c", ENFANT, pin, pout, str(fils)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        bon = r.returncode == 0 and os.path.isfile(pout)
        ok += bon
        msg = [l for l in r.stdout.splitlines() if "close loop" in l or "Exception" in l][:1]
        print(f"fils={fils:>2} essai {e + 1} : {'OK' if bon else 'ÉCHEC code ' + str(r.returncode)} "
              f"en {time.time() - t:.0f} s {msg[0][:120] if msg else ''}", flush=True)
    res[fils] = ok
print(f"BILAN tous les fils : {res[-1]}/{ESSAIS} réussis ; 1 fil : {res[1]}/{ESSAIS} réussis")
