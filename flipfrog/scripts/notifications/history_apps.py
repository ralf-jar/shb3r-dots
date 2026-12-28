#!/usr/bin/env python3
"""Qué aplicaciones pueden notificar. Una app silenciada no se muestra
(`skip_display`) ni queda en el historial (`history_ignore`). Las reglas
de dunst van en dunstrc.d/, aparte de dunstrc. Sin GTK."""
import json
import os
import re
import subprocess
import sys
import threading

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))
import common

STATE_FILE = os.path.join(SCRIPT_DIR, "history-apps.json")
RULES_FILE = os.path.normpath(os.path.join(
    SCRIPT_DIR, "..", "..", "..", "dunst", "dunstrc.d", "flipfrog-history.conf"))
_lock = threading.Lock()


def load():
    """{"seen": [apps que han notificado], "ignored": [apps silenciadas]}"""
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        return {k: sorted(set(data.get(k, [])), key=str.casefold) for k in ("seen", "ignored")}
    except (OSError, ValueError, AttributeError, TypeError):
        return {"seen": [], "ignored": []}


def _save(state):
    common.atomic_write(STATE_FILE, json.dumps(
        {k: sorted(set(v), key=str.casefold) for k, v in state.items()}, ensure_ascii=False, indent=2))


def remember(apps):
    """Suma a la lista las apps del historial que aún no estaban."""
    with _lock:
        state = load()
        new = {a for a in apps if a} - set(state["seen"])
        if new:
            state["seen"] += new
            _save(state)


def _pattern(app):
    """dunst compara con comodines de shell: los caracteres especiales
    pasan a `?` (cualquier carácter)."""
    return re.sub(r'[*?\[\]\\"\x00-\x1f]', "?", app)


def _rules(ignored):
    return "".join(f'[flipfrog_history_{i}]\n    appname = "{_pattern(app)}"\n'
                   "    skip_display = yes\n    history_ignore = yes\n\n"
                   for i, app in enumerate(ignored))


def set_allowed(app, allowed):
    with _lock:
        state = load()
        ignored = set(state["ignored"])
        (ignored.discard if allowed else ignored.add)(app)
        state["ignored"] = sorted(ignored, key=str.casefold)
        _save(state)
        common.atomic_write(RULES_FILE, _rules(state["ignored"]))
        subprocess.run(["dunstctl", "reload"], capture_output=True, timeout=3)
