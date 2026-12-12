"""Renderer registry: config `avatar.renderer` picks one by name."""
from __future__ import annotations

from .base import Renderer
from .face import FaceRenderer
from .sprites import SpriteRenderer

RENDERERS: dict[str, type[Renderer]] = {"face": FaceRenderer, "sprites": SpriteRenderer}


def make_renderer(name: str, master, width: int, height: int, **options) -> Renderer:
    try:
        cls = RENDERERS[name]
    except KeyError:
        raise ValueError(f"unknown renderer {name!r}; choose from {sorted(RENDERERS)}") from None
    return cls(master, width, height, **options)


__all__ = ["Renderer", "FaceRenderer", "SpriteRenderer", "RENDERERS", "make_renderer"]
