"""AI enhance : détail des étagères (montants, tablettes, contenu).

L'IA pointe les tablettes et les montants sur une seule photo agrandie, sur la façade d'un volume
déjà calé. Le code en déduit leur position, puis la corrige et la vérifie sur les autres photos :
un trait que moins de deux photos confirment est marqué « deviné ».
"""
import cv2
import numpy as np

from . import ia_geometrie as geo

EPAISSEUR_M = 0.025
PORTEE_M = 0.05
PAS_M = 0.0025


class Facade:
    """Repère d'une façade verticale d'un volume : s le long (m), z, d vers l'arrière."""

    def __init__(self, p, i):
        C = p.coins()
        self.a, b = C[i], C[(i + 1) % len(C)]
        self.L = float(np.linalg.norm(b - self.a))
        self.u, self.n = (b - self.a) / self.L, p.n[i]
        self.fond = float(np.max((self.a - C) @ self.n))
        self.bas, self.haut, self.c = p.bas, p.haut, float(p.c[i])

    def point(self, s, z, d=0.0):
        s, z, d = np.broadcast_arrays(*(np.asarray(x, float) for x in (s, z, d)))
        return np.concatenate([self.a + s[..., None] * self.u - d[..., None] * self.n, z[..., None]], -1)

    def lire(self, C, r):
        """Rencontre du rayon (C, r) avec la façade -> s, z."""
        k = r[:2] @ self.n
        if k > -0.05:
            raise ValueError("cette photo voit la façade de dos ou en biais")
        X = C + r * (self.c - C[:2] @ self.n) / k
        return float((X[:2] - self.a) @ self.u), float(X[2])


def facade_vue(p, photos, q, pixels):
    """La façade du volume que visent ces pixels."""
    mieux = None
    for i in range(len(p.n)):
        f = Facade(p, i)
        try:
            S = np.array([f.lire(photos.C[q], photos.rayon(q, uv)) for uv in pixels])
        except ValueError:
            continue
        hors = np.maximum.reduce([-S[:, 0], S[:, 0] - f.L, f.bas - S[:, 1], S[:, 1] - f.haut, np.zeros(len(S))])
        if mieux is None or hors.max() < mieux[0]:
            mieux = (float(hors.max()), i, f, S)
    if mieux is None or mieux[0] > 0.12:
        raise ValueError(f"les points ne tombent pas sur une façade de {p.nom}"
                         + ("" if mieux is None else f" ({100 * mieux[0]:.0f} cm à côté)"))
    return mieux[1:]


def _profils(photos, autres, X, axe):
    """Gris moyen le long du trait X (m, 3) décalé de -PORTEE à +PORTEE selon axe, par photo."""
    o = np.arange(-PORTEE_M - 0.03, PORTEE_M + 0.03 + 1e-9, PAS_M)
    out = {}
    for q, cam in enumerate(photos.cams):
        G = X[:, None] + o[None, :, None] * axe
        uv, z = photos.projeter(q, G.reshape(-1, 3))
        uv, z = uv.reshape(len(X), len(o), 2), z.reshape(len(X), len(o))
        ok = ((z > 0.2) & (uv[..., 0] > 2) & (uv[..., 1] > 2) & (uv[..., 0] < cam.w - 3) & (uv[..., 1] < cam.h - 3)).all(1)
        # au moins 1 px par pas de 5 mm : sinon la tablette et son ombre se confondent
        ok &= np.linalg.norm(uv[:, -1] - uv[:, 0], axis=1) > (o[-1] - o[0]) / 0.005
        if ok.sum() >= 8 and len(autres):
            i = np.nonzero(ok)[0]
            ok[i] = ~geo.caches(np.repeat(photos.C[q][None], len(i), 0), X[i], autres, 0.03)
        if ok.sum() < 8:
            continue
        m = uv[ok].astype(np.float32)
        v = cv2.remap(photos.gris(q), m[..., 0], m[..., 1], cv2.INTER_LINEAR).astype(np.float32)
        out[q] = cv2.GaussianBlur(np.median(v, axis=0)[None], (0, 0), 0.8)[0]
    return o, out


def caler_trait(photos, autres, X, axe, epais):
    """Meilleur décalage d'un trait épais (deux bords francs) -> (décalage, photos qui confirment)."""
    o, P = _profils(photos, autres, X, axe)
    if not P:
        return 0.0, 0
    k = int(round(epais / 2 / PAS_M))
    S = []
    for v in P.values():
        g = np.gradient(v)
        # deux bords de sens contraires : bande plus claire ou plus sombre que ce qui l'entoure
        b = np.abs(np.roll(g, k) - np.roll(g, -k)) - 0.5 * np.abs(np.roll(g, k) + np.roll(g, -k))
        b[:k + 1] = b[-k - 1:] = 0
        S.append(np.clip(b, 0, None) / (np.clip(b, 0, None).max() + 1.0))
    S = np.array(S)
    dans = np.abs(o) <= PORTEE_M
    j = int((S.mean(0) * np.exp(-0.5 * (o / 0.03) ** 2) * dans).argmax())
    pres = S[:, max(0, j - 2):j + 3].max(1)
    return float(o[j]), int((pres > 0.6).sum())


