"""Set up Warthog stick and throttle drawings from your own copy of an A-10C guide.

    python tools/import_warthog_drawings.py "<DCS A-10C Warthog Guide.pdf>"

Uses pages 8 and 9. Only crop areas and control positions are stored in this file; the artwork is
read from your PDF into your private settings folder and is never part of the application.
Coordinates refer to the page rendered 2000 pixels wide.
"""
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw
from PySide6.QtGui import QGuiApplication
from PySide6.QtPdf import QPdfDocument

from dcskb.core.storage import Config
from dcskb.core.service import KneeboardService
from dcskb.ui.pdf_import import render_page

SCALE = 2          # render at 4000 px, coordinates are given for 2000 px


def numbers(first, count):
    return [f"JOY_BTN{n}" for n in range(first, first + count)]


POV = [f"JOY_BTN_POV1_{d}" for d in "URDL"]


def at(point, keys):
    return {key: point for key in keys}


STICK = dict(
    page=8, crop=(704, 212, 1348, 916),
    lines=[(620, 212, 975, 212), (975, 212, 1046, 291), (1590, 212, 1210, 212),
           (1210, 212, 1146, 249), (1590, 360, 1295, 360), (1295, 360, 1163, 351),
           (1590, 508, 1295, 508), (1295, 508, 1092, 372), (1590, 656, 1268, 656),
           (1268, 656, 1074, 515), (1590, 803, 1055, 803), (1055, 803, 958, 741),
           (620, 398, 928, 398), (928, 398, 1019, 460), (620, 585, 910, 585),
           (910, 585, 1068, 703)],
    boxes=[(600, 180, 975, 209), (600, 350, 900, 394), (600, 550, 912, 581),
           (1190, 180, 1600, 209), (1232, 278, 1600, 357), (1240, 452, 1600, 505),
           (1262, 598, 1600, 653), (1345, 715, 1600, 800),
           # leftover arrowheads and line ends
           (990, 436, 1013, 458), (1038, 676, 1068, 704), (1178, 212, 1348, 244)],
    points={
        **at((1043, 291), ["JOY_BTN2"]), **at((1124, 258), POV),
        **at((1158, 351), numbers(11, 4)), **at((1074, 364), numbers(7, 4)),
        **at((1070, 514), numbers(15, 4) + ["JOY_BTN19"]), **at((950, 741), ["JOY_BTN5"]),
        **at((1021, 462), ["JOY_BTN1", "JOY_BTN6"]), **at((1076, 708), ["JOY_BTN3"]),
        **at((1090, 625), ["JOY_BTN4"]),       # pinky lever: not drawn, approximate
    },
)

HANDLE = dict(
    page=9, crop=(428, 362, 893, 810),
    lines=[(200, 385, 478, 385), (478, 385, 720, 524), (200, 485, 466, 487),
           (200, 585, 428, 585), (428, 585, 482, 592), (200, 685, 416, 685),
           (416, 685, 480, 661), (200, 786, 450, 786), (450, 786, 472, 735),
           (1122, 385, 900, 385), (900, 385, 783, 523), (1122, 482, 868, 480),
           (1122, 580, 897, 580), (897, 580, 886, 503)],
    boxes=[(190, 330, 440, 382), (190, 505, 429, 683), (190, 735, 441, 783),
           (862, 335, 1130, 381), (893, 430, 1130, 478), (893, 485, 1130, 578),
           # ends of long printed labels and leftover arrowheads
           (428, 362, 500, 384), (425, 532, 448, 562), (425, 604, 440, 660),
           (446, 474, 466, 500), (428, 478, 450, 490), (428, 583, 462, 597),
           (428, 656, 441, 678), (438, 756, 460, 782), (884, 477, 893, 488),
           (883, 528, 893, 562)],
    points={
        **at((722, 524), POV), **at((478, 490), numbers(2, 5)),
        **at((492, 592), numbers(7, 2)), **at((486, 660), numbers(9, 2)),
        **at((474, 732), numbers(11, 2)), **at((780, 523), ["JOY_BTN1", "JOY_X", "JOY_Y"]),
        **at((860, 478), ["JOY_BTN15"]), **at((884, 500), numbers(13, 2)),
    },
)

