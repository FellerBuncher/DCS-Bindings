"""Copy generated pages into DCS Kneeboard folders without ever surprising the user."""
from __future__ import annotations

import filecmp
import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

REPLACE, SKIP, RENAME = "replace", "skip", "rename"


@dataclass
class InstallItem:
    source: Path
    target: Path
    status: str = "new"          # new / identical / conflict
    resolution: str = SKIP       # only consulted for conflicts


def plan(copies: list[tuple[Path, Path]]) -> list[InstallItem]:
    items = []
    for source, target in copies:
        item = InstallItem(Path(source), Path(target))
        if item.target.exists():
            same = item.target.is_file() and filecmp.cmp(item.source, item.target, shallow=False)
            item.status = "identical" if same else "conflict"
        items.append(item)
    return items


def free_name(target: Path) -> Path:
    number = 2
    while True:
        candidate = target.with_name(f"{target.stem} ({number}){target.suffix}")
        if not candidate.exists():
            return candidate
        number += 1


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_manifest(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def execute(items: list[InstallItem], manifest: Path) -> dict[str, list[str]]:
    """Perform the plan. Failures are collected, never raised."""
    report: dict[str, list[str]] = {"installed": [], "replaced": [], "renamed": [],
                                    "skipped": [], "unchanged": [], "failed": []}
    installed = _read_manifest(manifest)
    for item in items:
        target = item.target
        try:
            if item.status == "identical":
                report["unchanged"].append(str(target))
                installed[str(target)] = _digest(target)
                continue
            outcome = "installed"
            # Re-check: a file may have appeared since the plan was shown.
            if target.exists():
                if item.status == "conflict" and item.resolution == REPLACE:
                    outcome = "replaced"
                elif item.status == "conflict" and item.resolution == RENAME:
                    target, outcome = free_name(target), "renamed"
                else:
                    report["skipped"].append(str(target))
                    continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".tmp")
            shutil.copyfile(item.source, temporary)
            os.replace(temporary, target)
            installed[str(target)] = _digest(target)
            report[outcome].append(str(target))
        except OSError as exc:
            report["failed"].append(f"{target}: {exc}")
    try:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(installed, indent=1), encoding="utf-8")
    except OSError as exc:
        report["failed"].append(f"install record not saved: {exc}")
    return report


def stale_files(manifest: Path, folders: set[Path], current: set[Path]) -> list[Path]:
    """Pages this app installed earlier that are no longer produced.

    A file the user has changed since is not reported.
    """
    result = []
    for name, digest in _read_manifest(manifest).items():
        path = Path(name)
        if path.parent in folders and path not in current and path.is_file() \
                and path.suffix == ".png" and _digest(path) == digest:
            result.append(path)
    return result