def detailler(modele, photos, nom, photo, tablettes, montants=(), rangees=(), epaisseur=EPAISSEUR_M):
    """Pixels d'une photo -> étagère décrite dans le repère de sa façade."""
    k = next((k for k, p in enumerate(modele.prismes) if p.nom == nom and k), None)
    if k is None:
        raise ValueError(f"volume inconnu : {nom} (à poser d'abord avec `modeliser`)")
    if not 0.008 <= epaisseur <= 0.12:
        raise ValueError("epaisseur : entre 0,008 et 0,12 m")
    p, q = modele.prismes[k], photos.indice(photo)
    coins = [c for r in rangees for c in (r["bas_gauche"], r["haut_droite"])]
    i, f, S = facade_vue(p, photos, q, [*tablettes, *montants, *coins])
    T, ob, _ = modele.triangles()
    autres = T[ob != k]
    nt, nm = len(tablettes), len(montants)
    mon = []
    hv = np.linspace(f.bas + 0.08 * (f.haut - f.bas), f.haut - 0.08 * (f.haut - f.bas), 80)
    for s in sorted(S[nt:nt + nm, 0]):
        e, n = caler_trait(photos, autres, f.point(s, hv), np.array([*f.u, 0.0]), epaisseur)
        mon.append(dict(s=round(float(np.clip(s + e, 0, f.L)), 4), photos=n))
    # une tablette va d'un montant à l'autre : les travées voisines n'ont pas les mêmes hauteurs
    bords = [0.0] + sorted(m["s"] for m in mon) + [f.L]
    tab = []
    for s, z in sorted(S[:nt].tolist(), key=lambda x: x[1]):
        j = int(np.clip(np.searchsorted(bords, s) - 1, 0, len(bords) - 2))
        s0, s1 = bords[j], bords[j + 1]
        e, n = caler_trait(photos, autres, f.point(np.linspace(s0 + 0.05 * (s1 - s0), s1 - 0.05 * (s1 - s0), 60), z),
                           np.array([0, 0, 1.0]), epaisseur)
        tab.append(dict(z=round(float(z + e), 4), s0=round(s0, 4), s1=round(s1, 4), photos=n))
    ran = []
    for r, (x0, x1) in zip(rangees, S[nt + nm:].reshape(-1, 2, 2)):
        s0, s1 = sorted((x0[0], x1[0]))
        z1 = max(x0[1], x1[1])
        sous = [t["z"] for t in tab if t["z"] < min(x0[1], x1[1]) + 0.06 and t["s0"] <= (s0 + s1) / 2 <= t["s1"]]
        z0 = max(sous) + epaisseur / 2 if sous else f.bas + 0.002
        if s1 - s0 > 0.02 and z1 - z0 > 0.02:
            ran.append(dict(s0=round(max(s0, 0.0), 4), s1=round(min(s1, f.L), 4), z0=round(z0, 4), z1=round(z1, 4),
                            recul=float(r.get("recul", 0.03)), mesure=False))
    # partie décrite de la façade : au-delà (hors de la photo, derrière un objet), le bloc reste plein
    x = [m["s"] for m in mon] + S[:nt, 0].tolist() + S[nt + nm:, 0].tolist()
    zone = [0.0 if min(x) < 0.3 else round(min(x), 4), f.L if max(x) > f.L - 0.3 else round(max(x), 4)]
    if not rangees:
        zone = [0.0, f.L]
    for t in tab:
        t["s0"], t["s1"] = max(t["s0"], zone[0]), min(t["s1"], zone[1])
    return dict(zone=zone, face=int(i), epaisseur=float(epaisseur), tablettes=tab, montants=mon, rangees=ran)


