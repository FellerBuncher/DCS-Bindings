"""The drawing of a home-made button box: plain shapes and standard controls.

An object is ``{"type", "x", "y", "w", "h", "text", "inputs": {slot: DCS key}}``. ``x``/``y``
are the centre and ``w``/``h`` the size, all as a fraction of the panel. Squares and
rectangles also have ``corner`` (how round) and dials ``positions``. A control has one
slot per thing it can send; where its inputs sit on the pages follows from the object, so
moving or resizing it moves them too.
"""
from __future__ import annotations

import math
import re

SIZE = (900, 1000)                       # panel, in drawing pixels
SHAPE_TYPES = ("square", "rect", "circle")
CONTROL_TYPES = ("button", "knob", "dial", "slider", "switch2", "switch3")
TYPES = SHAPE_TYPES + CONTROL_TYPES
TYPE_NAMES = {"square": "Square", "rect": "Rectangle", "circle": "Circle", "button": "Button",
              "knob": "Knob", "dial": "Dial",
              "slider": "Slider", "switch2": "2-pos switch", "switch3": "3-pos switch"}
DEFAULT_SIZE = {"square": (220, 220), "rect": (340, 200), "circle": (220, 220),
                "button": (90, 90), "knob": (130, 130), "switch2": (70, 130),
                "switch3": (70, 170), "dial": (170, 170), "slider": (70, 250)}
MIN_SIZE = 40
CORNERS = (0, 10, 30, 65)                # corner radius of squares and rectangles
CORNER_NAMES = ("Sharp", "Slightly rounded", "Rounded", "Very round")
DEFAULT_CORNER = 1
POSITIONS = (3, 4, 5, 6)                 # what a dial can have
_DIAL = tuple(f"p{n}" for n in range(1, POSITIONS[-1] + 1))
# Slot order is also the order in which the editor asks for them.
SLOTS = {"button": ("press",), "knob": ("left", "right", "press", "axis"),
         "switch2": ("up", "down"), "switch3": ("up", "down", "mid"),
         "dial": _DIAL, "slider": ("axis",)}
SLOT_NAMES = {"press": "Press", "left": "Turn left", "right": "Turn right", "axis": "Axis",
              "up": "Up", "down": "Down", "mid": "Middle",
              **{slot: f"Position {slot[1:]}" for slot in _DIAL}}
# Word added to the object's text to name one input: "Gear" + "up" -> "Gear Up".
SLOT_WORDS = {"press": "Press", "left": "Left", "right": "Right", "axis": "", "up": "Up",
              "down": "Down", "mid": "Mid", **{slot: f"Pos {slot[1:]}" for slot in _DIAL}}
# Where each input sits, in object sizes from the centre.
_OFFSETS = {
    "button": {"press": (0, 0)},
    "knob": {"left": (-0.45, 0), "right": (0.45, 0), "press": (0, 0), "axis": (0, -0.45)},
    "switch2": {"up": (0, -0.34), "down": (0, 0.34)},
    "switch3": {"up": (0, -0.37), "mid": (0, 0), "down": (0, 0.37)},
    "slider": {"axis": (0, 0)},
}
# What older versions of this tool and of box files call the control types.
_LEGACY_SHAPE = {"button": "button", "knob": "rotary", "dial": "rotary", "slider": "rotary",
                 "switch2": "toggle", "switch3": "toggle"}
MAX_OBJECTS = 300
_KEY = re.compile(r"JOY_[A-Z0-9_]{1,24}")


def _unit(value) -> float:
    number = float(value)
    if number != number:                                   # NaN
        raise ValueError("not a number")
    return round(min(1.0, max(0.0, number)), 4)


def _between(value, choices, default: int) -> int:
    return value if type(value) is int and value in choices else default


def configure(item: dict, corner=None, positions=None) -> dict:
    """Give an object the settings its type has, and no others."""
    old_corner, old_positions = item.pop("corner", None), item.pop("positions", None)
    corner = old_corner if corner is None else corner
    positions = old_positions if positions is None else positions
    if item["type"] in ("square", "rect"):
        item["corner"] = _between(corner, range(len(CORNERS)), DEFAULT_CORNER)
    if item["type"] == "dial":
        item["positions"] = _between(positions, POSITIONS, POSITIONS[0])
    return item


