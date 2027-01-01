"""AI enhance (vcap ≥ 0.19.0, facultatif, désactivé par défaut) : une IA redessine la salle en
volumes propres, notre code les cale sur les photos et le scan.

1. vcap fait tout comme d'habitude : positions des photos, échelle, modèle scanné (sans IA) ;
2. l'IA regarde des photos, pointe des coins, propose murs, marches, scène, régie, poutres ;
3. ia_geometrie.py ajuste ces volumes sur les arêtes des photos et sur la surface scannée, et
   décide seul de ce qui est mesuré, estimé ou deviné ;
4. l'IA voit le résultat dessiné sur les photos, corrige, puis termine.

Trois couches séparées, pour changer de fournisseur sans toucher au reste :
- Session : l'état et les OUTILS que l'IA peut appeler (aucun accès au disque ni au réseau) ;
- servir_mcp : ces outils sur l'entrée/sortie standard, au protocole MCP ;
- MOTEURS : qui fait tourner l'IA. « claude_code » lance Claude Code, connecté au compte de
  l'utilisateur, sur ce poste. Un serveur Venue Capture (compte API, quota par abonné) sera un
  autre moteur : mêmes consignes, mêmes outils.

Sorties dans le paquet : venue/modele_ia/ (modele_ia.obj, objets nommés ; lieu_complete.glb, scan
complété ; modele_ia.json, état de chaque objet et consommation) et manifeste venue.ia. Le modèle
scanné et le modèle propre ne sont jamais modifiés.
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

import cv2
import numpy as np

from . import grilles
from . import ia_etagere as etg
from . import ia_geometrie as geo
from . import nettoyage

CATEGORIES = ("gradins", "plateformes", "accroches", "volumes")
TEINTES = {"mesuré": (70, 160, 60), "estimé": (30, 140, 240), "deviné": (50, 50, 210)}   # BVR

CONSIGNES = """Tu redessines un lieu de spectacle en volumes propres, à partir de photos dont la position est \
déjà calculée. Le modèle sert à préparer un vrai montage : une cote fausse coûte cher, un oubli signalé non.

