"""Compare les contenus LED à la vérité terrain : netteté et écart par zone."""
import json, sys
import cv2, numpy as np
a, b, g, out = sys.argv[1:5]
I = {k: cv2.imread(p, cv2.IMREAD_UNCHANGED)[..., :3].astype(np.float32) / 65535 for k, p in
     (("v0.1", a), ("v0.2", b), ("verite", g))}
h, w = I["verite"].shape[:2]
zones = {"sol (tiers bas)": slice(2 * h // 3, h), "plafond (tiers haut)": slice(0, h // 3), "image entière": slice(0, h)}
def sharp(x):
    gray = cv2.cvtColor(x, cv2.COLOR_BGR2GRAY)
    return float(np.mean(np.abs(cv2.Laplacian(gray, cv2.CV_32F, ksize=3))))
res = {}
for zn, sl in zones.items():
    sg = sharp(I["verite"][sl])
    res[zn] = {k: dict(nettete_pct_verite=round(100 * sharp(I[k][sl]) / sg, 1),
                       ecart_moyen=round(float(np.mean(np.abs(I[k][sl] - I["verite"][sl]))), 4))
               for k in ("v0.1", "v0.2")}
print(json.dumps(res, indent=1, ensure_ascii=False))
json.dump(res, open(out.replace(".png", ".json"), "w"), indent=1, ensure_ascii=False)
# planche : même recadrage (bas de l'image, au centre) des trois versions
y0, x0 = int(h * 0.72), int(w * 0.3)
crops = []
for k in ("v0.1", "v0.2", "verite"):
    c = (np.clip(I[k][y0:y0 + int(h * 0.25), x0:x0 + int(w * 0.4)], 0, 1) * 255).astype(np.uint8)
    c = cv2.copyMakeBorder(c, 50, 6, 6, 6, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    cv2.putText(c, {"v0.1": "v0.1 : bande de la photo", "v0.2": "v0.2 : texture dediee", "verite": "verite terrain"}[k],
                (12, 36), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
    crops.append(c)
full = []
for k in ("v0.1", "v0.2", "verite"):
    f = cv2.resize((np.clip(I[k], 0, 1) * 255).astype(np.uint8), (w // 3, h // 3))
    full.append(cv2.copyMakeBorder(f, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=(255, 255, 255)))
top = np.hstack(full)
bot = np.hstack(crops)
bot = cv2.resize(bot, (top.shape[1], int(bot.shape[0] * top.shape[1] / bot.shape[1])))
cv2.imwrite(out, np.vstack([top, bot]))
