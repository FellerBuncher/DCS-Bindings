"""Application logic used by the UI (and usable from scripts or tests)."""
from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import boxshare, detect, gripmap, installer, schematics
from .hardware import NO_GRIP, HardwareDatabase, Item
from .images import ImageStore, quality
from .models import DcsInstallation, Device, Module, ScanResult
from .modules import extra_kneeboard_ids
from .naming import key_label
from .parser import Scanner
from .render import PageSet, Row, render_pages
from .storage import Config

Log = Callable[[str], None]
Progress = Callable[[int, int], None]

KIND_ORDER = ["stick", "throttle", "collective", "pedals", "mfd", "ufc", "button_box", "other"]
MANIFEST = "generated.json"
GRIP_FILE = "GripAssignments.txt"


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


@dataclass
class GeneratedModule:
    module: Module
    files: list[Path] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)      # one per file


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]+", "_", text).strip("_") or "item"


class KneeboardService:
    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self.hardware = HardwareDatabase(self.config.hardware_dir)
        self.images = ImageStore(self.config)
        self.installations: list[DcsInstallation] = []
        self.scan: ScanResult | None = None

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
        scanner = Scanner(installation, self.config["include_defaults"], log)
        self.scan = scanner.scan(progress)
        return self.scan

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

    def device_label(self, device: Device) -> str:
        custom = self.config["custom_names"].get(device.key)
        if custom:
            return custom
        component = self.component_for(device)
        label = component.full_name if component else " ".join(device.name.split())
        twins = [d for d in (self.scan.devices.values() if self.scan else []) if d.name == device.name]
        return f"{label} [{device.short_guid}]" if len(twins) > 1 else label

    def is_included(self, device: Device) -> bool:
        if device.key in self.config["excluded_devices"]:
            return False
        if device.key in self.config["included_devices"]:
            return True
        # Hide stale GUIDs left behind when Windows re-enumerated a device.
        if device.connected is False and self.scan:
            return not any(d.name == device.name and d.connected for d in self.scan.devices.values())
        return True

    def set_included(self, device: Device, included: bool) -> None:
        for name, wanted in (("included_devices", included), ("excluded_devices", not included)):
            values = [k for k in self.config[name] if k != device.key]
            self.config[name] = values + [device.key] if wanted else values
        self.config.save()

    def included_devices(self, module: Module) -> list[Device]:
        devices = [self.scan.devices[k] for k in module.bindings]
        devices = [d for d in devices if self.is_included(d)]

        def order(device):
            component = self.component_for(device)
            kind = component.kind if component else "other"
            return (KIND_ORDER.index(kind) if kind in KIND_ORDER else 99, device.name, device.guid)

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
                    controls=data["controls"], panel=data["panel"])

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

    def grip_assignment_text(self, modules: list[Module]) -> str:
        blocks = []
        for module in modules:
            names: dict[str, list[str]] = {"stick": [], "collective": []}
            for device in self.included_devices(module):
                grip = self.hardware.grips.get(self.grip_id(module, device))
                if grip and grip.slot in names and grip.name not in names[grip.slot]:
                    names[grip.slot].append(grip.name)
            blocks.append(f"{module.name}\n"
                          f"Stick Grip: {', '.join(names['stick']) or 'None'}\n"
                          f"Collective Grip: {', '.join(names['collective']) or 'None'}\n")
        return "\n".join(blocks)

    # -- presentation ------------------------------------------------------------
    def profile(self, module: Module, device: Device) -> Profile:
        component = self.component_for(device)
        grip = self.hardware.grips.get(self.grip_id(module, device))
        label = self.device_label(device)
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
                       component.kind if component else "other", search)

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
        if schematics.build(profile.layout) or (profile.component and profile.component.panel):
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

    def page_set(self, module: Module, device: Device) -> PageSet:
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
        photo, points = self.callout_base(profile)
        panel = profile.component.panel if profile.component else {}
        return PageSet(
            panel=panel, names=profile.controls, views=self.views(profile), aircraft=module.name, hardware=profile.hardware_name,
            grip=profile.grip.name if profile.grip else "",
            rows=list(rows.values()), image=photo, hotspots=points, layout=profile.layout)

    # -- generation ----------------------------------------------------------------
    def generate(self, modules: list[Module], log: Log = print,
                 progress: Progress = lambda d, t: None) -> list[GeneratedModule]:
        root = self.config.output_dir
        root.mkdir(parents=True, exist_ok=True)
        manifest_path = root / MANIFEST
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        if not isinstance(manifest, dict):
            manifest = {}

        results = []
        jobs = [(m, self.included_devices(m)) for m in modules]
        total, done = sum(len(d) for _, d in jobs), 0
        for module, devices in jobs:
            folder = root / module.kneeboard_id
            folder.mkdir(parents=True, exist_ok=True)
            # Only files recorded as ours are removed before regenerating.
            for name in manifest.get(module.folder, []):
                old = (root / str(name)).resolve()
                if old.is_relative_to(root.resolve()) and old.suffix == ".png":
                    old.unlink(missing_ok=True)
            result = GeneratedModule(module)
            seen = set()
            for device in devices:
                progress(done, total)
                done += 1
                try:
                    spec = self.page_set(module, device)
                    fingerprint = (spec.hardware.split(" [")[0], spec.grip, tuple(
                        sorted((r.key, tuple(sorted(r.actions))) for r in spec.rows)))
                    if fingerprint in seen:
                        log(f"{module.name}: {spec.hardware} duplicates another entry - skipped")
                        continue
                    seen.add(fingerprint)
                    pages = render_pages(spec, self.config["page_style"], self.config["page_layout"])
                    base = f"DCSKB_{slug(module.name)}_{len(seen):02d}_{slug(spec.hardware)}"
                    for number, page in enumerate(pages, 1):
                        path = folder / f"{base}_p{number}.png"
                        if path.exists():           # not ours (not removed above)
                            path = installer.free_name(path)
                        page.save(path, "PNG", optimize=True)
                        result.files.append(path)
                        result.labels.append(f"{spec.hardware}  ({number}/{len(pages)})")
                    log(f"{module.name}: {spec.hardware} - {len(pages)} page(s)")
                except Exception as exc:  # one bad device must not stop the batch
                    log(f"ERROR {module.name} / {device.name}: {exc}")
            manifest[module.folder] = [p.relative_to(root).as_posix() for p in result.files]
            results.append(result)
        manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        (root / GRIP_FILE).write_text(self.grip_assignment_text(modules), encoding="utf-8")
        log(f"Saved to {root}")
        progress(total, total)
        return results

    # -- installation ----------------------------------------------------------------
    @property
    def install_manifest(self) -> Path:
        return self.config.home / "installed.json"

    def install_plan(self, generated: list[GeneratedModule]) -> list[installer.InstallItem]:
        installation = self.current_installation()
        copies: dict[Path, Path] = {}
        for result in generated:
            ids = [result.module.kneeboard_id, *extra_kneeboard_ids(result.module.folder)]
            for kneeboard_id in ids:
                for source in result.files:
                    copies[installation.kneeboard_dir / kneeboard_id / source.name] = source
        grip_file = self.config.output_dir / GRIP_FILE
        if copies and grip_file.is_file():
            copies[installation.kneeboard_dir / GRIP_FILE] = grip_file
        return installer.plan([(source, target) for target, source in copies.items()])
