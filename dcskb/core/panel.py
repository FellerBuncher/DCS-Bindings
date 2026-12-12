"""The drawing of a home-made button box: plain shapes and standard controls.

An object is ``{"type", "x", "y", "w", "h", "text", "inputs": {slot: DCS key}}``. ``x``/``y``
are the centre and ``w``/``h`` the size, all as a fraction of the panel. Squares and
rectangles also have ``corner`` (how round) and dials ``positions``. Any object may have a
``colour``, and a closed shape a ``fill`` ("#rrggbb"; absent means the standard look). Free
shapes ("poly") and lines also have ``points``, from which ``x``/``y``/``w``/``h`` follow, and may
round their corners too. A control has one
slot per thing it can send; where its inputs sit on the pages follows from the object, so
moving or resizing it moves them too.
"""
from __future__ import annotations

import math
import re

SIZE = (900, 1000)                       # panel, in drawing pixels
PATH_TYPES = ("poly", "line")              # drawn point by point
SHAPE_TYPES = ("square", "rect", "circle") + PATH_TYPES
CONTROL_TYPES = ("button", "knob", "pot", "dial", "slider", "switch2", "switch3")
TYPES = SHAPE_TYPES + CONTROL_TYPES
TYPE_NAMES = {"square": "Square", "rect": "Rectangle", "circle": "Circle",
              "poly": "Free shape", "line": "Line", "button": "Button",
              "knob": "Encoder", "pot": "Potmeter", "dial": "Dial",
              "slider": "Slider", "switch2": "2-pos switch", "switch3": "3-pos switch"}
DEFAULT_SIZE = {"square": (220, 220), "rect": (340, 200), "circle": (220, 220),
                "button": (90, 90), "knob": (130, 130), "pot": (130, 130), "switch2": (70, 130),
                "switch3": (70, 170), "dial": (170, 170), "slider": (70, 250)}
MIN_SIZE = 40
MAX_POINTS = 200
MIN_POINTS = {"poly": 3, "line": 2}
CUT = 40                                 # drawing pixels taken off each edge by cutting a corner
CORNERS = (0, 10, 30, 65)                # corner radius of squares and rectangles
CORNER_NAMES = ("Sharp", "Slightly rounded", "Rounded", "Very round")
DEFAULT_CORNER = 1
POSITIONS = range(2, 31)                 # what a dial can have
DEFAULT_POSITIONS = 3
COLOURS = (("Red", "#d0342c"), ("Orange", "#e8821e"), ("Yellow", "#f2c511"),
           ("Green", "#2e9e52"), ("Blue", "#2470c2"), ("Purple", "#7d4bb0"),
           ("Black", "#22262a"), ("Grey", "#8a9298"), ("White", "#f7f7f5"))