def reculs(p, e, frame, les_cartes):
    """Recul réel de chaque rangée d'objets derrière la façade, lu dans les cartes de profondeur."""
    f = Facade(p, e["face"])
    # le vide entre les objets montre le fond du meuble : même lecture que pour une rangée d'objets
    z = [f.bas + 0.05, *[t["z"] for t in e["tablettes"]], f.haut - 0.05]
    vide = dict(s0=e["zone"][0] + 0.05, s1=e["zone"][1] - 0.05, z0=min(z), z1=max(z))
    R = [*e["rangees"], vide]
    G, num = [], []
    pas = np.arange(-0.03, f.fond, 0.01)
    for k, r in enumerate(R):
        m = 60 if r is vide else 12
        s, z = (x.ravel() for x in np.meshgrid(np.linspace(r["s0"] + 0.01, r["s1"] - 0.01, m),
                                               np.linspace(r["z0"] + 0.02, r["z1"] - 0.02, m)))
        if r is vide:
            libre = np.ones(len(s), bool)
            for x in e["rangees"]:
                libre &= (s < x["s0"] - 0.05) | (s > x["s1"] + 0.05) | (z < x["z0"] - 0.02) | (z > x["z1"] + 0.03)
            for t in e["tablettes"]:
                libre &= np.abs(z - t["z"]) > 0.04
            s, z = s[libre], z[libre]
        G.append(f.point(s, z))
        num.append(np.full(len(s), k))
    G, num = np.concatenate(G), np.concatenate(num)
    n3 = np.array([*f.n, 0.0])
    votes = np.zeros((len(R), len(pas)))
    for c in les_cartes:
        C = frame.to_room((-c.R.T @ c.t)[None])[0]
        v = C - G
        if np.median(v @ n3 / np.linalg.norm(v, axis=1)) < 0.4:
            continue
        # chaque point de la façade est vu à travers : l'objet est là où la carte s'arrête sur ce rayon
        z, d = c.lire(frame.to_colmap(G))
        ok = (d > 0) & (z > 0)
        X = C + (G[ok] - C) * (d[ok] / z[ok])[:, None]
        h = -(X - G[ok]) @ n3
        j = np.rint((h + 0.03) / 0.01).astype(int)
        bon = (j >= 0) & (j < len(pas))
        np.add.at(votes, (num[ok][bon], j[bon]), 1)
    lisse = np.array([cv2.GaussianBlur(v.astype(np.float32)[None], (0, 0), 1.0)[0] for v in votes])
    v = np.where(pas > 0.2, lisse[-1], 0)
    if v.max() > 3 and v.max() > 3 * np.median(lisse[-1][pas > 0.2]):
        e["fond"] = round(float(pas[int(v.argmax())]), 3)
    for r, v, b in zip(e["rangees"], lisse, votes):
        j = int(v.argmax())
        if b.sum() >= 40 and b[max(0, j - 2):j + 3].sum() > 0.35 * b.sum():
            r.update(recul=round(float(max(pas[j], 0.0)), 3), mesure=True)


def pieces(p, e):
    """L'étagère en planches : [(nom, contour, bas, haut, deviné ?)]."""
    f, ep = Facade(p, e["face"]), e["epaisseur"]
    D = min(f.fond, e.get("fond") or f.fond)      # meubles dos à dos : le panneau est au milieu du volume

    def bloc(nom, s0, s1, d0, d1, z0, z1, devine=False):
        if s1 - s0 > 0.004 and d1 - d0 > 0.004 and z1 - z0 > 0.004:
            q = f.point(np.array([s0, s1, s1, s0]), np.zeros(4), np.array([d0, d0, d1, d1]))[:, :2]
            out.append((nom, q, z0, z1, devine))

    out = []
    dos = min(0.01, D / 4)
    bloc("fond", 0, f.L, D - dos, f.fond, f.bas, f.haut)
    bloc("dessus", 0, f.L, 0, D - dos, f.haut - ep, f.haut)
    for m in [dict(s=ep / 2, photos=9), *e["montants"], dict(s=f.L - ep / 2, photos=9)]:
        s = min(max(m["s"], ep / 2), f.L - ep / 2)
        bloc("montant", s - ep / 2, s + ep / 2, 0, D - dos, f.bas, f.haut - ep, m["photos"] < 2)
    for t in e["tablettes"]:
        if f.bas < t["z"] < f.haut - ep:
            bloc("tablette", t["s0"] + ep / 2, t["s1"] - ep / 2, 0, D - dos, max(f.bas, t["z"] - ep / 2), t["z"] + ep / 2, t["photos"] < 2)
    for s0, s1 in ((0, e["zone"][0]), (e["zone"][1], f.L)):
        bloc("non décrit", s0, s1, 0, D - dos, f.bas, f.haut, True)
    for r in e["rangees"]:
        bloc("contenu", r["s0"], r["s1"], min(r["recul"], D - dos - 0.02), D - dos, r["z0"], min(r["z1"], f.haut), not r["mesure"])
    return out


def maille(p, e):
    """Triangles (n, 3, 3) de l'étagère, faces vers l'extérieur, et « deviné » pour chacun."""
    B = np.array([(0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7), (4, 5, 6), (4, 6, 7),
                  (0, 2, 1), (0, 3, 2)])
    T, dv = [], []
    for _, q, z0, z1, d in pieces(p, e):
        a = np.sum(q[:, 0] * np.roll(q[:, 1], -1) - q[:, 1] * np.roll(q[:, 0], -1))
        q = q if a > 0 else q[::-1]
        S = np.r_[np.c_[q, np.full(4, z0)], np.c_[q, np.full(4, z1)]]
        T.append(S[B])
        dv += [d] * len(B)
    return np.concatenate(T), np.array(dv)
