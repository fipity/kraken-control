"""Draws the "Dual Infographic" screen. The app preview and the cooler use the same image."""
from functools import lru_cache
from operator import or_

from PIL import Image, ImageDraw, ImageFont

SIZE = 240
SS = 4  # supersampling for smooth edges
FONT = "/usr/share/fonts/truetype/ubuntu/UbuntuSans[wdth,wght].ttf"
SHORT = {"cpu": "CPU", "gpu": "GPU", "coolant": "LIQUID", "cpu_die": "DIE", "igpu": "iGPU",
         "gpu_hotspot": "HOTSPOT", "gpu_memory": "VRAM", "hottest": "MAX"}
RANGES = {"coolant": (20, 60)}
TRACK = (138, 138, 138)


@lru_cache(maxsize=32)
def _font(px):
    try:
        f = ImageFont.truetype(FONT, px)
        f.set_variation_by_axes([100, 800])
        return f
    except OSError:
        return ImageFont.load_default(px)


def short_label(sensor):
    return SHORT.get(sensor, sensor.replace("_", " ").upper()[:8])


def _fraction(sensor, temp):
    if temp is None:
        return 0.0
    low, high = RANGES.get(sensor, (0, 100))
    return max(0.0, min(1.0, (temp - low) / (high - low)))


def _render_xl(d, lcd, temps):
    """Same elements as the original, laid out to fill the round screen."""
    k, c = SS, SIZE * SS / 2
    left, right, bar, gap, num_right, max_width = -96, 96, 20, 3, 62, 104
    for row, r in enumerate(lcd["readings"]):
        top = row == 0
        temp = temps.get(r["sensor"])
        y0, y1 = (-gap - bar, -gap) if top else (gap, gap + bar)
        d.rounded_rectangle([c + left * k, c + y0 * k, c + right * k, c + y1 * k], radius=5 * k, fill=TRACK)
        fill = left + (right - left) * _fraction(r["sensor"], temp)
        if fill - left >= 6:
            d.rounded_rectangle([c + left * k, c + y0 * k, c + fill * k, c + y1 * k], radius=5 * k, fill=r["bar"])
        text = "--" if temp is None else str(round(temp))
        px = 82
        f = _font(px * k)
        while d.textlength(text, font=f) > max_width * k:  # three digits
            px -= 2
            f = _font(px * k)
        x0, t, x1, b = d.textbbox((0, 0), text, font=f)
        x = c + num_right * k - x1
        y = c + (y0 - 7) * k - b if top else c + (y1 + 7) * k - t
        d.text((x, y), text, font=f, fill=r["number"])
        if temp is not None:
            ring = c + (num_right + 3) * k
            d.ellipse([ring, y + t, ring + 11 * k, y + t + 11 * k], outline=r["number"], width=3 * k)
        name, px = short_label(r["sensor"]), 23
        f = _font(px * k)
        room = c + num_right * k - (x1 - x0) - 5 * k - (c + left * k)
        while d.textlength(name, font=f) > room and px > 11:
            px -= 1
            f = _font(px * k)
        x0, t, x1, b = d.textbbox((0, 0), name, font=f)
        y = c + (y0 - 7) * k - b if top else c + (y1 + 7) * k - t
        d.text((c + left * k - x0, y), name, font=f, fill=r["text"])


def render(lcd, temps):
    """RGB 240x240 image, not rotated. Geometry measured from the NZXT CAM screenshot."""
    img = Image.new("RGB", (SIZE * SS, SIZE * SS), "black")
    d = ImageDraw.Draw(img)
    if lcd["size"] == "xl":
        _render_xl(d, lcd, temps)
        return img.resize((SIZE, SIZE), Image.LANCZOS)
    k = SS * (1.7 if lcd["size"] == "large" else 1.0)
    c = SIZE * SS / 2

    def box(x0, y0, x1, y1):
        return [c + x0 * k, c + y0 * k, c + x1 * k, c + y1 * k]

    left, right, bar, gap = -48, 48, 9, 2
    for row, r in enumerate(lcd["readings"]):
        top = row == 0
        temp = temps.get(r["sensor"])
        y0, y1 = (-gap - bar, -gap) if top else (gap, gap + bar)
        d.rounded_rectangle(box(left, y0, right, y1), radius=2.5 * k, fill=TRACK)
        fill = left + (right - left) * _fraction(r["sensor"], temp)
        if fill - left >= 3:
            d.rounded_rectangle(box(left, y0, fill, y1), radius=2.5 * k, fill=r["bar"])
        # Number: sits right, capital height 26, degree ring outside the bar's edge
        text = "--" if temp is None else str(round(temp))
        f = _font(round(37 * k))
        x0, t, x1, b = d.textbbox((0, 0), text, font=f)
        x = c + (right - 9) * k - x1
        y = c + (y0 - 5) * k - b if top else c + (y1 + 5) * k - t
        d.text((x, y), text, font=f, fill=r["number"])
        if temp is not None:
            ring_y = y + t + 1 * k
            d.ellipse([c + (right - 6) * k, ring_y, c + (right - 0.5) * k, ring_y + 5.5 * k],
                      outline=r["number"], width=round(1.5 * k))
        # Label: small, left, next to its bar
        f = _font(round(12 * k))
        x0, t, x1, b = d.textbbox((0, 0), short_label(r["sensor"]), font=f)
        y = c + (y0 - 4) * k - b if top else c + (y1 + 4) * k - t
        d.text((c + left * k - x0, y), short_label(r["sensor"]), font=f, fill=r["text"])
    return img.resize((SIZE, SIZE), Image.LANCZOS)


_R = bytes(v & 0xF8 for v in range(256))
_GH = bytes(v >> 5 for v in range(256))
_GL = bytes((v & 0x1C) << 3 for v in range(256))
_B = bytes(v >> 3 for v in range(256))


def to_rgb565(img, rotation=0):
    """Big-endian RGB565, turned clockwise by `rotation`, as firmware 2.x expects."""
    if rotation:
        img = img.rotate(-rotation)
    r, g, b = (ch.tobytes() for ch in img.convert("RGB").split())
    out = bytearray(2 * len(r))
    out[0::2] = bytes(map(or_, r.translate(_R), g.translate(_GH)))
    out[1::2] = bytes(map(or_, g.translate(_GL), b.translate(_B)))
    return bytes(out)
