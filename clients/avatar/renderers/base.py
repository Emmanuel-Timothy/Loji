"""Renderer interface. The app only talks to this, so the drawn face can be
swapped for a sprite sheet (or a 3D/Live2D bridge later) without touching
chat or state logic."""
from __future__ import annotations

import tkinter as tk
from abc import ABC, abstractmethod


class Renderer(ABC):
    """Owns one Tk widget and draws Loji in it.

    The app calls set_emotion / set_state / set_talk_level whenever things
    change and tick(dt) about 30 times a second. Renderers handle their own
    transitions, blinking and idle motion.
    """

    name = "base"

    def __init__(self, master: tk.Misc, width: int, height: int, bg: str = "#1e1e1e"):
        self.width, self.height, self.bg = width, height, bg
        self.emotion, self.state, self.talk = "neutral", "idle", 0.0

    @property
    @abstractmethod
    def widget(self) -> tk.Widget: ...

    def set_emotion(self, emotion: str) -> None:
        self.emotion = emotion

    def set_state(self, state: str) -> None:
        self.state = state

    def set_talk_level(self, level: float) -> None:
        """Mouth openness while speaking, 0..1."""
        self.talk = max(0.0, min(1.0, level))

    @abstractmethod
    def tick(self, dt: float) -> None: ...
