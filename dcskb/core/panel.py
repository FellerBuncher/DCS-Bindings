"""The drawing of a home-made button box: plain shapes and standard controls.

An object is ``{"type", "x", "y", "w", "h", "text", "inputs": {slot: DCS key}}``. ``x``/``y``
are the centre and ``w``/``h`` the size, all as a fraction of the front of the box. The top,
bottom and sides are drawn unfolded around the front, so a spot there lies below 0 or above 1.
The size of the front and how deep each side is can be set per box, in an entry of type
"box" (see ``box_of``); without one the front fills the panel and the sides are narrow. Squares and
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

SIZE = (900, 1000)                       # front panel, in drawing pixels
DEPTH = 220                              # of the top, bottom and sides, unless set
MIN_DEPTH = 40
MIN_FRONT = 100
SIDES = ("top", "bottom", "left", "right")
PATH_TYPES = ("poly", "line")              # drawn point by point
SHAPE_TYPES = ("square", "rect", "circle") + PATH_TYPES
CONTROL_TYPES = ("button", "knob", "pot", "dial", "slider", "switch2", "switch3")
SWITCHES = ("switch2", "switch3")
TURNABLE = ("slider", *SWITCHES)            # can be mounted upright or sideways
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


def _within(value, low: float, high: float) -> float:
    number = float(value)
    if number != number:                                   # NaN
        raise ValueError("not a number")
    return round(min(high, max(low, number)), 4)


def place(value, axis: int) -> float:
    """A position across (0) or down (1), at most one whole face beyond the front."""
    return _within(value, -1.0, 2.0)


def span(value, axis: int) -> float:
    """A width (0) or height (1)."""
    return _within(value, 0.0, 3.0)


def _spot(x, y) -> list[float]:
    return [place(x, 0), place(y, 1)]


def default_box() -> dict:
    """Front and depths in drawing pixels; ``mm`` is what the player typed in, if anything."""
    return {"width": SIZE[0], "height": SIZE[1], "depth": dict.fromkeys(SIDES, DEPTH),
            "corner": None, "mm": None, "hidden": [],
            "colour": None}


def deepest(side: str) -> int:
    return SIZE[0] if side in ("left", "right") else SIZE[1]


def _whole(value, low: int, high: int, default: int) -> int:
    return min(high, max(low, value)) if type(value) is int else default


def _read_box(entry: dict) -> dict:
    """A box entry from a file, with anything odd replaced by the usual value."""
    box = default_box()
    box["width"] = _whole(entry.get("width"), MIN_FRONT, SIZE[0], SIZE[0])
    box["height"] = _whole(entry.get("height"), MIN_FRONT, SIZE[1], SIZE[1])
    depths = entry.get("depth") if isinstance(entry.get("depth"), dict) else {}
    box["depth"] = {side: _whole(depths.get(side), MIN_DEPTH, deepest(side), DEPTH)
                    for side in SIDES}
    box["corner"] = _between(entry.get("corner"), range(len(CORNERS)), None)
    mm = entry.get("mm")
    if isinstance(mm, dict) and all(
            isinstance(mm.get(n), (int, float)) and 0 < mm[n] <= 5000
            for n in ("width", "length", *SIDES)):
        box["mm"] = {n: mm[n] for n in ("width", "length", *SIDES)}
    colour = entry.get("colour")
    box["colour"] = colour if isinstance(colour, str) and _COLOUR.fullmatch(colour) else None
    hidden = entry.get("hidden")
    box["hidden"] = [s for s in SIDES if isinstance(hidden, list) and s in hidden]
    return box


def box_of(drawing) -> dict:
    for entry in drawing if isinstance(drawing, list) else []:
        if isinstance(entry, dict) and entry.get("type") == "box":
            return _read_box(entry)
    return default_box()


def objects_of(drawing: list[dict]) -> list[dict]:
    return [item for item in drawing if item["type"] != "box"]


def with_box(box: dict, objects: list[dict]) -> list[dict]:
    """The drawing as it is stored."""
    if box == default_box():
        return objects
    return [{"type": "box", "inputs": {}, **box, "depth": dict(box["depth"]),
             "hidden": list(box["hidden"])}, *objects]


def box_from_mm(mm: dict, corner: int | None, hidden=(), colour: str | None = None) -> dict:
    """A box from real measurements: ``width``, ``length`` and the height of each side."""
    scale = min(SIZE[0] / mm["width"], SIZE[1] / mm["length"],
                SIZE[0] / max(mm["left"], mm["right"]), SIZE[1] / max(mm["top"], mm["bottom"]))

    def pixels(value, low, high):                        # on the grid, so that edges line up
        return int(min(high, max(low, round(value * scale / 20) * 20)))

    return {"width": pixels(mm["width"], MIN_FRONT, SIZE[0]),
            "height": pixels(mm["length"], MIN_FRONT, SIZE[1]),
            "depth": {side: pixels(mm[side], MIN_DEPTH, deepest(side)) for side in SIDES},
            "corner": corner, "mm": dict(mm), "hidden": [s for s in SIDES if s in hidden], "colour": colour or None}


def mm_of(box: dict) -> dict:
    """The measurements to show for a box: those typed in, else a guess at 5 pixels per mm."""
    if box["mm"]:
        return dict(box["mm"])
    return {"width": box["width"] / 5, "length": box["height"] / 5,
            **{side: box["depth"][side] / 5 for side in SIDES}}


def set_depth(box: dict, side: str, pixels: int, every: bool) -> dict:
    """A copy of the box with one side, or ``every`` side, this deep."""
    result = {**box, "depth": dict(box["depth"]), "mm": mm_of(box)}
    for name in SIDES if every else (side,):
        new = int(min(deepest(name), max(MIN_DEPTH, pixels)))
        result["mm"][name] = round(result["mm"][name] * new / box["depth"][name], 1)
        result["depth"][name] = new
    if every:                                            # equal in mm as well
        result["mm"].update(dict.fromkeys(SIDES, result["mm"][side]))
    return result


def refit(objects: list[dict], old: dict, new: dict) -> None:
    """Move everything along when the box changes size, each staying on its own face.

    Shapes are stretched with their face; controls keep their size.
    """
    def follow(value: float, axis: int) -> float:        # value and result in fractions
        near, far = (("left", "right") if axis == 0 else ("top", "bottom"))
        length = "width" if axis == 0 else "height"
        pixel = value * SIZE[axis]
        if pixel < 0:
            pixel *= new["depth"][near] / old["depth"][near]
        elif pixel > old[length]:
            pixel = new[length] + (pixel - old[length]) * new["depth"][far] / old["depth"][far]
        else:
            pixel *= new[length] / old[length]
        return pixel / SIZE[axis]

    for item in objects:
        if item["type"] in PATH_TYPES:
            item["points"] = [_spot(follow(x, 0), follow(y, 1)) for x, y in item["points"]]
            fit(item)
            continue
        x, y, w, h = (item[n] for n in "xywh")
        item["x"], item["y"] = place(follow(x, 0), 0), place(follow(y, 1), 1)
        if item["type"] in SHAPE_TYPES:
            left, right = follow(x - w / 2, 0), follow(x + w / 2, 0)
            top, bottom = follow(y - h / 2, 1), follow(y + h / 2, 1)
            width, height = right - left, bottom - top
            if item["type"] != "rect":                   # square and round stay so
                side = min(width * SIZE[0], height * SIZE[1])
                width, height = side / SIZE[0], side / SIZE[1]
            item["x"], item["y"] = place((left + right) / 2, 0), place((top + bottom) / 2, 1)
            item["w"], item["h"] = span(width, 0), span(height, 1)


def face(item: dict, box: dict | None = None) -> str:
    """Which side of the box an object sits on; "" for the front."""
    box = box or default_box()
    x, y = item["x"] * SIZE[0], item["y"] * SIZE[1]
    return "left" if x < -.5 else "right" if x > box["width"] + .5 else \
        "top" if y < -.5 else "bottom" if y > box["height"] + .5 else ""


def sides(drawing: list[dict], box: dict | None = None) -> set[str]:
    """The sides that have something on them."""
    box = box or box_of(drawing)
    found = set()
    for item in objects_of(drawing):
        found.add(face(item, box))
        for x, y in item.get("points", ()):      # a shape may reach round the edge
            px, py = x * SIZE[0], y * SIZE[1]
            found.add("left" if px < -20 else "right" if px > box["width"] + 20 else
                      "top" if py < -20 else "bottom" if py > box["height"] + 20 else "")
    return found - {""}


def sheet(shown, box: dict | None = None) -> tuple[int, int, int, int]:
    """(left, top, width, height) of the front with these sides, in front drawing pixels."""
    box = box or default_box()
    depth = {side: box["depth"][side] if side in shown and side not in box["hidden"] else 0
             for side in SIDES}
    return (-depth["left"], -depth["top"], box["width"] + depth["left"] + depth["right"],
            box["height"] + depth["top"] + depth["bottom"])


def clamp(x: float, y: float, area: tuple, front: tuple = SIZE) -> tuple[float, float]:
    """Keep a spot on the drawn faces; the empty corners between the sides are not one."""
    px = min(area[0] + area[2], max(area[0], x * SIZE[0]))
    py = min(area[1] + area[3], max(area[1], y * SIZE[1]))
    across, down = max(-px, px - front[0], 0), max(-py, py - front[1], 0)
    if across > .5 and down > .5:
        if across < down:
            px = min(front[0], max(0, px))
        else:
            py = min(front[1], max(0, py))
    return px / SIZE[0], py / SIZE[1]


def shifted(item: dict, area: tuple) -> dict:
    """The object as it lies on a sheet: ``box`` and ``path`` then give sheet pixels."""
    dx, dy = -area[0] / SIZE[0], -area[1] / SIZE[1]
    moved = {**item, "x": item["x"] + dx, "y": item["y"] + dy}
    if "points" in item:
        moved["points"] = [[x + dx, y + dy] for x, y in item["points"]]
    return moved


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
    item = configure({"type": kind, "x": place(x, 0), "y": place(y, 1), "text": text, "inputs": {}},
                     **settings)
    width, height = standard_size(kind, item.get("positions", DEFAULT_POSITIONS))
    item["w"] = span(width / SIZE[0] if w is None else w, 0)
    item["h"] = span(height / SIZE[1] if h is None else h, 1)
    return item


def make_path(kind: str, points, text: str = "", **settings) -> dict:
    """A free shape or line through these points (fractions of the panel)."""
    spots_ = [_spot(x, y) for x, y in list(points)[:MAX_POINTS]]
    if len(spots_) < MIN_POINTS[kind]:
        raise ValueError("not enough points")
    item = configure({"type": kind, "points": spots_, "text": text, "inputs": {}}, **settings)
    return fit(item)


def fit(item: dict) -> dict:
    """Put a path's position and size around its points."""
    xs, ys = zip(*item["points"])
    item["x"] = place((min(xs) + max(xs)) / 2, 0)
    item["y"] = place((min(ys) + max(ys)) / 2, 1)
    item["w"], item["h"] = span(max(xs) - min(xs), 0), span(max(ys) - min(ys), 1)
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
    item["points"] = [_spot(x, y) for x, y in points]
    configure(item)
    return fit(item)


