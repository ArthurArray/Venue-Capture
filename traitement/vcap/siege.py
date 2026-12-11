"""Siège modèle (vcap ≥ 0.12.0) : un siège scanné de près, dupliqué sur tous les rangs.

Dans une arène, des milliers de sièges identiques : les reconstruire un par un depuis des
photos prises de loin donne des formes molles et un motif répété qui trompe la
photogrammétrie. Avec l'app (≥ 0.10.0), on photographie UN siège de très près (passe
« Siège modèle », tours à 3 hauteurs, à moins d'1,3 m) et on note l'entraxe au télémètre.
Le traitement :

1. densifie la zone du siège modèle plus finement que le reste du lieu (dense.py) ;
2. trouve, sur chaque bloc de gradins du modèle propre, la bande des sièges, l'entraxe
   (périodicité le long des rangs, ou cote « Entraxe » prise au télémètre) et la position
   des sièges rang par rang (décalage d'un rang à l'autre, allées, places vides) ;
3. découpe le siège modèle (entre deux demi-entraxes, au-dessus de son rang) et le
   maille finement ;
4. le duplique sur chaque place : instances (glb : un seul maillage, un nœud par place ;
   sieges.json : position et rotation de chaque place pour Blender et Depence) et, dans
   l'OBJ, une version allégée par bloc.

Repère local du siège : origine au nez de son rang (bord avant de la marche), au milieu de
la place ; X le long du rang, Y vers le fond du rang (le dossier), Z vers le haut. Dans le
repère salle, une place est (origine, rotation autour de Z).
"""
import math

import numpy as np

from .propre import coord_bloc, dans_bloc


def _log(*a):
    from .propre import _log as lg
    lg(*a)


# ---------------------------------------------------------------------------
# Profils de densité le long des rangs
# ---------------------------------------------------------------------------

def profils(b, P, pc):
    """Nombre de points de la bande des sièges (au-dessus de chaque rang) par tranche de s.
    Renvoie (profils (rangs × tranches), profils du dessus des marches, s0, pas, masque des allées).
    Le dessus des marches distingue une place vide (marche vue, rien au-dessus) d'une place
    jamais photographiée (ni marche ni siège : le siège est supposé présent)."""
    pas = pc["sieges_pas_m"]
    t, s = coord_bloc(b, P[:, :2])
    em = b["emprise"]
    s0, s1 = em["s"][0] - 0.1, em["s"][1] + 0.1
    nb = int(math.ceil((s1 - s0) / pas)) + 1
    hmin, hmax = pc["sieges_hauteur_min_m"], pc["gradins_sieges_max_m"]
    out = np.zeros((len(b["rangs"]), nb))
    dessus = np.zeros_like(out)
    brut = []
    hors = np.zeros(len(s), bool)
    for a in b["allees"]:
        hors |= (s > a["s"][0]) & (s < a["s"][1])
    for i, r in enumerate(b["rangs"]):
        h = P[:, 2] - r["z"]
        dans = (t > r["t"][0] + 0.02) & (t < r["t"][1] - 0.02)
        ms = dans & (h > hmin) & (h < hmax) & ~hors
        brut.append(s[ms])
        for prof_, m in ((out, ms), (dessus, dans & (np.abs(h) < 0.03))):
            if m.any():
                q = np.clip(((s[m] - s0) / pas).astype(int), 0, nb - 1)
                prof_[i] = np.bincount(q, minlength=nb)
    sc = s0 + (np.arange(nb) + 0.5) * pas
    alle = np.zeros(nb, bool)
    for a in b["allees"]:
        alle |= (sc > a["s"][0]) & (sc < a["s"][1])
    out[:, alle] = 0
    return out, dessus, s0, pas, alle, brut


def affiner_entraxe(brut, e0, pc, marge=0.01):
    """Entraxe affiné sur les points eux-mêmes : puissance du peigne de pas e (harmoniques 1 à 3)
    sommée sur les rangs, maximale au vrai entraxe ; le pic est d'autant plus fin que les rangs
    sont longs (0,1 mm sur 20 m)."""
    rangs = [x for x in brut if len(x) >= 30]
    if not rangs:
        return e0
    rng = np.random.default_rng(0)
    nmax = 20000 if marge <= 0.01 else 6000
    rangs = [x if len(x) <= nmax else rng.choice(x, nmax, replace=False) for x in rangs]

    def puissance(e):
        p = 0.0
        for x in rangs:
            for h in (1, 2, 3):
                z = np.exp(2j * np.pi * h * x / e).sum()
                p += (z * np.conj(z)).real / len(x)
        return p

    lo, hi = e0 - marge, e0 + marge
    for pas in (max(0.0005, marge / 60), 0.00005):
        E = np.arange(lo, hi + pas / 2, pas)
        pw = np.array([puissance(e) for e in E])
        k = int(np.argmax(pw))
        e0 = float(E[k])
        lo, hi = e0 - 2 * pas, e0 + 2 * pas
    return e0


