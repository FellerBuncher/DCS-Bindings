"""Human-friendly names for actions, keys and physical controls."""
from __future__ import annotations

import re

_REPLACEMENTS = (
    (r"\s*\((?:Press|press) to shoot\)", ""),
    (r"\bSECOND DETENT\b", "2nd Detent"),
    (r"\bFIRST DETENT\b", "1st Detent"),
    (r"\bForward\b|\bFWD\b", "Fwd"),
    (r"\s+", " "),
)
_DIRECTIONS = {"U": "Up", "UR": "Up-Right", "R": "Right", "DR": "Down-Right",
               "D": "Down", "DL": "Down-Left", "L": "Left", "UL": "Up-Left"}
_AXES = {"JOY_X": "X Axis", "JOY_Y": "Y Axis", "JOY_Z": "Z Axis", "JOY_RX": "RX Axis",
         "JOY_RY": "RY Axis", "JOY_RZ": "RZ Axis"}

_HANDS_ON = re.compile(r"\bhotas\b|\bstick\b|\bthrottles?\b|\bcyclic\b|\bcollective\b|"
                       r"\bcontrol column\b|\bgrips?\b", re.I)


def is_hands_on(categories: list[str]) -> bool:
    """Whether DCS files a function under the stick, throttle or collective."""
    return any(_HANDS_ON.search(c) for c in categories)


def normalize_action(name: str) -> str:
    for pattern, replacement in _REPLACEMENTS:
        name = re.sub(pattern, replacement, name)
    return name.strip()


def key_label(key: str) -> str:
    """JOY_BTN5 -> 'Btn 5', JOY_BTN_POV1_U -> 'POV1 Up'."""
    if match := re.fullmatch(r"JOY_BTN(\d+)", key):
        return f"Btn {match[1]}"
    if match := re.fullmatch(r"JOY_BTN_POV(\d+)_(\w+)", key):
        return f"POV{match[1]} {_DIRECTIONS.get(match[2], match[2])}"
    if match := re.fullmatch(r"JOY_SLIDER(\d+)", key):
        return f"Slider {match[1]}"
    if match := re.fullmatch(r"JOY_BTN(\d+)_OFF", key):
        return f"Btn {match[1]} (off)"
    return _AXES.get(key, key.replace("JOY_", ""))


def key_sort(key: str) -> tuple:
    if match := re.fullmatch(r"JOY_BTN(\d+)(_OFF)?", key):
        return (0, int(match[1]), key)
    if key.startswith("JOY_BTN_POV"):
        order = list(_DIRECTIONS)
        direction = key.rsplit("_", 1)[-1]
        return (1, order.index(direction) if direction in order else 99, key)
    return (2, 0, key)