def make(kind: str, x: float, y: float, w: float | None = None, h: float | None = None,
         text: str = "", corner=None, positions=None) -> dict:
    """A new object; a missing size means the standard one."""
    width, height = DEFAULT_SIZE[kind]
    return configure({"type": kind, "x": _unit(x), "y": _unit(y),
                      "w": _unit(width / SIZE[0] if w is None else w),
                      "h": _unit(height / SIZE[1] if h is None else h),
                      "text": text, "inputs": {}}, corner, positions)


def slots(item: dict) -> tuple[str, ...]:
    """What this control can send; a dial has as many as it has positions."""
    every = SLOTS.get(item["type"], ())
    return every[:item["positions"]] if item["type"] == "dial" else every


def horizontal(item: dict) -> bool:
    return item["w"] * SIZE[0] > item["h"] * SIZE[1]


def clean(drawing) -> list[dict]:
    """Keep only well-formed objects: the list may come from a hand-edited or shared file."""
    result, used = [], set()
    for entry in drawing[:MAX_OBJECTS] if isinstance(drawing, list) else []:
        try:
            kind = entry["type"]
            item = make(kind, entry["x"], entry["y"], entry["w"], entry["h"],
                        corner=entry.get("corner"), positions=entry.get("positions"))
            text = entry.get("text", "")
            item["text"] = " ".join(text.split())[:80] if isinstance(text, str) else ""
            inputs = entry.get("inputs", {})
            for slot in slots(item):
                key = inputs.get(slot)
                if isinstance(key, str) and _KEY.fullmatch(key) and key not in used:
                    item["inputs"][slot] = key
                    used.add(key)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            continue
        result.append(item)
    return result


def slot_point(item: dict, slot: str) -> tuple[float, float]:
    """Where an input sits. A control with a single input has it in the middle."""
    if list(item["inputs"]) in ([], [slot]):
        return item["x"], item["y"]
    dx, dy = offset(item, slot)
    return _unit(item["x"] + dx), _unit(item["y"] + dy)


def dial_angle(index: int, positions: int) -> float:
    """Screen angle of a dial position: from bottom left, over the top, to bottom right."""
    return math.radians(-225 + 270 * index / (positions - 1))


def offset(item: dict, slot: str) -> tuple[float, float]:
    """An input's distance from the centre of a control that has several."""
    if item["type"] == "dial":
        angle = dial_angle(int(slot[1:]) - 1, item["positions"])
        dx, dy = 0.45 * math.cos(angle), 0.45 * math.sin(angle)
    else:
        dx, dy = _OFFSETS[item["type"]][slot]
    return dx * item["w"], dy * item["h"]


def spots(drawing: list[dict]) -> dict[str, list]:
    """``{DCS key: [x, y, shape]}``, the form the pages are rendered from."""
    return {key: [*slot_point(item, slot), _LEGACY_SHAPE[item["type"]]]
            for item in drawing for slot, key in item["inputs"].items()}


def from_panel(panel: dict) -> list[dict]:
    """A box saved before drawing existed: one control per marked input, same spot."""
    result = []
    for key, (x, y, shape) in panel.items():
        kind = {"toggle": "switch2", "rotary": "knob"}.get(shape, "button")
        item = make(kind, x, y)
        slot = {"switch2": "up", "knob": "left"}.get(kind, "press")
        if kind == "knob" and not key.startswith("JOY_BTN"):
            slot = "axis"
        item["inputs"][slot] = key
        result.append(item)
    return result


def input_name(item: dict, slot: str) -> str:
    """The name an input gets from the object's text, or "" if it has none."""
    if not item["text"]:
        return ""
    return item["text"] if item["type"] == "button" else \
        f"{item['text']} {SLOT_WORDS[slot]}".strip()


def box(item: dict) -> tuple[float, float, float, float]:
    """Outline in drawing pixels."""
    cx, cy = item["x"] * SIZE[0], item["y"] * SIZE[1]
    w, h = item["w"] * SIZE[0], item["h"] * SIZE[1]
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
