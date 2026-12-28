"""Grosor de la fuente global. Los .css no se reescriben: al cargarlos se
desplaza cada `font-weight` lo mismo que el texto normal (400), así los
títulos siguen más gruesos que el texto y volver a 400 deja todo igual.
Sin GTK."""
import json
import os
import re

import common

STATE_FILE = os.path.normpath(os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "..", "themer", "font-weight.json"))
NORMAL, BOLD = 400, 700
MIN_WEIGHT, MAX_WEIGHT = 100, 900
# Nombre en una descripción de Pango (dunstrc).
PANGO_NAMES = {100: "Thin", 200: "Ultra-Light", 300: "Light", 500: "Medium",
               600: "Semi-Bold", 700: "Bold", 800: "Ultra-Bold", 900: "Heavy"}

WEIGHT_RE = re.compile(r"(font-weight:\s*)(\d+|bold|normal)\b")
URL_RE = re.compile(r'url\("(?!/|\w+:)([^"]+)"\)')
GLOBAL_IMPORT_RE = re.compile(r'@import url\("[^"]*global\.css"\);')


def snap(value):
    """GTK3 solo acepta múltiplos de 100."""
    return max(MIN_WEIGHT, min(MAX_WEIGHT, round(int(value) / 100) * 100))


def load():
    try:
        with open(STATE_FILE) as f:
            return snap(json.load(f)["weight"])
    except (OSError, ValueError, TypeError, KeyError):
        return NORMAL


def save(value):
    common.atomic_write(STATE_FILE, json.dumps({"weight": snap(value)}))


def shifted(value, weight):
    return snap(value + weight - NORMAL)


def css_source(path, weight):
    with open(path) as f:
        css = f.read()

    def repl(m):
        value = {"bold": BOLD, "normal": NORMAL}.get(m.group(2)) or int(m.group(2))
        return f"{m.group(1)}{shifted(value, weight)}"

    css = WEIGHT_RE.sub(repl, css)
    # El tema GTK pone los botones en negrita.
    base = (f"window, tooltip {{ font-weight: {weight}; }}\n"
            f"button {{ font-weight: {shifted(BOLD, weight)}; }}")
    css = GLOBAL_IMPORT_RE.sub(lambda m: f"{m.group(0)}\n{base}", css, count=1)
    # Cargado desde memoria, las rutas relativas ya no tienen carpeta base.
    folder = os.path.dirname(os.path.abspath(path))
    return URL_RE.sub(lambda m: f'url("{os.path.normpath(os.path.join(folder, m.group(1)))}")', css)


def load_css(provider, path):
    weight = load()
    if weight == NORMAL:
        provider.load_from_path(path)
    else:
        provider.load_from_data(css_source(path, weight).encode())
