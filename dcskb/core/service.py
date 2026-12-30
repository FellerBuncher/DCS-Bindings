"""Application logic used by the UI (and usable from scripts or tests)."""
from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import (backup, boxshare, combined, conflicts, detect, gripmap, history, installer,
               missing, reminder, schematics, setups)
from .hardware import NO_GRIP, HardwareDatabase, Item
from .images import ImageStore, quality
from .models import DcsInstallation, Device, Module, ScanResult
from .modules import extra_kneeboard_ids, is_helicopter
from .naming import key_label
from .parser import Scanner, guid_of, mark_connections
from .render import PageSet, Row, render_pages
from .storage import Config

Log = Callable[[str], None]
Progress = Callable[[int, int], None]

KIND_ORDER = ["stick", "throttle", "collective", "pedals", "mfd", "ufc", "button_box", "other"]
MANIFEST = "generated.json"
# What the left hand flies with in an aircraft, and what the player owns for it.
LEFT_HAND = {"both": "Throttle + collective", "throttle": "Throttle", "collective": "Collective"}
GRIP_FILE = "GripAssignments.txt"
# Where one of several like controllers sits (MFD frames, panels, ...). Free text is allowed.
POSITIONS = ("Left", "Right", "Center", "Top", "Bottom", "Inner left", "Outer left",
             "Inner right", "Outer right", "Top left", "Top right", "Bottom left", "Bottom right")
_ACROSS = ("outer left", "left", "inner left", "top left", "bottom left", "top", "center",
           "bottom", "top right", "bottom right", "inner right", "right", "outer right")
POSITION_LENGTH = 24


@dataclass
class Profile:
    """How one device of one aircraft should be presented."""
    device: Device
    component: Item | None
    grip: Item | None
    hardware_name: str
    image_id: str                # whose photo is used
    callout_id: str              # key for hotspots and control names
    controls: dict[str, str]
    layout: str
    kind: str
    search_item: Item = field(default_factory=lambda: Item("", ""))
    position: str = ""           # "Left", "Bottom", ... for this particular device


@dataclass
class GeneratedModule:
    module: Module
    files: list[Path] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)      # one per file
    keys: list[str] = field(default_factory=list)        # stable page identity, one per file
    status: str = "new"                                  # new / changed / unchanged
    kept: int = 0                                        # pages that did not need redoing


@dataclass
class Job:
    """One controller, or one group sharing pages, of one aircraft."""
    identity: str
    signature: str
    base: str                    # file name without the page number
    label: str                   # shown in lists
    bindings: dict               # controller -> {input: function}
    render: Callable[[], list]


@dataclass
class Change:
    module: Module
    status: str                  # new / changed / unchanged
    lines: list[str] = field(default_factory=list)


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]+", "_", text).strip("_") or "item"


