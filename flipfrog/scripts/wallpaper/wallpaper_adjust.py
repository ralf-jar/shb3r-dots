#!/usr/bin/env python3
"""Ajustar fondo de pantalla (acción "Poner como fondo de pantalla" de
Thunar): vista previa por monitor y modo de cada uno -- rellenar con
recorte a mano, ajustar, doble capa (desenfocada atrás, completa encima),
estirar o centrar. Guarda el ajuste por archivo (themer/wallpaper_fit.py)
y aplica con wallpaper.py; opcionalmente saca la paleta del tema del
fondo (theme/palette_detect.py).

    wallpaper_adjust.py <imagen|gif|video>
    wallpaper_adjust.py          el fondo actual (SUPER+R); repetir cierra
"""

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time

import cairo
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib, Pango

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
SCRIPTS_DIR = os.path.dirname(SCRIPT_DIR)
THEMER_DIR = os.path.normpath(os.path.join(SCRIPTS_DIR, "..", "themer"))
sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "theme"))
sys.path.insert(0, THEMER_DIR)
from waybar_lib import (kill_group, kill_existing, build_layer_window, position_fixed_top,
                        build_switch_row, svg_icon_image, load_module_css, suppress_close)
from i18n import t
import common
import wallpaper_fit as fit
import wallpaper

CSS_FILE = os.path.join(SCRIPT_DIR, "wallpaper_adjust.css")
TOGGLE_CSS = os.path.join(SCRIPTS_DIR, "toggles", "toggle_common.css")
DETECT_ICON = os.path.join(SCRIPTS_DIR, "theme", "icons", "detect.svg")
RENDER_ICON = os.path.join(SCRIPTS_DIR, "theme", "icons", "download.svg")
FOLDER_ICON = os.path.join(SCRIPT_DIR, "icons", "folder.svg")
LOCK = "/tmp/wallpaper-adjust.pid"
RADIUS_FILE = os.path.join(THEMER_DIR, "corner-radius.json")
STILL_CACHE = os.path.expanduser("~/.cache/flipfrog-wallpaper-fit/stills")

PREVIEW_MAX = 1600       # lado largo del pixbuf de trabajo
BLUR_BASE = 320          # ancho de la copia que se desenfoca para la vista previa
EDITOR_W, EDITOR_H = 680, 360
LAYOUT_W, LAYOUT_H = 680, 120
SIDE_W = 290
HANDLE = 12
SWATCH = 26
SWATCH_GAP = 6
N_SWATCHES = 7
MIN_CROP = 0.05
MODE_LABELS = {
    "fill": t("fondo", "modo_rellenar"),
    "blur": t("fondo", "modo_doble_capa"),
    "stretch": t("fondo", "modo_estirar"),
    "center": t("fondo", "modo_centrar"),
}
MODE_TIPS = {
    "fill": t("fondo", "tip_rellenar"),
    "blur": t("fondo", "tip_doble_capa"),
    "stretch": t("fondo", "tip_estirar"),
    "center": t("fondo", "tip_centrar"),
}


# "Ajustar" (fit) se quitó del popup: es Doble capa con negro atrás.
UI_MODES = tuple(m for m in fit.MODES if m != "fit")


def _ui_setting(s):
    """Un ajuste "fit" guardado (de antes o de otra máquina) se muestra como
    su equivalente: Doble capa con color negro atrás."""
    if s["mode"] == "fit":
        s = dict(s, mode="blur", back="color", color="#000000")
    return s


def _rgb(name, fallback):
    try:
        r, g, b, _a = common.theme_color_rgba(name)
        return r / 255, g / 255, b / 255
    except (OSError, AttributeError, ValueError):
        return fallback


