"""Saved setups: every choice made in the app, under a name, to go back to later.

The one used for the last generation is kept automatically. DCS bindings are not part of a
setup (see backup.py), and neither are the definitions of home-made button boxes.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .storage import DEFAULTS, Config, migrate

KEYS = ("page_style", "page_layout", "hardware_overrides", "excluded_devices",
        "included_devices", "custom_names", "positions", "intended_doubles",
        "unneeded_functions", "hand_controls", "left_hand", "skipped_pages", "owned_grips", "grips", "images", "hotspots",
        "control_names", "grip_maps", "grip_reference", "modules", "page_groups",
        "page_drawing", "page_edits")
LAST = "last-generated"
LAST_NAME = "Last generated (automatic)"


@dataclass
class Setup:
    name: str
    saved: str
    path: Path
    automatic: bool = False


def folder(config: Config) -> Path:
    return config.home / "setups"


def snapshot(config: Config) -> dict:
    return {key: copy.deepcopy(config[key]) for key in KEYS}


def _write(path: Path, name: str, config: Config) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"name": name, "saved": datetime.now().isoformat(timespec="seconds"),
            "settings": snapshot(config)}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def save(config: Config, name: str) -> Path:
    """Saving under an existing name replaces that setup."""
    name = " ".join(name.split())[:60]
    if not name:
        raise ValueError("give the setup a name")
    stem = re.sub(r"[^\w -]", "_", name).strip().lower() or "setup"
    path = folder(config) / f"user {stem}.json"
    _write(path, name, config)
    return path


def keep_last(config: Config) -> None:
    _write(folder(config) / f"{LAST}.json", LAST_NAME, config)


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("settings"), dict):
            return data
    except (OSError, ValueError):
        pass
    raise ValueError(f"{path.name} is not a readable setup")


def listing(config: Config) -> list[Setup]:
    """The automatic one first, then the player's own by name."""
    result = []
    for path in folder(config).glob("*.json"):
        try:
            data = _read(path)
        except ValueError:
            continue
        result.append(Setup(str(data.get("name") or path.stem), str(data.get("saved", "")), path,
                            path.stem == LAST))
    return sorted(result, key=lambda s: (not s.automatic, s.name.lower()))


def _settings(path: Path) -> dict:
    """The stored settings; anything missing or of the wrong type gets its default."""
    stored = migrate(_read(path)["settings"])
    result = {}
    for key in KEYS:
        value = stored.get(key, DEFAULTS[key])
        fits = DEFAULTS[key] is None or isinstance(value, type(DEFAULTS[key]))
        result[key] = copy.deepcopy(value if fits else DEFAULTS[key])
    return result


def apply(config: Config, path: Path) -> None:
    for key, value in _settings(path).items():
        config[key] = value
    config.save()


def is_current(config: Config, path: Path) -> bool:
    try:
        return _settings(path) == snapshot(config)
    except ValueError:
        return False


def delete(config: Config, path: Path) -> None:
    if path.parent == folder(config):
        path.unlink(missing_ok=True)
