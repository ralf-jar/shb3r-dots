#!/usr/bin/env python3
"""Popup suelto de Google Fonts (acceso del launcher). El contenido es el
mismo del panel de "Personalización" (google_fonts_panel.py)."""

import os
import sys

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))
from google_fonts_panel import GoogleFonts
from i18n import t
from waybar_lib import kill_group, kill_existing, build_layer_window, position_fixed_top

CSS_FILE = os.path.join(SCRIPT_DIR, "google-fonts.css")
LOCK = "/tmp/google-fonts.pid"
HEIGHT = 600


def main():
    kill_existing(LOCK)
    kill_group(LOCK)
    with open(LOCK, "w") as f:
        f.write(str(os.getpid()))

    window, container = build_layer_window("google-fonts", CSS_FILE)
    container.set_name("container")
    container.set_size_request(-1, HEIGHT)
    position_fixed_top(container, margin=60)

    header = Gtk.Label(label=t("fuentes", "header_titulo"))
    header.set_name("header")
    container.pack_start(header, False, False, 0)

    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    container.pack_start(body, True, True, 0)
    GoogleFonts(body)

    def on_destroy(_window):
        if os.path.exists(LOCK):
            os.remove(LOCK)
        Gtk.main_quit()

    window.connect("key-press-event",
                   lambda _w, e: window.destroy() if e.keyval == Gdk.KEY_Escape else None)
    window.connect("destroy", on_destroy)
    window.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
