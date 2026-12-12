"""What the last generation made, so that unchanged pages are kept and changes can be shown."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

from .render import PageSet

# Raise this whenever pages are drawn differently, so that old ones are redone.
PAGE_VERSION = 2
FILE = "last_pages.json"


def _stamp(path) -> list:
    """A picture counts as changed when its file does."""
    if not path:
        return []
    try:
        state = Path(path).stat()
    except OSError:
        return [str(path)]
    return [str(path), state.st_size, state.st_mtime_ns]


def spec_data(spec: PageSet) -> dict:
    """Everything about one controller that ends up on its pages."""
    data = asdict(spec)
    data["image"] = _stamp(spec.image)
    data["views"] = [[_stamp(path), points] for path, points in spec.views]
    data["rows"] = sorted(data["rows"], key=lambda r: r["key"])
    return data


def signature(*parts) -> str:
    text = json.dumps([PAGE_VERSION, *parts], sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(home: Path) -> dict:
    """``{output folder: {module folder: {"jobs": [...], "bindings": {...}}}}``"""
    try:
        data = json.loads((Path(home) / FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(home: Path, data: dict) -> None:
    Path(home).mkdir(parents=True, exist_ok=True)
    path = Path(home) / FILE
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def intact(folder: Path, job: dict) -> bool:
    """Are this job's pages still there, as they were written?"""
    try:
        return bool(job["files"]) and all(
            (folder / name).stat().st_size == size for name, size in job["files"])
    except (OSError, KeyError, TypeError, ValueError):
        return False


def differences(before: dict, after: dict) -> list[str]:
    """Readable changes between two ``{controller: {input: function}}``."""
    lines = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old is None:
            lines.append(f"{name}: new on the pages ({len(new)} bindings)")
        elif new is None:
            lines.append(f"{name}: no longer on the pages")
        else:
            for key in sorted(set(old) | set(new)):
                if key not in old:
                    lines.append(f"{name}, {key}: added “{new[key]}”")
                elif key not in new:
                    lines.append(f"{name}, {key}: removed “{old[key]}”")
                elif old[key] != new[key]:
                    lines.append(f"{name}, {key}: “{old[key]}” → “{new[key]}”")
    return lines
