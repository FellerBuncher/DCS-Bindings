"""Back up DCS's whole controls folder (``Config\\Input``) to a zip file and put it back.

A restore first saves the present state as another backup, so it can itself be undone.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .cleanup import _long, dcs_running
from .models import DcsInstallation
from .modules import module_info

MANIFEST = "backup.json"
PREFIX = "Input/"
SCHEMA = 1
MAX_FILE, MAX_TOTAL = 10 * 1024 * 1024, 500 * 1024 * 1024


@dataclass
class Backup:
    path: Path
    created: str                     # "2026-12-03 14:00:00"
    note: str
    installation: str
    files: dict = field(default_factory=dict)        # relative path -> sha256

    @property
    def aircraft(self) -> list[str]:
        return sorted({_folder(name) for name in self.files if _folder(name)})


@dataclass
class Difference:
    """How one aircraft folder differs from the backup."""
    folder: str
    name: str
    changed: list[str] = field(default_factory=list)     # differs now
    missing: list[str] = field(default_factory=list)     # in the backup only
    added: list[str] = field(default_factory=list)       # created since the backup
    same: int = 0

    @property
    def identical(self) -> bool:
        return not (self.changed or self.missing or self.added)


def _folder(relative: str) -> str:
    return relative.split("/", 1)[0] if "/" in relative else ""


def folder_title(folder: str) -> str:
    if not folder:
        return "General files"
    info = module_info(folder)
    return info[0] if info else folder


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _present(root: Path) -> dict[str, Path]:
    """Every file under the input folder. DCS file names easily pass 260 characters."""
    base = str(_long(root))
    found = {}
    for current, _, names in os.walk(base):
        for name in names:
            full = os.path.join(current, name)
            found[os.path.relpath(full, base).replace(os.sep, "/")] = Path(full)
    return found


def create(installation: DcsInstallation, folder: Path, note: str = "") -> Backup:
    root = installation.input_dir
    if not root.is_dir():
        raise ValueError(f"there is no controls folder at {root}")
    files = _present(root)
    if not files:
        raise ValueError("the controls folder is empty: nothing to back up")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    target, number = folder / f"DCS bindings {stamp}.zip", 2
    while target.exists():
        target, number = folder / f"DCS bindings {stamp} ({number}).zip", number + 1
    temporary = target.with_suffix(".tmp")
    digests = {}
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for relative, path in sorted(files.items()):
                data = path.read_bytes()
                archive.writestr(PREFIX + relative, data)
                digests[relative] = _digest(data)
            manifest = {"schema": SCHEMA, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "note": note.strip(), "installation": installation.label,
                        "files": digests}
            archive.writestr(MANIFEST, json.dumps(manifest, indent=1))
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return read(target)


def _safe(relative: str) -> bool:
    parts = relative.split("/")
    return bool(relative) and "\\" not in relative and ":" not in relative \
        and all(p not in ("", ".", "..") and p == p.rstrip(" .") for p in parts)


def read(path: Path) -> Backup:
    """The description of a backup file; ValueError when it is not a usable one."""
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.getinfo(MANIFEST).file_size > MAX_FILE:
                raise ValueError("its description is implausibly large")
            data = json.loads(archive.read(MANIFEST).decode("utf-8"))
            files = data["files"]
            if data["schema"] != SCHEMA or not isinstance(files, dict):
                raise ValueError("it was made by another version")
            total = 0
            for relative in files:
                if not _safe(relative):
                    raise ValueError(f"it contains an unsafe path: {relative}")
                size = archive.getinfo(PREFIX + relative).file_size
                total += size
                if size > MAX_FILE or total > MAX_TOTAL:
                    raise ValueError("it is implausibly large")
    except (OSError, KeyError, TypeError, zipfile.BadZipFile, UnicodeDecodeError,
            json.JSONDecodeError) as exc:
        raise ValueError(f"not a DCS-Bindings backup ({exc})") from exc
    return Backup(Path(path), str(data.get("created", "")), str(data.get("note", "")),
                  str(data.get("installation", "")), files)


def backups(folder: Path) -> list[Backup]:
    """Readable backups in a folder, newest first."""
    found = []
    for path in Path(folder).glob("*.zip"):
        try:
            found.append(read(path))
        except ValueError:
            continue
    return sorted(found, key=lambda b: (b.created, b.path.stat().st_mtime), reverse=True)


def compare(installation: DcsInstallation, backup: Backup) -> list[Difference]:
    present = _present(installation.input_dir) if installation.input_dir.is_dir() else {}
    result: dict[str, Difference] = {}

    def entry(relative):
        folder = _folder(relative)
        return result.setdefault(folder, Difference(folder, folder_title(folder)))

    for relative, digest in backup.files.items():
        if relative not in present:
            entry(relative).missing.append(relative)
        elif _digest(present[relative].read_bytes()) != digest:
            entry(relative).changed.append(relative)
        else:
            entry(relative).same += 1
    for relative in present:
        if relative not in backup.files:
            entry(relative).added.append(relative)
    return sorted(result.values(), key=lambda d: d.name.lower())


def restore(installation: DcsInstallation, backup: Backup, folders: set[str], safety: Path,
            remove_added: bool = False) -> tuple[Backup | None, dict[str, list[str]]]:
    """Put the chosen aircraft folders back as they were.

    Returns (the backup made of the state just before, report). Nothing is touched unless
    DCS is closed, the whole backup file checks out and that safety backup succeeded.
    """
    if dcs_running():
        raise ValueError("close DCS first: it rewrites its controls when it exits")
    backup = read(backup.path)
    wanted = [d for d in compare(installation, backup) if d.folder in folders]
    contents = {}
    try:
        with zipfile.ZipFile(backup.path) as archive:
            for difference in wanted:
                for relative in difference.changed + difference.missing:
                    contents[relative] = archive.read(PREFIX + relative)
                    if _digest(contents[relative]) != backup.files[relative]:
                        raise ValueError(f"the backup is damaged: {relative}")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError(f"the backup cannot be read: {exc}") from exc

    report: dict[str, list[str]] = {"restored": [], "removed": [], "failed": []}
    removals = [r for d in wanted for r in d.added] if remove_added else []
    if not contents and not removals:
        return None, report
    root = installation.input_dir
    root.mkdir(parents=True, exist_ok=True)
    previous = create(installation, safety, f"automatic, before restoring {backup.path.name}") \
        if _present(root) else None
    base = str(_long(root))
    for relative, data in contents.items():
        target = os.path.join(base, *relative.split("/"))
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            temporary = os.path.join(os.path.dirname(target), "dcsb-restore.tmp")
            with open(temporary, "wb") as handle:
                handle.write(data)
            os.replace(temporary, target)
            report["restored"].append(relative)
        except OSError as exc:
            report["failed"].append(f"{relative}: {exc}")
    for relative in removals:
        try:
            os.remove(os.path.join(base, *relative.split("/")))      # kept in `previous`
            report["removed"].append(relative)
        except OSError as exc:
            report["failed"].append(f"{relative}: {exc}")
    return previous, report