class KneeboardService:
    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self.hardware = HardwareDatabase(self.config.hardware_dir)
        self.images = ImageStore(self.config)
        self.installations: list[DcsInstallation] = []
        self.scanned_stamp: tuple | None = None
        self.scan: ScanResult | None = None
        self.axes: dict[str, set] = {}       # controller GUID -> axes the hardware has
        self._offered: dict[str, missing.Catalogue] = {}     # module folder -> its functions

    # -- detection -------------------------------------------------------------
    def detect(self) -> list[DcsInstallation]:
        self.installations = detect.detect_installations()
        saved = self.config["saved_games"]
        if saved and not any(str(i.saved_games) == saved for i in self.installations):
            manual = detect.installation_from_folder(Path(saved))
            if manual:
                self.installations.append(manual)
        override = self.config["install_dir"]
        for inst in self.installations:
            if override and detect.is_install_dir(Path(override)):
                inst.install_dir = Path(override)
        return self.installations

    def current_installation(self) -> DcsInstallation | None:
        saved = self.config["saved_games"]
        return next((i for i in self.installations if str(i.saved_games) == saved),
                    self.installations[0] if self.installations else None)

    def run_scan(self, installation: DcsInstallation, log: Log = print,
                 progress: Progress = lambda d, t: None) -> ScanResult:
        self.config["saved_games"] = str(installation.saved_games)
        self.config.save()
        self.scanned_stamp = self.input_stamp(installation)
        scanner = Scanner(installation, self.config["include_defaults"], log)
        self.scan = scanner.scan(progress)
        self._offered = {m.folder: missing.catalogue(m) for m in self.scan.modules}
        return self.scan

    @staticmethod
    def input_stamp(installation: DcsInstallation) -> tuple:
        """Changes whenever a binding file in DCS does."""
        found = []
        try:
            for path in installation.input_dir.rglob("*.lua"):
                state = path.stat()
                found.append((str(path), state.st_size, state.st_mtime_ns))
        except OSError:
            pass
        return tuple(sorted(found))

    def bindings_changed_on_disk(self) -> bool:
        installation = self.current_installation() if self.scan else None
        return bool(installation) and self.scanned_stamp is not None \
            and self.input_stamp(installation) != self.scanned_stamp

    # -- hardware --------------------------------------------------------------
    def component_for(self, device: Device) -> Item | None:
        override = self.config["hardware_overrides"].get(device.key)
        if override in self.hardware.components:
            return self.hardware.components[override]
        return self.hardware.identify(device.name)

    def set_override(self, device_key: str, component_id: str) -> None:
        if component_id:
            self.config["hardware_overrides"][device_key] = component_id
        else:
            self.config["hardware_overrides"].pop(device_key, None)
        self.config.save()

    def _base_label(self, device: Device) -> str:
        custom = self.config["custom_names"].get(device.key)
        if custom:
            return custom
        component = self.component_for(device)
        return component.full_name if component else " ".join(device.name.split())

    def device_name(self, device: Device) -> str:
        """The label without the position; with the ID when nothing else tells twins apart."""
        label, position = self._base_label(device), self.position(device)
        others = self.scan.devices.values() if self.scan else []
        alike = any(d.key != device.key and not d.stale and self._base_label(d) == label
                    and self.position(d).lower() == position.lower() for d in others)
        return f"{label} [{device.short_guid}]" if alike else label

    def device_label(self, device: Device) -> str:
        position = self.position(device)
        return f"{self.device_name(device)} – {position}" if position \
            else self.device_name(device)

    # -- where each controller sits ------------------------------------------------
    def position(self, device: Device) -> str:
        return str(self.config["positions"].get(device.key, ""))

    def set_position(self, device_key: str, text: str) -> None:
        text = " ".join(text.split())[:POSITION_LENGTH].strip()
        text = next((p for p in POSITIONS if p.lower() == text.lower()), text)
        if text:
            self.config["positions"][device_key] = text
        else:
            self.config["positions"].pop(device_key, None)
        self.config.save()

    def position_clashes(self) -> list[str]:
        """Like controllers given the same position."""
        taken: dict[tuple, int] = {}
        for device in (self.scan.devices.values() if self.scan else []):
            if not device.stale and self.position(device):
                key = (self._base_label(device), self.position(device))
                taken[key] = taken.get(key, 0) + 1
        return [f"{count} × {label} are set to '{position}'."
                for (label, position), count in taken.items() if count > 1]

    # -- double bindings -------------------------------------------------------------
    def _controller(self, device: Device) -> conflicts.Controller:
        component = self.component_for(device)
        return conflicts.Controller(
            device.key, self.device_label(device), self.axes.get(device.guid.lower()),
            component is not None and component.kind in ("mfd", "ufc", "button_box"))

    def unchecked_controllers(self) -> list[str]:
        """Unplugged controllers: DCS ignores their bindings for now, so they are not checked."""
        devices = self.scan.devices.values() if self.scan else []
        return sorted(self.device_label(d) for d in devices
                      if d.connected is False and not d.stale)

    def double_bindings(self, modules: list[Module] | None = None) -> list[conflicts.Conflict]:
        if not self.scan:
            return []
        intended = set(self.config["intended_doubles"])
        result = []
        for module in self.scan.modules if modules is None else modules:
            active = [d for k in module.bindings if (d := self.scan.devices[k]).connected
                      is not False and not d.stale]
            found = conflicts.find(module, [self._controller(d) for d in active],
                                   self.scan.installation.input_dir)
            for conflict in found:
                conflict.intended = conflict.ident in intended
            result += found
        return result

    def set_intended(self, conflict: conflicts.Conflict, intended: bool) -> None:
        values = [v for v in self.config["intended_doubles"] if v != conflict.ident]
        self.config["intended_doubles"] = values + [conflict.ident] if intended else values
        conflict.intended = intended
        self.config.save()

    # -- functions without a control -------------------------------------------------
    def missing_functions(self, modules: list[Module] | None = None) -> list[missing.Missing]:
        """What each aircraft offers and no controller has. An unplugged controller counts as
        having its functions: they are back as soon as it is."""
        if not self.scan:
            return []
        unneeded = set(self.config["unneeded_functions"])
        result = []
        for module in self.scan.modules if modules is None else modules:
            if module.folder not in self._offered:
                self._offered[module.folder] = missing.catalogue(module)
            controllers = [self._controller(d) for k in module.bindings
                           if not (d := self.scan.devices[k]).stale]
            found = missing.find(module, controllers, self._offered[module.folder])
            for entry in found:
                entry.unneeded = entry.ident in unneeded
            result += found
        return result

    def without_function_list(self, modules: list[Module] | None = None) -> list[str]:
        """Aircraft no advice can be given for, because DCS's own profile was not read."""
        listed = modules if modules is not None else self.scan.modules if self.scan else []
        return sorted(m.name for m in listed if not m.functions)

    def set_unneeded(self, entry: missing.Missing, unneeded: bool) -> None:
        values = [v for v in self.config["unneeded_functions"] if v != entry.ident]
        self.config["unneeded_functions"] = values + [entry.ident] if unneeded else values
        entry.unneeded = unneeded
        self.config.save()

    # -- backups of DCS's controls ---------------------------------------------------
    def backups(self) -> list[backup.Backup]:
        return backup.backups(self.config.backup_dir)

    def back_up(self, note: str = "") -> backup.Backup:
        installation = self.current_installation()
        if not installation:
            raise ValueError("no DCS installation has been chosen")
        return backup.create(installation, self.config.backup_dir, note)

    def restore_backup(self, source: backup.Backup, folders: set[str], remove_added: bool = False):
        installation = self.current_installation()
        if not installation:
            raise ValueError("no DCS installation has been chosen")
        return backup.restore(installation, source, folders, self.config.backup_dir, remove_added)

    def is_included(self, device: Device) -> bool:
        if device.key in self.config["excluded_devices"]:
            return False
        if device.key in self.config["included_devices"]:
            return True
        return not device.stale     # old IDs are left out unless ticked

    def refresh_connections(self) -> None:
        """Look again at what is plugged in, without re-reading the bindings."""
        if self.scan:
            mark_connections(self.scan.devices,
                             detect.connected_devices(self.scan.installation))

    def stranded_bindings(self) -> list[tuple[Device, list[str]]]:
        """Attached controllers whose bindings for some aircraft exist only under an old ID.

        DCS does not apply those. Returns (old device, aircraft names).
        """
        if not self.scan:
            return []
        result = []
        for old in (d for d in self.scan.devices.values() if d.stale):
            current = [d.key for d in self.scan.devices.values()
                       if d.name == old.name and d.connected]
            if not current:
                continue
            aircraft = [
                m.name for m in self.scan.modules
                if any(b.source == "user" and not b.is_axis for b in m.bindings.get(old.key, []))
                and not any(b.source == "user" and not b.is_axis
                            for key in current for b in m.bindings.get(key, []))]
            if aircraft:
                result.append((old, aircraft))
        return result

    def set_included(self, device: Device, included: bool) -> None:
        for name, wanted in (("included_devices", included), ("excluded_devices", not included)):
            values = [k for k in self.config[name] if k != device.key]
            self.config[name] = values + [device.key] if wanted else values
        self.config.save()

    # -- throttle and/or collective per aircraft ----------------------------------
    def detected_controls(self) -> str:
        """Throttle, collective or both, going by the recognised controllers."""
        devices = self.scan.devices.values() if self.scan else []
        kinds = {c.kind for d in devices if not d.stale and (c := self.component_for(d))}
        if "collective" not in kinds:
            return "throttle"
        return "both" if "throttle" in kinds else "collective"

    def hand_controls(self) -> str:
        """What the player owns; until answered, what was found."""
        answer = self.config["hand_controls"]
        return answer if answer in LEFT_HAND else self.detected_controls()

    def set_hand_controls(self, value: str) -> None:
        self.config["hand_controls"] = value
        self.config.save()

    def has_collective(self) -> bool:
        return self.hand_controls() != "throttle"

    def chooses_left_hand(self) -> bool:
        """Only someone who owns both has something to choose per aircraft."""
        return self.hand_controls() == "both"

    def default_left_hand(self, module: Module) -> str:
        return "collective" if is_helicopter(module.folder) else "throttle"

    def left_hand(self, module: Module) -> str:
        if not self.chooses_left_hand():
            return self.hand_controls()     # earlier choices are kept for if that changes
        value = self.config["left_hand"].get(module.folder)
        return value if value in LEFT_HAND else self.default_left_hand(module)

    def set_left_hand(self, module: Module, value: str) -> None:
        self.config["left_hand"][module.folder] = value
        self.config.save()

    def reset_left_hands(self) -> None:
        self.config["left_hand"] = {}
        self.config.save()

    def _in_use(self, module: Module, device: Device) -> bool:
        hand = self.left_hand(module)
        component = self.component_for(device)
        kind = component.kind if component else ""
        return hand == "both" or kind not in ("throttle", "collective") or kind == hand

    def included_devices(self, module: Module) -> list[Device]:
        devices = [self.scan.devices[k] for k in module.bindings]
        devices = [d for d in devices if self.is_included(d) and self._in_use(module, d)]

        def order(device):
            component = self.component_for(device)
            kind = component.kind if component else "other"
            position = self.position(device).lower()
            across = _ACROSS.index(position) if position in _ACROSS \
                else len(_ACROSS) + (not position)
            return (KIND_ORDER.index(kind) if kind in KIND_ORDER else 99, across,
                    device.name, device.guid)

        return sorted(devices, key=order)

    # -- interchangeable grips ---------------------------------------------------
    def grip_reference(self, grip: Item) -> tuple[dict, str]:
        """(switch names by reference key, callout id that holds the reference callouts)."""
        home = next((c for c in self.hardware.components.values()
                     if c.native_grip == grip.id), None)
        chosen = self.config["grip_reference"].get(grip.id)
        if grip.controls:
            cid = f"{home.id}+{grip.id}" if home else (chosen or "")
            return {**grip.controls, **self.config["control_names"].get(cid, {})}, cid
        cid = chosen or (f"{home.id}+{grip.id}" if home else "")
        return dict(self.config["control_names"].get(cid, {})), cid

    def _numbers(self, component: Item, grip: Item) -> dict | None:
        """The confirmed number map for base + grip, or None when unknown (never guess)."""
        cid = f"{component.id}+{grip.id}"
        if grip.id == component.native_grip or self.grip_reference(grip)[1] == cid:
            return {}
        saved = self.config["grip_maps"].get(cid)
        if saved is not None:
            return saved
        return gripmap.BUILTIN_MAPS.get((component.id, grip.id))

    def grip_numbers(self, profile: Profile) -> dict | None:
        return self._numbers(profile.component, profile.grip)

    def set_grip_numbers(self, profile: Profile, mapping: dict) -> None:
        self.config["grip_maps"][profile.callout_id] = mapping
        self.config.save()

    def suggest_grip_numbers(self, profile: Profile) -> dict:
        if not self.scan:
            return {}
        _, reference = self.grip_reference(profile.grip)
        base = reference.split("+")[0]
        devices = [d.key for d in self.scan.devices.values() if d.key != profile.device.key
                   and (c := self.component_for(d)) is not None and c.id == base]
        names, _ = self.grip_reference(profile.grip)
        return {k: v for k, v in gripmap.suggest(self.scan.modules, devices,
                                                 profile.device.key).items() if k in names}

    def save_callouts(self, profile: Profile, names: dict, image: Path | None,
                      points: dict) -> None:
        """Names and callouts from the editor. The first setup of a grip becomes its reference."""
        cid = profile.callout_id
        if names:
            self.config["control_names"][cid] = names
        else:
            self.config["control_names"].pop(cid, None)
        if image:
            self.write_hotspots(cid, image, points)
        if profile.grip and not self.grip_reference(profile.grip)[1] and (names or points):
            self.config["grip_reference"][profile.grip.id] = cid
        self.config.save()

    # -- sharing button boxes ----------------------------------------------------
    def export_box(self, item_id: str, path: Path) -> None:
        item = self.hardware.components.get(item_id)
        if not item or not item.custom:
            raise ValueError("only your own button boxes can be exported")
        image_id = f"hw:{item_id}"
        photo = self.images.selected(image_id)
        points = self.hotspot_views(image_id).get(str(photo), {}) if photo else {}
        names = {**item.controls, **self.config["control_names"].get(image_id, {})}
        boxshare.write(Path(path), replace(item, controls=names), photo, points)

    def import_box(self, path: Path) -> tuple[Item, str]:
        """Add a shared box. Returns it and a note for the player ("" if none)."""
        data = boxshare.read(Path(path))
        name, existing = data["name"], {b.name.lower() for b in self.custom_boxes()}
        number = 2
        while name.lower() in existing:
            name, number = f"{data['name']} ({number})", number + 1
        item = Item(self.hardware.new_custom_id(), name, kind="button_box", search=name,
                    controls=data["controls"], panel=data["panel"],
                    drawing=data["drawing"])

        note, device_name = "", data["device_name"]
        if device_name:
            taken = self.hardware.identify(device_name)
            if taken:
                note = (f"'{device_name}' is already recognised as {taken.full_name}, so the box "
                        f"was not linked to it. Choose it under 'Recognised as' if you want it.")
            else:
                item.match = [f"^{re.escape(device_name)}$"]

        image_id = f"hw:{item.id}"
        if data["photo"]:
            with tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / "photo.png"
                source.write_bytes(data["photo"])
                photo = self.images.upload(image_id, source)    # decodes and re-encodes
            if data["photo_points"]:
                self.write_hotspots(image_id, photo, data["photo_points"])
        self.hardware.save_custom(item)
        self.config.save()
        return item, note

    def device_key(self, name: str, guid: str) -> str:
        """The key of an attached device, spelled the way DCS's binding files spell it."""
        self.installations = self.installations or self.detect()
        installation = self.current_installation()
        if installation:
            for path in installation.input_dir.glob("*/joystick/*.diff.lua"):
                key = path.name[: -len(".diff.lua")]
                if guid_of(key) == guid.lower():
                    return key
        return f"{name} {{{guid.upper()}}}"

    # -- custom button boxes -----------------------------------------------------
    def custom_boxes(self) -> list[Item]:
        return sorted((c for c in self.hardware.components.values() if c.custom),
                      key=lambda c: c.name.lower())

    def keys_for(self, device_key: str) -> set[str]:
        """Inputs the player bound on this device in any aircraft.

        DCS's own defaults are left out: it assigns axes and a hat to any unknown
        device, whether or not the hardware has them.
        """
        modules = self.scan.modules if self.scan else []
        return {b.key for m in modules for b in m.bindings.get(device_key, [])
                if b.source == "user"}

    def devices_using(self, component_id: str) -> list[Device]:
        devices = self.scan.devices.values() if self.scan else []
        return [d for d in devices
                if (c := self.component_for(d)) is not None and c.id == component_id]

    def save_box(self, item: Item, device: Device | None, auto_match: bool,
                 image: Path | None = None, points: dict | None = None) -> None:
        """Create or update a button box and link it to a DCS device."""
        if not item.name.strip():
            raise ValueError("give the button box a name")
        item.kind = "button_box"
        item.search = item.search or item.name
        if device:
            item.match = [f"^{re.escape(device.name)}$"] if auto_match else []
        elif not auto_match:
            item.match = []
        image_id = f"hw:{item.id}"
        if image and image not in self.images.files(image_id):
            image = self.images.upload(image_id, image)     # validates before anything is saved
        self.hardware.save_custom(item)

        if device:
            self.config["hardware_overrides"][device.key] = item.id
        # The editor holds the complete naming; older per-callout edits would mask it.
        self.config["control_names"].pop(image_id, None)
        if image:
            self.images.select(image_id, image)
        elif image_id in self.config["images"]:
            self.images.select(image_id, None)
        if image:
            self.write_hotspots(image_id, image, points or {})
        else:
            self.config["hotspots"].pop(image_id, None)
        self.config.save()

    def delete_box(self, component_id: str) -> None:
        self.hardware.delete_custom(component_id)
        overrides = self.config["hardware_overrides"]
        for key in [k for k, v in overrides.items() if v == component_id]:
            del overrides[key]
        for section in ("images", "hotspots", "control_names"):
            self.config[section].pop(f"hw:{component_id}", None)
        self.config.save()

    # -- grips -------------------------------------------------------------------
    def grip_id(self, module: Module, device: Device) -> str:
        component = self.component_for(device)
        if not component or not component.slot:
            return NO_GRIP
        grips = self.config["grips"]
        chosen = grips.get(module.folder, {}).get(device.key)
        if chosen is None:
            # Reuse what the player picked for this device in another aircraft.
            chosen = next((m[device.key] for m in grips.values() if device.key in m), None)
        if chosen is None:
            chosen = self.hardware.suggest_grip(component, device.name)
            owned = self.config["owned_grips"]
            if owned and chosen not in owned:
                # Never propose a grip the player does not have.
                fitting = [g.id for g in self.hardware.grips_for(component.slot) if g.id in owned]
                chosen = fitting[0] if len(fitting) == 1 else NO_GRIP
        return chosen if chosen in self.hardware.grips else NO_GRIP

    def set_grip_owned(self, grip_id: str, owned: bool) -> None:
        values = [g for g in self.config["owned_grips"] if g != grip_id]
        self.config["owned_grips"] = values + [grip_id] if owned else values
        self.config.save()

    def grip_choices(self, slot: str, current: str = NO_GRIP) -> list[tuple[Item, bool]]:
        """(grip, owned) to offer for a base: the player's grips, plus whatever is selected."""
        owned = self.config["owned_grips"]
        grips = self.hardware.grips_for(slot)
        if not any(g.id in owned for g in grips):       # nothing ticked for this kind
            return [(g, True) for g in grips]
        return [(g, g.id in owned) for g in grips if g.id in owned or g.id == current]

    def set_grip(self, module: Module, device: Device, grip_id: str) -> None:
        self.config["grips"].setdefault(module.folder, {})[device.key] = grip_id
        self.config.save()

    def confirm_grips(self, modules: list[Module]) -> None:
        """Persist the grips currently shown, so later edits elsewhere do not move them."""
        for module in modules:
            for device in self.included_devices(module):
                component = self.component_for(device)
                if component and component.slot:
                    self.config["grips"].setdefault(module.folder, {})[device.key] = \
                        self.grip_id(module, device)
        self.config.save()

    def grip_assignments(self, modules: list[Module]) -> list[tuple[str, str, str]]:
        """(module, stick grip, collective grip) per module."""
        rows = []
        for module in modules:
            names: dict[str, list[str]] = {"stick": [], "collective": []}
            for device in self.included_devices(module):
                grip = self.hardware.grips.get(self.grip_id(module, device))
                if grip and grip.slot in names and grip.name not in names[grip.slot]:
                    names[grip.slot].append(grip.name)
            # A base left out of the pages (e.g. unplugged) still has its chosen grip.
            stored = self.config["grips"].get(module.folder, {})
            for slot, found in names.items():
                if slot == "collective" and self.left_hand(module) == "throttle":
                    continue
                if not found:
                    found.extend(dict.fromkeys(
                        grip.name for key, grip_id in stored.items() if key in module.bindings
                        and (grip := self.hardware.grips.get(grip_id)) and grip.slot == slot))
            rows.append((module.name, ", ".join(names["stick"]) or "None",
                         ", ".join(names["collective"]) or "None"))
        return rows

    def grip_assignment_text(self, modules: list[Module]) -> str:
        return "\n".join(f"{name}\nStick Grip: {stick}\nCollective Grip: {collective}\n"
                         for name, stick, collective in self.grip_assignments(modules))

    def write_grip_reminder(self, modules: list[Module]) -> Path:
        """PDF for the desktop: these modules plus every one with a stored grip choice."""
        chosen = {m.folder for m in modules} | set(self.config["grips"]) \
            | set(self.config["left_hand"])
        known = self.scan.modules if self.scan else modules
        listed = sorted((m for m in known if m.folder in chosen), key=lambda m: m.name.lower())
        sections = []
        for title, group in self.by_aircraft_type(listed):
            rows = [(name, LEFT_HAND[self.left_hand(module)], stick, collective)
                    for module, (name, stick, collective)
                    in zip(group, self.grip_assignments(group))]
            sections.append((title, rows))
        return reminder.write(sections, self.config.reminder_dir,
                              self.config.home / "reminder.json")

    @staticmethod
    def by_aircraft_type(modules: list[Module]) -> list[tuple[str, list[Module]]]:
        return [("Planes", [m for m in modules if not is_helicopter(m.folder)]),
                ("Helicopters", [m for m in modules if is_helicopter(m.folder)])]

    # -- presentation ------------------------------------------------------------
    def profile(self, module: Module, device: Device) -> Profile:
        component = self.component_for(device)
        grip = self.hardware.grips.get(self.grip_id(module, device))
        label = self.device_name(device)
        native = grip is not None and component is not None and grip.id == component.native_grip

        controls: dict[str, str] = {}
        layout = ""
        if component:
            controls.update(component.controls)
            layout = component.layout
        if native:
            # Button numbers depend on base + grip, so grip names only apply
            # to the combination they were recorded on.
            controls.update(grip.controls)
            layout = grip.layout or layout

        if grip:
            image_id = f"grip:{grip.id}"
            callout_id = f"{component.id}+{grip.id}"
            search = grip
        elif component:
            image_id = callout_id = f"hw:{component.id}"
            search = component
        else:
            image_id = callout_id = f"dev:{device.name}"
            search = Item(image_id, label, search=label)
        if grip and component and not native:
            mapping = self._numbers(component, grip)
            if mapping is not None:
                names, reference = self.grip_reference(grip)
                if reference != callout_id:
                    controls.update(gripmap.translate(names, mapping))
        controls.update(self.config["control_names"].get(callout_id, {}))
        return Profile(device, component, grip, label, image_id, callout_id, controls, layout,
                       component.kind if component else "other", search, self.position(device))

    def profiles(self, modules: list[Module]) -> list[Profile]:
        """One profile per distinct image/callout combination across modules."""
        seen: dict[str, Profile] = {}
        for module in modules:
            for device in self.included_devices(module):
                profile = self.profile(module, device)
                seen.setdefault(profile.callout_id, profile)
        return list(seen.values())

    def image_state(self, profile: Profile) -> tuple[str, str]:
        path = self.images.selected(profile.image_id)
        if path:
            return quality(path)
        if schematics.build(profile.layout) or (profile.component and (
                profile.component.panel or profile.component.drawing)):
            return "schematic", "built-in diagram"
        return "missing", "no image - search online or upload one"

    # -- callouts: every picture of a device can carry its own set ----------------
    def hotspot_views(self, callout_id: str) -> dict[str, dict]:
        entry = self.config["hotspots"].get(callout_id, {})
        if "image" in entry:                    # settings from version 1.0
            return {entry["image"]: entry.get("points", {})}
        return dict(entry.get("views", {}))

    def write_hotspots(self, callout_id: str, image: Path, points: dict) -> None:
        views = self.hotspot_views(callout_id)
        if points:
            views[str(image)] = points
        else:
            views.pop(str(image), None)
        if views:
            self.config["hotspots"][callout_id] = {"views": views}
        else:
            self.config["hotspots"].pop(callout_id, None)

    def views(self, profile: Profile) -> list[tuple[Path, dict]]:
        """Marked drawings, one page each, in the order the pictures were added."""
        if not self.images.selected(profile.image_id):      # "no photo" chosen
            return []
        saved = self._points(profile)
        return [(path, saved[str(path)]) for path in self.images.files(profile.image_id)
                if saved.get(str(path))]

    def _points(self, profile: Profile) -> dict[str, dict]:
        """Callouts per picture: this setup's own, else translated from the grip's reference."""
        views = self.hotspot_views(profile.callout_id)
        grip, component = profile.grip, profile.component
        if not grip or not component:
            return views
        mapping = self._numbers(component, grip)
        _, reference = self.grip_reference(grip)
        if mapping is None or not reference or reference == profile.callout_id:
            return views
        for path, points in self.hotspot_views(reference).items():
            views.setdefault(path, gripmap.translate(points, mapping))
        return views

    def callout_base(self, profile: Profile) -> tuple[Path | None, dict]:
        photo = self.images.selected(profile.image_id)
        if not photo:
            return None, {}
        return photo, self._points(profile).get(str(photo), {})

    def set_hotspots(self, profile: Profile, image: Path, points: dict) -> None:
        self.write_hotspots(profile.callout_id, image, points)
        self.config.save()

    def page_set(self, module: Module, device: Device, edited: bool = True) -> PageSet:
        profile = self.profile(module, device)
        rows: dict[str, Row] = {}
        for binding in module.bindings[device.key]:
            row = rows.setdefault(binding.key,
                                  Row(binding.key, profile.controls.get(binding.key, "")))
            prefix = "".join(
                f"[{key_label(m) if m.startswith('JOY_') else m}] + " for m in binding.modifiers)
            action = prefix + binding.action
            if action not in row.actions:
                row.actions.append(action)
        if edited:
            self._apply_edits(module, device, rows)
        photo, points = self.callout_base(profile)
        panel = profile.component.panel if profile.component else {}
        drawing = profile.component.drawing if profile.component else []
        return PageSet(
            drawing=drawing, panel=panel, names=profile.controls, views=self.views(profile), aircraft=module.name, hardware=profile.hardware_name,
            grip=profile.grip.name if profile.grip else "",
            rows=list(rows.values()), image=photo, hotspots=points, layout=profile.layout,
            position=profile.position)

    def _apply_edits(self, module: Module, device: Device, rows: dict[str, Row]) -> None:
        """The player's own wording, and bindings left off the pages."""
        edits = self.config["page_edits"].get(module.folder, {}).get(device.key, {})
        for key, change in edits.items():
            if key not in rows or not isinstance(change, dict):
                continue
            if change.get("hide"):
                del rows[key]
            elif change.get("text"):
                rows[key].actions = [str(change["text"])]

    def set_page_edit(self, module: Module, device: Device, key: str, hide: bool = False,
                      text: str = "") -> None:
        """Change what is printed for one binding; nothing given restores it. Not saved."""
        edits = self.config["page_edits"]
        keys = edits.setdefault(module.folder, {}).setdefault(device.key, {})
        change = {name: value for name, value in (("hide", hide), ("text", text.strip())) if value}
        if change:
            keys[key] = change
        else:
            keys.pop(key, None)
        if not keys:
            del edits[module.folder][device.key]
            if not edits[module.folder]:
                del edits[module.folder]

    # -- controllers sharing pages ---------------------------------------------------
    def group_of(self, device_key: str) -> int | None:
        for index, group in enumerate(self.config["page_groups"]):
            if device_key in group.get("devices", []):
                return index
        return None

    def page_jobs(self, module: Module) -> list[tuple[int | None, list[Device]]]:
        """(shared page or None, devices): what gets a set of pages of its own."""
        devices = self.included_devices(module)
        by_key = {d.key: d for d in devices}
        jobs, placed = [], set()
        for device in devices:
            if device.key in placed:
                continue
            index = self.group_of(device.key)
            members = [device] if index is None else \
                [by_key[k] for k in self.config["page_groups"][index]["devices"] if k in by_key]
            placed.update(d.key for d in members)
            jobs.append((index if len(members) > 1 else None, members))
        return jobs

    def group_title(self, index: int) -> str:
        return self.config["page_groups"][index].get("title", "").strip() or "Combined"

    def _members(self, module: Module, devices: list[Device]) -> list[tuple]:
        """(label, spec, drawing size) of the controllers that have something to print."""
        result = []
        for device in devices:
            spec = self.page_set(module, device)
            if spec.rows:
                result.append((self.device_label(device), spec,
                               self.config["page_drawing"].get(device.key, "medium")))
        return result

    def _group_render(self, module: Module, index: int, members: list[tuple]) -> tuple:
        """(what the pages depend on, function that draws them)."""
        group = self.config["page_groups"][index]
        title = group.get("title", "").strip() or "  +  ".join(name for name, _, _ in members)
        style, columns, text = (self.config["page_style"], group.get("columns", 2),
                                group.get("text", "normal"))
        parts = [module.name, title, style, columns, text,
                 [[history.spec_data(spec), drawing] for _, spec, drawing in members]]
        return parts, lambda: combined.render_combined(
            module.name, title, [combined.Member(spec, drawing) for _, spec, drawing in members],
            style, columns, text)

    def render_group(self, module: Module, index: int, devices: list[Device]) -> list:
        members = self._members(module, devices)
        return self._group_render(module, index, members)[1]() if members else []

    # -- generation ----------------------------------------------------------------
    @staticmethod
    def _bindings(spec: PageSet) -> dict:
        return {key_label(row.key): " / ".join(row.actions) for row in spec.rows}

    def _jobs(self, module: Module, log: Log = lambda m: None) -> list[Job]:
        """What has to be on paper for one aircraft. Nothing is drawn yet."""
        devices = self.included_devices(module)
        names = [self.device_label(d) for d in devices]
        style, layout = self.config["page_style"], self.config["page_layout"]
        jobs, seen = [], set()
        for group, members in self.page_jobs(module):
            device = members[0]
            try:
                if group is None:
                    spec = self.page_set(module, device)
                    fingerprint = (spec.hardware.split(" [")[0], spec.position, spec.grip, tuple(
                        sorted((r.key, tuple(sorted(r.actions))) for r in spec.rows)))
                    if fingerprint in seen:
                        log(f"{module.name}: {spec.hardware} duplicates another entry - skipped")
                        continue
                    if not spec.rows:
                        continue
                    seen.add(fingerprint)
                    title = f"{spec.hardware} – {spec.position}" if spec.position \
                        else spec.hardware
                    # Tell controllers of the same model apart by their DCS name.
                    # (first, so that it stays visible in a narrow list)
                    which = f"{' '.join(device.name.split())} · " if names.count(title) > 1 else ""
                    jobs.append(Job(
                        device.key, history.signature(style, layout, history.spec_data(spec)),
                        f"DCSKB_{slug(module.name)}_{len(seen):02d}_{slug(title)}", which + title,
                        {self.device_label(device): self._bindings(spec)},
                        lambda spec=spec: render_pages(spec, style, layout)))
                else:
                    shared = self._members(module, members)
                    if not shared:
                        continue
                    seen.add(("group", group))
                    parts, render = self._group_render(module, group, shared)
                    title = self.group_title(group)
                    jobs.append(Job(
                        f"group:{device.key}", history.signature(*parts),
                        f"DCSKB_{slug(module.name)}_{len(seen):02d}_{slug(title)}",
                        f"{title}: {' + '.join(name for name, _, _ in shared)}",
                        {name: self._bindings(spec) for name, spec, _ in shared}, render))
            except Exception as exc:  # one bad device must not stop the batch
                log(f"ERROR {module.name} / {device.name}: {exc}")
        return jobs

    def _record(self) -> tuple[dict, dict]:
        """(everything remembered, the part for the current output folder)."""
        data = history.load(self.config.home)
        return data, data.setdefault(str(self.config.output_dir.resolve()), {})

    def _reusable(self, module: Module, jobs: list[Job], known: dict) -> dict:
        """identity -> remembered job whose pages are still right and still there."""
        folder = self.config.output_dir / module.kneeboard_id
        old = {j.get("identity"): j for j in known.get("jobs", []) if isinstance(j, dict)}
        return {job.identity: old[job.identity] for job in jobs
                if job.identity in old and old[job.identity].get("signature") == job.signature
                and history.intact(folder, old[job.identity])}

    def changes(self, modules: list[Module]) -> list[Change]:
        """What a generation would redo, and why, without drawing anything."""
        _, record = self._record()
        result = []
        for module in modules:
            known = record.get(module.folder)
            if not known:
                result.append(Change(module, "new"))
                continue
            jobs = self._jobs(module)
            reusable = self._reusable(module, jobs, known)
            if len(reusable) == len(jobs) == len(known.get("jobs", [])):
                result.append(Change(module, "unchanged"))
                continue
            after = {name: table for job in jobs for name, table in job.bindings.items()}
            lines = history.differences(known.get("bindings", {}), after)
            result.append(Change(module, "changed", lines or [
                "Same bindings; names, pictures, layout or settings changed, or a page file is "
                "missing."]))
        return result

    def last_pages(self, modules: list[Module]) -> list[GeneratedModule]:
        """The pages made before, if every one of these aircraft is still up to date."""
        _, record = self._record()
        result = []
        for module in modules:
            known = record.get(module.folder)
            jobs = self._jobs(module) if known else []
            reusable = self._reusable(module, jobs, known) if known else {}
            if not known or len(reusable) != len(jobs):
                return []
            entry = GeneratedModule(module, status="unchanged")
            for job in jobs:
                self._add_pages(entry, job, [self.config.output_dir / module.kneeboard_id / name
                                             for name, _ in reusable[job.identity]["files"]])
                entry.kept += len(reusable[job.identity]["files"])
            result.append(entry)
        return result

    @staticmethod
    def _add_pages(result: GeneratedModule, job: Job, files: list[Path]) -> None:
        for number, path in enumerate(files, 1):
            result.files.append(path)
            result.labels.append(f"{number}/{len(files)}  {job.label}")
            result.keys.append(f"{job.identity}|{number}")

    def generate(self, modules: list[Module], log: Log = print,
                 progress: Progress = lambda d, t: None, force: bool = False
                 ) -> list[GeneratedModule]:
        """Make the pages. Pages that would come out the same are kept, unless ``force``."""
        root = self.config.output_dir
        root.mkdir(parents=True, exist_ok=True)
        manifest_path = root / MANIFEST
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        if not isinstance(manifest, dict):
            manifest = {}
        data, record = self._record()

        results, made, kept = [], 0, 0
        total, done = len(modules), 0
        for module in modules:
            progress(done, total)
            done += 1
            folder = root / module.kneeboard_id
            folder.mkdir(parents=True, exist_ok=True)
            known = record.get(module.folder) or {}
            jobs = self._jobs(module, log)
            reusable = {} if force else self._reusable(module, jobs, known)
            keep = {(folder / name).resolve() for job in reusable.values() for name, _ in job["files"]}
            # Only files recorded as ours are removed before regenerating.
            for name in manifest.get(module.folder, []):
                old = (root / str(name)).resolve()
                if old.is_relative_to(root.resolve()) and old.suffix == ".png" and old not in keep:
                    old.unlink(missing_ok=True)

            result = GeneratedModule(module)
            remembered, bindings = [], {}
            for job in jobs:
                try:
                    if job.identity in reusable:
                        files = [folder / name for name, _ in reusable[job.identity]["files"]]
                        kept += len(files)
                        result.kept += len(files)
                    else:
                        files = []
                        for number, page in enumerate(job.render(), 1):
                            path = folder / f"{job.base}_p{number}.png"
                            if path.exists():           # not ours (not removed above)
                                path = installer.free_name(path)
                            page.save(path, "PNG", optimize=True)
                            files.append(path)
                        made += len(files)
                        log(f"{module.name}: {job.label} - {len(files)} page(s)")
                    self._add_pages(result, job, files)
                    remembered.append({"identity": job.identity, "signature": job.signature,
                                       "files": [[p.name, p.stat().st_size] for p in files]})
                    bindings.update(job.bindings)
                except Exception as exc:
                    log(f"ERROR {module.name} / {job.label}: {exc}")
            same = known and len(reusable) == len(jobs) == len(known.get("jobs", []))
            result.status = "unchanged" if same else "changed" if known else "new"
            if result.status == "unchanged":
                log(f"{module.name}: nothing changed, {result.kept} page(s) kept")
            record[module.folder] = {"jobs": remembered, "bindings": bindings}
            manifest[module.folder] = [p.relative_to(root).as_posix() for p in result.files]
            results.append(result)
        manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        history.save(self.config.home, data)
        setups.keep_last(self.config)
        (root / GRIP_FILE).write_text(self.grip_assignment_text(modules), encoding="utf-8")
        try:
            log(f"Grip reminder: {self.write_grip_reminder(modules)}")
        except OSError as exc:       # e.g. the PDF is open in a viewer
            log(f"ERROR the grip reminder PDF could not be saved (is it open?): {exc}")
        log(f"{made} page(s) created, {kept} unchanged page(s) kept. Saved to {root}")
        progress(total, total)
        return results

    # -- installation ----------------------------------------------------------------
    @property
    def install_manifest(self) -> Path:
        return self.config.home / "installed.json"

    # -- which pages the player wants in DCS -------------------------------------
    def page_selected(self, result: GeneratedModule, index: int) -> bool:
        return result.keys[index] not in self.config["skipped_pages"].get(result.module.folder, [])

    def set_page_selected(self, result: GeneratedModule, index: int, selected: bool) -> None:
        # Only exclusions are stored, so newly produced pages are included.
        skipped = self.config["skipped_pages"]
        keys = [k for k in skipped.get(result.module.folder, []) if k != result.keys[index]]
        if not selected:
            keys.append(result.keys[index])
        if keys:
            skipped[result.module.folder] = keys
        else:
            skipped.pop(result.module.folder, None)
        self.config.save()

    def _kneeboard_folders(self, module: Module) -> list[Path]:
        root = self.current_installation().kneeboard_dir
        return [root / i for i in (module.kneeboard_id, *extra_kneeboard_ids(module.folder))]

    def outdated_pages(self, generated: list[GeneratedModule],
                       items: list[installer.InstallItem]) -> list[Path]:
        """Pages of these aircraft installed earlier that are not wanted now.

        Only aircraft set to install are considered, and only their own files:
        several modules can share one kneeboard folder.
        """
        current = {i.target for i in items}
        result = []
        for entry in generated:
            if not self.config["modules"].get(entry.module.folder, {}).get("install"):
                continue
            own = re.compile(rf"DCSKB_{re.escape(slug(entry.module.name))}_\d\d_")
            found = installer.stale_files(self.install_manifest,
                                          set(self._kneeboard_folders(entry.module)), current)
            result += [p for p in found if own.match(p.name)]
        return result

    def install_plan(self, generated: list[GeneratedModule]) -> list[installer.InstallItem]:
        installation = self.current_installation()
        copies: dict[Path, Path] = {}
        for result in generated:
            wanted = [source for index, source in enumerate(result.files)
                      if not result.keys or self.page_selected(result, index)]
            for folder in self._kneeboard_folders(result.module):
                for source in wanted:
                    copies[folder / source.name] = source
        grip_file = self.config.output_dir / GRIP_FILE
        if copies and grip_file.is_file():
            copies[installation.kneeboard_dir / GRIP_FILE] = grip_file
        return installer.plan([(source, target) for target, source in copies.items()])
