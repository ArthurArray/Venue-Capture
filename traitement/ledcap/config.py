"""Réglages : defaults.toml < ledcap.toml du dossier de capture < --config."""
import copy
import os
import tomllib

HERE = os.path.dirname(__file__)


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load(capture_dir=None, extra=None, overrides=None, rapide=False):
    with open(os.path.join(HERE, "defaults.toml"), "rb") as f:
        cfg = tomllib.load(f)
    sources = ["defaults.toml"]
    if rapide:  # contrôle rapide sur place : avant le ledcap.toml du lieu, qui garde la main
        with open(os.path.join(HERE, "rapide.toml"), "rb") as f:
            _merge(cfg, tomllib.load(f))
        sources.append("rapide.toml")
    if capture_dir:
        p = os.path.join(capture_dir, "ledcap.toml")
        if os.path.isfile(p):
            with open(p, "rb") as f:
                _merge(cfg, tomllib.load(f))
            sources.append(p)
    if extra:
        with open(extra, "rb") as f:
            _merge(cfg, tomllib.load(f))
        sources.append(extra)
    if overrides:
        _merge(cfg, copy.deepcopy(overrides))
        sources.append("ligne de commande")
    cfg["_sources"] = sources
    return cfg
