#!/usr/bin/env python3
"""Tiempo de juego: ajuste (prendido/apagado) y registro por día, sin GTK.
Todo en ~/.local/share/flipfrog/, fuera del repo. El registro lo escribe
solo playtime_tracker.py; el ajuste, el popup y install.sh. Sin archivo
de ajuste = apagado.

    playtime_store.py enable|disable"""

import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))
import common

DATA_DIR = os.path.expanduser("~/.local/share/flipfrog")
CONFIG_FILE = os.path.join(DATA_DIR, "playtime-config.json")
DATA_FILE = os.path.join(DATA_DIR, "playtime.json")


def _read(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(path)
    return data


def enabled():
    try:
        return bool(_read(CONFIG_FILE).get("enabled", False))
    except (OSError, ValueError):
        return False


def set_enabled(state):
    common.atomic_write(CONFIG_FILE, json.dumps({"enabled": bool(state)}))


def load_days():
    """{"2026-12-27": {"open": s, "played": s, "games": {clave: {"name",
    "open", "played"}}}}. El "open" del día no suma dos veces el rato con
    dos juegos abiertos."""
    try:
        return _read(DATA_FILE).get("days", {})
    except (OSError, ValueError):
        return {}


def load_days_for_update():
    """Como load_days, pero un archivo dañado se aparta en vez de
    sobrescribirse con un registro vacío."""
    try:
        return _read(DATA_FILE).get("days", {})
    except FileNotFoundError:
        return {}
    except ValueError:
        os.replace(DATA_FILE, DATA_FILE + ".bad")
        return {}


def save_days(days):
    common.atomic_write(DATA_FILE, json.dumps({"days": days}, ensure_ascii=False))


if __name__ == "__main__":
    if sys.argv[1:] not in (["enable"], ["disable"]):
        sys.exit(__doc__)
    set_enabled(sys.argv[1] == "enable")
