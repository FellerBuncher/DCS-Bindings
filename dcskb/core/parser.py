"""Turn Saved Games input folders (plus DCS defaults) into Module/Binding objects."""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Callable

from . import luatable
from .dcs_defaults import DcsDefaults, template_name
from .detect import connected_devices
from .models import Binding, DcsInstallation, Device, Module, ScanResult
from .modules import module_info
from .naming import normalize_action

_DEVICE_FILE = re.compile(r"^(?P<name>.*?)\s*(?:\{(?P<guid>[0-9A-Fa-f-]{36})\})?\.diff\.lua$")

# Not game controllers (requirement: exclude keyboard and mouse).
_EXCLUDED = ("keyboard", "mouse", "kmj emulator", "trackir", "headtracker")

# Camera/UI commands that DCS pre-assigns to every hat; noise on a kneeboard.
_NOISE_CATEGORIES = ("view",)


def is_excluded_device(name: str) -> bool:
    lower = name.lower()
    return any(word in lower for word in _EXCLUDED)


def _combos(entries) -> list[dict]:
    combos = []
    for entry in luatable.as_list(entries):
        if isinstance(entry, dict) and isinstance(entry.get("key"), str):
            combos.append({"key": entry["key"],
                           "reformers": tuple(luatable.as_list(entry.get("reformers")))})
    return combos


def _same(a: dict, b: dict) -> bool:
    return a["key"] == b["key"] and set(a["reformers"]) == set(b["reformers"])


def apply_diff(commands: list[dict], diff: dict | None, user: bool = True) -> list[dict]:
    """Apply a DCS keyDiffs/axisDiffs table to a command list, in place.

    Commands are matched by name (DCS writes it into every diff entry), which
    avoids having to reproduce DCS's numeric command hashes. A combo the diff
    assigns elsewhere is first removed from every default command, as DCS does.
    """
    if not diff:
        return commands
    entries = [e for e in diff.values() if isinstance(e, dict)]
    claimed = [c for e in entries for field in ("added", "changed", "removed")
               for c in _combos(e.get(field))]
    for command in commands:
        command["combos"] = [c for c in command["combos"]
                             if not any(_same(c, other) for other in claimed)]
    by_name: dict[str, dict] = {}
    for command in commands:
        by_name.setdefault(command["name"], command)
    for entry in entries:
        name = entry.get("name")
        if not isinstance(name, str):
            continue
        additions = _combos(entry.get("added")) + _combos(entry.get("changed"))
        command = by_name.get(name)
        if command is None:
            if not additions:
                continue
            command = {"name": name, "category": "", "combos": []}
            commands.append(command)
            by_name[name] = command
        for combo in additions:
            if not any(_same(combo, existing) for existing in command["combos"]):
                command["combos"].append(dict(combo, user=user))
    return commands


def _to_bindings(commands: list[dict], is_axis: bool, has_defaults: bool) -> list[Binding]:
    bindings = []
    for command in commands:
        for combo in command["combos"]:
            if not combo["key"].startswith("JOY_"):
                continue
            user = combo.get("user", not has_defaults)
            if not user and command["category"].lower().startswith(_NOISE_CATEGORIES):
                continue
            bindings.append(Binding(
                key=combo["key"],
                action=normalize_action(command["name"]),
                category=command["category"],
                modifiers=combo["reformers"],
                is_axis=is_axis,
                source="user" if user else "default",
            ))
    return bindings


def _device_files(joystick_dir: Path):
    for path in sorted(joystick_dir.glob("*.diff.lua")):
        match = _DEVICE_FILE.match(path.name)
        # Files without a GUID are DCS "save profile as" templates, not devices.
        if not match or not match["guid"]:
            continue
        if is_excluded_device(match["name"]):
            continue
        yield path, path.name[: -len(".diff.lua")], match["name"].strip(), match["guid"]


