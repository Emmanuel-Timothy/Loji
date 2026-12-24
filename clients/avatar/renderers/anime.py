"""Anime-style Loji, drawn in code: white hair, glasses, sailor collar. Original art, no image files.

One puppet, two looks:
    anime    full colour on a dark "code rain" background
    redline  the same drawing as glowing red lines on a black terminal

Needs Pillow. The hair, body and head are drawn once and cached; each frame only
redraws the face (from the shared Expression numbers) and the small effects.
Coordinates are in "design units": x is measured from the middle of the window,
y from the top, for a 480x340 picture. All drawing happens SS times larger and is
scaled down, which gives smooth edges.
"""
from __future__ import annotations

import math
import random
import tkinter as tk
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

from ..expressions import EXPRESSIONS, Expression, approach, resolve
from .base import Renderer

SS = 3
DESIGN_W, DESIGN_H = 480, 340
EYE_X, EYE_Y, MOUTH_Y, BROW_Y = 32, 164, 209, 132

ANIME = {
    "line": (52, 34, 44), "skin": (253, 240, 234), "skin_shade": (232, 205, 206), "hair": (243, 243, 248),
    "hair_shade": (205, 207, 221), "hair_line": (118, 112, 130), "back": (150, 138, 152),
    "back_shade": (116, 104, 120), "cloth": (214, 213, 221), "cloth_shade": (176, 174, 188),
    "red": (142, 28, 42), "red_shade": (104, 16, 30), "stripe": (238, 226, 226), "clip": (214, 38, 52),
    "frame": (64, 34, 44), "white": (255, 252, 252), "iris": (150, 52, 78), "iris_low": (226, 122, 142),
    "pupil": (62, 16, 32), "brow": (84, 70, 88), "mouth": (142, 44, 58), "blush": (246, 120, 138),
    "tear": (132, 202, 255), "tear_hi": (222, 243, 255),
}
# Only brightness matters here: the finished frame is mapped onto a black-to-red ramp.
REDLINE = {k: (v, v, v) for k, v in {
    "line": 205, "skin": 26, "skin_shade": 12, "hair": 30, "hair_shade": 16, "hair_line": 150,
    "back": 13, "back_shade": 6, "cloth": 15, "cloth_shade": 7, "red": 34, "red_shade": 20, "stripe": 150,
    "clip": 105, "frame": 225, "white": 62, "iris": 120, "iris_low": 185, "pupil": 8, "brow": 215,
    "mouth": 70, "blush": 105, "tear": 150, "tear_hi": 235,
}.items()}


@lru_cache(maxsize=64)
def _font(size: int):
    return ImageFont.load_default(size)


def _mix(a, b, t: float):
    t = max(0.0, min(1.0, t))
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def _spline(pts, n: int = 10):
    """Catmull-Rom curve through pts."""
    if len(pts) < 3:
        return list(pts)
    p = [pts[0], *pts, pts[-1]]
    out = []
    for i in range(1, len(p) - 2):
        a, b, c, d = p[i - 1], p[i], p[i + 1], p[i + 2]
        for k in range(n):
            t = k / n
            out.append(tuple(0.5 * (2 * b[j] + (c[j] - a[j]) * t + (2 * a[j] - 5 * b[j] + 4 * c[j] - d[j]) * t * t
                                    + (3 * b[j] - a[j] - 3 * c[j] + d[j]) * t ** 3) for j in (0, 1)))
    out.append(pts[-1])
    return out


def _path(*segments, n: int = 10):
    """Join curves; the meeting points stay sharp (hair tips)."""
    out = []
    for seg in segments:
        out += _spline(seg, n)
    return out


def _mirror(pts):
    return [(-x, y) for x, y in pts]


class Ink:
    """ImageDraw in design units, with an offset."""

    def __init__(self, img: Image.Image, dx: float = 0.0, dy: float = 0.0):
        self.img, self.dx, self.dy = img, dx, dy
        self.d = ImageDraw.Draw(img, "RGBA") if img.mode == "RGB" else ImageDraw.Draw(img)

    def pt(self, x, y):
        return ((x + self.dx + DESIGN_W / 2) * SS, (y + self.dy) * SS)

    def pts(self, pts):
        return [self.pt(x, y) for x, y in pts]

    def poly(self, pts, fill=None, line=None, width=2.0):
        q = self.pts(pts)
        if fill:
            self.d.polygon(q, fill=fill)
        if line:
            self._stroke(q + q[:2], line, width)

    def line(self, pts, color, width=2.0):
        self._stroke(self.pts(pts), color, width)

    def _stroke(self, q, color, width):
        w = max(1, round(width * SS))
        self.d.line(q, fill=color, width=w, joint="curve")
        r = w / 2 - 0.5
        if r >= 1 and (len(color) == 3 or color[3] == 255):
            for x, y in (q[0], q[-1]):
                self.d.ellipse((x - r, y - r, x + r, y + r), fill=color)

    def taper(self, pts, color, width):
        """Pen stroke: thick in the middle, pointed at both ends."""
        c = _spline(pts)
        n = len(c) - 1
        left, right = [], []
        for i, (x, y) in enumerate(c):
            (x0, y0), (x1, y1) = c[max(0, i - 1)], c[min(n, i + 1)]
            length = math.hypot(x1 - x0, y1 - y0) or 1.0
            k = width / 2 * math.sin(math.pi * (0.08 + 0.84 * i / n)) ** 0.7
            nx, ny = -(y1 - y0) / length * k, (x1 - x0) / length * k
            left.append((x + nx, y + ny))
            right.append((x - nx, y - ny))
        self.poly(left + right[::-1], fill=color)

    def oval(self, x, y, rx, ry, fill=None, line=None, width=2.0):
        (a, b), (c, d) = self.pt(x - rx, y - ry), self.pt(x + rx, y + ry)
        self.d.ellipse((a, b, c, d), fill=fill, outline=line, width=max(1, round(width * SS)) if line else 0)

    def text(self, x, y, s, size, color):
        self.d.text(self.pt(x, y), s, fill=color, font=_font(max(4, int(size * SS))), anchor="mm")


