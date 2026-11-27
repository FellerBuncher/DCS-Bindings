"""Locate DCS Saved Games folders, install folders and connected devices."""
from __future__ import annotations

import ctypes
import os
import re
import sys
from pathlib import Path

from .models import DcsInstallation

VARIANTS = {
    # Saved Games folder name -> registry subkey under HKCU\SOFTWARE\Eagle Dynamics
    "DCS": "DCS World",
    "DCS.openbeta": "DCS World OpenBeta",
}


def saved_games_root() -> Path:
    """Ask Windows for the Saved Games folder (users often relocate it)."""
    if sys.platform == "win32":
        class GUID(ctypes.Structure):
            _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16),
                        ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]

        # FOLDERID_SavedGames {4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}
        guid = GUID(0x4C5C32FF, 0xBB9D, 0x43B0,
                    (ctypes.c_ubyte * 8)(0xB5, 0xB4, 0x2D, 0x72, 0xE5, 0x4E, 0xAA, 0xA4))
        pointer = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(pointer)) == 0:
            path = Path(pointer.value)
            ctypes.windll.ole32.CoTaskMemFree(pointer)
            return path
    return Path(os.path.expanduser("~")) / "Saved Games"


def registry_install_dir(subkey: str) -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            rf"SOFTWARE\Eagle Dynamics\{subkey}") as key:
            path = Path(winreg.QueryValueEx(key, "Path")[0])
    except OSError:
        return None
    return path if is_install_dir(path) else None


def is_install_dir(path: Path | None) -> bool:
    return bool(path) and (Path(path) / "Mods" / "aircraft").is_dir()


def detect_installations(saved_root: Path | None = None) -> list[DcsInstallation]:
    root = saved_root or saved_games_root()
    found = []
    for label, subkey in VARIANTS.items():
        folder = root / label
        if (folder / "Config").is_dir():
            found.append(DcsInstallation(label, folder, registry_install_dir(subkey)))
    return found


def installation_from_folder(folder: Path, install_dir: Path | None = None) -> DcsInstallation | None:
    """Accept a manually chosen Saved Games folder (recovery path)."""
    folder = Path(folder)
    if not (folder / "Config" / "Input").is_dir():
        return None
    return DcsInstallation(folder.name, folder, install_dir)


_CREATED = re.compile(r"INPUT \(Main\): created \[.*?\] with full id \[(.+?)\]")


def connected_devices(installation: DcsInstallation) -> set[str] | None:
    """Device keys DCS saw on its last start, or None when no log is available."""
    log = installation.saved_games / "Logs" / "dcs.log"
    found: set[str] = set()
    try:
        with log.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                match = _CREATED.search(line)
                if match:
                    found.add(match.group(1))
    except OSError:
        return None
    return found or None
