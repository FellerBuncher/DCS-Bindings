"""Built-in vector diagrams with exact control positions.

A schematic gives callouts without needing a photo. Each builder returns an
image plus ``{DCS key: (x, y)}`` normalised to 0..1.
"""
from __future__ import annotations

from PIL import Image, ImageDraw

SIZE = (900, 1000)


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
                 text=(20, 24, 28)) -> tuple[Image.Image, dict]:
    """Draw a user-designed button box from its control positions."""
    from .render import fit, font

    image = Image.new("RGBA", SIZE, (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8, 8, SIZE[0] - 8, SIZE[1] - 8), 36, fill=fill, outline=line, width=5)
    spots = {}
    face = font(24)
    for key, (x, y, shape) in panel.items():
        px, py = x * SIZE[0], y * SIZE[1]
        spots[key] = (x, y)
        if shape == "toggle":
            draw.rounded_rectangle((px - 26, py - 44, px + 26, py + 44), 12, outline=line, width=4)
        elif shape == "rotary":
            draw.ellipse((px - 40, py - 40, px + 40, py + 40), outline=line, width=4)
            for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
                draw.line((px + dx * 40, py + dy * 40, px + dx * 52, py + dy * 52),
                          fill=line, width=4)
        else:
            draw.ellipse((px - 34, py - 34, px + 34, py + 34), outline=line, width=4)
        if names.get(key):
            draw.text((px, py + 62), fit(names[key], face, 150), font=face, fill=text, anchor="mm")
    return image, spots


BUILDERS = {"mfd": mfd, "warthog_stick": warthog_stick, "warthog_throttle": warthog_throttle}


def build(layout: str, line=(90, 100, 110), fill=(210, 214, 218),
          background=(255, 255, 255, 0)) -> tuple[Image.Image, dict] | None:
    builder = BUILDERS.get(layout)
    if not builder:
        return None
    image = Image.new("RGBA", SIZE, background)
    spots = builder(ImageDraw.Draw(image), line, fill)
    return image, {k: (x / SIZE[0], y / SIZE[1]) for k, (x, y) in spots.items()}