def still_image(path):
    """Imagen fija para la vista previa (un frame si es video)."""
    if not wallpaper.is_video(path):
        return path
    os.makedirs(STILL_CACHE, exist_ok=True)
    key = hashlib.sha1(f"{path}:{os.path.getmtime(path)}".encode()).hexdigest() + ".png"
    frame = os.path.join(STILL_CACHE, key)
    if not os.path.isfile(frame):
        subprocess.run(["ffmpegthumbnailer", "-i", path, "-o", frame, "-s", "0"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    return frame if os.path.isfile(frame) else None


def cover_rect_in(rect, ratio_px, src_w, src_h):
    """Rectángulo más grande con proporción `ratio_px` (ancho/alto en
    pixeles) dentro de `rect`, centrado en él."""
    x, y, w, h = rect
    w_px, h_px = w * src_w, h * src_h
    if w_px / h_px > ratio_px:
        nw = h_px * ratio_px / src_w
        return [x + (w - nw) / 2, y, nw, h]
    nh = w_px / ratio_px / src_h
    return [x, y + (h - nh) / 2, w, nh]


class WallpaperAdjust:
    def __init__(self, path):
        self.path = os.path.abspath(os.path.expanduser(path))
        self.monitors = fit.monitors()
        still = still_image(self.path)
        if not still or not self.monitors:
            subprocess.run(["notify-send", t("fondo", "titulo"), t("fondo", "error_abrir")])
            sys.exit(1)
        self.still = still

        _fmt, self.src_w, self.src_h = GdkPixbuf.Pixbuf.get_file_info(still)
        self.pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(still, PREVIEW_MAX, PREVIEW_MAX, True)
        self.blur_cache = {}
        self.mask_cache = {}
        self.small = None

        own = fit.load_own(self.path)
        folder, preset = fit.folder_preset(self.path)
        # Preset por carpeta: el más cercano que ya exista, si no la del archivo.
        self.folder = folder or fit.collapse_home(os.path.dirname(self.path))
        self.from_folder = not own and bool(preset)
        saved = own or preset
        self.settings = {}
        for m in self.monitors:
            s = saved.get(m["name"])
            if s and "crop" not in s:  # el preset no guarda recorte
                s = dict(s, crop=self._default_crop(s.get("mode"), m["name"]))
            if s:
                self.settings[m["name"]] = _ui_setting(fit.normalized(s))
            else:
                self.settings[m["name"]] = fit.normalized(
                    {"mode": "fill", "crop": fit.cover_crop(self.src_w, self.src_h, m["width"], m["height"])})
        # El monitor más ancho primero: casi siempre es el que hay que ajustar.
        self.primary = max(self.monitors, key=lambda m: m["width"] / m["height"])["name"]
        self.current = self.primary
        self.drag = None
        self.picking = False
        self._pixels = None
        self.palette = self._image_palette()
        # Todos los monitores a la vez, salvo que ya se hayan guardado
        # distintos (fuera del recorte, que depende de cada pantalla).
        params = {json.dumps({k: v for k, v in st.items() if k != "crop"}, sort_keys=True)
                  for st in self.settings.values()}
        self.linked = len(params) <= 1
        self.applying = False

        self.theme_radius = self._read_theme_radius()
        self.accent = _rgb("myforegroundhover", (0.8, 0.6, 0.5))
        self.fg = _rgb("myforeground", (1, 1, 1))

        # Antes que el CSS propio: con la misma prioridad gana el último
        # provider cargado, no el selector más específico.
        load_module_css(TOGGLE_CSS)
        self.window, container = build_layer_window("wallpaper-adjust", CSS_FILE)
        container.set_name("wa-container")
        position_fixed_top(container, margin=50)
        self.window.connect("key-press-event", self._on_key)

        title = Gtk.Label(label=t("fondo", "titulo"))
        title.set_name("wa-title")
        title.set_halign(Gtk.Align.START)
        name = Gtk.Label(label=os.path.basename(self.path))
        name.set_name("wa-file")
        name.set_halign(Gtk.Align.START)
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        name.set_max_width_chars(80)
        container.pack_start(title, False, False, 0)
        container.pack_start(name, False, False, 0)

        body = Gtk.Box(spacing=20)
        body.set_name("wa-body")
        container.pack_start(body, True, True, 0)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.set_name("wa-side")
        side.set_size_request(SIDE_W, -1)
        body.pack_start(left, False, False, 0)
        body.pack_start(side, False, False, 0)

        # --- izquierda: monitores + recorte
        scope, self.scope_buttons = self._segmented(
            (("all", t("fondo", "aplicar_todos"), t("fondo", "tip_aplicar_todos")),
             ("one", t("fondo", "aplicar_uno"), t("fondo", "tip_aplicar_uno"))),
            "all" if self.linked else "one", self._on_scope)
        scope.set_sensitive(len(self.monitors) > 1)
        left.pack_start(self._header(self._section(t("fondo", "seccion_resultado")), scope), False, False, 0)
        self.layout_area = Gtk.DrawingArea()
        self.layout_area.set_size_request(LAYOUT_W, self._layout_height())
        self.layout_area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.layout_area.connect("draw", self._draw_layout)
        self.layout_area.connect("button-press-event", self._on_layout_click)
        self.layout_area.set_tooltip_text(t("fondo", "tip_monitores"))
        left.pack_start(self.layout_area, False, False, 0)

        self.editor_label = self._section("")
        reset = self._tool_button(t("fondo", "restablecer"), t("fondo", "tip_restablecer"), self._on_reset)
        left.pack_start(self._header(self.editor_label, reset), False, False, 0)
        self.editor = Gtk.DrawingArea()
        self.editor.set_name("wa-editor")
        self.editor.set_size_request(EDITOR_W, EDITOR_H)
        self.editor.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                               | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK)
        self.editor.connect("draw", self._draw_editor)
        self.editor.connect("button-press-event", self._on_press)
        self.editor.connect("button-release-event", self._on_release)
        self.editor.connect("motion-notify-event", self._on_motion)
        self.editor.connect("scroll-event", self._on_scroll)
        self.editor.set_tooltip_text(t("fondo", "tip_recorte"))
        left.pack_start(self.editor, True, True, 0)

        # --- derecha: modo, ajustes, opciones
        side.pack_start(self._header(self._section(t("fondo", "seccion_modo"))), False, False, 0)
        modes = Gtk.Grid()
        modes.set_name("wa-modes")
        modes.set_column_homogeneous(True)
        modes.set_row_spacing(4)
        modes.set_column_spacing(4)
        self.mode_buttons = {}
        for i, mode in enumerate(UI_MODES):
            btn = Gtk.ToggleButton(label=MODE_LABELS[mode])
            btn.get_style_context().add_class("wa-mode")
            btn.get_child().set_xalign(0.0)
            btn.set_tooltip_text(MODE_TIPS[mode])
            btn.connect("toggled", self._on_mode, mode)
            self.mode_buttons[mode] = btn
            modes.attach(btn, i % 2, i // 2, 1, 1)
        side.pack_start(modes, False, False, 0)

        side.pack_start(self._header(self._section(t("fondo", "seccion_ajustes"))), False, False, 0)
        self.slider_boxes = {}
        back_row = Gtk.Box(spacing=8)
        back_row.get_style_context().add_class("wa-slider")
        back_label = Gtk.Label(label=t("fondo", "capa_atras"))
        back_label.get_style_context().add_class("wa-slider-label")
        back_seg, self.back_buttons = self._segmented(
            (("image", t("fondo", "atras_imagen"), t("fondo", "tip_atras_imagen")),
             ("color", t("fondo", "atras_color"), t("fondo", "tip_atras_color"))),
            "image", self._on_back)
        back_row.pack_start(back_label, False, False, 0)
        back_row.pack_end(back_seg, False, False, 0)
        side.pack_start(back_row, False, False, 0)
        self.back_row = back_row

        self.back_stack = Gtk.Stack()
        image_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.blur_scale = self._slider(image_page, t("fondo", "desenfoque"), 0.5, 10, 0.5, "blur")
        self.back_stack.add_named(image_page, "image")
        self.back_stack.add_named(self._color_page(), "color")
        side.pack_start(self.back_stack, False, False, 0)
        self.dim_scale = self._slider(side, t("fondo", "oscurecer"), 0, 80, 5, "dim", t("fondo", "tip_oscurecer"))
        dim_seg, self.dim_buttons = self._segmented(
            (("back", t("fondo", "oscurecer_atras"), t("fondo", "tip_oscurecer_atras")),
             ("front", t("fondo", "oscurecer_encima"), t("fondo", "tip_oscurecer_encima")),
             ("both", t("fondo", "oscurecer_ambas"), t("fondo", "tip_oscurecer_ambas"))),
            "back", self._on_dim_target)
        dim_seg.set_halign(Gtk.Align.FILL)
        dim_seg.set_homogeneous(True)
        for btn in self.dim_buttons.values():
            btn.set_hexpand(True)
        self.slider_boxes["dim"].pack_start(dim_seg, False, False, 0)
        self.size_scale = self._slider(side, t("fondo", "tamano_capa"), fit.MIN_SIZE, 100, 5, "size",
                                       t("fondo", "tip_tamano_capa"))
        self.feather_scale = self._slider(side, t("fondo", "degradar_bordes"), 0, fit.MAX_FEATHER, 5, "feather",
                                          t("fondo", "tip_degradar_bordes"))
        self.shadow_scale = self._slider(side, t("fondo", "sombra"), 0, 100, 5, "shadow", t("fondo", "tip_sombra"))
        round_row = Gtk.Box(spacing=8)
        round_row.get_style_context().add_class("wa-slider")
        round_row.set_tooltip_text(t("fondo", "tip_redondeo_tema", radio=self.theme_radius))
        round_label = Gtk.Label(label=t("fondo", "redondeo_tema"))
        round_label.get_style_context().add_class("wa-slider-label")
        self.round_switch = Gtk.Switch()
        self.round_switch.get_style_context().add_class("toggle-row-switch")
        self.round_switch.set_valign(Gtk.Align.CENTER)
        self.round_switch.connect("notify::active", self._on_round)
        round_row.pack_start(round_label, False, False, 0)
        round_row.pack_end(self.round_switch, False, False, 0)
        side.pack_start(round_row, False, False, 0)
        self.slider_boxes["round"] = round_row

        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        options.pack_start(self._header(self._section(t("fondo", "seccion_opciones"))), False, False, 0)
        _w, self.palette_switch, _h = build_switch_row(
            options, svg_icon_image(DETECT_ICON, size=16), t("fondo", "detectar_paleta"),
            False, lambda _state: None)  # siempre apagado al abrir
        _w.set_tooltip_text(t("fondo", "tip_detectar_paleta"))
        _w, self.folder_switch, _h = build_switch_row(
            options, svg_icon_image(FOLDER_ICON, size=16),
            t("fondo", "toda_carpeta", carpeta=os.path.basename(self.folder)),
            self.from_folder, lambda _state: None)
        others = [f for f in fit.own_in_folder(self.folder) if f != fit.collapse_home(self.path)]
        _w.set_tooltip_text(t("fondo", "tip_toda_carpeta", carpeta=self.folder, n=len(others)))
        self.prerender_switch = None
        if wallpaper.is_video(self.path):
            _w, self.prerender_switch, _h = build_switch_row(
                options, svg_icon_image(RENDER_ICON, size=16), t("fondo", "prerender"),
                bool(fit.get_option("prerender_video", True)), lambda _state: None)
            _w.set_tooltip_text(t("fondo", "tip_prerender"))
        side.pack_end(options, False, False, 0)

        # --- pie
        bottom = Gtk.Box(spacing=8)
        bottom.set_name("wa-bottom")
        self.status = Gtk.Label()
        self.status.set_name("wa-status")
        self.status.set_halign(Gtk.Align.START)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        bottom.pack_start(self.status, True, True, 0)
        cancel = Gtk.Button(label=t("fondo", "cancelar"))
        cancel.get_style_context().add_class("wa-tool")
        cancel.connect("clicked", lambda *_: self.window.destroy())
        self.apply_btn = Gtk.Button()
        apply_box = Gtk.Box(spacing=8)
        apply_box.set_halign(Gtk.Align.CENTER)
        self.apply_spinner = Gtk.Spinner()
        self.apply_spinner.set_no_show_all(True)
        apply_box.pack_start(self.apply_spinner, False, False, 0)
        apply_box.pack_start(Gtk.Label(label=t("fondo", "aplicar")), False, False, 0)
        self.apply_btn.add(apply_box)
        self.apply_btn.get_style_context().add_class("wa-apply")
        self.apply_btn.connect("clicked", self._on_apply)
        bottom.pack_end(self.apply_btn, False, False, 0)
        bottom.pack_end(cancel, False, False, 0)
        container.pack_start(bottom, False, False, 0)

        self.window.connect("destroy", lambda *_: Gtk.main_quit())
        self.window.show_all()
        self._select(self.current)

    # --- widgets -----------------------------------------------------

    def _section(self, text):
        label = Gtk.Label(label=text)
        label.get_style_context().add_class("wa-section")
        label.set_halign(Gtk.Align.START)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        return label

    @staticmethod
    def _header(label, button=None):
        row = Gtk.Box(spacing=8)
        row.get_style_context().add_class("wa-header")
        row.pack_start(label, True, True, 0)
        if button:
            row.pack_end(button, False, False, 0)
        return row

    @staticmethod
    def _tool_button(text, tip, callback):
        btn = Gtk.Button(label=text)
        btn.get_style_context().add_class("wa-link")
        btn.set_tooltip_text(tip)
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect("clicked", callback)
        return btn

    @staticmethod
    def _segmented(options, active, callback):
        """Botones pegados de los que siempre queda uno marcado."""
        box = Gtk.Box()
        box.get_style_context().add_class("wa-segmented")
        box.set_valign(Gtk.Align.CENTER)
        buttons = {}
        for key, text, tip in options:
            btn = Gtk.ToggleButton(label=text)
            btn.get_style_context().add_class("wa-seg")
            btn.set_tooltip_text(tip)
            btn.set_active(key == active)
            buttons[key] = btn
            box.pack_start(btn, False, False, 0)

        def on_toggled(btn, key):
            if box.syncing:
                return
            box.syncing = True
            for k, b in buttons.items():
                b.set_active(k == key)
            box.syncing = False
            callback(key)

        box.syncing = False
        for key, btn in buttons.items():
            btn.connect("toggled", on_toggled, key)
        return box, buttons

    @staticmethod
    def _set_segment(buttons, key):
        box = next(iter(buttons.values())).get_parent()
        box.syncing = True
        for k, b in buttons.items():
            b.set_active(k == key)
        box.syncing = False

    def _color_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.get_style_context().add_class("wa-slider")
        top = Gtk.Box(spacing=8)
        label = Gtk.Label(label=t("fondo", "color_imagen"))
        label.get_style_context().add_class("wa-slider-label")
        self.color_value = Gtk.Label()
        self.color_value.get_style_context().add_class("wa-slider-value")
        top.pack_start(label, False, False, 0)
        top.pack_end(self.color_value, False, False, 0)
        page.pack_start(top, False, False, 0)

        strip = Gtk.Box(spacing=8)
        strip.set_name("wa-swatches")
        self.swatches = Gtk.DrawingArea()
        self.swatches.set_size_request(N_SWATCHES * (SWATCH + SWATCH_GAP), SWATCH + 4)
        self.swatches.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.swatches.connect("draw", self._draw_swatches)
        self.swatches.connect("button-press-event", self._on_swatch_click)
        self.swatches.set_tooltip_text(t("fondo", "tip_paleta_imagen"))
        self.picker = Gtk.ToggleButton()
        self.picker.add(svg_icon_image(DETECT_ICON, size=16))
        self.picker.get_style_context().add_class("wa-link")
        self.picker.set_tooltip_text(t("fondo", "tip_cuentagotas"))
        self.picker.set_valign(Gtk.Align.CENTER)
        self.picker.connect("toggled", self._on_picker)
        strip.pack_start(self.swatches, False, False, 0)
        strip.pack_end(self.picker, False, False, 0)
        page.pack_start(strip, False, False, 0)
        return page

    def _slider(self, parent, text, lo, hi, step, key, tip=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.get_style_context().add_class("wa-slider")
        top = Gtk.Box(spacing=8)
        label = Gtk.Label(label=text)
        label.get_style_context().add_class("wa-slider-label")
        label.set_halign(Gtk.Align.START)
        value = Gtk.Label()
        value.get_style_context().add_class("wa-slider-value")
        value.set_width_chars(4)
        value.set_xalign(1.0)
        top.pack_start(label, True, True, 0)
        top.pack_end(value, False, False, 0)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        scale.set_draw_value(False)
        scale.connect("value-changed", self._on_slider, key, value)
        # value-changed no se emite si el valor inicial ya es el del ajuste.
        value.set_text(self._slider_text(key, lo))
        box.pack_start(top, False, False, 0)
        box.pack_start(scale, False, False, 0)
        if tip:
            box.set_tooltip_text(tip)
        parent.pack_start(box, False, False, 0)
        self.slider_boxes[key] = box
        return scale

    def _monitor(self, name):
        return next(m for m in self.monitors if m["name"] == name)

    def _select(self, name):
        self.current = name
        s = self.settings[name]
        m = self._monitor(name)
        self._syncing = True
        for mode, btn in self.mode_buttons.items():
            btn.set_active(mode == s["mode"])
        self.blur_scale.set_value(s["blur"])
        self.dim_scale.set_value(s["dim"])
        self.size_scale.set_value(s["size"])
        self.feather_scale.set_value(s["feather"])
        self.shadow_scale.set_value(s["shadow"])
        self._syncing = False
        color = s.get("back") == "color"
        self._set_segment(self.back_buttons, "color" if color else "image")
        self._set_segment(self.dim_buttons, s.get("dim_target", "back"))
        self._syncing = True
        self.round_switch.set_active(bool(s.get("round")))
        self._syncing = False
        self.back_stack.set_visible_child_name("color" if color else "image")
        self.color_value.set_text(s.get("color", "").upper())
        visible = {"blur": s["mode"] == "blur", "dim": s["mode"] == "blur"}
        for key in ("size", "feather", "shadow"):
            visible[key] = s["mode"] == "blur"
        visible["round"] = s["mode"] == "blur" and self.theme_radius > 0
        # Atenuados, no ocultos: así el popup no cambia de alto con el modo.
        for key, box in self.slider_boxes.items():
            box.set_sensitive(visible[key])
        self.back_row.set_sensitive(s["mode"] == "blur")
        self.back_stack.set_sensitive(s["mode"] == "blur")
        if s["mode"] != "blur" and self.picker.get_active():
            self.picker.set_active(False)
        self.editor_label.set_text(t("fondo", "seccion_recorte", monitor=name,
                                     size=f"{m['width']}×{m['height']}"))
        self._redraw()

    def _redraw(self):
        self.layout_area.queue_draw()
        self.editor.queue_draw()
        self.swatches.queue_draw()

    def _changed(self):
        """Tras editar el monitor actual: con "Todos", lo copia a los demás."""
        if self.linked:
            src = self.settings[self.current]
            for m in self.monitors:
                if m["name"] == self.current:
                    continue
                st = dict(src)
                if src.get("round"):
                    st["round"] = self._round_px(m)
                st["crop"] = (self._matching_crop(src["crop"], m) if src["mode"] == "fill"
                              else list(src["crop"]))
                self.settings[m["name"]] = st
        self._redraw()

    def _matching_crop(self, crop, m):
        """Rellenar en otro monitor: mismo centro y mismo acercamiento
        respecto a su recorte completo, con la proporción de ese monitor."""
        cur = self._monitor(self.current)
        ref = fit.cover_crop(self.src_w, self.src_h, cur["width"], cur["height"])
        z = min(1.0, crop[2] / ref[2])
        other = fit.cover_crop(self.src_w, self.src_h, m["width"], m["height"])
        w, h = other[2] * z, other[3] * z
        cx, cy = crop[0] + crop[2] / 2, crop[1] + crop[3] / 2
        return [min(max(0.0, cx - w / 2), 1 - w), min(max(0.0, cy - h / 2), 1 - h), w, h]

    # --- color de la capa de atrás -----------------------------------

    def _image_palette(self):
        """Colores dominantes de la imagen, de oscuro a claro."""
        try:
            from PIL import Image
            img = Image.open(self.still).convert("RGB")
            img.thumbnail((150, 150))
            quant = img.quantize(colors=N_SWATCHES, method=Image.Quantize.MEDIANCUT)
            pal = quant.getpalette()
            idx = [i for _c, i in sorted(quant.getcolors(N_SWATCHES) or [], reverse=True)]
        except (OSError, ValueError):
            return ["#000000"]
        colors = [tuple(pal[i * 3:i * 3 + 3]) for i in idx]
        colors.sort(key=lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2])
        return ["#%02x%02x%02x" % c for c in colors]

    def _set_color(self, color):
        s = self.settings[self.current]
        s["back"], s["color"] = "color", color
        self.color_value.set_text(color.upper())
        self._changed()

    @staticmethod
    def _read_theme_radius():
        """Redondeo del tema (el mismo que decorations.lua: 15 si no hay archivo)."""
        try:
            with open(RADIUS_FILE) as f:
                return max(0, int(json.load(f).get("radius", 15)))
        except (OSError, ValueError, TypeError, AttributeError):
            return 15

    def _round_px(self, m):
        """Radio del tema en pixeles físicos de ese monitor (como las ventanas)."""
        return max(1, round(self.theme_radius * m["width"] / max(1, m["lw"])))

    def _on_round(self, switch, _param):
        if getattr(self, "_syncing", False):
            return
        s = self.settings[self.current]
        if switch.get_active() and self.theme_radius > 0:
            s["round"] = self._round_px(self._monitor(self.current))
        else:
            s.pop("round", None)
        self._changed()

    def _on_dim_target(self, key):
        s = self.settings[self.current]
        if key == "back":
            s.pop("dim_target", None)
        else:
            s["dim_target"] = key
        self._changed()

    def _on_back(self, key):
        s = self.settings[self.current]
        if key == "color":
            self._set_color(s.get("color") or (self.palette[0] if self.palette else "#000000"))
            self.back_stack.set_visible_child_name("color")
        else:
            s.pop("back", None)
            self.back_stack.set_visible_child_name("image")
            self.picker.set_active(False)
            self._changed()

    def _draw_swatches(self, _area, cr):
        current = self.settings[self.current].get("color")
        for i, color in enumerate(self.palette):
            x = i * (SWATCH + SWATCH_GAP) + 2
            r, g, b = fit.hex_rgb(color)
            self._rounded(cr, x, 2, SWATCH, SWATCH, 5)
            cr.set_source_rgb(r / 255, g / 255, b / 255)
            cr.fill_preserve()
            cr.set_line_width(2 if color == current else 1)
            if color == current:
                cr.set_source_rgb(*self.accent)
            else:
                cr.set_source_rgba(*self.fg, 0.2)
            cr.stroke()

    @staticmethod
    def _rounded(cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -1.5708, 0)
        cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
        cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
        cr.arc(x + r, y + r, r, 3.1416, 4.7124)
        cr.close_path()

    def _on_swatch_click(self, _w, event):
        i = int(event.x // (SWATCH + SWATCH_GAP))
        if event.button == 1 and 0 <= i < len(self.palette):
            self.picker.set_active(False)
            self._set_color(self.palette[i])
        return True

    def _on_picker(self, btn):
        self.picking = btn.get_active()
        win = self.editor.get_window()
        if win:
            win.set_cursor(Gdk.Cursor.new_from_name(self.editor.get_display(), "crosshair")
                           if self.picking else None)

    def _sample(self, wx, wy):
        """Color del pixbuf de trabajo bajo (wx, wy) del editor, o None."""
        ix, iy, iw, ih = self._image_rect()
        if not (ix <= wx < ix + iw and iy <= wy < iy + ih):
            return None
        pb = self.pixbuf
        if self._pixels is None:
            self._pixels = pb.get_pixels()
        px = min(pb.get_width() - 1, int((wx - ix) / iw * pb.get_width()))
        py = min(pb.get_height() - 1, int((wy - iy) / ih * pb.get_height()))
        o = py * pb.get_rowstride() + px * pb.get_n_channels()
        return "#%02x%02x%02x" % tuple(self._pixels[o:o + 3])

    # --- geometría ---------------------------------------------------

    def _ratio(self, name=None):
        m = self._monitor(name or self.current)
        return m["width"] / m["height"]

    def _image_rect(self):
        """Dónde se dibuja la imagen completa dentro del editor."""
        aw, ah = self.editor.get_allocated_width(), self.editor.get_allocated_height()
        scale = min(aw / self.src_w, ah / self.src_h)
        iw, ih = self.src_w * scale, self.src_h * scale
        return (aw - iw) / 2, (ah - ih) / 2, iw, ih

    def _crop_widget_rect(self):
        ix, iy, iw, ih = self._image_rect()
        x, y, w, h = self.settings[self.current]["crop"]
        return ix + x * iw, iy + y * ih, w * iw, h * ih

    def _layout_scale(self):
        min_x = min(m["x"] for m in self.monitors)
        min_y = min(m["y"] for m in self.monitors)
        max_x = max(m["x"] + m["lw"] for m in self.monitors)
        max_y = max(m["y"] + m["lh"] for m in self.monitors)
        scale = min((LAYOUT_W - 20) / (max_x - min_x), (LAYOUT_H - 10) / (max_y - min_y))
        off_x = 0  # alineado a la izquierda, como los títulos
        return scale, min_x, min_y, off_x

    def _layout_height(self):
        scale, min_y = self._layout_scale()[0], min(m["y"] for m in self.monitors)
        max_y = max(m["y"] + m["lh"] for m in self.monitors)
        return int((max_y - min_y) * scale) + 6

    def _monitor_boxes(self):
        scale, min_x, min_y, off_x = self._layout_scale()
        gap = 3
        return [(m, off_x + (m["x"] - min_x) * scale + gap, (m["y"] - min_y) * scale + gap,
                 m["lw"] * scale - 2 * gap, m["lh"] * scale - 2 * gap) for m in self.monitors]

    # --- dibujo ------------------------------------------------------

    def _blurred(self, radius):
        key = round(radius, 1)
        if key not in self.blur_cache:
            from PIL import Image, ImageFilter
            if self.small is None:
                img = Image.open(self.still).convert("RGB")
                img.thumbnail((BLUR_BASE, BLUR_BASE * 4))
                self.small = img
            out = self.small.filter(ImageFilter.GaussianBlur(radius=max(0.1, key)))
            data = GLib.Bytes.new(out.tobytes())
            self.blur_cache[key] = GdkPixbuf.Pixbuf.new_from_bytes(
                data, GdkPixbuf.Colorspace.RGB, False, 8, out.width, out.height, out.width * 3)
        return self.blur_cache[key]

    @staticmethod
    def _a8_surface(img):
        """cairo.ImageSurface A8 desde una imagen "L" de Pillow."""
        w, h = img.size
        stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, w)
        raw = img.tobytes()
        data = bytearray(stride * h)
        for row in range(h):
            data[row * stride:row * stride + w] = raw[row * w:(row + 1) * w]
        return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_A8, w, h, stride)

    def _paint_shadow(self, cr, shadow, x0, y0, w0, h0, fx, fy, dw, dh):
        """Misma sombra que wallpaper_fit.filter_graph, en chico."""
        sw, sh = max(8, int(w0 / 2)), max(8, int(h0 / 2))
        k = sw / w0
        box = (round((fx - x0) * k), round((fy - y0 + fit.SHADOW_OFFSET * h0) * k),
               round((fx - x0 + dw) * k), round((fy - y0 + fit.SHADOW_OFFSET * h0 + dh) * k))
        key = ("shadow", sw, sh, box, shadow)
        if key not in self.mask_cache:
            from PIL import Image, ImageDraw, ImageFilter
            img = Image.new("L", (sw, sh), 0)
            ImageDraw.Draw(img).rectangle(box, fill=255)
            img = img.filter(ImageFilter.GaussianBlur(max(0.5, fit.SHADOW_SIGMA * sh)))
            alpha = shadow / 100 * 0.9
            img = img.point(lambda v: int(v * alpha))
            self.mask_cache[key] = self._a8_surface(img)
        mask = self.mask_cache[key]
        cr.save()
        cr.set_source_rgb(0, 0, 0)
        cr.translate(x0, y0)
        cr.scale(w0 / sw, h0 / sh)
        cr.mask_surface(mask, 0, 0)
        cr.restore()

    def _feather_mask(self, dw, dh, feather):
        """Máscara de alfa de los bordes degradados, mismas proporciones
        que la de wallpaper_fit.filter_graph."""
        mw, mh = max(8, int(dw / 2)), max(8, int(dh / 2))
        key = (mw, mh, feather)
        if key not in self.mask_cache:
            from PIL import Image, ImageDraw, ImageFilter
            edge = max(1.0, feather / 100 * min(mw, mh))
            inset = max(1, round(edge / 2))
            img = Image.new("L", (mw, mh), 0)
            ImageDraw.Draw(img).rectangle((inset, inset, mw - inset - 1, mh - inset - 1), fill=255)
            img = img.filter(ImageFilter.GaussianBlur(max(0.5, edge / 4)))
            img = img.point(lambda v: v * v // 255)  # misma curva que el lut de ffmpeg
            self.mask_cache[key] = self._a8_surface(img)
        return self.mask_cache[key]

    def _paint_region(self, cr, pixbuf, region, dx, dy, dw, dh):
        """Pinta la parte `region` (fracciones) de `pixbuf` estirada a
        (dx, dy, dw, dh)."""
        x, y, w, h = region
        pw, ph = pixbuf.get_width(), pixbuf.get_height()
        sx, sy = dw / (w * pw), dh / (h * ph)
        cr.save()
        cr.rectangle(dx, dy, dw, dh)
        cr.clip()
        cr.translate(dx - x * pw * sx, dy - y * ph * sy)
        cr.scale(sx, sy)
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
        cr.paint()
        cr.restore()

    def _paint_result(self, cr, m, s, x0, y0, w0, h0):
        """Misma geometría que wallpaper_fit.filter_graph, en chico."""
        cr.save()
        cr.rectangle(x0, y0, w0, h0)
        cr.clip()
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        cx, cy, cw, ch = s["crop"]
        cw_px, ch_px = cw * self.src_w, ch * self.src_h
        mode = s["mode"]
        if mode in ("fill", "stretch"):
            region = s["crop"] if mode == "stretch" else cover_rect_in(s["crop"], w0 / h0, self.src_w, self.src_h)
            self._paint_region(cr, self.pixbuf, region, x0, y0, w0, h0)
        elif mode == "center":
            k = w0 / m["width"]
            dw, dh = cw_px * k, ch_px * k
            self._paint_region(cr, self.pixbuf, s["crop"], x0 + (w0 - dw) / 2, y0 + (h0 - dh) / 2, dw, dh)
        else:
            dim_back, dim_front = fit.dims(s) if mode == "blur" else (False, False)
            if mode == "blur" and s.get("back") == "color":
                r, g, b = fit.hex_rgb(s["color"])
                cr.set_source_rgb(r / 255, g / 255, b / 255)
                cr.paint()
            elif mode == "blur":
                cover = max(m["width"] / cw_px, m["height"] / ch_px)
                radius = s["blur"] * m["width"] / 100 / cover * (BLUR_BASE / self.src_w)
                bg = self._blurred(radius)
                self._paint_region(cr, bg, cover_rect_in(s["crop"], w0 / h0, self.src_w, self.src_h),
                                   x0, y0, w0, h0)
            if dim_back:
                cr.set_source_rgba(0, 0, 0, s["dim"] / 100)
                cr.paint()
            k = min(w0 / cw_px, h0 / ch_px) * s["size"] / 100
            dw, dh = cw_px * k, ch_px * k
            fx, fy = x0 + (w0 - dw) / 2, y0 + (h0 - dh) / 2
            if s["shadow"]:
                self._paint_shadow(cr, s["shadow"], x0, y0, w0, h0, fx, fy, dw, dh)
            if s.get("round"):
                cr.save()
                self._rounded(cr, fx, fy, dw, dh, min(s["round"] * w0 / m["width"], dw / 2, dh / 2))
                cr.clip()
            if s["feather"]:
                cr.push_group()
                self._paint_region(cr, self.pixbuf, s["crop"], fx, fy, dw, dh)
                if dim_front:
                    cr.rectangle(fx, fy, dw, dh)
                    cr.set_source_rgba(0, 0, 0, s["dim"] / 100)
                    cr.fill()
                cr.pop_group_to_source()
                mask = self._feather_mask(dw, dh, s["feather"])
                cr.translate(fx, fy)
                cr.scale(dw / mask.get_width(), dh / mask.get_height())
                cr.mask_surface(mask, 0, 0)
            else:
                self._paint_region(cr, self.pixbuf, s["crop"], fx, fy, dw, dh)
                if dim_front:
                    cr.rectangle(fx, fy, dw, dh)
                    cr.set_source_rgba(0, 0, 0, s["dim"] / 100)
                    cr.fill()
            if s.get("round"):
                cr.restore()
        cr.restore()

    def _draw_layout(self, _area, cr):
        for m, x, y, w, h in self._monitor_boxes():
            self._paint_result(cr, m, self.settings[m["name"]], x, y, w, h)
            selected = m["name"] == self.current
            cr.set_line_width(3 if selected else 1)
            if selected:
                cr.set_source_rgb(*self.accent)
            else:
                cr.set_source_rgba(*self.fg, 0.35)
            cr.rectangle(x, y, w, h)
            cr.stroke()
            cr.set_font_size(12)
            label = f"{m['name']} · {MODE_LABELS[self.settings[m['name']]['mode']]}"
            ext = cr.text_extents(label)
            cr.set_source_rgba(0, 0, 0, 0.6)
            cr.rectangle(x + 6, y + 6, ext.width + 12, 20)
            cr.fill()
            cr.set_source_rgb(*(self.accent if selected else self.fg))
            cr.move_to(x + 12, y + 20)
            cr.show_text(label)

    def _draw_editor(self, _area, cr):
        ix, iy, iw, ih = self._image_rect()
        self._paint_region(cr, self.pixbuf, fit.FULL, ix, iy, iw, ih)
        rx, ry, rw, rh = self._crop_widget_rect()
        cr.set_source_rgba(0, 0, 0, 0.6)
        cr.rectangle(ix, iy, iw, ih)
        cr.rectangle(rx, ry, rw, rh)
        cr.set_fill_rule(1)  # EVEN_ODD: oscurece solo lo de fuera del recorte
        cr.fill()
        cr.set_fill_rule(0)
        cr.set_source_rgb(*self.accent)
        cr.set_line_width(2)
        cr.rectangle(rx, ry, rw, rh)
        cr.stroke()
        # tercios
        cr.set_source_rgba(*self.fg, 0.25)
        cr.set_line_width(1)
        for i in (1, 2):
            cr.move_to(rx + rw * i / 3, ry)
            cr.line_to(rx + rw * i / 3, ry + rh)
            cr.move_to(rx, ry + rh * i / 3)
            cr.line_to(rx + rw, ry + rh * i / 3)
        cr.stroke()
        cr.set_source_rgb(*self.accent)
        for hx, hy in self._corners(rx, ry, rw, rh):
            cr.rectangle(hx - HANDLE / 2, hy - HANDLE / 2, HANDLE, HANDLE)
        cr.fill()

    @staticmethod
    def _corners(rx, ry, rw, rh):
        return ((rx, ry), (rx + rw, ry), (rx, ry + rh), (rx + rw, ry + rh))

    # --- recorte -----------------------------------------------------

    def _locked(self):
        return self.settings[self.current]["mode"] == "fill"

    def _on_press(self, _w, event):
        if event.button != 1:
            return False
        if self.picking:
            color = self._sample(event.x, event.y)
            if color:
                self.picker.set_active(False)
                self._set_color(color)
            return True
        rx, ry, rw, rh = self._crop_widget_rect()
        crop = list(self.settings[self.current]["crop"])
        for i, (hx, hy) in enumerate(self._corners(rx, ry, rw, rh)):
            if abs(event.x - hx) <= HANDLE and abs(event.y - hy) <= HANDLE:
                x, y, w, h = crop
                fixed = ((x + w, y + h), (x, y + h), (x + w, y), (x, y))[i]
                self.drag = ("resize", fixed)
                return True
        if rx <= event.x <= rx + rw and ry <= event.y <= ry + rh:
            self.drag = ("move", event.x, event.y, crop)
            self.editor.get_window().set_cursor(Gdk.Cursor.new_from_name(self.editor.get_display(), "grabbing"))
            return True
        return False

    def _on_release(self, _w, _event):
        if self.drag:
            self.drag = None
            self.editor.get_window().set_cursor(None)

    def _on_motion(self, _w, event):
        if self.picking:
            return
        if not self.drag:
            rx, ry, rw, rh = self._crop_widget_rect()
            cursor = None
            if any(abs(event.x - hx) <= HANDLE and abs(event.y - hy) <= HANDLE
                   for hx, hy in self._corners(rx, ry, rw, rh)):
                cursor = "crosshair"
            elif rx <= event.x <= rx + rw and ry <= event.y <= ry + rh:
                cursor = "grab"
            win = self.editor.get_window()
            win.set_cursor(Gdk.Cursor.new_from_name(self.editor.get_display(), cursor) if cursor else None)
            return
        ix, iy, iw, ih = self._image_rect()
        s = self.settings[self.current]
        if self.drag[0] == "move":
            _kind, x0, y0, (cx, cy, cw, ch) = self.drag
            nx = min(max(0.0, cx + (event.x - x0) / iw), 1 - cw)
            ny = min(max(0.0, cy + (event.y - y0) / ih), 1 - ch)
            s["crop"] = [nx, ny, cw, ch]
        else:
            fx, fy = self.drag[1]
            mx = min(max(0.0, (event.x - ix) / iw), 1.0)
            my = min(max(0.0, (event.y - iy) / ih), 1.0)
            s["crop"] = self._resize(fx, fy, mx, my)
        self._changed()

    def _resize(self, fx, fy, mx, my):
        dw_px = max(abs(mx - fx) * self.src_w, 1)
        dh_px = max(abs(my - fy) * self.src_h, 1)
        max_w = (fx if mx < fx else 1 - fx) * self.src_w
        max_h = (fy if my < fy else 1 - fy) * self.src_h
        if self._locked():
            r = self._ratio()
            if dw_px / dh_px > r:
                dh_px = dw_px / r
            else:
                dw_px = dh_px * r
            k = min(1.0, max_w / dw_px, max_h / dh_px)
            dw_px, dh_px = dw_px * k, dh_px * k
            min_px = MIN_CROP * min(self.src_w, self.src_h)
            if dw_px < min_px or dh_px < min_px:
                k = min_px / min(dw_px, dh_px)
                dw_px, dh_px = dw_px * k, dh_px * k
        else:
            dw_px = min(max(dw_px, MIN_CROP * self.src_w), max_w)
            dh_px = min(max(dh_px, MIN_CROP * self.src_h), max_h)
        w, h = dw_px / self.src_w, dh_px / self.src_h
        x = fx - w if mx < fx else fx
        y = fy - h if my < fy else fy
        return [max(0.0, x), max(0.0, y), min(w, 1.0), min(h, 1.0)]

    def _on_scroll(self, _w, event):
        s = self.settings[self.current]
        x, y, w, h = s["crop"]
        if event.direction == Gdk.ScrollDirection.UP:
            k = 0.92
        elif event.direction == Gdk.ScrollDirection.DOWN:
            k = 1 / 0.92
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            k = 1.0 + 0.08 * event.delta_y
        else:
            return False
        k = min(k, 1 / w, 1 / h)
        nw, nh = w * k, h * k
        if min(nw * self.src_w, nh * self.src_h) < MIN_CROP * min(self.src_w, self.src_h):
            return True
        cx, cy = x + w / 2, y + h / 2
        nx = min(max(0.0, cx - nw / 2), 1 - nw)
        ny = min(max(0.0, cy - nh / 2), 1 - nh)
        s["crop"] = [nx, ny, nw, nh]
        self._changed()
        return True

    # --- controles ---------------------------------------------------

    def _default_crop(self, mode, name=None):
        m = self._monitor(name or self.current)
        if mode == "fill":
            return fit.cover_crop(self.src_w, self.src_h, m["width"], m["height"])
        return list(fit.FULL)

    def _on_mode(self, btn, mode):
        if getattr(self, "_syncing", False):
            return
        if not btn.get_active():
            if self.settings[self.current]["mode"] == mode:
                self._syncing = True
                btn.set_active(True)  # siempre queda uno marcado
                self._syncing = False
            return
        s = self.settings[self.current]
        previous = s["mode"]
        s["mode"] = mode
        if mode == "fill" and previous != "fill":
            s["crop"] = cover_rect_in(s["crop"], self._ratio(), self.src_w, self.src_h)
        elif previous == "fill" and mode != "fill":
            # Con el recorte del monitor, ajustar se vería igual que rellenar.
            s["crop"] = list(fit.FULL)
        self._changed()
        self._select(self.current)

    @staticmethod
    def _slider_text(key, v):
        return f"{v:.1f}" if key == "blur" else f"{int(v)}%"

    def _on_slider(self, scale, key, value_label):
        v = scale.get_value()
        value_label.set_text(self._slider_text(key, v))
        if getattr(self, "_syncing", False):
            return
        self.settings[self.current][key] = round(v, 1) if key == "blur" else int(v)
        self._changed()

    def _on_reset(self, _btn):
        s = self.settings[self.current]
        s["crop"] = self._default_crop(s["mode"])
        self._changed()

    def _on_scope(self, key):
        self.linked = key == "all"
        self._changed()

    def _on_layout_click(self, _w, event):
        for m, x, y, w, h in self._monitor_boxes():
            if x <= event.x <= x + w and y <= event.y <= y + h:
                self._select(m["name"])
                return True
        return False

    def _on_key(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            if self.picking:
                self.picker.set_active(False)
                return True
            self.window.destroy()
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._on_apply(None)
            return True
        return False

    # --- aplicar -----------------------------------------------------

    def _on_apply(self, _btn):
        if self.applying:
            return
        self.applying = True
        self.apply_btn.set_sensitive(False)
        self.apply_spinner.show()
        self.apply_spinner.start()
        detect = self.palette_switch.get_active()
        if self.prerender_switch is not None:
            fit.set_option("prerender_video", self.prerender_switch.get_active())
        settings = {}
        for m in self.monitors:
            s = fit.normalized(self.settings[m["name"]])
            if not fit.is_default(s, (self.src_w, self.src_h), (m["width"], m["height"])):
                settings[m["name"]] = s
        rendering = (wallpaper.is_video(self.path) and bool(fit.get_option("prerender_video", True))
                     and bool(settings))
        self.status.set_text(t("fondo", "renderizando" if rendering else "aplicando"))
        # La paleta sale de lo que se ve en el monitor más ancho.
        box = self.settings[self.primary]["crop"] if detect else None
        folder = self.folder if self.folder_switch.get_active() else None
        threading.Thread(target=self._apply_worker, args=(settings, box, folder), daemon=True).start()

    def _apply_worker(self, settings, box, folder):
        """Todo lo hace la unidad `wallpaper_fit.py apply` (sigue aunque se
        cierre el popup); aquí solo se espera a que termine."""
        if folder:
            replaced = fit.save_folder(folder, settings)
            fit.save(self.path, {})
        else:
            replaced = None
            fit.save(self.path, settings)
        unit = fit.start_apply(self.path, box)
        deadline = time.time() + 3600
        while time.time() < deadline:
            # reload.sh (paleta) hace hyprctl reload: click afuera sintético.
            suppress_close(5)
            if not fit.unit_running(unit):
                break
            time.sleep(0.5)
        GLib.idle_add(self._applied, fit.apply_result(self.path), folder, replaced)

    def _applied(self, message, folder=None, replaced=None):
        """La ventana sigue abierta para seguir ajustando."""
        self.applying = False
        self.apply_spinner.stop()
        self.apply_spinner.hide()
        self.apply_btn.set_sensitive(True)
        text = message or t("fondo", "aplicado")
        if folder and not message:
            text = t("fondo", "aplicado_carpeta", carpeta=os.path.basename(folder), n=replaced)
        self.status.set_text(text)


def main():
    if len(sys.argv) == 1:
        kill_existing(LOCK)
        path = wallpaper.current_path()
    elif len(sys.argv) == 2:
        path = sys.argv[1]
        # Otro archivo desde Thunar con el ajustador abierto: reemplaza al
        # anterior en vez de solo cerrarlo.
        try:
            with open(LOCK) as f:
                os.kill(int(f.read().strip()), signal.SIGTERM)
        except (OSError, ValueError):
            pass
    else:
        path = None
    if not path or not os.path.isfile(path):
        sys.exit("uso: wallpaper_adjust.py [imagen|gif|video]")
    common.set_process_name("ff-wall-adjust")
    kill_group(LOCK)
    with open(LOCK, "w") as f:
        f.write(str(os.getpid()))
    try:
        WallpaperAdjust(path)
        Gtk.main()
    finally:
        try:
            os.remove(LOCK)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    main()
