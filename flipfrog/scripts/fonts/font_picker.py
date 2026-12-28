#!/usr/bin/env python3
"""Popup "Fuente" (Personalización): familia, tamaño y grosor de la fuente
de la barra y los popups, con el selector de letra de los audiolibros.
Cada cambio se aplica al momento."""
import os
import sys
import threading

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))
sys.path.insert(0, os.path.join(SCRIPT_DIR, "..", "theme"))
import common
import font_weight
from font_panel import FontPanel
from i18n import t
from waybar_lib import build_layer_window, kill_existing, kill_group, position_fixed_top, reload_css
import theme_preset
import sync_font_size

CSS_FILE = os.path.join(SCRIPT_DIR, "font_picker.css")
LOCK = "/tmp/font-picker.pid"
LIST_HEIGHT = 420
APPLY_DELAY_MS = 200


def _apply(changes):
    if "size" in changes:
        sync_font_size.apply_font_size(changes["size"])
    if "weight" in changes:
        theme_preset.set_font_weight(changes["weight"])
    if "family" in changes:
        theme_preset.set_font_family(changes["family"])


class FontPicker:
    def __init__(self):
        self.window, container = build_layer_window("font-picker", CSS_FILE)
        container.set_name("container")
        position_fixed_top(container, margin=60)

        self.values = {
            "family": theme_preset.current_font_family(),
            "size": sync_font_size.load_font_size(),
            "weight": font_weight.load(),
        }
        self.initial = dict(self.values)
        self.pending = {}
        self.timer = None

        header = Gtk.Label(label=t("fuentes", "selector_titulo"))
        header.set_name("header")
        container.pack_start(header, False, False, 0)

        self.panel = FontPanel(
            get_family=lambda: self.values["family"],
            get_size=lambda: self.values["size"],
            get_weight=lambda: self.values["weight"],
            on_family=lambda v: self._change(family=v),
            on_size=lambda v: self._change(size=v),
            on_weight=lambda v: self._change(weight=v),
            on_reset=lambda: self._change(**self.initial),
            size_range=(sync_font_size.MIN_FONT_SIZE, sync_font_size.MAX_FONT_SIZE),
            reset_text=t("fuentes", "deshacer_cambios"))
        self.panel.set_size_request(-1, LIST_HEIGHT)
        container.pack_start(self.panel, True, True, 0)

        self.window.connect("key-press-event", self._on_key)
        self.window.connect("destroy", self._on_destroy)
        self.window.show_all()
        self.panel.refresh()
        self.panel.search.grab_focus()

    def _change(self, **changes):
        self.values.update(changes)
        self.pending.update(changes)
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(APPLY_DELAY_MS, self._flush)

    def _flush(self):
        self.timer = None
        changes, self.pending = self.pending, {}

        def work():
            _apply(changes)
            GLib.idle_add(reload_css)

        if changes:
            common.run_async(work)
        return False

    def _on_key(self, _window, event):
        if event.keyval in (Gdk.KEY_Escape, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.window.destroy()
            return True
        return self.panel.handle_key(event)

    def _on_destroy(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self._flush()
        if os.path.exists(LOCK):
            os.remove(LOCK)
        Gtk.main_quit()


def main():
    common.set_process_name("ff-font-pick")
    kill_existing(LOCK)
    kill_group(LOCK)
    with open(LOCK, "w") as f:
        f.write(str(os.getpid()))
    FontPicker()
    Gtk.main()

    # El worker es un hilo daemon: sin esperar, cerrar a media escritura
    # dejaría el último cambio sin aplicar.
    done = threading.Event()
    common.run_async(done.set)
    done.wait(10)


if __name__ == "__main__":
    main()