def reshape(item: dict, x: float, y: float, w: float, h: float, area: tuple | None = None) -> None:
    """Move and stretch a path to a new position and size; it stays on the box."""
    area = area or sheet(SIDES)
    x = min(max(x, area[0] / SIZE[0] + w / 2), (area[0] + area[2]) / SIZE[0] - w / 2)
    y = min(max(y, area[1] / SIZE[1] + h / 2), (area[1] + area[3]) / SIZE[1] - h / 2)
    across = w / item["w"] if item["w"] else 1
    down = h / item["h"] if item["h"] else 1
    item["points"] = [_spot(x + (px - item["x"]) * across, y + (py - item["y"]) * down)
                      for px, py in item["points"]]
    fit(item)


def edges(item: dict) -> int:
    return len(item["points"]) - (item["type"] == "line")


def insert_point(item: dict, edge: int, spot) -> int:
    """A new point on the edge that starts at ``edge``; returns its number, or -1 if full."""
    if len(item["points"]) >= MAX_POINTS or not 0 <= edge < edges(item):
        return -1
    item["points"].insert(edge + 1, _spot(spot[0], spot[1]))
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
        cut.append(_spot(corner[0] + (other[0] - corner[0]) * share,
                         corner[1] + (other[1] - corner[1]) * share))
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


