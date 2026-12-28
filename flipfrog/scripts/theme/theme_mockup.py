#!/usr/bin/env python3
"""Mini escritorio con los colores de un tema, dibujado con cairo (sin
aplicar nada): barra en cápsula con el reloj en degradado, una ventana
inactiva y una activa (borde de Hyprland: myborders→myborders2 a 45°,
inactiva myborderinactive) con texto de terminal, y un popup del panel
con switches y una fila en hover. Lo usa la galería de temas.

El fondo va con la proporción del monitor y el ajuste guardado de
wallpaper_fit (Rellenar con su recorte, Doble capa, Estirar, Centrar),
como se ve de verdad; las medidas de diseño son a DESIGN_H de alto y el
ancho sale de la proporción.

`bar`/`look`: la configuración que quedaría al aplicar el tema (la suya
si trae `/* preset */`, si no la actual; ver theme_preset.dump): barra
en islas o cápsula, barra completa, fondo transparente, ranita, métricas,
reloj extendido/degradado; borde, gaps y opacidad de las ventanas."""

import math

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, Pango, PangoCairo
import cairo

import font_weight

DESIGN_H = 200
_blur_cache = {}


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


def cover_region(crop, ratio, pw, ph):
    """Rectángulo más grande con proporción `ratio` (ancho/alto en px)
    dentro de `crop` (fracciones), centrado en él."""
    x, y, w, h = crop
    if (w * pw) / (h * ph) > ratio:
        nw = h * ph * ratio / pw
        return [x + (w - nw) / 2, y, nw, h]
    nh = w * pw / ratio / ph
    return [x, y + (h - nh) / 2, w, nh]


def _paint_region(cr, pixbuf, region, dx, dy, dw, dh, filt=cairo.FILTER_GOOD):
    x, y, w, h = region
    pw, ph = pixbuf.get_width(), pixbuf.get_height()
    sx, sy = dw / (w * pw), dh / (h * ph)
    cr.save()
    cr.rectangle(dx, dy, dw, dh)
    cr.clip()
    cr.translate(dx - x * pw * sx, dy - y * ph * sy)
    cr.scale(sx, sy)
    Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
    cr.get_source().set_filter(filt)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    cr.paint()
    cr.restore()


def _blur_for(pixbuf, sigma_pct):
    """Desenfoque aproximado de la capa de atrás: más chica la copia, más
    desenfocada al escalarla de vuelta."""
    size = max(6, int(90 / max(0.5, sigma_pct)))
    key = (id(pixbuf), size)
    if key not in _blur_cache:
        if len(_blur_cache) > 24:
            _blur_cache.clear()
        _blur_cache[key] = blurred(pixbuf, size)
    return _blur_cache[key]