# -- fixed shapes ----------------------------------------------------------------
_CHEEK = [(-61, 118), (-61, 160), (-53, 192), (-31, 217), (0, 233)]
FACE = _path(_CHEEK, _mirror(_CHEEK)[::-1]) + [(56, 80), (0, 60), (-56, 80)]
FRONT_HAIR = _path(
    [(-68, 226), (-85, 204), (-93, 162), (-91, 112), (-75, 62), (-42, 32), (2, 22),
     (46, 31), (77, 61), (92, 112), (93, 162), (84, 204), (66, 224)],
    [(66, 224), (62, 196), (60, 164), (54, 120)],
    [(54, 120), (53, 136), (46, 151)], [(46, 151), (38, 136), (32, 114)],
    [(32, 114), (27, 131), (17, 144)], [(17, 144), (10, 130), (6, 106)],
    [(6, 106), (-1, 132), (-15, 150)], [(-15, 150), (-22, 130), (-25, 110)],
    [(-25, 110), (-34, 134), (-47, 149)], [(-47, 149), (-52, 134), (-54, 118)],
    [(-54, 118), (-60, 164), (-62, 196), (-68, 226)])
STRANDS = [
    [(10, 25), (20, 58), (32, 114)], [(8, 25), (8, 62), (6, 106)], [(5, 25), (-14, 62), (-25, 110)],
    [(12, 25), (42, 60), (54, 120)], [(2, 25), (-38, 60), (-54, 118)],
    [(-54, 118), (-66, 160), (-72, 206)], [(54, 120), (67, 160), (73, 202)],
]
FINE_STRANDS = [
    [(14, 26), (56, 58), (74, 118), (77, 178)], [(0, 26), (-54, 58), (-74, 118), (-78, 180)],
    [(9, 40), (15, 80), (19, 128)], [(3, 40), (-3, 80), (-12, 134)], [(-8, 40), (-32, 80), (-42, 132)],
    [(18, 40), (38, 80), (45, 134)], [(-18, 34), (-62, 78), (-83, 140)], [(28, 34), (66, 78), (84, 140)],
]
BACK_HAIR = _path([(-86, 100), (-98, 190), (-101, 270), (-112, 344)], [(112, 344), (101, 270), (98, 190), (86, 100)])
BACK_STRANDS = [[(s * 84, 200), (s * 85, 262), (s * (92 - k * 9), 342)] for s in (-1, 1) for k in range(3)]
_SHOULDER = [(-20, 250), (-58, 264), (-108, 280), (-140, 304), (-154, 346)]
BODY = _path(_SHOULDER) + _path(_mirror(_SHOULDER)[::-1])
_COLLAR = [(-23, 243), (-52, 256), (-88, 270)]
COLLAR = _path(_COLLAR, [(-88, 270), (-86, 296), (-78, 322)], [(-78, 322), (-40, 322), (-6, 326)],
               [(-6, 326), (-15, 290), (-23, 243)])
STRIPE = _path([(-80, 274), (-78, 295), (-71, 314)], [(-71, 314), (-44, 314), (-20, 316)])


