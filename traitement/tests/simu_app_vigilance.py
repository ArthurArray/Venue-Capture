"""Points de vigilance de l'app iPhone 0.9.0, simulés sur l'arène et le Zénith de synthèse.

    python tests/simu_app_vigilance.py arene|zenith [--completer] [sortie.json]

Reprend tests/simu_app_lieu_complexe.py (règles de l'app 0.8.0, protocole par tours) et y
ajoute les règles de Sources/AR/VenueCoverage.swift (0.9.0) :
- risques de forme : élément fin (cubes voisins alignés sur une ligne, au moins
  fin_points_min points) et relief (cube non plan, au moins normales_points_min points), hors
  sol et plafond ;
- exigence renforcée des cubes à risque (vues, écart angulaire, précision, résolution) ;
- raccords entre zones voisines (photos qui voient les deux avec au moins raccord_cubes_min
  cubes chacune), zones isolées ;
puis compare un protocole complet et un protocole dégradé (escaliers oubliés, coursive d'un
seul côté) : l'app doit signaler les raccords manquants du second.
Les risques tirés de l'image (motif répété, reflet) sont essayés à part
(tests/vigilance_images_test.py) : il n'y a pas d'image ici.
--completer : passe « Compléter » simulée avec l'exigence renforcée (photos en plus).
"""
import json
import math
import os
import re
import sys

import numpy as np

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
import simu_app_lieu_complexe as S  # noqa: E402

VG = S.REG["vigilance"]
# points AR par m² : l'app accumule les points suivis toutes les 0,5 s pendant tout le scan,
# un cube de 25 cm en reçoit des dizaines ; 40/m² (simulation 0.8.0) en donne ~2,5
DENSITE = float(os.environ.get("SIMU_POINTS_M2", 200))


def risques(L):
    """Masques (fin, relief) comme VenueCoverage.updateGeoRisks : fin = cubes voisins à ± 2
    cubes alignés (2e valeur propre ≤ fin_linearite_max × la 1re, au plus fin_voisins_max)."""
    k = np.floor(L.C / S.VOX).astype(np.int64)
    cles = {tuple(x) for x in k}
    off = [(a, b, c) for a in range(-2, 3) for b in range(-2, 3) for c in range(-2, 3) if (a, b, c) != (0, 0, 0)]
    hors = ~np.isin(L.part, ["sol", "plafond"])
    fin = np.zeros(L.n, bool)
    for i, x in enumerate(k):
        if not hors[i] or L.cnt[i] < VG["fin_points_min"]:
            continue
        pts = [(0, 0, 0)] + [o for o in off if (x[0] + o[0], x[1] + o[1], x[2] + o[2]) in cles]
        if len(pts) < 3 or len(pts) > VG["fin_voisins_max"] + 1:
            continue
        P = np.array(pts, float)
        P -= P.mean(0)
        w = np.linalg.eigvalsh(P.T @ P / len(P))
        fin[i] = w[2] > 1e-6 and w[1] / w[2] <= VG["fin_linearite_max"]
    relief = hors & ~fin & np.isnan(L.N[:, 0]) & (L.cnt >= max(4, S.LC["normales_points_min"]))
    return fin, relief


def exigences(L, fin, relief):
    vues = np.full(L.n, S.VUES_MIN)
    para = np.full(L.n, float(S.PARA_MIN))
    sig = np.full(L.n, float(S.CIBLE_MM))
    gsd = np.full(L.n, float(S.GSD_MAX))
    vues[relief] = np.maximum(vues[relief], VG["relief_vues_min"])
    para[relief] = np.maximum(para[relief], VG["relief_parallaxe_deg"])
    sig[relief] = np.minimum(sig[relief], VG["relief_precision_mm"])
    vues[fin] = np.maximum(vues[fin], VG["fin_vues_min"])
    para[fin] = np.maximum(para[fin], VG["fin_parallaxe_deg"])
    gsd[fin] = np.minimum(gsd[fin], VG["fin_mm_par_px_max"])
    return np.minimum(vues, 4), para, sig, gsd


