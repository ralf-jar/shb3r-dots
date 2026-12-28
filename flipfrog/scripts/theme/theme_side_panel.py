"""Panel lateral de "Personalización": ocupa la columna derecha con el
selector de fuente, cursor, íconos o pantalla de arranque, o con Google
Fonts, mientras se usa. Los selectores se
importan al abrirse, para no alargar el arranque del dashboard."""
import os
import sys

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(SCRIPT_DIR, "..", "fonts"))
from i18n import t


class SidePanel(Gtk.Stack):
    """`settings`: la columna derecha normal, a la que se regresa."""

    def __init__(self, settings):
        super().__init__()
        self.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.kind = None
        self._key_handler = None
        self._show_tab = None

        self._page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._page.get_style_context().add_class("side-panel")
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        back = Gtk.Button()
        back.add(Gtk.Image.new_from_icon_name("go-previous-symbolic", Gtk.IconSize.SMALL_TOOLBAR))
        back.set_tooltip_text(t("temas", "panel_regresar"))
        back.set_valign(Gtk.Align.CENTER)
        back.get_style_context().add_class("side-panel-back")
        back.connect("clicked", lambda _b: self.close())
        header.pack_start(back, False, False, 0)
        self._title = Gtk.Label(xalign=0)
        self._title.get_style_context().add_class("side-panel-title")
        header.pack_start(self._title, True, True, 0)
        self._page.pack_start(header, False, False, 0)
        self._body = None

        self.add_named(settings, "settings")
        self.add_named(self._page, "panel")

    def toggle(self, kind, tab=None, on_change=None):
        """Abre el selector `kind`; el mismo ya abierto en esa pestaña se
        cierra. `on_change(nombre)` al elegir uno."""
        if self.kind == kind and (self._show_tab is None or self._tab() == tab):
            self.close()
            return
        if self.kind == kind:
            self._show_tab(tab)
            return
        self._clear()
        self.kind = kind
        self._body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._page.pack_start(self._body, True, True, 0)

        if kind == "font":
            from font_picker import FontPicker
            picker = FontPicker(self._body, on_change)
            self._title.set_text(t("fuentes", "selector_titulo"))
            self._key_handler = picker.panel.handle_key
        elif kind == "google":
            from google_fonts_panel import GoogleFonts
            picker = GoogleFonts(self._body)
            self._title.set_text(t("fuentes", "header_titulo"))
        else:
            if kind == "cursor":
                from cursor_picker import CursorPicker as Picker
            elif kind == "boot":
                from boot_picker import BootPicker as Picker
            else:
                from icon_picker import IconPicker as Picker
            picker = Picker(self.get_toplevel(), self._body, ("installed", *Picker.TABS),
                            on_applied=on_change)
            self._title.set_text(picker.text("titulo"))
            self._show_tab = picker.show_tab
            self._tab = picker.stack.get_visible_child_name

        self._page.show_all()
        self.set_visible_child_name("panel")
        if kind == "font":
            picker.show()
        elif kind == "google":
            picker.search_entry.grab_focus()
        else:
            picker.show_tab(tab)

    def _clear(self):
        if self._body is not None:
            self._body.destroy()
        self._body = self.kind = self._key_handler = self._show_tab = None

    def close(self):
        self.set_visible_child_name("settings")
        self._clear()

    def handle_key(self, event):
        """Esc cierra el panel antes que el dashboard; ↑/↓ recorren las
        fuentes, salvo que se esté escribiendo en otro campo."""
        if self.kind is None:
            return False
        if event.keyval == Gdk.KEY_Escape:
            self.close()
            return True
        focus = self.get_toplevel().get_focus()
        outside = isinstance(focus, Gtk.Entry) and not focus.is_ancestor(self)
        return bool(self._key_handler and not outside and self._key_handler(event))
