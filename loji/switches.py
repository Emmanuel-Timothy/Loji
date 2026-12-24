"""On/off switches that apply right away, without restarting the core.

Stored next to the database (data/switches.json, git-ignored). The control
window writes the file, the core reads it on every message.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def _path(db_path: Path) -> Path:
    return Path(db_path).parent / "switches.json"


def read_tools_switch(db_path: Path) -> bool | None:
    """True/False = set by the user, None = never set (config.yaml decides)."""
    try:
        value = json.loads(_path(db_path).read_text(encoding="utf-8")).get("tools")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError):
        return False  # unreadable: stay offline rather than ignore an "off"
    return value if value is None or isinstance(value, bool) else False


def write_tools_switch(db_path: Path, on: bool) -> None:
    p = _path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"tools": bool(on)}), encoding="utf-8")
    os.replace(tmp, p)