def etat_vig(L, ex):
    vues, para, sig, gsd = ex
    return (L.ndir >= vues) & (L.para >= para) & (L.sigma <= sig) & (L.gsd <= gsd)


def cle_zone(nom):
    if nom == "Terrain":
        return ("terrain", -1, -1)
    if nom.startswith("Charpente"):
        return ("charpente", -1, -1)
    m = re.match(r"Bloc (\d+)(?: · niveau (\d+))?", nom)
    return ("bloc", int(m.group(1)) - 1, int(m.group(2) or 1) - 1)


def raccords(L, seen):
    """Raccords faibles entre zones voisines et zones isolées (VenueCoverage.zoneLinks)."""
    zs = [z for z in set(L.zone) if (L.zone == z).sum() >= 30]
    zi = {z: i for i, z in enumerate(zs)}
    lab = np.array([zi.get(z, -1) for z in L.zone])
    force = np.zeros((len(zs), len(zs)), int)
    for idx in seen:
        c = np.bincount(lab[idx][lab[idx] >= 0], minlength=len(zs))
        vus = np.nonzero(c >= VG["raccord_cubes_min"])[0]
        for a in vus:
            for b in vus:
                if a != b:
                    force[a, b] += 1
    need = VG["raccord_photos_min"]
    ns = S.LC["secteurs"]
    # composantes
    par = list(range(len(zs)))

    def find(x):
        while par[x] != x:
            x = par[x]
        return x
    for a in range(len(zs)):
        for b in range(len(zs)):
            if force[a, b] >= need:
                ra, rb = find(a), find(b)
                if ra != rb:
                    par[ra] = rb
    tailles = {}
    for a in range(len(zs)):
        tailles[find(a)] = tailles.get(find(a), 0) + 1
    main = max(tailles, key=tailles.get)
    isolees = sorted(zs[a] for a in range(len(zs)) if find(a) != main)

    def voisines(a, b):
        ka, kb = cle_zone(a), cle_zone(b)
        if ka[0] == "bloc" and kb[0] == "bloc":
            if ka[2] == kb[2]:
                d = abs(ka[1] - kb[1])
                return d == 1 or d == ns - 1
            return ka[1] == kb[1] and abs(ka[2] - kb[2]) == 1
        if {ka[0], kb[0]} == {"terrain", "bloc"}:
            return (ka if ka[0] == "bloc" else kb)[2] == 0
        return False
    faibles = []
    for a in range(len(zs)):
        for b in range(a + 1, len(zs)):
            if voisines(zs[a], zs[b]) and force[a, b] < need:
                faibles.append((zs[a], zs[b], int(force[a, b])))
    ch = [i for i, z in enumerate(zs) if z.startswith("Charpente")]
    if ch:
        best = max((force[ch[0], b] for b in range(len(zs)) if zs[b].startswith("Bloc")), default=0)
        if best < need:
            faibles.append(("tribunes", zs[ch[0]], int(best)))
    paires = sum(1 for a in range(len(zs)) for b in range(a + 1, len(zs)) if voisines(zs[a], zs[b]))
    return dict(zones=len(zs), paires_voisines=paires,
                faibles=sorted(faibles, key=lambda x: x[2]), isolees=isolees)


def degrade(nom, prot):
    """Protocole dégradé : escaliers oubliés, coursive faite d'un seul côté (ou à moitié)."""
    P = dict(prot)
    P["escaliers"] = []
    if nom == "arene":
        P["coursives"] = [(c, f) for c, f in prot["coursives"] if c[0] < 0]
    else:
        P["coursives"] = [(c, f) for c, f in prot["coursives"] if c[0] < 0]
    return P


