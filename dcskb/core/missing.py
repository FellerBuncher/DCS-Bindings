"""Advise on functions an aircraft offers that no controller has yet.

The list of functions comes from the DCS install itself (the module's own joystick profile), so
nothing is suggested that the aircraft does not have. The basics below are recognised by name;
everything else that DCS files under the stick, throttle or collective is grouped per switch.
Nothing is changed here; the player binds functions in DCS (or marks them as not needed).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .conflicts import Controller, exists
from .models import Function, Module
from .modules import is_helicopter

KINDS = {
    "basic": "Not mapped",
    "switch": "Switch not mapped",
    "partly": "Switch only partly mapped",
}


@dataclass(frozen=True)
class Basic:
    ident: str
    label: str
    pattern: str
    without: str = r"$^"             # names that only look like it
    where: str = "any"               # "axis", "key" or "any"
    aircraft: str = "all"            # "all", "plane" or "helicopter"
    folders: str = ""                # only these input folders (pattern)


_NOT_FLIGHT = r"trim|camera|view|zoom|slew|cursor|tdc|autopilot|sight|radar|seeker|tilt|knob|" \
              r"brake|friction|gun|antenna|designator"
BASICS = (
    Basic("pitch", "Pitch", r"\bpitch\b", _NOT_FLIGHT, "axis"),
    Basic("roll", "Roll", r"\broll\b", _NOT_FLIGHT, "axis"),
    Basic("rudder", "Rudder / pedals", r"\brudder|\byaw\b|\bpedals?\b|anti-torque", _NOT_FLIGHT,
          "axis"),
    Basic("throttle", "Throttle", r"\bthrust\b|\bthrottle", _NOT_FLIGHT, "axis", "plane"),
    Basic("collective", "Collective", r"\bcollective\b", _NOT_FLIGHT, "axis", "helicopter"),
    Basic("trim", "Trim", r"\btrim", where="key"),
    Basic("trigger", "Gun trigger", r"\btrigger\b|\bfire (the )?(gun|cannon)|\b(gun|cannon) fire",
          r"radio|\bmic|intercom|\bics\b|safety|guard", "key"),
    Basic("release", "Weapon release",
          r"weapons? (release|fire|launch)|release weapons?|\bpickle\b|bombs? (release|drop)|"
          r"release bombs?|launch missile", r"knob|mode|safety|select", "key"),
    Basic("countermeasures", "Countermeasures (chaff / flare)",
          r"\bchaff|\bflares?\b|countermeasure|\bcms\b|\bdispens", r"knob|volume|light", "key"),
    Basic("radio", "Radio / push to talk",
          r"push.to.talk|\bptt\b|\bcomms? switch|\bmic(rophone)?\b|\brts\b|radio trigger|"
          r"\btransmit\b|\bvoip\b", r"volume|knob|channel|selector", "key"),
    Basic("slew", "Cursor / TDC slew", r"\btdc\b|designator control|\bcursor\b|\bslew"),
    Basic("gear", "Landing gear", r"\blanding gear\b|\bgear (up|down|handle|lever|control)|"
          r"\bgear\b.*\b(up|down)\b", r"steer|horn|warning|light|emergency|silence|lock|pin\b",
          "key", "plane"),
    Basic("flaps", "Flaps", r"\bflaps?\b", r"light|cowl|radiator|indicator|emergency",
          aircraft="plane"),
    Basic("airbrake", "Airbrake / speedbrake", r"\b(speed|air|dive) ?brakes?\b",
          r"light|indicator", aircraft="plane"),
    Basic("wheelbrake", "Wheel brakes", r"\bwheel ?brakes?\b|\btoe ?brakes?\b|\bbrakes? pedal",
          r"parking|emergency|speed|anti", aircraft="plane"),
    Basic("steering", "Nosewheel steering", r"\bnose ?wheel\b|\bnws\b", r"light|indicator", "key",
          "plane"),
    Basic("refuel", "Air refuelling door / probe", r"\brefuel|\baar\b|\bprobe\b",
          r"light|pressure|heat|indicator|ground", "key", "plane"),
    Basic("hook", "Arresting hook", r"\bhook\b", r"light|bypass|indicator", "key", "plane",
          r"^(fa-18|f-14|f4u|su-33)"),
)

_POSITION = re.compile(r"[\s,:(/-]+(up|down|left|right|fwd|forward|aft|back(ward)?|center|centre|"
                       r"middle|press(ed)?|depress(ed)?|push|pull|on|off|in|out|inboard|outboard|"
                       r"(1st|2nd|first|second) detent|open|close|extend|retract)\)?$", re.I)
# "Cyclic - Flare Button": the grip a switch is on, not a switch.
_GRIP = re.compile(r"(\w+ )?(hotas|stick|throttle|cyclic|collective)( grip| stick)?", re.I)
# Combined commands for special hardware ("FWD else CENTER") double the plain ones.
_VARIANT = re.compile(r"\belse\b|/.*\btoggle\b|\btoggle\b", re.I)


def switch_of(name: str) -> str:
    """'TMS Switch - Up' -> 'TMS Switch', 'HOTAS Boat Switch Forward' -> 'HOTAS Boat Switch'."""
    head, dash, _ = name.rpartition(" - ")
    if dash and not _GRIP.fullmatch(head.strip()):
        return head.strip()
    while (shorter := _POSITION.sub("", name)) != name and shorter.strip():
        name = shorter
    return name.strip()


@dataclass
class Missing:
    module: str                      # input folder
    aircraft: str
    kind: str
    subject: str
    names: list[str] = field(default_factory=list)   # what to look for in DCS's Controls screen
    mapped: list[str] = field(default_factory=list)  # positions of the switch that are bound
    ident: str = ""                  # stable across scans: used to remember "not needed"
    unneeded: bool = False

    @property
    def important(self) -> bool:
        return self.kind == "basic" and not self.unneeded


@dataclass
class Catalogue:
    """What one aircraft offers, sorted out once per scan."""
    basics: list[tuple[Basic, list[str]]]
    switches: dict[str, list[str]]


def catalogue(module: Module) -> Catalogue:
    functions = sorted(module.functions, key=lambda f: (f.name.lower(), f.is_axis))
    kind = "helicopter" if is_helicopter(module.folder) else "plane"
    basics = []
    for basic in BASICS:
        if basic.aircraft not in ("all", kind) or \
                (basic.folders and not re.search(basic.folders, module.folder, re.I)):
            continue
        wanted, unwanted = re.compile(basic.pattern, re.I), re.compile(basic.without, re.I)
        names = [f.name for f in functions
                 if basic.where in ("any", "axis" if f.is_axis else "key")
                 and wanted.search(f.name) and not unwanted.search(f.name)]
        if names:                    # an aircraft without the function gets no advice about it
            basics.append((basic, list(dict.fromkeys(names))))
    switches: dict[str, list[str]] = {}
    for function in functions:
        if function.hands_on and not _VARIANT.search(function.name):
            members = switches.setdefault(switch_of(function.name), [])
            if function.name not in members:
                members.append(function.name)
    return Catalogue(basics, switches)


def find(module: Module, controllers: list[Controller], offered: Catalogue) -> list[Missing]:
    bound = {b.action for c in controllers for source in (module.bindings, module.hidden)
             for b in source.get(c.key, []) if exists(b, c)}
    result, covered = [], set()

    def add(kind, ident, subject, names, mapped=()):
        result.append(Missing(module.folder, module.name, kind, subject, names, list(mapped),
                              f"{module.folder}|{ident}"))

    for basic, names in offered.basics:
        if not bound.intersection(names):
            # Plain names first: "Pitch" before "Pitch Up (slow)".
            add("basic", f"basic:{basic.ident}", basic.label, sorted(names, key=len))
            covered.update(names)
    for switch, names in offered.switches.items():
        open_names = [n for n in names if n not in bound]
        if not open_names or covered.issuperset(open_names):
            continue
        mapped = [n for n in names if n in bound]
        add("partly" if mapped else "switch", f"switch:{switch}", switch, open_names, mapped)
    order = list(KINDS)
    return sorted(result, key=lambda m: order.index(m.kind))     # stable: basics keep their order


def report_text(found: list[Missing]) -> str:
    lines, aircraft = ["DCS-Bindings - functions not mapped to a controller", ""], None
    for entry in found:
        if entry.aircraft != aircraft:
            aircraft = entry.aircraft
            lines += [aircraft, "=" * len(aircraft)]
        note = "  [marked as not needed]" if entry.unneeded else ""
        lines.append(f"{KINDS[entry.kind]}: {entry.subject}{note}")
        lines += [f"    in DCS: {name}" for name in entry.names]
        lines += [f"    already mapped: {name}" for name in entry.mapped]
        lines.append("")
    return "\n".join(lines)
