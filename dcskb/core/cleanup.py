"""Remove binding files of controllers that are gone, without ever losing them.

Nothing is deleted. Files are *moved* to ``Saved Games\\DCS\\DCS-Bindings-Backups\\<time>``
(outside DCS's input folder) with a record that lets the move be undone. Optionally a file is
first *copied* to the controller's current ID where that has none, so DCS picks it up again.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .models import DcsInstallation, Device
from .modules import module_info
from .parser import _device_files, guid_of, mark_connections

BACKUP_FOLDER = "DCS-Bindings-Backups"
RECORD = "cleanup.json"


@dataclass
class Candidate:
    """A controller ID that is not attached."""
    device: Device
    files: list[Path] = field(default_factory=list)
    successor: str = ""                                  # key of the attached twin
    only_here: list[Path] = field(default_factory=list)  # files the successor lacks

    @property
    def aircraft_only_here(self) -> list[str]:
        names = []
        for path in self.only_here:
            folder = path.parent.parent.name
            info = module_info(folder)
            names.append(info[0] if info else folder)
        return sorted(names, key=str.lower)


def dcs_running() -> bool:
    """DCS rewrites its controls when it closes, so nothing may be moved while it runs."""
    if sys.platform != "win32":
        return False
    try:
        listing = subprocess.run(["tasklist", "/NH", "/FO", "CSV"], capture_output=True,
                                 text=True, errors="replace", timeout=20,
                                 creationflags=subprocess.CREATE_NO_WINDOW).stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return False
    return '"dcs.exe"' in listing or '"dcs_server.exe"' in listing


def inventory(installation: DcsInstallation, connected: set[str] | None) -> list[Candidate]:
    """Every unattached controller ID that still has binding files.

    Empty when it is not known what is attached: then nothing counts as old.
    """
    if connected is None:
        return []
    devices: dict[str, Device] = {}
    files: dict[str, list[Path]] = {}
    for folder in sorted(installation.input_dir.glob("*")):
        for path, key, name, guid in _device_files(folder / "joystick"):
            identity = guid_of(key)
            device = devices.setdefault(identity, Device(key, name, guid))
            files.setdefault(identity, []).append(path)
            try:
                device.last_used = max(device.last_used, path.stat().st_mtime)
            except OSError:
                pass
    # Attached controllers without any file yet can still be a successor.
    for key in connected:
        identity = guid_of(key)
        if identity and identity not in devices:
            name = key.rsplit(" {", 1)[0].strip()
            devices[identity] = Device(key, name, identity.upper())
            files[identity] = []
    mark_connections(devices, connected)

    result = []
    for identity, device in devices.items():
        if device.connected or not files[identity]:
            continue
        twins = [i for i, d in devices.items() if d.name == device.name and d.connected]
        candidate = Candidate(device, files[identity])
        # With two attached twins it is unknowable which one replaced this ID.
        if len(twins) == 1:
            candidate.successor = devices[twins[0]].key
            have = {p.parent for p in files[twins[0]]}
            candidate.only_here = [p for p in candidate.files if p.parent not in have]
        result.append(candidate)
    return sorted(result, key=lambda c: (not c.device.stale, c.device.name.lower(),
                                         -c.device.last_used))


def _long(path: Path) -> Path:
    """DCS file names are long; lift Windows' 260-character limit."""
    text = str(path.resolve())
    if sys.platform != "win32" or text.startswith("\\\\"):
        return path
    return Path("\\\\?\\" + text)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _new_backup(installation: DcsInstallation) -> Path:
    base = installation.saved_games / BACKUP_FOLDER
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    folder, number = base / stamp, 2
    while folder.exists():
        folder, number = base / f"{stamp}_{number}", number + 1
    folder.mkdir(parents=True)
    return folder


def clean(installation: DcsInstallation, candidates: list[Candidate], transfer: bool
          ) -> tuple[Path, dict[str, list[str]]]:
    """Move the candidates' files to a new backup. Returns (backup folder, report)."""
    root = installation.input_dir
    backup = _new_backup(installation)
    record: dict = {"moved": [], "copied": {}}
    report: dict[str, list[str]] = {"moved": [], "copied": [], "notes": [], "failed": []}

    def save_record():
        (backup / RECORD).write_text(json.dumps(record, indent=1), encoding="utf-8")

    save_record()
    # Newest ID first, so it supplies the copy when several old IDs cover one aircraft.
    for candidate in sorted(candidates, key=lambda c: -c.device.last_used):
        for source in candidate.files:
            relative = source.relative_to(root)
            try:
                if transfer and candidate.successor and source in candidate.only_here:
                    target = source.with_name(f"{candidate.successor}.diff.lua")
                    if not _long(target).exists():
                        shutil.copy2(_long(source), _long(target))
                        record["copied"][target.relative_to(root).as_posix()] = \
                            _digest(_long(target))
                        save_record()
                        report["copied"].append(target.relative_to(root).as_posix())
                        modifiers = source.parent.parent / "modifiers.lua"
                        if modifiers.is_file() and guid_of(candidate.device.key) in \
                                modifiers.read_text(encoding="utf-8", errors="replace").lower():
                            report["notes"].append(
                                f"{relative.parts[0]}: its modifier buttons still point to the "
                                f"old ID; set them again in DCS.")
                destination = backup / "Input" / relative
                _long(destination.parent).mkdir(parents=True, exist_ok=True)
                record["moved"].append(relative.as_posix())
                save_record()                       # recorded before moving
                shutil.move(_long(source), _long(destination))
                report["moved"].append(relative.as_posix())
            except OSError as exc:
                report["failed"].append(f"{relative.as_posix()}: {exc}")
    return backup, report


def backups(installation: DcsInstallation) -> list[Path]:
    """Cleanups that can still be restored, newest first."""
    base = installation.saved_games / BACKUP_FOLDER
    return sorted((p for p in base.glob("*") if (p / RECORD).is_file()), reverse=True)


def _inside(base: Path, relative: str) -> Path:
    path = (base / relative).resolve()
    if not path.is_relative_to(base.resolve()) or not path.name.endswith(".diff.lua"):
        raise ValueError(f"unexpected path in the cleanup record: {relative}")
    return path


def restore(installation: DcsInstallation, backup: Path) -> dict[str, list[str]]:
    """Undo a cleanup. Files changed or recreated since are left as they are."""
    root = installation.input_dir
    record = json.loads((backup / RECORD).read_text(encoding="utf-8"))
    report: dict[str, list[str]] = {"restored": [], "removed copies": [], "kept": [], "failed": []}
    for relative, digest in record.get("copied", {}).items():
        try:
            target = _inside(root, relative)
            target = _long(target)
            if target.is_file():
                if _digest(target) == digest:
                    target.unlink()
                    report["removed copies"].append(relative)
                else:
                    report["kept"].append(f"{relative} (changed since the cleanup)")
        except (OSError, ValueError) as exc:
            report["failed"].append(str(exc))
    for relative in record.get("moved", []):
        try:
            target = _long(_inside(root, relative))
            source = _long(_inside(backup / "Input", relative))
            if not source.is_file():
                continue
            if target.exists():
                report["kept"].append(f"{relative} (a newer file is there)")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(source, target)
            report["restored"].append(relative)
        except (OSError, ValueError) as exc:
            report["failed"].append(str(exc))
    if not report["failed"] and not any((backup / "Input").rglob("*.diff.lua")):
        (backup / RECORD).rename(backup / "restored.json")
    return report
