"""Loji's voice: speaking and listening, offline, on the CPU.

Only the core loads the speech models (engine.py). Clients ask it over HTTP, so
the chat window and Telegram share one copy in memory.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def read_voice_switch(path: Path) -> bool:
    """Does the chat window read replies out loud? On until switched off."""
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("speak") is not False
    except (OSError, ValueError, AttributeError):
        return True


def write_voice_switch(path: Path, on: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"speak": bool(on)}), encoding="utf-8")
    os.replace(tmp, path)