def paint_background(cr, pixbuf, w, h, radius, setting=None, mon_w=None):
    """Fondo con el ajuste `setting` (wallpaper_fit normalizado, o None =
    rellenar centrado). mon_w: ancho real del monitor (radio y Centrar)."""
    cr.save()
    rounded(cr, 0, 0, w, h, radius)
    cr.clip()
    gray = 0.0 if pixbuf is not None else 0.12
    cr.set_source_rgb(gray, gray, gray)
    cr.paint()
    if pixbuf is None:
        cr.restore()
        return
    pw, ph = pixbuf.get_width(), pixbuf.get_height()
    s = setting or {"mode": "fill", "crop": [0.0, 0.0, 1.0, 1.0]}
    mode, crop = s["mode"], s["crop"]
    cw_px, ch_px = crop[2] * pw, crop[3] * ph
    mon_k = w / mon_w if mon_w else 1
    if mode == "fill":
        _paint_region(cr, pixbuf, cover_region(crop, w / h, pw, ph), 0, 0, w, h)
    elif mode == "stretch":
        _paint_region(cr, pixbuf, crop, 0, 0, w, h)
    elif mode == "center":
        # pixbuf reducido: el tamaño real de la imagen en el monitor no se
        # conoce aquí; se aproxima a su mitad del ancho del monitor.
        dw = min(w, w * 0.5)
        dh = dw * ch_px / cw_px
        _paint_region(cr, pixbuf, crop, (w - dw) / 2, (h - dh) / 2, dw, dh)
    else:  # blur (Doble capa) / fit
        dim = s.get("dim", 0) / 100
        target = s.get("dim_target", "back")
        dim_back = mode == "blur" and target in ("back", "both")
        dim_front = mode == "blur" and target in ("front", "both")
        if mode == "blur" and s.get("back") == "color":
            c = s.get("color", "#000000").lstrip("#")
            cr.set_source_rgb(*(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)))
            cr.paint()
        elif mode == "blur":
            _paint_region(cr, _blur_for(pixbuf, s.get("blur", 3)), cover_region(crop, w / h, pw, ph),
                          0, 0, w, h, cairo.FILTER_BILINEAR)
        if dim_back and dim:
            cr.set_source_rgba(0, 0, 0, dim)
            cr.paint()
        k = min(w / cw_px, h / ch_px) * s.get("size", 100) / 100
        dw, dh = cw_px * k, ch_px * k
        fx, fy = (w - dw) / 2, (h - dh) / 2
        rr = min(s.get("round", 0) * mon_k, dw / 2, dh / 2)
        if s.get("shadow"):
            alpha = s["shadow"] / 100 * 0.9
            off = 0.012 * h
            for i in range(6, 0, -1):  # sombra suave aproximada
                grow = i * 0.006 * h
                rounded(cr, fx - grow, fy + off - grow, dw + 2 * grow, dh + 2 * grow, rr + grow)
                cr.set_source_rgba(0, 0, 0, alpha / 8)
                cr.fill()
        cr.save()
        rounded(cr, fx, fy, dw, dh, rr)
        cr.clip()
        _paint_region(cr, pixbuf, crop, fx, fy, dw, dh)
        if dim_front and dim:
            cr.set_source_rgba(0, 0, 0, dim)
            cr.paint()
        cr.restore()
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
    def __init__(self, cr, family, weight):
        self.cr = cr
        self.weight = weight
        self.layout = PangoCairo.create_layout(cr)
        self.family = family or "Sans"

    def size(self, text, px, bold=False):
        desc = Pango.FontDescription.from_string(self.family)
        desc.set_absolute_size(px * Pango.SCALE)
        desc.set_weight(Pango.Weight(
            font_weight.shifted(font_weight.BOLD, self.weight) if bold else self.weight))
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


def _window(cr, x, y, w, h, radius, colors, active, bw=2, opacity=1.0):
    """Ventana de Hyprland: cuerpo `mybackground` × opacidad de ventanas
    (Personalización) y borde de `bw` px como anillo (par-impar)."""
    inner_r = max(0, radius - bw)
    rounded(cr, x + bw, y + bw, w - 2 * bw, h - 2 * bw, inner_r)
    cr.set_source_rgba(*_rgba(colors, "mybackground", opacity))
    cr.fill()
    if bw <= 0:
        return
    cr.save()
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    rounded(cr, x, y, w, h, radius)
    rounded(cr, x + bw, y + bw, w - 2 * bw, h - 2 * bw, inner_r)
    if active:
        grad = cairo.LinearGradient(x, y + h, x + w, y)  # 45°
        grad.add_color_stop_rgba(0, *_rgba(colors, "myborders"))
        grad.add_color_stop_rgba(1, *_rgba(colors, "myborders2"))
        cr.set_source(grad)
    else:
        cr.set_source_rgba(*_rgba(colors, "myborderinactive"))
    cr.fill()
    cr.restore()


