# Revenir à une version précédente

Chaque version publiée de chaque composant a sa **GitHub Release** (onglet *Releases* du dépôt),
avec ses fichiers attachés. Une release n'est jamais remplacée : l'ancienne version reste
téléchargeable, même après une mauvaise version.

| Composant | Tag | Fichiers |
| --- | --- | --- |
| Add-on Blender | `addon-v0.11.0` | `ledwall_extension-0.11.0.zip` |
| Application bureau | `desktop-v0.7.0` | `VenueCapture-0.7.0-mac-arm64.zip`, `VenueCapture-0.7.0-windows-x64.zip` |
| App iPhone | `ios-v0.8.0` | `VenueCapture-0.8.0-<n>.ipa` |

Chaque release contient aussi `SHA256SUMS.txt` et, dans sa description, l'entrée du journal.

## 1. Tout de suite : réinstaller l'ancienne version (rien à changer dans le dépôt)

1. Dépôt GitHub → *Releases* → ouvrir la version voulue (ex. `addon-v0.10.0`) → télécharger.
2. Installer comme d'habitude :
   - **Add-on** : Blender → Préférences → Extensions → menu ⌄ → *Installer depuis le disque* →
     le zip (remplace la version installée). Si les mises à jour automatiques sont activées
     (dépôt d'extensions), décocher la mise à jour automatique le temps de corriger, sinon
     Blender reproposera la version la plus récente.
   - **Application bureau** : dézipper à côté (ou à la place) de l'ancienne ; les paquets `.vcap`
     et les réglages ne sont pas touchés.
   - **App iPhone** : réinstaller l'IPA avec Sideloadly (les captures déjà faites restent).

## 2. Ensuite : corriger le dépôt (par une PR, jamais en réécrivant l'historique)

Le dépôt ne revient jamais à un ancien numéro : on publie une **nouvelle** version qui
contient l'ancien code. Exemple : 0.11.0 est mauvaise, on veut le comportement de 0.10.0 →
on publie 0.11.1 = code de 0.10.0.

- **Annuler une PR fusionnée** : sur la page de la PR, bouton *Revert* → GitHub ouvre une PR
  d'annulation. Dans cette PR, remonter la version (0.11.0 → 0.11.1 : le revert l'aurait fait
  redescendre, la garde refuse) et ajouter l'entrée de journal
  `## 0.11.1 — <date>` « retour au comportement de 0.10.0 ».
  En ligne de commande : `git revert -m 1 <commit de fusion>`, puis même correction de version.
- **Repartir du code d'une release** : `git checkout addon-v0.10.0 -- addon/ledwall_extension`
  sur une branche, remettre le numéro suivant dans le manifeste, entrée de journal, PR.
- À la fusion, la release `addon-v0.11.1` est créée ; `addon-v0.11.0` reste en ligne (marquée
  mauvaise dans le journal), rien n'est effacé.

## Ce qui protège quoi

- **Garde des versions** (chaque PR) : version qui recule, numéro déjà publié, code modifié sans
  nouvelle version ou sans entrée de journal → PR refusée.
- **Fusion par Claude** : seulement via `versions.py fusion` (CI finie et verte, branche à jour).
- **Publier une release** (après chaque build réussi sur main) : crée la release d'une version
  qui n'en a pas ; si le tag existe, ne fait rien. Ne publie que des fichiers qui portent le bon
  numéro.
- Les builds ne laissent plus d'artefacts dans l'onglet *Actions* (quota de stockage) : les
  fichiers de main passent par le cache Actions (quelques jours) puis restent à vie dans les
  releases. Une PR compile sans rien garder : pour essayer une version, installer sa release.
- Anciennes versions d'avant ce système : zips gardés dans les fichiers du projet Claude
  (`ledwall/`), et historique complet dans `journaux/archive-2026-12-09.md`.
