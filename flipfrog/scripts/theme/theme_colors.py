#!/usr/bin/env python3
"""Leer y escribir los 8 colores de un tema (sin GTK). Lo usa el editor
de la galería (theme_gallery.py), único editor de colors.css.

Solo se reescriben las 8 líneas @define-color de PROPERTIES; el resto
del archivo (comentarios de wallpaper/preset, otras reglas) queda igual.
Todo se guarda como rgba(...), aunque viniera en rgb sin alpha."""

import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
THEMER_DIR = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "..", "themer"))
sys.path.insert(0, THEMER_DIR)
sys.path.insert(0, SCRIPT_DIR)
import wallpaper as wallpaper_state
import theme_preset

COLORS_CSS = os.path.join(THEMER_DIR, "colors.css")
THEMES_DIR = os.path.join(THEMER_DIR, "themes")
RELOAD_SCRIPT = os.path.join(THEMER_DIR, "reload.sh")
APPLY_SCRIPT = os.path.join(THEMER_DIR, "apply-theme.sh")
# Tema con cambios sin guardar que se aplica tal cual (apply-theme.sh
# acepta cualquier ruta).
PREVIEW_THEME = "/tmp/flipfrog-theme-unsaved.theme"

# myforegroundhover2: segundo color del degradado del reloj (clock/clock.py).
PROPERTIES = [
    "mybackground",
    "mybackgroundhover",
    "myborders",
    "myborders2",
    "myborderinactive",
    "myforeground",
    "myforegroundhover",
    "myforegroundhover2",
]

DEFINE_COLOR_RE = re.compile(r"@define-color\s+([\w-]+)\s+(rgba?)\(([^)]+)\)\s*;?")
WALLPAPER_PREFIX = "/* wallpaper:"


def parse_colors(content):
    """{nombre: {"r","g","b","a"}} de las PROPERTIES que traiga `content`;
    las que estaban en rgb() quedan con a=1.0."""
    colors = {}
    for line in content.splitlines():
        m = DEFINE_COLOR_RE.search(line)
        if not m or m.group(1) not in PROPERTIES:
            continue
        name, kind, raw = m.groups()
        try:
            parts = [float(p.strip()) for p in raw.split(",")]
        except ValueError:
            continue
        a = parts[3] if kind == "rgba" and len(parts) > 3 else 1.0
        colors[name] = {"r": parts[0], "g": parts[1], "b": parts[2], "a": a}
    return colors


def read_theme(fname):
    """(líneas, colores) de themes/<fname>, o (None, {})."""
    try:
        with open(os.path.join(THEMES_DIR, fname)) as f:
            content = f.read()
    except OSError:
        return None, {}
    return content.splitlines(), parse_colors(content)


def _clamp(n):
    return max(0, min(255, round(n)))


def to_css_value(value):
    a = max(0.0, min(1.0, value["a"]))
    return f"rgba({_clamp(value['r'])}, {_clamp(value['g'])}, {_clamp(value['b'])}, {a:.2f})"


def to_hex(value):
    return "#{:02x}{:02x}{:02x}".format(_clamp(value["r"]), _clamp(value["g"]), _clamp(value["b"]))


def same_colors(a, b):
    """Iguales tal como se escribirían (enteros y alpha a 2 decimales)."""
    return all(to_css_value(a[n]) == to_css_value(b[n]) for n in PROPERTIES if n in a and n in b)


def build_content(lines, colors):
    def update(line):
        m = DEFINE_COLOR_RE.search(line)
        if not m or m.group(1) not in colors:
            return line
        return f"@define-color {m.group(1)} {to_css_value(colors[m.group(1)])};"
    return "\n".join(update(line) for line in lines) + "\n"


