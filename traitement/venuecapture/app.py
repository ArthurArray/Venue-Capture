"""Fenêtre de Venue Capture (traitement) : choisir la capture, lancer, suivre, ouvrir le résultat.

Le traitement tourne dans un processus séparé (la ligne de commande `venuecapture-cli`,
ou `python -m vcap` hors exécutable) : la fenêtre reste réactive, « Arrêter » coupe net,
et tout le journal (y compris celui de COLMAP) est recopié dans journal.txt du dossier de travail.
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import zipfile
from tkinter import filedialog, messagebox, ttk

from vcap import FORMAT_VERSION, __version__

from .packaging_info import APP_VERSION

FROZEN = getattr(sys, "frozen", False)
PREFS = os.path.join(os.path.expanduser("~"), ".venuecapture", "app.json")
# Lignes de journal détaillé de COLMAP (glog) : « I20261205 09:21:13.123 … ».
GLOG = re.compile(r"^[IWE]\d{8} ")


def ressource(*p):
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *p)


COLMAP_AV = re.compile(r"(?:Processed file|Processing block) \[(\d+)/(\d+)\]")


def _duree(s):
    s = int(s)
    if s < 60:
        return f"{s} s"
    m, sec = divmod(s, 60)
    return f"{m} min {sec:02d} s" if m < 60 else f"{m // 60} h {m % 60:02d} min"


def commande_cli():
    if FROZEN:
        d = os.path.dirname(sys.executable)
        exe = "venuecapture-cli.exe" if os.name == "nt" else "venuecapture-cli"
        return [os.path.join(d, exe)]
    return [sys.executable, "-u", "-m", "vcap"]


def ouvrir(path):
    if sys.platform == "darwin":
        subprocess.Popen(["open", path])
    elif os.name == "nt":
        os.startfile(path)  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", path])


class App:
    def __init__(self, root):
        self.root = root
        self.proc = None
        self.q = queue.Queue()
        self.t0 = None
        self.journal = None
        root.title(f"Venue Capture {APP_VERSION} — traitement")
        root.minsize(760, 520)
        self.v = {k: tk.StringVar() for k in ("capture", "sortie", "travail", "config", "bande", "maitresse",
                                              "plan", "plan_echelle")}
        self.detail = tk.BooleanVar(value=False)
        self.etat = tk.StringVar(value="Prêt.")
        self._prefs_lire()

        f = ttk.Frame(root, padding=10)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)
        lignes = [
            ("Dossier de capture", "capture", self.choisir_capture, "Parcourir…"),
            ("Paquet .vcap à écrire", "sortie", self.choisir_sortie, "Enregistrer sous…"),
            ("Dossier de travail", "travail", self.choisir_travail, "Parcourir…"),
            ("Réglages .toml (facultatif)", "config", self.choisir_config, "Parcourir…"),
            ("Photo maîtresse (facultatif)", "maitresse", self.choisir_maitresse, "Choisir…"),
            ("Plan coté vu de dessus (facultatif)", "plan", self.choisir_plan, "Choisir…"),
        ]
        for i, (lab, key, cmd, txt) in enumerate(lignes):
            ttk.Label(f, text=lab).grid(row=i, column=0, sticky="w", pady=2)
            ttk.Entry(f, textvariable=self.v[key]).grid(row=i, column=1, sticky="ew", padx=6)
            ttk.Button(f, text=txt, command=cmd).grid(row=i, column=2, sticky="ew")
        r = len(lignes)
        ttk.Label(f, text="Bande à prolonger (m, facultatif)").grid(row=r, column=0, sticky="w", pady=2)
        bl = ttk.Frame(f)
        bl.grid(row=r, column=1, columnspan=2, sticky="ew", padx=6)
        ttk.Entry(bl, textvariable=self.v["bande"], width=8).pack(side="left")
        self.plan_info = tk.StringVar(value="")
        ttk.Label(bl, textvariable=self.plan_info, foreground="#666").pack(side="left", padx=(16, 6))
        self.b_echelle = ttk.Button(bl, text="Pointer l'échelle du plan…", command=self.pointer_echelle)
        self.b_echelle.pack(side="right")
        self._plan_maj()
        ttk.Label(f, text="Le dossier de travail garde l'alignement : relancer avec d'autres réglages "
                          "ne refait pas COLMAP.", foreground="#666").grid(row=r + 1, column=0, columnspan=3,
                                                                          sticky="w", pady=(2, 8))

        b = ttk.Frame(f)
        b.grid(row=r + 2, column=0, columnspan=3, sticky="ew")
        self.b_lancer = ttk.Button(b, text="Lancer le traitement", command=self.lancer)
        self.b_lancer.pack(side="left")
        self.b_rapide = ttk.Button(b, text="Contrôle rapide sur place", command=self.rapide)
        self.b_rapide.pack(side="left", padx=(6, 0))
        self.b_stop = ttk.Button(b, text="Arrêter", command=self.arreter, state="disabled")
        self.b_stop.pack(side="left", padx=6)
        # deuxième rangée : résultats et outils (une seule rangée était coupée sur un petit écran)
        b2 = ttk.Frame(f)
        b2.grid(row=r + 3, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.b_rapport = ttk.Button(b2, text="Voir le rapport", command=self.rapport)
        self.b_rapport.pack(side="left")
        ttk.Button(b2, text="Modèle propre (Depence)", command=self.modele_propre).pack(side="left", padx=6)
        ttk.Button(b2, text="Ouvrir le dossier du paquet", command=self.ouvrir_sortie).pack(side="left")
        ttk.Button(b2, text="Aperçu en direct…", command=self.apercu_direct).pack(side="left", padx=(6, 0))
        ttk.Button(b2, text="Mires à imprimer", command=lambda: ouvrir(ressource("impression"))).pack(side="right")
        ttk.Button(b2, text="Vérifier l'installation", command=self.verifier).pack(side="right", padx=6)
        ttk.Button(b2, text="Afficher les réglages", command=self.reglages).pack(side="right")
        if os.name == "nt" and FROZEN:
            ttk.Button(b2, text="Associer les .vcap", command=self.associer_vcap).pack(side="right", padx=(0, 6))

        j = ttk.Frame(f)
        j.grid(row=r + 4, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        f.rowconfigure(r + 4, weight=1)
        self.txt = tk.Text(j, height=18, wrap="word", font="TkFixedFont", state="disabled")
        sb = ttk.Scrollbar(j, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        self.txt.tag_configure("err", foreground="#b00020")
        self.txt.tag_configure("ok", foreground="#1b7f2a")

        # avancement : étape x/total, % de l'étape, % global, temps écoulé et restant
        av = ttk.Frame(f)
        av.grid(row=r + 5, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        av.columnconfigure(1, weight=1)
        self.av_etape = tk.StringVar(value="")
        self.av_etape_pct = tk.StringVar(value="")
        self.av_global = tk.StringVar(value="")
        ttk.Label(av, textvariable=self.av_etape, width=46).grid(row=0, column=0, sticky="w")
        self.pb_etape = ttk.Progressbar(av, mode="determinate", maximum=100)
        self.pb_etape.grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Label(av, textvariable=self.av_etape_pct, width=7).grid(row=0, column=2, sticky="e")
        ttk.Label(av, textvariable=self.av_global, width=46).grid(row=1, column=0, sticky="w")
        self.pb_global = ttk.Progressbar(av, mode="determinate", maximum=100)
        self.pb_global.grid(row=1, column=1, sticky="ew", padx=6, pady=(2, 0))
        self.av_anime = False
        self.av_dernier = None

        bas = ttk.Frame(f)
        bas.grid(row=r + 6, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(bas, text="Journal détaillé de COLMAP", variable=self.detail).pack(side="right")
        ttk.Label(bas, textvariable=self.etat).pack(side="left")
        self.ecrire(f"Venue Capture {APP_VERSION} — vcap {__version__}, format .vcap {FORMAT_VERSION}\n")
        root.protocol("WM_DELETE_WINDOW", self.fermer)
        root.after(100, self.pomper)

    # --- préférences -------------------------------------------------------
    def _prefs_lire(self):
        try:
            with open(PREFS, encoding="utf-8") as fh:
                for k, val in json.load(fh).items():
                    if k in self.v:
                        self.v[k].set(val)
        except (OSError, ValueError):
            pass

    def _prefs_ecrire(self):
        try:
            os.makedirs(os.path.dirname(PREFS), exist_ok=True)
            with open(PREFS, "w", encoding="utf-8") as fh:
                json.dump({k: v.get() for k, v in self.v.items()}, fh, ensure_ascii=False, indent=1)
        except OSError:
            pass

    # --- choix des fichiers ------------------------------------------------
    def choisir_capture(self):
        d = filedialog.askdirectory(title="Dossier de capture (export de l'app ou mode dossiers)",
                                    initialdir=self.v["capture"].get() or None)
        if not d:
            return
        d = os.path.normpath(d)
        self.v["capture"].set(d)
        self.v["maitresse"].set("")
        nom = os.path.basename(d)
        self.v["sortie"].set(os.path.join(os.path.dirname(d), nom + ".vcap"))
        self.v["travail"].set(os.path.join(os.path.dirname(d), nom + "_travail"))

    def choisir_sortie(self):
        p = filedialog.asksaveasfilename(title="Paquet .vcap", defaultextension=".vcap",
                                         filetypes=[("Paquet Venue Capture", "*.vcap"), ("Ancien paquet", "*.ledcap")])
        if p:
            self.v["sortie"].set(os.path.normpath(p))

    def choisir_travail(self):
        d = filedialog.askdirectory(title="Dossier de travail")
        if d:
            self.v["travail"].set(os.path.normpath(d))

    def choisir_maitresse(self):
        # photo face au futur mur LED, quand le mur est choisi après la capture ; vide = celle de la capture
        cap = self.v["capture"].get().strip()
        d = os.path.join(cap, "images") if os.path.isdir(os.path.join(cap, "images")) else (cap or None)
        p = filedialog.askopenfilename(title="Photo maîtresse (face au futur mur LED)", initialdir=d,
                                       filetypes=[("Photos", "*.jpg *.jpeg *.heic *.png"), ("Tous", "*")])
        if p:
            self.v["maitresse"].set(os.path.basename(p))

    def choisir_config(self):
        p = filedialog.askopenfilename(title="Réglages", filetypes=[("Réglages", "*.toml"), ("Tous", "*")])
        if p:
            self.v["config"].set(os.path.normpath(p))

    # --- journal -----------------------------------------------------------
    def ecrire(self, s, tag=None):
        self.txt.configure(state="normal")
        self.txt.insert("end", s, tag)
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def pomper(self):
        try:
            while True:
                kind, s = self.q.get_nowait()
                if kind == "ligne" and s.startswith("@@VCAP "):
                    self.avancement(s[7:])
                    continue
                if kind == "ligne" and self.av_dernier:
                    m = COLMAP_AV.search(s)
                    if m and self.av_dernier.get("cle") in ("points", "appariement"):
                        self.avancement_colmap(int(m.group(1)), int(m.group(2)))
                if kind == "ligne":
                    if self.journal:
                        self.journal.write(s)
                    if GLOG.match(s) and not self.detail.get():
                        continue
                    tag = "err" if ("ÉCHEC" in s or "Error" in s or "Traceback" in s) else (
                        "ok" if ("TOUT EST OK" in s or "paquet écrit" in s) else None)
                    self.ecrire(s, tag)
                    if s.startswith("[vcap]"):
                        self.etat.set(s[9:].strip()[:110])
                elif kind == "fin":
                    self.fin(s)
        except queue.Empty:
            pass
        if self.proc and self.t0:
            m, sec = divmod(int(time.time() - self.t0), 60)
            self.root.title(f"Venue Capture {APP_VERSION} — en cours ({m} min {sec:02d} s)")
        self.root.after(150, self.pomper)

    # --- avancement ---------------------------------------------------------
    def avancement_colmap(self, i, n):
        """Avancement d'un calcul COLMAP d'un seul tenant (ligne « Processed file [i/n] »)."""
        d = dict(self.av_dernier)
        f = max(0.0, min(1.0, i / max(n, 1)))
        d["etape_pct"] = round(100 * f, 1)
        d["global_pct"] = d.get("global_debut_pct", d["global_pct"]) + d.get("part_pct", 0) * f
        ec = time.time() - self.t0 if self.t0 else d.get("ecoule_s", 0)
        d["ecoule_s"] = ec
        g = d["global_pct"]
        d["reste_s"] = ec * (100 - g) / g if g >= 3 and ec >= 20 else None
        self.avancement(d)

    def avancement(self, texte):
        if isinstance(texte, dict):
            d = texte
        else:
            try:
                d = json.loads(texte)
            except ValueError:
                return
            self.av_dernier = d
        self.av_etape.set(f"Étape {d['etape']}/{d['total']} : {d['nom']}")
        p = d.get("etape_pct")
        if p is None:  # étape sans mesure (calcul COLMAP d'un seul tenant) : barre animée
            if not self.av_anime:
                self.pb_etape.configure(mode="indeterminate")
                self.pb_etape.start(15)
                self.av_anime = True
            self.av_etape_pct.set("…")
        else:
            if self.av_anime:
                self.pb_etape.stop()
                self.pb_etape.configure(mode="determinate")
                self.av_anime = False
            self.pb_etape["value"] = p
            self.av_etape_pct.set(f"{p:.0f} %")
        g = d.get("global_pct") or 0
        self.pb_global["value"] = g
        txt = f"Global {g:.0f} % · écoulé {_duree(d.get('ecoule_s') or 0)}"
        if d.get("reste_s") is not None:
            txt += f" · reste ~{_duree(d['reste_s'])}"
        self.av_global.set(txt)

    def avancement_raz(self, fini=None):
        if self.av_anime:
            self.pb_etape.stop()
            self.pb_etape.configure(mode="determinate")
            self.av_anime = False
        if fini:
            self.pb_etape["value"] = self.pb_global["value"] = 100
            self.av_etape_pct.set("100 %")
            self.av_global.set(fini)
        else:
            self.av_dernier = None
            self.pb_etape["value"] = self.pb_global["value"] = 0
            for v in (self.av_etape, self.av_etape_pct, self.av_global):
                v.set("")

    # --- traitement --------------------------------------------------------
    def _demarrer(self, args, journal=None):
        if self.proc:
            return
        cmd = commande_cli() + args
        self.ecrire("\n$ " + " ".join(f'"{a}"' if " " in a else a for a in cmd) + "\n")
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", VCAP_AVANCEMENT="json")
        self.avancement_raz()
        cwd = None if FROZEN else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         env=env, cwd=cwd, **kw)
        except OSError as e:
            self.ecrire(f"Impossible de lancer le traitement : {e}\n", "err")
            self.proc = None
            return
        self.journal = journal
        self.t0 = time.time()
        self.b_lancer.configure(state="disabled")
        self.b_rapide.configure(state="disabled")
        self.b_stop.configure(state="normal")

        def lire(p):
            for raw in iter(p.stdout.readline, b""):
                self.q.put(("ligne", raw.decode("utf-8", errors="replace").replace("\r\n", "\n")))
            self.q.put(("fin", p.wait()))

        threading.Thread(target=lire, args=(self.proc,), daemon=True).start()

    def fin(self, code):
        dt = time.time() - (self.t0 or time.time())
        self.proc = None
        self.t0 = None
        if self.journal:
            self.journal.close()
            self.journal = None
        self.b_lancer.configure(state="normal")
        self.b_rapide.configure(state="normal")
        self.b_stop.configure(state="disabled")
        self.root.title(f"Venue Capture {APP_VERSION} — traitement")
        if code == 0:
            self.etat.set(f"Terminé en {int(dt // 60)} min {int(dt % 60):02d} s.")
            if self.pb_global["value"] > 0:
                self.avancement_raz(f"Terminé en {_duree(dt)}")
        else:
            self.avancement_raz()
            self.etat.set(f"Arrêté ou en erreur (code {code}) après {int(dt // 60)} min. Voir le journal.")
            self.ecrire(f"\n— fin avec le code {code}\n", "err")

    def _args_capture(self):
        cap = self.v["capture"].get().strip()
        if not cap or not os.path.isdir(cap):
            messagebox.showerror("Venue Capture", "Choisissez d'abord le dossier de capture.")
            return None
        a = [cap]
        if self.v["config"].get().strip():
            a += ["--config", self.v["config"].get().strip()]
        bande = self.v["bande"].get().strip().replace(",", ".")
        if bande:
            try:
                float(bande)
            except ValueError:
                messagebox.showerror("Venue Capture", "Bande à prolonger : un nombre en mètres, par ex. 0.5")
                return None
            a += ["--bande", bande]
        if self.v["maitresse"].get().strip():
            a += ["--photo-maitresse", self.v["maitresse"].get().strip()]
        pa = self._args_plan()
        if pa is None:
            return None
        return a + pa

    # --- plan coté ---------------------------------------------------------
    def _args_plan(self):
        plan = self.v["plan"].get().strip()
        if not plan:
            return []
        if not os.path.isfile(plan):
            messagebox.showerror("Venue Capture", f"Plan introuvable :\n{plan}")
            return None
        a = ["--plan", plan]
        if not plan.lower().endswith(".dxf"):
            if not self.v["plan_echelle"].get().strip():
                messagebox.showinfo("Venue Capture", "Plan en PDF ou en image : pointez d'abord son échelle "
                                    "(deux points et leur distance réelle).")
                self.pointer_echelle()
                if not self.v["plan_echelle"].get().strip():
                    return None
            a += ["--plan-echelle", self.v["plan_echelle"].get().strip()]
        return a

    def _plan_maj(self):
        plan = self.v["plan"].get().strip()
        dxf = plan.lower().endswith(".dxf")
        if not plan:
            self.plan_info.set("")
        elif dxf:
            self.plan_info.set("Plan DXF : échelle lue dans le fichier, calage automatique")
        elif self.v["plan_echelle"].get().strip():
            d = self.v["plan_echelle"].get().split(",")[-1]
            self.plan_info.set(f"Échelle pointée ({d} m), calage automatique")
        else:
            self.plan_info.set("Échelle à pointer")
        self.b_echelle.configure(state="normal" if plan and not dxf else "disabled")

    def choisir_plan(self):
        p = filedialog.askopenfilename(
            title="Plan coté vu de dessus (DXF de préférence)",
            filetypes=[("Plans", "*.dxf *.pdf *.png *.jpg *.jpeg *.dwg"), ("Tous", "*")])
        if not p:
            return
        p = os.path.normpath(p)
        if p.lower().endswith(".dwg"):
            messagebox.showinfo("Venue Capture", "Un DWG ne se lit pas directement : enregistrez-le en DXF "
                                "(AutoCAD, BricsCAD, DraftSight : « Enregistrer sous… DXF », ou ODA File "
                                "Converter, gratuit), puis choisissez le .dxf.")
            return
        if p != self.v["plan"].get():
            self.v["plan_echelle"].set("")
        self.v["plan"].set(p)
        self._plan_maj()
        if not p.lower().endswith(".dxf") and not self.v["plan_echelle"].get():
            self.pointer_echelle()

    def pointer_echelle(self):
        plan = self.v["plan"].get().strip()
        if not plan:
            return
        try:
            img = image_plan(plan)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Venue Capture", f"Plan illisible : {e}")
            return
        PointerEchelle(self.root, img, self._echelle_pointee)

    def _echelle_pointee(self, pts, d):
        (x1, y1), (x2, y2) = pts
        self.v["plan_echelle"].set(f"{x1:.1f},{y1:.1f},{x2:.1f},{y2:.1f},{d:g}")
        self._plan_maj()
        self._prefs_ecrire()

    def lancer(self):
        a = self._args_capture()
        if a is None:
            return
        out = self.v["sortie"].get().strip()
        if not out:
            messagebox.showerror("Venue Capture", "Indiquez le paquet .vcap à écrire.")
            return
        work = self.v["travail"].get().strip()
        journal = None
        if work:
            os.makedirs(work, exist_ok=True)
            a += ["--work", work]
            journal = open(os.path.join(work, "journal.txt"), "a", encoding="utf-8")
            journal.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} — Venue Capture {APP_VERSION} =====\n")
        self._prefs_ecrire()
        self._demarrer(a + ["-o", out], journal)

    def rapide(self):
        """Traitement allégé, sur le lieu : la capture suffit-elle ? (verdict, zones à reprendre)"""
        a = self._args_capture()
        if a is None:
            return
        out = self.v["sortie"].get().strip()
        if out:
            out = os.path.splitext(out)[0] + "_controle.vcap"
        else:
            out = os.path.join(self.v["capture"].get().strip(), "controle_sur_place.vcap")
        work = self.v["travail"].get().strip()
        if work:
            os.makedirs(work, exist_ok=True)
            a += ["--work", work]
        self.ecrire("\nContrôle rapide sur place : traitement allégé, quelques minutes. "
                    f"Paquet de contrôle : {out}\n")
        self._demarrer(a + ["--rapide", "-o", out])

    def reglages(self):
        a = self._args_capture()
        if a is not None:
            self._demarrer(a + ["--afficher-reglages"])

    def verifier(self):
        self._demarrer(["--verifier"])

    def arreter(self):
        if self.proc and messagebox.askyesno("Venue Capture", "Arrêter le traitement en cours ?"):
            self.proc.kill()

    def ouvrir_sortie(self):
        out = self.v["sortie"].get().strip()
        d = os.path.dirname(out) if out else ""
        if d and os.path.isdir(d):
            ouvrir(d)

    def rapport(self):
        out = self.v["sortie"].get().strip()
        if not os.path.isfile(out):
            messagebox.showinfo("Venue Capture", "Pas encore de paquet : lancez d'abord le traitement.")
            return
        dest = self.v["travail"].get().strip() or os.path.dirname(out)
        os.makedirs(dest, exist_ok=True)
        with zipfile.ZipFile(out) as z:
            z.extract("rapport.html", dest)
            # images du contrôle de fidélité (cartes, photos témoins), lues par le rapport
            for n in z.namelist():
                if (n.startswith("fidelite/") and not n.endswith(".glb")) or n.endswith("modele_propre_dessus.png"):
                    z.extract(n, dest)
        ouvrir(os.path.join(dest, "rapport.html"))

    def modele_propre(self):
        """Sort le modèle propre (OBJ à objets nommés pour Depence) à côté du paquet ; le refait
        s'il manque (paquet d'une version antérieure) ou avec les réglages du moment (cotes)."""
        out = self.v["sortie"].get().strip()
        if not os.path.isfile(out):
            messagebox.showinfo("Venue Capture", "Pas encore de paquet : lancez d'abord le traitement.")
            return
        dest = os.path.splitext(out)[0] + "_modele_propre"
        with zipfile.ZipFile(out) as z:
            noms = [n for n in z.namelist() if n.startswith("venue/modele_propre/")]
            if noms and not messagebox.askyesno(
                    "Venue Capture", "Le paquet contient déjà un modèle propre.\n\nOui : l'ouvrir.\n"
                    "Non : le refaire avec les réglages actuels (par ex. cotes prises au télémètre)."):
                noms = []
            if noms:
                os.makedirs(dest, exist_ok=True)
                for n in noms:
                    with z.open(n) as src, open(os.path.join(dest, os.path.basename(n)), "wb") as dst:
                        dst.write(src.read())
                ouvrir(dest)
                return
        a = ["--modele-propre", out, "--dans-paquet", "-o", dest]
        pa = self._args_plan()
        if pa is None:
            return
        a += pa
        cfg = self.v["config"].get().strip() if "config" in self.v else ""
        if cfg:
            a += ["--config", cfg]
        self.ecrire(f"\nModèle propre : calcul depuis le paquet, sortie dans {dest}\n")
        self._demarrer(a)

    def associer_vcap(self):
        """Windows : icône des paquets .vcap et ouverture par l'application (pour l'utilisateur courant,
        sans droits administrateur ; aucune autre clé n'est touchée)."""
        import winreg
        exe = sys.executable
        ico = ressource("icones", "vcap-document.ico")
        try:
            for ext in (".vcap", ".ledcap"):
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{ext}") as k:
                    winreg.SetValue(k, "", winreg.REG_SZ, "VenueCapture.Paquet")
            base = r"Software\Classes\VenueCapture.Paquet"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base) as k:
                winreg.SetValue(k, "", winreg.REG_SZ, "Paquet Venue Capture")
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\DefaultIcon") as k:
                winreg.SetValue(k, "", winreg.REG_SZ, ico)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + r"\shell\open\command") as k:
                winreg.SetValue(k, "", winreg.REG_SZ, f'"{exe}" "%1"')
            import ctypes
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
            messagebox.showinfo("Venue Capture", "Les paquets .vcap s'ouvrent désormais avec Venue Capture.")
        except OSError as e:
            messagebox.showerror("Venue Capture", f"Association impossible : {e}")

    def ouvrir_paquet(self, chemin):
        self.v["sortie"].set(os.path.normpath(chemin))
        self.ecrire(f"\nPaquet ouvert : {chemin}\n« Voir le rapport » ou « Modèle propre (Depence) » "
                    "pour l'exploiter ; l'add-on Blender l'importe directement.\n", "ok")

    def apercu_direct(self):
        if getattr(self, "fen_direct", None) and self.fen_direct.win.winfo_exists():
            self.fen_direct.win.lift()
            return
        self.fen_direct = FenetreDirect(self.root)

    def fermer(self):
        if getattr(self, "fen_direct", None):
            self.fen_direct.arreter()
        if self.proc:
            if not messagebox.askyesno("Venue Capture", "Un traitement est en cours. L'arrêter et quitter ?"):
                return
            self.proc.kill()
        self._prefs_ecrire()
        self.root.destroy()


