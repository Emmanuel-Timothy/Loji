"""Anime-style Loji, drawn in code, no image files. An own drawing of the character from the
Hearts of Iron IV mod The Fire Rises: long white hair, red eyes, glasses, star hairpin, sailor collar.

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
from collections import OrderedDict
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

from ..expressions import EXPRESSIONS, Expression, approach, resolve
from .base import Renderer

SS = 3
DESIGN_W, DESIGN_H = 480, 340
EYE_X, EYE_Y, MOUTH_Y, BROW_Y = 31, 165, 207, 133
NECK_Y = 236                        # the head tilts around this point
FIGURE_Y = 8                        # room above her head
TILT_STEP = 0.15                    # degrees; tilted copies of the hair and head are cached
TILT = {"curious": 5, "playful": -5, "confused": -6, "shy": 5, "warm": 3, "happy": 2, "love": 4, "smug": -4,
        "skeptical": -3, "sad": 3, "sleepy": 5, "bored": -5, "pouty": -3, "jealous": 3, "relieved": 3,
        "flustered": 2, "laughing": -3, "concerned": 2}

ANIME = {
    "line": (84, 34, 48), "skin": (255, 241, 234), "skin_shade": (240, 200, 196), "skin_line": (168, 92, 96),
    "hair": (252, 249, 251), "hair_shade": (222, 214, 228), "hair_deep": (196, 182, 208), "hair_line": (128, 104, 130),
    "back": (206, 196, 214), "back_shade": (166, 150, 178), "back_line": (112, 90, 118),
    "cloth": (250, 247, 250), "cloth_shade": (206, 200, 220), "cloth_line": (126, 110, 136),
    "red": (190, 30, 44), "red_shade": (132, 14, 32), "scarf": (206, 36, 50), "stripe": (255, 238, 236),
    "clip": (226, 44, 56), "clip_shade": (160, 18, 34), "clip_edge": (255, 150, 146),
    "frame": (150, 30, 46), "white": (255, 252, 252), "white_shade": (226, 206, 216),
    "iris": (120, 10, 30), "iris_mid": (206, 34, 52), "iris_low": (255, 132, 124), "pupil": (62, 4, 18),
    "lash": (70, 26, 40), "brow": (150, 122, 146), "mouth": (164, 48, 60), "blush": (250, 128, 134),
    "tear": (132, 202, 255), "tear_hi": (222, 243, 255),
}
# Only brightness matters here: the finished frame is mapped onto a black-to-red ramp.
REDLINE = {k: (v, v, v) for k, v in {
    "line": 200, "skin": 24, "skin_shade": 12, "skin_line": 205, "hair": 30, "hair_shade": 15, "hair_deep": 20,
    "hair_line": 178, "back": 14, "back_shade": 6, "back_line": 120, "cloth": 15, "cloth_shade": 7, "cloth_line": 165,
    "red": 36, "red_shade": 20, "scarf": 48, "stripe": 130, "clip": 130, "clip_shade": 70, "clip_edge": 225,
    "frame": 225, "white": 58, "white_shade": 30, "iris": 70, "iris_mid": 120, "iris_low": 200, "pupil": 8,
    "lash": 235, "brow": 200, "mouth": 70, "blush": 105, "tear": 150, "tear_hi": 235,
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
    """ImageDraw in design units, with an offset and a tilt (degrees, clockwise) around the neck."""

    def __init__(self, img: Image.Image, dx: float = 0.0, dy: float = 0.0, tilt: float = 0.0):
        self.img, self.dx, self.dy = img, dx, dy
        self.cos, self.sin = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
        self.tilt = tilt
        self.d = ImageDraw.Draw(img, "RGBA") if img.mode == "RGB" else ImageDraw.Draw(img)

    def pt(self, x, y):
        if self.tilt:
            y -= NECK_Y
            x, y = x * self.cos - y * self.sin, x * self.sin + y * self.cos + NECK_Y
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


# -- hair, face and clothes --------------------------------------------------------
# Hair is a stack of tapered locks. Each lock is a centre line plus a width, so it
# gets its own shadow side and pen lines that thin out towards the tip.
_CHEEK = [(-59, 112), (-59, 150), (-55, 177), (-43, 200), (-22, 220), (-6, 229), (0, 230)]
FACE = _path(_CHEEK, _mirror(_CHEEK)[::-1]) + [(54, 78), (0, 58), (-54, 78)]
CROWN = _path([(-83, 168), (-90, 124), (-82, 78), (-58, 42), (-22, 22), (10, 18), (44, 26), (72, 50), (87, 88),
               (90, 130), (83, 170)],
              [(83, 170), (66, 118), (40, 92), (6, 84), (-34, 92), (-64, 118), (-83, 168)])
# (centre line, width, side the shadow falls on)
SIDE_LOCKS = [
    ([(-52, 58), (-78, 104), (-80, 168), (-70, 226), (-80, 296)], 30, 1),
    ([(-50, 70), (-68, 118), (-68, 172), (-60, 216), (-62, 254)], 17, 1),
    ([(56, 58), (80, 104), (82, 170), (74, 232), (88, 306)], 30, -1),
    ([(54, 70), (69, 118), (69, 176), (63, 222), (70, 262)], 16, -1),
]
BANGS = [
    ([(8, 24), (-4, 56), (-13, 92), (-15, 126)], 26, 1), ([(16, 24), (22, 56), (24, 92), (19, 124)], 22, -1),
    ([(-8, 24), (-54, 50), (-70, 98), (-70, 142), (-62, 178)], 25, 1),
    ([(26, 24), (64, 52), (74, 100), (73, 144), (66, 182)], 24, -1),
    ([(-2, 23), (-40, 50), (-55, 94), (-54, 128), (-47, 157)], 25, 1),
    ([(22, 23), (50, 50), (60, 94), (58, 130), (50, 158)], 25, -1),
    ([(20, 22), (36, 52), (41, 92), (36, 122), (24, 147)], 27, -1),
    ([(4, 22), (-20, 50), (-33, 90), (-33, 124), (-25, 152)], 27, 1),
    ([(14, 21), (13, 52), (12, 90), (6, 118), (-7, 143)], 27, 1),
]
WISPS = [
    [(16, 24), (22, 66), (22, 104), (13, 134)], [(8, 24), (-8, 62), (-17, 104), (-15, 136)],
    [(24, 26), (56, 66), (66, 116), (62, 152)], [(-4, 26), (-48, 66), (-62, 112), (-60, 150)],
]
FLYAWAYS = [[(-82, 92), (-93, 116), (-95, 146)], [(86, 98), (96, 126), (95, 158)]]
TUFT = [([(14, 28), (4, 12), (-14, 6), (-34, 13)], 9, 1), ([(16, 28), (22, 12), (36, 7), (47, 11)], 6, 1)]
BACK_HAIR = _path([(-50, 60), (-86, 104), (-99, 160), (-104, 214), (-116, 276), (-128, 346)],
                  [(-128, 346), (0, 350), (130, 346)],
                  [(130, 346), (116, 280), (106, 214), (99, 160), (86, 104), (50, 60)])
BACK_LOCKS = [
    ([(-84, 130), (-101, 200), (-114, 262), (-142, 330)], 28, 1), ([(84, 130), (102, 200), (118, 266), (146, 326)], 28, -1),
    ([(-78, 170), (-90, 240), (-100, 300), (-110, 372)], 32, 1), ([(78, 170), (92, 240), (102, 300), (114, 372)], 32, -1),
    ([(-60, 190), (-70, 250), (-72, 310), (-82, 372)], 28, 1), ([(60, 190), (70, 250), (74, 310), (84, 372)], 28, -1),
]
_SHOULDER = [(-17, 246), (-40, 257), (-76, 266), (-106, 279), (-126, 304), (-136, 350)]
BODY = _path(_SHOULDER) + _path(_mirror(_SHOULDER)[::-1])
_COLLAR = ([(-19, 241), (-44, 252), (-82, 264)], [(-82, 264), (-84, 284), (-79, 304)],
           [(-79, 304), (-46, 309), (-4, 321)], [(-4, 321), (-10, 284), (-19, 241)])
COLLAR = _path(*_COLLAR)
STRIPES = [[(-77, 270), (-78, 284), (-74, 299), (-42, 304), (-10, 314)],
           [(-72, 270), (-73, 282), (-70, 294), (-42, 299), (-11, 308)]]


def _lock(pts, width, n=9):
    """(left edge, right edge, centre) of a lock: full near the root, a fine point at the tip."""
    c = _spline(pts, n)
    m = len(c) - 1
    left, right = [], []
    for i, (x, y) in enumerate(c):
        (x0, y0), (x1, y1) = c[max(0, i - 1)], c[min(m, i + 1)]
        length = math.hypot(x1 - x0, y1 - y0) or 1.0
        t = i / m
        k = width / 2 * (0.45 + 0.55 * min(1.0, t / 0.45)) * max(0.0, 1 - t ** 2.7) ** 0.8
        nx, ny = -(y1 - y0) / length * k, (x1 - x0) / length * k
        left.append((x + nx, y + ny))
        right.append((x - nx, y - ny))
    return left, right, c


def _draw_lock(ink: Ink, c: dict, spec, base="hair", shade="hair_shade", line="hair_line", pen=1.5, root=0.0) -> None:
    pts, width, side = spec
    a, b, mid = _lock(pts, width)
    ink.poly(a + b[::-1], c[base])
    dark = a if (side > 0) == (a[len(a) // 2][0] > b[len(b) // 2][0]) else b
    k = len(mid) // 3
    inner = [(m[0] + (d[0] - m[0]) * (0.9 - 0.75 * i / len(mid)), m[1] + (d[1] - m[1]) * 0.3)
             for i, (m, d) in enumerate(zip(mid, dark))]
    ink.poly(dark[k:] + inner[k:][::-1], c[shade])
    s = int(len(a) * root)
    for e in (a, b):
        ink.taper(e[s::3] + [e[-1]], c[line], pen)


def _soft(ink: Ink, shape, color, blur: float, clip=None, alpha: int = 255, dy: float = 0.0, dx: float = 0.0) -> None:
    """Airbrush: a blurred shape, optionally kept inside another shape."""
    m = Image.new("L", ink.img.size)
    Ink(m, ink.dx + dx, ink.dy + dy).poly(shape, alpha)
    m = m.reduce(3).filter(ImageFilter.GaussianBlur(blur * SS / 3)).resize(ink.img.size, Image.BILINEAR)
    if clip is not None:
        k = Image.new("L", ink.img.size)
        Ink(k, ink.dx, ink.dy).poly(clip, 255)
        m = ImageChops.multiply(m, k)
    if ink.img.mode == "RGBA":  # tint what is there, never paint outside it
        m = ImageChops.multiply(m, ink.img.getchannel("A"))
        a = ink.img.getchannel("A")
        ink.img.paste(color + (255,), mask=m)
        ink.img.putalpha(a)
    else:
        ink.img.paste(color, mask=m)


def _ellipse(x, y, rx, ry, n=28):
    return [(x + rx * math.cos(2 * math.pi * i / n), y + ry * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _draw_back(ink: Ink, c: dict) -> None:
    ink.poly(BACK_HAIR, c["back"])
    for spec in BACK_LOCKS:
        _draw_lock(ink, c, spec, "back", "back_shade", "back_line", 1.5, 0.15)
    if c is ANIME:
        _soft(ink, _ellipse(0, 230, 84, 90), c["back_shade"], 14, alpha=210)


def _draw_body(ink: Ink, c: dict) -> None:
    neck = [(-18, 200), (18, 200), (18, 240), (24, 254), (0, 306), (-24, 254), (-18, 240)]
    ink.poly(neck, c["skin"])
    if c is ANIME:
        _soft(ink, _path([(-22, 200), (0, 200), (22, 200)], [(22, 200), (18, 240), (4, 253), (-18, 238), (-22, 200)]),
              c["skin_shade"], 2.0, neck)
    for s in (-1, 1):
        ink.taper([(s * 18, 216), (s * 18, 238), (s * 23, 252)], c["skin_line"], 1.7)
        ink.taper([(s * 5, 268), (s * 14, 264), (s * 24, 263)], c["skin_line"], 1.1)
    ink.poly(BODY + [(17, 246), (0, 306), (-17, 246)], c["cloth"])
    for s in (-1, 1):
        m = (lambda p, s=s: [(s * x, y) for x, y in p])
        if c is ANIME:
            _soft(ink, m([(80, 268), (112, 290), (118, 350), (72, 350), (92, 312)]), c["cloth_shade"], 5, BODY, 190)
            _soft(ink, m([(8, 318), (70, 306), (64, 322), (14, 350)]), c["cloth_shade"], 4, BODY, 220)
        ink.taper(m([(101, 350), (103, 326), (98, 304)]), c["cloth_line"], 1.9)
        ink.taper(m([(112, 296), (106, 306), (104, 320)]), c["cloth_line"], 1.2)
        ink.taper(m([(62, 316), (52, 330), (50, 348)]), c["cloth_line"], 1.2)
        ink.taper(m(_SHOULDER[2:]), c["cloth_line"], 2.2)
    ink.poly([(-15, 276), (15, 276), (4, 326), (-4, 326)], c["cloth"])
    ink.line([(-13, 278), (0, 281), (13, 278)], c["red"], 2.0)
    for m in (lambda p: p, _mirror):
        shape = m(COLLAR)
        ink.poly(shape, c["red"])
        if c is ANIME:
            _soft(ink, m([(-19, 241), (-52, 250), (-54, 272), (-12, 300)]), c["red_shade"], 5, shape, 230)
        for line in STRIPES:
            ink.line(_spline(m(line)), c["stripe"], 1.3)
        for seg in _COLLAR:
            ink.taper(m(seg), c["line"], 1.7)
    for s in (-1, 1):   # the scarf: two soft tails and the knot
        m = (lambda p, s=s: [(s * x, y) for x, y in p])
        tail = m(_path([(2, 318), (10, 330), (20, 356)], [(20, 356), (4, 362), (-1, 330)], [(-1, 330), (0, 324), (2, 318)]))
        wing = m(_path([(3, 316), (16, 304), (33, 303)], [(33, 303), (37, 314), (31, 327)],
                       [(31, 327), (16, 326), (3, 321)], [(3, 321), (2, 318), (3, 316)]))
        for shape in (tail, wing):
            ink.poly(shape, c["scarf"])
            if c is ANIME:
                _soft(ink, m(_ellipse(4, 322, 13, 9)), c["red_shade"], 3, shape, 240)
            ink.line(shape + shape[:1], c["line"], 1.3)
        ink.taper(m([(9, 317), (18, 313), (27, 313)]), c["line"], 1.1)
    knot = _ellipse(0, 318, 7.5, 8)
    ink.poly(knot, c["scarf"], c["line"], 1.3)
    ink.taper([(-3, 313), (-1, 318), (-3, 323)], c["line"], 1.0)


def _draw_head(ink: Ink, c: dict) -> None:
    ink.poly(FACE, c["skin"])
    if c is ANIME:
        for s in (-1, 1):   # turn the cheeks away from the light, warm them a little
            _soft(ink, [(s * 62, 110), (s * 50, 150), (s * 46, 190), (s * 16, 236), (s * 66, 236)], c["skin_shade"], 5, FACE, 150)
            _soft(ink, _ellipse(s * 38, 188, 15, 9), c["blush"], 7, FACE, 70)
        for spec in BANGS:   # shadow the fringe throws on the forehead
            a, b, _ = _lock(spec[0], spec[1])
            _soft(ink, a + b[::-1], c["skin_shade"], 1.2, FACE, 235, dy=7, dx=2)
        _soft(ink, [(-60, 70), (60, 70), (56, 112), (0, 100), (-56, 112)], c["skin_shade"], 5, FACE, 255)
    jaw = _path(_CHEEK, _mirror(_CHEEK)[::-1])
    ink.taper(jaw[4:-4:4], c["skin_line"], 2.0)


def _draw_front(ink: Ink, c: dict) -> None:
    for w in FLYAWAYS:
        ink.taper(w, c["hair"], 3.0)
        ink.taper(w, c["hair_line"], 1.0)
    for spec in TUFT:
        _draw_lock(ink, c, spec, root=0.1, pen=1.3)
    for spec in SIDE_LOCKS:
        _draw_lock(ink, c, spec, root=0.2)
    ink.poly(CROWN, c["hair"])
    ink.taper(CROWN[2:50:6] + [(10, 18)], c["hair_line"], 2.0)
    ink.taper([(10, 18)] + CROWN[56:98:6], c["hair_line"], 2.0)
    for spec in BANGS:
        _draw_lock(ink, c, spec, root=0.34)
    if c is ANIME:
        a = ink.img.getchannel("A")
        # cool shade under the crown edge and down the lengths, light from the top left
        _soft(ink, [(92, 60), (62, 60), (70, 130), (64, 190), (96, 200)], c["hair_deep"], 9, alpha=120)
        _soft(ink, [(-96, 120), (-74, 120), (-66, 200), (-96, 220)], c["hair_deep"], 9, alpha=90)
        _soft(ink, [(-100, 226), (100, 226), (110, 320), (-100, 320)], c["hair_deep"], 18, alpha=130)
        # shine: short strokes along the strands, brightest in the middle of each side
        shine = Image.new("L", ink.img.size)
        k = Ink(shine, ink.dx, ink.dy)
        for i in range(27):
            u = -1 + 2 * i / 26
            x = 8 + u * 74
            y = 56 + 24 * abs(u) ** 1.8 + 3 * math.sin(i * 2.4)
            h = (9 + 5 * math.sin(i * 1.7 + 1)) * (1 - 0.45 * abs(u))
            k.taper([(x - u * 5, y - h), (x, y), (x + u * 5, y + h)], 150, 4.0)
        ink.img.paste(c["hair_deep"] + (255,), mask=shine.filter(ImageFilter.GaussianBlur(1.3 * SS)))
        ink.img.putalpha(a)
    for w in WISPS:
        ink.taper(w, c["hair_line"], 1.0)
    _draw_star(ink, c)


def _draw_star(ink: Ink, c: dict) -> None:
    """Her hairpin: a red five-pointed star, each arm folded into a light and a dark half."""
    cx, cy, r = -62, 76, 25
    if c is ANIME:
        _soft(ink, _ellipse(cx + 3, cy + 5, 17, 17), c["hair_deep"], 3, alpha=200)
    pts = [(cx + math.cos(t) * q, cy + math.sin(t) * q) for t, q in
           ((math.pi * i / 5 - math.pi / 2 - 0.26, r if i % 2 == 0 else r * 0.43) for i in range(10))]
    ink.poly(pts, c["clip"])
    for i in range(0, 10, 2):
        ink.poly([(cx, cy), pts[i], pts[i + 1]], c["clip_shade"])
    for q in pts[::2]:
        ink.line([(cx, cy), q], c["clip_edge"], 0.8)
    ink.poly(pts, None, c["line"], 1.5)


def _lens(s: int):
    x, y, w, h = s * 32.5, EYE_Y + 4, 27, 21
    return _path([(x - w, y - h + 9), (x - w + 1, y - h + 2), (x - w + 9, y - h), (x + w - 9, y - h), (x + w - 1, y - h + 2),
                  (x + w, y - h + 9)],
                 [(x + w, y - h + 9), (x + w - 3, y + 7), (x + w - 14, y + h), (x, y + h + 1.5), (x - w + 14, y + h),
                  (x - w + 3, y + 7), (x - w, y - h + 9)])


def _draw_glasses(ink: Ink, c: dict) -> None:
    for s in (-1, 1):
        lens = _lens(s)
        x = s * 32.5
        if c is ANIME:   # a faint slanted reflection
            ink.poly([(x + 9, EYE_Y - 15), (x + 17, EYE_Y - 15), (x + 3, EYE_Y + 24), (x - 5, EYE_Y + 24)], (255, 255, 255, 26))
        ink.line(lens + lens[:2], c["frame"], 1.5)
        ink.line([(s * 59.5, EYE_Y - 7), (s * 67, EYE_Y - 10)], c["frame"], 1.8)
    ink.line(_spline([(-5.7, EYE_Y - 6), (0, EYE_Y - 8.5), (5.7, EYE_Y - 6)]), c["frame"], 1.6)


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
        self.tilt = 0.0
        self.lids: dict = {}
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
        self.back = self._layer(_draw_back)
        self.body = self._layer(_draw_body)
        self.head = self._layer(_draw_head)
        self.front = self._layer(_draw_front)
        self.tilted: OrderedDict = OrderedDict()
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

    def _turned(self, step: int):
        """Head, front hair and glasses tilted by step * TILT_STEP degrees."""
        if step not in self.tilted:
            out = []
            for img, x, y in (self.head, self.front, self.glasses):
                pad = 14 * SS                       # room for the corners to swing
                big = Image.new("RGBA", (img.width + 2 * pad, img.height + 2 * pad))
                big.paste(img, (pad, pad))
                x, y = x - pad, y - pad
                pivot = (DESIGN_W / 2 * SS - x, NECK_Y * SS - y)
                out.append((big.rotate(-step * TILT_STEP, Image.BILINEAR, center=pivot) if step else big, x, y))
            self.tilted[step] = out
            if len(self.tilted) > 14:
                self.tilted.popitem(last=False)
        self.tilted.move_to_end(step)
        return self.tilted[step]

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
        tilt = 0.0 if self.state in ("listening", "error") else TILT.get(self.emotion, 0.0)
        if self.state == "thinking":
            tilt = 4.0
        self.tilt += (tilt - self.tilt) * (1 - math.exp(-4.0 * dt))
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
        hy += FIGURE_Y
        self._put(img, self.back, hx * 0.5, FIGURE_Y + (hy - FIGURE_Y) * 0.5)
        self._put(img, self.body, 0, FIGURE_Y + 1 + breathe)
        step = round((self.tilt + 0.9 * math.sin(self.t * 0.55)) / TILT_STEP)
        self._features(img, hx, hy, step)
        self._effects(Ink(img, hx, hy, step * TILT_STEP))
        return self._finish(img)

    def _finish(self, img: Image.Image) -> Image.Image:
        img = img.reduce(SS)
        out = Image.new("RGB", img.size, self.bg_rgb)
        out.paste(img, mask=self.edge)
        return out if out.size == (self.width, self.height) else out.resize((self.width, self.height))

    # -- face ----------------------------------------------------------------------
    def _features(self, img, hx, hy, step) -> None:
        e, c = self.cur, self.palette
        head_layer, front, glasses = self._turned(step)
        tilt = step * TILT_STEP
        self._put(img, head_layer, hx, hy)
        ink = Ink(img, hx + e.look_x * 1.5, hy + e.look_y * 1.2, tilt)
        if e.puff > 0.05:   # puffed cheeks push the jaw line out
            head = Ink(img, hx, hy, tilt)
            half = _spline([(-59, 150), (-57 - 3 * e.puff, 176), (-48 - 9 * e.puff, 200), (-27 - 5 * e.puff, 219), (0, 229)])
            low = half + _mirror(half)[::-1]
            head.poly(low, c["skin"])
            head.taper(low[2:-2:4], c["skin_line"], 2.0)
        if e.blush > 0.03:
            a = min(1.0, e.blush)
            for s in (-1, 1):
                for k in range(5):
                    ink.oval(s * 40, 190, 17 - k * 2.6, 8.5 - k * 1.3, c["blush"] + (int(34 * a),))
                if e.blush > 0.35:
                    for k in range(3):
                        x = s * 40 + (k - 1) * 7
                        ink.line([(x + 2, 186), (x - 2, 193)], c["blush"] + (int(230 * a),), 1.6)
        ink.taper([(-1.2, 186), (0.6, 189.5), (-0.8, 191)], c["skin_line"], 1.5)
        for s in (-1, 1):
            self._eye(ink, s)
        self._mouth(ink)
        self._put(img, front, hx, hy)
        if "gloom" in self._extras:
            p = min(1.0, self.extras_age / 0.35)
            for i in range(7):
                x = -54 + i * 18
                Ink(img, hx, hy, tilt).line([(x, 104), (x, 104 + (32 + 9 * (i % 2)) * p)], (70, 80, 100, 150), 2.0)
        for s in (-1, 1):   # lashes and brows show over the fringe
            self._lashes(ink, s)
        self._put(img, glasses, hx + e.look_x * 0.8, hy)
        for s in (-1, 1):
            self._brow(ink, s)

    def _eye(self, ink: Ink, s: int) -> None:
        e, c = self.cur, self.palette
        x0, y0 = s * EYE_X, EYE_Y
        self.lids.pop(s, None)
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
        n = 20
        for i in range(n + 1):
            u = -1 + 2 * i / n
            out = s * u                                   # -1 at the nose, +1 outside
            peak = out + 0.12 * (1 - out * out)           # the lid is highest a little towards the nose
            yt = 2.5 - 1.0 * out - 22.5 * min(e.eye_open, 1.25) * (1 - abs(peak) ** 2.5)
            yb = 2.5 - 1.0 * out + 14.5 * (1 - abs(out - 0.1 * (1 - out * out)) ** 2.6)
            d = max(0.0, min(1.0, max(drop * 0.95 - e.lid_tilt * 0.38 * out, shut)))
            yt2 = yt + (yb - yt) * d
            top.append((x0 + u * 20, y0 + yt2))
            bot.append((x0 + u * 20, y0 + max(yt2, yb + (yt2 - yb) * smile)))
        gap = max(b[1] - t[1] for t, b in zip(top, bot))
        if gap > 3:
            self._iris(ink, x0, y0, s, top, bot)
            low = bot[n // 2 - 3:-1] if s > 0 else bot[1:n // 2 + 4]
            ink.taper(low[::2], c["lash"], 1.5)
        self.lids[s] = (top, gap, smile)

    def _lashes(self, ink: Ink, s: int) -> None:
        if s not in self.lids:
            return
        c, (top, gap, smile) = self.palette, self.lids[s]
        lid = top if s > 0 else top[::-1]                 # from the nose outwards
        # one brush stroke: thin at the nose, heavy outside, flicking up at the end
        n, up, down = len(lid) - 1, [], []
        heavy = 4.8 if gap > 3 else 4.4
        for i, (x, y) in enumerate(lid):
            t = i / n
            k = heavy * (0.22 + 0.78 * t ** 0.8) if gap > 3 else heavy * (0.35 + 0.65 * math.sin(math.pi * min(1, 0.15 + t)))
            up.append((x, y - k * 0.75))
            down.append((x, y + k * 0.25))
        ox, oy = lid[-1]
        lift = 3.2 * (1 - 0.7 * min(1.0, smile))
        ink.poly(up + [(ox + s * 4.5, oy - 2.5 - lift)] + down[::-1], c["lash"])
        if smile < 0.9:
            mx, my = lid[-4]
            ink.taper([(mx, my - 2), (mx + s * 5, my - 3 - lift * 0.5), (mx + s * 8.5, my - 6 - lift)], c["lash"], 2.2)
            if gap > 12:  # crease above the lid
                ink.taper([(x, y - 6.2) for x, y in lid[6:-3:3]], c["skin_line"], 1.0)

    def _iris(self, ink: Ink, x0, y0, s, top, bot) -> None:
        e, c = self.cur, self.palette
        img = ink.img
        (ax, ay), (bx, by) = ink.pt(x0 - 27, y0 - 32), ink.pt(x0 + 27, y0 + 25)
        box = (int(ax), int(ay), int(bx), int(by))
        tile = Image.new("RGB", (box[2] - box[0], box[3] - box[1]), c["white"])
        mask = Image.new("L", tile.size)
        # Ink on the tile: shift so that the same design coordinates land inside it
        dx, dy = ink.dx - box[0] / SS, ink.dy - box[1] / SS
        k = Ink(tile, dx, dy, ink.tilt)
        Ink(mask, dx, dy, ink.tilt).poly(top + bot[::-1], 255)
        k.poly(top + [(x, y + 6) for x, y in top[::-1]], c["white_shade"])
        idle = self.look if self.state == "idle" else (0.0, 0.0)
        lx = max(-1.0, min(1.0, e.look_x + idle[0]))
        ly = max(-1.0, min(1.0, e.look_y + idle[1]))
        x, y = x0 + lx * 5.0 - s * 0.6, y0 - 1.5 + ly * 4.0
        small = 0.82 if e.eye_open > 1.22 and "star_eyes" not in self._extras else 1.0
        rx, ry = 13.2 * small, 17.0 * small
        if "heart_eyes" in self._extras:
            _heart(k, x, y + 1, 13.5 * (1 + 0.07 * math.sin(self.t * 7)), (255, 70, 128) if c is ANIME else c["tear_hi"])
            k.oval(x - 5, y - 5, 2.4, 2.8, (255, 225, 236) if c is ANIME else c["pupil"])
        else:
            k.oval(x, y, rx, ry, c["iris"])
            for i in range(9):   # dark under the lid, glowing at the bottom
                f = i / 8
                k.oval(x, y + ry * (0.10 + 0.40 * f), rx * (0.90 - 0.36 * f), ry * (0.84 - 0.46 * f),
                       _mix(c["iris"], c["iris_mid"], f * 2) if f < 0.5 else _mix(c["iris_mid"], c["iris_low"], f * 2 - 1))
            for a in range(-3, 4):   # fine rays
                g = math.radians(90 + a * 21)
                k.line([(x + math.cos(g) * rx * 0.5, y + math.sin(g) * ry * 0.5),
                        (x + math.cos(g) * rx * 0.84, y + math.sin(g) * ry * 0.84)], c["iris"] + (70,), 0.9)
            k.oval(x, y, rx, ry, None, c["lash"], 1.2)
            if "star_eyes" in self._extras:
                if c is not ANIME:
                    k.oval(x, y, rx * 0.95, ry * 0.95, c["pupil"])
                _star(k, x, y, 9.5 * (1 + 0.1 * math.sin(self.t * 6)), (255, 236, 140))
            else:
                k.oval(x, y - 0.5, rx * 0.40, ry * 0.46, c["pupil"])
            k.poly([(px, py + 5) for px, py in top] + top[::-1], c["pupil"] + (90,))   # shadow of the lid
            k.oval(x - 4.6 * small, y - 6.5 * small, 3.8, 4.6, (255, 255, 255))
            k.oval(x + 4.2 * small, y + 6 * small, 1.7, 2.0, (255, 255, 255, 210))
            if "tears" in self._extras or "tear" in self._extras or self.emotion == "scared":
                k.oval(x + 1, y + 8, 6, 2.6, (255, 255, 255, 150))
        img.paste(tile, box[:2], mask)

    def _brow(self, ink: Ink, s: int) -> None:
        e, c = self.cur, self.palette
        x0 = s * EYE_X
        y = BROW_Y - e.brow_y * 7 - e.brow_asym * s * 5
        iy, oy = y + e.brow_tilt * 6.5, y - e.brow_tilt * 3.5 + 1.5
        ink.taper([(x0 - s * 14, iy), (x0 - s * 2, (iy + oy) / 2 - 3), (x0 + s * 15, oy)], c["brow"], 2.7)

    def _mouth(self, ink: Ink) -> None:
        e, c = self.cur, self.palette
        open_, width = e.mouth_open, e.mouth_width
        if self.state == "speaking":
            open_ = max(open_ * 0.5, self.talk * 0.75)
            width *= 1 - 0.15 * self.talk
        w, depth, n = 12.5 * width, 7.5 * e.mouth_curve, 18
        top, bot = [], []
        for i in range(n + 1):
            u = -1 + 2 * i / n
            y = (MOUTH_Y + depth * (0.5 - u * u) + e.mouth_wavy * 2.0 * math.sin(u * 3 * math.pi)
                 - 4 * e.mouth_skew * u)
            top.append((u * w, y))
            bot.append((u * w, y + open_ * 14 * (1 - u * u) ** 0.7))
        if open_ < 0.06:
            ink.taper(top[::2], c["lash"], 2.0)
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
        ink.poly(top + bot[::-1], None, c["lash"], 1.4)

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
