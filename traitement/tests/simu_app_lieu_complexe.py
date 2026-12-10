"""Ce que l'app iPhone 0.8.0 afficherait sur une arène ou un Zénith, protocole suivi.

    python tests/simu_app_lieu_complexe.py arene|zenith [sortie.json]

Reprend les règles de l'app (VenueCoverage.swift, VenueLayout.swift, ARCaptureController.swift)
sur les lieux de synthèse de tests/synth_lieux_complexes.py, sans photo : cubes de 25 cm où
« l'AR a vu de la matière » (points tirés sur la surface), normale locale de chaque cube
(ses points, plus petite valeur propre), murs du pourtour (le plus loin du centre par
tranche de 5° et 1 m de haut, et vertical), zones (terrain, blocs × niveaux, charpente),
puis les photos des passes du protocole « lieu complexe » (Terrain, Escaliers, Coursives,
Charpente) avec la couverture de l'app : profondeur grossière 64 × 48 pour les cubes cachés,
≤ 8 mm/px, angle ≤ 60° sur les surfaces planes, 2 vues écartées de 10°, précision attendue
≤ 2 cm. Affiche, après chaque passe, la part modélisée de chaque zone et les cases de bloc
de la passe. Simplifications : la matière est connue d'avance (l'AR la découvre en marchant),
toutes les surfaces ont du détail (pas de « bleu »), pas de LiDAR.
Repère : celui du lieu de synthèse (X en travers, Y en profondeur, Z haut) ; l'app est en
Y haut, les formules sont les mêmes.
"""
import json
import math
import os
import sys

import numpy as np

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
import synth_lieux_complexes as SL  # noqa: E402

with open(os.path.join(os.path.dirname(os.path.dirname(ICI)), "Resources", "capture_defaults.json"),
          encoding="utf-8") as f:
    REG = json.load(f)
CV, MO, LC = REG["couverture"], REG["modele"], REG["lieu_complexe"]
VOX = MO["voxel_m"]
DIST_MAX = MO["distance_max_m"]
GSD_MAX = CV["lieu_mm_par_px_max"]
PARA_MIN = CV["lieu_parallaxe_min_deg"]
VUES_MIN = CV["lieu_vues_min"]
COS_INC = math.cos(math.radians(CV["lieu_angle_max_deg"]))
MARGE = CV["marge_image"]
CIBLE_MM = MO["precision_cible_mm"]
SIGMA_PX = MO["precision_px"]
STEREO_W = MO["stereo_largeur_px"]
# photo pleine résolution de l'iPhone (capteur 4:3, grand-angle)
IW, IH, FX = 4032, 3024, 3000.0
ZW, ZH = MO["profondeur_largeur_px"], MO["profondeur_largeur_px"] * 3 // 4
OEIL = REG["passes"]["hauteur_oeil_m"]


# ---------------------------------------------------------------------------
# Cubes, normales, pourtour, zones
# ---------------------------------------------------------------------------

