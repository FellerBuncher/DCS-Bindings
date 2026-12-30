"""Ask GitHub whether there is a newer release. Nothing is downloaded or installed.

Only public releases can be seen: the app has no GitHub login and must not contain one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import requests

from .. import __version__
from .images import HEADERS

REPOSITORY = "FellerBuncher/DCS-Bindings"        # where the releases are published
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
TIMEOUT = 5


@dataclass(frozen=True)
class Release:
    version: str
    page: str


def parse(version: str) -> tuple[int, ...] | None:
    """'v1.4.0' -> (1, 4); None when it is not a plain version number."""
    if not re.fullmatch(r"v?\d{1,6}(\.\d{1,6}){0,3}", version):
        return None
    numbers = [int(n) for n in version.lstrip("v").split(".")]
    while numbers and not numbers[-1]:
        numbers.pop()                            # 1.4 and 1.4.0 are the same version
    return tuple(numbers)


def newer_release(current: str = __version__) -> Release | None:
    """The latest release if it is newer than ``current``. Raises ValueError if unknown."""
    try:
        response = requests.get(LATEST, timeout=TIMEOUT, headers={
            **HEADERS, "Accept": "application/vnd.github+json"})
        if response.status_code == 404:
            raise ValueError("no public release was found on GitHub")
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as exc:
        raise ValueError(f"GitHub could not be reached ({type(exc).__name__})") from exc
    tag = str(data.get("tag_name", "")) if isinstance(data, dict) else ""
    latest = parse(tag)
    if latest is None:
        raise ValueError("GitHub gave no usable version number")
    if latest <= (parse(current) or ()):
        return None
    # The address is built here, not taken from the answer: it is opened in the browser.
    return Release(tag.lstrip("v"), f"https://github.com/{REPOSITORY}/releases/tag/{tag}")