def _draw_body(ink: Ink, c: dict) -> None:
    ink.poly(BACK_HAIR, c["back"], c["line"])
    for s in BACK_STRANDS:
        ink.taper(s, c["back_shade"] if c is ANIME else c["hair_line"], 2.0)
    ink.poly([(-19, 205), (19, 205), (20, 262), (0, 300), (-20, 262)], c["skin"])
    ink.poly(_path([(-19, 214), (0, 240), (19, 214)], [(19, 214), (19, 236), (0, 252), (-19, 236)]), c["skin_shade"])
    for s in (-1, 1):
        ink.line([(s * 19, 222), (s * 20, 250)], c["line"], 1.8)
    ink.poly(BODY + [(20, 250), (0, 300), (-20, 250)], c["cloth"])
    for s in (-1, 1):
        ink.poly([(s * x, y) for x, y in _spline([(110, 346), (112, 318), (120, 296), (132, 318), (140, 346)])],
                 c["cloth_shade"])
        ink.line([(s * x, y) for x, y in _spline([(112, 346), (113, 324), (108, 304)])], c["line"], 1.8)
        ink.line(_spline([(s * -x, y) for x, y in _SHOULDER[2:]]), c["line"], 2.2)
    ink.poly([(-22, 262), (22, 262), (6, 326), (-6, 326)], c["red_shade"])
    ink.poly([(-20, 248), (20, 248), (12, 284), (-12, 284)], c["skin"])
    ink.line([(-13, 284), (13, 284)], c["line"], 1.6)
    for m in (lambda p: p, _mirror):
        ink.poly(m(COLLAR), c["red"], c["line"], 2.2)
        ink.line(m(STRIPE), c["stripe"], 2.2)
    for s in (-1, 1):   # neckerchief
        ink.poly([(s * x, y) for x, y in _path([(3, 318), (22, 308), (34, 314)], [(34, 314), (30, 330), (4, 326)])],
                 c["clip"] if c is ANIME else c["red"], c["line"])
        ink.poly([(s * x, y) for x, y in [(1, 322), (12, 324), (26, 346), (4, 346)]], c["red"], c["line"])
    ink.poly(_path([(-8, 314), (0, 311), (8, 314)], [(8, 314), (9, 322), (7, 330)], [(7, 330), (0, 332), (-7, 330)],
                   [(-7, 330), (-9, 322), (-8, 314)]), c["red"], c["line"])


def _draw_head(ink: Ink, c: dict) -> None:
    ink.poly(FACE, c["skin"], c["line"], 2.2)
    # shadow the fringe throws on the forehead
    shade = Image.new("L", ink.img.size)
    Ink(shade, ink.dx, ink.dy + 7).poly(FRONT_HAIR, 255)
    face = Image.new("L", ink.img.size)
    Ink(face, ink.dx, ink.dy).poly(FACE, 255)
    ink.img.paste(c["skin_shade"] + (255,), mask=ImageChops.darker(shade, face.filter(ImageFilter.MinFilter(5))))


def _draw_front(ink: Ink, c: dict) -> None:
    ink.poly(FRONT_HAIR, c["hair"])
    clip = Image.new("L", ink.img.size)
    Ink(clip, ink.dx, ink.dy).poly(FRONT_HAIR, 255)
    lay = Image.new("RGBA", ink.img.size)
    k = Ink(lay, ink.dx, ink.dy)
    for tip, w in (((46, 151), 13), ((17, 144), 10), ((-15, 150), 12), ((-47, 149), 12), ((66, 224), 13), ((-68, 226), 13)):
        x, y = tip
        k.poly(_path([(x - w, y - 34), (x - 1, y - 24), (x + w, y - 36)], [(x + w, y - 36), (x + 4, y + 4)],
                     [(x - 4, y + 4), (x - w, y - 34)]), c["hair_shade"] + (255,))
    band = [(-86, 100), (-60, 72), (-30, 62), (5, 58), (40, 62), (66, 74), (87, 100)]
    zig = []
    for i, (x, y) in enumerate(_spline(band, 4)):
        zig.append((x, y + (9 if i % 2 else 2)))
    k.poly(_spline(band, 4) + zig[::-1], c["hair_shade"] + (255,))
    ink.img.paste(lay, mask=ImageChops.darker(clip, lay.getchannel("A")))
    for s in STRANDS:
        ink.taper(s, _mix(c["line"], c["hair_line"], 0.45), 1.8)
    for s in FINE_STRANDS:
        ink.taper(s, c["hair_line"] if c is not ANIME else c["hair_shade"], 1.5)
    ink.poly(FRONT_HAIR, None, c["line"], 2.4)
    # her hairpin: a red five-pointed star, each arm folded into a light and a dark half
    cx, cy, r = -60, 80, 21
    pts = [(cx + math.cos(t) * q, cy + math.sin(t) * q) for t, q in
           ((math.pi * i / 5 - math.pi / 2 - 0.2, r if i % 2 == 0 else r * 0.45) for i in range(10))]
    ink.poly(pts, c["clip"], c["line"], 2.4)
    for i in range(0, 10, 2):
        ink.poly([(cx, cy), pts[i], pts[i + 1]], c["red"])
    for q in pts[::2]:
        ink.line([(cx, cy), q], c["red_shade"] if c is ANIME else c["hair_line"], 0.9)
    ink.poly(pts, None, c["line"], 2.0)


def _draw_glasses(ink: Ink, c: dict) -> None:
    for s in (-1, 1):
        x, y, w, h = s * 33, EYE_Y + 2, 27, 24
        lens = _path([(x - w, y - h + 5), (x - w + 6, y - h), (x + w - 6, y - h), (x + w, y - h + 5)],
                     [(x + w, y - h + 5), (x + w - 1, y + 6), (x + w - 10, y + h - 1), (x, y + h)],
                     [(x, y + h), (x - w + 10, y + h - 1), (x - w + 1, y + 6), (x - w, y - h + 5)])
        ink.line(lens + lens[:2], c["frame"], 2.0)
        ink.line([(s * 60, y - 14), (s * 66, y - 16)], c["frame"], 2.2)
    ink.line(_spline([(-7, EYE_Y - 7), (0, EYE_Y - 10), (7, EYE_Y - 7)]), c["frame"], 2.0)