class Scanner:
    def __init__(self, installation: DcsInstallation, include_defaults: bool = True,
                 log: Callable[[str], None] = lambda message: None):
        self.installation = installation
        self.log = log
        self.defaults: DcsDefaults | None = None
        if include_defaults:
            if installation.install_dir is None:
                log("DCS program folder not found - showing only your custom bindings.")
            else:
                try:
                    self.defaults = DcsDefaults(installation.install_dir)
                except Exception as exc:
                    log(f"DCS default bindings unavailable: {exc}")

    def scan(self, progress: Callable[[int, int], None] = lambda done, total: None) -> ScanResult:
        result = ScanResult(self.installation)
        input_dir = self.installation.input_dir
        if not input_dir.is_dir():
            result.warnings.append(
                f"No input folder at {input_dir}. Start DCS once and save your controls.")
            return result

        folders = sorted((p for p in input_dir.iterdir() if (p / "joystick").is_dir()),
                         key=lambda p: p.name.lower())
        connected = connected_devices(self.installation)
        if connected is None:
            result.warnings.append("dcs.log not available - cannot tell which devices are connected.")

        for index, folder in enumerate(folders):
            progress(index, len(folders))
            if folder.name.lower() == "uilayer":
                continue
            module = self._scan_module(folder, result, connected)
            if module:
                result.modules.append(module)
                self.log(f"{module.name}: {module.count()} bindings on {len(module.bindings)} devices")
        progress(len(folders), len(folders))
        if not result.modules:
            result.warnings.append("No joystick bindings were found in any module.")
        return result

    def _scan_module(self, folder: Path, result: ScanResult, connected) -> Module | None:
        info = module_info(folder.name)
        if info is None:
            return None
        module = Module(folder.name, info[0], info[1])
        files = list(_device_files(folder / "joystick"))

        user_files = {key: path for path, key, _, _ in files}
        # Connected devices with untouched (default) bindings have no diff file.
        keys = set(user_files)
        if self.defaults and connected:
            keys |= {k for k in connected if not is_excluded_device(k) and "{" in k}

        for key in sorted(keys):
            diff = {}
            if key in user_files:
                try:
                    diff = luatable.load_file(user_files[key])
                    if not isinstance(diff, dict):
                        raise luatable.LuaParseError("not a table")
                except luatable.LuaParseError as exc:
                    message = f"{folder.name}: corrupted file {user_files[key].name} skipped ({exc})"
                    module.warnings.append(message)
                    result.warnings.append(message)
                    self.log(message)
                    diff = {}

            commands = None
            if self.defaults:
                try:
                    commands = self.defaults.bindings(folder.name, key)
                except Exception as exc:
                    message = f"{folder.name}: defaults unreadable ({exc})"
                    if message not in module.warnings:
                        module.warnings.append(message)
                        self.log(message)
            has_defaults = commands is not None
            keys_cmds, axis_cmds, template = copy.deepcopy(commands) if commands else ([], [], {})
            if key not in user_files:
                # No user diff: DCS applies the module's template diff instead.
                for target, section in ((keys_cmds, "keyDiffs"), (axis_cmds, "axisDiffs")):
                    apply_diff(target, template.get(section), user=False)
            apply_diff(keys_cmds, diff.get("keyDiffs"))
            apply_diff(axis_cmds, diff.get("axisDiffs"))
            bindings = (_to_bindings(keys_cmds, False, has_defaults)
                        + _to_bindings(axis_cmds, True, has_defaults))
            if not bindings:
                continue
            # A disconnected device only matters if the player bound something to it.
            guid = re.search(r"\{(.+)\}", key)
            is_connected = None if connected is None else key.lower() in {c.lower() for c in connected}
            if is_connected is False and not any(b.source == "user" and not b.is_axis for b in bindings):
                continue
            module.bindings[key] = bindings
            result.devices.setdefault(key, Device(
                key, template_name(key).strip(), guid[1] if guid else "", is_connected))
        return module if module.bindings else None