def _frog(cr, x, cy, size, color):
    """Ranita mínima (cara con dos ojos), como la de la barra."""
    r = size / 2
    cr.set_source_rgba(*color)
    cr.arc(x + r, cy + r * 0.15, r * 0.85, 0, 2 * math.pi)
    cr.fill()
    for dx in (-0.45, 0.45):
        cr.arc(x + r + dx * r, cy - r * 0.45, r * 0.38, 0, 2 * math.pi)
        cr.fill()
    cr.set_source_rgba(0, 0, 0, 0.55)
    for dx in (-0.45, 0.45):
        cr.arc(x + r + dx * r, cy - r * 0.45, r * 0.16, 0, 2 * math.pi)
        cr.fill()


def _draw_bar(cr, text, W, colors, bar, r, frost):
    """Barra como bar.py: islas (píldoras sueltas, reloj al centro) o
    cápsula (todo en una píldora al centro); "Barra completa" = tira a lo
    ancho pegada arriba con las píldoras sin fondo; "Fondo transparente" =
    sin fondo (tira o píldoras). Devuelve la y donde termina."""
    fg = _rgb(colors, "myforeground")
    accent = _rgb(colors, "myforegroundhover")
    accent2 = _rgb(colors, "myforegroundhover2")
    islas = bar.get("layout", "islas") != "capsula"
    full = bool(bar.get("full_width"))
    transparent = bool(bar.get("transparent"))
    pill_h = 16 if full else (19 if islas else 18)
    top = 0 if full else 4
    mid = top + pill_h / 2
    pill_bg = not transparent and not full

    if full:
        if not transparent:
            frost(0, 0, W, pill_h)
            cr.rectangle(0, 0, W, pill_h)
            cr.set_source_rgba(*_rgba(colors, "mybackground"))
            cr.fill()

    def pill(x, w):
        if pill_bg:
            frost(x, top, w, pill_h)
            rounded(cr, x, top, w, pill_h, r)
            cr.set_source_rgba(*_rgba(colors, "mybackground"))
            cr.fill()

    px = 8.5
    clock = "Lun 30 de nov 2:44 PM" if bar.get("clock_extended", True) else "2:44 PM"
    cw, _ch = text.size(clock, px, bold=True)
    if bar.get("clock_gradient", True):
        def clock_src(cx):
            grad = cairo.LinearGradient(cx, 0, cx + cw, 0)
            grad.add_color_stop_rgba(0, *accent)
            grad.add_color_stop_rgba(1, *accent2)
            return grad
    else:
        def clock_src(_cx):
            return accent
    ws = "123"
    ws_w = sum(text.size(n, px, bold=True)[0] for n in ws) + 7 * (len(ws) - 1)
    show_ws = bar.get("workspaces") or bar.get("ws_icons")

    def draw_ws(x):
        if bar.get("workspaces"):
            for i, n in enumerate(ws):
                x += text.draw(n, x, 0, px, accent if i == 1 else _rgb(colors, "myforeground", 0.6),
                               bold=True, vcenter=mid) + 7
        else:  # solo íconos de ventanas: puntos
            for i in range(3):
                cr.arc(x + 4 + i * 11, mid, 3.2, 0, 2 * math.pi)
                cr.set_source_rgba(*(accent if i == 0 else _rgb(colors, "myforeground", 0.6)))
                cr.fill()

    def power(cx):
        cr.new_path()
        cr.arc(cx, mid, 3.4, -math.pi * 0.35, math.pi * 1.35)
        cr.set_source_rgba(*fg)
        cr.set_line_width(1.2)
        cr.stroke()
        cr.move_to(cx, mid - 4.4)
        cr.line_to(cx, mid - 0.8)
        cr.stroke()

    sysmon = "12% 41°"
    if islas:
        x = 10
        if bar.get("frog", True):
            pill(x, 22)
            _frog(cr, x + 5, mid, 12, accent)
            x += 26
        if show_ws:
            w = (ws_w if bar.get("workspaces") else 30) + 16
            pill(x, w)
            draw_ws(x + 8)
            x += w + 4
        if bar.get("sysmon"):
            w = text.size(sysmon, 7.5)[0] + 14
            pill(x, w)
            text.draw(sysmon, x + 7, 0, 7.5, _rgb(colors, "myforeground", 0.8), vcenter=mid)
        cx = (W - cw) / 2
        pill(cx - 9, cw + 18)
        text.draw(clock, cx, 0, px, clock_src(cx), bold=True, vcenter=mid)
        pill(W - 32, 22)
        power(W - 21)
    else:
        parts = (22 if bar.get("frog", True) else 0) + ((ws_w if bar.get("workspaces") else 30) + 12 if show_ws else 0)
        total = parts + cw + 12 + 20 + 16
        x = (W - total) / 2
        pill(x, total)
        x += 8
        if bar.get("frog", True):
            _frog(cr, x, mid, 12, accent)
            x += 22
        if show_ws:
            draw_ws(x)
            x += (ws_w if bar.get("workspaces") else 30) + 12
        text.draw(clock, x, 0, px, clock_src(x), bold=True, vcenter=mid)
        power(x + cw + 16)
    return top + pill_h


