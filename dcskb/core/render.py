"""Render kneeboard pages (3:4 portrait, 1536x2048) with Pillow."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import schematics
from .naming import key_label, key_sort

WIDTH, HEIGHT = 1536, 2048
MARGIN = 36
CALLOUT_LIMIT = 22          # more bound controls than this: numbered badges only

THEMES = {
    "day": {"bg": (244, 242, 234), "text": (20, 24, 28), "muted": (92, 98, 104),
            "accent": (16, 74, 122), "on_accent": (255, 255, 255), "rule": (200, 198, 188),
            "stripe": (232, 229, 218), "line": (200, 70, 30), "shape": (212, 214, 214),
            "outline": (95, 102, 110), "badge": (200, 70, 30), "on_badge": (255, 255, 255)},
    "night": {"bg": (10, 13, 16), "text": (196, 222, 200), "muted": (118, 140, 126),
              "accent": (24, 58, 44), "on_accent": (170, 240, 190), "rule": (44, 56, 52),
              "stripe": (19, 26, 28), "line": (214, 150, 40), "shape": (30, 38, 42),
              "outline": (84, 104, 96), "badge": (214, 150, 40), "on_badge": (12, 12, 12)},
}


@dataclass
class Row:
    key: str
    control: str                 # physical control name ("" if unknown)
    actions: list[str] = field(default_factory=list)


@dataclass
class PageSet:
    aircraft: str
    hardware: str
    grip: str
    rows: list[Row]
    image: Path | None = None
    hotspots: dict = field(default_factory=dict)   # user callouts on the photo
    layout: str = ""                               # built-in schematic id
    prefer_photo: bool = False
    panel: dict = field(default_factory=dict)      # custom button box layout
    names: dict = field(default_factory=dict)      # control names for the panel
    views: list = field(default_factory=list)      # [(image path, {key: point}), ...]
    position: str = ""                             # which of several like controllers
    drawing: list = field(default_factory=list)    # shapes and controls of a button box


@lru_cache(maxsize=64)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    names = (["bahnschrift.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
             if bold else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"])
    for name in names:
        try:
            loaded = ImageFont.truetype(name, size)
        except OSError:
            continue
        if bold and name == "bahnschrift.ttf":
            try:
                loaded.set_variation_by_name("Bold")
            except (OSError, ValueError):
                pass
        return loaded
    return ImageFont.load_default(size)


@lru_cache(maxsize=8)
def symbol_font(size: int) -> ImageFont.FreeTypeFont:
    for name in ("seguisym.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return font(size)


def wrap(text: str, face, width: int, max_lines: int = 3) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if face.getlength(trial) <= width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] += "…"
    return [fit(line, face, width) for line in lines]


def fit(text: str, face, width: int) -> str:
    if face.getlength(text) <= width:
        return text
    while text and face.getlength(text + "…") > width:
        text = text[:-1]
    return text + "…"


def badge_text(key: str) -> str:
    label = key_label(key)
    if label.startswith("Btn "):
        return label[4:].replace(" (off)", "*")
    if label.startswith("POV"):
        arrows = {"Up": "↑", "Right": "→", "Down": "↓", "Left": "←", "Up-Right": "↗",
                  "Down-Right": "↘", "Down-Left": "↙", "Up-Left": "↖"}
        return arrows.get(label.split()[-1], "?")
    return label.replace(" Axis", "").replace("Slider ", "S")


def _badge(draw, xy, text, theme, radius=25):
    x, y = xy
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=theme["badge"],
                 outline=theme["bg"], width=3)
    size = 28 if len(text) <= 2 else 21
    # The condensed bold face has no arrow glyphs.
    face = symbol_font(size) if any(ord(c) > 0x2000 for c in text) else font(size, True)
    draw.text((x, y), text, font=face, fill=theme["on_badge"], anchor="mm")


def _header(draw, theme, spec: PageSet, page: int, pages: int) -> int:
    draw.rectangle((0, 0, WIDTH, 176), fill=theme["accent"])
    draw.text((MARGIN, 22), fit(spec.aircraft, font(70, True), WIDTH - 360),
              font=font(70, True), fill=theme["on_accent"])
    draw.text((WIDTH - MARGIN, 40), f"{page} / {pages}", font=font(44, True),
              fill=theme["on_accent"], anchor="ra")
    detail = spec.hardware + (f"   •   Grip: {spec.grip}" if spec.grip else "")
    room = WIDTH - 2 * MARGIN
    if spec.position:               # large and boxed: it tells like pages apart at a glance
        face = font(40, True)
        text = fit(spec.position.upper(), face, 560)
        wide = int(face.getlength(text)) + 40
        left = WIDTH - MARGIN - wide
        draw.rounded_rectangle((left, 104, WIDTH - MARGIN, 164), 10, fill=theme["on_accent"])
        draw.text((left + wide / 2, 134), text, font=face, fill=theme["accent"], anchor="mm")
        room -= wide + 24
    draw.text((MARGIN, 114), fit(detail, font(34), room), font=font(34), fill=theme["on_accent"])
    return 196


def _diagram_source(spec: PageSet, theme) -> tuple[Image.Image, dict] | None:
    """Pick user-annotated photo, schematic, or plain photo, in that order."""
    photo = None
    if spec.image:
        try:
            photo = Image.open(spec.image).convert("RGBA")
        except (OSError, ValueError, Image.DecompressionBombError):
            photo = None
    if photo and (spec.hotspots or spec.prefer_photo):
        return photo, spec.hotspots
    if spec.panel or spec.drawing:
        return schematics.custom_panel(spec.panel, spec.names, theme["outline"], theme["shape"],
                                       theme["text"], spec.drawing)
    drawn = schematics.build(spec.layout, theme["outline"], theme["shape"])
    if drawn:
        return drawn
    return (photo, {}) if photo else None


def _paste_fitted(page, image, box) -> tuple[int, int, int, int]:
    left, top, right, bottom = box
    scale = min((right - left) / image.width, (bottom - top) / image.height)
    size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    resized = image.resize(size, Image.LANCZOS)
    x = left + (right - left - size[0]) // 2
    y = top + (bottom - top - size[1]) // 2
    page.paste(resized, (x, y), resized)
    return x, y, size[0], size[1]


def _diagram(page, draw, theme, spec: PageSet, top: int) -> int:
    source = _diagram_source(spec, theme)
    if not source:
        return top
    image, spots = source
    bound = [r for r in spec.rows if r.key in spots]
    if bound and len(bound) <= CALLOUT_LIMIT:
        return _callouts(page, draw, theme, image, spots, bound, top)
    height = 1060 if bound else 780
    x, y, w, h = _paste_fitted(page, image, (MARGIN, top, WIDTH - MARGIN, top + height))
    for row in bound:
        sx, sy = spots[row.key]
        _badge(draw, (x + sx * w, y + sy * h), badge_text(row.key), theme)
    return y + h + 24


def _callouts(page, draw, theme, image, spots, bound, top) -> int:
    """Image in the middle, labelled boxes with leader lines on both sides."""
    height, column = 1120, 440
    x, y, w, h = _paste_fitted(page, image,
                               (MARGIN + column + 30, top, WIDTH - MARGIN - column - 30, top + height))
    points = {r.key: (x + spots[r.key][0] * w, y + spots[r.key][1] * h) for r in bound}
    ordered = sorted(bound, key=lambda r: points[r.key][0])
    half = (len(ordered) + 1) // 2
    title, body = font(23, True), font(29)
    box_h = 108
    for side, group in (("left", ordered[:half]), ("right", ordered[half:])):
        group = sorted(group, key=lambda r: points[r.key][1])
        if not group:
            continue
        step = min(height / len(group), 170)
        start = top + (height - step * len(group)) / 2
        bx = MARGIN if side == "left" else WIDTH - MARGIN - column
        for i, row in enumerate(group):
            by = start + i * step + (step - box_h) / 2
            anchor = (bx + column if side == "left" else bx, by + box_h / 2)
            elbow = (anchor[0] + (22 if side == "left" else -22), anchor[1])
            draw.line((anchor, elbow, points[row.key]), fill=theme["line"], width=3)
            draw.rounded_rectangle((bx, by, bx + column, by + box_h), 10,
                                   fill=theme["stripe"], outline=theme["line"], width=2)
            heading = f"{key_label(row.key)}  {row.control}".strip()
            draw.text((bx + 12, by + 6), fit(heading, title, column - 24),
                      font=title, fill=theme["muted"])
            lines = wrap(" / ".join(row.actions), body, column - 24, 2)
            for n, line in enumerate(lines):
                draw.text((bx + 12, by + 33 + n * 32), line, font=body, fill=theme["text"])
    for row in bound:
        _badge(draw, points[row.key], badge_text(row.key), theme, 23)
    return top + height + 24


# --- legend table ------------------------------------------------------------
COL_KEY, COL_CONTROL = 190, 400
ACTION_X = MARGIN + COL_KEY + COL_CONTROL
LINE = 40


def _layout_row(row: Row) -> tuple[list[str], list[str], int]:
    control = wrap(row.control or "—", font(29), COL_CONTROL - 24, 2)
    actions = [line for action in row.actions
               for line in wrap(action, font(32), WIDTH - ACTION_X - MARGIN - 12, 2)]
    return control, actions, max(len(control), len(actions), 1) * LINE + 14


def _table_header(draw, theme, y: int) -> int:
    draw.rectangle((MARGIN, y, WIDTH - MARGIN, y + 48), fill=theme["accent"])
    for x, text in ((MARGIN, "INPUT"), (MARGIN + COL_KEY, "CONTROL"), (ACTION_X, "FUNCTION")):
        draw.text((x + 12, y + 8), text, font=font(28, True), fill=theme["on_accent"])
    return y + 48


def _new_page(theme):
    page = Image.new("RGB", (WIDTH, HEIGHT), theme["bg"])
    return page, ImageDraw.Draw(page)


def _guide_views(spec: PageSet, theme) -> list:
    """Drawings with marked controls: the player's own first, else a built-in diagram."""
    views = []
    for path, points in spec.views:
        try:
            views.append((Image.open(path).convert("RGBA"), points))
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    if not views:
        source = _diagram_source(spec, theme)
        if source and source[1]:
            views.append(source)
    keys = {r.key for r in spec.rows}
    return [(image, points) for image, points in views if keys & set(points)]