class Lieu:
    def __init__(self, V, F, points_par_m2=40, graine=0):
        rng = np.random.default_rng(graine)
        a = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1) / 2
        n = int(a.sum() * points_par_m2)
        fi = rng.choice(len(F), n, p=a / a.sum())
        r1, r2 = rng.random(n), rng.random(n)
        s = np.sqrt(r1)
        P = (V[F[fi]] * np.stack([1 - s, s * (1 - r2), s * r2], 1)[:, :, None]).sum(1)
        P += rng.normal(0, 0.01, P.shape)    # bruit des points AR
        k = np.floor(P / VOX).astype(np.int64)
        u, inv, cnt = np.unique(k, axis=0, return_inverse=True, return_counts=True)
        inv = inv.reshape(-1)
        keep = cnt >= MO["points_min"]
        self.C = (u[keep] + 0.5) * VOX
        idx = np.full(len(u), -1)
        idx[keep] = np.arange(keep.sum())
        # normale locale : moments des points du cube (comme VenueVoxel.fittedNormal)
        d = P - (k + 0.5) * VOX
        m1 = np.stack([np.bincount(inv, d[:, i], len(u)) for i in range(3)], 1)
        m2 = np.stack([np.bincount(inv, d[:, i] * d[:, j], len(u)) for i in range(3) for j in range(3)], 1)
        nn = cnt[:, None].astype(float)
        mean = m1 / nn
        cov = (m2 / nn).reshape(-1, 3, 3) - mean[:, :, None] * mean[:, None, :]
        w, vec = np.linalg.eigh(cov[keep])
        ok = (cnt[keep] >= LC["normales_points_min"]) & (w[:, 1] > 1e-4) & \
            (np.maximum(w[:, 0], 0) <= LC["normales_planeite_max"] * w[:, 1])
        self.N = np.where(ok[:, None], vec[:, :, 0], np.nan)
        self.n = len(self.C)
        self.cnt = cnt[keep]                 # points AR par cube (points de vigilance, app 0.9.0)
        self.W = w                           # valeurs propres des points du cube (croissantes)
        self.gsd = np.full(self.n, np.inf)   # meilleure résolution vue (mm/px)
        self.seen = []                       # cubes vus par chaque photo (raccords)
        # état de la couverture
        self.views = np.zeros(self.n, int)
        self.dirs = np.zeros((self.n, 4, 3))
        self.ndir = np.zeros(self.n, int)
        self.dists = np.zeros((self.n, 4))
        self.para = np.zeros(self.n)
        self.sigma = np.full(self.n, np.inf)

    # -- plan du lieu (VenueLayout) --
    def plan(self, centre, z_sol, coursives, origine_az=0.0, plafond=None):
        self.centre = np.asarray(centre, float)
        self.z_sol = z_sol
        self.coursives = sorted(coursives)
        self.origine = origine_az
        self.plafond = plafond
        C = self.C
        part = np.full(self.n, "volumes", object)
        r = np.linalg.norm(C[:, :2] - self.centre, axis=1)
        az = self.azimut(C)
        w = math.radians(LC["enveloppe_secteur_deg"])
        ek = np.stack([np.floor((az + np.pi) / w), np.floor(C[:, 2])], 1).astype(np.int64)
        hors = (C[:, 2] >= z_sol + 0.3) & ((plafond is None) | (C[:, 2] <= (plafond or 0) - 0.4))
        cles, inv = np.unique(ek, axis=0, return_inverse=True)
        rmax = np.zeros(len(cles))
        np.maximum.at(rmax, inv.reshape(-1)[hors], r[hors])
        rm = rmax[inv.reshape(-1)]
        vert = np.abs(self.N[:, 2]) < 0.35
        sans_n = np.isnan(self.N[:, 0])
        env = hors & (r >= rm - LC["enveloppe_marge_m"]) & (r > 2) & (vert | (sans_n & (r >= rm - VOX)))
        part[env] = "murs"
        part[C[:, 2] < z_sol + 0.3] = "sol"
        if plafond is not None:
            part[C[:, 2] > plafond - 0.4] = "plafond"
        self.part = part
        # zones
        ch = (plafond - LC["charpente_epaisseur_m"]) if plafond is not None else \
            ((self.coursives[-1] + LC["charpente_au_dessus_coursive_m"]) if self.coursives else None)
        zone = np.empty(self.n, object)
        sect = self.secteur(C)
        niv = np.array([sum(c[2] >= y - 0.2 for y in self.coursives) for c in C])
        for i in range(self.n):
            if part[i] == "sol":
                zone[i] = "Terrain"
            elif part[i] == "plafond" or (part[i] != "murs" and ch is not None and C[i, 2] >= ch):
                zone[i] = "Charpente et plafond"
            else:
                zone[i] = f"Bloc {sect[i] + 1}" + (f" · niveau {niv[i] + 1}" if self.coursives else "")
        self.zone = zone

    def azimut(self, P):
        return np.arctan2(P[:, 0] - self.centre[0], (P[:, 1] - self.centre[1]))

    def secteur(self, P):
        n = LC["secteurs"]
        w = 2 * np.pi / n
        a = np.mod(self.azimut(P) - self.origine + w / 2, 2 * np.pi)
        return np.minimum(n - 1, (a / w).astype(int))

    def normale_surface(self):
        """Normale utilisée pour l'angle de visée (surfaceNormal, lieu complexe)."""
        N = self.N.copy()
        N[self.part == "sol"] = [0, 0, 1]
        N[self.part == "plafond"] = [0, 0, -1]
        return N

    # -- photos --
    def photo(self, c, f):
        c = np.asarray(c, float)
        f = np.asarray(f, float) / np.linalg.norm(f)
        r = np.cross(f, [0, 0, 1.0])
        r /= np.linalg.norm(r)
        u = np.cross(r, f)
        d = self.C - c
        z = d @ f
        x, y = d @ r, d @ u
        ok = z > 0.1
        zz = np.where(ok, z, 1)
        uu = FX * x / zz + IW / 2
        vv = -FX * y / zz + IH / 2
        dist = np.linalg.norm(d, axis=1)
        ok &= (uu >= IW * MARGE) & (uu <= IW * (1 - MARGE)) & (vv >= IH * MARGE) & (vv <= IH * (1 - MARGE))
        ok &= dist <= DIST_MAX
        # profondeur grossière (z-buffer des cubes connus)
        zb = np.full(ZW * ZH, np.inf)
        cand = ok | ((z > 0.1) & (z < DIST_MAX * 1.5))
        ui = (uu / IW * ZW).astype(int)
        vi = (vv / IH * ZH).astype(int)
        rad = np.minimum(3, (FX * VOX / 2 / zz / IW * ZW).astype(int))
        for dx in range(-3, 4):
            for dy in range(-3, 4):
                m = cand & (abs(dx) <= rad) & (abs(dy) <= rad)
                a, b = ui[m] + dx, vi[m] + dy
                mm = (a >= 0) & (b >= 0) & (a < ZW) & (b < ZH)
                np.minimum.at(zb, b[mm] * ZW + a[mm], z[m][mm])
        zi = np.clip(ui, 0, ZW - 1) + np.clip(vi, 0, ZH - 1) * ZW
        cache = ok & (z > zb[zi] + 1.5 * VOX + 0.03 * z)
        vu = ok & ~cache
        idx = np.nonzero(vu)[0]
        self.views[idx] += 1
        gsd = dist[idx] / FX * 1000
        np.minimum.at(self.gsd, idx, gsd)
        self.seen.append(idx)
        dirc = (c - self.C[idx]) / dist[idx][:, None]
        N = self.normale_surface()[idx]
        has_n = ~np.isnan(N[:, 0])
        frontal = ~has_n | (np.abs(np.nansum(dirc * np.nan_to_num(N), 1)) >= COS_INC)
        bon = (gsd <= GSD_MAX) & frontal
        idx, dirc, dd = idx[bon], dirc[bon], dist[idx][bon]
        focal = FX * STEREO_W / IW
        for slot in range(4):
            has = self.ndir[idx] > slot
            e = self.dirs[idx, slot]
            cosv = np.clip((e * dirc).sum(1), -1, 1)
            ang = np.degrees(np.arccos(cosv))
            sel = has
            self.para[idx[sel]] = np.maximum(self.para[idx[sel]], ang[sel])
            sinv = np.sqrt(np.maximum(0, 1 - cosv * cosv))
            rr = np.maximum(dd, self.dists[idx, slot])
            sg = rr * SIGMA_PX / focal / np.maximum(sinv, 1e-6) * 1000
            s2 = has & (ang > 1)
            self.sigma[idx[s2]] = np.minimum(self.sigma[idx[s2]], sg[s2])
        add = self.ndir[idx] < 4
        ia = idx[add]
        self.dirs[ia, self.ndir[ia]] = dirc[add]
        self.dists[ia, self.ndir[ia]] = dd[add]
        self.ndir[ia] += 1

    def etat_ok(self):
        return (self.ndir >= VUES_MIN) & (self.para >= PARA_MIN) & (self.sigma <= CIBLE_MM)

    def bilan(self):
        ok = self.etat_ok()
        out = {}
        for z in sorted(set(self.zone), key=lambda s: (s[0] != "T", s)):
            m = self.zone == z
            if m.sum() >= LC["zone_cubes_min"]:
                out[z] = [round(100 * ok[m].mean()), int(m.sum())]
        return round(100 * ok.mean(), 1), out


