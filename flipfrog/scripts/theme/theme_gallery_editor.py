#!/usr/bin/env python3
"""Panel lateral de la galería de temas: vista previa (theme_mockup) y
editor de los 8 colores del tema seleccionado. Único editor de temas
(reemplazó a theme-editor.py, 2026-11-30).

Los cambios viven en memoria por tema (`edits`) hasta Guardar; Aplicar
con cambios aplica una copia temporal (theme_colors.write_unsaved), así
que se puede probar sin tocar el .theme. Ctrl+Z / Ctrl+Shift+Z deshacen y
rehacen (historial por tema); mantener Tab muestra los colores guardados
(antes/después). Cambiar el fondo o la configuración del tema se escribe
al momento en el .theme (no son parte de los cambios sin guardar).

La vista previa usa la proporción del monitor más ancho y el ajuste del
fondo guardado para él (wallpaper_fit), como se ve de verdad; se repinta
sola si cambia themer/wallpaper-fit.json (p. ej. desde "Ajustar fondo").

La galería es una ventana normal: los diálogos (color, preset, archivo)
no necesitan el hide/show de layer-shell."""

import copy
import json
import os
import subprocess
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Gdk, GdkPixbuf, Gio, GLib, Pango, PangoCairo

from waybar_lib import svg_icon_image, _icon_text_button
from i18n import t
import theme_module as tm
import theme_colors as tc
import theme_mockup
import theme_preset
import palette_detect
import wallpaper_fit as fit