def tube(p0, p1, r=0.025, n=8, pas=0.2):
    """Tube de 5 cm (main courante, membrure de pont treillis)."""
    p0, p1 = np.array(p0, float), np.array(p1, float)
    d = p1 - p0
    lg = np.linalg.norm(d)
    d /= lg
    a = np.cross(d, [0, 0, 1.0])
    if np.linalg.norm(a) < 1e-6:
        a = np.cross(d, [1.0, 0, 0])
    a /= np.linalg.norm(a)
    b = np.cross(d, a)
    m = int(lg / pas) + 1
    V = [p0 + d * lg * i / m + r * (math.cos(2 * math.pi * j / n) * a + math.sin(2 * math.pi * j / n) * b)
         for i in range(m + 1) for j in range(n)]
    F = []
    for i in range(m):
        for j in range(n):
            q, q2 = i * n + j, i * n + (j + 1) % n
            F += [[q, q2, q + n], [q2, q2 + n, q + n]]
    return np.array(V), np.array(F)


def elements_fins(nom, V, F):
    """Zénith : garde-corps de la coursive (main courante à +1 m) et pont treillis 4 membrures
    de 5 cm (30 cm d'écart) au-dessus de la fosse. Renvoie aussi les masques de vérité."""
    if nom != "zenith":
        return V, F, None
    O = np.array([0.0, 8.0])
    parts = []
    for a0 in np.arange(-60, 60, 5):
        def p(an):
            return (O[0] + 31.8 * math.sin(an), O[1] + 31.8 * math.cos(an), 10.15)
        parts.append(tube(p(math.radians(a0)), p(math.radians(a0 + 5))))
    for dx, dz in ((0, 0), (0.3, 0), (0, 0.3), (0.3, 0.3)):
        parts.append(tube((-8, 14 + dx, 11 + dz), (8, 14 + dx, 11 + dz)))
    for Ve, Fe in parts:
        F = np.vstack([F, Fe + len(V)])
        V = np.vstack([V, Ve])

    def verite(C):
        z, r = C[:, 2], np.linalg.norm(C[:, :2] - O, axis=1)
        rail = (np.abs(z - 10.15) < 0.4) & (np.abs(r - 31.8) < 0.4)
        treillis = (np.abs(C[:, 1] - 14.15) < 0.5) & (np.abs(z - 11.15) < 0.5) & (np.abs(C[:, 0]) < 8.2)
        return rail, treillis
    return V, F, verite


def jouer(nom, P, pl):
    V, F, _ = S.SL.construire(nom, 0.005, 0)
    V, F, _ = elements_fins(nom, V, F)
    L = S.Lieu(V, F, points_par_m2=DENSITE)
    L.plan(pl["centre"], pl["z_sol"], pl["coursives"], math.radians(pl["origine"]), pl["plafond"])
    for passe in ("terrain", "escaliers", "coursives", "charpente"):
        for c, f in P[passe]:
            L.photo(c, f)
    return L


def bilan(L, fin, relief, ex):
    ok0 = L.etat_ok()
    ok1 = etat_vig(L, ex)
    r = fin | relief
    return dict(lieu_regle_0_8_pct=round(100 * ok0.mean(), 1), lieu_regle_0_9_pct=round(100 * ok1.mean(), 1),
                a_risque_regle_0_8_pct=round(100 * ok0[r].mean(), 1) if r.any() else None,
                a_risque_regle_0_9_pct=round(100 * ok1[r].mean(), 1) if r.any() else None)


