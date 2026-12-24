"""Procedurally drawn face on a Tk canvas (no image files needed).

Every frame the face parameters ease toward the target expression, so all
emotion changes are smooth. Adds blinking, breathing bob, a halo ring that
shows state (pulse = listening, spinning arc = thinking, flicker = speaking)
and small extras (sparkles, sweat drop, zzz, ...).
"""
from __future__ import annotations

import math
import random
import tkinter as tk

from ..expressions import EXPRESSIONS, Expression, approach, resolve
from .base import Renderer

SKIN = (250, 238, 230)
SKIN_EDGE = (176, 150, 140)
EYE = (44, 32, 48)
BROW = (70, 46, 34)
MOUTH = (110, 36, 46)
BLUSH = (246, 150, 160)
TEETH = (255, 252, 248)
HEART = "#ff4d86"
EYE_SHAPES = ("x_eyes", "squint_eyes", "rest_eyes", "heart_eyes", "star_eyes")


def _hex(c) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in c)


def _mix(a, b, t: float):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _bg_rgb(widget: tk.Misc, color: str):
    r, g, b = widget.winfo_rgb(color)
    return (r / 257, g / 257, b / 257)


class FaceRenderer(Renderer):
    name = "face"
    EASE = 9.0  # higher = snappier transitions

    def __init__(self, master, width: int, height: int, bg: str = "#1e1e1e", **_):
        super().__init__(master, width, height, bg)
        self.canvas = tk.Canvas(master, width=width, height=height, bg=bg, highlightthickness=0)
        self.bg_rgb = _bg_rgb(self.canvas, bg)
        self.cur: Expression = EXPRESSIONS["neutral"]
        self.t = 0.0
        self.bob_phase = 0.0
        self.extras_age = 0.0
        self._extras: tuple[str, ...] = ()
        self.next_blink = random.uniform(2.0, 5.0)
        self.blink_t = -1.0
        self.ring_angle = 0.0

    @property
    def widget(self) -> tk.Widget:
        return self.canvas

    # -- animation ---------------------------------------------------------
    def tick(self, dt: float) -> None:
        dt = max(0.0, min(dt, 0.1))
        self.t += dt
        target = resolve(self.emotion, self.state)
        self.cur = approach(self.cur, target, 1 - math.exp(-self.EASE * dt))
        if self.cur.extras != self._extras:
            self._extras, self.extras_age = self.cur.extras, 0.0
        self.extras_age += dt
        self.bob_phase += dt * 1.8 * self.cur.bob_speed
        self.ring_angle = (self.ring_angle - dt * 240) % 360
        self._update_blink(dt)
        self.draw()

    def _update_blink(self, dt: float) -> None:
        if self.blink_t >= 0:
            self.blink_t += dt
            if self.blink_t > 0.16:
                self.blink_t = -1.0
                slow = self.emotion == "sleepy"
                self.next_blink = random.uniform(3.0, 7.0) if slow else random.uniform(2.0, 5.5)
                if random.random() < 0.15 and not slow:  # occasional double blink
                    self.next_blink = 0.18
        else:
            self.next_blink -= dt
            if self.next_blink <= 0 and self.state != "error":
                self.blink_t = 0.0

    def _blink_factor(self) -> float:
        if self.blink_t < 0:
            return 1.0
        return 1.0 - math.sin(math.pi * min(self.blink_t / 0.16, 1.0))

    # -- drawing -----------------------------------------------------------
    def draw(self) -> None:
        c, e = self.canvas, self.cur
        c.delete("all")
        w, h = self.width, self.height
        s = min(w, h) / 380.0
        R = 128 * s
        cx = w / 2
        cy = h / 2 + 6 * s + math.sin(self.bob_phase) * 3.0 * s * e.bob_amp
        if self.emotion == "sleepy" and self.state == "idle":
            cy += 5 * s
        self._ring(cx, cy, R, s)
        c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=_hex(SKIN), outline=_hex(SKIN_EDGE),
                      width=3 * s)
        if e.puff > 0.03:  # puffed cheeks: a small arc beside the mouth
            for side in (-1, 1):
                bx, by, r = cx + side * 52 * s, cy + 54 * s, 17 * s * e.puff
                c.create_arc(bx - r, by - r, bx + r, by + r, start=-60 if side > 0 else 120, extent=120,
                             style=tk.ARC, outline=_hex(SKIN_EDGE), width=3 * s)
        if "gloom" in self._extras:
            self._gloom(cx, cy, R, s)
        if e.blush > 0.03:
            col = _hex(_mix(SKIN, BLUSH, min(e.blush, 1.0) * 0.85))
            for side in (-1, 1):
                bx, by = cx + side * 66 * s, cy + 30 * s
                c.create_oval(bx - 21 * s, by - 9 * s, bx + 21 * s, by + 9 * s, fill=col, outline="")
        for side in (-1, 1):
            self._eye(cx + side * 48 * s, cy - 8 * s, side, s)
            self._brow(cx + side * 48 * s, cy - 8 * s, side, s)
        self._mouth(cx, cy + 52 * s, s)
        self._extras_draw(cx, cy, R, s)

    def _ring(self, cx, cy, R, s) -> None:
        c, e = self.canvas, self.cur
        ring = e.ring
        r = R + 14 * s
        width = 4 * s
        bright = 1.0
        if self.state == "listening":
            width += 2.5 * s * (1 + math.sin(self.t * 6))
        elif self.state == "speaking":
            bright = 0.65 + 0.35 * self.talk
        glow = _mix(self.bg_rgb, ring, 0.28)
        c.create_oval(cx - r - 5 * s, cy - r - 5 * s, cx + r + 5 * s, cy + r + 5 * s,
                      outline=_hex(glow), width=8 * s)
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=_hex(_mix(self.bg_rgb, ring, bright)),
                      width=width)
        if self.state == "thinking":
            hi = _mix(ring, (255, 255, 255), 0.6)
            for k in range(2):
                c.create_arc(cx - r, cy - r, cx + r, cy + r, start=self.ring_angle + k * 180,
                             extent=55, style=tk.ARC, outline=_hex(hi), width=width + 2 * s)

    def _eye(self, ex, ey, side, s) -> None:
        c, e = self.canvas, self.cur
        ex += e.look_x * 7 * s
        ey += e.look_y * 6 * s
        shape = next((x for x in self._extras if x in EYE_SHAPES), None)
        if shape and self.extras_age > 0.1:
            self._eye_shape(shape, ex, ey, side, s)
            return
        ew = 17 * s
        eh = 24 * s * e.eye_open * self._blink_factor()
        smile = e.eye_smile
        if side == 1 and e.wink > 0:
            eh *= 1 - 0.85 * e.wink
            smile = max(smile, e.wink)
        n = 14
        top, bot = [], []
        for i in range(n + 1):
            x = -1 + 2 * i / n
            sx = math.sqrt(max(0.0, 1 - x * x))
            inner = -side * x  # +1 toward the nose
            drop = max(0.0, min(1.0, e.lid_drop + e.lid_tilt * 0.35 * inner))
            yt = max(-eh * sx, -eh + 2 * eh * drop)
            yb = eh * sx * (1 - 1.75 * smile)
            yb = max(yb, yt + 3.2 * s * (0.4 + 0.6 * sx))
            top.append((ex + x * ew, ey + yt))
            bot.append((ex + x * ew, ey + yb))
        pts = [v for p in top + bot[::-1] for v in p]
        c.create_polygon(pts, fill=_hex(EYE), outline=_hex(EYE), width=1.5 * s, smooth=True)
        open_h = bot[n // 2][1] - top[n // 2][1]
        if open_h > 12 * s and smile < 0.5:
            hx, hy = ex - 5 * s + e.look_x * 3 * s, top[n // 2][1] + open_h * 0.3
            c.create_oval(hx - 4.5 * s, hy - 4.5 * s, hx + 4.5 * s, hy + 4.5 * s, fill="#ffffff",
                          outline="")
            c.create_oval(hx + 6 * s, hy + 9 * s, hx + 8.5 * s, hy + 11.5 * s, fill="#d8d8e8",
                          outline="")

    def _brow(self, ex, ey, side, s) -> None:
        e = self.cur
        base = ey - 40 * s - e.brow_y * 10 * s - e.brow_asym * side * 6 * s
        ix, ox = ex - side * 17 * s, ex + side * 17 * s
        iy = base + e.brow_tilt * 8 * s
        oy = base - e.brow_tilt * 4 * s
        mx, my = (ix + ox) / 2, (iy + oy) / 2 - 4 * s
        self.canvas.create_line(ix, iy, mx, my, ox, oy, fill=_hex(BROW), width=5 * s,
                                smooth=True, capstyle=tk.ROUND)

    def _mouth(self, mx, my, s) -> None:
        c, e = self.canvas, self.cur
        width = e.mouth_width
        open_ = e.mouth_open
        if self.state == "speaking":
            open_ = max(open_, self.talk * 0.6)
            width *= 1 - 0.15 * self.talk
        w = 25 * s * width
        depth = 15 * s * e.mouth_curve
        skew = 7 * s * e.mouth_skew
        n = 16
        top, bot = [], []
        for i in range(n + 1):
            u = -1 + 2 * i / n
            y = my + depth * (0.5 - u * u) + e.mouth_wavy * 3.5 * s * math.sin(u * 3 * math.pi) - skew * u
            top.append((mx + u * w, y))
            bot.append((mx + u * w, y + open_ * 22 * s * (1 - u * u) ** 0.8))
        if open_ < 0.05:
            c.create_line([v for p in top for v in p], fill=_hex(BROW), width=4 * s, smooth=True,
                          capstyle=tk.ROUND)
            return
        pts = [v for p in top + bot[::-1] for v in p]
        c.create_polygon(pts, fill=_hex(MOUTH), outline=_hex(BROW), width=3 * s, smooth=True)
        if e.mouth_teeth > 0.03:
            f = min(1.0, e.mouth_teeth)
            low = [(x, y + (bot[i][1] - y) * f) for i, (x, y) in enumerate(top)]
            c.create_polygon([v for p in top + low[::-1] for v in p], fill=_hex(TEETH),
                             outline=_hex(BROW), width=3 * s, smooth=True)
            if f > 0.8:  # clenched: a line between the rows and a few gaps
                mid = [(x, y + (bot[i][1] - y) * 0.5) for i, (x, y) in enumerate(top)]
                c.create_line([v for p in mid[1:-1] for v in p], fill=_hex(BROW), width=1.8 * s,
                              smooth=True)
                for i in (4, 6, 8, 10, 12):
                    c.create_line(*top[i], *low[i], fill=_hex(BROW), width=1.5 * s)

    def _extras_draw(self, cx, cy, R, s) -> None:
        c, e, t = self.canvas, self.cur, self.t
        p = min(1.0, self.extras_age / 0.25)  # grow-in
        if p <= 0.05:
            return
        col = _hex(_mix(e.ring, (255, 255, 255), 0.25))
        font = ("Segoe UI", int(30 * s * p), "bold")
        for name in self._extras:
            if name == "sparkle":
                for (dx, dy, ph) in ((1.0, -0.75, 0), (-1.08, -0.45, 1.7), (0.85, 0.75, 3.1)):
                    k = (7 + 4 * math.sin(t * 5 + ph)) * s * p
                    x, y = cx + dx * R, cy + dy * R
                    c.create_polygon(x, y - 2 * k, x + k * 0.4, y - k * 0.4, x + 2 * k, y,
                                     x + k * 0.4, y + k * 0.4, x, y + 2 * k, x - k * 0.4, y + k * 0.4,
                                     x - 2 * k, y, x - k * 0.4, y - k * 0.4, fill="#ffe680", outline="")
            elif name in ("question", "exclaim"):
                ch = "?" if name == "question" else "!"
                c.create_text(cx + R * 0.95, cy - R * 0.85 + math.sin(t * 3) * 4 * s, text=ch,
                              fill=col, font=font)
            elif name == "dots":
                for i in range(3):
                    on = int(t * 3) % 4 > i
                    x, y = cx + R * (0.62 + i * 0.2), cy - R * (0.95 + i * 0.12)
                    r = (4 + i * 1.5) * s * p
                    c.create_oval(x - r, y - r, x + r, y + r, fill=col if on else _hex(
                        _mix(self.bg_rgb, e.ring, 0.35)), outline="")
            elif name == "sweat":
                y = cy - R * 0.55 + (t * 10 % 14) * s
                self._drop(cx + R * 0.78, y, 7 * s * p, "#8fd3ff")
            elif name == "tear":
                k = (t * 0.8) % 1.0
                self._drop(cx - 58 * s, cy + 24 * s + k * 36 * s, 5 * s * p * (1 - k * 0.5), "#8fd3ff")
            elif name == "tears":
                for side in (-1, 1):
                    x, y0, y1 = cx + side * 54 * s, cy + 12 * s, cy + (12 + 74 * p) * s
                    wob = [(x + side * k * 2.2 * s + math.sin(t * 9 + k * 1.3) * 1.2 * s,
                            y0 + (y1 - y0) * k / 6) for k in range(7)]
                    c.create_line([v for q in wob for v in q], fill="#8fd3ff", width=11 * s,
                                  smooth=True, capstyle=tk.ROUND)
                    c.create_line([v for q in wob for v in q], fill="#d3efff", width=3.5 * s,
                                  smooth=True, capstyle=tk.ROUND)
                    k = (t * 1.3 + (side > 0) * 0.5) % 1.0
                    self._drop(x + side * (14 + 16 * k) * s, y1 + (20 * k - 8) * s,
                               5 * s * (1 - 0.6 * k), "#8fd3ff")
            elif name == "hearts":
                for i, (dx, size) in enumerate(((-1.12, 9), (1.02, 12), (1.22, 7))):
                    k = (t * 0.45 + i * 0.37) % 1.0
                    x = cx + dx * R + math.sin(t * 2 + i * 2) * 5 * s
                    grow = min(1.0, k * 4) * p
                    self._heart(x, cy + R * (0.15 - 1.05 * k), size * s * grow,
                                _hex(_mix((255, 77, 134), self.bg_rgb, max(0.0, k * 1.6 - 0.6))))
            elif name == "steam":
                for side in (-1, 1):
                    for i in range(2):
                        k = (t * 0.9 + i * 0.5) % 1.0
                        x = cx + side * (R + (14 + 26 * k) * s)
                        y, r = cy - R * 0.5 - 20 * k * s, (4 + 8 * k) * s * p
                        c.create_oval(x - r, y - r, x + r, y + r, outline="",
                                      fill=_hex(_mix((225, 225, 235), self.bg_rgb, k)))
            elif name == "flames":
                for dx, dy, size, ph in ((-1.0, -0.62, 15, 0), (1.0, -0.62, 15, 2.1),
                                         (-1.17, -0.2, 10, 1.1), (1.17, -0.2, 10, 3.3)):
                    self._flame(cx + dx * R, cy + dy * R, size * s * p, t * 9 + ph)
            elif name == "sigh":
                k = (t * 0.45) % 1.0
                x, y = cx + (34 + 46 * k) * s, cy + (66 + 10 * k) * s
                col_s = _hex(_mix((190, 214, 220), SKIN, k))
                for ox, oy, r in ((0, 0, 7), (9, -4, 6), (10, 5, 5)):
                    r *= s * p * (0.7 + 0.5 * k)
                    c.create_oval(x + ox * s - r, y + oy * s - r, x + ox * s + r, y + oy * s + r,
                                  fill=col_s, outline="")
            elif name == "vein":
                x, y, k = cx + R * 0.62, cy - R * 0.62, 9 * s * p * (1 + 0.08 * math.sin(t * 8))
                for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                    c.create_line(x + a * k * 0.3, y + b * k, x + a * k, y + b * k * 0.3,
                                  fill="#ff5a4a", width=3 * s, smooth=True, capstyle=tk.ROUND)
            elif name == "zzz":
                for i, size in enumerate((14, 18, 23)):
                    k = (t * 0.5 + i / 3) % 1.0
                    c.create_text(cx + R * (0.7 + k * 0.5), cy - R * (0.5 + k * 0.7), text="z",
                                  fill=_hex(_mix(e.ring, self.bg_rgb, k)),
                                  font=("Segoe UI", int(size * s * p), "bold"))

    def _gloom(self, cx, cy, R, s) -> None:
        """Shaded forehead with vertical lines, the classic sulking shadow."""
        c = self.canvas
        p = min(1.0, self.extras_age / 0.35)
        shade = _mix(SKIN, (128, 150, 150), 0.55 * p)
        r = R - 2 * s
        c.create_arc(cx - r, cy - r, cx + r, cy + r, start=38, extent=104, style=tk.CHORD,
                     fill=_hex(_mix(SKIN, shade, 0.45)), outline="")
        for i in range(-3, 4):
            x = cx + i * 15 * s
            top = cy - math.sqrt(max(0.0, (R - 6 * s) ** 2 - (x - cx) ** 2))
            c.create_line(x, top, x, top + (26 + 7 * (i % 2)) * s * p, fill=_hex(shade), width=2.5 * s)

    def _eye_shape(self, shape, ex, ey, side, s) -> None:
        c = self.canvas
        line = {"fill": _hex(EYE), "width": 5 * s, "capstyle": tk.ROUND, "joinstyle": tk.ROUND}
        k = 13 * s
        if shape == "x_eyes":
            for a, b in ((-1, -1), (-1, 1)):
                c.create_line(ex + a * k, ey + b * k, ex - a * k, ey - b * k, **line)
        elif shape == "squint_eyes":  # > <
            c.create_line(ex + side * k, ey - 11 * s, ex - side * k, ey, ex + side * k, ey + 11 * s,
                          **line)
        elif shape == "rest_eyes":    # closed, curving down
            c.create_line(ex - 17 * s, ey, ex - 9 * s, ey + 9 * s, ex + 9 * s, ey + 9 * s,
                          ex + 17 * s, ey, smooth=True, **line)
        elif shape == "heart_eyes":
            self._heart(ex, ey, 21 * s * (1 + 0.08 * math.sin(self.t * 7)), HEART)
            c.create_oval(ex - 12 * s, ey - 11 * s, ex - 5 * s, ey - 4 * s, fill="#ffd3e2", outline="")
        elif shape == "star_eyes":
            squash = max(0.15, self._blink_factor())
            c.create_oval(ex - 19 * s, ey - 25 * s * squash, ex + 19 * s, ey + 25 * s * squash,
                          fill=_hex(EYE), outline="")
            r = 14 * s * (1 + 0.1 * math.sin(self.t * 6))
            pts = []
            for i in range(10):
                a, q = math.pi * i / 5 - math.pi / 2, r if i % 2 == 0 else r * 0.45
                pts += [ex + math.cos(a) * q, ey + math.sin(a) * q * squash]
            c.create_polygon(pts, fill="#ffe680", outline="")

    def _heart(self, x, y, r, color) -> None:
        pts = []
        for i in range(24):
            a = 2 * math.pi * i / 24
            pts += [x + r * math.sin(a) ** 3,
                    y - r / 16 * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a)
                                  - math.cos(4 * a))]
        self.canvas.create_polygon(pts, fill=color, outline="")

    def _flame(self, x, y, r, phase) -> None:
        sway, tall = math.sin(phase) * 0.35 * r, r * (2.1 + 0.3 * math.sin(phase * 1.7))
        for k, color in ((1.0, "#ff7a1f"), (0.55, "#ffd95a")):
            self.canvas.create_polygon(
                x + sway, y - tall * k, x + 0.55 * r * k, y - 0.75 * r * k, x + r * k, y + 0.1 * r,
                x + 0.6 * r * k, y + 0.8 * r, x - 0.6 * r * k, y + 0.8 * r, x - r * k, y + 0.1 * r,
                x - 0.5 * r * k, y - 0.6 * r * k, fill=color, outline="", smooth=True)

    def _drop(self, x, y, r, color) -> None:
        self.canvas.create_polygon(x, y - 2.2 * r, x + r, y - 0.2 * r, x + r * 0.9, y + 0.6 * r,
                                   x, y + r, x - r * 0.9, y + 0.6 * r, x - r, y - 0.2 * r,
                                   fill=color, outline="", smooth=True)