Repère de la salle, en mètres : X en travers (0 au milieu), Y en profondeur (0 = mur d'entrée), Z vers le haut \
(0 = sol). Coordonnées des photos : pixels de la photo entière, origine en haut à gauche ; les règles graduées \
autour des images les donnent, y compris sur un agrandissement.

Tout volume est un prisme : contour vu de dessus, bas, haut. Une marche de gradin est un prisme qui part du sol. \
Une poutre va d'un mur à l'autre et monte jusqu'au plafond. La salle est elle-même un prisme, vu de l'intérieur.

Méthode :
1. Regarde les planches, fais la liste de ce qui est fixe : murs, décrochements, marches, scène, régie, piliers, \
poutres, passerelles. Laisse de côté les personnes, les objets mobiles et les mires en damier.
2. Pointe les coins utiles avec `reperer`, chacun sur 2 ou 3 photos prises d'endroits éloignés. Agrandis avec \
`photo` quand le coin est petit. Un écart de plus de 8 px veut dire qu'un pointage vise autre chose.
3. Envoie tous les volumes en une fois avec `modeliser`, à quelques centimètres près : le code ajuste ensuite \
chaque face sur les photos. Un déplacement de plus de 10 cm ou peu d'arêtes confirmées veut dire que le volume est \
mal placé ou n'existe pas. Les coins pointés avec `coin_de` placent et retiennent les faces du volume qui s'y \
rencontrent, même si leur position seule est imprécise : si une face part au mauvais endroit, pointe ses coins ainsi, puis \
renvoie le volume.
4. Contrôle avec `comparer` sur des photos variées : trait vert = arête confirmée, rouge = non confirmée. Cherche \
aussi ce qui manque. Corrige, puis recommence tant qu'il reste une erreur visible.
5. Une étagère ouverte n'est pas un bloc plein : une fois son volume bien calé, agrandis sa façade et donne ses \
tablettes, ses montants et ses rangées de livres avec `detailler`, un volume par meuble.
6. Appelle `terminer`.

N'invente rien : un volume que tu supposes sans bien le voir porte `suppose: true`. Regroupe les appels et ne \
redemande pas une photo déjà vue : chaque image a un coût."""

_XY = dict(type="array", items=dict(type="number"), minItems=2, maxItems=2)
_CONTOUR = dict(type="array", items=_XY, minItems=3, description="points [x, y] en mètres, vus de dessus, dans l'ordre")
_PX = dict(type="array", items=dict(type="number"), minItems=2, maxItems=2)
OUTILS = [
    dict(name="planche", description="Planche de petites photos avec leur nom, leur position et leur direction.",
         inputSchema=dict(type="object", required=["photos"], additionalProperties=False, properties=dict(
             photos=dict(type="array", items=dict(type="string"), minItems=1, maxItems=12)))),
    dict(name="photo", description="Une photo avec règles graduées en pixels. `zone` = [x0, y0, x1, y1] agrandit "
                                   "cette partie ; les règles restent en pixels de la photo entière.",
         inputSchema=dict(type="object", required=["photo"], additionalProperties=False, properties=dict(
             photo=dict(type="string"), zone=dict(type="array", items=dict(type="number"), minItems=4, maxItems=4)))),
    dict(name="reperer", description="Position 3D de coins pointés sur au moins 2 photos chacun. Donne la position "
                                     "en mètres, sa marge d'erreur et l'écart de chaque pointage en pixels.",
         inputSchema=dict(type="object", required=["reperes"], additionalProperties=False, properties=dict(
             reperes=dict(type="array", minItems=1, maxItems=40, items=dict(
                 type="object", required=["nom", "vues"], additionalProperties=False, properties=dict(
                     nom=dict(type="string"),
                     coin_de=dict(type="string", description="volume dont c'est un coin (`Salle` pour les murs) : ce "
                                                             "point placera ses faces. À omettre pour un simple point de mesure"),
                     vues=dict(type="array", minItems=2, items=dict(
                         type="object", required=["photo", "x", "y"], additionalProperties=False, properties=dict(
                             photo=dict(type="string"), x=dict(type="number"), y=dict(type="number")))))))))),
    dict(name="modeliser", description="Pose ou remplace des volumes (même nom = remplacé), en retire, puis ajuste le "
                                       "modèle entier sur les photos et le scan. Renvoie chaque volume ajusté et son "
                                       "état : mesuré, estimé ou deviné. `salle` est obligatoire au premier appel.",
         inputSchema=dict(type="object", additionalProperties=False, properties=dict(
             salle=dict(type="object", required=["contour", "sol", "plafond"], additionalProperties=False,
                        properties=dict(contour=_CONTOUR, sol=dict(type="number"), plafond=dict(type="number"))),
             volumes=dict(type="array", items=dict(
                 type="object", required=["nom", "categorie", "contour", "bas", "haut"], additionalProperties=False,
                 properties=dict(nom=dict(type="string"), categorie=dict(type="string", enum=list(CATEGORIES)),
                                 contour=_CONTOUR, bas=dict(type="number"), haut=dict(type="number"),
                                 suppose=dict(type="boolean", description="vrai si tu ne le vois pas bien")))),
             retirer=dict(type="array", items=dict(type="string"))))),
    dict(name="detailler", description="Étagère ou rayonnage ouvert : remplace le bloc plein d'un volume déjà posé par ses "
                                       "montants, ses tablettes et leur contenu. Pointe-les sur la façade, en pixels "
                                       "d'UNE photo agrandie ; le code corrige et vérifie sur les autres photos.",
         inputSchema=dict(type="object", required=["volume", "photo", "tablettes"], additionalProperties=False,
                          properties=dict(
             volume=dict(type="string"), photo=dict(type="string"),
             tablettes=dict(type="array", items=_PX, minItems=1, maxItems=20,
                            description="un point [x, y] sur la tranche de chaque tablette, au milieu de sa travée ; ni le dessus ni le "
                                        "bas du meuble ; une tablette par travée"),
             montants=dict(type="array", items=_PX, maxItems=20,
                           description="un point au milieu de chaque montant intermédiaire, sans les deux côtés"),
             rangees=dict(type="array", maxItems=60, description="blocs de livres ou de boîtes posés sur une tablette",
                          items=dict(type="object", required=["bas_gauche", "haut_droite"], additionalProperties=False,
                                     properties=dict(bas_gauche=_PX, haut_droite=_PX))),
             epaisseur=dict(type="number", description="épaisseur des planches en mètres (0.025 par défaut)")))),
    dict(name="comparer", description="Le modèle dessiné sur 1 à 4 photos : arêtes confirmées en vert, les autres en "
                                      "rouge.",
         inputSchema=dict(type="object", required=["photos"], additionalProperties=False, properties=dict(
             photos=dict(type="array", items=dict(type="string"), minItems=1, maxItems=4)))),
    dict(name="terminer", description="Fin du travail : bilan court pour l'utilisateur.",
         inputSchema=dict(type="object", required=["resume"], additionalProperties=False, properties=dict(
             resume=dict(type="string", description="ce qui a été modélisé, en 2 ou 3 phrases"),
             non_modelise=dict(type="array", items=dict(type="string"),
                               description="ce qui est visible mais n'a pas été modélisé, ou reste douteux")))),
]


def _log(*a):
    print("[vcap] AI enhance :", *a, file=sys.stderr if _MCP else sys.stdout, flush=True)


_MCP = False     # vrai dans le serveur d'outils : la sortie standard est réservée au protocole


class ErreurIA(Exception):
    """AI enhance n'a pas abouti ; le paquet scanné reste intact."""


# ---------------------------------------------------------------------------
# Lecture d'un paquet et de son dossier de travail
# ---------------------------------------------------------------------------

def _maillage(paquet, man):
    from .propre import lire_obj
    d = (man.get("venue") or {}).get("detailed") or {}
    nom = d.get("obj") or d.get("glb")
    if not nom:
        raise ErreurIA("le paquet n'a pas de modèle détaillé")
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(paquet) as z:
        f = z.extract(nom, tmp)
        if nom.endswith(".obj"):
            return lire_obj(f)
        import trimesh
        g = trimesh.load(f, force="mesh", process=False)
        G = np.asarray(g.vertices, float)
        return np.c_[G[:, 0], -G[:, 2], G[:, 1]], np.asarray(g.faces, np.int64)


def _regle(im, x0, y0, k, pas=None):
    """Ajoute des règles graduées (pixels de la photo entière) en haut et à gauche."""
    h, w = im.shape[:2]
    if pas is None:
        pas = next(p for p in (10, 20, 50, 100, 200, 500) if p * k >= 60)
    b = 34
    out = np.full((h + b, w + b, 3), 255, np.uint8)
    out[b:, b:] = im
    for v in range(int(np.ceil(x0 / pas)) * pas, int(x0 + w / k) + 1, pas):
        x = int((v - x0) * k) + b
        cv2.line(out, (x, b - 8), (x, b), (0, 0, 0), 1)
        cv2.putText(out, str(v), (x - 12, b - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 0), 1, cv2.LINE_AA)
    for v in range(int(np.ceil(y0 / pas)) * pas, int(y0 + h / k) + 1, pas):
        y = int((v - y0) * k) + b
        cv2.line(out, (b - 8, y), (b, y), (0, 0, 0), 1)
        cv2.putText(out, str(v), (1, y - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 0, 0), 1, cv2.LINE_AA)
    return out


# ---------------------------------------------------------------------------
# Session : état et outils
# ---------------------------------------------------------------------------

class Session:
    """Outils de l'IA sur un paquet. L'état est gardé dans <travail>/ia/etat.json : le serveur
    d'outils et le traitement sont deux programmes différents."""

    def __init__(self, paquet, travail, cfg):
        import pycolmap

        from .pipeline import Cam, Frame
        from .propre import echantillonner
        self.paquet, self.travail, self.cfg = paquet, travail, cfg
        self.dossier = os.path.join(travail, "ia")
        os.makedirs(self.dossier, exist_ok=True)
        with zipfile.ZipFile(paquet) as z:
            self.man = json.loads(z.read("manifest.json"))
        sp = os.path.join(travail, "sparse")
        recs = [pycolmap.Reconstruction(os.path.join(sp, d)) for d in sorted(os.listdir(sp))
                if os.path.exists(os.path.join(sp, d, "images.bin"))]
        rec = max(recs, key=lambda r: r.num_reg_images())
        cams = [Cam(im, rec.cameras[im.camera_id]) for im in rec.images.values()
                if (im.has_pose() if callable(getattr(im, "has_pose", None)) else getattr(im, "has_pose", True))]
        # photos que l'alignement a mal placées (écart avec l'iPhone) : elles tromperaient le calage
        f = os.path.join(travail, "photos_douteuses.json")
        if os.path.exists(f):
            with open(f, encoding="utf-8") as h:
                mauvaises = set(json.load(h))
            cams = [c for c in cams if c.name not in mauvaises]
        r = self.man["scale"]["repere"]
        self.photos = geo.Photos(cams, Frame(r["s"], np.array(r["A"]), np.array(r["t"])),
                                 os.path.join(travail, "images"))
        self.V, self.F = _maillage(paquet, self.man)
        P, N, _, _ = echantillonner(self.V, self.F, 400, 300_000, np.random.default_rng(0))
        self.scan = (P, N)
        # mode LiDAR : ces mesures placent aussi les volumes, là où la photogrammétrie n'a rien vu
        self.lidar = nettoyage.points_lidar(travail, self.photos.frame)
        if len(self.lidar[0]):
            self.scan = (np.r_[P, self.lidar[0]], np.r_[N, self.lidar[1]])
        self.etat = dict(salle=None, volumes={}, fini=None, appels=0, images=0)
        self._modele = self._bilan = None

    # --- état ---------------------------------------------------------------
    def charger(self):
        f = os.path.join(self.dossier, "etat.json")
        if os.path.exists(f):
            with open(f, encoding="utf-8") as h:
                self.etat = json.load(h)
        return self

    def sauver(self):
        f = os.path.join(self.dossier, "etat.json")
        with open(f + ".tmp", "w", encoding="utf-8") as h:
            json.dump(self.etat, h, ensure_ascii=False, indent=1)
        os.replace(f + ".tmp", f)

    def modele(self):
        if self._modele is None:
            s = self.etat["salle"]
            if s is None:
                raise ValueError("pas encore de modèle : appelle `modeliser` avec la salle")
            self._modele = geo.Modele(geo.Prisme("Salle", s["contour"], s["sol"], s["plafond"], "enveloppe", True),
                                      [geo.Prisme(v["nom"], v["contour"], v["bas"], v["haut"], v["categorie"],
                                                  suppose=v.get("suppose", False))
                                       for v in self.etat["volumes"].values()])
            for p, v in zip(self._modele.prismes[1:], self.etat["volumes"].values()):
                p.etagere = v.get("etagere")
        return self._modele

    def bilan(self):
        if self._bilan is None:
            m = self.modele()
            self._bilan = geo.bilan(m, self.photos, self.scan,
                                    coins=geo.rattacher(m, self.photos, self.etat.get("reperes", {}).values()))
        return self._bilan

    # --- premier message ----------------------------------------------------
    def accueil(self):
        """Ce que l'IA reçoit au départ : textes et images (BVR)."""
        n = min(self.cfg["photos_debut"], len(self.photos.cams))
        # photos variées : à chaque fois la plus éloignée (position et direction) des précédentes
        X = np.c_[self.photos.C, 2.0 * self.photos.axe]
        pris = [int(np.argmin(np.linalg.norm(X - X.mean(0), axis=1)))]
        d = np.linalg.norm(X - X[pris[0]], axis=1)
        while len(pris) < n:
            pris.append(int(d.argmax()))
            d = np.minimum(d, np.linalg.norm(X - X[pris[-1]], axis=1))
        r = self.man["room"]
        c = self.photos.cams[0]
        out = [f"Salle d'après le scan : largeur {r['width']:.2f} m (X de {-r['width'] / 2:.2f} à {r['width'] / 2:.2f}), "
               f"profondeur {r['depth']:.2f} m, hauteur {r['height']:.2f} m (à confirmer). "
               + ("Le LiDAR de l'iPhone complète le scan : les murs, le sol et le plafond proches s'y calent seuls. "
                  if len(self.lidar[0]) else "")
               + f"{len(self.photos.cams)} photos de {c.w} × {c.h} px, en voici {len(pris)}. Toutes les photos :\n"
               + " ".join(self._etiquette(q) for q in range(len(self.photos.cams)))]
        noms = [os.path.splitext(self.photos.cams[q].name)[0] for q in pris]
        for a in range(0, len(noms), 12):
            out += self.o_planche(noms[a:a + 12])
        return out

    def _etiquette(self, q):
        C, a = self.photos.C[q], self.photos.axe[q]
        cap = np.degrees(np.arctan2(a[0], a[1]))
        return (f"{os.path.splitext(self.photos.cams[q].name)[0]}({C[0]:.1f},{C[1]:.1f},{C[2]:.1f};"
                f"{cap:.0f}°,{np.degrees(np.arcsin(np.clip(a[2], -1, 1))):+.0f}°)")

    # --- outils -------------------------------------------------------------
    def appeler(self, nom, args):
        """Exécute un outil. Renvoie (liste de textes et d'images, erreur ?)."""
        f = getattr(self, "o_" + nom, None) if nom in {o["name"] for o in OUTILS} else None
        if f is None:
            return [f"outil inconnu : {nom}"], True
        try:
            out = f(**(args or {}))
            err = False
        except (ValueError, TypeError, KeyError, IndexError, np.linalg.LinAlgError) as e:
            out, err = [f"Erreur : {e}"], True
        self.etat["appels"] += 1
        self.etat["images"] += sum(not isinstance(x, str) for x in out)
        self.sauver()
        return out, err

    def o_planche(self, photos):
        L, k = 400, 4
        cases = []
        for nom in photos[:12]:
            q = self.photos.indice(nom)
            im = self.photos.image(q)
            im = cv2.resize(im, (L, round(L * im.shape[0] / im.shape[1])), interpolation=cv2.INTER_AREA)
            im = cv2.copyMakeBorder(im, 22, 0, 0, 0, cv2.BORDER_CONSTANT, value=(255, 255, 255))
            cv2.putText(im, self._etiquette(q).replace("°", ""), (4, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 0), 1,
                        cv2.LINE_AA)
            cases.append(im)
        h = max(c.shape[0] for c in cases)
        cases = [cv2.copyMakeBorder(c, 0, h - c.shape[0], 0, 0, cv2.BORDER_CONSTANT) for c in cases]
        k = min(k, len(cases))
        cases += [np.zeros_like(cases[0])] * (-len(cases) % k)
        return ["Étiquette : nom (x, y, z ; cap, inclinaison). Cap 0 = vers le fond (Y+), 90 = vers X+.",
                np.vstack([np.hstack(cases[a:a + k]) for a in range(0, len(cases), k)])]

    def o_photo(self, photo, zone=None):
        q = self.photos.indice(photo)
        h, w = self.photos.cams[q].h, self.photos.cams[q].w
        x0, y0, x1, y1 = (0, 0, w, h) if zone is None else [int(round(float(v))) for v in zone]
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if x1 - x0 < 20 or y1 - y0 < 20:
            raise ValueError("zone trop petite ou hors de la photo")
        k = min(self.cfg["image_px"] / max(x1 - x0, y1 - y0), 8.0)
        # agrandissement pris dans la photo d'origine : tous ses détails, pas ceux de la copie réduite
        im = self.photos.originale(q)
        r = im.shape[1] / w
        im = im[int(y0 * r):int(np.ceil(y1 * r)), int(x0 * r):int(np.ceil(x1 * r))]
        im = geo.eclaircir(cv2.resize(im, (round((x1 - x0) * k), round((y1 - y0) * k)),
                                      interpolation=cv2.INTER_AREA if k < r else cv2.INTER_CUBIC))
        return [_regle(im, x0, y0, k)]

    def o_reperer(self, reperes):
        out = []
        for r in reperes:
            try:
                X, s, e = geo.trianguler_reperes(self.photos, [(v["photo"], v["x"], v["y"]) for v in r["vues"]])
                self.etat.setdefault("reperes", {}).pop(r["nom"], None)
                if r.get("coin_de") and e.max() <= 8:      # il guidera l'ajustement, même mal fixé en profondeur
                    self.etat["reperes"][r["nom"]] = [r["coin_de"], [[v["photo"], v["x"], v["y"]]
                                                                         for v in r["vues"]]]
                out.append(f"{r['nom']} : ({X[0]:.3f}, {X[1]:.3f}, {X[2]:.3f}) ± {100 * s:.0f} cm ; écarts "
                           + ", ".join(f"{x:.0f}" for x in e) + " px" + ("  <- à revoir" if e.max() > 8 else ""))
            except ValueError as ex:
                out.append(f"{r['nom']} : {ex}")
        return ["\n".join(out)]

    def o_modeliser(self, salle=None, volumes=None, retirer=None):
        ancien = json.loads(json.dumps(dict(salle=self.etat["salle"], volumes=self.etat["volumes"])))
        try:
            if salle is not None:
                self.etat["salle"] = salle
            for n in retirer or []:
                if self.etat["volumes"].pop(n, None) is None:
                    raise ValueError(f"volume inconnu : {n}")
            for v in volumes or []:
                if v["categorie"] not in CATEGORIES:
                    raise ValueError(f"catégorie inconnue : {v['categorie']}")
                # même volume reposé un peu ailleurs : le détail de l'étagère le suit
                vieux = self.etat["volumes"].get(v["nom"], {})
                if vieux.get("etagere") and len(vieux["contour"]) == len(v["contour"]):
                    v = dict(v, etagere=vieux["etagere"])
                self.etat["volumes"][v["nom"]] = v
            if len(self.etat["volumes"]) > self.cfg["volumes_max"]:
                raise ValueError(f"plus de {self.cfg['volumes_max']} volumes")
            self._modele = self._bilan = None
            b = geo.caler(self.modele(), self.photos, self.scan,
                          reperes=self.etat.get("reperes", {}).values())
        except Exception:
            self.etat.update(ancien)
            self._modele = self._bilan = None
            raise
        self._bilan = b
        s = self.modele().prismes[0]
        self.etat["salle"] = dict(contour=s.coins().tolist(), sol=s.bas, plafond=s.haut)
        for p in self.modele().prismes[1:]:
            self.etat["volumes"][p.nom].update(contour=p.coins().tolist(), bas=p.bas, haut=p.haut)
        lignes = [f"Écart médian des arêtes : {b['ecart_median_px']} px."]
        for o in b["objets"]:
            f = [f"{n} {x['deplacement_cm']:+.0f} cm" for n, x in o["faces"].items()
                 if abs(x.get("deplacement_cm", 0)) >= 5 and not x["collee_a_la_salle"]]
            nm = [n for n, x in o["faces"].items() if not x["mesure"] and not x["collee_a_la_salle"]]
            lignes.append(f"- {o['nom']} : {o['etat']}, {o['aretes_confirmees_pct']} % d'arêtes confirmées ; contour "
                          + " ".join(f"({x:.2f}, {y:.2f})" for x, y in o["contour"])
                          + f" ; bas {o['bas']:.2f}, haut {o['haut']:.2f}"
                          + (" ; déplacé : " + ", ".join(f) if f else "")
                          + (" ; faces non mesurées : " + ", ".join(nm) if nm else ""))
        return ["\n".join(lignes)]

    def o_detailler(self, volume, photo, tablettes, montants=(), rangees=(), epaisseur=etg.EPAISSEUR_M):
        m = self.modele()
        e = etg.detailler(m, self.photos, volume, photo, tablettes, montants or (), rangees or (), epaisseur)
        p = next(p for p in m.prismes[1:] if p.nom == volume)
        etg.reculs(p, e, self.photos.frame, nettoyage.cartes(self.travail))
        self.etat["volumes"][volume]["etagere"] = p.etagere = e
        n = lambda t: f"{t['photos']} photo(s)" + (" <- deviné" if t["photos"] < 2 else "")  # noqa: E731
        return ["\n".join([f"{volume} : étagère détaillée."]
                          + [f"- tablette à z = {t['z']:.3f} m, confirmée par {n(t)}" for t in e["tablettes"]]
                          + [f"- montant à {t['s']:.3f} m du bord, confirmé par {n(t)}" for t in e["montants"]]
                          + [f"- rangée de {r['s0']:.2f} à {r['s1']:.2f} m, z {r['z0']:.2f} à {r['z1']:.2f}, recul "
                             f"{100 * r['recul']:.0f} cm {'mesuré' if r['mesure'] else 'deviné'}" for r in e["rangees"]])]

    def dessiner(self, q, epais=2):
        im = self.photos.image(q)
        for p in self.modele().prismes:
            if not p.etagere:
                continue
            f = etg.Facade(p, p.etagere["face"])
            if (self.photos.C[q][:2] - f.a) @ f.n < 0.1:
                continue
            for _, c, z0, z1, dv in etg.pieces(p, p.etagere):
                A = np.array([[*c[0], z0], [*c[1], z0], [*c[1], z1], [*c[0], z1]])      # cadre avant de la pièce
                X = np.concatenate([A[a] + np.linspace(0, 1, 8)[:, None] * (A[(a + 1) % 4] - A[a]) for a in range(4)])
                uv, z = self.photos.projeter(q, X)
                if (z > 0.1).all():
                    cv2.polylines(im, [np.round(uv * 8).astype(np.int32)], True, (40, 160, 255) if dv else (255, 200, 40), 1,
                                  cv2.LINE_AA, 3)
        for qq, k, e, f0, f1, ok in self.bilan()["_troncons"]:
            if qq != q:
                continue
            p = self.modele().prismes[k]
            S = p.sommets()
            a, b, _ = p.aretes()[e]
            X = S[a] + np.linspace(f0, f1, 6)[:, None] * (S[b] - S[a])
            uv, _ = self.photos.projeter(q, X)
            cv2.polylines(im, [np.round(uv * 8).astype(np.int32)], False, (60, 220, 60) if ok else (40, 40, 255),
                          epais, cv2.LINE_AA, 3)
        return im

    def o_comparer(self, photos):
        out = []
        for nom in photos[:4]:
            im = self.dessiner(self.photos.indice(nom))
            k = min(1.0, self.cfg["image_px"] / max(im.shape[:2]))
            out += [f"{nom} :", _regle(cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), 0, 0, k)]
        return out

    def o_terminer(self, resume, non_modelise=None):
        self.bilan()          # refuse de finir sans modèle
        self.etat["fini"] = dict(resume=resume, non_modelise=non_modelise or [])
        return ["Terminé."]


