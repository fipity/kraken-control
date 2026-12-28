"""Custom-drawn widgets: curve editor, history graph, round LCD preview."""
import math
from collections import deque

import cairo
from gi.repository import Gdk, GLib, Graphene, Gtk
from PIL import Image

from .curves import interpolate
from .lcd_render import SIZE, render

PURPLE, PINK, GREY, TEXT = (0.55, 0.27, 1.0), (0.83, 0.0, 0.72), (0.55, 0.55, 0.6), (0.9, 0.9, 0.93)


class Canvas(Gtk.DrawingArea):
    """Draws with plain pycairo into a texture, so python3-gi-cairo is not needed."""

    def do_snapshot(self, snapshot):
        w, h, k = self.get_width(), self.get_height(), self.get_scale_factor()
        if w < 1 or h < 1:
            return
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w * k, h * k)
        surface.set_device_scale(k, k)
        self._draw(cairo.Context(surface), w, h)
        surface.flush()
        texture = Gdk.MemoryTexture.new(w * k, h * k, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                        GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())
        snapshot.append_texture(texture, Graphene.Rect().init(0, 0, w, h))


class CurveEditor(Canvas):
    """Drag points; double-click adds one; right-click or Delete removes one."""
    L, R, T, B = 44, 16, 14, 30

    def __init__(self, on_change):
        super().__init__(hexpand=True, vexpand=True, focusable=True)
        self.set_content_height(250)
        self.set_size_request(420, 230)
        self.on_change = on_change
        self.points, self.floor, self.temp, self.range = [[30, 30], [70, 100]], 0, None, (20, 100)
        self.selected, self.dragging = 0, False
        self.update_property([Gtk.AccessibleProperty.LABEL], [
            "Fan curve. Page Up and Page Down choose a point, arrow keys move it, "
            "Insert adds a point, Delete removes it."])
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._pressed)
        self.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        self.connect("notify::has-focus", lambda *_: self.queue_draw())

    def show(self, points, floor, coolant):
        self.points = [list(p) for p in points]
        self.floor, self.range = floor, (20, 60) if coolant else (20, 100)
        self.selected = min(self.selected, len(points) - 1)
        self.queue_draw()

    def set_temp(self, temp):
        if temp != self.temp:
            self.temp = temp
            self.queue_draw()

    def _xy(self, t, d):
        lo, hi = self.range
        w, h = self.get_width() - self.L - self.R, self.get_height() - self.T - self.B
        return self.L + (t - lo) / (hi - lo) * w, self.T + (1 - d / 100) * h

    def _td(self, x, y):
        lo, hi = self.range
        w, h = self.get_width() - self.L - self.R, self.get_height() - self.T - self.B
        return lo + (x - self.L) / max(1, w) * (hi - lo), 100 * (1 - (y - self.T) / max(1, h))

    def _hit(self, x, y):
        best = min(range(len(self.points)),
                   key=lambda i: math.dist((x, y), self._xy(*self.points[i])))
        return best if math.dist((x, y), self._xy(*self.points[best])) < 20 else None

    def _move(self, i, t, d):
        lo, hi = self.range
        p = self.points
        t_min = p[i - 1][0] + 1 if i else lo
        t_max = p[i + 1][0] - 1 if i + 1 < len(p) else hi
        d_min = p[i - 1][1] if i else 0
        d_max = p[i + 1][1] if i + 1 < len(p) else 100
        new = [round(max(t_min, min(t_max, t))), round(max(d_min, min(d_max, d)))]
        if t_min <= t_max and new != p[i]:
            p[i] = new
            self.queue_draw()
            return True
        return False

    def _add(self, t):
        t = round(max(self.range[0], min(self.range[1], t)))
        if len(self.points) < 12 and all(p[0] != t for p in self.points):
            self.points.append([t, round(interpolate(self.points, t))])
            self.points.sort()
            self.selected = [p[0] for p in self.points].index(t)
            self._changed()

    def _remove(self, i):
        if len(self.points) > 2:
            del self.points[i]
            self.selected = min(i, len(self.points) - 1)
            self._changed()

    def _changed(self):
        self.queue_draw()
        self.on_change([list(p) for p in self.points])

    def _pressed(self, g, n, x, y):
        self.grab_focus()
        i = self._hit(x, y)
        if g.get_current_button() == Gdk.BUTTON_SECONDARY and i is not None:
            self._remove(i)
        elif g.get_current_button() == Gdk.BUTTON_PRIMARY and n == 2 and i is None:
            self._add(self._td(x, y)[0])

    def _drag_begin(self, g, x, y):
        i = self._hit(x, y)
        if i is None:
            g.set_state(Gtk.EventSequenceState.DENIED)
            return
        self.selected, self.dragging, self.moved = i, True, False
        self.queue_draw()

    def _drag_update(self, g, dx, dy):
        if self.dragging:
            _, x, y = g.get_start_point()
            self.moved |= self._move(self.selected, *self._td(x + dx, y + dy))

    def _drag_end(self, *_):
        if self.dragging:
            self.dragging = False
            self.queue_draw()
            if self.moved:
                self._changed()

    def _key(self, _c, key, _code, _mods):
        t, d = self.points[self.selected]
        step = {Gdk.KEY_Left: (-1, 0), Gdk.KEY_Right: (1, 0),
                Gdk.KEY_Up: (0, 1), Gdk.KEY_Down: (0, -1)}.get(key)
        if step:
            if self._move(self.selected, t + step[0], d + step[1]):
                self._changed()
        elif key in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down):
            self.selected = (self.selected + (1 if key == Gdk.KEY_Page_Down else -1)) % len(self.points)
            self.queue_draw()
        elif key == Gdk.KEY_Delete:
            self._remove(self.selected)
        elif key == Gdk.KEY_Insert:
            i = min(self.selected, len(self.points) - 2)
            self._add((self.points[i][0] + self.points[i + 1][0]) / 2)
        else:
            return False
        return True

    def _draw(self, cr, w, h):
        lo, hi = self.range
        cr.select_font_face("Ubuntu Sans")
        cr.set_font_size(11)
        cr.set_line_width(1)
        for d in range(0, 101, 25):
            x, y = self._xy(lo, d)
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.move_to(x, round(y) + .5); cr.line_to(w - self.R, round(y) + .5); cr.stroke()
            cr.set_source_rgb(*GREY)
            cr.move_to(6, y + 4); cr.show_text(f"{d}%")
        for t in range(lo, hi + 1, 10):
            x, y = self._xy(t, 0)
            cr.set_source_rgba(1, 1, 1, 0.05)
            cr.move_to(round(x) + .5, self.T); cr.line_to(round(x) + .5, y); cr.stroke()
            cr.set_source_rgb(*GREY)
            cr.move_to(x - 11, h - 10); cr.show_text(f"{t}°")
        if self.floor:
            x0, y0 = self._xy(lo, self.floor)
            _, y1 = self._xy(lo, 0)
            cr.set_source_rgba(1, 1, 1, 0.05)
            cr.rectangle(x0, y0, w - self.R - x0, y1 - y0); cr.fill()
            cr.set_source_rgb(*GREY)
            cr.move_to(x0 + 8, y1 - 6); cr.show_text(f"Never runs below {self.floor}%")
        line = [self._xy(lo, self.points[0][1])] + [self._xy(*p) for p in self.points
                                                   if lo <= p[0] <= hi] + [self._xy(hi, self.points[-1][1])]
        base = self._xy(lo, 0)[1]
        cr.move_to(line[0][0], base)
        for p in line:
            cr.line_to(*p)
        cr.line_to(line[-1][0], base)
        cr.set_source_rgba(*PURPLE, 0.16); cr.fill()
        cr.move_to(*line[0])
        for p in line[1:]:
            cr.line_to(*p)
        cr.set_source_rgb(*PURPLE); cr.set_line_width(2.5); cr.stroke()
        for i, p in enumerate(self.points):
            x, y = self._xy(*p)
            sel = i == self.selected and (self.has_focus() or self.dragging)
            cr.new_path()  # text leaves a pen position behind
            cr.arc(x, y, 8 if sel else 6, 0, 2 * math.pi)
            cr.set_source_rgb(*(TEXT if sel else (0.1, 0.1, 0.12))); cr.fill_preserve()
            cr.set_source_rgb(*PURPLE); cr.set_line_width(2.5); cr.stroke()
            if sel:
                label = f"{p[0]}°   {p[1]}%"
                tw = cr.text_extents(label).width
                cr.set_source_rgb(*TEXT)
                cr.move_to(max(self.L, min(w - self.R - tw, x - tw / 2)), y - 15 if y > 34 else y + 24)
                cr.show_text(label)
        if self.temp is not None:
            t = max(lo, min(hi, self.temp))
            x, y = self._xy(t, max(self.floor, interpolate(self.points, self.temp)))
            cr.set_source_rgba(*PINK, 0.8); cr.set_line_width(1.5); cr.set_dash([4, 4])
            cr.move_to(x, self.T); cr.line_to(x, base); cr.stroke(); cr.set_dash([])
            cr.arc(x, y, 4.5, 0, 2 * math.pi); cr.set_source_rgb(*PINK); cr.fill()


