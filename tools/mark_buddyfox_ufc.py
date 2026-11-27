"""Name the keys of the Buddy-Fox A-10C UFC and mark them on its product photo.

    python tools/mark_buddyfox_ufc.py

Needs the 2000x871 product photo already in the picture folder (Image Review > search). Key names
go into the hardware database; the callouts go into your settings, which are backed up first.
Button numbers come from real A-10C bindings; COM SEC, ECCM and IDM (23, 26, 27) follow from the
row order of their neighbours.
"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

from PIL import Image

from dcskb.core.service import KneeboardService
from dcskb.core.storage import Config

CROP = (150, 125, 1700, 765)          # trims the white margin around the panel
UP_DOWN = ("Up", "Down")

# button: (name, x, y) in pixels of the 2000x871 photo
KEYS = {
    1: ("STEER Up", 305, 222), 6: ("STEER Down", 275, 283),
    2: ("Key 1", 422, 190), 3: ("Key 2", 500, 201), 9: ("Key 3", 577, 214),
    4: ("Key 4", 384, 268), 5: ("Key 5", 458, 282), 11: ("Key 6", 535, 297),
    7: ("Key 7", 340, 351), 8: ("Key 8", 413, 367), 13: ("Key 9", 493, 384),
    12: ("Key 0", 620, 313), 10: ("HACK", 659, 227), 15: ("FUNC", 745, 241),
    16: ("ENT", 866, 262), 17: ("LTR", 706, 329), 18: ("MK", 797, 347),
    14: ("SPC", 575, 399), 19: ("CLR", 661, 421), 20: ("ALT ALRT", 757, 440),
    21: ("Master Caution", 1072, 312),
    22: ("COM 1", 935, 387), 23: ("COM SEC", 1035, 408), 24: ("IFF", 1140, 428),
    25: ("COM 2", 897, 487), 26: ("ECCM", 998, 508), 27: ("IDM", 1108, 532),
    28: ("DATA Up", 1318, 330), 31: ("DATA Down", 1297, 410),
    29: ("SEL Up", 1480, 358), 32: ("SEL Down", 1459, 441),
    30: ("DEPR Up", 1611, 455), 33: ("DEPR Down", 1592, 543),
    34: ("INTEN Left", 1292, 549), 35: ("INTEN Right", 1385, 568),
}


def main() -> int:
    config = Config()
    service = KneeboardService(config)
    photo = None
    for path in service.images.files("hw:a10c_ufc"):
        with Image.open(path) as picture:
            if picture.size == (2000, 871):
                photo = path
    if photo is None:
        print("The product photo is not in your picture folder yet.")
        return 1

    database_path = root / "dcskb" / "data" / "hardware.json"
    database = json.loads(database_path.read_text(encoding="utf-8"))
    entry = next(c for c in database["components"] if c["id"] == "a10c_ufc")
    entry["controls"] = {f"JOY_BTN{n}": name for n, (name, _, _) in sorted(KEYS.items())}
    database_path.write_text(json.dumps(database, indent=1), encoding="utf-8")

    if config.path.is_file():
        shutil.copy2(config.path,
                     config.path.with_name(f"config.before-ufc-marks-{int(time.time())}.json"))
    with tempfile.TemporaryDirectory() as folder, Image.open(photo) as picture:
        cropped = Path(folder) / "ufc.png"
        picture.crop(CROP).save(cropped)
        stored = service.images.upload("hw:a10c_ufc", cropped)      # also selects it
    left, top, right, bottom = CROP
    points = {f"JOY_BTN{n}": [round((x - left) / (right - left), 4),
                              round((y - top) / (bottom - top), 4)]
              for n, (_, x, y) in KEYS.items()}
    service.write_hotspots("hw:a10c_ufc", stored, points)
    config.save()
    print(f"{len(points)} keys marked on {stored.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
