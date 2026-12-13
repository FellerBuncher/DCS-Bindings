"""Flight-guide page style: the hardware drawing in the middle, one label per physical switch
with an arrow to it, and modifier combinations in red underneath."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from . import panel
from .naming import key_label, key_sort
from .render import HEIGHT, MARGIN, THEMES, WIDTH, PageSet, Row, fit, font, wrap

TOP, BOTTOM = 232, HEIGHT - 40
COLUMN = 424                        # label column width
GAP = 26                            # minimum space between labels
MAX_LINES = 8                       # a shared label never grows beyond this
TITLE_LINE, TEXT_LINE = 37, 40
TITLE_SIZE, TEXT_SIZE = 30, 32
RED = {"day": (205, 20, 20), "night": (255, 92, 80)}
PAPER = {"day": (255, 255, 255), "night": (10, 13, 16)}
INK = {"day": (18, 18, 20), "night": (196, 222, 200)}

_DIRECTION = re.compile(r"^(?P<group>.+?)\s+(?P<way>Up|Mid|Down|Left|Right|Fwd|Aft|Press|Pos \d{1,2})$")
_ARROWS = {"Up": "↑", "Mid": "Mid", "Down": "↓", "Left": "←", "Right": "→", "Fwd": "Fwd", "Aft": "Aft",
           "Press": "Press", **{f"Pos {n}": str(n) for n in range(1, 31)}}
_ORDER = list(_ARROWS)
_LONG = {"TMS": "Target management switch (TMS)", "DMS": "Data management switch (DMS)",
         "CMS": "Countermeasures switch (CMS)", "MIC": "Mic switch"}


@dataclass
class Label:
    title: str
    point: tuple[float, float]                 # 0..1 on the drawing
    lines: list[tuple[str, str]] = field(default_factory=list)    # (prefix, function)
    keys: list[str] = field(default_factory=list)


def _plain(row: Row) -> list[str]:
    return [a for a in row.actions if not a.startswith("[")]


def _group_of(row: Row) -> tuple[str, str]:
    match = _DIRECTION.match(row.control or "")
    if match:
        return match["group"], match["way"]
    return row.control or key_label(row.key), ""


def build_labels(rows: list[Row], points: dict) -> list[Label]:
    """One label per switch: directions of a hat or rocker share it."""
    groups: dict[str, list[tuple[str, Row]]] = {}
    for row in rows:
        if row.key in points and _plain(row):
            group, way = _group_of(row)
            groups.setdefault(group, []).append((way, row))
    labels: list[Label] = []
    for group, members in groups.items():
        members.sort(key=lambda m: (_ORDER.index(m[0]) if m[0] in _ORDER else -1,
                                    key_sort(m[1].key)))
        xs = [points[r.key][0] for _, r in members]
        ys = [points[r.key][1] for _, r in members]
        point = (sum(xs) / len(xs), sum(ys) / len(ys))
        lines = [(_ARROWS.get(way, ""), " / ".join(_plain(row))) for way, row in members]
        title = _LONG.get(group, group)
        keys = [r.key for _, r in members]
        # Separate names marked at the same spot (e.g. one switch, two positions).
        twin = next((l for l in labels if math.dist(l.point, point) < 0.012
                     and len(l.lines) + len(lines) <= MAX_LINES), None)
        if twin:
            twin.lines = [(p or twin.title, t) for p, t in twin.lines]
            twin.lines += [(p or title, t) for p, t in lines]
            twin.keys += keys
            twin.title = _common_title(twin.title, title)
        else:
            labels.append(Label(title, point, lines, keys))
    return labels


def _common_title(first: str, second: str) -> str:
    words = []
    for a, b in zip(first.split(), second.split()):
        if a != b:
            break
        words.append(a)
    return " ".join(words) or f"{first} / {second}"


def _symbol_font(size: int, text: str):
    from .render import symbol_font
    return symbol_font(size) if any(ord(c) > 0x2000 for c in text) else font(size, True)


def _layout(label: Label) -> tuple[list[str], list[tuple[str, list[str]]], int]:
    title = wrap(label.title + ":", font(TITLE_SIZE, True), COLUMN, 2)
    body = []
    for prefix, text in label.lines:
        if prefix and prefix.startswith(label.title):
            prefix = prefix[len(label.title):].strip()
        lead = f"{prefix}  " if prefix else ""
        indent = int(_symbol_font(TITLE_SIZE, lead).getlength(lead)) if lead else 0
        indent = min(indent, COLUMN // 2)
        body.append((fit(lead, _symbol_font(TITLE_SIZE, lead), indent + 1) if lead else "",
                     wrap(text, font(TEXT_SIZE), COLUMN - indent, 3)))
    height = len(title) * TITLE_LINE + sum(len(lines) for _, lines in body) * TEXT_LINE + 10
    return title, body, height


def _stack(items: list, top: int, bottom: int) -> list[tuple[float, object]]:
    """Place (wanted_y, height, payload) without overlap, near their wanted height."""
    items = sorted(items, key=lambda i: i[0])
    positions = []
    cursor = top
    for wanted, height, _ in items:
        y = max(cursor, wanted - height / 2)
        positions.append(y)
        cursor = y + height + GAP
    limit = bottom
    for index in range(len(items) - 1, -1, -1):
        positions[index] = min(positions[index], limit - items[index][1])
        limit = positions[index] - GAP
    return [(y, item[2]) for y, item in zip(positions, items)]


def _arrow(draw, start, end, colour, halo=None):
    if halo:                                     # keeps the line visible across a coloured box
        draw.line((start, end), fill=halo, width=9)
    draw.line((start, end), fill=colour, width=3)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    head = [end]
    for side in (-0.42, 0.42):
        head.append((end[0] - 24 * math.cos(angle + side), end[1] - 24 * math.sin(angle + side)))
    draw.polygon(head, fill=colour)


def _split_columns(labels: list[Label]) -> tuple[list, list]:
    """Left/right by position, then balanced so neither side gets overloaded."""
    ordered = sorted(labels, key=lambda l: l.point[0])
    heights = [_layout(l)[2] + GAP for l in ordered]
    total, running, cut = sum(heights), 0, 0
    while cut < len(ordered) and running + heights[cut] / 2 <= total / 2:
        running += heights[cut]
        cut += 1
    return ordered[:cut], ordered[cut:]


def _page(spec: PageSet, style: str):
    ink = INK[style]
    page = Image.new("RGB", (WIDTH, HEIGHT), PAPER[style])
    draw = ImageDraw.Draw(page)
    title_face = font(72)
    title = fit(spec.aircraft.upper(), title_face, WIDTH - 2 * MARGIN - 120)
    draw.text((MARGIN, 24), title, font=title_face, fill=ink)
    draw.line((MARGIN, 112, MARGIN + title_face.getlength(title), 112), fill=ink, width=5)
    detail = spec.hardware + (f"  –  {spec.grip}" if spec.grip else "")
    face = font(36, True)
    position, badge = "", 0
    if spec.position:
        position = fit(spec.position.upper(), font(40, True), 560)
        badge = int(font(40, True).getlength(position)) + 44
    detail = fit(detail, face, WIDTH - 2 * MARGIN - 40 - (badge + 20 if badge else 0))
    end = MARGIN + face.getlength(detail) + 36
    draw.rectangle((MARGIN, 134, end, 196), outline=ink, width=4)
    draw.text((MARGIN + 18, 165), detail, font=face, fill=ink, anchor="lm")
    if position:                    # filled: it tells like pages apart at a glance
        draw.rectangle((end + 20, 134, end + 20 + badge, 196), fill=RED[style])
        draw.text((end + 20 + badge / 2, 165), position, font=font(40, True),
                  fill=PAPER[style], anchor="mm")
    return page, draw


def _fits(group: list[Label], available: int) -> bool:
    return sum(_layout(l)[2] + GAP for l in group) - GAP <= available


def render_guide(spec: PageSet, views: list[tuple[Image.Image, dict]], style: str = "day"
                 ) -> list[Image.Image]:
    """``views`` are (drawing, {key: (x, y)}) pairs; each starts its own page."""
    style = style if style in PAPER else "day"
    ink, red = INK[style], RED[style]
    rows = sorted(spec.rows, key=lambda r: key_sort(r.key))

    combos, placed = [], set()
    for _, points in views:
        placed.update(points)
    names = {r.key: r.control or key_label(r.key) for r in rows}
    for row in rows:
        for action in row.actions:
            if action.startswith("["):
                prefix, _, function = action.rpartition("] + ")
                combos.append(f"{prefix.replace('[', '').replace(']', '')} + {names[row.key]}: {function}")
    others = [f"{names[r.key]}: {' / '.join(_plain(r))}"
              for r in rows if r.key not in placed and _plain(r)]

    halo = PAPER[style] if panel.box_of(spec.drawing)["colour"] else None

    pages: list = []
    for number, (drawing, points) in enumerate(views):
        # Show each switch on the first drawing that has it.
        earlier = set().union(*(p for _, p in views[:number])) if number else set()
        pending = build_labels([r for r in rows if r.key not in earlier], points)
        while pending:
            batch = list(pending)
            while True:
                left, right = _split_columns(batch)
                if len(batch) <= 1 or (_fits(left, BOTTOM - TOP) and _fits(right, BOTTOM - TOP)):
                    break
                batch = batch[:-1]
            pending = pending[len(batch):]
            page, draw = _page(spec, style)

            area = (MARGIN + COLUMN - 16, TOP, WIDTH - MARGIN - COLUMN + 16, BOTTOM - 200)
            scale = min((area[2] - area[0]) / drawing.width, (area[3] - area[1]) / drawing.height)
            size = (max(1, int(drawing.width * scale)), max(1, int(drawing.height * scale)))
            resized = drawing.convert("RGBA").resize(size, Image.LANCZOS)
            x0 = (WIDTH - size[0]) // 2
            y0 = area[1] + (area[3] - area[1] - size[1]) // 2
            page.paste(resized, (x0, y0), resized)

            used_bottom = y0 + size[1]
            for side, group in (("left", left), ("right", right)):
                items = []
                for label in group:
                    layout = _layout(label)
                    # Spread labels over the page; arrows converge on the drawing.
                    wanted = TOP + 180 + label.point[1] * (BOTTOM - TOP - 420)
                    items.append((wanted, layout[2], (label, layout)))
                for y, (label, (title, body, height)) in _stack(items, TOP, BOTTOM):
                    used_bottom = max(used_bottom, y + height)
                    right_side = side == "right"
                    edge = WIDTH - MARGIN if right_side else MARGIN
                    anchor = "ra" if right_side else "la"
                    cursor = y
                    for line in title:
                        draw.text((edge, cursor), line, font=font(TITLE_SIZE, True), fill=ink,
                                  anchor=anchor)
                        cursor += TITLE_LINE
                    for lead, lines in body:
                        face = _symbol_font(TITLE_SIZE, lead)
                        indent = face.getlength(lead) if lead else 0
                        widest = max(font(TEXT_SIZE).getlength(t) for t in lines)
                        start = edge - widest - indent if right_side else edge
                        if lead:
                            draw.text((start, cursor + 2), lead, font=face, fill=ink)
                        for line in lines:
                            draw.text((start + indent, cursor), line, font=font(TEXT_SIZE),
                                      fill=ink)
                            cursor += TEXT_LINE
                    rule = y + height
                    inner = edge - COLUMN if right_side else edge + COLUMN
                    draw.line((min(edge, inner), rule, max(edge, inner), rule), fill=ink, width=2)
                    target = (x0 + label.point[0] * size[0], y0 + label.point[1] * size[1])
                    _arrow(draw, (inner, rule), target, ink, halo)
            pages.append([page, draw, used_bottom])

    # Modifier combinations (red) and controls that are not marked on a drawing.
    notes = [(text, red) for text in combos] + [(text, ink) for text in others]
    face = font(30, True)
    queue = [(line, colour) for text, colour in notes
             for line in wrap(text, face, WIDTH - 2 * MARGIN, 2)]
    y = pages[-1][2] + 40 if pages else BOTTOM
    while queue:
        if not pages or y + 40 > BOTTOM:
            page, draw = _page(spec, style)
            pages.append([page, draw, TOP])
            y = TOP
        line, colour = queue.pop(0)
        pages[-1][1].text((WIDTH / 2, y), line, font=face, fill=colour, anchor="ma")
        y += 40

    for number, (_, draw, _) in enumerate(pages, 1):
        draw.text((WIDTH - MARGIN, 40), f"{number} / {len(pages)}", font=font(40, True),
                  fill=THEMES[style]["muted"], anchor="ra")
    return [page for page, _, _ in pages]