# ---------------------------------------------------------------------------
# Protocoles
# ---------------------------------------------------------------------------

def visee(az_deg, pitch_deg):
    """Direction : azimut depuis +Y vers +X (comme l'app, sens horaire vu de dessus), élévation."""
    a, p = math.radians(az_deg), math.radians(pitch_deg)
    return np.array([math.sin(a) * math.cos(p), math.cos(a) * math.cos(p), math.sin(p)])


def az_de(v):
    return math.degrees(math.atan2(v[0], v[1]))


def protocole_arene():
    yc = 23.0
    P = {"terrain": [], "escaliers": [], "coursives": [], "charpente": []}
    # tour du terrain en crabe, face aux tribunes, deux visées
    for pitch in (5, 25):
        for x, y, out in ([(8.7, y, (1, 0)) for y in np.arange(8.7, 37.4, 0.6)]
                          + [(x, 37.3, (0, 1)) for x in np.arange(8.7, -8.8, -0.6)]
                          + [(-8.7, y, (-1, 0)) for y in np.arange(37.3, 8.6, -0.6)]
                          + [(x, 8.7, (0, -1)) for x in np.arange(-8.7, 8.8, 0.6)]):
            P["terrain"].append(((x, y, OEIL), visee(az_de(out), pitch)))
    # terrain lui-même : trois lignes en crabe en visant le sol (conseil de la zone Terrain)
    for x in (-6.0, -2.0, 2.0, 6.0):    # allers-retours tous les 4 m, visée à 45° vers le sol
        for y in np.arange(9.5, 36.6, 0.6):
            P["terrain"].append(((x, y, OEIL), visee(90 if x <= 0 else -90, -45)))
    # escaliers : trois escaliers par côté jusqu'en haut, et allées des virages (x ≈ 0)
    for sens, yy in [(1, yc - 10.0), (1, yc - 4.1), (1, yc + 10.0), (-1, yc - 10.0), (-1, yc - 4.1), (-1, yc + 10.0)]:
        for k in range(0, 13):
            t = 0.4 + k * 0.8 if k < 6 else 4.8 + 2.5 + (k - 6) * 0.8
            x = sens * (9.5 + t) if k < 6 else sens * (16.8 + (k - 6) * 0.8 + 0.4)
            z = (1.0 + 0.4 * k if k < 6 else 4.0 + 0.45 * (k - 6)) if k != 12 else 6.7
            y = yy
            if k % 2 == 0:
                for az in (0, 180):
                    P["escaliers"].append(((x, y, z + OEIL), visee(az, -10)))
            P["escaliers"].append(((x, y, z + OEIL), visee(az_de((sens, 0)), 10)))
    for sens in (1, -1):
        for k in range(6):
            y = yc + sens * (15.0 + 0.4 + 0.8 * k)
            z = 1.0 + 0.4 * k
            if k % 2 == 0:
                for az in (90, -90):
                    P["escaliers"].append(((0.0, y, z + OEIL), visee(az, -10)))
            P["escaliers"].append(((0.0, y, z + OEIL), visee(az_de((0, sens)), 10)))
    # coursives (latérales, à 3,4 m) : face à la salle, puis face au fond
    for sens in (1, -1):
        for y in np.arange(9.0, 37.1, 0.6):
            P["coursives"].append(((sens * 15.5, y, 3.4 + OEIL), visee(az_de((-sens, 0)), -15)))
        for y in np.arange(9.0, 37.1, 1.2):
            P["coursives"].append(((sens * 15.5, y, 3.4 + OEIL), visee(az_de((sens, 0)), 15)))
    # charpente : depuis le haut des tribunes hautes, vers le haut et le centre
    for sens in (1, -1):
        for y in np.arange(6.0, 40.1, 1.0):
            for p in (40, 65):
                P["charpente"].append(((sens * 21.2, y, 6.25 + OEIL), visee(az_de((-sens, 0)), p)))
    return P, dict(centre=(0.0, yc), z_sol=0.0, coursives=[3.4], origine=0.0, plafond=None)


