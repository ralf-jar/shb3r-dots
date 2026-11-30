#!/usr/bin/env python3
"""Panel lateral de la galería de temas: vista previa (theme_mockup) y
editor de los 8 colores del tema seleccionado. Único editor de temas
(reemplazó a theme-editor.py, 2026-11-30).

Los cambios viven en memoria por tema (`edits`) hasta Guardar; Aplicar
con cambios aplica una copia temporal (theme_colors.write_unsaved), así
que se puede probar sin tocar el .theme. La galería es una ventana
normal: los diálogos (color, preset) no necesitan el hide/show de
layer-shell."""

import copy
import os
import threading

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib, Pango

from waybar_lib import svg_icon_image, _icon_text_button
from i18n import t
import theme_module as tm
import theme_colors as tc
import theme_mockup
import theme_preset
import palette_detect

PANEL_W = 460
MOCK_RATIO = 0.62
PREVIEW_MAX = 1000
FADE_MS = 220        # fundido de la vista previa al llegar el fondo
FADE_STEP_MS = 16   # lado largo del pixbuf del fondo (vista previa + cuentagotas)
DETECT_ICON = os.path.join(tm.ICONS_DIR, "detect.svg")
SAVE_ICON = os.path.join(tm.ICONS_DIR, "save-theme.svg")

SECTIONS = [
    (t("temas", "seccion_fondos"), ["mybackground", "mybackgroundhover"]),
    (t("temas", "seccion_bordes"), ["myborders", "myborders2", "myborderinactive"]),
    (t("temas", "seccion_textos"), ["myforeground", "myforegroundhover", "myforegroundhover2"]),
]
LABELS = {name: t("temas", "swatch_" + name) for name in tc.PROPERTIES}


def _still(fname, path):
    """Imagen fija del fondo de un tema (un frame si es video), o None."""
    if not path or not os.path.isfile(path):
        return None
    if os.path.splitext(path)[1].lstrip(".").lower() in tm.VIDEO_EXTS:
        return tm._video_thumbnail_path(path, fname[: -len(".theme")])
    return path