_COLOUR = re.compile(r"#[0-9a-f]{6}")
_DIAL = tuple(f"p{n}" for n in range(1, POSITIONS[-1] + 1))
# Slot order is also the order in which the editor asks for them.
# "knob" is a digital encoder (a button per click), "pot" an analog potmeter (an axis).
SLOTS = {"button": ("press",), "knob": ("left", "right", "press"), "pot": ("axis", "press"),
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
    "knob": {"left": (-0.45, 0), "right": (0.45, 0), "press": (0, 0)},
    "pot": {"axis": (0, -0.45), "press": (0, 0)},
    "switch2": {"up": (0, -0.34), "down": (0, 0.34)},
    "switch3": {"up": (0, -0.37), "mid": (0, 0), "down": (0, 0.37)},
    "slider": {"axis": (0, 0)},
}
# What older versions of this tool and of box files call the control types.
_LEGACY_SHAPE = {"button": "button", "knob": "rotary", "pot": "rotary", "dial": "rotary", "slider": "rotary",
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


def standard_size(kind: str, positions: int = DEFAULT_POSITIONS) -> tuple[int, int]:
    """Drawing pixels. A dial with many positions is larger, so they stay apart."""
    if kind == "dial":
        base = DEFAULT_SIZE[kind][0]
        side = base if positions <= 9 else 20 * positions if positions <= 12 \
            else max(280, 12 * positions)
        return side, side
    return DEFAULT_SIZE[kind]


def configure(item: dict, corner=None, positions=None, colour=None, fill=None) -> dict:
    """Give an object the settings its type has, and no others.

    ``None`` keeps what the object had; an empty colour or fill removes it.
    """
    old = {name: item.pop(name, None) for name in ("corner", "positions", "colour", "fill")}
    corner = old["corner"] if corner is None else corner
    positions = old["positions"] if positions is None else positions
    colour = old["colour"] if colour is None else colour
    fill = old["fill"] if fill is None else fill
    if item["type"] in ("square", "rect", *PATH_TYPES):
        item["corner"] = _between(corner, range(len(CORNERS)),
                                  0 if item["type"] in PATH_TYPES else DEFAULT_CORNER)
    if item["type"] == "dial":
        item["positions"] = _between(positions, POSITIONS, DEFAULT_POSITIONS)
    if isinstance(colour, str) and _COLOUR.fullmatch(colour):
        item["colour"] = colour
    if item["type"] in SHAPE_TYPES and item["type"] != "line" and isinstance(fill, str) and _COLOUR.fullmatch(fill):
        item["fill"] = fill
    return item


def make(kind: str, x: float, y: float, w: float | None = None, h: float | None = None,
         text: str = "", **settings) -> dict:
    """A new object; a missing size means the standard one."""
    item = configure({"type": kind, "x": _unit(x), "y": _unit(y), "text": text, "inputs": {}},
                     **settings)
    width, height = standard_size(kind, item.get("positions", DEFAULT_POSITIONS))
    item["w"] = _unit(width / SIZE[0] if w is None else w)
    item["h"] = _unit(height / SIZE[1] if h is None else h)
    return item


def make_path(kind: str, points, text: str = "", **settings) -> dict:
    """A free shape or line through these points (fractions of the panel)."""
    spots_ = [[_unit(x), _unit(y)] for x, y in list(points)[:MAX_POINTS]]
    if len(spots_) < MIN_POINTS[kind]:
        raise ValueError("not enough points")
    item = configure({"type": kind, "points": spots_, "text": text, "inputs": {}}, **settings)
    return fit(item)


def fit(item: dict) -> dict:
    """Put a path's position and size around its points."""
    xs, ys = zip(*item["points"])
    item["x"], item["y"] = _unit((min(xs) + max(xs)) / 2), _unit((min(ys) + max(ys)) / 2)
    item["w"], item["h"] = _unit(max(xs) - min(xs)), _unit(max(ys) - min(ys))
    return item


def to_path(item: dict) -> dict:
    """Turn a square, rectangle or circle into a free shape with points to drag."""
    cx, cy, rx, ry = item["x"], item["y"], item["w"] / 2, item["h"] / 2
    if item["type"] == "circle":
        turns = [math.radians(n * 22.5 - 90) for n in range(16)]
        points = [(cx + rx * math.cos(a), cy + ry * math.sin(a)) for a in turns]
    else:
        points = [(cx - rx, cy - ry), (cx + rx, cy - ry), (cx + rx, cy + ry), (cx - rx, cy + ry)]
    item["type"] = "poly"
    item["points"] = [[_unit(x), _unit(y)] for x, y in points]
    configure(item)
    return fit(item)


def reshape(item: dict, x: float, y: float, w: float, h: float) -> None:
    """Move and stretch a path to a new position and size; it stays on the panel."""
    x = min(max(x, w / 2), 1 - w / 2)
    y = min(max(y, h / 2), 1 - h / 2)
    across = w / item["w"] if item["w"] else 1
    down = h / item["h"] if item["h"] else 1
    item["points"] = [[_unit(x + (px - item["x"]) * across), _unit(y + (py - item["y"]) * down)]
                      for px, py in item["points"]]
    fit(item)


def edges(item: dict) -> int:
    return len(item["points"]) - (item["type"] == "line")


def insert_point(item: dict, edge: int, spot) -> int:
    """A new point on the edge that starts at ``edge``; returns its number, or -1 if full."""
    if len(item["points"]) >= MAX_POINTS or not 0 <= edge < edges(item):
        return -1
    item["points"].insert(edge + 1, [_unit(spot[0]), _unit(spot[1])])
    fit(item)
    return edge + 1


def remove_point(item: dict, index: int) -> bool:
    if len(item["points"]) <= MIN_POINTS[item["type"]] or not 0 <= index < len(item["points"]):
        return False
    del item["points"][index]
    fit(item)
    return True


def cut_corner(item: dict, index: int) -> bool:
    """Replace a corner with a slanted edge. The ends of a line are not corners."""
    points = item["points"]
    total = len(points)
    if not 0 <= index < total or total >= MAX_POINTS \
            or item["type"] == "line" and index in (0, total - 1):
        return False
    corner = points[index]
    cut = []
    for other in (points[index - 1], points[(index + 1) % total]):
        dx, dy = (other[0] - corner[0]) * SIZE[0], (other[1] - corner[1]) * SIZE[1]
        length = math.hypot(dx, dy)
        share = min(CUT, length * .45) / length if length else 0
        cut.append([_unit(corner[0] + (other[0] - corner[0]) * share),
                    _unit(corner[1] + (other[1] - corner[1]) * share)])
    points[index:index + 1] = cut
    fit(item)
    return True


def path(item: dict) -> list[tuple[float, float]]:
    """A path in drawing pixels, with its corners rounded as set."""
    points = [(x * SIZE[0], y * SIZE[1]) for x, y in item["points"]]
    radius, closed = CORNERS[item.get("corner", 0)], item["type"] == "poly"
    if not radius:
        return points
    result = []
    for index, corner in enumerate(points):
        if not closed and index in (0, len(points) - 1):
            result.append(corner)
            continue
        ends = []
        for other in (points[index - 1], points[(index + 1) % len(points)]):
            dx, dy = other[0] - corner[0], other[1] - corner[1]
            length = math.hypot(dx, dy)
            share = min(radius, length / 2) / length if length else 0
            ends.append((corner[0] + dx * share, corner[1] + dy * share))
        for step in range(9):                              # a curve from one edge to the other
            t = step / 8
            result.append(tuple((1 - t) ** 2 * a + 2 * (1 - t) * t * c + t * t * b
                                for a, c, b in zip(ends[0], corner, ends[1])))
    return result


def inside(points, x: float, y: float) -> bool:
    """Is a spot within the outline through these points?"""
    result = False
    for (ax, ay), (bx, by) in zip(points, [*points[1:], points[0]]):
        if (ay > y) != (by > y) and x < ax + (y - ay) / (by - ay) * (bx - ax):
            result = not result
    return result


def nearest_edge(points, closed: bool, x: float, y: float) -> tuple[int, float]:
    """(number of the closest edge, its distance)."""
    best = (-1, float("inf"))
    pairs = zip(points, [*points[1:], points[0]] if closed else points[1:])
    for index, ((ax, ay), (bx, by)) in enumerate(pairs):
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length)) if length else 0.0
        distance = math.hypot(x - ax - t * dx, y - ay - t * dy)
        if distance < best[1]:
            best = (index, distance)
    return best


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
            if kind == "knob" and "axis" in entry.get("inputs", {}):
                kind = "pot"                  # one knob type did both in an earlier build
            settings = {n: entry.get(n) for n in ("corner", "positions", "colour", "fill")}
            item = make_path(kind, entry["points"], **settings) if kind in PATH_TYPES else \
                make(kind, entry["x"], entry["y"], entry["w"], entry["h"], **settings)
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
    sweep = 270 if positions <= 8 else 300
    return math.radians(-90 - sweep / 2 + sweep * index / (positions - 1))


def dial_radius(index: int, positions: int) -> float:
    """In dial sizes. Many positions alternate between two rings."""
    return 0.62 if positions > 12 and index % 2 else 0.45


def offset(item: dict, slot: str) -> tuple[float, float]:
    """An input's distance from the centre of a control that has several."""
    if item["type"] == "dial":
        index = int(slot[1:]) - 1
        angle = dial_angle(index, item["positions"])
        reach = dial_radius(index, item["positions"])
        dx, dy = reach * math.cos(angle), reach * math.sin(angle)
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
        if kind == "knob" and not key.startswith("JOY_BTN"):
            kind = "pot"
        item = make(kind, x, y)
        slot = {"switch2": "up", "knob": "left", "pot": "axis"}.get(kind, "press")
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
