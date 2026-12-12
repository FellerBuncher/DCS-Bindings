"""Several controllers on shared kneeboard pages: each gets a small drawing and a compact list,
flowed down one or two columns, so that small devices do not cost a page each."""
from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from .naming import key_label, key_sort
from .render import (HEIGHT, MARGIN, THEMES, WIDTH, PageSet, Row, _badge, _diagram_source,
                     badge_text, fit, font, wrap)

DRAWING_HEIGHTS = {"none": 0, "small": 300, "medium": 480, "large": 760}
DRAWING_NAMES = {"none": "No drawing", "small": "Small", "medium": "Medium", "large": "Large"}
TEXT_SIZES = {"small": 23, "normal": 28, "large": 34}
TEXT_NAMES = {"small": "Small text", "normal": "Normal text", "large": "Large text"}
TOP, BOTTOM = 150, HEIGHT - 44
GAP = 30                                  # between columns
HEADING = 58


@dataclass
class Member:
    spec: PageSet
    drawing: str = "medium"


class _Flow:
    """A cursor that runs down the columns and on to new pages."""

    def __init__(self, theme: dict, columns: int):
        self.theme, self.columns = theme, columns
        self.width = (WIDTH - 2 * MARGIN - GAP * (columns - 1)) // columns
        self.pages: list = []
        self.column, self.y = 0, TOP
        self._new_page()

    def _new_page(self):
        page = Image.new("RGB", (WIDTH, HEIGHT), self.theme["bg"])
        self.pages.append(page)
        self.page, self.draw = page, ImageDraw.Draw(page)

    @property
    def x(self) -> int:
        return MARGIN + self.column * (self.width + GAP)

    def advance(self):
        self.column, self.y = self.column + 1, TOP
        if self.column >= self.columns:
            self.column = 0
            self._new_page()


