"""Selector de letra compartido por el lector de audiolibros y la fuente
global (font_picker.py): tamaño, grosor opcional, buscador y lista de
familias, cada una escrita en su propia letra. Aplica quien lo usa, con
los callbacks."""
import os
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Gdk, GLib, Pango, PangoCairo

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(SCRIPT_DIR))
import font_weight
from i18n import t
from waybar_lib import load_module_css

CSS_FILE = os.path.join(SCRIPT_DIR, "font_panel.css")
ROW_HEIGHT = 1.4
# Familias que este proceso solo previsualiza (google_fonts_panel.py).
NOT_INSTALLED = set()


def _icon_button(icon, tooltip):
    btn = Gtk.Button()
    btn.add(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.SMALL_TOOLBAR))
    btn.set_tooltip_text(tooltip)
    btn.set_valign(Gtk.Align.CENTER)
    btn.get_style_context().add_class("font-panel-btn")
    return btn


class FontName(Gtk.DrawingArea):
    """Nombre de una familia escrito en su propia letra. Con un Gtk.Label
    GTK carga y mide todas las fuentes al abrir (~2 s con 335 familias);
    este tiene alto fijo y solo carga la suya al quedar a la vista."""

    def __init__(self, family):
        super().__init__()
        self._family = family
        self._layout = None
        self.get_style_context().add_class("font-panel-name")
        self.connect("draw", self._on_draw)
        self.connect("style-updated", self._on_style_updated)

    def _font(self):
        return self.get_style_context().get_property("font", self.get_state_flags())

    def _on_style_updated(self, _widget):
        self._layout = None
        size = self._font().get_size() / Pango.SCALE
        self.set_size_request(-1, round(size * ROW_HEIGHT))

    def _on_draw(self, _widget, cr):
        visible, _rect = Gdk.cairo_get_clip_rectangle(cr)
        if not visible:
            return False
        if self._layout is None:
            font = self._font().copy()
            font.set_family(self._family)
            self._layout = self.create_pango_layout(self._family)
            self._layout.set_font_description(font)
            self._layout.set_ellipsize(Pango.EllipsizeMode.END)
            self._layout.set_single_paragraph_mode(True)
        self._layout.set_width(self.get_allocated_width() * Pango.SCALE)
        height = self._layout.get_pixel_size()[1]
        Gtk.render_layout(self.get_style_context(), cr, 0,
                          (self.get_allocated_height() - height) / 2, self._layout)
        return False