class AnimeRenderer(Renderer):
    name = "anime"
    palette = ANIME
    EASE = 10.0

    def __init__(self, master, width: int, height: int, bg: str = "#1e1e1e", **_):
        super().__init__(master, width, height, bg)
        self.label = tk.Label(master, bg=bg, bd=0, highlightthickness=0)
        self.bg_rgb = tuple(v // 257 for v in self.label.winfo_rgb(bg))
        self.cur: Expression = EXPRESSIONS["neutral"]
        self.t = self.bob_phase = self.extras_age = 0.0
        self._extras: tuple[str, ...] = ()
        self.look = [0.0, 0.0]          # small idle glances
        self.next_glance = 3.0
        self.next_blink = random.uniform(2.0, 5.0)
        self.blink_t = -1.0
        self._rain_init()
        self._layers()
        self.photo = ImageTk.PhotoImage(Image.new("RGB", (width, height), self.bg_rgb), master=self.label)
        self.label.configure(image=self.photo)

    @property
    def widget(self) -> tk.Widget:
        return self.label

    # -- cached parts --------------------------------------------------------
    def _layer(self, *draws):
        """Draw once, crop to what was drawn: (image, x, y)."""
        img = Image.new("RGBA", (DESIGN_W * SS, DESIGN_H * SS))
        for fn in draws:
            fn(Ink(img), self.palette)
        box = img.getbbox()
        return img.crop(box), box[0], box[1]

    def _layers(self) -> None:
        self.body = self._layer(_draw_body)
        self.head = self._layer(_draw_head)
        self.front = self._layer(_draw_front)
        self.glasses = self._layer(_draw_glasses)
        w, h = DESIGN_W, DESIGN_H
        edge = Image.new("L", (w, h))
        ImageDraw.Draw(edge).rounded_rectangle((14, 12, w - 15, h - 1), 26, fill=255)
        ImageDraw.Draw(edge).rectangle((14, h - 40, w - 15, h), fill=255)
        self.edge = edge.filter(ImageFilter.GaussianBlur(5))
        glow = Image.new("L", (w // 4, h // 4))
        ImageDraw.Draw(glow).ellipse((w // 8 - 34, 6, w // 8 + 34, 74), fill=150)
        self.glow = glow.filter(ImageFilter.GaussianBlur(9)).resize((w, h), Image.BILINEAR)

    def _put(self, img, layer, dx=0.0, dy=0.0) -> None:
        part, x, y = layer
        img.paste(part, (x + round(dx * SS), y + round(dy * SS)), part)

    # -- background ------------------------------------------------------------
    def _rain_init(self) -> None:
        rng = random.Random(7)
        self.rain = [[x, rng.uniform(-200, DESIGN_H), rng.uniform(28, 70), rng.randint(6, 14), rng.random()]
                     for x in range(20, DESIGN_W - 14, 15)]
        font = ImageFont.load_default(12)
        self.glyphs = {}
        for ch in "01234789":
            m = Image.new("L", (10, 14))
            ImageDraw.Draw(m).text((5, 7), ch, fill=255, font=font, anchor="mm")
            for lvl in range(1, 6):
                self.glyphs[ch, lvl] = m.point(lambda v, k=lvl / 5: int(v * k))

    def _background(self, dt: float) -> Image.Image:
        e = self.cur
        speed = 3.0 if self.state == "thinking" else 1.0
        mask = Image.new("L", (DESIGN_W, DESIGN_H))
        for col in self.rain:
            x, y, v, n, seed = col
            col[1] = y + v * dt * speed
            if col[1] - n * 14 > DESIGN_H:
                col[1] = -10.0
            head = int(col[1] // 14)
            for k in range(n):
                row = head - k
                if 0 <= row * 14 < DESIGN_H:
                    ch = "01234789"[int(row * 7 + seed * 97 + int(self.t * 2 + seed * 5) * (k == 0)) % 8]
                    mask.paste(self.glyphs[ch, max(1, 5 - k * 5 // n)], (x - 5, row * 14))
        img = Image.new("RGB", (DESIGN_W, DESIGN_H), (13, 5, 8))
        pulse = 0.75 + (0.25 * math.sin(self.t * 5) if self.state == "listening" else 0.25 * self.talk)
        glow = _mix((13, 5, 8), tuple(max(0, min(255, int(v))) for v in e.ring), 0.62 * pulse)
        img.paste(glow, mask=self.glow)
        img.paste((168, 20, 34), mask=mask.point(lambda v: v * 3 // 5))
        return img

    # -- animation ---------------------------------------------------------------
    def tick(self, dt: float) -> None:
        dt = max(0.0, min(dt, 0.1))
        self.t += dt
        self.cur = approach(self.cur, resolve(self.emotion, self.state), 1 - math.exp(-self.EASE * dt))
        if self.cur.extras != self._extras:
            self._extras, self.extras_age = self.cur.extras, 0.0
        self.extras_age += dt
        self.bob_phase += dt * 1.8 * self.cur.bob_speed
        self._blink(dt)
        self._glance(dt)
        self.photo.paste(self.render(dt))

    def _blink(self, dt: float) -> None:
        if self.blink_t >= 0:
            self.blink_t += dt
            if self.blink_t > 0.17:
                self.blink_t = -1.0
                self.next_blink = 0.18 if random.random() < 0.15 else random.uniform(2.0, 5.5)
        else:
            self.next_blink -= dt
            if self.next_blink <= 0:
                self.blink_t = 0.0

    def _glance(self, dt: float) -> None:
        self.next_glance -= dt
        if self.next_glance <= 0:
            away = self.state == "idle" and self.look == [0.0, 0.0]
            self.look = [random.uniform(-0.6, 0.6), random.uniform(-0.2, 0.3)] if away else [0.0, 0.0]
            self.next_glance = random.uniform(0.6, 1.4) if away else random.uniform(3.0, 7.0)

    def render(self, dt: float = 0.0) -> Image.Image:
        e = self.cur
        img = self._background(dt).resize((DESIGN_W * SS, DESIGN_H * SS), Image.NEAREST)
        breathe = math.sin(self.t * 1.7) * 0.9
        hx = math.sin(self.bob_phase * 0.5) * 1.6 * e.bob_amp + e.look_x * 2.0
        hy = math.sin(self.bob_phase) * 1.8 * e.bob_amp + breathe * 0.5 + (4 if self.emotion == "sleepy" else 0)
        self._put(img, self.body, 0, 2 + breathe)
        self._put(img, self.head, hx, hy)
        self._features(img, hx, hy)
        self._effects(Ink(img, hx, hy))
        return self._finish(img)

    def _finish(self, img: Image.Image) -> Image.Image:
        img = img.reduce(SS)
        out = Image.new("RGB", img.size, self.bg_rgb)
        out.paste(img, mask=self.edge)
        return out if out.size == (self.width, self.height) else out.resize((self.width, self.height))

    # -- face ----------------------------------------------------------------------
    def _features(self, img, hx, hy) -> None:
        e, c = self.cur, self.palette
        ink = Ink(img, hx + e.look_x * 1.5, hy + e.look_y * 1.2)
        if e.puff > 0.05:   # puffed cheeks push the jaw line out
            head = Ink(img, hx, hy)
            for s in (-1, 1):
                head.oval(s * (37 + 3 * e.puff), 204, 15, 14, c["skin"], c["line"], 2.2)
            low = [(x * 0.95, y) for x, y in FACE[:-3] if y > 170]
            head.poly([(x, min(y, 229)) for x, y in low], c["skin"])
        if e.blush > 0.03:
            a = min(1.0, e.blush)
            for s in (-1, 1):
                for k in range(5):
                    ink.oval(s * 40, 190, 17 - k * 2.6, 8.5 - k * 1.3, c["blush"] + (int(34 * a),))
                if e.blush > 0.35:
                    for k in range(3):
                        x = s * 40 + (k - 1) * 7
                        ink.line([(x + 2, 186), (x - 2, 193)], c["blush"] + (int(230 * a),), 1.6)
        ink.line([(-0.5, 187), (1, 189)], c["line"], 1.6)
        for s in (-1, 1):
            self._eye(ink, s)
        self._mouth(ink)
        self._put(img, self.front, hx, hy)
        if "gloom" in self._extras:
            p = min(1.0, self.extras_age / 0.35)
            for i in range(7):
                x = -54 + i * 18
                Ink(img, hx, hy).line([(x, 104), (x, 104 + (32 + 9 * (i % 2)) * p)], (70, 80, 100, 150), 2.0)
        self._put(img, self.glasses, hx + e.look_x * 0.8, hy)
        for s in (-1, 1):
            self._brow(ink, s)

    def _eye(self, ink: Ink, s: int) -> None:
        e, c = self.cur, self.palette
        x0, y0 = s * EYE_X, EYE_Y
        shape = next((x for x in self._extras if x in ("x_eyes", "squint_eyes", "rest_eyes")), None)
        if shape and self.extras_age > 0.08:
            if shape == "x_eyes":
                for a in (-1, 1):
                    ink.line([(x0 - 10, y0 - a * 9), (x0 + 10, y0 + a * 9)], c["line"], 3.4)
            elif shape == "squint_eyes":
                ink.line([(x0 + s * 13, y0 - 8), (x0 - s * 11, y0 + 1), (x0 + s * 13, y0 + 9)], c["line"], 3.4)
            else:
                ink.taper([(x0 - 17, y0 + 1), (x0 - 7, y0 + 8), (x0 + 7, y0 + 8), (x0 + 17, y0 + 1)], c["line"], 5)
                ink.line([(x0 + s * 15, y0 + 3), (x0 + s * 20, y0 + 6)], c["line"], 1.8)
            return
        smile, drop = e.eye_smile, e.lid_drop
        if s == 1 and e.wink > 0:
            smile = max(smile, e.wink)
        smile = min(1.0, smile * 1.12) if smile > 0.6 else smile * 0.55
        shut = math.sin(math.pi * min(self.blink_t / 0.17, 1.0)) if self.blink_t >= 0 else 0.0
        top, bot = [], []
        n = 16
        for i in range(n + 1):
            u = -1 + 2 * i / n
            out = s * u                                   # -1 at the nose, +1 outside
            arch = (1 - abs(u) ** 2.3)
            yt = 3 - 1.5 * out - 21.5 * min(e.eye_open, 1.25) * arch
            yb = 3 - 1.5 * out + 14 * (1 - abs(u) ** 2.8)
            d = max(0.0, min(1.0, max(drop * 0.95 - e.lid_tilt * 0.38 * out, shut)))
            yt2 = yt + (yb - yt) * d
            top.append((x0 + u * 18.5, y0 + yt2))
            bot.append((x0 + u * 18.5, y0 + max(yt2, yb + (yt2 - yb) * smile)))
        gap = max(b[1] - t[1] for t, b in zip(top, bot))
        if gap > 3:
            self._iris(ink, x0, y0, s, top, bot)
            ink.taper(bot[3:-3], c["line"], 1.3)
        lash = 4.6 if gap > 3 else 4.0
        ink.taper([(x, y - 0.6) for x, y in top[::2]], c["line"], lash)
        ox, oy = top[-1] if s > 0 else top[0]
        if smile < 0.9:
            ink.taper([(ox - s * 5, oy - 3), (ox + s * 1, oy - 1), (ox + s * 5, oy - 4)], c["line"], 3.0)
            if gap > 12:  # crease above the lid
                ink.taper([(x, y - 5) for x, y in top[5:-4:2]], c["skin_shade"] if c is ANIME else c["blush"], 1.3)

    def _iris(self, ink: Ink, x0, y0, s, top, bot) -> None:
        e, c = self.cur, self.palette
        img = ink.img
        (ax, ay), (bx, by) = ink.pt(x0 - 22, y0 - 28), ink.pt(x0 + 22, y0 + 22)
        box = (int(ax), int(ay), int(bx), int(by))
        tile = Image.new("RGB", (box[2] - box[0], box[3] - box[1]), c["white"])
        mask = Image.new("L", tile.size)
        # Ink on the tile: shift so that the same design coordinates land inside it
        dx, dy = ink.dx - box[0] / SS, ink.dy - box[1] / SS
        k = Ink(tile, dx, dy)
        Ink(mask, dx, dy).poly(top + bot[::-1], 255)
        k.poly(top + [(x, y + 6) for x, y in top[::-1]], c["skin_shade"] if c is ANIME else c["pupil"])
        idle = self.look if self.state == "idle" else (0.0, 0.0)
        lx = max(-1.0, min(1.0, e.look_x + idle[0]))
        ly = max(-1.0, min(1.0, e.look_y + idle[1]))
        x, y = x0 + lx * 5.0 - s * 0.6, y0 - 1.5 + ly * 4.0
        small = 0.82 if e.eye_open > 1.22 and "star_eyes" not in self._extras else 1.0
        rx, ry = 11.6 * small, 15.4 * small
        if "heart_eyes" in self._extras:
            _heart(k, x, y + 1, 13.5 * (1 + 0.07 * math.sin(self.t * 7)), (255, 70, 128) if c is ANIME else c["tear_hi"])
            k.oval(x - 5, y - 5, 2.4, 2.8, (255, 225, 236) if c is ANIME else c["pupil"])
        else:
            k.oval(x, y, rx, ry, c["iris"], c["line"], 1.4)
            for i in range(5):
                k.oval(x, y + ry * (0.42 + i * 0.05), rx * (0.78 - i * 0.1), ry * (0.46 - i * 0.05),
                       _mix(c["iris"], c["iris_low"], 0.35 + i * 0.16))
            if "star_eyes" in self._extras:
                if c is not ANIME:
                    k.oval(x, y, rx * 0.95, ry * 0.95, c["pupil"])
                _star(k, x, y, 9.5 * (1 + 0.1 * math.sin(self.t * 6)), (255, 236, 140))
            else:
                k.oval(x, y - 0.5, rx * 0.45, ry * 0.5, c["pupil"])
            k.oval(x - 4 * small, y - 6 * small, 3.3, 3.9, (255, 255, 255))
            k.oval(x + 4.2 * small, y + 6 * small, 1.7, 2.0, (255, 255, 255, 210))
            if "tears" in self._extras or "tear" in self._extras or self.emotion == "scared":
                k.oval(x + 1, y + 8, 6, 2.6, (255, 255, 255, 150))
        img.paste(tile, box[:2], mask)

    def _brow(self, ink: Ink, s: int) -> None:
        e, c = self.cur, self.palette
        x0 = s * EYE_X
        y = BROW_Y - e.brow_y * 7 - e.brow_asym * s * 5
        iy, oy = y + e.brow_tilt * 6.5, y - e.brow_tilt * 3.5 + 1.5
        ink.taper([(x0 - s * 14, iy), (x0 - s * 2, (iy + oy) / 2 - 3), (x0 + s * 14, oy)], c["brow"], 3.6)

    def _mouth(self, ink: Ink) -> None:
        e, c = self.cur, self.palette
        open_, width = e.mouth_open, e.mouth_width
        if self.state == "speaking":
            open_ = max(open_ * 0.5, self.talk * 0.75)
            width *= 1 - 0.15 * self.talk
        w, depth, n = 14.5 * width, 7.5 * e.mouth_curve, 18
        top, bot = [], []
        for i in range(n + 1):
            u = -1 + 2 * i / n
            y = (MOUTH_Y + depth * (0.5 - u * u) + e.mouth_wavy * 2.0 * math.sin(u * 3 * math.pi)
                 - 4 * e.mouth_skew * u)
            top.append((u * w, y))
            bot.append((u * w, y + open_ * 14 * (1 - u * u) ** 0.7))
        if open_ < 0.06:
            ink.taper(top[::2], c["line"], 2.6)
            return
        ink.poly(top + bot[::-1], c["mouth"])
        if open_ > 0.4 and e.mouth_teeth < 0.8:   # tongue
            mid = n // 2
            hi, lo = top[mid][1], bot[mid][1]
            ink.poly([(x * 0.62, max(y - (lo - hi) * 0.02, hi)) for x, y in bot[2:-2]] +
                     _spline([(w * 0.5, lo - (lo - hi) * 0.25), (0, lo - (lo - hi) * 0.45),
                              (-w * 0.5, lo - (lo - hi) * 0.25)]),
                     (232, 122, 132) if c is ANIME else c["blush"])
        if e.mouth_teeth > 0.03:
            f = min(1.0, e.mouth_teeth)
            low = [(x, y + (bot[i][1] - y) * f) for i, (x, y) in enumerate(top)]
            ink.poly(top + low[::-1], (255, 252, 250) if c is ANIME else (120, 120, 120))
            if f > 0.8:
                ink.line([(x, y + (bot[i][1] - y) * 0.5) for i, (x, y) in enumerate(top)][1:-1], c["line"], 1.0)
                for i in range(4, n - 2, 3):
                    ink.line([top[i], low[i]], c["line"], 0.8)
        ink.poly(top + bot[::-1], None, c["line"], 1.9)

    # -- effects -------------------------------------------------------------------
    def _effects(self, ink: Ink) -> None:
        t, c, p = self.t, self.palette, min(1.0, self.extras_age / 0.25)
        ring = tuple(max(0, min(255, int(v))) for v in self.cur.ring)
        col = _mix(ring, (255, 255, 255), 0.35)
        if p <= 0.05:
            return
        for name in self._extras:
            if name == "sparkle":
                for x, y, ph in ((112, 62, 0), (-116, 84, 1.7), (118, 176, 3.1), (-108, 190, 4.4)):
                    _sparkle(ink, x, y, (8 + 4 * math.sin(t * 5 + ph)) * p, (255, 232, 140))
            elif name in ("question", "exclaim"):
                ink.text(108, 58 + math.sin(t * 3) * 4, "?" if name == "question" else "!", 46 * p, col)
            elif name == "dots":
                for i in range(3):
                    r = (4 + i * 1.6) * p
                    ink.oval(96 + i * 17, 66 - i * 13, r, r, col if int(t * 3) % 4 > i else _mix(ring, (13, 5, 8), 0.6))
            elif name == "sweat":
                _drop(ink, 66, 104 + (t * 10 % 12), 6.5 * p, c["tear"], c["line"])
            elif name == "tear":
                for s in (-1, 1):
                    _drop(ink, s * 47, 177, 4.6 * p, c["tear"], c["line"])
            elif name == "tears":
                for s in (-1, 1):
                    x, y1 = s * 34, 180 + 38 * p
                    wob = [(x + s * k * 0.9 + math.sin(t * 9 + k * 1.3) * 0.9, 180 + (y1 - 180) * k / 6) for k in range(7)]
                    ink.line(_spline(wob), c["tear"] + (225,), 10)
                    ink.line(_spline([(a - 1.5, b) for a, b in wob]), c["tear_hi"] + (235,), 3)
                    k = (t * 1.2 + (s > 0) * 0.5) % 1.0
                    _drop(ink, x + s * (6 + 6 * k), y1 + 4 + 34 * k, 4.6 * (1 - 0.4 * k), c["tear"], None)
            elif name == "vein":
                k = 10 * p * (1 + 0.1 * math.sin(t * 8))
                for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                    ink.line(_spline([(56 + a * k * 0.3, 66 + b * k), (56 + a * k * 0.38, 66 + b * k * 0.38),
                                      (56 + a * k, 66 + b * k * 0.3)]), (232, 40, 48) if c is ANIME else c["tear_hi"], 3.2)
            elif name == "zzz":
                for i, size in enumerate((18, 24, 31)):
                    k = (t * 0.4 + i / 3) % 1.0
                    ink.text(92 + k * 50, 96 - k * 70, "z", size * p, col + (int(255 * (1 - k)),))
            elif name == "hearts":
                for i, (x, size) in enumerate(((-122, 10), (110, 14), (134, 8), (-104, 7))):
                    k = (t * 0.4 + i * 0.29) % 1.0
                    _heart(ink, x + math.sin(t * 2 + i * 2) * 6, 190 - 140 * k, size * min(1.0, k * 4) * p,
                           (255, 77, 134, int(255 * min(1.0, 2.4 - 2.4 * k))))
            elif name == "steam":
                for s in (-1, 1):
                    for i in range(3):
                        k = (t * 0.9 + i / 3) % 1.0
                        ink.oval(s * (98 + 34 * k), 82 - 26 * k, (4 + 9 * k) * p, (4 + 8 * k) * p,
                                 (236, 232, 240, int(210 * (1 - k))))
            elif name == "flames":
                for x, y, r, ph in ((-112, 120, 17, 0), (112, 120, 17, 2.1), (-126, 176, 12, 1.1), (126, 176, 12, 3.3)):
                    _flame(ink, x, y, r * p, t * 9 + ph)
            elif name == "sigh":
                k = (t * 0.45) % 1.0
                for ox, oy, r in ((0, 0, 7), (9, -4, 6), (11, 5, 5)):
                    r *= p * (0.7 + 0.6 * k)
                    ink.oval(24 + 46 * k + ox, 216 + 12 * k + oy, r, r, (226, 238, 242, int(230 * (1 - k))))


class RedlineRenderer(AnimeRenderer):
    """Loji as a red line drawing on a black terminal, with glow and scanlines."""
    name = "redline"
    palette = REDLINE

    def _layers(self) -> None:
        super()._layers()
        w, h = DESIGN_W, DESIGN_H
        dots = Image.new("L", (w, h))
        dots.putdata([(255 if y % 3 == 0 else 205 if y % 3 == 1 else 96) - (38 if (x + y // 3) % 2 else 0)
                      for y in range(h) for x in range(w)])
        self.scan = Image.merge("RGB", (dots,) * 3)
        self.ramp = ([min(255, int(v * 1.25)) for v in range(256)]
                     + [int(max(0, v - 150) * 0.85) for v in range(256)]
                     + [int(max(0, v - 165) * 0.75 + v * 0.05) for v in range(256)])

    def _background(self, dt: float) -> Image.Image:
        img = super()._background(dt).convert("L")
        flicker = 0.8 + (0.18 * math.sin(self.t * 5) if self.state == "listening" else 0)
        return img.point(lambda v: int(v * flicker)).convert("RGB")

    def _finish(self, img: Image.Image) -> Image.Image:
        g = img.reduce(SS).convert("L")
        red = Image.merge("RGB", (g, g, g)).point(self.ramp)
        halo = red.reduce(3).filter(ImageFilter.GaussianBlur(2.2)).resize(red.size, Image.BILINEAR)
        out = ImageChops.add(ImageChops.multiply(red, self.scan), halo.point(lambda v: int(v * 0.55)))
        roll = int(self.t * 38) % (DESIGN_H + 60) - 30     # slow bright band, like an old monitor
        band = (0, max(0, roll), DESIGN_W, max(1, min(DESIGN_H, roll + 24)))
        if band[3] > band[1]:
            out.paste(out.crop(band).point(lambda v: min(255, int(v * 1.22))), band[:2])
        framed = Image.new("RGB", out.size, self.bg_rgb)
        framed.paste(out, mask=self.edge)
        return framed if framed.size == (self.width, self.height) else framed.resize((self.width, self.height))


# -- little shapes ---------------------------------------------------------------
def _heart(ink: Ink, x, y, r, color) -> None:
    if r > 0.3:
        ink.poly([(x + r * math.sin(a) ** 3, y - r / 16 * (13 * math.cos(a) - 5 * math.cos(2 * a)
                                                         - 2 * math.cos(3 * a) - math.cos(4 * a)))
                  for a in (2 * math.pi * i / 28 for i in range(28))], color)


def _star(ink: Ink, x, y, r, color) -> None:
    ink.poly([(x + math.cos(a) * q, y + math.sin(a) * q) for a, q in
              ((math.pi * i / 5 - math.pi / 2, r if i % 2 == 0 else r * 0.45) for i in range(10))], color)


def _sparkle(ink: Ink, x, y, r, color) -> None:
    ink.poly([(x, y - 1.6 * r), (x + r * 0.28, y - r * 0.28), (x + 1.3 * r, y), (x + r * 0.28, y + r * 0.28),
              (x, y + 1.6 * r), (x - r * 0.28, y + r * 0.28), (x - 1.3 * r, y), (x - r * 0.28, y - r * 0.28)], color)


def _drop(ink: Ink, x, y, r, color, line) -> None:
    ink.poly(_path([(x, y - 2.1 * r), (x + 0.9 * r, y - 0.2 * r), (x + 0.75 * r, y + 0.7 * r), (x, y + r),
                    (x - 0.75 * r, y + 0.7 * r), (x - 0.9 * r, y - 0.2 * r), (x, y - 2.1 * r)], n=5), color, line, 1.3)


def _flame(ink: Ink, x, y, r, phase) -> None:
    sway, tall = math.sin(phase) * 0.35 * r, r * (2.1 + 0.3 * math.sin(phase * 1.7))
    for k, color in ((1.0, (255, 108, 28)), (0.55, (255, 217, 90))):
        ink.poly(_path([(x + sway, y - tall * k), (x + 0.6 * r * k, y - 0.7 * r * k), (x + 0.9 * r * k, y + 0.1 * r),
                        (x, y + 0.85 * r)], [(x, y + 0.85 * r), (x - 0.9 * r * k, y + 0.1 * r),
                        (x - 0.5 * r * k, y - 0.6 * r * k), (x + sway, y - tall * k)], n=6), color)
