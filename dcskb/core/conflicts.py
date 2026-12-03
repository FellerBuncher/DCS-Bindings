"""Find double bindings: places where DCS will do two things at once, or one thing twice.

Nothing is changed here; the player fixes bindings in DCS (or marks them as intended).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import luatable
from .models import Binding, Module
from .naming import key_label
from .parser import guid_of

# Most harmful first. "twice" is usually on purpose and therefore only informative.
KINDS = {
    "axis": "One axis function on several axes",
    "input": "One input with several functions",
    "modifier": "Modifier button that also has its own function",
    "twice": "One function on several buttons (often on purpose)",
}
SERIOUS = ("axis", "input", "modifier")


@dataclass
class Conflict:
    module: str                      # input folder
    aircraft: str
    kind: str
    subject: str                     # what is doubled
    details: list[str] = field(default_factory=list)
    inputs: set = field(default_factory=set)         # {(device key, DCS key)}
    ident: str = ""                  # stable across scans: used to remember "on purpose"
    intended: bool = False

    @property
    def serious(self) -> bool:
        return self.kind in SERIOUS and not self.intended


@dataclass
class Controller:
    key: str
    label: str
    axes: set | None = None          # axis keys the hardware has; None = unknown
    has_no_axes: bool = False        # a frame or panel, when the hardware cannot be asked


def _exists(binding: Binding, controller: Controller) -> bool:
    """DCS assigns default axes to any controller, including ones without that axis."""
    if not binding.is_axis or binding.source == "user":
        return True
    if controller.axes is not None:
        return binding.key in controller.axes
    return not controller.has_no_axes


def _input(controller: Controller, binding: Binding) -> str:
    modifiers = "".join(f"{key_label(m) if m.startswith('JOY_') else m} + "
                        for m in binding.modifiers)
    return f"{controller.label}: {modifiers}{key_label(binding.key)}"


def _described(controller: Controller, binding: Binding) -> str:
    origin = "yours" if binding.source == "user" else "DCS default"
    return f"{_input(controller, binding)}  ({origin})"


def _modifier_buttons(folder: Path) -> dict[str, tuple[str, str]]:
    """Modifier name -> (controller GUID, DCS key), for modifiers that sit on a controller."""
    try:
        data = luatable.load_file(folder / "modifiers.lua")
    except luatable.LuaParseError:
        return {}
    found = {}
    for name, entry in (data.items() if isinstance(data, dict) else ()):
        if isinstance(entry, dict):
            guid, key = guid_of(str(entry.get("device", ""))), str(entry.get("key", ""))
            if guid and key.startswith("JOY_"):
                found[str(name)] = (guid, key)
    return found


def find(module: Module, controllers: list[Controller], input_dir: Path) -> list[Conflict]:
    entries = []                     # (controller, binding, listed on the pages)
    for controller in controllers:
        for listed, source in ((True, module.bindings), (False, module.hidden)):
            entries += [(controller, b, listed) for b in source.get(controller.key, [])
                        if _exists(b, controller)]
    result = []

    def add(kind, subject, ident, members, details):
        result.append(Conflict(
            module.folder, module.name, kind, subject, details,
            {(c.key, b.key) for c, b in members},
            "|".join([module.folder, kind, ident,
                      *sorted({f"{c.key}:{b.key}:{b.action}" for c, b in members})])))

    # One axis function driven by two axes: they fight each other.
    axes: dict[str, list] = {}
    for controller, binding, listed in entries:
        if binding.is_axis:
            axes.setdefault(binding.action, []).append((controller, binding, listed))
    for action, found in sorted(axes.items()):
        if len({(c.key, b.key) for c, b, _ in found}) > 1 and any(l for _, _, l in found):
            members = [(c, b) for c, b, _ in found]
            add("axis", action, action, members, [_described(c, b) for c, b in members])

    # One input doing two things.
    inputs: dict[tuple, list] = {}
    for controller, binding, _ in entries:
        inputs.setdefault((controller.key, binding.key, frozenset(binding.modifiers)),
                          []).append((controller, binding))
    for members in inputs.values():
        if len({b.action for _, b in members}) > 1 and any(b.source == "user" for _, b in members):
            controller, first = members[0]
            add("input", _input(controller, first), "", members,
                [f"{b.action}  ({'yours' if b.source == 'user' else 'DCS default'})"
                 for _, b in members])

    # A modifier that also does something by itself fires every time it is held.
    used = {m for _, b, _ in entries for m in b.modifiers}
    modifiers = _modifier_buttons(input_dir / module.folder)
    for name in sorted(used & set(modifiers)):
        guid, key = modifiers[name]
        members = [(c, b) for c, b, _ in entries
                   if guid_of(c.key) == guid and b.key == key and not b.modifiers
                   and not b.is_axis]
        if members:
            controller, first = members[0]
            add("modifier", _input(controller, first), name, members,
                [f"also does: {b.action}" for _, b in members])

    # The same function on two buttons: only worth showing when the player did both.
    actions: dict[str, list] = {}
    for controller, binding, _ in entries:
        if not binding.is_axis and binding.source == "user":
            actions.setdefault(binding.action, []).append((controller, binding))
    for action, members in sorted(actions.items()):
        if len({(c.key, b.key, b.modifiers) for c, b in members}) > 1:
            add("twice", action, action, members, [_input(c, b) for c, b in members])

    order = list(KINDS)
    return sorted(result, key=lambda c: (order.index(c.kind), c.subject.lower()))


def report_text(conflicts: list[Conflict]) -> str:
    lines, aircraft = ["DCS-Bindings - double bindings", ""], None
    for conflict in conflicts:
        if conflict.aircraft != aircraft:
            aircraft = conflict.aircraft
            lines += [aircraft, "=" * len(aircraft)]
        note = "  [marked as on purpose]" if conflict.intended else ""
        lines.append(f"{KINDS[conflict.kind]}: {conflict.subject}{note}")
        lines += [f"    {detail}" for detail in conflict.details]
        lines.append("")
    return "\n".join(lines)
