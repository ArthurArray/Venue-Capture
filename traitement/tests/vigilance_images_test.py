"""Points de vigilance de l'app iPhone 0.9.0 : essais des mesures faites dans l'image.

    python tests/vigilance_images_test.py

Reprend à l'identique les calculs de Sources/AR/Vigilance.swift et FrameQuality.swift :
- motif répété (DetailGrid.repetition) : image moyennée par carrés de 12 px (à l'échelle d'une
  image de 1920 px), fenêtres de 32 px, autocorrélation, second pic après un creux ;
- éclairage qui scintille (Flicker.rowProfile / compare) : profil de luminance par ligne de
  deux images successives, écart périodique.
Images de synthèse : rangées de sièges en perspective, mur uni, texture irrégulière, arête,
dégradé, bardage ; bandes de scintillement de 100 Hz et de PWM rapide, sur une scène fixe.
"""
import numpy as np

RNG = np.random.default_rng(3)
H, W = 1440, 1920


def moyenne(img, a=12):
    h, w = img.shape
    return img[:h // a * a, :w // a * a].reshape(h // a, a, w // a, a).mean((1, 3))


def periodicite(p0, peak=0.45, dip=0.45, std_min=4.0, max_lag=16):
    p = p0 - p0.mean()
    v = (p * p).mean()
    if v < std_min ** 2:
        return 0.0
    best = 0.0
    w = p.shape[0]
    for ax in (1, 0):
        r = [0.0]
        for lag in range(1, max_lag + 1):
            a = p[:, :w - lag] if ax == 1 else p[:w - lag, :]
            b = p[:, lag:] if ax == 1 else p[lag:, :]
            r.append(float((a * b).mean() / v))
        low = r[1]
        for lag in range(2, max_lag + 1):
            if lag >= 3 and r[lag] >= peak and low <= r[lag] - dip:
                best = max(best, r[lag])
            low = min(low, r[lag])
    return best


def repetition(img, cols=32, rows=24):
    s = moyenne(img)
    sh, sw = s.shape
    rep = np.zeros((rows, cols))
    w, st = 32, 8
    for y0 in range(0, sh - w + 1, st):
        for x0 in range(0, sw - w + 1, st):
            sc = periodicite(s[y0:y0 + w, x0:x0 + w])
            if sc <= 0:
                continue
            xa = 0 if x0 == 0 else x0 + (w - st) // 2
            xb = sw if x0 + w + st > sw else x0 + (w + st) // 2
            ya = 0 if y0 == 0 else y0 + (w - st) // 2
            yb = sh if y0 + w + st > sh else y0 + (w + st) // 2
            bx0, bx1 = xa * cols // sw, min(cols - 1, max(xa * cols // sw, (xb - 1) * cols // sw))
            by0, by1 = ya * rows // sh, min(rows - 1, max(ya * rows // sh, (yb - 1) * rows // sh))
            rep[by0:by1 + 1, bx0:bx1 + 1] = np.maximum(rep[by0:by1 + 1, bx0:bx1 + 1], sc)
    return rep


def sieges(dist_m, focale=1450.0, largeur=0.5, rang=0.85, perspective=0.0):
    """Rangées de sièges identiques vues à dist_m (dossiers clairs, sol sombre, ombre)."""
    yy, xx = np.mgrid[0:H, 0:W].astype(float)
    # perspective : la période se resserre vers le haut de l'image (rangs plus lointains)
    k = 1.0 + perspective * (1 - yy / H)
    px = largeur * focale / dist_m / k
    py = rang * focale / dist_m / k
    dos = ((xx % px) < 0.8 * px) & ((yy % py) < 0.45 * py)
    img = np.where(dos, 170.0, 55.0) + np.where((yy % py) > 0.9 * py, -25, 0)
    return img + RNG.normal(0, 5, img.shape)


def texture_irreguliere():
    t = RNG.normal(0, 1, (H // 8 + 1, W // 8 + 1))
    t = np.kron(t, np.ones((8, 8)))[:H, :W]
    t2 = np.kron(RNG.normal(0, 1, (H // 40 + 1, W // 40 + 1)), np.ones((40, 40)))[:H, :W]
    return 120 + 25 * t + 30 * t2 + RNG.normal(0, 4, (H, W))


def scenes():
    yy, xx = np.mgrid[0:H, 0:W].astype(float)
    return {
        "sièges à 6 m": (sieges(6), True),
        "sièges à 12 m": (sieges(12), True),
        "sièges à 20 m": (sieges(20), True),
        "sièges en perspective (8 m)": (sieges(8, perspective=0.6), True),
        "bardage (lames de 15 cm à 5 m)": (100 + 60 * ((xx % 44) < 6) + RNG.normal(0, 5, (H, W)), True),
        "mur uni": (130 + RNG.normal(0, 3, (H, W)), False),
        "texture irrégulière (béton, public)": (texture_irreguliere(), False),
        "arête (mur / plafond)": (np.where(yy > H * 0.4, 160.0, 70.0) + RNG.normal(0, 4, (H, W)), False),
        "dégradé (projecteur)": (40 + 180 * xx / W + RNG.normal(0, 4, (H, W)), False),
    }


def profil(img, bins=240):
    h, w = img.shape
    xs = max(1, w // 160)
    rows = [(b * h // bins + (h // bins) // 2) for b in range(bins)]
    pr = np.array([img[y, xs // 2::xs].mean() for y in rows])
    return pr / pr.mean()


def compare(a, b):
    n = min(len(a), len(b))
    d = b[:n] - a[:n]
    half = n // 8
    e = np.array([d[i] - d[max(0, i - half):min(n - 1, i + half) + 1].mean() for i in range(n)])
    v = (e * e).mean()
    if v <= 0:
        return 0.0, False
    low, per = 1.0, False
    for lag in range(2, n // 3):
        r = (e[:n - lag] * e[lag:]).mean() / v
        if lag >= 4 and r >= 0.4 and low <= r - 0.6:
            per = True
            break
        low = min(low, r)
    return float(np.sqrt(v) * 100), per


def scintillement():
    base = texture_irreguliere() * 0.8 + 30
    yy = np.mgrid[0:H, 0:W][0].astype(float)
    out = {}
    for nom, periode, amp in [("100 Hz secteur, 3 %", 432, 0.03), ("PWM rapide 1,2 kHz, 2 %", 36, 0.02),
                              ("100 Hz faible, 0,5 %", 432, 0.005), ("aucun", None, 0.0)]:
        if periode is None:
            f0 = f1 = np.ones_like(yy)
        else:
            f0 = 1 + amp * np.sin(2 * np.pi * yy / periode)
            f1 = 1 + amp * np.sin(2 * np.pi * yy / periode + 2.1)   # les bandes défilent
        i0 = base * f0 + RNG.normal(0, 2, base.shape)
        i1 = np.roll(base, 2, axis=1) * f1 + RNG.normal(0, 2, base.shape)   # petit tremblé
        pct, per = compare(profil(i0), profil(i1))
        out[nom] = (pct, per, periode is not None and amp >= 0.01)
    # mouvement sans scintillement : la scène glisse de 25 px vers le bas
    i0 = base + RNG.normal(0, 2, base.shape)
    i1 = np.roll(base, 25, axis=0) + RNG.normal(0, 2, base.shape)
    pct, per = compare(profil(i0), profil(i1))
    out["téléphone qui bouge, sans scintillement"] = (pct, per, False)
    return out


def main():
    ok = True
    print("Motif répété (part des blocs ≥ 0,5) :")
    for nom, (img, attendu) in scenes().items():
        r = repetition(img)
        part = float((r >= 0.5).mean())
        bon = (part >= 0.5) if attendu else (part <= 0.05)
        ok &= bon
        print(f"  {'OK ' if bon else 'NON'} {nom:38s} {part * 100:5.1f} %  (attendu : {'répété' if attendu else 'non'})")
    print("Scintillement (seuil 1 %, périodique) :")
    for nom, (pct, per, attendu) in scintillement().items():
        vu = per and pct >= 1.0
        bon = vu == attendu
        ok &= bon
        print(f"  {'OK ' if bon else 'NON'} {nom:40s} {pct:5.2f} %  périodique={per}")
    print("RÉSULTAT :", "tous conformes" if ok else "écarts")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
