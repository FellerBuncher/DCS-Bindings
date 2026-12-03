"""Plain data objects shared by the core and the UI."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class DcsInstallation:
    label: str                      # "DCS" or "DCS.openbeta"
    saved_games: Path
    install_dir: Path | None = None

    @property
    def input_dir(self) -> Path:
        return self.saved_games / "Config" / "Input"

    @property
    def kneeboard_dir(self) -> Path:
        return self.saved_games / "Kneeboard"


@dataclass(frozen=True)
class Binding:
    key: str                        # DCS key name, e.g. JOY_BTN5
    action: str
    category: str = ""
    modifiers: tuple[str, ...] = ()
    is_axis: bool = False
    source: str = "user"            # "user" or "default"


@dataclass
class Device:
    key: str                        # full DCS name including GUID
    name: str                       # name without GUID
    guid: str = ""
    connected: bool | None = None   # None = unknown
    last_used: float = 0.0          # newest binding file
    stale: bool = False             # old ID left behind by the same controller

    @property
    def short_guid(self) -> str:
        return self.guid[:8]


@dataclass
class Module:
    folder: str                     # folder under Config/Input
    name: str                       # display name
    kneeboard_id: str               # folder under Saved Games/Kneeboard
    bindings: dict[str, list[Binding]] = field(default_factory=dict)  # device key -> bindings
    warnings: list[str] = field(default_factory=list)
    # DCS's own camera/UI defaults: left off the pages, but they still fire in game.
    hidden: dict[str, list[Binding]] = field(default_factory=dict)

    def count(self) -> int:
        return sum(len(b) for b in self.bindings.values())


@dataclass
class ScanResult:
    installation: DcsInstallation
    modules: list[Module] = field(default_factory=list)
    devices: dict[str, Device] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