class History(Canvas):
    """Last two minutes of one temperature."""

    def __init__(self, color):
        super().__init__(hexpand=True)
        self.set_content_height(46)
        self.color, self.data = color, deque(maxlen=120)

    def push(self, value):
        self.data.append(value)
        self.queue_draw()

    def _draw(self, cr, w, h):
        real = [v for v in self.data if v is not None]
        if len(real) < 2:
            return
        lo, hi = min(real) - 2, max(max(real) + 2, min(real) + 10)
        xy = [(w - (len(self.data) - 1 - i) * w / 119, h - 2 - (v - lo) / (hi - lo) * (h - 4))
              for i, v in enumerate(self.data) if v is not None]
        cr.move_to(*xy[0])
        for p in xy[1:]:
            cr.line_to(*p)
        cr.set_source_rgb(*self.color); cr.set_line_width(2); cr.stroke_preserve()
        cr.line_to(xy[-1][0], h); cr.line_to(xy[0][0], h)
        cr.set_source_rgba(*self.color, 0.12); cr.fill()


class LcdPreview(Canvas):
    """Shows exactly the picture sent to the cooler, in its round frame."""

    def __init__(self, px=220):
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.set_content_width(px)
        self.set_content_height(px)
        self.surface, self.message = None, ""

    def show(self, lcd, temps):
        if lcd["mode"] == "builtin":
            self.surface, self.message = None, "Kraken's own\ncoolant screen"
        else:
            img = render(lcd, temps).rotate(-lcd["rotation"]).convert("RGBA")
            r, g, b, a = img.split()
            self.buf = bytearray(Image.merge("RGBA", (b, g, r, a)).tobytes())
            self.surface = cairo.ImageSurface.create_for_data(
                self.buf, cairo.FORMAT_RGB24, SIZE, SIZE, SIZE * 4)
        self.queue_draw()

    def _draw(self, cr, w, h):
        cr.arc(w / 2, h / 2, min(w, h) / 2 - 1, 0, 2 * math.pi)
        cr.set_source_rgb(0, 0, 0); cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.12); cr.set_line_width(1); cr.stroke_preserve(); cr.clip()
        if self.surface:
            cr.scale(w / SIZE, h / SIZE)
            cr.set_source_surface(self.surface, 0, 0); cr.paint()
        else:
            cr.select_font_face("Ubuntu Sans"); cr.set_font_size(14); cr.set_source_rgb(*GREY)
            for i, line in enumerate(self.message.split("\n")):
                cr.move_to(w / 2 - cr.text_extents(line).width / 2, h / 2 - 4 + i * 20)
                cr.show_text(line)