# ---------------------------------------------------------------------------
# Serveur d'outils (MCP, entrée/sortie standard)
# ---------------------------------------------------------------------------

def _contenu(items):
    out = []
    for x in items:
        if isinstance(x, str):
            out.append(dict(type="text", text=x))
        else:
            ok, b = cv2.imencode(".jpg", x, [cv2.IMWRITE_JPEG_QUALITY, 88])
            out.append(dict(type="image", mimeType="image/jpeg", data=base64.b64encode(b).decode()))
    return out


def servir_mcp(paquet, travail, cfg, entree=None, sortie=None):
    """Sert les outils jusqu'à la fermeture de l'entrée. Messages JSON-RPC, un par ligne."""
    global _MCP
    _MCP = True
    entree, sortie = entree or sys.stdin, sortie or sys.stdout
    session = None
    for ligne in entree:
        if not ligne.strip():
            continue
        m = json.loads(ligne)
        if "id" not in m:
            continue                       # notification : pas de réponse
        meth, p, rep = m.get("method"), m.get("params") or {}, dict(jsonrpc="2.0", id=m["id"])
        if meth == "initialize":
            rep["result"] = dict(protocolVersion=p.get("protocolVersion", "2025-06-18"), capabilities=dict(tools={}),
                                 serverInfo=dict(name="vcap", version="1"))
        elif meth == "ping":
            rep["result"] = {}
        elif meth == "tools/list":
            rep["result"] = dict(tools=OUTILS + [dict(
                name="commencer", description="À appeler en premier : dimensions, liste et planches des photos.",
                inputSchema=dict(type="object", properties={}, additionalProperties=False))])
        elif meth == "tools/call":
            if session is None:            # au premier appel : la connexion ne doit pas attendre
                session = Session(paquet, travail, cfg).charger()
            if p.get("name") == "commencer":
                r, err = session.accueil(), False
            else:
                r, err = session.appeler(p.get("name"), p.get("arguments"))
            rep["result"] = dict(content=_contenu(r), isError=err)
        else:
            rep["error"] = dict(code=-32601, message=f"méthode inconnue : {meth}")
        sortie.write(json.dumps(rep, ensure_ascii=False) + "\n")
        sortie.flush()


