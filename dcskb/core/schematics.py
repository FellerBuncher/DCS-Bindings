"""Built-in vector diagrams with exact control positions.

A schematic gives callouts without needing a photo. Each builder returns an
image plus ``{DCS key: (x, y)}`` normalised to 0..1.
"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

from . import panel as panel_drawing

SIZE = panel_drawing.SIZE


def _hat(spots: dict, cx: int, cy: int, keys: list[str], press: str = "", gap: int = 46) -> None:
    for key, (dx, dy) in zip(keys, ((0, -1), (1, 0), (0, 1), (-1, 0))):
        spots[key] = (cx + dx * gap, cy + dy * gap)
    if press:
        spots[press] = (cx, cy)


def _numbers(first: int) -> list[str]:
    return [f"JOY_BTN{n}" for n in range(first, first + 4)]


_POV = [f"JOY_BTN_POV1_{d}" for d in "URDL"]


def _hat_ring(draw, cx, cy, line, r=70):
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=line, width=3)


def mfd(draw: ImageDraw.ImageDraw, line, fill) -> dict:
    draw.rounded_rectangle((60, 110, 840, 890), 40, fill=fill, outline=line, width=5)
    draw.rectangle((220, 270, 680, 730), outline=line, width=4)
    spots = {}
    steps = [298, 374, 450, 526, 602]
    for i, v in enumerate(steps):
        spots[f"JOY_BTN{1 + i}"] = (v, 175)             # top, left to right
        spots[f"JOY_BTN{6 + i}"] = (775, v + 50)        # right, top to bottom
        spots[f"JOY_BTN{11 + i}"] = (900 - v, 825)      # bottom, right to left
        spots[f"JOY_BTN{16 + i}"] = (125, 950 - v)      # left, bottom to top
    corners = [(125, 170), (125, 245), (775, 170), (775, 245),
               (775, 755), (775, 830), (125, 755), (125, 830)]
    for n, xy in enumerate(corners, 21):
        spots[f"JOY_BTN{n}"] = xy
    return spots


def warthog_stick(draw: ImageDraw.ImageDraw, line, fill) -> dict:
    draw.polygon([(210, 80), (690, 80), (760, 300), (610, 470), (590, 800), (660, 930),
                  (250, 930), (320, 790), (300, 470), (140, 300)], fill=fill, outline=line, width=5)
    draw.rectangle((190, 930, 720, 975), fill=fill, outline=line, width=4)
    spots: dict = {}
    for cx, cy in ((355, 170), (560, 170), (255, 330), (400, 430)):
        _hat_ring(draw, cx, cy, line)
    _hat(spots, 355, 170, _POV)                                   # trim hat
    _hat(spots, 560, 170, _numbers(7))                            # TMS
    _hat(spots, 255, 330, _numbers(11))                           # DMS
    _hat(spots, 400, 430, _numbers(15), press="JOY_BTN19", gap=58)  # CMS
    spots.update({"JOY_BTN2": (680, 285), "JOY_BTN5": (470, 590), "JOY_BTN3": (340, 640),
                  "JOY_BTN1": (565, 430), "JOY_BTN6": (565, 500), "JOY_BTN4": (440, 840)})
    return spots


def warthog_throttle(draw: ImageDraw.ImageDraw, line, fill) -> dict:
    draw.rounded_rectangle((40, 30, 860, 560), 70, fill=fill, outline=line, width=5)
    draw.line((450, 50, 450, 540), fill=line, width=3)
    draw.rounded_rectangle((40, 600, 860, 975), 24, fill=fill, outline=line, width=5)
    spots: dict = {}
    _hat_ring(draw, 150, 150, line)
    _hat(spots, 150, 150, _POV)                                   # coolie hat
    _hat(spots, 320, 150, _numbers(3), press="JOY_BTN2")          # MIC switch
    spots.update({
        "JOY_X": (130, 300), "JOY_Y": (190, 300), "JOY_BTN1": (160, 360),
        "JOY_BTN7": (310, 280), "JOY_BTN8": (310, 340),
        "JOY_BTN9": (310, 410), "JOY_BTN10": (310, 470),
        "JOY_BTN11": (150, 430), "JOY_BTN12": (150, 490),
        "JOY_BTN13": (560, 130), "JOY_BTN14": (560, 190), "JOY_BTN15": (560, 320),
        "JOY_RZ": (700, 260), "JOY_Z": (790, 260),
        # base panel
        "JOY_BTN16": (100, 660), "JOY_BTN17": (170, 660),
        "JOY_BTN31": (260, 640), "JOY_BTN18": (260, 700),
        "JOY_BTN32": (340, 640), "JOY_BTN19": (340, 700),
        "JOY_BTN20": (450, 670), "JOY_BTN21": (560, 660),
        "JOY_BTN22": (680, 640), "JOY_BTN23": (680, 710),
        "JOY_BTN24": (120, 800), "JOY_BTN25": (230, 800),
        "JOY_BTN26": (370, 810), "JOY_BTN27": (470, 780), "JOY_BTN28": (470, 840),
        "JOY_BTN30": (600, 800), "JOY_BTN29": (670, 800), "JOY_SLIDER1": (790, 800),
    })
    return spots


def custom_panel(panel: dict, names: dict, line=(90, 100, 110), fill=(210, 214, 218),
                 text=(20, 24, 28), drawing: list | None = None,
                 sides=None, box=None) -> tuple[Image.Image, dict]:
    """Draw a user-designed button box: its drawing, or just its control positions.

    ``sides`` are shown around the front; by default those with something on them. ``box``
    gives the sizes of the faces; by default as the drawing says.
    """
    from .render import font

    original = drawing = drawing or panel_drawing.from_panel(panel)
    box = box or panel_drawing.box_of(drawing)
    drawing = panel_drawing.objects_of(drawing)
    sides = panel_drawing.sides(drawing, box) if sides is None else set(sides)
    sides = sides - set(box["hidden"])
    area = panel_drawing.sheet(sides, box)
    # The faces take the box's colour; on a dark one, lines and lettering turn light.
    body, surface, ink = box["colour"], fill, line      # ink: marks on a control's own face
    if body:
        surface = body
        text = _on(body, text)
        if text == (255, 255, 255):
            line = (205, 210, 216)
    left, top = -area[0], -area[1]
    image = Image.new("RGBA", area[2:], (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    # A picture with big faces is shrunk further on the page: write larger.
    zoom = max(1.0, area[2] / 1340, area[3] / 1440)
    face = font(round(24 * zoom))
    right, bottom = left + box["width"], top + box["height"]
    corner = None if box["corner"] is None else panel_drawing.CORNERS[box["corner"]]
    round_front, round_side = (36, 18) if corner is None else (corner, corner)
    strips = {"top": (left + 8, 8, right - 8, top + 4),
              "bottom": (left + 8, bottom - 4, right - 8, area[3] - 8),
              "left": (8, top + 8, left + 4, bottom - 8),
              "right": (right - 4, top + 8, area[2] - 8, bottom - 8)}
    for side in panel_drawing.SIDES:
        if side in sides:
            x0, y0, x1, y1 = strips[side]
            draw.rounded_rectangle((x0, y0, x1, y1), min(round_side, (x1 - x0) / 2, (y1 - y0) / 2),
                                   fill=surface, outline=line, width=3)
            draw.text((x0 + 14, y0 + 10), side.upper(), font=font(round(20 * zoom)), fill=line)
    draw.rounded_rectangle((left + 8, top + 8, right - 8, bottom - 8), round_front, fill=surface,
                           outline=line, width=5)
    drawing = [panel_drawing.shifted(item, area) for item in drawing]
    shapes = [o for o in drawing if o["type"] in panel_drawing.SHAPE_TYPES]
    for item in shapes:                                  # plain shapes lie underneath
        _shape(draw, item, line, _on(item.get("fill"), text), face)
    for item in drawing:
        if item["type"] in panel_drawing.CONTROL_TYPES:
            # A caption on a filled shape must stay readable.
            left, _, right, bottom = panel_drawing.box(item)
            under = _fill_at(shapes, (left + right) / 2, bottom + 22)
            _control(draw, item, names, line, fill, _on(under, text), face, ink)
    # Callouts are fractions of the whole picture.
    marked = {k: (x, y) for k, (x, y, _) in panel.items()}
    marked.update({k: (x, y) for k, (x, y, _) in panel_drawing.spots(original).items()})
    spots = {k: ((x * SIZE[0] - area[0]) / area[2], (y * SIZE[1] - area[1]) / area[3])
             for k, (x, y) in marked.items()}
    return image, spots


def _on(colour: str | None, default):
    """Black or white, whichever reads on this colour; ``default`` without one."""
    if not colour:
        return default
    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return (20, 24, 28) if red * .299 + green * .587 + blue * .114 > 140 else (255, 255, 255)


def _fill_at(shapes: list, x: float, y: float) -> str | None:
    """The colour of the topmost filled shape at a point."""
    for item in reversed(shapes):
        left, top, right, bottom = panel_drawing.box(item)
        if item.get("fill") and left <= x <= right and top <= y <= bottom and (
                item["type"] != "poly" or panel_drawing.inside(panel_drawing.path(item), x, y)):
            return item["fill"]
    return None


def _shape(draw, item: dict, line, text, face) -> None:
    from .render import fit

    left, top, right, bottom = panel_drawing.box(item)
    outline, filling = item.get("colour") or line, item.get("fill")
    caption = ((left + right) / 2, top + 22)             # just inside the top edge
    if item["type"] in panel_drawing.PATH_TYPES:
        points = panel_drawing.path(item)
        if item["type"] == "poly":
            if filling:
                draw.polygon(points, fill=filling)
            draw.line([*points, *points[:2]], fill=outline, width=4, joint="curve")
            if not panel_drawing.inside(points, *caption):
                caption = ((left + right) / 2, (top + bottom) / 2)
        else:
            draw.line(points, fill=outline, width=4, joint="curve")
            for x, y in (points[0], points[-1]):
                draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=outline)
            caption = ((left + right) / 2, max(22, top - 18))
    elif item["type"] == "circle":
        draw.ellipse((left, top, right, bottom), fill=filling, outline=outline, width=4)
    else:
        radius = min(panel_drawing.CORNERS[item["corner"]], (right - left) / 2, (bottom - top) / 2)
        draw.rounded_rectangle((left, top, right, bottom), radius, fill=filling, outline=outline,
                               width=4)
    if item["text"]:
        width = right - left - 16
        if item["type"] == "line":                       # a flat line has no width to fit in
            width = max(width, 200)
        draw.text(caption, fit(item["text"], face, width), font=face, fill=text, anchor="mm")


def _control(draw, item: dict, names: dict, line, fill, text, face, ink) -> None:
    from .render import fit, font

    left, top, right, bottom = panel_drawing.box(item)
    cx, cy = (left + right) / 2, (top + bottom) / 2
    w, h = right - left, bottom - top
    kind = item["type"]
    colour = item.get("colour")
    body, part = colour or fill, colour or line      # cap or face; lever or handle
    mark = _on(colour, ink)                          # pointer drawn on the body
    if kind == "button":
        draw.ellipse((left, top, right, bottom), fill=body, outline=line, width=5)
        draw.ellipse((left + w * .18, top + h * .18, right - w * .18, bottom - h * .18),
                     outline=mark, width=3)
    elif kind == "knob":                                # encoder: turns for ever, no pointer
        r = min(w, h) * .36
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=body, outline=line, width=5)
        for degrees in range(0, 360, 20):                    # knurled edge
            angle = math.radians(degrees)
            dx, dy = math.cos(angle), math.sin(angle)
            draw.line((cx + dx * r * .72, cy + dy * r * .72, cx + dx * r * .92,
                       cy + dy * r * .92), fill=mark, width=3)
        for side in (-1, 1):                                 # it can be turned both ways
            box = (cx - r * 1.3, cy - r * 1.3, cx + r * 1.3, cy + r * 1.3)
            start, end = (230, 262) if side < 0 else (278, 310)
            draw.arc(box, start, end, fill=line, width=5)
            tip = math.radians(start if side < 0 else end)
            x, y = cx + math.cos(tip) * r * 1.3, cy + math.sin(tip) * r * 1.3
            along = tip + side * math.pi / 2                 # direction of travel
            draw.polygon([(x + math.cos(along) * 12, y + math.sin(along) * 12),
                          (x + math.cos(tip) * 9, y + math.sin(tip) * 9),
                          (x - math.cos(tip) * 9, y - math.sin(tip) * 9)], fill=line)
    elif kind == "pot":                                  # potmeter: pointer and two end stops
        r = min(w, h) * .36
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=body, outline=line, width=5)
        draw.line((cx, cy - r * .2, cx, cy - r), fill=mark, width=7)        # pointer
        for degrees in range(-225, 46, 45):                                  # scale
            angle = math.radians(degrees)
            dx, dy = math.cos(angle), math.sin(angle)
            longer = 1.5 if degrees in (-225, 45) else 1.36
            draw.line((cx + dx * r * 1.14, cy + dy * r * 1.14, cx + dx * r * longer,
                       cy + dy * r * longer), fill=line, width=4)
    elif kind == "dial":                                 # a selector with numbered positions
        positions = item["positions"]
        r = min(w, h) * .27
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=body, outline=line, width=5)
        small = font(24 if positions <= 12 else 18)
        for index in range(positions):
            angle = panel_drawing.dial_angle(index, positions)
            reach = panel_drawing.dial_radius(index, positions)
            dx, dy = math.cos(angle), math.sin(angle)
            draw.line((cx + dx * r * 1.08, cy + dy * r * 1.08,
                       cx + dx * r * 1.28, cy + dy * r * 1.28), fill=line, width=4)
            draw.text((cx + dx * w * reach, cy + dy * h * reach), str(index + 1), font=small,
                      fill=text, anchor="mm")
            if index == 0:                               # the pointer rests on position 1
                draw.line((cx, cy, cx + dx * r * .95, cy + dy * r * .95), fill=mark, width=8)
    elif kind == "slider":
        flat = panel_drawing.horizontal(item)
        draw.rounded_rectangle((left, top, right, bottom), min(w, h) * .25, outline=line, width=4)
        length, across = (w, h) if flat else (h, w)

        def at(along, side):                             # along the track / across it
            return (left + along, cy + side) if flat else (cx + side, top + along)

        draw.line((at(length * .1, 0), at(length * .9, 0)), fill=line, width=7)
        for step in range(5):
            along = length * (.1 + .2 * step)
            draw.line((at(along, across * .2), at(along, across * .34)), fill=line, width=3)
        first, second = at(length * .28 - 11, -across * .34), at(length * .28 + 11, across * .34)
        draw.rounded_rectangle((*map(min, first, second), *map(max, first, second)), 6,
                               fill=part, outline=line, width=2)
    else:                                                # a lever in a slotted plate
        draw.rounded_rectangle((left, top, right, bottom), min(w, h) * .3, outline=line, width=4)
        flat = panel_drawing.horizontal(item)            # mounted sideways: up is to the left
        length, across = (w, h) if flat else (h, w)

        def at(along, side=0):                           # from the centre, along the slot
            return (cx + along, cy + side) if flat else (cx + side, cy + along)

        slot = across * .11
        draw.rounded_rectangle((*at(-length * .36, -slot), *at(length * .36, slot)), slot,
                               outline=line, width=3)
        lever = -length * .2 if kind == "switch2" else 0
        r = min(across * .3, length * .16)
        draw.line((*at(0), *at(lever)), fill=line, width=int(slot))
        x, y = at(lever)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=part, outline=line, width=2)
        marks = (-.37, .37) if kind == "switch2" else (-.37, 0, .37)
        for mark in marks:
            x, y = at(length * mark)
            draw.line((x, top - 10, x, top - 2) if flat else (left - 10, y, left - 2, y),
                      fill=line, width=4)
    caption = item["text"] or " / ".join(names[k] for k in item["inputs"].values() if names.get(k))
    if caption:
        room = max(150 * face.size / 24, w + 40)
        draw.text((cx, bottom + 22 + (face.size - 24) / 2), fit(caption, face, room), font=face,
                  fill=text,
                  anchor="mm")


BUILDERS = {"mfd": mfd, "warthog_stick": warthog_stick, "warthog_throttle": warthog_throttle}


def build(layout: str, line=(90, 100, 110), fill=(210, 214, 218),
          background=(255, 255, 255, 0)) -> tuple[Image.Image, dict] | None:
    builder = BUILDERS.get(layout)
    if not builder:
        return None
    image = Image.new("RGBA", SIZE, background)
    spots = builder(ImageDraw.Draw(image), line, fill)
    return image, {k: (x / SIZE[0], y / SIZE[1]) for k, (x, y) in spots.items()}