def _centre(d, fen):
    """Profil d sans sa tendance (moyenne glissante de largeur fen tranches), sur l'étendue vue."""
    nz = np.nonzero(d)[0]
    x = np.zeros_like(d)
    if len(nz) < 3:
        return x
    a, b = nz[0], nz[-1] + 1
    seg = d[a:b].astype(float)
    k = max(3, int(fen) | 1)
    pad = np.pad(seg, k // 2, mode="edge")
    moy = np.convolve(pad, np.ones(k) / k, mode="valid")
    x[a:b] = seg - moy
    return x


def entraxe(prof, pas, pc):
    """Entraxe (m) des sièges : pic d'autocorrélation des profils des rangs, affiné sur les
    multiples (10 entraxes ≈ 5 m : précision au mm). Renvoie (entraxe, force) ou (None, force)."""
    lo = int(pc["sieges_entraxe_min_m"] / pas)
    hi = int(pc["sieges_entraxe_max_m"] / pas) + 1
    lmax = prof.shape[1] - 1
    n2 = 1 << int(math.ceil(math.log2(2 * prof.shape[1])))
    ac = np.zeros(lmax + 1)
    for d in prof:
        if d.sum() < 30:
            continue
        x = _centre(d, 2.5 * hi)
        X = np.fft.rfft(x, n2)
        ac += np.fft.irfft(X * np.conj(X), n2)[:lmax + 1]
    if ac[0] <= 0 or hi + 1 > lmax:
        return None, 0.0
    r = ac / ac[0]
    pics = [L for L in range(max(lo, 1), hi) if r[L] >= r[L - 1] and r[L] >= r[L + 1]]
    if not pics:
        return None, 0.0
    best = max(r[L] for L in pics)
    if best < pc["sieges_periodicite_min"]:
        return None, float(best)
    L = min(L for L in pics if r[L] >= 0.8 * best)

    def fin(L):
        a, b_, c = r[L - 1], r[L], r[L + 1]
        den = a - 2 * b_ + c
        return L + (0.5 * (a - c) / den if den < 0 else 0.0)

    e = fin(L) * pas
    # affinage sur les multiples : le pic de 10 entraxes situe l'entraxe à 1/10 près (tant que
    # l'autocorrélation reste nette : rangs assez longs)
    num = den = 0.0
    for k in range(1, int(lmax * pas / e)):
        c = int(round(k * e / pas))
        w = max(2, int(round(0.15 * e / pas)))
        if c + w + 1 > lmax:
            break
        seg = r[c - w:c + w + 1]
        Lk = c - w + int(np.argmax(seg))
        if not (1 <= Lk < lmax) or r[Lk] < 0.5 * best * (1 - k * e / (lmax * pas)):
            break
        num += fin(Lk) * pas * k
        den += k * k
    if den > 0:
        e = num / den
    return float(e), float(best)


def plier(d, s0, pas, e, nf):
    """Profil replié modulo l'entraxe : nf tranches de phase (0 à e)."""
    sc = s0 + (np.arange(len(d)) + 0.5) * pas
    ph = np.floor((sc % e) / e * nf).astype(int) % nf
    return np.bincount(ph, d, nf)


def axe_symetrie(f, phase_graine, e):
    """Phase (m, modulo e) de l'axe de symétrie du profil replié le plus proche de la graine :
    milieu d'une place (et non milieu d'un intervalle entre deux places)."""
    nf = len(f)
    g = f - f.mean()
    cand = []
    for j in range(nf):
        # axe sur la tranche j, puis entre j et j+1
        sc1 = sum(g[(j + i) % nf] * g[(j - i) % nf] for i in range(1, nf // 2))
        sc2 = sum(g[(j + 1 + i) % nf] * g[(j - i) % nf] for i in range(nf // 2))
        cand.append(((j + 0.5) * e / nf, sc1))
        cand.append(((j + 1) * e / nf % e, sc2))
    sc = np.array([c[1] for c in cand])
    top = sc.max()
    if top <= 0:
        return phase_graine % e
    # les deux axes (place, intervalle) ont presque le même score : garder ceux à 70 % du
    # meilleur, et prendre le plus proche de la graine (touchée sur le siège)
    bons = [c[0] for c in cand if c[1] >= 0.7 * top]

    def dist(p):
        d_ = abs((p - phase_graine) % e)
        return min(d_, e - d_)

    return float(min(bons, key=dist))


def decalage(f, f0):
    """Décalage circulaire (tranches) qui superpose le profil replié f au modèle f0."""
    nf = len(f0)
    a, b = f - f.mean(), f0 - f0.mean()
    sc = [float((np.roll(a, -k) * b).sum()) for k in range(nf)]
    return int(np.argmax(sc)), max(sc) / max(1e-9, math.sqrt((a * a).sum() * (b * b).sum()))


# ---------------------------------------------------------------------------
# Maillage du siège modèle
# ---------------------------------------------------------------------------

def vers_local(Q, u, v, origine_t, centre_s, z_rang):
    """Repère salle -> repère du siège (X le long du rang, Y vers le fond, Z haut)."""
    t, s = Q[:, :2] @ u, Q[:, :2] @ v
    return np.c_[-(s - centre_s), t - origine_t, Q[:, 2] - z_rang]


def matrice(u, v, origine_t, centre_s, z_rang):
    """Matrice 4×4 repère du siège -> repère salle (rotation autour de Z, sans miroir)."""
    u3 = np.array([u[0], u[1], 0.0])
    v3 = np.array([v[0], v[1], 0.0])
    M = np.eye(4)
    M[:3, 0] = -v3
    M[:3, 1] = u3
    M[:3, 3] = origine_t * u3 + centre_s * v3 + np.array([0, 0, z_rang])
    return M


def dans_boite(L, e, giron, hc, pc):
    """Points (repère du siège) qui appartiennent au siège : entre deux demi-entraxes, au-dessus
    du rang, hors des marches (dessus du rang, contremarche du rang suivant)."""
    x, y, z = L[:, 0], L[:, 1], L[:, 2]
    m = (np.abs(x) <= e / 2) & (y > -pc["sieges_avancee_max_m"]) & (y < giron + 0.03) & \
        (z > pc["sieges_hauteur_min_m"] * 0.4) & (z < pc["gradins_sieges_max_m"])
    m &= ~((y > giron - 0.025) & (z < hc + 0.02))        # contremarche du rang suivant
    return m


def alleger(V, F, nmax):
    """Simplification par regroupement de sommets (grille), jusqu'à nmax faces au plus."""
    if len(F) <= nmax or not len(F):
        return V, F
    ext = float(np.max(V.max(0) - V.min(0)))
    g = ext / 200
    for _ in range(40):
        q = np.floor((V - V.min(0)) / g).astype(np.int64)
        _, rep, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
        inv = inv.reshape(-1)
        cnt = np.bincount(inv)
        Vn = np.stack([np.bincount(inv, V[:, i]) for i in range(3)], 1) / cnt[:, None]
        Fn = inv[F]
        ok = (Fn[:, 0] != Fn[:, 1]) & (Fn[:, 1] != Fn[:, 2]) & (Fn[:, 0] != Fn[:, 2])
        Fn = Fn[ok]
        _, idx = np.unique(np.sort(Fn, 1), axis=0, return_index=True)
        Fn = Fn[np.sort(idx)]
        if len(Fn) <= nmax:
            used, rem = np.unique(Fn, return_inverse=True)
            return Vn[used], rem.reshape(-1, 3)
        g *= 1.25
    return V, F


def maillage_modele(L_pts, N_pts, V, F, M_inv, e, giron, hc, pc):
    """Maillage du siège dans son repère : depuis les points denses fins (zone du siège
    densifiée à part) si on les a, sinon depuis les faces du modèle détaillé."""
    source = "modèle détaillé"
    Vm = Fm = None
    if L_pts is not None and len(L_pts) >= pc["sieges_points_fins_min"]:
        m = dans_boite(L_pts, e, giron, hc, pc)
        if m.sum() >= pc["sieges_points_fins_min"]:
            try:
                from .dense import maillage_secours
                Vm, Fm = maillage_secours(L_pts[m], N_pts[m], pc["sieges_voxel_m"], 0.15)
                source = "points fins"
            except Exception as ex:   # noqa: BLE001
                _log("siège modèle : maillage fin impossible :", ex)
                Vm = None
    if Vm is None:
        Vl = (np.c_[V, np.ones(len(V))] @ M_inv.T)[:, :3]
        Vm, Fm = Vl, F
    C = Vm[Fm].mean(1)
    keep = dans_boite(C, e, giron, hc, pc)
    Fm = Fm[keep]
    used, rem = np.unique(Fm, return_inverse=True)
    Vm, Fm = Vm[used], rem.reshape(-1, 3)
    # morceaux isolés minuscules (bruit) : retirés
    if len(Fm):
        Vm, Fm = _sans_miettes(Vm, Fm, pc["sieges_morceau_min_faces"])
    Vm, Fm = alleger(Vm, Fm, pc["sieges_faces_max"])
    return Vm, Fm, source


def _sans_miettes(V, F, nmin):
    n = len(V)
    parent = np.arange(n)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in np.r_[F[:, [0, 1]], F[:, [1, 2]]]:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    racine = np.array([find(i) for i in range(n)])
    lab = racine[F[:, 0]]
    _, inv, cnt = np.unique(lab, return_inverse=True, return_counts=True)
    keep = cnt[inv] >= nmin
    if keep.sum() == 0:
        return V, F
    Fk = F[keep]
    used, rem = np.unique(Fk, return_inverse=True)
    return V[used], rem.reshape(-1, 3)


# ---------------------------------------------------------------------------
# Programme
# ---------------------------------------------------------------------------

def _rang_de(b, p):
    t, s = float(p[:2] @ np.array(b["u"])), float(p[:2] @ np.array(b["v"]))
    best = None
    for i, r in enumerate(b["rangs"]):
        if r["t"][0] - 0.15 <= t <= r["t"][1] + 0.05 and r["z"] <= p[2] + 0.05:
            if best is None or r["z"] > b["rangs"][best]["z"]:
                best = i
    return best, t, s


def places(b, i, prof_i, dessus_i, s0, pas, phase, e, larg, pc, vu):
    """Centres des places du rang i : peigne de pas e calé sur la phase, dans l'étendue du rang,
    hors allées. Rang vu : une place dont la marche est vue mais sans rien au-dessus (place
    PMR, siège retiré) est retirée ; une place jamais photographiée garde son siège.
    Renvoie (centres, places vides, places supposées)."""
    r = b["rangs"][i]
    lo, hi = r["s"]
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return [], 0
    k0 = math.ceil((lo + larg / 2 - pc["sieges_debord_m"] - phase) / e)
    k1 = math.floor((hi - larg / 2 + pc["sieges_debord_m"] - phase) / e)
    cs = [phase + k * e for k in range(k0, k1 + 1)]
    cs = [c for c in cs if not any(a["s"][0] < c + larg / 2 and a["s"][1] > c - larg / 2 for a in b["allees"])]
    if not vu or prof_i.sum() < 30 or not cs:
        return cs, 0, len(cs)

    def cnt(pr, c):
        # milieu de la place seulement : les joues, partagées avec les voisins, n'y sont pas
        a = int((c - e / 4 - s0) / pas)
        z = int((c + e / 4 - s0) / pas)
        return pr[max(a, 0):max(z, 0)].sum()

    n = np.array([cnt(prof_i, c) for c in cs])
    nd = np.array([cnt(dessus_i, c) for c in cs])
    ref = np.median(n[n > 0]) if (n > 0).any() else 0
    ref_d = np.median(nd[nd > 0]) if (nd > 0).any() else 0
    siege_vu = n >= pc["sieges_place_vide_pct"] / 100 * ref
    marche_vue = nd >= pc["sieges_marche_vue_pct"] / 100 * ref_d
    vide = ~siege_vu & marche_vue
    suppose = ~siege_vu & ~marche_vue
    return [c for c, v in zip(cs, vide) if not v], int(vide.sum()), int(suppose.sum())


def construire_sieges(blocs, P, V, F, graines, entraxes_cotes, fins, pc, plan=None):
    """Sièges de tous les blocs à partir du (des) siège(s) modèle(s).
    graines : positions (repère salle) visées avec l'app sur le siège modèle ;
    entraxes_cotes : liste de dict(valeur_m, positions) (cotes « Entraxe » au télémètre) ;
    fins : liste (même ordre que graines) de (P, N) points denses fins autour de chaque graine,
    ou None ; plan : centres (n, 2) des sièges dessinés dans le plan du lieu (repère salle), ou None :
    là où le plan a des sièges, ils font foi (position et nombre par rang), le scan les contrôle.
    Renvoie (objets, resume)."""
    plan = None if plan is None or not len(plan) else np.asarray(plan, float)[:, :2]
    plan_pris = np.zeros(0 if plan is None else len(plan), bool)
    res = dict(modeles=[], blocs=[], remarques=[])
    if not graines or not blocs:
        if not graines and any(b.get("_sieges_vus") for b in blocs):
            res["remarques"].append("aucun siège modèle : sièges laissés en maillage scanné")
        return [], res
    # 1. bloc et rang de chaque graine, profils et entraxe de chaque bloc
    cache = {}

    def prof_bloc(bi):
        if bi not in cache:
            b = blocs[bi]
            prof, dessus, s0, pas, _, brut = profils(b, P, pc)
            e, force = entraxe(prof, pas, pc)
            if e is not None:
                e = affiner_entraxe(brut, e, pc)
            cache[bi] = (prof, s0, pas, e, force, dessus, brut)
        return cache[bi]

    modeles = []
    for gi, g in enumerate(graines):
        g = np.asarray(g, float)
        bi = next((q for q, b in enumerate(blocs) if dans_bloc(b, g, 0.6)), None)
        if bi is None:
            res["remarques"].append(f"siège modèle {gi + 1} : pas sur un gradin reconnu")
            continue
        b = blocs[bi]
        ri, tg, sg = _rang_de(b, g)
        if ri is None:
            res["remarques"].append(f"siège modèle {gi + 1} : rang non trouvé sur {b['nom']}")
            continue
        prof, s0, pas, e, force, _, brut = prof_bloc(bi)
        src_e = "scan"
        # écarts différents d'un rang à l'autre : le siège modèle prend l'écart de SON rang
        if e is not None and pc["sieges_ecart_par_rang"] and len(brut[ri]) >= pc["sieges_points_ecart_rang_min"]:
            e = affiner_entraxe([brut[ri]], e, pc, marge=pc["sieges_ecart_rang_max_pct"] / 100 * e)
            src_e = "scan (rang du modèle)"
        # cote « Entraxe » au télémètre : mesurée sur plusieurs places, ramenée à une place
        for c in entraxes_cotes:
            pos = np.array(c["positions"])
            if not any(dans_bloc(b, p_, 1.0) for p_ in pos):
                continue
            val = float(c["valeur_m"])
            if e is not None:
                n = max(1, int(round(val / e)))
            else:
                n = max(1, int(round(val / 0.5))) if val > pc["sieges_entraxe_max_m"] else 1
            e_c = val / n
            if e is not None and abs(e_c - e) > pc["sieges_cote_ecart_max_m"]:
                res["remarques"].append(f"cote {c.get('nom')} : entraxe {e_c:.3f} m contre {e:.3f} m dans le scan")
            e, src_e = e_c, f"cote {c.get('nom')} ({val:.3f} m / {n})"
            break
        if e is None:
            res["remarques"].append(f"siège modèle {gi + 1} : entraxe introuvable sur {b['nom']} "
                                    "(prenez une cote « Entraxe » au télémètre)")
            continue
        nf = max(8, int(round(e / pas)))
        f0 = plier(prof[ri], s0, pas, e, nf)
        if f0.sum() < 30:
            res["remarques"].append(f"siège modèle {gi + 1} : rang trop peu vu")
            continue
        phase0 = axe_symetrie(f0, sg, e)
        c_s = phase0 + round((sg - phase0) / e) * e
        r = b["rangs"][ri]
        giron = r["t"][1] - r["t"][0]
        hc = b["escalier"]["h"]
        M = matrice(b["u"], b["v"], r["t"][0], c_s, r["z"])
        M_inv = np.linalg.inv(M)
        Lf = Nf = None
        if fins and gi < len(fins) and fins[gi] is not None:
            Pf, Nf_ = fins[gi]
            Lf = (np.c_[Pf, np.ones(len(Pf))] @ M_inv.T)[:, :3]
            Nf = Nf_ @ M_inv[:3, :3].T
        Vm, Fm, source = maillage_modele(Lf, Nf, V, F, M_inv, e, giron, hc, pc)
        if len(Fm) < pc["sieges_faces_min"]:
            res["remarques"].append(f"siège modèle {gi + 1} : trop peu de surface ({len(Fm)} faces) : "
                                    "refaire la passe Siège modèle de plus près")
            continue
        larg = float(Vm[:, 0].max() - Vm[:, 0].min())
        ext = (Vm.max(0) - Vm.min(0)).round(3).tolist()
        modeles.append(dict(bloc=bi, rang=ri, e=e, src_e=src_e, f0=f0, nf=nf, phase=phase0, V=Vm, F=Fm, larg=min(larg, e),
                            source=source, centre=M[:3, 3].tolist(), giron=giron))
        res["modeles"].append(dict(nom=f"Siège modèle {len(modeles)}", bloc=b["nom"], rang=ri + 1,
                                   entraxe_m=round(e, 4), entraxe_source=src_e, maillage=source,
                                   faces=int(len(Fm)), dimensions_m=ext,
                                   position=[round(x, 3) for x in M[:3, 3]]))
        _log(f"siège modèle {len(modeles)} : {b['nom']} rang {ri + 1}, entraxe {e:.3f} m ({src_e}), "
             f"{len(Fm)} faces ({source}), {ext[0]:.2f} × {ext[1]:.2f} × {ext[2]:.2f} m")
    if not modeles:
        return [], res
    # 2. chaque bloc : modèle de son bloc, sinon le premier ; places rang par rang
    objets = []
    for bi, b in enumerate(blocs):
        md = next((m for m in modeles if m["bloc"] == bi), modeles[0])
        prof, s0, pas, e_b, force, dessus, brut = prof_bloc(bi)
        if md["bloc"] != bi:
            # bloc sans sièges (bande des sièges vide, ou sans périodicité) : rien
            surf = sum(r["s"][1] - r["s"][0] for r in b["rangs"] if np.isfinite(r["s"][0]))
            surf_m = sum(r["s"][1] - r["s"][0] for r in blocs[md["bloc"]]["rangs"] if np.isfinite(r["s"][0]))
            d_b = prof.sum() / max(surf, 1e-6)
            d_m = cache[md["bloc"]][0].sum() / max(surf_m, 1e-6)
            if e_b is None or d_b < pc["sieges_bloc_densite_pct"] / 100 * d_m:
                res["blocs"].append(dict(nom=b["nom"], sieges=0, remarque="pas de sièges reconnus"))
                continue
            e = e_b
            if abs(e_b - md["e"]) > pc["sieges_cote_ecart_max_m"]:
                res["remarques"].append(f"{b['nom']} : entraxe {e_b:.3f} m (modèle {md['e']:.3f} m) : "
                                        "autre modèle de siège ? à vérifier")
        else:
            e = md["e"]
        def gabarit(e_):
            nf_ = max(8, int(round(e_ / pas)))
            f0_ = md["f0"] if nf_ == md["nf"] else np.interp(np.arange(nf_) * md["nf"] / nf_,
                                                             np.arange(md["nf"]), md["f0"], period=md["nf"])
            return nf_, f0_, md["phase"] / md["e"] * e_      # milieu de place dans le profil modèle

        # écart propre à chaque rang (rangs de longueurs différentes, sièges répartis sur le rang :
        # 22 sièges sur un rang, 24 sur le suivant), cherché autour de celui du bloc ; puis phase :
        # celle du modèle, décalée de ce qui superpose le rang au modèle (quinconce)
        phases, ecarts = {}, {}
        for i, r in enumerate(b["rangs"]):
            e_r = e
            if pc["sieges_ecart_par_rang"] and len(brut[i]) >= pc["sieges_points_ecart_rang_min"]:
                e_r = affiner_entraxe([brut[i]], e, pc, marge=pc["sieges_ecart_rang_max_pct"] / 100 * e)
            nf, f0, ph0 = gabarit(e_r)
            f = plier(prof[i], s0, pas, e_r, nf)
            if f.sum() >= pc["sieges_points_rang_min"]:
                k, _ = decalage(f, f0)
                phases[i] = (ph0 + k * e_r / nf) % e_r
                ecarts[i] = e_r
        if not phases:
            if md["bloc"] != bi:
                res["blocs"].append(dict(nom=b["nom"], sieges=0, remarque="rangs non vus"))
                continue
        # rang non vu : phase du modèle (son bloc) ou la plus fréquente du bloc
        if md["bloc"] == bi:
            ph_def = md["phase"] % e
        else:
            v_ = np.array(list(phases.values()))
            ang = np.angle(np.exp(2j * np.pi * v_ / e).mean())
            ph_def = (ang / (2 * np.pi) * e) % e
        T, nvide, rangs_res, suppose, nsup = [], 0, [], 0, 0
        centres = {}
        # sièges du plan sur ce bloc : rang d'après t (centre du siège vu de dessus), hors allées
        plan_rangs, desaccords = None, []
        if plan is not None:
            tp, sp = coord_bloc(b, plan)
            em = b["emprise"]
            dans = (tp > em["t"][0] - 0.05) & (tp < em["t"][1] + 0.05) & (sp > em["s"][0] - 0.3) & \
                (sp < em["s"][1] + 0.3) & ~plan_pris
            for a in b["allees"]:
                dans &= ~((sp > a["s"][0]) & (sp < a["s"][1]))
            if dans.sum() >= pc["sieges_plan_min_bloc"]:
                plan_rangs = {}
                for i, r in enumerate(b["rangs"]):
                    m = dans & (tp >= r["t"][0]) & (tp < r["t"][1])
                    plan_rangs[i] = np.sort(sp[m])
                    plan_pris |= m
        for i, r in enumerate(b["rangs"]):
            giron = r["t"][1] - r["t"][0]
            if giron < pc["sieges_giron_min_m"]:
                rangs_res.append(dict(rang=i + 1, places=0, remarque="giron trop court"))
                continue
            if i in phases:
                ph, vu_r, e_r = phases[i], bool(r["vu"]), ecarts[i]
            else:
                ph, vu_r, e_r = ph_def, False, e
                suppose += 1
            cs, nv, ns = places(b, i, prof[i], dessus[i], s0, pas, ph, e_r, min(md["larg"], e_r), pc, vu_r)
            if plan_rangs is not None:
                # le plan fait foi ; le scan (rang vu) le contrôle : nombre de places
                cp = plan_rangs.get(i, np.zeros(0))
                # comparés sur la longueur du rang que le scan a modélisée (bouts de rang hors gradin
                # modélisé : le plan seul les connaît, ce n'est pas un désaccord)
                lo, hi = r["s"]
                if vu_r and np.isfinite(lo):
                    n_p = int(np.sum((cp > lo) & (cp < hi)))
                    n_s = int(np.sum((np.asarray(cs) > lo) & (np.asarray(cs) < hi)))
                    if abs(n_p - n_s) > pc["sieges_plan_ecart_places_max"]:
                        desaccords.append(f"rang {i + 1} : plan {n_p}, scan {n_s}")
                cs, nv, ns = list(cp), 0, 0
            nvide += nv
            nsup += ns
            for c in cs:
                T.append(matrice(b["u"], b["v"], r["t"][0], c, r["z"]))
            centres[i] = np.array(sorted(cs))
            rangs_res.append(dict(rang=i + 1, places=len(cs), places_vides=nv, places_non_vues=ns, vu=vu_r,
                                  phase_m=round(float(ph), 3), ecart_m=round(float(e_r), 4)))
        if not T:
            res["blocs"].append(dict(nom=b["nom"], sieges=0, remarque="aucune place"))
            continue
        b["_sieges"] = dict(T=T, e=e, modele=md, rangs=rangs_res, centres=centres)
        nom_m = res["modeles"][modeles.index(md)]["nom"]
        er = [x["ecart_m"] for x in rangs_res if x.get("places")]
        if desaccords:
            res["remarques"].append(f"{b['nom']} : nombre de sièges différent entre plan et scan ("
                                    + " ; ".join(desaccords[:6]) + (" ; …" if len(desaccords) > 6 else "") + ")")
        res["blocs"].append(dict(nom=b["nom"], sieges=len(T), entraxe_m=round(e, 4), modele=nom_m,
                                 ecart_rangs_m=[min(er), max(er)] if er else None,
                                 source="plan" if plan_rangs is not None else "scan",
                                 plan_scan_desaccords=len(desaccords),
                                 places_vides=nvide, places_non_vues=nsup, rangs_non_vus=suppose,
                                 periodicite=round(force, 2), rangs=rangs_res))
        # OBJ : version allégée dupliquée (un objet par bloc) ; glb : instances du modèle fin
        Vl, Fl = alleger(md["V"], md["F"], pc["sieges_faces_obj"])
        Vs, Fs = [], []
        for q, M in enumerate(T):
            Vs.append((np.c_[Vl, np.ones(len(Vl))] @ M.T)[:, :3])
            Fs.append(Fl + q * len(Vl))
        objets.append(dict(nom=f"{b['nom']} - sièges ({len(T)})", categorie="sieges",
                           V=np.concatenate(Vs), F=np.concatenate(Fs),
                           instances=dict(modele=nom_m, T=T), infos=dict(sieges=len(T), entraxe_m=round(e, 4))))
        _log(f"{b['nom']} : {len(T)} sièges, entraxe {e:.3f} m"
             + (f" (rangs de {min(er):.3f} à {max(er):.3f} m)" if er and max(er) - min(er) > 0.002 else "")
             + f", {nvide} places vides, "
             f"{nsup} places et {suppose} rangs jamais photographiés (sièges supposés)")
    for q, md in enumerate(modeles):
        objets.append(dict(nom=res["modeles"][q]["nom"], categorie="siege_modele", V=md["V"], F=md["F"],
                           infos=res["modeles"][q]))
    res["total"] = int(sum(x.get("sieges", 0) for x in res["blocs"]))
    if plan is not None:
        res["plan"] = dict(sieges_dessines=int(len(plan)), poses=int(plan_pris.sum()),
                           hors_gradins=int((~plan_pris).sum()))
        if (~plan_pris).sum():
            res["remarques"].append(f"plan : {int((~plan_pris).sum())} siège(s) dessiné(s) hors des gradins reconnus "
                                    "(parterre, loges ?) : non posés")
    return objets, res


def retirer_scan(blocs, Cf, pc):
    """Faces du scan remplacées par les sièges dupliqués (dans la boîte d'une place)."""
    out = np.zeros(len(Cf), bool)
    for b in blocs:
        S = b.get("_sieges")
        if not S:
            continue
        e, md = S["e"], S["modele"]
        x0, x1 = max(md["V"][:, 0].min(), -e / 2), min(md["V"][:, 0].max(), e / 2)
        y0, y1 = md["V"][:, 1].min(), md["V"][:, 1].max()
        z1 = md["V"][:, 2].max()
        m_ = 0.03
        t, s = coord_bloc(b, Cf[:, :2])
        for i, cs in S["centres"].items():
            if not len(cs):
                continue
            r = b["rangs"][i]
            y = t - r["t"][0]
            z = Cf[:, 2] - r["z"]
            m = (y > y0 - m_) & (y < y1 + m_) & (z > pc["sieges_hauteur_min_m"] * 0.4) & (z < z1 + m_)
            idx = np.nonzero(m)[0]
            if not len(idx):
                continue
            j = np.clip(np.searchsorted(cs, s[idx]), 1, len(cs) - 1) if len(cs) > 1 else np.zeros(len(idx), int)
            if len(cs) > 1:
                j = np.where(np.abs(s[idx] - cs[j - 1]) < np.abs(s[idx] - cs[j]), j - 1, j)
            x = -(s[idx] - cs[j])
            out[idx[(x > x0 - m_) & (x < x1 + m_)]] = True
    return out


def instances_json(objets):
    """sieges.json : chaque place (origine, rotation autour de Z en degrés) par bloc."""
    out = dict(version=1, unites="m", repere="salle : X en travers, Y en profondeur, Z vers le haut",
               repere_siege="origine au nez du rang, milieu de la place ; X le long du rang, Y vers le "
                            "dossier, Z haut", modeles=[], blocs=[])
    for o in objets:
        if o["categorie"] == "siege_modele":
            out["modeles"].append(dict(nom=o["nom"], fichier=o.get("fichier"), **{
                k: v for k, v in o["infos"].items() if k != "nom"}))
        elif o.get("instances"):
            pl = []
            for M in o["instances"]["T"]:
                pl.append([round(float(M[0, 3]), 4), round(float(M[1, 3]), 4), round(float(M[2, 3]), 4),
                           round(math.degrees(math.atan2(M[1, 0], M[0, 0])), 3)])
            out["blocs"].append(dict(nom=o["nom"], modele=o["instances"]["modele"],
                                     places_x_y_z_rotz=pl))
    return out
