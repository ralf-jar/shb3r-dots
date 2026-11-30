#!/usr/bin/env python3
"""Mini escritorio con los colores de un tema, dibujado con cairo (sin
aplicar nada): barra en cápsula con el reloj en degradado, una ventana
inactiva y una activa (borde de Hyprland: myborders→myborders2 a 45°,
inactiva myborderinactive) con texto de terminal, y un popup del panel
con switches y una fila en hover. Lo usa la galería de temas."""

import math

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, Pango, PangoCairo
import cairo


def _rgba(colors, name, alpha=1.0):
    c = colors.get(name) or {"r": 128, "g": 128, "b": 128, "a": 1.0}
    return c["r"] / 255, c["g"] / 255, c["b"] / 255, c["a"] * alpha


def _rgb(colors, name, alpha=1.0):
    """Sin el alpha del tema (textos y acentos: en GTK casi siempre opacos)."""
    r, g, b, _a = _rgba(colors, name)
    return r, g, b, alpha


def rounded(cr, x, y, w, h, r):
    r = max(0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def cover_rect(pw, ph, w, h):
    """(escala, dx, dy) para cubrir w×h con una imagen pw×ph, centrada."""
    k = max(w / pw, h / ph)
    return k, (w - pw * k) / 2, (h - ph * k) / 2


def paint_wallpaper(cr, pixbuf, w, h, radius):
    cr.save()
    rounded(cr, 0, 0, w, h, radius)
    cr.clip()
    if pixbuf is None:
        cr.set_source_rgb(0.12, 0.12, 0.12)
        cr.paint()
    else:
        k, dx, dy = cover_rect(pixbuf.get_width(), pixbuf.get_height(), w, h)
        cr.translate(dx, dy)
        cr.scale(k, k)
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint()
    cr.restore()


def blurred(pixbuf, size=24):
    """Copia diminuta del fondo: escalada de vuelta con filtro bilineal se
    ve desenfocada, como el blur de Hyprland detrás de ventanas y popups."""
    if pixbuf is None:
        return None
    k = size / max(pixbuf.get_width(), pixbuf.get_height())
    return pixbuf.scale_simple(max(2, round(pixbuf.get_width() * k)),
                               max(2, round(pixbuf.get_height() * k)), GdkPixbuf.InterpType.BILINEAR)


def _frost(cr, blur, w, h, x, y, rw, rh, r):
    """Fondo desenfocado recortado a un rectángulo (coordenadas sin escalar)."""
    if blur is None:
        return
    cr.save()
    rounded(cr, x, y, rw, rh, r)
    cr.clip()
    k, dx, dy = cover_rect(blur.get_width(), blur.get_height(), w, h)
    cr.translate(dx, dy)
    cr.scale(k, k)
    Gdk.cairo_set_source_pixbuf(cr, blur, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    cr.paint()
    cr.restore()


class _Text:
    def __init__(self, cr, family):
        self.cr = cr
        self.layout = PangoCairo.create_layout(cr)
        self.family = family or "Sans"

    def size(self, text, px, bold=False):
        desc = Pango.FontDescription.from_string(self.family)
        desc.set_absolute_size(px * Pango.SCALE)
        desc.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
        self.layout.set_font_description(desc)
        self.layout.set_text(text, -1)
        _ink, logical = self.layout.get_pixel_extents()
        return logical.width, logical.height

    def draw(self, text, x, y, px, source, bold=False, vcenter=None):
        """`source`: (r,g,b,a) o un patrón de cairo. vcenter: centra en
        vertical alrededor de esa y."""
        w, h = self.size(text, px, bold)
        if vcenter is not None:
            y = vcenter - h / 2
        cr = self.cr
        cr.save()
        if isinstance(source, cairo.Pattern):
            cr.set_source(source)
        else:
            cr.set_source_rgba(*source)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, self.layout)
        cr.restore()
        return w


def _switch(cr, x, y, on, colors):
    w, h = 22, 12
    rounded(cr, x, y, w, h, h / 2)
    if on:
        cr.set_source_rgba(*_rgb(colors, "myforegroundhover"))
        cr.fill()
    else:
        cr.set_source_rgba(*_rgba(colors, "mybackground"))
        cr.fill_preserve()
        cr.set_source_rgba(*_rgba(colors, "myborderinactive"))
        cr.set_line_width(1)
        cr.stroke()
    cr.arc(x + (w - h / 2) if on else x + h / 2, y + h / 2, h / 2 - 2, 0, 2 * math.pi)
    cr.set_source_rgba(*_rgb(colors, "myforeground"))
    cr.fill()


def _window(cr, x, y, w, h, radius, colors, active):
    bw = 2
    rounded(cr, x, y, w, h, radius)
    if active:
        grad = cairo.LinearGradient(x, y + h, x + w, y)  # 45°
        grad.add_color_stop_rgba(0, *_rgba(colors, "myborders"))
        grad.add_color_stop_rgba(1, *_rgba(colors, "myborders2"))
        cr.set_source(grad)
    else:
        cr.set_source_rgba(*_rgba(colors, "myborderinactive"))
    cr.fill()
    rounded(cr, x + bw, y + bw, w - 2 * bw, h - 2 * bw, max(0, radius - bw))
    cr.set_source_rgba(*_rgba(colors, "mybackground"))
    cr.fill()


def draw(cr, w, h, colors, pixbuf, radius=6, family=None, wallpaper_only=False, blur=None):
    """Todo en coordenadas de un área de w×h. `blur`: de blurred(pixbuf)."""
    paint_wallpaper(cr, pixbuf, w, h, radius)
    if wallpaper_only:
        return
    k = w / 400  # medidas de diseño a 400 px de ancho
    cr.save()
    rounded(cr, 0, 0, w, h, radius)
    cr.clip()
    cr.scale(k, k)
    W, H = 400, h / k
    r = min(radius, 10)

    def frost(x, y, rw, rh):
        cr.save()
        cr.scale(1 / k, 1 / k)
        _frost(cr, blur, w, h, x * k, y * k, rw * k, rh * k, r * k)
        cr.restore()

    text = _Text(cr, family)
    fg = _rgb(colors, "myforeground")
    accent = _rgb(colors, "myforegroundhover")
    accent2 = _rgb(colors, "myforegroundhover2")

    # --- barra (cápsula): workspaces, reloj en degradado, power
    bar_w, bar_h, bar_y = 200, 20, 8
    bx = (W - bar_w) / 2
    frost(bx, bar_y, bar_w, bar_h)
    rounded(cr, bx, bar_y, bar_w, bar_h, r)
    cr.set_source_rgba(*_rgba(colors, "mybackground"))
    cr.fill()
    mid = bar_y + bar_h / 2
    x = bx + 12
    for i, n in enumerate("123"):
        x += text.draw(n, x, 0, 9, accent if i == 1 else _rgb(colors, "myforeground", 0.6),
                       bold=True, vcenter=mid) + 8
    clock = "Lun 30 2:44 PM"
    cw, _ch = text.size(clock, 9, bold=True)
    cx = (W - cw) / 2
    grad = cairo.LinearGradient(cx, 0, cx + cw, 0)
    grad.add_color_stop_rgba(0, *accent)
    grad.add_color_stop_rgba(1, *accent2)
    text.draw(clock, cx, 0, 9, grad, bold=True, vcenter=mid)
    cr.new_path()
    cr.arc(bx + bar_w - 14, mid, 3.5, -math.pi * 0.35, math.pi * 1.35)
    cr.set_source_rgba(*fg)
    cr.set_line_width(1.3)
    cr.stroke()

    # --- ventana inactiva (detrás) y activa
    top = bar_y + bar_h + 10
    frost(12, top, 170, H - top - 50)
    _window(cr, 12, top, 170, H - top - 50, r, colors, active=False)
    text.draw("notas.txt", 22, top + 8, 8, _rgb(colors, "myforeground", 0.55))
    ax, ay, aw, ah = 34, top + 34, 200, H - top - 44
    frost(ax, ay, aw, ah)
    _window(cr, ax, ay, aw, ah, r, colors, active=True)
    lx, ly = ax + 10, ay + 9
    pw = text.draw("~ ❯ ", lx, ly, 8.5, accent2, bold=True)
    text.draw("fastfetch", lx + pw, ly, 8.5, fg)
    for i, (key, val) in enumerate((("OS", "CachyOS"), ("WM", "Hyprland"), ("Tema", "flipfrog"))):
        y = ly + 16 + i * 13
        kw = text.draw(key, lx, y, 8.5, accent2, bold=True)
        text.draw(val, lx + 34, y, 8.5, fg)
    text.draw("texto resaltado", lx, ly + 16 + 3 * 13 + 4, 8.5, accent, bold=True)

    # --- popup del panel: fila normal, fila en hover, botón
    px, py, pw_, ph = 252, top, 136, 132
    frost(px, py, pw_, ph)
    rounded(cr, px, py, pw_, ph, r)
    cr.set_source_rgba(*_rgba(colors, "mybackground"))
    cr.fill()
    text.draw("Panel", px + 12, py + 9, 9.5, accent, bold=True)
    rows = (("Wifi", True, False), ("Bluetooth", True, True), ("No molestar", False, False))
    for i, (label, on, hover) in enumerate(rows):
        ry = py + 30 + i * 24
        if hover:
            rounded(cr, px + 6, ry - 3, pw_ - 12, 22, r)
            cr.set_source_rgba(*_rgba(colors, "mybackgroundhover"))
            cr.fill()
        text.draw(label, px + 12, 0, 8.5, accent if on else fg, vcenter=ry + 8)
        _switch(cr, px + pw_ - 34, ry + 2, on, colors)
    btn_y = py + ph - 26
    rounded(cr, px + 12, btn_y, pw_ - 24, 18, r)
    cr.set_source_rgba(*_rgba(colors, "mybackgroundhover"))
    cr.fill()
    bw_, _bh = text.size("Aplicar", 8.5, bold=True)
    text.draw("Aplicar", px + (pw_ - bw_) / 2, 0, 8.5, accent, bold=True, vcenter=btn_y + 9)
    cr.restore()
