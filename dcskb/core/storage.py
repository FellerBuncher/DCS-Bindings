"""Human-readable JSON persistence of every choice the user makes."""
from __future__ import annotations

import copy
import json
import os
import shutil
import time
from pathlib import Path

from .detect import desktop_dir, documents_dir

SCHEMA = 1

DEFAULTS: dict = {
    "schema": SCHEMA,
    "theme": "dark",
    "box_grid": False,           # DCS-ButtonBox: show guide lines
    "logo": "",
    "saved_games": "",           # chosen DCS Saved Games folder
    "install_dir": "",           # chosen DCS program folder
    "output_dir": "",
    "reminder_dir": "",          # empty = the desktop
    "include_defaults": True,
    "online_search": True,
    "check_updates": True,       # ask GitHub for a newer release at startup
    "page_style": "day",
    "page_layout": "guide",      # or "table"
    "hardware_overrides": {},    # device key -> component id
    "excluded_devices": [],      # device keys the user unticked
    "included_devices": [],      # device keys the user force-ticked
    "custom_names": {},          # device key -> label
    "positions": {},             # device key -> where it sits ("Left", "Bottom", ...)
    "intended_doubles": [],      # double bindings the player marked as on purpose
    "backup_dir": "",            # bindings backups; empty = Documents
    "unneeded_functions": [],    # advised functions the player does not want to map
    "hand_controls": "",         # "throttle"/"collective"/"both" owned; empty = not answered yet
    "left_hand": {},             # module folder -> "throttle"/"collective"/"both" if chosen
    "remember_session": False,   # set after a successful scan: reread at next start
    "last_step": 0,
    "window": {},                # width, height, maximized
    "show_old_entries": False,
    "skipped_pages": {},         # module folder -> page keys the player does not install
    "page_groups": [],           # shared pages: {"devices": [keys], "title", "columns", "text"}
    "page_drawing": {},          # device key -> drawing size on a shared page
    "page_edits": {},            # module folder -> device key -> DCS key -> {"hide", "text"}
    "owned_grips": [],           # grip ids the player has; empty = offer all
    "grips": {},                 # module folder -> device key -> grip id
    "images": {},                # item id -> {"files": [...], "selected": path}
    "hotspots": {},              # callout id -> {"views": {image: {DCS key: [x, y]}}}
    "control_names": {},         # callout id -> {DCS key: label}
    "grip_maps": {},             # base+grip -> {reference key: key sent on that base}
    "grip_reference": {},        # grip id -> callout id whose names/callouts define it
    "modules": {},               # module folder -> {"selected": bool, "install": bool}
}


def migrate(data: dict) -> dict:
    """Bring settings written by an older version up to date, in place."""
    # Up to 1.4.1 the only question was whether there is a collective next to the throttle.
    had_collective = data.pop("has_collective", None)
    if had_collective is not None:
        data.setdefault("hand_controls", "both" if had_collective else "throttle")
    return data


def default_home() -> Path:
    if override := os.environ.get("DCSKB_HOME"):
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "DCSKneeboardGenerator"


class Config:
    def __init__(self, home: Path | None = None):
        self.home = Path(home) if home else default_home()
        self.path = self.home / "config.json"
        self.warning = ""
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    @property
    def image_dir(self) -> Path:
        return self.home / "images"

    @property
    def hardware_dir(self) -> Path:
        return self.home / "hardware.d"

    def load(self) -> None:
        if not self.path.is_file():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("top level is not an object")
        except (OSError, ValueError) as exc:
            backup = self.path.with_name(f"config.corrupt-{int(time.time())}.json")
            try:
                shutil.copy2(self.path, backup)
            except OSError:
                pass
            self.warning = (f"Settings file was damaged ({exc}). Defaults are in use; "
                            f"the old file was kept as {backup.name}.")
            return
        for key, value in migrate(loaded).items():
            # Ignore values whose type no longer matches (hand edits).
            if key not in DEFAULTS or DEFAULTS[key] is None \
                    or isinstance(value, type(DEFAULTS[key])):
                self.data[key] = value

    def save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)

    def __getitem__(self, key: str):
        return self.data[key]

    def __setitem__(self, key: str, value) -> None:
        self.data[key] = value

    @property
    def reminder_dir(self) -> Path:
        return Path(self.data["reminder_dir"]) if self.data["reminder_dir"] else desktop_dir()

    @property
    def backup_dir(self) -> Path:
        return Path(self.data["backup_dir"]) if self.data["backup_dir"]             else documents_dir() / "DCS-Bindings Backups"

    @property
    def output_dir(self) -> Path:
        return Path(self.data["output_dir"] or Path.home() / "Documents" / "DCS Kneeboards")