def _too_crowded(spec: PageSet, views: list) -> bool:
    """A wide panel full of keys: arrows from both sides would only tangle."""
    keys = {r.key for r in spec.rows}
    return any(image.width > 1.8 * image.height and len(keys & set(points)) > CALLOUT_LIMIT
               for image, points in views)


def render_pages(spec: PageSet, style: str = "day", layout: str = "table"
                 ) -> list[Image.Image]:
    """``layout``: "guide" (labels around the drawing) or "table" (callouts and legend)."""
    if layout == "guide":
        from .guide import render_guide
        views = _guide_views(spec, THEMES.get(style, THEMES["day"]))
        # Without a marked drawing, or on a crowded wide panel, use the table.
        if views and not _too_crowded(spec, views):
            return render_guide(spec, views, style)
    theme = THEMES.get(style, THEMES["day"])
    rows = sorted(spec.rows, key=lambda r: key_sort(r.key))
    bottom = HEIGHT - 60

    pages = []
    page, draw = _new_page(theme)
    y = _diagram(page, draw, theme, spec, 196)
    pages.append(page)
    table_open = False
    stripe = False
    for row in rows:
        control, actions, height = _layout_row(row)
        needed = height + (0 if table_open else 48)
        if y + needed > bottom:
            page, draw = _new_page(theme)
            pages.append(page)
            y, table_open = 196, False
        if not table_open:
            y, table_open = _table_header(draw, theme, y), True
        stripe = not stripe
        if stripe:
            draw.rectangle((MARGIN, y, WIDTH - MARGIN, y + height), fill=theme["stripe"])
        draw.text((MARGIN + 12, y + 7), key_label(row.key), font=font(31, True), fill=theme["text"])
        for n, line in enumerate(control):
            draw.text((MARGIN + COL_KEY + 12, y + 8 + n * LINE), line,
                      font=font(29), fill=theme["muted"])
        for n, line in enumerate(actions):
            draw.text((ACTION_X + 12, y + 5 + n * LINE), line, font=font(32), fill=theme["text"])
        y += height
        draw.line((MARGIN, y, WIDTH - MARGIN, y), fill=theme["rule"], width=1)

    for number, image in enumerate(pages, 1):
        pen = ImageDraw.Draw(image)
        _header(pen, theme, spec, number, len(pages))
        pen.text((WIDTH - MARGIN, HEIGHT - 20), "DCS-Bindings",
                 font=font(22), fill=theme["muted"], anchor="rd")
    return pages
