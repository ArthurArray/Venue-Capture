#!/usr/bin/env python3
"""Versions des composants Venue Capture et garde-fous de publication.

Un seul endroit décrit chaque composant : où lire sa version, quels fichiers sont son code,
son journal, son tag de release. Utilisé par les workflows « Garde des versions » et
« Publier une release », et par Claude avant toute fusion (voir CLAUDE.md).

  python3 .github/scripts/versions.py liste                      versions actuelles
  python3 .github/scripts/versions.py garde --base A --head B    contrôle d'une PR
  python3 .github/scripts/versions.py publier --workflow NOM     infos de release (GITHUB_OUTPUT)
  python3 .github/scripts/versions.py notes COMPOSANT VERSION    extrait du journal
  python3 .github/scripts/versions.py fusion NUMERO [--fusionner]  vérifie (et fusionne) une PR
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass


def git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} : {r.stderr.strip()}")
    return r.stdout


def lire(ref: str, chemin: str) -> str | None:
    r = subprocess.run(["git", "show", f"{ref}:{chemin}"], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _toml_version(txt: str) -> str:
    return tomllib.loads(txt)["version"]


def _py_var(nom: str):
    def f(txt: str) -> str:
        m = re.search(rf'^{nom}\s*=\s*"([^"]+)"', txt, re.M)
        if not m:
            raise ValueError(f"{nom} introuvable")
        return m.group(1)
    return f


def _marketing(txt: str) -> str:
    m = re.search(r'MARKETING_VERSION:\s*"([^"]+)"', txt)
    if not m:
        raise ValueError("MARKETING_VERSION introuvable")
    return m.group(1)


def _swift_app(txt: str) -> str:
    m = re.search(r'static let app\s*=\s*"([^"]+)"', txt)
    if not m:
        raise ValueError("AppVersion.app introuvable")
    return m.group(1)


@dataclass
class Composant:
    cle: str
    nom: str
    fichier_version: str
    lecteur: object
    code: tuple[str, ...]          # préfixes de chemins : toucher l'un d'eux impose une nouvelle version
    journal: str
    tag: str | None = None         # préfixe de tag de release (None : pas de release à part)
    workflow: str | None = None    # nom du workflow de build qui produit les fichiers
    caches: str | None = None      # clés (sans le commit) des fichiers à publier, gardés dans le
                                   # cache Actions par le workflow de build sur main

    def version(self, ref: str) -> str | None:
        txt = lire(ref, self.fichier_version)
        return None if txt is None else self.lecteur(txt)


COMPOSANTS = [
    Composant(
        "addon", "Add-on Blender (ledwall_extension)",
        "addon/ledwall_extension/blender_manifest.toml", _toml_version,
        ("addon/ledwall_extension/",), "journaux/addon.md",
        tag="addon-v", workflow="Build add-on Blender", caches="addon"),
    Composant(
        "bureau", "Application bureau Venue Capture (Mac, Windows)",
        "traitement/venuecapture/packaging_info.py", _py_var("APP_VERSION"),
        ("traitement/vcap/", "traitement/venuecapture/", "traitement/packaging/",
         "traitement/requirements.txt", "traitement/requirements-build.txt"),
        "journaux/traitement.md",
        tag="desktop-v", workflow="Build bureau (Mac, Windows)",
        caches="bureau-mac-arm64,bureau-windows-x64"),
    Composant(
        "vcap", "Moteur de traitement vcap (embarqué dans l'application bureau)",
        "traitement/vcap/__init__.py", _py_var("__version__"),
        ("traitement/vcap/",), "journaux/traitement.md"),
    Composant(
        "ios", "App iPhone Venue Capture",
        "project.yml", _marketing,
        ("Sources/", "Resources/", "project.yml"), "journaux/app-iphone.md",
        tag="ios-v", workflow="Build iOS", caches="ios"),
]
PAR_CLE = {c.cle: c for c in COMPOSANTS}


def cle_version(v: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d+(\.\d+)*", v):
        raise ValueError(f"version illisible : {v!r} (attendu : 0.11.0)")
    return tuple(int(x) for x in v.split("."))


def tags_distants() -> set[str]:
    out = git("ls-remote", "--tags", "origin")
    return {l.split("refs/tags/")[1].removesuffix("^{}") for l in out.splitlines() if "refs/tags/" in l}


# ---------------------------------------------------------------- liste
def cmd_liste(a) -> int:
    for c in COMPOSANTS:
        print(f"{c.nom:62} {c.version(a.ref) or '?':10} {(c.tag or '') and c.tag + (c.version(a.ref) or '')}")
    return 0


# ---------------------------------------------------------------- garde
def cmd_garde(a) -> int:
    base = git("merge-base", a.base, a.head).strip()
    changes = [l for l in git("diff", "--name-only", f"{base}..{a.head}").splitlines() if l]
    tags = tags_distants()
    erreurs, notes = [], []

    # app iPhone : project.yml et Version.swift disent la même chose
    sw = lire(a.head, "Sources/App/Version.swift")
    if sw is not None and _swift_app(sw) != PAR_CLE["ios"].version(a.head):
        erreurs.append(f"App iPhone : project.yml dit {PAR_CLE['ios'].version(a.head)}, "
                       f"Sources/App/Version.swift dit {_swift_app(sw)} : les deux doivent être égaux.")

    for c in COMPOSANTS:
        vb, vh = c.version(base), c.version(a.head)
        touche = [f for f in changes if f.startswith(c.code)]
        if vh is None:
            erreurs.append(f"{c.nom} : version introuvable dans {c.fichier_version}.")
            continue
        try:
            kh = cle_version(vh)
            kb = cle_version(vb) if vb else None
        except ValueError as e:
            erreurs.append(f"{c.nom} : {e}")
            continue
        if kb is not None and kh < kb:
            erreurs.append(f"{c.nom} : la version recule ({vb} → {vh}). Pour revenir à un ancien "
                           f"état, on publie une NOUVELLE version (voir RETOUR-ARRIERE.md).")
        elif kb is not None and kh == kb:
            if touche:
                erreurs.append(f"{c.nom} : {len(touche)} fichier(s) de code modifié(s) "
                               f"({', '.join(touche[:3])}{'…' if len(touche) > 3 else ''}) "
                               f"sans nouvelle version (toujours {vh}). Monte la version.")
        else:
            notes.append(f"{c.nom} : {vb} → {vh}")
            if c.tag and f"{c.tag}{vh}" in tags:
                erreurs.append(f"{c.nom} : le tag {c.tag}{vh} existe déjà (version déjà publiée). "
                               f"Prends le numéro suivant.")
            ajout = git("diff", "-U0", f"{base}..{a.head}", "--", c.journal)
            titres = [l[1:] for l in ajout.splitlines() if l.startswith("+## ")]
            if not any(re.search(rf"(?<![\d.]){re.escape(vh)}(?![\d.])", t) for t in titres):
                erreurs.append(f"{c.nom} : {c.journal} n'a pas de nouveau titre « ## … {vh} … » "
                               f"décrivant cette version.")

    print("Changements de version :", *(notes or ["aucun"]), sep="\n  ")
    if erreurs:
        print("\nRefusé :", *erreurs, sep="\n  ✗ ")
        return 1
    print("\nOK : aucune version ne recule, aucune version publiée n'est réutilisée, "
          "chaque version nouvelle a son entrée de journal.")
    return 0


# ---------------------------------------------------------------- publier
def cmd_publier(a) -> int:
    trouves = [c for c in COMPOSANTS if c.workflow == a.workflow]
    if not trouves:
        raise SystemExit(f"workflow inconnu : {a.workflow}")
    c = trouves[0]
    v = c.version("HEAD")
    tag = f"{c.tag}{v}"
    deja = tag in tags_distants()
    cles = (c.caches or "").split(",")
    sortie = {"composant": c.cle, "nom": c.nom, "version": v, "tag": tag, "journal": c.journal,
              "cache1": cles[0], "cache2": cles[1] if len(cles) > 1 else "",
              "deja_publiee": str(deja).lower()}
    for k, val in sortie.items():
        print(f"{k}={val}")
    return 0


def section_journal(c: Composant, v: str, ref: str = "HEAD") -> str | None:
    txt = lire(ref, c.journal) or ""
    lignes, dedans, out = txt.splitlines(), False, []
    for l in lignes:
        if l.startswith("## "):
            if dedans:
                break
            dedans = bool(re.search(rf"(?<![\d.]){re.escape(v)}(?![\d.])", l))
        if dedans:
            out.append(l)
    return "\n".join(out).strip() or None


def cmd_notes(a) -> int:
    s = section_journal(PAR_CLE[a.composant], a.version)
    if s is None:
        print(f"(pas d'entrée {a.version} dans {PAR_CLE[a.composant].journal})", file=sys.stderr)
        return 1
    print(s)
    return 0


# ---------------------------------------------------------------- fusion
def gh(chemin: str, *opts: str):
    r = subprocess.run(["gh", "api", *opts, chemin], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"gh api {chemin} : {r.stderr.strip() or r.stdout.strip()}")
    return json.loads(r.stdout) if r.stdout.strip() else None


ATTENDUS = {"addon": "Build add-on Blender", "bureau": "Build bureau (Mac, Windows)", "ios": "Build iOS"}
GARDE = "Garde des versions"


def cmd_fusion(a) -> int:
    depot = a.depot
    pr = gh(f"repos/{depot}/pulls/{a.numero}")
    sha, refus = pr["head"]["sha"], []
    if pr["state"] != "open":
        refus.append(f"PR {pr['state']}")
    if pr["draft"]:
        refus.append("PR en brouillon")
    if pr["base"]["ref"] != "main":
        refus.append(f"base {pr['base']['ref']} au lieu de main")
    if pr["mergeable"] is not True:
        refus.append(f"pas fusionnable sans conflit (mergeable={pr['mergeable']})")
    comp = gh(f"repos/{depot}/compare/main...{sha}")
    if comp["behind_by"]:
        refus.append(f"en retard de {comp['behind_by']} commit(s) sur main : fusionner main dans la "
                     f"branche et attendre la CI (les versions sont vérifiées contre le main à jour)")

    runs = gh(f"repos/{depot}/actions/runs?head_sha={sha}&per_page=100")["workflow_runs"]
    # dernier run de chaque workflow pour ce commit
    dernier = {}
    for r in sorted(runs, key=lambda r: r["run_number"]):
        dernier[r["name"]] = r
    for nom, r in sorted(dernier.items()):
        etat = r["conclusion"] or r["status"]
        print(f"  {nom:36} {etat}")
        if r["status"] != "completed":
            refus.append(f"« {nom} » pas fini ({r['status']})")
        elif r["conclusion"] not in ("success", "skipped", "neutral"):
            refus.append(f"« {nom} » en échec ({r['conclusion']}) : {r['html_url']}")

    if GARDE not in dernier:
        refus.append(f"« {GARDE} » n'a pas tourné sur ce commit")
    fichiers, page = [], 1
    while True:
        lot = gh(f"repos/{depot}/pulls/{a.numero}/files?per_page=100&page={page}") or []
        fichiers += [f["filename"] for f in lot]
        if len(lot) < 100:
            break
        page += 1
    for cle, wf in ATTENDUS.items():
        c = PAR_CLE[cle]
        if any(f.startswith(c.code) for f in fichiers) and wf not in dernier:
            refus.append(f"code de « {c.nom} » modifié mais « {wf} » n'a pas tourné sur ce commit")
    checks = gh(f"repos/{depot}/commits/{sha}/check-runs?per_page=100")["check_runs"]
    for ch in checks:
        if ch["status"] != "completed" or ch["conclusion"] not in ("success", "skipped", "neutral"):
            refus.append(f"vérification « {ch['name']} » : {ch['conclusion'] or ch['status']}")

    if refus:
        print(f"\nPR #{a.numero} : fusion REFUSÉE", *refus, sep="\n  ✗ ")
        return 1
    print(f"\nPR #{a.numero} : fusion autorisée (commit {sha[:7]}).")
    if a.fusionner:
        # sha : GitHub refuse si un commit a été poussé entre la vérification et la fusion
        res = gh(f"repos/{depot}/pulls/{a.numero}/merge", "-X", "PUT",
                 "-f", f"sha={sha}", "-f", "merge_method=merge")
        print("Fusionnée :", res.get("sha"))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("liste"); x.add_argument("--ref", default="HEAD"); x.set_defaults(f=cmd_liste)
    x = s.add_parser("garde"); x.add_argument("--base", required=True); x.add_argument("--head", required=True)
    x.set_defaults(f=cmd_garde)
    x = s.add_parser("publier"); x.add_argument("--workflow", required=True); x.set_defaults(f=cmd_publier)
    x = s.add_parser("notes"); x.add_argument("composant", choices=PAR_CLE); x.add_argument("version")
    x.set_defaults(f=cmd_notes)
    x = s.add_parser("fusion"); x.add_argument("numero", type=int); x.add_argument("--fusionner", action="store_true")
    x.add_argument("--depot", default="ArthurArray/Venue-Capture"); x.set_defaults(f=cmd_fusion)
    a = p.parse_args()
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