PANEL_W = 460
PREVIEW_MAX = 1000   # lado largo del pixbuf del fondo (vista previa + cuentagotas)
FADE_MS = 220        # fundido de la vista previa al llegar el fondo
FADE_STEP_MS = 16
UNDO_MAX = 100
UNDO_MERGE_S = 0.6   # mover el mismo slider seguido = un solo paso de deshacer
# Contraste (WCAG) de los textos sobre el fondo de los paneles.
CONTRAST_OK = 4.5
CONTRAST_LOW = 3.0
CONTRAST_ROWS = ("myforeground", "myforegroundhover", "myforegroundhover2")
DETECT_ICON = os.path.join(tm.ICONS_DIR, "detect.svg")
SAVE_ICON = os.path.join(tm.ICONS_DIR, "save-theme.svg")
ADJUST_SCRIPT = os.path.join(os.path.dirname(tm.SCRIPT_DIR), "wallpaper", "wallpaper_adjust.py")
MEDIA_EXTS = ("jpg", "jpeg", "png", "webp", "gif", "bmp", *tm.VIDEO_EXTS)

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
    def __init__(self, window, on_colors_changed, on_theme_saved, on_applied, on_wallpaper_changed):
        """on_colors_changed(fname): repintar la tira de la tarjeta.
        on_theme_saved(fname_nuevo): tema nuevo en disco ("Guardar como").
        on_applied(fname): marcar la tarjeta aplicada.
        on_wallpaper_changed(fname): rehacer la miniatura de la tarjeta."""
        self.window = window
        self.on_colors_changed = on_colors_changed
        self.on_theme_saved = on_theme_saved
        self.on_applied = on_applied
        self.on_wallpaper_changed = on_wallpaper_changed
        self.history = {}   # fname -> ([deshacer], [rehacer]) de colores
        self._last_record = (None, 0.0)
        self.peek = False   # Tab: colores guardados
        self.fits = {}      # fname -> ajuste del fondo para self.mon (o None)
        self.backdrops = {} # fname -> color medio del fondo (contraste)
        self.configs = {}   # fname -> (bar, look) que quedaría al aplicarlo
        try:
            self.current_config = theme_preset.dump()
        except Exception as e:  # sin la config actual, la vista previa usa los defaults
            print(e)
            self.current_config = {"bar": {}, "look": {}}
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
        mons = fit.monitors()
        self.mon = (max(mons, key=lambda m: m["width"] / m["height"]) if mons
                    else {"name": None, "width": 2560, "height": 1080})
        self._fit_monitor = Gio.File.new_for_path(fit.FIT_FILE).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self._fit_monitor.connect("changed", self._on_fit_file_changed)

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
        self.mock.set_size_request(self.mock_w, round(self.mock_w * self.mon["height"] / self.mon["width"]))
        self.mock.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK
                             | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.mock.connect("draw", self._draw_mock)
        self.mock.connect("button-press-event", self._on_mock_click)
        self.mock.connect("motion-notify-event", self._on_mock_motion)
        self.mock.connect("leave-notify-event", self._on_mock_leave)
        self.mock.set_tooltip_text(t("temas", "tip_ge_vista_atajos"))
        box.pack_start(self.mock, False, False, 0)

        theme_row = Gtk.Box(spacing=4)
        theme_row.set_name("tg-panel-theme")
        self.wall_btn = self._chip(t("temas", "ge_cambiar_fondo"), t("temas", "tip_ge_cambiar_fondo"),
                                   self._on_change_wallpaper)
        theme_row.pack_start(self.wall_btn, False, False, 0)
        self.adjust_btn = self._chip(t("temas", "ge_ajustar_fondo"), t("temas", "tip_ge_ajustar_fondo"),
                                     self._on_adjust_wallpaper)
        theme_row.pack_start(self.adjust_btn, False, False, 0)
        self.preset_btn = self._chip("", t("temas", "tip_ge_config"), self._on_preset_menu)
        theme_row.pack_end(self.preset_btn, False, False, 0)
        box.pack_start(theme_row, False, False, 0)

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
        self.contrast = {}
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

    @staticmethod
    def _chip(label, tooltip, callback):
        btn = Gtk.Button(label=label)
        btn.get_style_context().add_class("tg-chip")
        btn.set_tooltip_text(tooltip)
        btn.connect("clicked", callback)
        return btn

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
        for d in (self.base, self.edits, self.previews, self.history, self.fits, self.backdrops,
                  self.configs):
            d.pop(fname, None)

    def _wallpaper(self, fname):
        lines, _colors = self._base(fname)
        return tc.theme_wallpaper(lines) if lines else None

    def _config_for(self, fname):
        """(bar, look): la configuración del tema encima de la actual, igual
        que al aplicarlo (una clave null = no tocar = la actual)."""
        if fname not in self.configs:
            lines, _colors = self._base(fname)
            preset = None
            for line in (lines or [])[:2]:
                m = theme_preset.LINE_RE.match(line)
                if m:
                    try:
                        preset = json.loads(m.group(1))
                    except ValueError:
                        preset = None
            result = []
            for section in ("bar", "look"):
                merged = dict(self.current_config.get(section) or {})
                own = (preset or {}).get(section) if isinstance(preset, dict) else None
                merged.update({k: v for k, v in (own or {}).items() if v is not None})
                result.append(merged)
            self.configs[fname] = tuple(result)
        return self.configs[fname]

    def _fit_for(self, fname):
        """Ajuste del fondo del tema para el monitor de la vista previa."""
        if fname not in self.fits:
            path = self._wallpaper(fname)
            setting = fit.load(path).get(self.mon["name"]) if path else None
            self.fits[fname] = fit.normalized(setting) if setting else None
        return self.fits[fname]

    def _on_fit_file_changed(self, _monitor, _file, _other, event):
        if event == Gio.FileMonitorEvent.CHANGES_DONE_HINT or event == Gio.FileMonitorEvent.CREATED:
            self.fits.clear()
            self.mock.queue_draw()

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
        for w in (self.wall_btn, self.adjust_btn, self.preset_btn):
            w.set_sensitive(bool(lines))
        self.adjust_btn.set_sensitive(bool(self._wallpaper(fname)))
        self._sync_preset_chip()
        self._sync_contrast()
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
                mean = pb.scale_simple(1, 1, GdkPixbuf.InterpType.TILES).get_pixels()[:3]
                result = (pb, theme_mockup.blurred(pb), tuple(mean))
            except GLib.Error:
                pass
        GLib.idle_add(self._preview_loaded, fname, result)

    def _preview_loaded(self, fname, result):
        self.previews[fname] = result[:2] if result else None
        self.backdrops[fname] = result[2] if result else (0, 0, 0)
        self.loading.discard(fname)
        if fname == self.fname:
            self._pixels = None
            self._sync_contrast()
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
        self._sync_contrast()
        self.mock.queue_draw()
        self.on_colors_changed(self.fname)

    # ---- deshacer / rehacer ------------------------------------------------

    def _record(self, key=None):
        """Antes de cambiar self.work. `key` agrupa cambios seguidos del
        mismo control (arrastrar un slider = un paso)."""
        now = time.monotonic()
        last_key, last_t = self._last_record
        self._last_record = (key, now)
        if key is not None and key == last_key and now - last_t < UNDO_MERGE_S:
            return
        undo, redo = self.history.setdefault(self.fname, ([], []))
        undo.append(copy.deepcopy(self.work))
        del undo[:-UNDO_MAX]
        redo.clear()

    def _restore(self, take, give):
        if not self.fname or self.fname not in self.history:
            return False
        stacks = self.history[self.fname]
        if not stacks[take]:
            return False
        stacks[give].append(copy.deepcopy(self.work))
        self.work = stacks[take].pop()
        self._last_record = (None, 0.0)
        self._load_work_ui()
        self._changed()
        return True

    def undo(self):
        return self._restore(0, 1)

    def redo(self):
        return self._restore(1, 0)

    def _load_work_ui(self):
        self._syncing = True
        for name, value in self.work.items():
            self.scales[name].set_value(value["a"])
            self.values[name].set_text(f"{value['a']:.2f}")
            self._paint_swatch(name, value)
        self._syncing = False

    def set_peek(self, on):
        """Mientras se mantiene Tab: la vista previa con los colores guardados."""
        if on != self.peek:
            self.peek = on
            self.mock.queue_draw()

    # ---- contraste ---------------------------------------------------------

    def _sync_contrast(self):
        bg = self.work.get("mybackground")
        backdrop = self.backdrops.get(self.fname, (0, 0, 0))
        for name in CONTRAST_ROWS:
            label = self.contrast[name]
            value = self.work.get(name)
            ctx = label.get_style_context()
            for cls in ("ok", "mid", "low"):
                ctx.remove_class(cls)
            if not value or not bg:
                label.set_text("")
                continue
            ratio = tc.contrast_ratio(value, bg, backdrop)
            level = "ok" if ratio >= CONTRAST_OK else "mid" if ratio >= CONTRAST_LOW else "low"
            ctx.add_class(level)
            label.set_text(f"{ratio:.1f}")
            label.set_tooltip_text(t("temas", "tip_ge_contraste_" + level, ratio=f"{ratio:.1f}"))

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
        if name in CONTRAST_ROWS:
            chip = Gtk.Label()
            chip.get_style_context().add_class("tg-contrast")
            chip.set_width_chars(4)
            chip.set_valign(Gtk.Align.CENTER)
            row.pack_start(chip, False, False, 0)
            self.contrast[name] = chip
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
        if not self._syncing:
            self._record(("a", name))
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
            self._record()
            value["r"], value["g"], value["b"] = rgba.red * 255, rgba.green * 255, rgba.blue * 255
            self._paint_swatch(name, value)
            self._changed()
        dialog.destroy()

    def _set_all(self, colors):
        self._record()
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
        """Se puede deshacer (vuelve a los cambios descartados)."""
        self._record()
        self.edits.pop(self.fname, None)
        self.work = copy.deepcopy(self._base(self.fname)[1])
        self._load_work_ui()
        self._changed()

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
        colors = self._base(self.fname)[1] if self.peek else self.work
        if self._fade < 1.0:
            cr.push_group()
        # Con el cuentagotas, el fondo completo sin ajuste (así _sample
        # sabe qué pixel hay bajo el cursor).
        setting = None if self.picking else self._fit_for(self.fname)
        bar, look = self._config_for(self.fname)
        theme_mockup.draw(cr, w, h, colors, pb, look.get("radius", self.radius),
                          look.get("font_family", self.family),
                          wallpaper_only=bool(self.picking), blur=blur,
                          fit=setting, mon_w=self.mon["width"], bar=bar, look=look)
        if self._fade < 1.0:
            cr.pop_group_to_source()
            cr.paint_with_alpha(self._fade)
        if self.peek and self.dirty():
            self._draw_peek_label(cr, w)

    def _draw_peek_label(self, cr, w):
        layout = self.mock.create_pango_layout(t("temas", "ge_guardado_vista"))
        _ink, logical = layout.get_pixel_extents()
        pad = 6
        x, y = w - logical.width - 2 * pad - 8, 8
        theme_mockup.rounded(cr, x, y, logical.width + 2 * pad, logical.height + 4, 4)
        cr.set_source_rgba(0, 0, 0, 0.7)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(x + pad, y + 2)
        PangoCairo.show_layout(cr, layout)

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
            self._record()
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

    # ---- fondo y configuración del tema ------------------------------------

    def _refresh_file(self, fname):
        """Releer el .theme sin perder los cambios sin guardar."""
        self.base.pop(fname, None)
        self.configs.pop(fname, None)
        self.mock.queue_draw()
        if fname == self.fname:
            self._sync_preset_chip()

    def _sync_preset_chip(self):
        has = self._has_preset(self.fname) if self.fname else False
        self.preset_btn.set_label(t("temas", "ge_config_si" if has else "ge_config_no"))
        ctx = self.preset_btn.get_style_context()
        (ctx.add_class if has else ctx.remove_class)("active")

    def _has_preset(self, fname):
        lines, _colors = self._base(fname)
        none = theme_preset.preset_line(None)
        return any(l.startswith(theme_preset.PREFIX) and l.strip() != none for l in (lines or [])[:2])

    def _on_preset_menu(self, btn):
        menu = Gtk.Menu()
        if self._has_preset(self.fname):
            items = ((t("temas", "ge_config_actualizar"), True), (t("temas", "ge_config_quitar"), False))
        else:
            items = ((t("temas", "ge_config_guardar"), True),)
        for label, value in items:
            item = Gtk.MenuItem(label=label)
            item.connect("activate", self._on_set_preset, value)
            menu.append(item)
        menu.show_all()
        menu.attach_to_widget(btn, None)
        menu.popup_at_widget(btn, Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_EAST, None)

    def _on_set_preset(self, _item, value):
        fname = self.fname
        try:
            tc.set_preset(fname, value)
        except OSError as e:
            print(e)
            self.status.set_text(t("temas", "status_sobrescribir_error"))
            return
        self._refresh_file(fname)
        self.status.set_text(t("temas", "ge_config_hecho" if value else "ge_config_quitada"))

    def _on_change_wallpaper(self, _btn):
        fname = self.fname
        current = self._wallpaper(fname)
        dialog = Gtk.FileChooserDialog(title=t("temas", "ge_cambiar_fondo"), transient_for=self.window,
                                       action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons(t("temas", "cancelar"), Gtk.ResponseType.CANCEL,
                           t("temas", "aceptar"), Gtk.ResponseType.OK)
        media = Gtk.FileFilter()
        media.set_name(t("temas", "ge_filtro_fondos"))
        for ext in MEDIA_EXTS:
            media.add_pattern(f"*.{ext}")
            media.add_pattern(f"*.{ext.upper()}")
        dialog.add_filter(media)
        if current and os.path.isdir(os.path.dirname(current)):
            dialog.set_current_folder(os.path.dirname(current))
        prgname = GLib.get_prgname()
        GLib.set_prgname("theme-wallpaper-dialog")
        dialog.show_all()
        GLib.set_prgname(prgname)
        path = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not path or path == current:
            return
        try:
            tc.set_wallpaper(fname, path)
        except OSError as e:
            print(e)
            self.status.set_text(t("temas", "status_sobrescribir_error"))
            return
        if fname == (tm.active_theme_name() or ""):
            subprocess.Popen(["python3", os.path.join(tc.THEMER_DIR, "wallpaper.py"), "set", path],
                             start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for d in (self.previews, self.fits, self.backdrops):
            d.pop(fname, None)
        self._refresh_file(fname)
        self.on_wallpaper_changed(fname)
        self.select(fname)
        self.status.set_text(t("temas", "ge_fondo_cambiado"))

    def _on_adjust_wallpaper(self, _btn):
        path = self._wallpaper(self.fname)
        if path and os.path.isfile(path):
            subprocess.Popen(["python3", ADJUST_SCRIPT, path], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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
        if self._has_preset(fname):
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
        self.history.pop(fname, None)
        self.base.pop(fname, None)
        self.configs.pop(fname, None)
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