def main(nom, completer=False, out=None):
    prot, pl = {"arene": S.protocole_arene, "zenith": S.protocole_zenith}[nom]()
    res = dict(lieu=nom)
    L = jouer(nom, prot, pl)
    fin, relief = risques(L)
    ex = exigences(L, fin, relief)
    par_zone = {}
    for z in sorted(set(L.zone)):
        m = L.zone == z
        if m.sum() >= 30:
            par_zone[z] = dict(cubes=int(m.sum()), relief=int((relief & m).sum()), fin=int((fin & m).sum()))
    res["risques"] = dict(cubes=int(L.n), relief=int(relief.sum()), fin=int(fin.sum()),
                          relief_par_partie={p: int((relief & (L.part == p)).sum()) for p in ("murs", "volumes")},
                          par_zone=par_zone)
    print(f"{nom} : {L.n} cubes ; relief {relief.sum()} (murs {res['risques']['relief_par_partie']['murs']}, "
          f"volumes {res['risques']['relief_par_partie']['volumes']}), éléments fins {fin.sum()}")
    _, _, verite = elements_fins(nom, np.zeros((0, 3)), np.zeros((0, 3), int))
    if verite:
        rail, treillis = verite(L.C)
        res["risques"]["verite_fins"] = dict(
            garde_corps=[int((fin & rail).sum()), int(rail.sum())],
            treillis_fin=[int((fin & treillis).sum()), int(treillis.sum())],
            treillis_relief=[int((relief & treillis).sum()), int(treillis.sum())],
            fins_ailleurs=int((fin & ~rail & ~treillis).sum()))
        v = res["risques"]["verite_fins"]
        print(f"   garde-corps reconnu fin : {v['garde_corps'][0]}/{v['garde_corps'][1]} cubes ; pont treillis : "
              f"fin {v['treillis_fin'][0]}, relief {v['treillis_relief'][0]} sur {v['treillis_fin'][1]} ; "
              f"fausses alertes « fin » ailleurs : {v['fins_ailleurs']}")
    b = bilan(L, fin, relief, ex)
    res["protocole_complet"] = dict(photos=len(L.seen), **b, raccords=raccords(L, L.seen))
    rc = res["protocole_complet"]["raccords"]
    print(f"protocole complet ({len(L.seen)} photos) : lieu {b['lieu_regle_0_8_pct']} % (règle 0.8) → "
          f"{b['lieu_regle_0_9_pct']} % (0.9) ; cubes à risque {b['a_risque_regle_0_8_pct']} → {b['a_risque_regle_0_9_pct']} %")
    print(f"   raccords : {rc['zones']} zones, {rc['paires_voisines']} paires voisines, {len(rc['faibles'])} faibles, "
          f"{len(rc['isolees'])} zones isolées")
    for a, bb, n in rc["faibles"][:8]:
        print(f"     faible : {a} ↔ {bb} ({n} photos)")
    Ld = jouer(nom, degrade(nom, prot), pl)
    rd = raccords(Ld, Ld.seen)
    res["protocole_degrade"] = dict(photos=len(Ld.seen), raccords=rd)
    print(f"protocole dégradé ({len(Ld.seen)} photos, sans escaliers, coursive d'un côté) : "
          f"{len(rd['faibles'])} raccords faibles, {len(rd['isolees'])} zones isolées")
    for a, bb, n in rd["faibles"][:12]:
        print(f"     faible : {a} ↔ {bb} ({n} photos)")
    for z in rd["isolees"][:12]:
        print(f"     isolée : {z}")
    if completer:
        for regle in ("0.8", "0.9"):
            Lc = jouer(nom, prot, pl)
            if regle == "0.9":
                fc, rcf = risques(Lc)
                exc = exigences(Lc, fc, rcf)
                Lc.etat_ok = lambda Lc=Lc, exc=exc: etat_vig(Lc, exc)
            n = S.completer(Lc)
            ok = Lc.etat_ok()
            res[f"completer_{regle}"] = dict(photos_guidees=n, photos_total=len(Lc.seen), lieu_pct=round(100 * ok.mean(), 1))
            print(f"compléter, règle {regle} : {n} photos guidées ({len(Lc.seen)} au total), lieu {100 * ok.mean():.1f} %")
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, ensure_ascii=False)
    return res


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    main(a[0], "--completer" in sys.argv, a[1] if len(a) > 1 else None)