class FenetreDirect:
    """Aperçu en direct du scan (facultatif) : l'iPhone appairé envoie un aperçu chiffré pendant la capture."""

    def __init__(self, root):
        self.srv = None
        self.qr = None
        self.tunnel = None
        self.tunnel_vu = None
        self.vue = None
        self.adr = []
        self.win = tk.Toplevel(root)
        self.win.title("Aperçu en direct du scan")
        self.win.minsize(640, 420)
        f = ttk.Frame(self.win, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="L'iPhone garde tout le scan en pleine qualité ; il envoie en plus un aperçu "
                          "allégé, chiffré avec la clé de cet ordinateur, affiché en 3D pendant la capture.",
                  wraplength=600, foreground="#666").pack(anchor="w")
        haut = ttk.Frame(f)
        haut.pack(fill="x", pady=10)
        self.l_qr = ttk.Label(haut)
        self.l_qr.pack(side="left", padx=(0, 12))
        droite = ttk.Frame(haut)
        droite.pack(side="left", fill="both", expand=True)
        ttk.Label(droite, text="Appairer un iPhone : viser ce QR code avec l'appareil photo de l'iPhone, "
                               "puis toucher « Ouvrir dans Venue Capture ». À faire une seule fois par iPhone.",
                  wraplength=380).pack(anchor="w")
        self.infos = tk.StringVar(value="Arrêté.")
        ttk.Label(droite, textvariable=self.infos, font="TkFixedFont", justify="left").pack(anchor="w", pady=8)
        self.stats = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.stats, justify="left", wraplength=600).pack(anchor="w")
        b = ttk.Frame(f)
        b.pack(fill="x", pady=(10, 0))
        self.b_go = ttk.Button(b, text="Démarrer", command=self.basculer)
        self.b_go.pack(side="left")
        ttk.Button(b, text="Fenêtre d'aperçu 3D", command=self.page).pack(side="left", padx=6)
        ttk.Button(b, text="Dossier de l'aperçu", command=self.dossier).pack(side="left")
        ttk.Button(b, text="Nouvelle clé…", command=self.nouvelle_cle).pack(side="right")
        ttk.Label(f, text="iPhone en 4G : cet ordinateur ouvre un tunnel Cloudflare temporaire, sans compte. "
                          "Son adresse change à chaque démarrage : rescanner alors le QR code (la clé ne change "
                          "pas). Sur le même Wi-Fi, l'adresse locale du QR code suffit.",
                  wraplength=600, foreground="#666").pack(anchor="w", pady=(12, 0))
        self.win.protocol("WM_DELETE_WINDOW", self.fermer)
        self.basculer()
        self.win.after(1000, self.tic)

    def basculer(self, cle=None):
        from . import direct
        if self.srv:
            fichiers = self.arreter()
            self.infos.set("Arrêté." + (f"\n{len(fichiers)} fichiers PLY écrits\ndans le dossier de l'aperçu."
                                         if fichiers else ""))
            self.l_qr.configure(image="")
            self.b_go.configure(text="Démarrer")
            return
        try:
            self.srv = direct.Serveur(direct.PORT, cle or direct.Cle.charger(), direct.dossier_session()).demarrer()
        except OSError as e:
            self.infos.set(f"Impossible d'ouvrir le port {direct.PORT} :\n{e}")
            return
        self.adr = direct.adresses()
        self.tunnel = direct.Tunnel(self.srv.port).demarrer()
        self.tunnel_vu = None
        self._afficher()
        self.b_go.configure(text="Arrêter")
        self.page()

    def _afficher(self):
        """Infos et QR code ; refait quand l'adresse du tunnel arrive."""
        c = self.srv.direct.cle
        t = self.tunnel
        lignes = [f"Clé de cet ordinateur : {c.empreinte}", "(la même s'affiche sur l'iPhone appairé)", ""]
        if t and t.url:
            lignes.append("Tunnel Internet (4G) : prêt")
            lignes.append(t.url.replace("https://", ""))
        elif t and t.erreur:
            lignes.append(f"Pas de tunnel : {t.erreur}")
        else:
            lignes.append("Tunnel Internet (4G) : ouverture…")
        for nom, ip in self.adr:
            lignes.append(f"Adresse {nom:<13} {ip}")
        lignes.append(f"Port {self.srv.port}")
        self.infos.set("\n".join(lignes))
        urls = [t.url] if t and t.url else []
        self._qr(c.lien(urls + [ip for _, ip in self.adr], self.srv.port))

    def _qr(self, lien):
        import base64
        import io
        from . import direct
        try:
            buf = io.BytesIO()
            direct.qr_image(lien, 5).save(buf, "PNG")
            self.qr = tk.PhotoImage(data=base64.b64encode(buf.getvalue()).decode("ascii"))
            self.l_qr.configure(image=self.qr)
        except Exception as e:  # noqa: BLE001 — sans QR code, l'appairage reste possible par le lien
            self.l_qr.configure(text=f"QR code indisponible ({e})")

    def nouvelle_cle(self):
        from . import direct
        if not messagebox.askyesno("Nouvelle clé", "Créer une nouvelle clé pour cet ordinateur ?\n\n"
                                   "Les iPhones déjà appairés ne pourront plus envoyer d'aperçu tant qu'ils "
                                   "n'auront pas scanné le nouveau QR code.", parent=self.win):
            return
        cle = direct.Cle.charger(nouvelle=True)
        if self.srv:
            self.arreter()
        self.basculer(cle)

    def arreter(self):
        if self.vue and self.vue.poll() is None:
            self.vue.terminate()
        self.vue = None
        if self.tunnel:
            self.tunnel.arreter()
            self.tunnel = None
        if not self.srv:
            return []
        srv, self.srv = self.srv, None
        try:
            return srv.arreter()
        except OSError:
            return []

    def page(self):
        """Vue 3D dans une fenêtre de l'application (processus à part, voir vue_apercu.py)."""
        if not self.srv:
            return
        if self.vue and self.vue.poll() is None:
            return  # déjà ouverte
        url = self.srv.url_locale
        if FROZEN:
            cmd = [sys.executable, "--vue-apercu", url]
        else:
            cmd = [sys.executable, "-m", "venuecapture.vue_apercu", url]
        try:
            self.vue = subprocess.Popen(cmd, cwd=None if FROZEN else os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))))
        except OSError:
            import webbrowser
            webbrowser.open(url)

    def dossier(self):
        if self.srv and self.srv.direct.dossier:
            ouvrir(self.srv.direct.dossier)
        else:
            from . import direct
            os.makedirs(direct.RACINE, exist_ok=True)
            ouvrir(direct.RACINE)

    def tic(self):
        if not self.win.winfo_exists():
            return
        if self.srv:
            etat_tunnel = (self.tunnel.url, self.tunnel.erreur) if self.tunnel else None
            if etat_tunnel != self.tunnel_vu:
                self.tunnel_vu = etat_tunnel
                self._afficher()
            d = self.srv.direct
            with d.lock:
                s = d.courante.resume() if d.courante else None
            txt = "En attente de l'iPhone…"
            if s:
                age = s["dernier_paquet_s"]
                txt = (f"{s['capture']} · repère {s['repere']} : {s['photos']} photos, {s['images']} images, "
                       f"{s['cubes']} cubes ; dernier envoi il y a {age:.0f} s, {s['debit_ko_s']} ko/s")
            if d.refus and d.dernier_refus:
                t, ip, why = d.dernier_refus
                txt += f"\n{d.refus} envoi(s) refusé(s), dernier de {ip} il y a {time.time() - t:.0f} s : {why}"
            self.stats.set(txt)
        self.win.after(1000, self.tic)

    def fermer(self):
        self.arreter()
        self.win.destroy()


