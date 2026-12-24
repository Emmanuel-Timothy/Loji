"""Image-based renderer: one picture per emotion, for drawn or rendered art.

Folder layout (PNG or GIF), only neutral.png is required:

    neutral.png            happy.png   sad.png   warm.png ...   (any emotion name)
    neutral_talk.png       mouth-open frame used while speaking (per emotion, optional)
    neutral_blink.png      eyes-closed frame (per emotion, optional)
    listening.png  thinking.png  error.png     state frames (optional)

Missing emotions fall back to a related one, then to neutral. With Pillow
installed, images are scaled to fit and emotion changes cross-fade; without
it, frames swap instantly (Tk loads PNG natively).
"""
from __future__ import annotations

import math
import random
import tkinter as tk
from pathlib import Path

from .base import Renderer

try:  # optional: smooth cross-fades and scaling
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover - depends on install
    Image = ImageTk = None

FALLBACK = {
    "excited": "happy", "warm": "happy", "playful": "happy", "curious": "thinking",
    "confused": "thinking", "concerned": "sad", "scared": "surprised", "annoyed": "neutral",
    "flustered": "shy", "shy": "warm", "sleepy": "bored", "bored": "neutral", "thinking": "neutral",
    "love": "warm", "jealous": "annoyed", "pouty": "annoyed", "smug": "playful", "proud": "happy",
    "laughing": "excited", "crying": "sad", "angry": "annoyed", "amazed": "surprised",
    "determined": "excited", "skeptical": "bored", "relieved": "warm", "nervous": "concerned",
}
FADE_SECONDS = 0.2


class SpriteRenderer(Renderer):
    name = "sprites"

    def __init__(self, master, width: int, height: int, bg: str = "#1e1e1e",
                 sprite_dir: str | Path = "", use_pillow: bool = True, **_):
        super().__init__(master, width, height, bg)
        self.dir = Path(sprite_dir)
        self.files = {p.stem.lower(): p for p in sorted(self.dir.glob("*"))
                      if p.suffix.lower() in (".png", ".gif")} if self.dir.is_dir() else {}
        if "neutral" not in self.files:
            raise FileNotFoundError(f"sprite folder needs at least neutral.png: {self.dir.resolve()}")
        self.pil = use_pillow and Image is not None
        self.canvas = tk.Canvas(master, width=width, height=height, bg=bg, highlightthickness=0)
        self.item = self.canvas.create_image(width / 2, height / 2)
        self._cache: dict[str, object] = {}
        self._photo = None
        self.shown = ""
        self.fade_from = ""
        self.fade_t = 1.0
        self.t = 0.0
        self.next_blink = random.uniform(2.0, 5.0)
        self.blink_t = -1.0

    @property
    def widget(self) -> tk.Widget:
        return self.canvas

    # -- frame choice --------------------------------------------------------
    def base_key(self) -> str:
        if self.state in ("listening", "thinking", "error") and self.state in self.files:
            return self.state
        key = self.emotion if self.state != "thinking" else "thinking"
        seen = set()
        while key not in self.files and key not in seen:
            seen.add(key)
            key = FALLBACK.get(key, "neutral")
        return key if key in self.files else "neutral"

    def frame_key(self) -> str:
        key = self.base_key()
        if self.state == "speaking" and self.talk > 0.45 and f"{key}_talk" in self.files:
            return f"{key}_talk"
        if self.blink_t >= 0 and f"{key}_blink" in self.files:
            return f"{key}_blink"
        return key

    # -- image loading -------------------------------------------------------
    def _load(self, key: str):
        if key not in self._cache:
            path = self.files[key]
            if self.pil:
                img = Image.open(path).convert("RGBA")
                img.thumbnail((self.width, self.height))
                self._cache[key] = img
            else:
                self._cache[key] = tk.PhotoImage(master=self.canvas, file=str(path))
        return self._cache[key]

    def _show(self, key: str, alpha: float) -> None:
        img = self._load(key)
        if self.pil:
            if alpha < 1.0 and self.fade_from:
                a, b = self._load(self.fade_from), img
                if a.size != b.size:
                    a = a.resize(b.size)
                img = Image.blend(a, b, alpha)
            self._photo = ImageTk.PhotoImage(img, master=self.canvas)
        else:
            self._photo = img
        self.canvas.itemconfigure(self.item, image=self._photo)

    # -- animation -----------------------------------------------------------
    def tick(self, dt: float) -> None:
        dt = max(0.0, min(dt, 0.1))
        self.t += dt
        self._blink(dt)
        key = self.frame_key()
        base_changed = key.split("_")[0] != self.shown.split("_")[0]
        if key != self.shown:
            # fade between emotions; talk/blink frames swap instantly
            self.fade_from = self.shown if (base_changed and self.shown and self.pil) else ""
            self.fade_t = 0.0 if self.fade_from else 1.0
            self.shown = key
            self._show(key, self.fade_t)
        elif self.fade_t < 1.0:
            self.fade_t = min(1.0, self.fade_t + dt / FADE_SECONDS)
            self._show(key, self.fade_t)
        bob = math.sin(self.t * 1.8) * 3
        self.canvas.coords(self.item, self.width / 2, self.height / 2 + bob)

    def _blink(self, dt: float) -> None:
        if self.blink_t >= 0:
            self.blink_t += dt
            if self.blink_t > 0.14:
                self.blink_t, self.next_blink = -1.0, random.uniform(2.0, 5.5)
        else:
            self.next_blink -= dt
            if self.next_blink <= 0:
                self.blink_t = 0.0