def _heading(flow: _Flow, spec: PageSet, continued: bool):
    theme = flow.theme
    x, y, width = flow.x, flow.y, flow.width
    flow.draw.rectangle((x, y, x + width, y + HEADING - 8), fill=theme["accent"])
    right = x + width - 10
    if spec.position:
        face = font(28, True)
        text = fit(spec.position.upper(), face, width // 2)
        wide = int(face.getlength(text)) + 24
        flow.draw.rounded_rectangle((right - wide, y + 6, right, y + HEADING - 14), 8,
                                    fill=theme["on_accent"])
        flow.draw.text((right - wide / 2, y + 25), text, font=face, fill=theme["accent"],
                       anchor="mm")
        right -= wide + 12
    name = spec.hardware + (f" – {spec.grip}" if spec.grip else "") + \
        ("  (cont.)" if continued else "")
    face = font(30, True)
    flow.draw.text((x + 12, y + 25), fit(name, face, right - x - 14), font=face,
                   fill=theme["on_accent"], anchor="lm")
    flow.y += HEADING


def _drawing(spec: PageSet, theme: dict, width: int, height: int):
    """The drawing scaled to fit, with the bound controls on it, or None if nothing to mark."""
    if not height:
        return None
    source = _diagram_source(spec, theme)
    if not source:
        return None
    image, spots = source
    bound = [r for r in spec.rows if r.key in spots]
    if not bound:
        return None
    scale = min(width / image.width, height / image.height)
    size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    return image.resize(size, Image.LANCZOS), [(r.key, spots[r.key]) for r in bound]


def _paste(flow: _Flow, drawing):
    image, marks = drawing
    left = flow.x + (flow.width - image.width) // 2
    top = flow.y + 6
    flow.page.paste(image, (left, top), image)
    radius = max(15, min(23, int(min(image.size) * 0.04)))
    for key, (sx, sy) in marks:
        _badge(flow.draw, (left + sx * image.width, top + sy * image.height), badge_text(key),
               flow.theme, radius)
    flow.y += image.height + 16


def _layout(row: Row, width: int, size: int, drawn: bool):
    """Columns of text for one binding and the height they need.

    A control name must not cost a line: without a column of its own it goes behind the first
    line when there is room, and is otherwise left to the drawing if there is one.
    """
    key_width = int(size * 4.6)
    control_width = int(width * 0.26) if width > 900 else 0      # its own column when wide
    action_width = width - key_width - control_width - 24
    face, small = font(size), font(int(size * 0.82))
    keys = wrap(key_label(row.key), font(size, True), key_width - 8, 2)
    control, above, behind = [], [], ""
    actions = [line for action in row.actions for line in wrap(action, face, action_width, 2)]
    if row.control:
        if control_width:
            control = wrap(row.control, small, control_width - 12, 2)
        elif actions and face.getlength(actions[0]) + small.getlength(row.control) + 30 \
                <= action_width:
            behind = row.control
        elif not drawn:
            above = wrap(row.control, small, action_width, 1)
    line = int(size * 1.28)
    lines = max(len(keys), len(control), len(above) + len(actions), 1)
    return keys, control, above, behind, actions, key_width, control_width, line, lines * line + 10


def _row(flow: _Flow, layout, size: int, stripe: bool):
    keys, control, above, behind, actions, key_width, control_width, line, height = layout
    theme, x, y = flow.theme, flow.x, flow.y
    if stripe:
        flow.draw.rectangle((x, y, x + flow.width, y + height), fill=theme["stripe"])
    for n, text in enumerate(keys):
        flow.draw.text((x + 8, y + 4 + n * line), text, font=font(size, True), fill=theme["text"])
    small = font(int(size * 0.82))
    for n, text in enumerate(control):
        flow.draw.text((x + key_width + 8, y + 6 + n * line), text, font=small,
                       fill=theme["muted"])
    left = x + key_width + control_width + 8
    cursor = y + 4
    for text in above:
        flow.draw.text((left, cursor + 2), text, font=small, fill=theme["muted"])
        cursor += line
    if behind:
        flow.draw.text((x + flow.width - 10, cursor + 5), behind, font=small, fill=theme["muted"],
                       anchor="ra")
    for text in actions:
        flow.draw.text((left, cursor), text, font=font(size), fill=theme["text"])
        cursor += line
    flow.y += height
    flow.draw.line((x, flow.y, x + flow.width, flow.y), fill=theme["rule"], width=1)


def render_combined(aircraft: str, title: str, members: list[Member], style: str = "day",
                    columns: int = 2, text: str = "normal") -> list[Image.Image]:
    theme = THEMES.get(style, THEMES["day"])
    size = TEXT_SIZES.get(text, TEXT_SIZES["normal"])
    flow = _Flow(theme, 1 if columns == 1 else 2)
    room = BOTTOM - TOP
    for member in members:
        spec = member.spec
        if not spec.rows:
            continue
        ordered = sorted(spec.rows, key=lambda r: key_sort(r.key))
        drawing = _drawing(spec, theme, flow.width,
                           min(DRAWING_HEIGHTS.get(member.drawing, 480), room - HEADING - 160))
        rows = [_layout(r, flow.width, size, drawing is not None) for r in ordered]
        first = rows[0][-1]
        above = HEADING + (drawing[0].height + 16 if drawing else 0)
        whole = above + sum(r[-1] for r in rows)
        left = BOTTOM - flow.y
        # Keep a controller in one piece by moving to the next column of this page; a new
        # page is only started when not even its beginning fits.
        if flow.y > TOP and ((whole > left and whole <= room and flow.column + 1 < flow.columns)
                             or above + first > left):
            flow.advance()
        _heading(flow, spec, False)
        if drawing:
            _paste(flow, drawing)
        for number, layout in enumerate(rows):
            if flow.y + layout[-1] > BOTTOM:
                flow.advance()
                _heading(flow, spec, True)
            _row(flow, layout, size, number % 2 == 0)
        flow.y += 26

    for number, page in enumerate(flow.pages, 1):
        draw = ImageDraw.Draw(page)
        draw.rectangle((0, 0, WIDTH, TOP - 20), fill=theme["accent"])
        face = font(58, True)
        draw.text((MARGIN, 14), fit(aircraft, face, WIDTH - 330), font=face, fill=theme["on_accent"])
        draw.text((MARGIN, 86), fit(title, font(30), WIDTH - 2 * MARGIN), font=font(30),
                  fill=theme["on_accent"])
        draw.text((WIDTH - MARGIN, 30), f"{number} / {len(flow.pages)}", font=font(40, True),
                  fill=theme["on_accent"], anchor="ra")
        draw.text((WIDTH - MARGIN, HEIGHT - 12), "DCS-Bindings", font=font(22),
                  fill=theme["muted"], anchor="rd")
    return flow.pages
