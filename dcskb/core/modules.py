"""Aircraft catalogue: Saved Games input folder -> display name and kneeboard folders.

DCS names the input folder after the *input profile* but looks for kneeboard
pages under the *unit type*; the two often differ (AH-64D_BLK_II_PLT versus
AH-64D_BLK_II). Extend with data/modules.json.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "modules.json"


@lru_cache(maxsize=1)
def _catalogue() -> dict:
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"modules": {}, "ignored": []}
    return {"modules": {k.lower(): v for k, v in raw.get("modules", {}).items()},
            "ignored": [i.lower() for i in raw.get("ignored", [])]}


def module_info(folder: str) -> tuple[str, str] | None:
    """(display name, kneeboard folder) or None for non-aircraft folders."""
    key = folder.lower()
    if key in _catalogue()["ignored"]:
        return None
    entry = _catalogue()["modules"].get(key)
    if entry:
        return entry["name"], entry["kneeboard"]
    return folder, folder


_HELICOPTERS = ("ah-64", "ka-50", "mi-8", "mi-24", "uh-1", "ch-47", "sa342", "oh58", "oh-58")


def is_helicopter(folder: str) -> bool:
    return folder.lower().startswith(_HELICOPTERS)


def extra_kneeboard_ids(folder: str) -> list[str]:
    """Other unit types sharing this input profile (e.g. SA342 variants)."""
    entry = _catalogue()["modules"].get(folder.lower()) or {}
    return entry.get("also", [])
