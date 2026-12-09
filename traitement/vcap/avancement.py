"""Avancement du traitement : étape x/total, pourcentage de l'étape, pourcentage global, temps
restant estimé.

Pour les calculs COLMAP d'un seul tenant (points des photos, appariement), COLMAP écrit lui-même
« Processed file [i/n] » ou « Processing block [i/n] » : l'application bureau lit ces lignes.

Le pourcentage global pèse chaque étape par sa durée habituelle ([avancement] poids des
réglages). Une étape sans mesure possible (calcul COLMAP d'un seul tenant) reste « en cours »
sans pourcentage : l'application bureau montre alors une barre animée.

Sorties :
- toujours, au début de chaque étape, une ligne lisible dans le journal :
  « [vcap] ── Étape 3/12 : Alignement des photos (global 18 %, reste ~6 min) » ;
- si VCAP_AVANCEMENT=json (mis par l'application bureau), des lignes
  « @@VCAP {"etape": 3, "total": 12, ...} » que l'application lit et ne montre pas.
"""
import json
import os
import time

# clé, nom affiché, poids par défaut (durées relatives d'un traitement complet type)
ETAPES = [
    ("preparation", "Préparation des photos", 2),
    ("points", "Points des photos", 6),
    ("appariement", "Appariement des photos", 10),
    ("alignement", "Alignement des photos", 12),
    ("repere", "Échelle et repère de la salle", 2),
    ("surfaces", "Textures des surfaces", 5),
    ("profondeurs", "Modèle détaillé : profondeurs", 25),
    ("maillage", "Modèle détaillé : fusion et maillage", 14),
    ("texture", "Modèle détaillé : simplification et texture", 8),
    ("controle", "Contrôle de fidélité", 6),
    ("propre", "Modèle propre (Depence)", 1),
    ("paquet", "Écriture du paquet", 3),
]


class Avancement:
    def __init__(self):
        self.actif = False

    def demarrer(self, poids=None, json_sortie=None):
        poids = poids or {}
        self.etapes = [(k, n, float(poids.get(k, w))) for k, n, w in ETAPES]
        self.total_poids = sum(w for _, _, w in self.etapes) or 1.0
        self.json = (os.environ.get("VCAP_AVANCEMENT", "") == "json") if json_sortie is None else json_sortie
        self.i = -1
        self.frac = None
        self.t0 = time.time()
        self.t_etape = self.t0
        self._dernier = (0.0, -1.0)
        self.actif = True

    def _global(self):
        fait = sum(w for _, _, w in self.etapes[:max(self.i, 0)])
        if 0 <= self.i < len(self.etapes):
            fait += self.etapes[self.i][2] * (self.frac or 0.0)
        return min(100.0, 100.0 * fait / self.total_poids)

    def _reste(self, g):
        ecoule = time.time() - self.t0
        if g < 3 or ecoule < 20:
            return None
        return ecoule * (100 - g) / g

    def _emettre(self, force=False):
        g = self._global()
        maintenant = time.time()
        pct = None if self.frac is None else round(100 * self.frac, 1)
        t, p = self._dernier
        if not force and maintenant - t < 1.0 and (pct is None or abs(pct - p) < 1.0):
            return
        self._dernier = (maintenant, pct if pct is not None else -1.0)
        if self.json:
            k, n, _ = self.etapes[self.i]
            r = self._reste(g)
            debut = 100.0 * sum(w for _, _, w in self.etapes[:self.i]) / self.total_poids
            d = dict(etape=self.i + 1, total=len(self.etapes), cle=k, nom=n, etape_pct=pct,
                     global_pct=round(g, 1), ecoule_s=round(maintenant - self.t0),
                     reste_s=None if r is None else round(r),
                     # pour l'appli : part de l'étape dans le global, si elle suit elle-même
                     # l'avancement d'un calcul COLMAP (lignes « Processed file [i/n] »)
                     global_debut_pct=round(debut, 2),
                     part_pct=round(100.0 * self.etapes[self.i][2] / self.total_poids, 2))
            print("@@VCAP " + json.dumps(d, ensure_ascii=False), flush=True)

    def etape(self, cle):
        """Commence l'étape `cle` ; les étapes sautées avant elle comptent comme faites."""
        if not self.actif:
            return
        j = next((i for i, (k, _, _) in enumerate(self.etapes) if k == cle), None)
        if j is None or j <= self.i:
            return
        self.i, self.frac, self.t_etape = j, None, time.time()
        g = self._global()
        r = self._reste(g)
        reste = "" if r is None else f", reste ~{_duree(r)}"
        print(f"[vcap] ── Étape {j + 1}/{len(self.etapes)} : {self.etapes[j][1]} (global {g:.0f} %{reste})",
              flush=True)
        self._emettre(force=True)

    def progres(self, fait, total):
        """Avancement dans l'étape en cours (fait sur total)."""
        if not self.actif or self.i < 0 or not total:
            return
        self.frac = max(0.0, min(1.0, fait / total))
        self._emettre()

    def fin(self):
        if not self.actif:
            return
        self.i, self.frac = len(self.etapes) - 1, 1.0
        self._emettre(force=True)
        self.actif = False


def _duree(s):
    s = int(s)
    if s < 90:
        return f"{max(s, 1)} s"
    m = round(s / 60)
    return f"{m} min" if m < 90 else f"{m // 60} h {m % 60:02d}"


AV = Avancement()
etape = AV.etape
progres = AV.progres
