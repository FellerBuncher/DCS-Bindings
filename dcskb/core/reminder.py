"""One printable PDF that says which grips to fit for each module."""
from __future__ import annotations

import hashlib
import io
import json
import os
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw

from .. import APP_NAME
from .installer import free_name
from .render import font, wrap

FILE_NAME = f"{APP_NAME} - Grips per module.pdf"
WIDTH, HEIGHT = 1240, 1754                  # A4 at 150 dpi
MARGIN = 80
LINE = 32
COLUMNS = (("MODULE", 270), ("USE", 245), ("STICK GRIP", 225), ("COLLECTIVE GRIP", 340))
LOGO = Path(__file__).resolve().parent.parent / "data" / "logo.png"
NAVY, INK, STRIPE = (20, 41, 74), (20, 22, 26), (236, 240, 245)


Row = tuple[str, str, str, str]      # module, throttle/collective, stick grip, collective grip
Section = tuple[str, list[Row]]
HEADING, BAND = 56, 46
BOTTOM = HEIGHT - MARGIN - 40


def _new_page() -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    page = Image.new("RGB", (WIDTH, HEIGHT), "white")
    draw = ImageDraw.Draw(page)
    left = MARGIN
    if LOGO.is_file():
        with Image.open(LOGO) as source:
            logo = source.convert("RGBA").resize((130, 130), Image.LANCZOS)
        page.paste(logo, (MARGIN, 50), logo)
        left += 160
    draw.text((left, 60), "Which grip for which module", font=font(50, True), fill=NAVY)
    draw.text((left, 130), f"{APP_NAME}  •  {date.today():%d %B %Y}", font=font(26), fill=INK)
    return page, draw, 196


def _section_header(draw, title: str, y: int) -> int:
    draw.text((MARGIN, y + 8), title.upper(), font=font(34, True), fill=NAVY)
    y += HEADING
    draw.rectangle((MARGIN, y, WIDTH - MARGIN, y + BAND), fill=NAVY)
    x = MARGIN
    for name, width in COLUMNS:
        draw.text((x + 14, y + 9), name, font=font(24, True), fill="white")
        x += width
    return y + BAND


def _cells(row: Row) -> tuple[list, int]:
    cells = []
    for index, (text, (_, width)) in enumerate(zip(row, COLUMNS)):
        face = font(25, index == 0)
        text = "—" if text == "None" else text
        cells.append((face, wrap(text, face, width - 28, 3)))
    return cells, max(len(lines) for _, lines in cells) * LINE + 8


def render(sections: list[Section]) -> list[Image.Image]:
    """One table per section (planes, helicopters); empty sections are left out."""
    page, draw, y = _new_page()
    pages = [page]
    for title, rows in sections:
        if not rows:
            continue
        # Keep a table together when a page can hold it; never strand its heading.
        whole = HEADING + BAND + sum(_cells(row)[1] for row in rows)
        needed = whole if 196 + whole <= BOTTOM else HEADING + BAND + _cells(rows[0])[1]
        if y + needed > BOTTOM:
            page, draw, y = _new_page()
            pages.append(page)
        y = _section_header(draw, title, y)
        stripe = False
        for row in rows:
            cells, height = _cells(row)
            if y + height > BOTTOM:
                page, draw, y = _new_page()
                pages.append(page)
                y = _section_header(draw, f"{title} (continued)", y)
            stripe = not stripe
            if stripe:
                draw.rectangle((MARGIN, y, WIDTH - MARGIN, y + height), fill=STRIPE)
            x = MARGIN
            for (face, lines), (_, width) in zip(cells, COLUMNS):
                for number, line in enumerate(lines):
                    draw.text((x + 14, y + 2 + number * LINE), line, font=face, fill=INK)
                x += width
            y += height
            draw.line((MARGIN, y, WIDTH - MARGIN, y), fill=(190, 198, 208), width=1)
        y += 18
    if not any(rows for _, rows in sections):
        draw.text((MARGIN, y), "No grip assignments yet.", font=font(28), fill=INK)
    else:
        draw.text((MARGIN, y - 8), "—  no grip chosen for this module", font=font(22),
                  fill=(100, 108, 118))
    return pages


def write(sections: list[Section], folder: Path, record: Path) -> Path:
    """Save the PDF in ``folder``.

    The file this app wrote earlier is replaced; a file of the same name that it
    did not write (or that was changed since) is left alone and a new name used.
    """
    buffer = io.BytesIO()
    pages = render(sections)
    pages[0].save(buffer, "PDF", resolution=150, save_all=True, append_images=pages[1:])
    data = buffer.getvalue()

    try:
        written = json.loads(record.read_text(encoding="utf-8"))
        written = written if isinstance(written, dict) else {}
    except (OSError, ValueError):
        written = {}
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / FILE_NAME
    if target.exists():
        ours = target.is_file() and \
            written.get(str(target)) == hashlib.sha256(target.read_bytes()).hexdigest()
        if not ours:
            previous = [Path(p) for p, digest in written.items() if Path(p).parent == folder
                        and Path(p).is_file()
                        and hashlib.sha256(Path(p).read_bytes()).hexdigest() == digest]
            target = previous[-1] if previous else free_name(target)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, target)
    written.pop(str(target), None)
    written[str(target)] = hashlib.sha256(data).hexdigest()
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(written, indent=1), encoding="utf-8")
    return target
