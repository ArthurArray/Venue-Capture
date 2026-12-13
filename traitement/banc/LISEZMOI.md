# Banc de mesure de la qualité des scans

But : savoir tout de suite si une version du moteur `vcap` scanne mieux ou moins bien que la
précédente, sans iPhone, sur des scènes dont on connaît la vraie forme.

## Scènes (`scenes.toml`)

| Scène | Ce qu'elle teste | Banc court |
| --- | --- | --- |
| `salle_app` | salle de synthèse 6 × 8 m (gradin, régie, pilier), capture de l'app : la référence | oui |
| `salle_difficile` | la même avec écran LED allumé dont l'image change, sol brillant, 30 % de photos sombres, 20 % bougées | oui |
| `salle_unie` | murs et plafond peints unis (presque sans texture) | non |
| `salle_sans_app` | photos seules (ni gravité, ni AR, mires ignorées) + une cote connue : le cas « appareil photo ou drone » | oui |
| `eth3d_office`, `eth3d_kicker`, `eth3d_terrains` | vraies pièces ETH3D : photos d'appareil reflex, scan laser comme vérité ; photos seules + une cote | kicker |

ETH3D : www.eth3d.net (Schöps et al., CVPR 2017), données sous licence CC BY-NC-SA 4.0 ;
téléchargées par la CI, jamais copiées dans le dépôt.

## Notes (`noter.py`)

- **photos alignées** (%) ;
- **échelle** (%) : erreur d'échelle du paquet, mesurée en recalant les positions des photos sur les
  vraies ; **poses** (cm) : écart médian des photos après ce recalage ;
- **précision à τ** : part du modèle détaillé à moins de τ de la vraie surface ; **complétude à
  τ** : part de la vraie surface (vue par une photo) à moins de τ du modèle ; **F-score**, leur
  moyenne harmonique, à 2, 5 et 10 cm. La géométrie est notée après recalage complet : elle ne
  dépend pas de l'erreur d'échelle, notée à part.

## Lancer

    pip install -r requirements.txt scipy rtree
    export BANC_DONNEES=~/vcap-banc          # rendus et téléchargements gardés ici
    export BANC_BLENDER_PY=~/bpy311/bin/python   # Python 3.11 avec bpy==4.5.3 (rendu des salles)
    SYNTH_RAPIDE=1 SYNTH_RES=1600x1200 python banc/banc.py preparer --court
    python banc/banc.py lancer --court --sortie resultats
    python banc/banc.py comparer resultats/resultats.json banc/reference.json

`--scenes a,b` pour choisir. Durées sur un runner GitHub (4 cœurs, sans GPU) : rendu d'une salle
de synthèse ~3 min, une scène ~15 à 40 min selon le nombre de photos.

## Quand la version change

Le workflow « Banc de qualité » compare à `reference.json` et échoue si une note baisse au-delà de
`tolerances.toml`. Si la baisse est voulue (échange contre autre chose de mieux, expliqué dans la
PR) ou si la version est meilleure, recopier le `resultats.json` affiché par le run dans
`reference.json`, dans la même PR.