def sideways(item: dict) -> bool:
    """A switch mounted on its side: its "up" is to the left, its "down" to the right."""
    return item["type"] in SWITCHES and horizontal(item)


def turn(item: dict) -> None:
    """Rotate a slider or switch a quarter turn."""
    width, height = item["w"] * SIZE[0], item["h"] * SIZE[1]
    item.update(w=round(min(1.0, height / SIZE[0]), 4), h=round(min(1.0, width / SIZE[1]), 4))


def slot_name(item: dict, slot: str) -> str:
    turned = {"up": "Left", "down": "Right"} if sideways(item) else {}
    return turned.get(slot, SLOT_NAMES[slot])


def clean(drawing) -> list[dict]:
    """Keep only well-formed objects: the list may come from a hand-edited or shared file."""
    result, used = [], set()
    entries = drawing[:MAX_OBJECTS] if isinstance(drawing, list) else []
    box = box_of(entries)
    # An unreleased build marked every object instead of describing the box.
    if box == default_box() and any(isinstance(e, dict) and e.get("full") is True
                                    for e in entries):
        box["depth"] = {side: deepest(side) for side in SIDES}
    for entry in entries:
        try:
            kind = entry["type"]
            if kind == "box":
                continue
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
    used_sides = sides(result, box)              # a side with something on it cannot be left out
    box["hidden"] = [s for s in box["hidden"] if s not in used_sides]
    return with_box(box, result)


def slot_point(item: dict, slot: str) -> tuple[float, float]:
    """Where an input sits. A control with a single input has it in the middle."""
    if list(item["inputs"]) in ([], [slot]):
        return item["x"], item["y"]
    dx, dy = offset(item, slot)
    return place(item["x"] + dx, 0), place(item["y"] + dy, 1)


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
        if sideways(item):
            dx, dy = dy, dx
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
    if item["type"] == "button":
        return item["text"]
    word = slot_name(item, slot) if sideways(item) and slot in ("up", "down") else SLOT_WORDS[slot]
    return f"{item['text']} {word}".strip()


def box(item: dict) -> tuple[float, float, float, float]:
    """Outline in drawing pixels."""
    cx, cy = item["x"] * SIZE[0], item["y"] * SIZE[1]
    w, h = item["w"] * SIZE[0], item["h"] * SIZE[1]
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