class ThemeEditorPanel:
    def __init__(self, window, on_colors_changed, on_theme_saved, on_applied):
        """on_colors_changed(fname): repintar la tira de la tarjeta.
        on_theme_saved(fname_nuevo): tema nuevo en disco ("Guardar como").
        on_applied(fname): marcar la tarjeta aplicada."""
        self.window = window
        self.on_colors_changed = on_colors_changed
        self.on_theme_saved = on_theme_saved
        self.on_applied = on_applied
        self.base = {}      # fname -> (líneas, colores) del archivo
        self.edits = {}     # fname -> colores con cambios sin guardar
        self.previews = {}  # fname -> (pixbuf, desenfocado) o None
        self.fname = None
        self.work = {}
        self.picking = None
        self._pixels = None
        self._syncing = False
        self._active = None
        self.loading = set()   # fondos que se están leyendo (skeleton)
        self._fade = 1.0
        self._fade_id = None
        self.radius = tm.current_radius()
        self.family = theme_preset.current_font_family()

        outer = Gtk.ScrolledWindow()
        outer.set_name("tg-panel-scroller")
        outer.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        outer.set_propagate_natural_height(True)
        outer.set_valign(Gtk.Align.CENTER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.set_name("tg-panel")
        box.set_size_request(PANEL_W, -1)
        outer.add(box)
        self.widget = outer
        self.width = PANEL_W

        head = Gtk.Box(spacing=8)
        head.set_name("tg-panel-head")
        self.title = Gtk.Label()
        self.title.set_name("tg-panel-title")
        self.title.set_halign(Gtk.Align.START)
        self.title.set_ellipsize(Pango.EllipsizeMode.END)
        self.title.set_max_width_chars(24)
        head.pack_start(self.title, True, True, 0)
        self.state = Gtk.Label()
        self.state.get_style_context().add_class("tg-state")
        self.state.set_no_show_all(True)
        head.pack_end(self.state, False, False, 0)
        box.pack_start(head, False, False, 0)

        self.mock = Gtk.DrawingArea()
        self.mock.set_name("tg-mockup")
        self.mock_w = PANEL_W - 28  # padding de #tg-panel
        self.mock.set_size_request(self.mock_w, int(self.mock_w * MOCK_RATIO))
        self.mock.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK
                             | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.mock.connect("draw", self._draw_mock)
        self.mock.connect("button-press-event", self._on_mock_click)
        self.mock.connect("motion-notify-event", self._on_mock_motion)
        self.mock.connect("leave-notify-event", self._on_mock_leave)
        self.mock.set_tooltip_text(t("temas", "tip_ge_vista"))
        box.pack_start(self.mock, False, False, 0)

        tools = Gtk.Box(spacing=6)
        tools.set_name("tg-panel-tools")
        self.detect_btn = _icon_text_button(DETECT_ICON, t("temas", "ge_detectar"), t("temas", "tip_ge_detectar"))
        self.detect_btn.get_style_context().add_class("tg-tool-btn")
        self.detect_btn.connect("clicked", self._on_detect)
        tools.pack_start(self.detect_btn, False, False, 0)
        self.discard_btn = Gtk.Button(label=t("temas", "ge_descartar"))
        self.discard_btn.get_style_context().add_class("tg-chip")
        self.discard_btn.set_tooltip_text(t("temas", "tip_ge_descartar"))
        self.discard_btn.connect("clicked", self._on_discard)
        tools.pack_end(self.discard_btn, False, False, 0)
        box.pack_start(tools, False, False, 0)

        self.swatches, self.scales, self.values, self.pickers = {}, {}, {}, {}
        for title, names in SECTIONS:
            label = Gtk.Label(label=title)
            label.get_style_context().add_class("tg-section")
            label.set_halign(Gtk.Align.START)
            box.pack_start(label, False, False, 0)
            for name in names:
                box.pack_start(self._color_row(name), False, False, 0)

        actions = Gtk.Box(spacing=6)
        actions.set_name("tg-panel-actions")
        self.apply_btn = Gtk.Button(label=t("temas", "aplicar"))
        self.apply_btn.get_style_context().add_class("tg-primary")
        self.apply_btn.set_tooltip_text(t("temas", "tip_ge_aplicar"))
        self.apply_btn.connect("clicked", lambda _b: self.apply())
        actions.pack_start(self.apply_btn, True, True, 0)
        self.save_btn = Gtk.Button(label=t("temas", "ge_guardar"))
        self.save_btn.get_style_context().add_class("tg-secondary")
        self.save_btn.set_tooltip_text(t("temas", "tip_ge_guardar"))
        self.save_btn.connect("clicked", self._on_save)
        actions.pack_start(self.save_btn, True, True, 0)
        box.pack_start(actions, False, False, 0)

        save_as = Gtk.Box(spacing=6)
        save_as.set_name("tg-panel-saveas")
        self.name_entry = Gtk.Entry()
        self.name_entry.set_name("tg-name-entry")
        self.name_entry.set_placeholder_text(t("temas", "placeholder_nombre_tema"))
        self.name_entry.connect("activate", self._on_save_as)
        save_as.pack_start(self.name_entry, True, True, 0)
        save_as_btn = _icon_text_button(SAVE_ICON, t("temas", "ge_guardar_como"), t("temas", "tooltip_guardar_tema"))
        save_as_btn.get_style_context().add_class("tg-tool-btn")
        save_as_btn.connect("clicked", self._on_save_as)
        save_as.pack_start(save_as_btn, False, False, 0)
        box.pack_start(save_as, False, False, 0)

        self.status = Gtk.Label()
        self.status.set_name("tg-status")
        self.status.set_halign(Gtk.Align.START)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.status.set_max_width_chars(40)
        box.pack_start(self.status, False, False, 0)

    # ---- datos -------------------------------------------------------------

    def colors_of(self, fname):
        """Colores a mostrar (con cambios sin guardar), para las tarjetas."""
        if fname in self.edits:
            return self.edits[fname]
        return self._base(fname)[1]

    def _base(self, fname):
        if fname not in self.base:
            self.base[fname] = tc.read_theme(fname)
        return self.base[fname]

    def forget(self, fname):
        for d in (self.base, self.edits, self.previews):
            d.pop(fname, None)

    def dirty(self, fname=None):
        return (fname or self.fname) in self.edits

    # ---- selección ---------------------------------------------------------

    def select(self, fname):
        self._stop_picking()
        self.fname = fname
        lines, colors = self._base(fname)
        self.work = self.edits.get(fname) or copy.deepcopy(colors)
        self.title.set_text(fname[: -len(".theme")])
        complete = all(n in self.work for n in tc.PROPERTIES)
        self._syncing = True
        for name in tc.PROPERTIES:
            value = self.work.get(name)
            self.swatches[name].set_sensitive(value is not None)
            self.scales[name].set_sensitive(value is not None)
            if value:
                self._paint_swatch(name, value)
                self.scales[name].set_value(value["a"])
                self.values[name].set_text(f"{value['a']:.2f}")
        self._syncing = False
        for w in (self.detect_btn, self.apply_btn, self.name_entry):
            w.set_sensitive(complete)
        self.status.set_text("" if complete else t("temas", "ge_sin_colores"))
        self._sync_state(recheck=True)
        self._pixels = None
        if fname not in self.previews:
            self.previews[fname] = None
            self.loading.add(fname)
            path = tc.theme_wallpaper(lines) if lines else None
            threading.Thread(target=self._load_preview, args=(fname, path), daemon=True).start()
        self.mock.queue_draw()

    def _load_preview(self, fname, path):
        still = _still(fname, path)
        result = None
        if still:
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(still, PREVIEW_MAX, PREVIEW_MAX, True)
                result = (pb, theme_mockup.blurred(pb))
            except GLib.Error:
                pass
        GLib.idle_add(self._preview_loaded, fname, result)

    def _preview_loaded(self, fname, result):
        self.previews[fname] = result
        self.loading.discard(fname)
        if fname == self.fname:
            self._pixels = None
            self._start_fade()
        return False

    def _start_fade(self):
        self._fade = 0.0
        if self._fade_id:
            GLib.source_remove(self._fade_id)
        self._fade_id = GLib.timeout_add(FADE_STEP_MS, self._fade_tick)

    def _fade_tick(self):
        self._fade = min(1.0, self._fade + FADE_STEP_MS / FADE_MS)
        self.mock.queue_draw()
        if self._fade >= 1.0:
            self._fade_id = None
            return False
        return True

    def _sync_state(self, recheck=False):
        """recheck: volver a leer qué tema está aplicado (lee todos los
        .theme, no en cada movimiento de un slider)."""
        if recheck or self._active is None:
            self._active = tm.active_theme_name() or ""
        dirty = self.dirty()
        active = self.fname == self._active
        if dirty:
            self.state.set_text(t("temas", "ge_sin_guardar"))
        elif active:
            self.state.set_text(t("temas", "ge_aplicado"))
        ctx = self.state.get_style_context()
        (ctx.add_class if dirty else ctx.remove_class)("dirty")
        self.state.set_visible(dirty or active)
        self.save_btn.set_sensitive(dirty)
        self.discard_btn.set_sensitive(dirty)

    def _changed(self):
        """Tras editar self.work."""
        _lines, colors = self._base(self.fname)
        if tc.same_colors(self.work, colors):
            self.edits.pop(self.fname, None)
        else:
            self.edits[self.fname] = self.work
        self._sync_state()
        self.mock.queue_draw()
        self.on_colors_changed(self.fname)

    # ---- filas de color ----------------------------------------------------

    def _color_row(self, name):
        row = Gtk.Box(spacing=8)
        row.get_style_context().add_class("tg-color-row")
        swatch = Gtk.Button()
        swatch.get_style_context().add_class("tg-swatch")
        swatch.set_tooltip_text(t("temas", "tip_ge_swatch"))
        swatch.set_valign(Gtk.Align.CENTER)
        swatch.connect("clicked", self._on_swatch, name)
        row.pack_start(swatch, False, False, 0)
        label = Gtk.Label(label=LABELS[name])
        label.get_style_context().add_class("tg-color-name")
        label.set_halign(Gtk.Align.START)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(18)
        row.pack_start(label, True, True, 0)
        picker = Gtk.ToggleButton()
        picker.add(svg_icon_image(DETECT_ICON, size=14))
        picker.get_style_context().add_class("tg-picker")
        picker.set_tooltip_text(t("temas", "tip_ge_cuentagotas"))
        picker.set_valign(Gtk.Align.CENTER)
        picker.connect("toggled", self._on_picker, name)
        row.pack_start(picker, False, False, 0)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.05)
        scale.set_draw_value(False)
        scale.set_size_request(96, -1)
        scale.set_tooltip_text(t("temas", "alpha_label"))
        scale.connect("value-changed", self._on_alpha, name)
        row.pack_start(scale, False, False, 0)
        value = Gtk.Label()
        value.get_style_context().add_class("tg-alpha")
        value.set_width_chars(4)
        value.set_xalign(1.0)
        row.pack_start(value, False, False, 0)
        self.swatches[name], self.scales[name] = swatch, scale
        self.values[name], self.pickers[name] = value, picker
        return row

    def _paint_swatch(self, name, value):
        swatch = self.swatches[name]
        provider = Gtk.CssProvider()
        provider.load_from_data(f"button {{ background-color: {tc.to_css_value(value)}; }}".encode())
        ctx = swatch.get_style_context()
        old = getattr(swatch, "_color_provider", None)
        if old is not None:
            ctx.remove_provider(old)
        ctx.add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        swatch._color_provider = provider

    def _on_alpha(self, scale, name):
        value = self.work.get(name)
        if value is None:
            return
        value["a"] = round(scale.get_value(), 2)
        self.values[name].set_text(f"{value['a']:.2f}")
        self._paint_swatch(name, value)
        if not self._syncing:
            self._changed()

    def _on_swatch(self, _btn, name):
        value = self.work.get(name)
        if value is None:
            return
        dialog = Gtk.ColorChooserDialog(title=LABELS[name], transient_for=self.window, modal=True)
        dialog.set_use_alpha(False)
        dialog.set_rgba(Gdk.RGBA(value["r"] / 255, value["g"] / 255, value["b"] / 255, 1.0))
        # Matchea la regla float de .*dialog.* en windowrules.lua.
        prgname = GLib.get_prgname()
        GLib.set_prgname("theme-color-dialog")
        dialog.show_all()
        GLib.set_prgname(prgname)
        if dialog.run() == Gtk.ResponseType.OK:
            rgba = dialog.get_rgba()
            value["r"], value["g"], value["b"] = rgba.red * 255, rgba.green * 255, rgba.blue * 255
            self._paint_swatch(name, value)
            self._changed()
        dialog.destroy()

    def _set_all(self, colors):
        for name, value in colors.items():
            if name not in self.work:
                continue
            self.work[name] = dict(value)
            self._syncing = True
            self.scales[name].set_value(value["a"])
            self._syncing = False
            self.values[name].set_text(f"{value['a']:.2f}")
            self._paint_swatch(name, value)
        self._changed()

    def _on_discard(self, _btn):
        self.edits.pop(self.fname, None)
        self.select(self.fname)
        self.on_colors_changed(self.fname)

    # ---- vista previa + cuentagotas ----------------------------------------

    def _draw_mock(self, area, cr):
        w, h = area.get_allocated_width(), area.get_allocated_height()
        if self.fname in self.loading:
            # Skeleton mientras se lee el fondo.
            theme_mockup.rounded(cr, 0, 0, w, h, self.radius)
            fg = self.work.get("myforeground") or {"r": 255, "g": 255, "b": 255}
            cr.set_source_rgba(fg["r"] / 255, fg["g"] / 255, fg["b"] / 255, 0.08)
            cr.fill()
            return
        preview = self.previews.get(self.fname)
        pb, blur = preview if preview else (None, None)
        if self._fade < 1.0:
            cr.push_group()
        theme_mockup.draw(cr, w, h, self.work, pb, self.radius, self.family,
                          wallpaper_only=bool(self.picking), blur=blur)
        if self._fade < 1.0:
            cr.pop_group_to_source()
            cr.paint_with_alpha(self._fade)

    def _sample(self, x, y):
        preview = self.previews.get(self.fname)
        if not preview:
            return None
        pb = preview[0]
        w, h = self.mock.get_allocated_width(), self.mock.get_allocated_height()
        k, dx, dy = theme_mockup.cover_rect(pb.get_width(), pb.get_height(), w, h)
        px, py = int((x - dx) / k), int((y - dy) / k)
        if not (0 <= px < pb.get_width() and 0 <= py < pb.get_height()):
            return None
        if self._pixels is None:
            self._pixels = pb.get_pixels()
        o = py * pb.get_rowstride() + px * pb.get_n_channels()
        return tuple(self._pixels[o:o + 3])

    def _on_picker(self, btn, name):
        if self._syncing:
            return
        previous = self.picking
        self.picking = name if btn.get_active() else None
        self._syncing = True
        for other, b in self.pickers.items():
            if other != name:
                b.set_active(False)
        self._syncing = False
        if previous and previous != self.picking and previous in self.work:
            self._paint_swatch(previous, self.work[previous])
        win = self.mock.get_window()
        if win:
            win.set_cursor(Gdk.Cursor.new_from_name(self.mock.get_display(), "crosshair")
                           if self.picking else None)
        self.mock.queue_draw()

    def _stop_picking(self):
        if not self.picking:
            return False
        name = self.picking
        self.pickers[name].set_active(False)
        if name in self.work:
            self._paint_swatch(name, self.work[name])
        return True

    def cancel(self):
        """Esc: True si había algo que cancelar (el cuentagotas)."""
        return self._stop_picking()

    def _on_mock_motion(self, _w, event):
        if self.picking and self.picking in self.work:
            rgb = self._sample(event.x, event.y)
            value = self.work[self.picking]
            if rgb:
                value = dict(value, r=rgb[0], g=rgb[1], b=rgb[2])
            self._paint_swatch(self.picking, value)
        return False

    def _on_mock_leave(self, _w, _event):
        if self.picking and self.picking in self.work:
            self._paint_swatch(self.picking, self.work[self.picking])
        return False

    def _on_mock_click(self, _w, event):
        if event.button != 1 or not self.picking:
            return False
        rgb = self._sample(event.x, event.y)
        if rgb:
            name = self.picking
            self.work[name].update(r=rgb[0], g=rgb[1], b=rgb[2])
            self._stop_picking()
            self._changed()
        return True

    # ---- acciones ----------------------------------------------------------

    def _on_detect(self, _btn):
        lines, _colors = self._base(self.fname)
        path = tc.theme_wallpaper(lines) if lines else None
        fname = self.fname
        self.status.set_text(t("temas", "status_detectando"))

        def work():
            still = _still(fname, path)
            if not still:
                result = (None, t("temas", "error_sin_wallpaper"))
            else:
                result = palette_detect.colors_from_image(still)
            GLib.idle_add(done, *result)

        def done(colors, err):
            if fname != self.fname:
                return False
            if err:
                self.status.set_text(t("temas", "status_deteccion_error", err=err))
            else:
                self._set_all(colors)
                self.status.set_text(t("temas", "status_colores_detectados"))
            return False
        threading.Thread(target=work, daemon=True).start()

    def apply(self):
        """El tema seleccionado; con cambios, una copia temporal con ellos."""
        if not self.fname or not self.apply_btn.get_sensitive():
            return
        name = self.fname[: -len(".theme")]
        if self.dirty():
            lines, _colors = self._base(self.fname)
            tc.apply_file(tc.write_unsaved(lines, self.work))
        else:
            tm.apply_theme(self.fname)
        self.status.set_text(t("temas", "ge_aplicando", name=name))
        self.on_applied(self.fname)
        GLib.timeout_add(3000, lambda: self._sync_state(recheck=True) or False)

    def _ask(self, text, buttons):
        """Respuesta (id de `buttons`) o None si se cerró sin contestar."""
        dialog = Gtk.MessageDialog(transient_for=self.window, flags=0,
                                   message_type=Gtk.MessageType.QUESTION, text=text)
        for label, response in buttons:
            dialog.add_button(label, response)
        prgname = GLib.get_prgname()
        GLib.set_prgname("theme-preset-dialog")
        dialog.show_all()
        GLib.set_prgname(prgname)
        response = dialog.run()
        dialog.destroy()
        return response if response >= 0 else None

    def _on_save(self, _btn):
        if not self.dirty():
            return
        fname, name = self.fname, self.fname[: -len(".theme")]
        lines, _colors = self._base(fname)
        none = theme_preset.preset_line(None)
        has_preset = any(l.startswith(theme_preset.PREFIX) and l.strip() != none for l in lines[:2])
        if has_preset:
            buttons = [(t("temas", "ge_preset_conservar"), 0), (t("temas", "ge_preset_actual"), 1),
                       (t("temas", "ge_preset_quitar"), 2)]
        else:
            buttons = [(t("temas", "ge_preset_no"), 2), (t("temas", "ge_preset_actual"), 1)]
        answer = self._ask(t("temas", "preguntar_preset"), buttons)
        if answer is None:
            return
        with_preset = {0: None, 1: True, 2: False}[answer]
        is_active = fname == (tm.active_theme_name() or "")
        try:
            tc.overwrite_theme(fname, self.work, with_preset, is_active)
        except OSError as e:
            print(e)
            self.status.set_text(t("temas", "status_sobrescribir_error"))
            return
        self.edits.pop(fname, None)
        self.base.pop(fname, None)
        if is_active:
            # Wallpaper posiblemente nuevo: miniatura de video a regenerar.
            try:
                os.remove(os.path.join(tm.THUMB_CACHE_DIR, name + ".png"))
            except FileNotFoundError:
                pass
            threading.Thread(target=tc.write_colors_css, args=(copy.deepcopy(self.work),), daemon=True).start()
        self.select(fname)
        self.on_colors_changed(fname)
        self.status.set_text(t("temas", "ge_guardado", name=name))

    def _on_save_as(self, _widget):
        name = self.name_entry.get_text().strip()
        if not name or "/" in name or name.startswith("."):
            self.status.set_text(t("temas", "status_nombre_invalido"))
            return
        answer = self._ask(t("temas", "preguntar_preset"),
                           [(t("temas", "ge_preset_no"), 0), (t("temas", "ge_preset_actual"), 1)])
        if answer is None:
            return
        source = self.fname
        lines, _colors = self._base(source)
        try:
            new = tc.save_as_theme(name, lines, self.work, tc.theme_wallpaper(lines), answer == 1)
        except OSError as e:
            print(e)
            self.status.set_text(t("temas", "status_tema_guardado_error"))
            return
        self.edits.pop(source, None)
        self.name_entry.set_text("")
        self.on_colors_changed(source)
        self.on_theme_saved(new)
        self.status.set_text(t("temas", "ge_guardado", name=new[: -len(".theme")]))
