"""Hardware database: recognise controllers and describe grips.

The database is JSON. Users and the community can extend it by dropping files
with the same shape into ``<user data>/hardware.d/``; later entries with the
same id replace earlier ones.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import panel as panel_drawing

BUILTIN = Path(__file__).resolve().parent.parent / "data" / "hardware.json"
NO_GRIP = "none"
CUSTOM_PREFIX = "custom_"
SHAPES = ("button", "toggle", "rotary")


@dataclass
class Item:
    id: str
    name: str
    manufacturer: str = ""
    kind: str = "other"
    match: list[str] = field(default_factory=list)
    slot: str = ""                       # "stick" / "collective" when it takes a grip
    layout: str = ""                     # built-in schematic
    controls: dict[str, str] = field(default_factory=dict)
    native_grip: str = ""                # grip this base ships with
    name_hint: str = ""                  # regex: grip is named in the device string
    search: str = ""
    urls: list[str] = field(default_factory=list)          # product pages
    image_urls: list[str] = field(default_factory=list)    # reviewed product photos
    panel: dict = field(default_factory=dict)      # DCS key -> [x, y, shape], 0..1
    custom: bool = False                           # made in the button box editor
    drawing: list = field(default_factory=list)    # shapes and controls, see panel.py

    @property
    def full_name(self) -> str:
        if not self.manufacturer or self.manufacturer == "Generic" or self.name.startswith(self.manufacturer):
            return self.name
        return f"{self.manufacturer} {self.name}"

    @classmethod
    def from_dict(cls, data: dict, kind: str | None = None) -> "Item":
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if kind:
            known["kind"] = kind
        return cls(**known)


def _clean_panel(panel) -> dict:
    """Drop anything malformed from a hand-edited or shared panel layout."""
    result = {}
    for key, value in (panel.items() if isinstance(panel, dict) else ()):
        try:
            x, y = (min(1.0, max(0.0, float(v))) for v in value[:2])
        except (TypeError, ValueError, KeyError):
            continue
        shape = value[2] if len(value) > 2 and value[2] in SHAPES else "button"
        result[str(key)] = [round(x, 4), round(y, 4), shape]
    return result


class HardwareDatabase:
    def __init__(self, extra_dir: Path | None = None):
        self.extra_dir = Path(extra_dir) if extra_dir else None
        self.reload()

    def reload(self) -> None:
        extra_dir = self.extra_dir
        self.components: dict[str, Item] = {}
        self.grips: dict[str, Item] = {}
        self.warnings: list[str] = []
        self._load(BUILTIN)
        if extra_dir and extra_dir.is_dir():
            for path in sorted(extra_dir.glob("*.json")):
                self._load(path)

    def _load(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            components = [Item.from_dict(d) for d in data.get("components", [])]
            grips = [Item.from_dict(d, "grip") for d in data.get("grips", [])]
            for item in components + grips:
                item.panel = _clean_panel(item.panel)
                item.drawing = panel_drawing.clean(item.drawing)
                for pattern in item.match + ([item.name_hint] if item.name_hint else []):
                    re.compile(pattern)
        except (OSError, ValueError, TypeError, AttributeError, re.error) as exc:
            self.warnings.append(f"Hardware file {path.name} ignored: {exc}")
            return
        self.components.update({i.id: i for i in components})
        self.grips.update({i.id: i for i in grips})

    def identify(self, device_name: str) -> Item | None:
        """The matching component, or None if it cannot be identified."""
        # The player's own definitions win over the built-in patterns; among those, the
        # pattern that explains most of the device name is the most specific one.
        best, best_score = None, (False, -1)
        for item in self.components.values():
            for pattern in item.match:
                if found := re.search(pattern, device_name, re.IGNORECASE):
                    score = (item.custom, len(found[0]))
                    if score > best_score:
                        best, best_score = item, score
        return best

    # -- user-made button boxes -----------------------------------------------
    @staticmethod
    def new_custom_id() -> str:
        return CUSTOM_PREFIX + uuid.uuid4().hex[:10]

    def _custom_path(self, item_id: str) -> Path:
        if not self.extra_dir or not re.fullmatch(CUSTOM_PREFIX + r"[0-9a-f]+", item_id):
            raise ValueError("not a custom button box")
        return self.extra_dir / f"{item_id}.json"

    def save_custom(self, item: Item) -> None:
        path = self._custom_path(item.id)
        item.custom = True
        item.panel = _clean_panel(item.panel)
        item.drawing = panel_drawing.clean(item.drawing)
        data = {key: value for key, value in asdict(item).items() if value}
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"schema": 1, "components": [data]}, indent=2,
                                        ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
        self.reload()

    def delete_custom(self, item_id: str) -> None:
        self._custom_path(item_id).unlink(missing_ok=True)
        self.reload()

    def grips_for(self, slot: str) -> list[Item]:
        return sorted((g for g in self.grips.values() if g.slot == slot), key=lambda g: g.name)

    def suggest_grip(self, component: Item, device_name: str) -> str:
        for grip in self.grips_for(component.slot):
            if grip.name_hint and re.search(grip.name_hint, device_name, re.IGNORECASE):
                return grip.id
        return component.native_grip or NO_GRIP