def draw(cr, w, h, colors, pixbuf, radius=6, family=None, wallpaper_only=False, blur=None,
         fit=None, mon_w=None, bar=None, look=None):
    """Todo en coordenadas de un área de w×h. `blur`: de blurred(pixbuf);
    `fit`: ajuste del fondo para este monitor (ver paint_background)."""
    paint_background(cr, pixbuf, w, h, radius, fit, mon_w)
    if wallpaper_only:
        return
    k = h / DESIGN_H
    cr.save()
    rounded(cr, 0, 0, w, h, radius)
    cr.clip()
    cr.scale(k, k)
    W, H = w / k, DESIGN_H
    r = min(radius, 10)

    def frost(x, y, rw, rh):
        cr.save()
        cr.scale(1 / k, 1 / k)
        _frost(cr, blur, w, h, x * k, y * k, rw * k, rh * k, r * k)
        cr.restore()

    text = _Text(cr, family, font_weight.snap((look or {}).get("font_weight", font_weight.NORMAL)))
    fg = _rgb(colors, "myforeground")
    accent = _rgb(colors, "myforegroundhover")
    accent2 = _rgb(colors, "myforegroundhover2")

    bar_bottom = _draw_bar(cr, text, W, colors, bar or {}, r, frost)

    # --- ventana inactiva (detrás) y activa
    look = look or {}
    gap = min(16, max(4, look.get("gaps_out", 10) * 0.6))
    bw = min(4, look.get("border_size", 2))
    opacity = look.get("opacity", 1.0)
    top = bar_bottom + gap
    frost(12, top, 170, H - top - 50)
    _window(cr, 12, top, 170, H - top - 50, r, colors, active=False, bw=bw, opacity=opacity)
    text.draw("notas.txt", 22, top + 8, 8, _rgb(colors, "myforeground", 0.55))
    ax, ay, aw, ah = 34, top + 34, max(150, min(200, W - 148 - 34 - 12)), H - top - 44
    frost(ax, ay, aw, ah)
    _window(cr, ax, ay, aw, ah, r, colors, active=True, bw=bw, opacity=opacity)
    lx, ly = ax + 10, ay + 9
    pw = text.draw("~ ❯ ", lx, ly, 8.5, accent2, bold=True)
    text.draw("fastfetch", lx + pw, ly, 8.5, fg)
    for i, (key, val) in enumerate((("OS", "CachyOS"), ("WM", "Hyprland"), ("Tema", "flipfrog"))):
        y = ly + 16 + i * 13
        kw = text.draw(key, lx, y, 8.5, accent2, bold=True)
        text.draw(val, lx + 34, y, 8.5, fg)
    text.draw("texto resaltado", lx, ly + 16 + 3 * 13 + 4, 8.5, accent, bold=True)

    # --- popup del panel: fila normal, fila en hover, botón
    px, py, pw_, ph = W - 148, top, 136, 132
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