# ---------------------------------------------------------------------------
# Moteurs : qui fait tourner l'IA
# ---------------------------------------------------------------------------

def _claude():
    for c in (os.environ.get("VCAP_CLAUDE"), shutil.which("claude"), os.path.expanduser("~/.local/bin/claude"),
              os.path.expanduser("~/.claude/local/claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude",
              os.path.expanduser("~/.local/bin/claude.exe")):
        if c and os.path.isfile(c):
            return c
    raise ErreurIA("Claude Code introuvable sur ce poste. L'installer (claude.com/claude-code), puis lancer "
                   "`claude` une fois pour se connecter.")


def moteur_claude_code(paquet, travail, cfg):
    """Claude Code du poste, avec le compte de l'utilisateur. Il n'a que nos outils : ni fichiers,
    ni terminal, ni web, ni réglages ou extensions personnels."""
    exe = _claude()
    ia = os.path.join(travail, "ia")
    with open(os.path.join(ia, "reglages.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    base = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "vcap"]
    racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mcp = os.path.join(ia, "outils.json")
    with open(mcp, "w", encoding="utf-8") as f:
        json.dump(dict(mcpServers=dict(vcap=dict(
            command=base[0], args=base[1:] + ["--ia-serveur", os.path.abspath(paquet), os.path.abspath(travail)],
            env=dict(PYTHONPATH=racine, PYTHONUTF8="1")))), f)
    consignes = os.path.join(ia, "consignes.txt")
    with open(consignes, "w", encoding="utf-8") as f:
        f.write(CONSIGNES)
    cmd = [exe, "-p", "Modélise cette salle. Commence par l'outil `commencer`.", "--model", cfg["modele"],
           "--effort", cfg["effort"], "--system-prompt-file", consignes, "--mcp-config", mcp, "--strict-mcp-config",
           "--tools", "", "--allowedTools", "mcp__vcap", "--setting-sources", "", "--no-session-persistence",
           "--output-format", "json", "--max-budget-usd", str(cfg["plafond_usd"])]
    env = dict(os.environ, MCP_TIMEOUT="120000", MCP_TOOL_TIMEOUT="600000", MAX_MCP_OUTPUT_TOKENS="60000")
    kw = dict(creationflags=0x08000000) if os.name == "nt" else {}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ia, env=env,
                           stdin=subprocess.DEVNULL, timeout=60 * cfg["duree_max_min"], **kw)
    except subprocess.TimeoutExpired:
        return dict(arret=f"durée maximale atteinte ({cfg['duree_max_min']} min)")
    try:
        r = json.loads(p.stdout)
    except ValueError:
        raise ErreurIA(f"Claude Code a échoué (code {p.returncode}) : {(p.stderr or p.stdout).strip()[-400:]}") from None
    if isinstance(r, list):
        r = next((x for x in reversed(r) if x.get("type") == "result"), {})
    with open(os.path.join(ia, "claude.json"), "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1)
    u = r.get("usage") or {}
    return dict(arret=None if not r.get("is_error") and r.get("subtype") == "success"
                else str(r.get("result") or r.get("subtype"))[:300],
                tours=r.get("num_turns"), cout_equivalent_usd=r.get("total_cost_usd"),
                tokens=dict(entree=u.get("input_tokens"), cache_ecrit=u.get("cache_creation_input_tokens"),
                            cache_lu=u.get("cache_read_input_tokens"), sortie=u.get("output_tokens")))


MOTEURS = {"claude_code": moteur_claude_code}


# ---------------------------------------------------------------------------
# Étape complète
# ---------------------------------------------------------------------------

def finir(session, conso, cfg):
    """Écrit venue/modele_ia/ dans le paquet à partir de l'état de la session."""
    import trimesh

    from .propre import _nom_obj
    m, b = session.modele(), session.bilan()
    d = os.path.join(session.dossier, "modele_ia")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    with open(os.path.join(d, "modele_ia.obj"), "w", encoding="utf-8") as f:
        f.write("# vcap, AI enhance : volumes proposés par une IA, calés sur les photos. Mètres, Z vers le haut\n"
                "mtllib modele_ia.mtl\n")
        n = 1
        for p, o in zip(m.prismes, b["objets"]):
            V, (F, _) = p.sommets(), p.faces()
            if p.etagere:
                T = etg.maille(p, p.etagere)[0]
                V, F = T.reshape(-1, 3), np.arange(3 * len(T)).reshape(-1, 3)
            f.write(f"o {_nom_obj(p.nom)}\nusemtl {o['etat']}\n")
            f.writelines("v %.4f %.4f %.4f\n" % tuple(v) for v in V)
            f.writelines("f %d %d %d\n" % tuple(t + n) for t in F)
            n += len(V)
    with open(os.path.join(d, "modele_ia.mtl"), "w", encoding="utf-8") as f:
        for e, (bl, ve, ro) in TEINTES.items():
            f.write(f"newmtl {e}\nKd {ro / 255:.3f} {ve / 255:.3f} {bl / 255:.3f}\n\n")
    Vm, Fm, O = geo.surface_vue(m, session.photos)
    oui, non, n_cartes = nettoyage.voix(session.V[session.F].mean(1), session.photos.frame, nettoyage.cartes(session.travail))
    if not n_cartes:             # profondeurs absentes du dossier de travail : le scan est cru partout
        oui = non = None
    V, F, ia, q = geo.fusionner(session.V, session.F, Vm, Fm, O, m, oui, non, session.lidar)
    coul = np.where(ia[:, None], [235, 235, 230, 255], [120, 150, 190, 255]).astype(np.uint8)
    G = trimesh.Trimesh(np.c_[V[:, 0], V[:, 2], -V[:, 1]], F, face_colors=coul, process=False)
    G.export(os.path.join(d, "lieu_complete.glb"))
    M = grilles.du_paquet(session.paquet, session.man)       # barrières mesurées : gardées telles quelles
    if M:
        grilles.dans_glb(os.path.join(d, "lieu_complete.glb"), M)
    res = dict(version=1, moteur=cfg["moteur"], modele=cfg["modele"], consommation=conso, fusion=q,
               ecart_median_px=b["ecart_median_px"], objets=b["objets"], **(session.etat["fini"] or dict(
                   resume="Travail interrompu avant la fin : modèle partiel.", non_modelise=[])),
               termine=session.etat["fini"] is not None, appels=session.etat["appels"], images=session.etat["images"])
    with open(os.path.join(d, "modele_ia.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    man = session.man
    man.setdefault("venue", {})["ia"] = {k: f"venue/modele_ia/{v}" for k, v in dict(
        obj="modele_ia.obj", glb="lieu_complete.glb", json="modele_ia.json").items()}
    tmp = session.paquet + ".tmp"
    with zipfile.ZipFile(session.paquet) as zi, zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as zo:
        for it in zi.infolist():
            if it.filename != "manifest.json" and not it.filename.startswith("venue/modele_ia/"):
                zo.writestr(it, zi.read(it.filename))
        zo.writestr("manifest.json", json.dumps(man, indent=1, ensure_ascii=False))
        for f in sorted(os.listdir(d)):
            zo.write(os.path.join(d, f), f"venue/modele_ia/{f}")
    os.replace(tmp, session.paquet)
    return res


def enrichir(paquet, travail, cfg):
    """Étape AI enhance sur un paquet déjà écrit. En cas d'échec, le paquet reste tel quel."""
    c = cfg["ai_enhance"]
    if c["moteur"] not in MOTEURS:
        raise ErreurIA(f"moteur inconnu : {c['moteur']} (possibles : {', '.join(MOTEURS)})")
    if not os.path.isdir(os.path.join(travail or "", "sparse")):
        raise ErreurIA("dossier de travail absent : l'indiquer (--work), il contient la position des photos")
    ia = os.path.join(travail, "ia")
    os.makedirs(ia, exist_ok=True)
    if os.path.exists(os.path.join(ia, "etat.json")):      # repartir de zéro
        os.remove(os.path.join(ia, "etat.json"))
    _log(f"des photos du lieu sont envoyées à Claude ({c['modele']}), plafond {c['plafond_usd']:g} $")
    t0 = time.time()
    conso = MOTEURS[c["moteur"]](paquet, travail, c)
    conso["duree_s"] = round(time.time() - t0)
    s = Session(paquet, travail, c).charger()
    if s.etat["salle"] is None:
        raise ErreurIA(f"aucun modèle produit ({conso.get('arret') or 'arrêt sans raison donnée'})")
    r = finir(s, conso, c)
    et = [o["etat"] for o in r["objets"]]
    _log(", ".join(f"{et.count(k)} {k}(s)" for k in TEINTES) + f" ; {conso['duree_s']} s ; tokens {conso.get('tokens')}")
    if conso.get("arret"):
        _log(f"arrêté avant la fin : {conso['arret']}")
    return r
