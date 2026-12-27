#!/usr/bin/env python3
"""Popup "Tiempo de juego": últimos 7 días, cuánto estuvo abierto cada
juego y cuánto se jugó de verdad. Clic en un día (o ←/→) lo filtra; "7
días" suma todos. Solo lee lo que registra playtime_tracker.py; el
switch prende o apaga el registro."""

import datetime
import math
import os
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Gdk, GLib, Pango, PangoCairo

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
SCRIPTS_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPTS_DIR)
import common
import playtime_store
from i18n import t
from waybar_lib import (kill_group, kill_existing, build_layer_window, load_module_css,
                        position_fixed_top)

CSS_FILE = os.path.join(SCRIPT_DIR, "playtime_popup.css")
TOGGLE_CSS = os.path.join(SCRIPTS_DIR, "toggles", "toggle_common.css")
LOCK = "/tmp/playtime-popup.pid"
REFRESH_MS = 10000

DAYS = 7
WIDTH = 560
CHART_HEIGHT = 190
LIST_HEIGHT = 200
AXIS_WIDTH = 44
LABEL_HEIGHT = 26
TOP_PAD = 8
BAR_WIDTH = 24
BAR_RADIUS = 4
OPEN_ALPHA = 0.22
TIME_CHARS = 11
# Separación de la cuadrícula: la primera que deje 4 líneas o menos.
GRID_STEPS = [m * 60 for m in (5, 15, 30, 60, 120, 180, 240, 360)]
WEEKDAYS = [t("juego", f"dia_{i}") for i in range(7)]