def protocole_zenith():
    O = np.array([0.0, 8.0])
    P = {"terrain": [], "escaliers": [], "coursives": [], "charpente": []}

    def pol(r, a_deg, z):
        a = math.radians(a_deg)
        return (O[0] + r * math.sin(a), O[1] + r * math.cos(a), z)

    for pitch in (5, 25):
        for a in np.arange(-62, 62.1, 2.5):
            P["terrain"].append((pol(13.2, a, OEIL), visee(a, pitch)))
    for r in (6.0, 10.0):          # la fosse elle-même, visée vers le sol
        for a in np.arange(-60, 60.1, 4.0):
            P["terrain"].append((pol(r, a, OEIL), visee(a + 90, -45)))
    for a0 in (-50, -25, 0, 25, 50):     # cinq escaliers radiaux
        for k in range(20):
            r, z = 14.45 + 0.9 * k, 0.6 + 0.45 * k
            if k % 2 == 0:
                for d in (-90, 90):
                    P["escaliers"].append((pol(r, a0, z + OEIL), visee(a0 + d, -10)))
            P["escaliers"].append((pol(r, a0, z + OEIL), visee(a0, 10)))
    for a in np.arange(-62, 62.1, 1.2):
        P["coursives"].append((pol(32.6, a, 9.15 + OEIL), visee(a + 180, -15)))
    for a in np.arange(-62, 62.1, 2.4):
        P["coursives"].append((pol(32.6, a, 9.15 + OEIL), visee(a, 15)))
    for a in np.arange(-60, 60.1, 2.0):
        for p in (40, 65):
            P["charpente"].append((pol(32.0, a, 9.15 + OEIL), visee(a + 180, p)))
    # « Centre ici » au milieu de la fosse, bloc 1 vers le fond de la salle
    return P, dict(centre=(0.0, 16.0), z_sol=0.0, coursives=[9.15], origine=0.0, plafond=16.0)