class FontPanel(Gtk.Box):
    def __init__(self, get_family, get_size, on_family, on_size, on_reset,
                 size_range, reset_text, get_weight=None, on_weight=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        load_module_css(CSS_FILE)
        self.get_style_context().add_class("font-panel")
        self._get_family, self._get_size, self._get_weight = get_family, get_size, get_weight
        self._on_family, self._on_size, self._on_weight = on_family, on_size, on_weight
        self._size_range = size_range
        self._families = {}

        self._size_label, self._smaller, self._larger = self._stepper(
            t("fuentes", "tamano_letra"), t("fuentes", "letra_menor"), t("fuentes", "letra_mayor"),
            self.change_size, 5)

        if on_weight:
            self._weight_label, self._thinner, self._thicker = self._stepper(
                t("fuentes", "grosor"), t("fuentes", "letra_delgada"), t("fuentes", "letra_gruesa"),
                self.change_weight, 13)

        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(t("fuentes", "buscar_letra"))
        self.search.connect("search-changed", lambda _e: self._list.invalidate_filter())
        self.pack_start(self.search, False, False, 0)

        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.get_style_context().add_class("font-panel-list")
        self._list.set_filter_func(self._row_visible)
        self._list.connect("row-activated", lambda _l, row: self._choose(row))
        self._scroller = Gtk.ScrolledWindow()
        self._scroller.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.AUTOMATIC)
        self._scroller.set_vexpand(True)
        self._scroller.add(self._list)
        self.pack_start(self._scroller, True, True, 0)

        reset = Gtk.Button(label=reset_text)
        reset.get_style_context().add_class("font-panel-reset")
        reset.connect("clicked", lambda _b: (on_reset(), self.refresh()))
        self.pack_start(reset, False, False, 0)

    def _stepper(self, text, less_tooltip, more_tooltip, change, chars):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.pack_start(Gtk.Label(label=text, xalign=0), True, True, 0)

        less = _icon_button("list-remove-symbolic", less_tooltip)
        less.connect("clicked", lambda _b: change(-1))
        row.pack_start(less, False, False, 0)

        value = Gtk.Label()
        value.set_width_chars(chars)
        row.pack_start(value, False, False, 0)

        more = _icon_button("list-add-symbolic", more_tooltip)
        more.connect("clicked", lambda _b: change(1))
        row.pack_start(more, False, False, 0)

        self.pack_start(row, False, False, 0)
        return value, less, more

    # ---- estado ---------------------------------------------------------------

    def refresh(self):
        """Al mostrarse: valores actuales, buscador vacío y la familia en uso
        a la vista."""
        if not self._families:
            self._fill()
        self._sync_size()
        self._sync_weight()
        self.search.set_text("")
        selected = self._mark()
        if selected:
            GLib.idle_add(self._scroll_to, selected)

    def _fill(self):
        self._families = {f.get_name(): f for f in PangoCairo.FontMap.get_default().list_families()
                          if f.get_name() not in NOT_INSTALLED}
        for name in sorted(self._families, key=str.casefold):
            row = Gtk.ListBoxRow()
            row.family = name
            row.add(FontName(name))
            self._list.add(row)
        self._list.show_all()

    def _row_visible(self, row):
        return self.search.get_text().casefold() in row.family.casefold()

    def _mark(self):
        current = self._get_family()
        selected = None
        for row in self._list.get_children():
            ctx = row.get_style_context()
            if row.family == current:
                ctx.add_class("selected-font")
                selected = row
            else:
                ctx.remove_class("selected-font")
        return selected

    def _scroll_to(self, row):
        alloc = row.get_allocation()
        adj = self._scroller.get_vadjustment()
        adj.set_value(max(0, alloc.y - (adj.get_page_size() - alloc.height) / 2))
        return False

    def _choose(self, row):
        self._on_family(row.family)
        self._mark()
        self._sync_weight()

    # ---- tamaño y grosor --------------------------------------------------------

    def _sync_size(self):
        size = self._get_size()
        self._size_label.set_text(f"{size} px")
        self._smaller.set_sensitive(size > self._size_range[0])
        self._larger.set_sensitive(size < self._size_range[1])

    def change_size(self, step):
        low, high = self._size_range
        self._on_size(max(low, min(high, self._get_size() + step)))
        self._sync_size()

    def _weights(self):
        family = self._families.get(self._get_family())
        if family is None:
            return [font_weight.NORMAL]
        return sorted({font_weight.snap(f.describe().get_weight()) for f in family.list_faces()})

    def _nearest_weight(self, weights):
        wanted = self._get_weight()
        return min(weights, key=lambda w: abs(w - wanted))

    def _sync_weight(self):
        if not self._on_weight:
            return
        weights = self._weights()
        weight = self._nearest_weight(weights)
        self._weight_label.set_text(t("fuentes", f"grosor_{weight}"))
        self._thinner.set_sensitive(weight > weights[0])
        self._thicker.set_sensitive(weight < weights[-1])

    def change_weight(self, step):
        weights = self._weights()
        index = weights.index(self._nearest_weight(weights)) + step
        if 0 <= index < len(weights):
            self._on_weight(weights[index])
            self._sync_weight()

    # ---- teclado ----------------------------------------------------------------

    def handle_key(self, event):
        """↑/↓ aplican la familia anterior/siguiente de lo filtrado."""
        if event.keyval not in (Gdk.KEY_Up, Gdk.KEY_Down):
            return False
        rows = [r for r in self._list.get_children() if self._row_visible(r)]
        if not rows:
            return True
        current = [i for i, r in enumerate(rows) if r.get_style_context().has_class("selected-font")]
        index = 0
        if current:
            step = 1 if event.keyval == Gdk.KEY_Down else -1
            index = max(0, min(len(rows) - 1, current[0] + step))
        self._choose(rows[index])
        self._scroll_to(rows[index])
        return True