def format_time(seconds):
    minutes = int(seconds // 60)
    if minutes < 1:
        return t("juego", "menos_de_un_minuto") if seconds >= 1 else "0 min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def format_axis(seconds):
    return f"{seconds // 60} min" if seconds < 3600 else f"{seconds / 3600:g} h"


def merge(entries):
    total = {"open": 0, "played": 0, "games": {}}
    for entry in entries:
        total["open"] += entry["open"]
        total["played"] += entry["played"]
        for key, game in entry["games"].items():
            acc = total["games"].setdefault(key, {"name": game["name"], "open": 0, "played": 0})
            acc["name"] = game["name"]
            acc["open"] += game["open"]
            acc["played"] += game["played"]
    return total


class WeekChart(Gtk.DrawingArea):
    """Una columna por día: lo abierto en tono tenue y, desde la misma
    base, lo jugado en color de acento."""

    def __init__(self, on_select):
        super().__init__()
        self.set_size_request(WIDTH, CHART_HEIGHT)
        self.set_has_tooltip(True)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK
                        | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.week = []
        self.selected = None
        self.hover = None
        self._on_select = on_select
        self.connect("draw", self._on_draw)
        self.connect("button-press-event", self._on_click)
        self.connect("motion-notify-event", lambda _w, e: self._set_hover(self._index_at(e.x)))
        self.connect("leave-notify-event", lambda *_: self._set_hover(None))
        self.connect("query-tooltip", self._on_tooltip)

    def _slot(self):
        return (self.get_allocated_width() - AXIS_WIDTH) / DAYS

    def _index_at(self, x):
        index = int((x - AXIS_WIDTH) // self._slot())
        return index if 0 <= index < len(self.week) else None

    def _set_hover(self, index):
        if index != self.hover:
            self.hover = index
            self.queue_draw()

    def _on_click(self, _widget, event):
        index = self._index_at(event.x)
        if event.button == 1 and index is not None:
            self._on_select(index)
        return True

    def _on_tooltip(self, _widget, x, _y, _keyboard, tooltip):
        index = self._index_at(x)
        if index is None:
            return False
        _day, entry = self.week[index]
        tooltip.set_text(t("juego", "tooltip_dia", jugado=format_time(entry["played"]),
                           abierto=format_time(entry["open"])))
        return True

    def _text(self, cr, text, x, y, alpha, align=0.0, bold=False):
        layout = self.create_pango_layout(text)
        font = self.get_style_context().get_font(Gtk.StateFlags.NORMAL).copy()
        font.set_absolute_size(12 * Pango.SCALE)
        font.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
        layout.set_font_description(font)
        width, height = layout.get_pixel_size()
        r, g, b, _a = self._ink
        cr.set_source_rgba(r, g, b, alpha)
        cr.move_to(x - width * align, y - height / 2)
        PangoCairo.show_layout(cr, layout)

    @staticmethod
    def _bar(cr, x, base, height):
        """Redondeada arriba, recta en la base."""
        radius = min(BAR_RADIUS, height)
        cr.new_path()
        cr.move_to(x, base)
        cr.arc(x + radius, base - height + radius, radius, math.pi, 1.5 * math.pi)
        cr.arc(x + BAR_WIDTH - radius, base - height + radius, radius, 1.5 * math.pi, 2 * math.pi)
        cr.line_to(x + BAR_WIDTH, base)
        cr.close_path()
        cr.fill()

    def _on_draw(self, _widget, cr):
        ctx = self.get_style_context()
        ink, accent = (ctx.lookup_color(name)[1] for name in ("myforeground", "myforegroundhover"))
        self._ink = tuple(ink)
        base = self.get_allocated_height() - LABEL_HEIGHT
        slot = self._slot()

        peak = max([entry["open"] for _day, entry in self.week] + [GRID_STEPS[0]])
        step = next((s for s in GRID_STEPS if peak <= s * 4), GRID_STEPS[-1])
        top = max(1, math.ceil(peak / step)) * step
        scale = (base - TOP_PAD) / top

        for value in range(0, top + 1, step):
            y = round(base - value * scale) + 0.5
            cr.set_source_rgba(*self._ink[:3], 0.12)
            cr.set_line_width(1)
            cr.move_to(AXIS_WIDTH, y)
            cr.line_to(self.get_allocated_width(), y)
            cr.stroke()
            self._text(cr, format_axis(value) if value else "0", AXIS_WIDTH - 8, y, 0.6, align=1.0)

        for i, (day, entry) in enumerate(self.week):
            center = AXIS_WIDTH + slot * (i + 0.5)
            picked = i == self.selected
            if picked or i == self.hover:
                cr.set_source_rgba(*self._ink[:3], 0.08 if picked else 0.04)
                cr.rectangle(center - slot / 2 + 3, 0, slot - 6, base + LABEL_HEIGHT)
                cr.fill()
            x = round(center - BAR_WIDTH / 2)
            if entry["open"]:
                cr.set_source_rgba(*self._ink[:3], OPEN_ALPHA)
                self._bar(cr, x, base, max(2, entry["open"] * scale))
            if entry["played"]:
                cr.set_source_rgba(accent.red, accent.green, accent.blue, 1)
                self._bar(cr, x, base, max(2, entry["played"] * scale))
            self._text(cr, f"{WEEKDAYS[day.weekday()]} {day.day}", center, base + LABEL_HEIGHT / 2,
                       1 if picked else 0.7, align=0.5, bold=picked)


class PlaytimePopup:
    def __init__(self):
        # Antes que el CSS propio: a igual prioridad gana el último cargado.
        load_module_css(TOGGLE_CSS)
        self.window, container = build_layer_window("playtime", CSS_FILE)
        container.set_name("pt-container")
        position_fixed_top(container)

        container.pack_start(self._build_header(), False, False, 0)
        container.pack_start(self._build_summary(), False, False, 0)
        self.chart = WeekChart(self.select)
        container.pack_start(self.chart, False, False, 0)
        container.pack_start(self._build_list(), False, False, 0)

        self.window.connect("key-press-event", self._on_key)
        self.window.connect("destroy", self._on_destroy)
        self.reload()
        self.select(DAYS - 1)
        self.window.show_all()
        GLib.timeout_add(REFRESH_MS, self._on_timer)

    # ---- armado ---------------------------------------------------------------

    def _build_header(self):
        header = Gtk.Box(spacing=10)
        title = Gtk.Label(label=t("juego", "titulo"), xalign=0)
        title.set_name("pt-title")
        header.pack_start(title, True, True, 0)

        self.week_btn = Gtk.Button(label=t("juego", "siete_dias"))
        self.week_btn.get_style_context().add_class("pt-btn")
        self.week_btn.connect("clicked", lambda _b: self.select(None))
        header.pack_start(self.week_btn, False, False, 0)

        switch = Gtk.Switch(active=playtime_store.enabled(), valign=Gtk.Align.CENTER)
        switch.get_style_context().add_class("toggle-row-switch")
        switch.set_tooltip_text(t("juego", "switch_tooltip"))
        switch.connect("notify::active", self._on_switch)
        header.pack_start(switch, False, False, 0)
        return header

    def _build_summary(self):
        row = Gtk.Box(spacing=28)
        row.set_name("pt-summary")
        self.period = Gtk.Label(xalign=0, valign=Gtk.Align.END)
        self.period.get_style_context().add_class("pt-caption")
        self.values = {}
        for key, css in (("jugado", "pt-played"), ("abierto", "pt-open")):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            box.set_tooltip_text(t("juego", f"{key}_tooltip"))
            legend = Gtk.Box(spacing=6)
            swatch = Gtk.Box(valign=Gtk.Align.CENTER)
            swatch.get_style_context().add_class("pt-swatch")
            swatch.get_style_context().add_class(css)
            legend.pack_start(swatch, False, False, 0)
            caption = Gtk.Label(label=t("juego", key))
            caption.get_style_context().add_class("pt-caption")
            legend.pack_start(caption, False, False, 0)
            value = Gtk.Label(xalign=0)
            value.get_style_context().add_class("pt-value")
            self.values[key] = value
            box.pack_start(legend, False, False, 0)
            box.pack_start(value, False, False, 0)
            row.pack_start(box, False, False, 0)
        row.pack_end(self.period, False, False, 0)
        return row

    def _build_list(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_name("pt-games")
        # El encabezado usa letra más chica: sin esto sus columnas miden menos.
        self.columns = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in range(2)]
        head = self._game_row(t("juego", "juego"), t("juego", "jugado"), t("juego", "abierto"))
        head.get_style_context().add_class("pt-head")
        box.pack_start(head, False, False, 0)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_size_request(-1, LIST_HEIGHT)
        scroller.add(self.rows)
        box.pack_start(scroller, True, True, 0)
        return box

    def _game_row(self, name, played, opened):
        row = Gtk.Box(spacing=12)
        row.get_style_context().add_class("pt-row")
        label = Gtk.Label(label=name, xalign=0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(1)
        row.pack_start(label, True, True, 0)
        for text, column in zip((played, opened), self.columns):
            value = Gtk.Label(label=text, xalign=1.0)
            value.set_width_chars(TIME_CHARS)
            column.add_widget(value)
            row.pack_start(value, False, False, 0)
        return row

    # ---- datos ----------------------------------------------------------------

    def reload(self):
        days = playtime_store.load_days()
        today = datetime.date.today()
        self.chart.week = [(day, days.get(day.isoformat()) or merge([]))
                           for day in (today - datetime.timedelta(days=n) for n in reversed(range(DAYS)))]

    def select(self, index):
        """Un día por su posición en la gráfica, o None = los 7 días."""
        self.chart.selected = index
        self.chart.queue_draw()
        ctx = self.week_btn.get_style_context()
        (ctx.add_class if index is None else ctx.remove_class)("active")
        if index is None:
            entry = merge(e for _day, e in self.chart.week)
            period = t("juego", "ultimos_siete_dias")
        else:
            day, entry = self.chart.week[index]
            period = t("juego", "hoy") if index == DAYS - 1 else f"{WEEKDAYS[day.weekday()]} {day.day}"
        self.period.set_text(period)
        self.values["jugado"].set_text(format_time(entry["played"]))
        self.values["abierto"].set_text(format_time(entry["open"]))
        self._fill_games(entry["games"].values())

    def _fill_games(self, games):
        for child in self.rows.get_children():
            child.destroy()
        for game in sorted(games, key=lambda g: (-g["played"], -g["open"])):
            row = self._game_row(game["name"], format_time(game["played"]), format_time(game["open"]))
            row.set_tooltip_text(game["name"])
            self.rows.pack_start(row, False, False, 0)
        if not self.rows.get_children():
            code = "sin_juegos" if playtime_store.enabled() else "apagado"
            empty = Gtk.Label(label=t("juego", code), xalign=0)
            empty.get_style_context().add_class("pt-empty")
            self.rows.pack_start(empty, False, False, 0)
        self.rows.show_all()

    # ---- eventos --------------------------------------------------------------

    def _on_switch(self, switch, _param):
        playtime_store.set_enabled(switch.get_active())
        self.select(self.chart.selected)

    def _on_timer(self):
        self.reload()
        self.select(self.chart.selected)
        return True

    def _on_key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.window.destroy()
        elif event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            step = -1 if event.keyval == Gdk.KEY_Left else 1
            current = self.chart.selected
            self.select(DAYS - 1 if current is None else min(DAYS - 1, max(0, current + step)))
        else:
            return False
        return True

    def _on_destroy(self, *_args):
        if os.path.exists(LOCK):
            os.remove(LOCK)
        Gtk.main_quit()


def main():
    common.set_process_name("ff-playtime")
    kill_existing(LOCK)
    kill_group(LOCK)
    with open(LOCK, "w") as f:
        f.write(str(os.getpid()))
    PlaytimePopup()
    Gtk.main()


if __name__ == "__main__":
    main()