PLAN_DPI = 200  # PDF rendu comme par vcap ([plan] dpi) : les pixels pointés valent pour lui


def image_plan(path):
    """Image du plan telle que vcap la lit (PDF : 1re page à PLAN_DPI)."""
    from PIL import Image
    if path.lower().endswith(".pdf"):
        import pypdfium2 as pdfium
        return pdfium.PdfDocument(path)[0].render(scale=PLAN_DPI / 72).to_pil().convert("RGB")
    with Image.open(path) as im:
        return im.convert("RGB")


class PointerEchelle:
    """Deux clics sur le plan (chacun affiné dans une loupe), puis la distance réelle."""

    def __init__(self, root, img, fini):
        from PIL import ImageTk
        self.img, self.fini, self.pts = img, fini, []
        self.w = tk.Toplevel(root)
        self.w.title("Échelle du plan : cliquez deux points dont vous connaissez la distance")
        W, H = img.size
        self.f = min(1.0, 1100 / W, 720 / H)
        self.tkimg = ImageTk.PhotoImage(img.resize((max(1, int(W * self.f)), max(1, int(H * self.f)))))
        self.c = tk.Canvas(self.w, width=self.tkimg.width(), height=self.tkimg.height(), cursor="crosshair")
        self.c.pack()
        self.c.create_image(0, 0, anchor="nw", image=self.tkimg)
        self.msg = tk.StringVar(value="Point 1 : cliquez près d'un coin ou d'un bout de cote, puis précisez dans la loupe.")
        ttk.Label(self.w, textvariable=self.msg).pack(anchor="w", padx=8, pady=6)
        self.c.bind("<Button-1>", self.clic)

    def clic(self, ev):
        x, y = ev.x / self.f, ev.y / self.f
        self.loupe(x, y)

    def loupe(self, x, y, r=110, z=3):
        from PIL import ImageTk
        W, H = self.img.size
        x0, y0 = int(max(0, min(W - 2 * r, x - r))), int(max(0, min(H - 2 * r, y - r)))
        crop = self.img.crop((x0, y0, x0 + 2 * r, y0 + 2 * r)).resize((2 * r * z, 2 * r * z))
        lw = tk.Toplevel(self.w)
        lw.title("Loupe : cliquez le point exact")
        lw.tkimg = ImageTk.PhotoImage(crop)
        c = tk.Canvas(lw, width=2 * r * z, height=2 * r * z, cursor="crosshair")
        c.pack()
        c.create_image(0, 0, anchor="nw", image=lw.tkimg)
        lw.grab_set()

        def ok(ev):
            px, py = x0 + ev.x / z, y0 + ev.y / z
            lw.destroy()
            self.pts.append((px, py))
            X, Y = px * self.f, py * self.f
            self.c.create_oval(X - 5, Y - 5, X + 5, Y + 5, outline="#e0201e", width=2)
            if len(self.pts) == 1:
                self.msg.set("Point 2 : l'autre extrémité de la distance connue.")
                return
            (a, b), (c2, d2) = self.pts
            self.c.create_line(a * self.f, b * self.f, c2 * self.f, d2 * self.f, fill="#e0201e", width=2)
            from tkinter import simpledialog
            dist = simpledialog.askfloat("Échelle du plan", "Distance réelle entre les deux points (m) :",
                                         parent=self.w, minvalue=0.01)
            if dist:
                self.fini(self.pts, dist)
                self.w.destroy()
            else:
                self.pts = []
                self.c.delete("all")
                self.c.create_image(0, 0, anchor="nw", image=self.tkimg)
                self.msg.set("Recommencez : point 1.")

        c.bind("<Button-1>", ok)


def main():
    root = tk.Tk()
    try:  # icône de la fenêtre (Windows, Linux ; le Mac prend celle de l'application)
        root.iconphoto(True, tk.PhotoImage(file=ressource("icones", "VenueCapture-256.png")))
    except (tk.TclError, OSError):
        pass
    try:
        ttk.Style().theme_use("aqua" if sys.platform == "darwin" else ("vista" if os.name == "nt" else "clam"))
    except tk.TclError:
        pass
    app = App(root)
    # paquet .vcap ouvert depuis le Finder / l'Explorateur (double-clic, glisser sur l'icône)
    if sys.platform == "darwin":
        root.createcommand("::tk::mac::OpenDocument", lambda *fichiers: app.ouvrir_paquet(fichiers[0]))
    for x in sys.argv[1:]:
        if x.lower().endswith((".vcap", ".ledcap")) and os.path.isfile(x):
            app.ouvrir_paquet(x)
            break
    root.mainloop()


if __name__ == "__main__":
    main()
