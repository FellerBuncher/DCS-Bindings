"""Share home-made button boxes as one ``.dcsbox`` file (a zip with box.json and the photo).

A received file is untrusted: only two fixed entries are read, sizes are capped, text is
trimmed, the photo is decoded and re-encoded, and no pattern from the file is ever compiled.
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from . import panel as panel_drawing
from .hardware import Item

EXTENSION = ".dcsbox"
SCHEMA = 1
MAX_JSON = 512 * 1024
MAX_PHOTO = 15 * 1024 * 1024
_KEY = re.compile(r"JOY_[A-Z0-9_]{1,24}")


def device_name_from_match(patterns: list[str]) -> str:
    """The plain device name behind an exact-name pattern written by the editor."""
    for pattern in patterns:
        if pattern.startswith("^") and pattern.endswith("$"):
            return re.sub(r"\\(.)", r"\1", pattern[1:-1])
    return ""


def write(path: Path, item: Item, photo: Path | None, points: dict) -> None:
    data = {"schema": SCHEMA, "type": "dcs-button-box", "name": item.name,
            "device_name": device_name_from_match(item.match),
            "controls": item.controls, "panel": item.panel, "drawing": item.drawing,
            "photo_points": points if photo else {}}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("box.json", json.dumps(data, indent=2, ensure_ascii=False))
        if photo:
            archive.write(photo, "photo.png")


def _entry(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    with archive.open(name) as handle:
        data = handle.read(limit + 1)       # never trust the size in the zip header
    if len(data) > limit:
        raise ValueError(f"{name} is too large")
    return data


def _text(value, length: int = 80) -> str:
    return " ".join(str(value).split())[:length] if isinstance(value, str) else ""


def read(path: Path) -> dict:
    """Validated content: name, device_name, controls, panel, drawing, photo_points, photo."""
    try:
        with zipfile.ZipFile(path) as archive:
            data = json.loads(_entry(archive, "box.json", MAX_JSON).decode("utf-8"))
            photo = (_entry(archive, "photo.png", MAX_PHOTO)
                     if "photo.png" in archive.namelist() else None)
        if data.get("type") != "dcs-button-box" or data.get("schema") != SCHEMA:
            raise ValueError("not a button box made by this application")
        name = _text(data.get("name"))
        if not name:
            raise ValueError("the button box has no name")
        controls = {k: _text(v) for k, v in dict(data.get("controls", {})).items()
                    if _KEY.fullmatch(k) and _text(v)}
        panel = {k: v for k, v in dict(data.get("panel", {})).items() if _KEY.fullmatch(k)}
        drawing = panel_drawing.clean(data.get("drawing", []))
        points = {}
        for key, value in dict(data.get("photo_points", {})).items():
            if _KEY.fullmatch(key):
                x, y = (min(1.0, max(0.0, float(v))) for v in value[:2])
                points[key] = [x, y]
    except (OSError, KeyError, TypeError, AttributeError, UnicodeError, RuntimeError,
            zipfile.BadZipFile) as exc:
        raise ValueError(f"this is not a readable button box file ({exc})") from exc
    return {"name": name, "device_name": _text(data.get("device_name"), 120),
            "controls": controls, "panel": panel, "drawing": drawing,
            "photo_points": points, "photo": photo}
