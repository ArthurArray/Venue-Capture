"""Pièces et passages (app ≥ 0.11.0, vcap ≥ 0.13.0).

L'app note, dans capture.json, le type de chaque zone (`kind` : zone = partie de la salle,
piece = autre pièce, cage = cage d'escalier) et les passages entre pièces (`passages` : porte ou
escalier, position et sens de marche dans le repère AR). Ici, on fait le bilan après
l'alignement : une pièce est reliée au reste quand ses photos sont alignées avec celles de la
salle, et un passage est relié quand ses photos de près, dans chaque sens, sont alignées.
Mêmes règles que l'app (Sources/Model/Pieces.swift), réglages de la section `pieces` de l'app.
"""
import numpy as np

DEFAUTS = dict(passage_rayon_m=3.0, passage_hauteur_max_m=2.0, passage_angle_max_deg=50.0,
               passage_photos_sens_min=3, cage_palier_ecart_m=1.5, cage_photos_palier_min=4)


def _pose(e):
    """Position et visée horizontale (unitaire) d'une photo, d'après ar_transform (lignes)."""
    M = np.asarray(e.get("ar_transform") or [], float)
    if M.shape != (4, 4):
        return None
    f = -M[:3, 2]
    f[1] = 0.0
    n = np.linalg.norm(f)
    if n < 1e-3:
        return None
    return M[:3, 3], f / n


def photos_passage(p, images, r):
    """Fichiers des photos « aller » et « retour » d'un passage."""
    c = np.cos(np.radians(r["passage_angle_max_deg"]))
    P = np.asarray(p["position"], float)
    d = np.asarray(p["direction"], float)
    d[1] = 0.0
    d /= max(np.linalg.norm(d), 1e-9)
    aller, retour = [], []
    for e in images:
        if int(e.get("ar_frame") or 0) != int(p.get("ar_frame", 0)):
            continue
        q = _pose(e)
        if q is None:
            continue
        pos, f = q
        if np.hypot(pos[0] - P[0], pos[2] - P[2]) > r["passage_rayon_m"] or abs(pos[1] - P[1]) > r["passage_hauteur_max_m"]:
            continue
        k = float(f @ d)
        if k >= c:
            aller.append(e["file"])
        elif k <= -c:
            retour.append(e["file"])
    return aller, retour


def paliers(zone, images, r):
    """Hauteurs (repère AR) des paliers photographiés d'une cage d'escalier."""
    h = max(0.3, r["cage_palier_ecart_m"])
    bins = {}
    for e in images:
        if int(e.get("zone") or 0) != zone:
            continue
        q = _pose(e)
        if q is not None:
            bins.setdefault(int(round(q[0][1] / h)), []).append(q[0][1])
    return sorted(float(np.mean(v)) for v in bins.values() if len(v) >= r["cage_photos_palier_min"])


def bilan(cap, alignees):
    """Bilan des pièces et passages. alignees : noms des photos alignées.
    Renvoie dict(pieces=[…], passages=[…], avertissements=[…]) ; vide sans pièce ni passage."""
    zones = cap.get("zones") or []
    passages = cap.get("passages") or []
    if not passages and not any((z.get("kind") or "zone") != "zone" for z in zones):
        return None
    r = dict(DEFAUTS)
    r.update({k: v for k, v in ((cap.get("settings") or {}).get("pieces") or {}).items() if k in DEFAUTS})
    images = cap.get("images") or []
    alignees = set(alignees)
    noms = {z.get("id"): z.get("name") or f"Zone {z.get('id')}" for z in zones}
    out = dict(pieces=[], passages=[], avertissements=[])
    for p in passages:
        a, b = photos_passage(p, images, r)
        aa, ba = sum(f in alignees for f in a), sum(f in alignees for f in b)
        need = r["passage_photos_sens_min"]
        relie = aa >= need and ba >= need
        nom = f"{noms.get(p.get('de'), p.get('de'))} ↔ {noms.get(p.get('vers'), p.get('vers'))}"
        out["passages"].append(dict(id=p.get("id"), nom=nom, type=p.get("type", "porte"),
                                    aller=len(a), retour=len(b), aller_alignees=aa, retour_alignees=ba,
                                    relie=relie))
        if not relie:
            out["avertissements"].append(
                f"{'Escalier' if p.get('type') == 'escalier' else 'Porte'} {nom} : {aa}/{len(a)} photos aller et "
                f"{ba}/{len(b)} retour alignées (il en faut {need} dans chaque sens) : passage à reprendre "
                "de près dans les deux sens, une mire de chaque côté.")
    # pièce reliée : ses photos sont alignées (même modèle que la salle) et un passage relié y mène
    principale = next((z.get("id") for z in zones if (z.get("kind") or "zone") == "zone"), 0)
    relies = {}
    for p, st in zip(passages, out["passages"]):
        if st["relie"]:
            relies.setdefault(p.get("de"), set()).add(p.get("vers"))
            relies.setdefault(p.get("vers"), set()).add(p.get("de"))
    # pièces atteintes depuis la salle par des passages reliés (les parties de la salle comptent ensemble)
    salle = {z.get("id") for z in zones if (z.get("kind") or "zone") == "zone"} or {principale}
    vu, pile = set(salle), list(salle)
    while pile:
        z = pile.pop()
        for y in relies.get(z, ()):
            if y not in vu:
                vu.add(y)
                pile.append(y)
    for z in zones:
        k = z.get("kind") or "zone"
        files = [e["file"] for e in images if int(e.get("zone") or 0) == z.get("id")]
        al = sum(f in alignees for f in files)
        d = dict(id=z.get("id"), nom=noms[z.get("id")], type=k, photos=len(files), alignees=al)
        if k != "zone":
            # reliée = ses photos sont alignées avec la salle (un seul modèle) ; passage_relie = un
            # chemin de passages photographiés dans les deux sens y mène (sinon le raccord est fragile)
            d["reliee"] = al >= 0.5 * max(1, len(files))
            d["passage_relie"] = z.get("id") in vu
            if files and not d["reliee"]:
                out["avertissements"].append(
                    f"Pièce « {d['nom']} » : {al}/{len(files)} photos alignées, pas reliée à la salle : elle manque "
                    "au modèle. Reprendre le passage de près dans les deux sens, une mire de chaque côté.")
        if k == "cage":
            d["paliers"] = len(paliers(z.get("id"), images, r))
            if files and d["paliers"] < 2:
                out["avertissements"].append(f"Cage « {d['nom']} » : {d['paliers']} palier photographié.")
        out["pieces"].append(d)
    return out
