# Règles pour Claude dans ce dépôt

Arthur laisse Claude fusionner lui-même ses PR, à une condition : **ne jamais perdre une ancienne
version ni la remplacer par une mauvaise.** Ces règles en découlent. Elles ne se contournent pas.

## Versions et journaux

| Composant | Version lue dans | Journal | Release |
| --- | --- | --- | --- |
| Add-on Blender | `addon/ledwall_extension/blender_manifest.toml` | `journaux/addon.md` | `addon-v<version>` |
| Application bureau (+ moteur vcap) | `traitement/venuecapture/packaging_info.py` (et `traitement/vcap/__init__.py`) | `journaux/traitement.md` | `desktop-v<version>` |
| App iPhone | `project.yml` `MARKETING_VERSION` = `Sources/App/Version.swift` | `journaux/app-iphone.md` | `ios-v<version>` |

- Tout changement de code d'un composant monte sa version et ajoute **en haut** de son journal
  un titre `## <version> — <date>` (traitement : `## bureau X · vcap Y — <date>`).
- Ne jamais redescendre une version, ne jamais réutiliser un numéro déjà publié (tag existant).
- Ne plus écrire dans `traitement/VERSIONS.md` (pointeur) ni dans `journaux/archive-*.md` (figé).
- Versions actuelles : `python3 .github/scripts/versions.py liste`.
- Le workflow « Garde des versions » vérifie tout cela sur chaque PR.

## Fusionner une PR

1. Mettre la branche à jour avec `main` (fusionner `origin/main` dans la branche) et pousser.
2. Attendre la fin de tous les workflows sur le dernier commit (ne pas boucler : finir le tour et
   attendre l'événement de la PR).
3. Fusionner **uniquement** par :
   `python3 .github/scripts/versions.py fusion <numéro> --fusionner`
   Le script refuse si : PR en brouillon ou en conflit, branche en retard sur main, un workflow
   pas fini ou en échec, « Garde des versions » absent, build du composant modifié absent. Il
   fusionne en donnant le commit vérifié : si quelqu'un pousse entre-temps, GitHub refuse.
4. Jamais de `--admin`, de force-push sur `main`, de suppression ou déplacement de tag, de
   modification ou suppression de release.
5. Après la fusion, vérifier que « Publier une release » a créé la release attendue (onglet
   Releases) et le dire à Arthur avec le lien. Si le build sur main échoue, aucune release n'est
   créée : corriger par une nouvelle PR avec une nouvelle version.
6. Une PR qu'Arthur a dit vouloir valider lui-même ne se fusionne pas.

## Revenir en arrière
Voir `RETOUR-ARRIERE.md`.