def completer(L, objectif=0.90, max_photos=1500, pas=1.5, recul=7.0):
    """Passe « Compléter » simulée : l'opérateur suit la flèche vers la zone la plus en retard
    (zone choisie comme dans complexAdvice), se place à quelques mètres du groupe de cubes à
    compléter, côté salle, et fait des pas de côté en le visant. Une photo n'est gardée que si
    elle apporte au moins gain_min_voxels cubes (règle de l'app)."""
    n = 0
    essais = set()
    gmin = MO["gain_min_voxels"]
    while n < max_photos:
        ok = L.etat_ok()
        if ok.mean() >= objectif:
            break
        zones = [(ok[L.zone == z].mean(), z) for z in set(L.zone) if (L.zone == z).sum() >= 30]
        retard = sorted(x for x in zones if x[0] < objectif)
        cible = None
        for _, z in retard:
            m = (L.zone == z) & ~ok
            b = np.floor(L.C[m] / 2.0).astype(np.int64)
            u, inv, cnt = np.unique(b, axis=0, return_inverse=True, return_counts=True)
            for j in np.argsort(-cnt):
                if cnt[j] < 3:
                    break
                if (z, tuple(u[j])) in essais:
                    continue
                essais.add((z, tuple(u[j])))
                cible = L.C[m][inv.reshape(-1) == j].mean(0)
                break
            if cible is not None:
                break
        if cible is None:
            break
        vers = L.centre - cible[:2]
        vers = vers / max(np.linalg.norm(vers), 1e-6)
        zc = L.zone[np.argmin(np.linalg.norm(L.C - cible, axis=1))]
        if zc == "Charpente et plafond":
            base = np.array([cible[0], cible[1], max(L.z_sol + OEIL, cible[2] - recul)])
        elif zc == "Terrain":      # sol : debout à côté, visée à 45° vers le bas
            base = np.array([cible[0] + vers[0] * 1.8, cible[1] + vers[1] * 1.8, L.z_sol + OEIL])
        else:
            base = np.array([cible[0] + vers[0] * recul, cible[1] + vers[1] * recul, max(L.z_sol + OEIL, cible[2] + 1.0)])
        lat = np.array([-vers[1], vers[0], 0.0])
        for k in (-2, -1, 0, 1, 2):
            c = base + lat * k * pas
            avant = L.etat_ok().sum(), (L.ndir >= 1).sum()
            sauve = (L.views.copy(), L.dirs.copy(), L.ndir.copy(), L.dists.copy(), L.para.copy(), L.sigma.copy())
            L.photo(c, cible - c)
            gain = (L.etat_ok().sum() - avant[0]) * 2 + ((L.ndir >= 1).sum() - avant[1])
            if gain < gmin:
                L.views, L.dirs, L.ndir, L.dists, L.para, L.sigma = sauve
            else:
                n += 1
    return n


