"""Renderer registry: config `avatar.renderer` picks one by name."""
from __future__ import annotations

from .base import Renderer
from .face import FaceRenderer
from .sprites import SpriteRenderer

try:  # these two need Pillow
    from .anime import AnimeRenderer, RedlineRenderer
except ImportError:  # pragma: no cover - depends on install
    AnimeRenderer = RedlineRenderer = None

RENDERERS: dict[str, type[Renderer] | None] = {
    "anime": AnimeRenderer, "redline": RedlineRenderer, "face": FaceRenderer, "sprites": SpriteRenderer}
STYLES = ("anime", "redline")  # what the style button and F2 switch between


def make_renderer(name: str, master, width: int, height: int, **options) -> Renderer:
    try:
        cls = RENDERERS[name]
    except KeyError:
        raise ValueError(f"unknown renderer {name!r}; choose from {sorted(RENDERERS)}") from None
    if cls is None:
        raise RuntimeError(f"the {name} style needs Pillow: pip install -r requirements.txt")
    return cls(master, width, height, **options)


__all__ = ["Renderer", "FaceRenderer", "SpriteRenderer", "RENDERERS", "STYLES", "make_renderer"]
