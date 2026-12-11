"""vcap : moteur de traitement Venue Capture (captures guidées -> paquet .vcap).

Avant la 0.8.0, ce moteur s'appelait « ledcap » et ses paquets « .ledcap » : ces anciens
paquets et l'ancien fichier de réglages ledcap.toml restent lus.

Versions (voir VERSIONS.md) :
  vcap            __version__      moteur de traitement
  format .vcap    FORMAT_VERSION   paquet lu par l'add-on Blender (>= 0.9.1 pour .vcap)
"""

__version__ = "0.12.0"
FORMAT_VERSION = 1