def cases(L, passe, shots):
    """Cases de bloc de la passe, comme computeRingRows()."""
    n = LC["secteurs"]
    actifs = sorted({int(z.split()[1]) - 1 for z in set(L.zone) if z.startswith("Bloc")
                     and (L.zone == z).sum() >= LC["zone_cubes_min"]})
    fait = set()
    for c, f in shots:
        c = np.asarray(c)
        rad = c[:2] - L.centre
        if np.linalg.norm(rad) < 0.3:
            continue
        rad /= np.linalg.norm(rad)
        fh = f[:2] / max(np.linalg.norm(f[:2]), 1e-6)
        pitch = math.degrees(math.asin(f[2]))
        s = int(L.secteur(c[None])[0])
        if passe == "terrain" and rad @ fh < LC["face_cos_min"]:
            continue
        if passe == "charpente" and pitch < LC["charpente_visee_min_deg"]:
            continue
        fait.add(s)
    return f"{len(fait & set(actifs))}/{len(actifs)} blocs ({n} secteurs)"


def tours_conseilles(L):
    """Niveaux des tours (passe Tours), comme computeRingRows() : bas des gradins, coursives,
    et tours conseillés tant que l'écart dépasse tours_ecart_max_m."""
    ecart = max(2.0, LC["tours_ecart_max_m"])
    niveaux = [(0.0, False)]
    for h in sorted(y - L.z_sol for y in L.coursives if y - L.z_sol > LC["coursive_hauteur_min_m"]):
        last = niveaux[-1][0]
        k = int((h - last) / ecart)
        if k >= 1 and h - last > ecart:
            niveaux += [(last + (h - last) * j / (k + 1), True) for j in range(1, k + 1)]
        niveaux.append((h, False))
    gradins = np.array([z.startswith("Bloc") for z in L.zone]) & ~np.isin(L.part, ["murs", "plafond"])
    haut = float(np.percentile(L.C[gradins, 2], 95)) - L.z_sol if gradins.sum() >= 30 else None
    if haut is not None:
        while haut - niveaux[-1][0] > ecart:
            niveaux.append((niveaux[-1][0] + ecart, True))
    return niveaux, haut


def main(nom, out=None):
    V, F, ver = SL.construire(nom, 0.005, 0)
    L = Lieu(V, F)
    prot, pl = {"arene": protocole_arene, "zenith": protocole_zenith}[nom]()
    L.plan(pl["centre"], pl["z_sol"], pl["coursives"], math.radians(pl["origine"]), pl["plafond"])
    murs = L.part == "murs"
    res = dict(lieu=nom, cubes=int(L.n), murs_cubes=int(murs.sum()),
               murs_avec_normale_pct=round(100 * float((~np.isnan(L.N[murs, 0])).mean()), 1), passes={})
    print(f"{nom} : {L.n} cubes, {murs.sum()} cubes de murs (pourtour)")
    niv, haut = tours_conseilles(L)
    res["tours"] = dict(haut_tribunes_m=round(haut, 2) if haut else None,
                        niveaux=[dict(h_m=round(h, 2), conseille=c) for h, c in niv])
    print(f"tours : {len(niv)} conseillés (tribunes ≈ {haut:.1f} m) : "
          + ", ".join(f"+{h:.1f} m" + (" (conseillé)" if c else "") for h, c in niv))
    total = 0
    for passe in ("terrain", "escaliers", "coursives", "charpente"):
        for c, f in prot[passe]:
            L.photo(c, f)
        total += len(prot[passe])
        g, z = L.bilan()
        res["passes"][passe] = dict(photos=len(prot[passe]), photos_cumul=total, lieu_pct=g, zones=z,
                                    cases=cases(L, passe, prot[passe]))
        print(f"après {passe:9s} ({total:4d} photos) : lieu {g:5.1f} %  · cases {res['passes'][passe]['cases']}")
        print("   " + ", ".join(f"{k} {v[0]} %" for k, v in z.items()))
    n = completer(L)
    g, z = L.bilan()
    res["passes"]["completer"] = dict(photos=n, photos_cumul=total + n, lieu_pct=g, zones=z)
    print(f"après compléter ({total + n:4d} photos, dont {n} guidées par zone) : lieu {g:5.1f} %")
    print("   " + ", ".join(f"{k} {v[0]} %" for k, v in z.items()))
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, ensure_ascii=False)
    return res


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
