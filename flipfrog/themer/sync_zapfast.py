#!/usr/bin/env python3
"""Sincroniza ZapFast (WhatsApp) con colors.css: genera
`~/.config/zapfast/themes/Flipfrog.json` (paleta "Flipfrog" del selector
de temas de la app). ZapFast vigila esa carpeta y recarga sola; además se
llama `zapfast reload-themes`, que solo toca una instancia abierta.
La paleta se elige una vez en Ajustes → Apariencia → Tema."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.expanduser("~/.config/flipfrog/scripts"))
import common

THEMER_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, THEMER_DIR)
from sync_btop import parse_colors

CSS_PATH = os.path.join(THEMER_DIR, "colors.css")
ZAPFAST_DIR = os.path.expanduser("~/.config/zapfast")
THEME_PATH = os.path.join(ZAPFAST_DIR, "themes", "Flipfrog.json")


def flatten(color, under=(0, 0, 0)):
    r, g, b, a = color
    return tuple(round(c * a + u * (1 - a)) for c, u in zip((r, g, b), under))


def mix(a, b, amount):
    return tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def hexcolor(rgb, alpha=None):
    out = "#" + "".join(f"{c:02x}" for c in rgb)
    return out + f"{round(alpha * 255):02x}" if alpha is not None else out


def build_theme(colors):
    bg_alpha = colors["mybackground"][3]
    base = flatten(colors["mybackground"])
    fg = flatten(colors["myforeground"])
    accent = flatten(colors["myforegroundhover"])
    accent2 = flatten(colors["myforegroundhover2"])
    hover = flatten(colors["mybackgroundhover"], base)
    outline = flatten(colors["myborderinactive"], base)
    luminance = sum(c * w for c, w in zip(base, (0.299, 0.587, 0.114))) / 255

    return {
        "base": "dark" if luminance < 0.5 else "light",
        "colors": {
            # Fondo con el alpha del tema: en Hyprland la ventana se ve
            # translúcida (con el blur de las reglas de ventana).
            "window": hexcolor(base, bg_alpha),
            "chat": hexcolor(base, bg_alpha),
            "panel": hexcolor(mix(base, fg, 0.05), bg_alpha),
            "overlay": hexcolor(mix(base, fg, 0.08)),
            "surface": hexcolor(mix(base, fg, 0.12)),
            "surface_hover": hexcolor(hover),
            "surface_active": hexcolor(mix(hover, accent, 0.25)),
            "outline": hexcolor(outline),
            "text": hexcolor(fg),
            "secondary": hexcolor(mix(base, fg, 0.70)),
            "dim": hexcolor(mix(base, fg, 0.50)),
            "accent": hexcolor(accent),
            "accent_hover": hexcolor(accent2),
            "on_accent": hexcolor(base),
            "link": hexcolor(accent2),
            "read": hexcolor(accent2),
            "bubble_in": hexcolor(mix(base, fg, 0.14)),
            "bubble_out": hexcolor(mix(base, accent, 0.32)),
        },
    }


def main():
    if not os.path.isdir(ZAPFAST_DIR):
        return
    with open(CSS_PATH) as f:
        colors = parse_colors(f.read())

    common.atomic_write(THEME_PATH, json.dumps(build_theme(colors), indent=2) + "\n")

    try:
        subprocess.run(["zapfast", "reload-themes"], timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass


if __name__ == "__main__":
    main()