def _atomic(path, content):
    """mkstemp + os.replace: apply-theme.sh/reload.sh pueden estar leyendo."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(content)
        os.replace(tmp, path)
    except BaseException:
        os.remove(tmp)
        raise


def _collapse(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def _strip_header(lines):
    """Sin las líneas de wallpaper/preset del principio."""
    lines = list(lines)
    if lines and lines[0].startswith(WALLPAPER_PREFIX):
        lines = lines[1:]
    if lines and lines[0].startswith(theme_preset.PREFIX):
        lines = lines[1:]
    return lines


def _with_header(lines, wallpaper, preset_line):
    head = [f"{WALLPAPER_PREFIX} {_collapse(wallpaper)} */"] if wallpaper else []
    return head + [preset_line] + _strip_header(lines)


def _preset_line_of(lines):
    """La línea preset que ya trae el tema (o la de "sin configuración")."""
    for line in lines[:2]:
        if line.startswith(theme_preset.PREFIX):
            return line
    return theme_preset.preset_line(None)


def theme_wallpaper(lines):
    if lines and lines[0].startswith(WALLPAPER_PREFIX):
        return os.path.expanduser(lines[0][len(WALLPAPER_PREFIX):].rstrip(" */").strip())
    return None


def overwrite_theme(fname, colors, with_preset, is_active):
    """Reescribe themes/<fname> con `colors`. Su línea wallpaper se
    conserva, salvo en el tema aplicado: ahí pasa a ser el fondo activo
    (así un tema guardado sin ella la recupera). with_preset: True guarda
    la configuración actual, False la quita, None conserva la que tenga."""
    path = os.path.join(THEMES_DIR, fname)
    with open(path) as f:
        lines = f.read().splitlines()
    wallpaper = theme_wallpaper(lines)
    if is_active:
        wallpaper = wallpaper_state.current_path() or wallpaper
    if with_preset is None:
        preset = _preset_line_of(lines)
    else:
        preset = theme_preset.preset_line(theme_preset.dump() if with_preset else None)
    _atomic(path, build_content(_with_header(lines, wallpaper, preset), colors))


def save_as_theme(name, base_lines, colors, wallpaper, with_preset):
    """Tema nuevo themes/<name>.theme con `colors` sobre `base_lines`.
    Nunca pisa uno existente (sufijo con fecha, como save-theme.sh).
    Devuelve el nombre de archivo."""
    os.makedirs(THEMES_DIR, exist_ok=True)
    fname = f"{name}.theme"
    if os.path.exists(os.path.join(THEMES_DIR, fname)):
        fname = f"{name}_{datetime.now():%Y%m%d-%H%M%S}.theme"
    preset = theme_preset.preset_line(theme_preset.dump() if with_preset else None)
    _atomic(os.path.join(THEMES_DIR, fname), build_content(_with_header(base_lines, wallpaper, preset), colors))
    return fname


def _luminance(rgb):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _over(top, bottom):
    """`top` (con su alpha) compuesto sobre `bottom` (rgb opaco)."""
    a = max(0.0, min(1.0, top["a"]))
    return tuple(top[k] * a + bottom[i] * (1 - a) for i, k in enumerate("rgb"))


def contrast_ratio(fg, bg, backdrop=(0, 0, 0)):
    """Contraste WCAG de `fg` sobre `bg`, con `bg` (translúcido en casi
    todos los temas) compuesto sobre `backdrop`: el color medio del fondo
    de pantalla, aproximación de lo que hay detrás del blur."""
    under = _over(bg, backdrop)
    l1, l2 = _luminance(_over(fg, under)), _luminance(under)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _rewrite_header(fname, wallpaper=None, preset=None):
    """Cambia solo la línea wallpaper y/o la preset de themes/<fname>; los
    colores del archivo quedan como estaban."""
    path = os.path.join(THEMES_DIR, fname)
    with open(path) as f:
        lines = f.read().splitlines()
    wall = wallpaper if wallpaper is not None else theme_wallpaper(lines)
    line = preset if preset is not None else _preset_line_of(lines)
    _atomic(path, "\n".join(_with_header(lines, wall, line)) + "\n")


def set_wallpaper(fname, wallpaper):
    _rewrite_header(fname, wallpaper=wallpaper)


def set_preset(fname, with_preset):
    """True: la configuración actual de la barra y Personalización;
    False: sin configuración."""
    _rewrite_header(fname, preset=theme_preset.preset_line(theme_preset.dump() if with_preset else None))


def write_colors_css(colors):
    """Solo los colores del tema aplicado + reload.sh (sin volver a poner
    el fondo ni la configuración, a diferencia de apply-theme.sh)."""
    with open(COLORS_CSS) as f:
        lines = f.read().splitlines()
    _atomic(COLORS_CSS, build_content(lines, colors))
    subprocess.run(["bash", RELOAD_SCRIPT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def write_unsaved(lines, colors):
    """Copia del tema con los cambios sin guardar, para aplicarla."""
    _atomic(PREVIEW_THEME, build_content(lines, colors))
    return PREVIEW_THEME


def apply_file(path):
    """apply-theme.sh desligado; devuelve el Popen para esperar si hace falta."""
    return subprocess.Popen(["bash", APPLY_SCRIPT, path], start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