PANEL = dict(
    page=9, crop=(1257, 214, 1731, 915),
    lines=[(1561, 195, 1561, 254), (1649, 195, 1649, 254), (1652, 379, 1740, 379),
           (1625, 497, 1740, 497), (1712, 560, 1740, 560), (1626, 620, 1740, 620),
           (1250, 570, 1284, 570), (1250, 772, 1352, 772), (1456, 783, 1456, 925),
           (1556, 830, 1556, 925), (1630, 775, 1740, 775)],
    boxes=[],
    points={
        "JOY_BTN16": (1562, 297), "JOY_BTN17": (1646, 297),
        **at((1562, 419), ["JOY_BTN18", "JOY_BTN31"]),
        **at((1649, 419), ["JOY_BTN19", "JOY_BTN32"]),
        "JOY_BTN20": (1606, 502), "JOY_BTN21": (1609, 624),
        **at((1312, 570), numbers(22, 2)), "JOY_SLIDER1": (1690, 575),
        "JOY_BTN24": (1360, 766), "JOY_BTN25": (1450, 766), "JOY_BTN26": (1546, 764),
        **at((1610, 766), numbers(27, 2)),
        "JOY_BTN30": (1405, 600), "JOY_BTN29": (1465, 600),
        "JOY_RZ": (1405, 480), "JOY_Z": (1465, 480),
    },
)

TARGETS = [
    # (picture owner, callout set, drawings)
    ("grip:grip_tm_warthog", "tm_warthog_stick+grip_tm_warthog", [STICK]),
    ("hw:tm_warthog_throttle", "hw:tm_warthog_throttle", [HANDLE, PANEL]),
]


def cut(page: Image.Image, spec: dict) -> tuple[Image.Image, dict]:
    """Remove printed labels and leader lines, crop, and rebase the control positions."""
    image = page.copy()
    draw = ImageDraw.Draw(image)
    for box in spec["boxes"]:
        draw.rectangle([v * SCALE for v in box], fill="white")
    for line in spec["lines"]:
        draw.line([v * SCALE for v in line], fill="white", width=6 * SCALE)
    left, top, right, bottom = spec["crop"]
    image = image.crop((left * SCALE, top * SCALE, right * SCALE, bottom * SCALE))
    points = {key: [round((x - left) / (right - left), 4), round((y - top) / (bottom - top), 4)]
              for key, (x, y) in spec["points"].items()}
    return image, points


def main() -> int:
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        print(__doc__)
        return 2
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    document = QPdfDocument(None)
    if document.load(sys.argv[1]) != QPdfDocument.Error.None_ or document.pageCount() < 9:
        print("Could not read pages 8 and 9 of that PDF.")
        return 1

    config = Config()
    if config.path.is_file():
        backup = config.path.with_name(f"config.before-drawings-{int(time.time())}.json")
        shutil.copy2(config.path, backup)
        print(f"Settings backed up to {backup}")
    service = KneeboardService(config)

    with tempfile.TemporaryDirectory() as folder:
        pages = {}
        for number in (8, 9):
            path = Path(folder) / f"p{number}.png"
            render_page(document, number - 1, 2000 * SCALE).save(str(path))
            pages[number] = Image.open(path).convert("RGB")
        for image_id, callout_id, drawings in TARGETS:
            added = []
            for index, spec in enumerate(drawings):
                image, points = cut(pages[spec["page"]], spec)
                path = Path(folder) / f"drawing{len(added)}_{index}.png"
                image.save(path)
                stored = service.images.upload(image_id, path)
                service.write_hotspots(callout_id, stored, points)
                added.append(stored)
            service.images.select(image_id, added[0])
            print(f"{image_id}: {len(added)} drawing(s) set up")
    config.save()
    return 0


if __name__ == "__main__":
    sys.exit(main())
