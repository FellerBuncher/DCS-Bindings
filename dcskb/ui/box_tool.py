"""DCS-ButtonBox: draw your button box, then press each control to wire it up."""
from __future__ import annotations

import copy
import re
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox,
                               QFileDialog, QSpinBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .. import __version__
from ..core import panel, schematics
from ..core.boxshare import EXTENSION, device_name_from_match
from ..core.hardware import Item
from ..core.images import ALLOWED_UPLOADS, decode_image
from ..core.livepad import AXIS_KEYS, ControllerReader, PressDetector
from ..core.models import Device
from ..core.naming import key_label, key_sort
from ..core.service import KneeboardService
from .box_sizes import BoxSizeDialog, ColourBox
from .common import button, hint, pixmap
from .panel_board import GRID, SELECT, Board
from .theme import colour, stylesheet

TOOL_NAME = "DCS-ButtonBox"
DATA = Path(__file__).resolve().parent.parent / "data"
MANUAL_KEYS = [f"JOY_BTN{n}" for n in range(1, 129)] + \
    [f"JOY_BTN_POV{h}_{w}" for h in (1, 2, 3, 4) for w in "URDL"] + list(AXIS_KEYS)
TOOLS = ((SELECT, "Select / move"), *((t, panel.TYPE_NAMES[t]) for t in panel.TYPES))
UNDO_LIMIT = 100
TOOL_TIPS = {"knob": "Digital knob: sends a button for each click left or right",
             "pot": "Analog knob (potentiometer): moves an axis between two end stops",
             "dial": "Rotary selector with fixed positions",
             "poly": "Click corner after corner; click the first one again to close the shape",
             "line": "Click point after point; Enter or a double click ends the line"}
CUSTOM = "custom"
ASK = {"press": "press it", "left": "turn it LEFT", "right": "turn it RIGHT",
       "axis": "turn it", "up": "flip it UP", "down": "flip it DOWN",
       "mid": "put it back in the MIDDLE",
       **{f"p{n}": f"turn it to position {n}" for n in range(1, 31)}}


class ButtonBoxTool(QMainWindow):
    def __init__(self, service: KneeboardService | None = None, box_id: str = "",
                 device_guid: str = "", from_app: bool = False, listen: bool = True):
        super().__init__()
        self.service = service or KneeboardService()
        self.from_app = from_app
        self.listen = listen
        self.reader: ControllerReader | None = None
        self.detector = PressDetector()
        self.waiting = False
        self.queue: list[tuple[int, str]] = []   # (object, input) still to ask for
        self.done: set[tuple[int, str]] = set()  # asked in this round: not to be taken away
        # settings for what is drawn next
        self.defaults = {"corner": panel.DEFAULT_CORNER, "path_corner": 0,
                         "positions": panel.DEFAULT_POSITIONS}
        self.turned: set[str] = set()              # types that are drawn sideways
        self.colours: dict[tuple[str, str], str] = {}      # (setting, type) -> colour
        self._flash_until = 0.0
        self.setWindowTitle(f"{TOOL_NAME} {__version__}")
        self.setWindowIcon(QIcon(str(DATA / "app.ico")))
        self.resize(1320, 840)
        self._reset_model()
        self._build()
        self.setStyleSheet(stylesheet(self.service.config["theme"]))
        self.load_box(box_id)
        if device_guid:
            self.device_id = device_guid.upper()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        if listen:
            self.open_controllers()
            self.timer.start(30)
        self._update()

    # -- layout --------------------------------------------------------------
    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 12, 14, 12)

        top = QHBoxLayout()
        layout.addLayout(top)
        top.addWidget(QLabel("Box"))
        self.boxes = QComboBox()
        self.boxes.setMinimumWidth(200)
        self.boxes.activated.connect(lambda _: self._switch_box())
        top.addWidget(self.boxes)
        top.addWidget(QLabel("Name"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. My startup panel")
        self.name.textEdited.connect(lambda _: self._changed())
        top.addWidget(self.name, 1)
        remap = button("Remap all controls", self.remap_all)
        remap.setToolTip("Keep the drawing and names, and press every control again on your own "
                         "box")
        top.addWidget(remap)
        top.addWidget(button("Import…", self._import))
        top.addWidget(button("Export…", self._export))

        tools = QHBoxLayout()
        tools.setSpacing(4)
        layout.addLayout(tools)
        self.tool_group = QButtonGroup(self)
        for value, label in TOOLS:
            if value in (panel.SHAPE_TYPES[0], panel.CONTROL_TYPES[0]):
                tools.addSpacing(14)
            choice = QPushButton(label)
            choice.setCheckable(True)
            choice.setProperty("tool", value)
            choice.setToolTip(TOOL_TIPS.get(value, ""))
            choice.setChecked(value == "button")
            choice.clicked.connect(lambda _=False, v=value: self.set_tool(v))
            self.tool_group.addButton(choice)
            tools.addWidget(choice)
        tools.addStretch()
        tools.addWidget(button("Undo", self.undo))

        row = QWidget()                          # settings of the tool or selected object
        row.setMinimumHeight(34)
        settings = QHBoxLayout(row)
        settings.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(row)
        self.settings: dict[str, tuple] = {}     # name -> (label, widget)
        for name, title, choices in (
                ("positions", "Positions", None),
                ("horizontal", "Rotate", [(False, "Upright"), (True, "Sideways")]),
                ("corner", "Corners", list(enumerate(panel.CORNER_NAMES))),
                ("colour", "Colour", [("", "Standard"), *((v, n) for n, v in panel.COLOURS)]),
                ("fill", "Fill", [("", "None"), *((v, n) for n, v in panel.COLOURS)])):
            caption = QLabel(title)
            if choices is None:
                widget = QSpinBox()
                widget.setRange(panel.POSITIONS[0], panel.POSITIONS[-1])
                widget.setKeyboardTracking(False)
                widget.setMinimumWidth(80)
                widget.valueChanged.connect(lambda value, n=name: self.set_option(n, value))
            else:
                widget = QComboBox()
                widget.setMinimumWidth(140)
                for value, text in choices:
                    widget.addItem(text, value)
                    if name in ("colour", "fill") and value:
                        widget.setItemData(widget.count() - 1, QColor(value), Qt.DecorationRole)
                if name in ("colour", "fill"):
                    widget.addItem("Custom…", CUSTOM)
                widget.activated.connect(
                    lambda _, n=name, c=widget: self._chosen_option(n, c.currentData()))
            settings.addWidget(caption)
            settings.addWidget(widget)
            settings.addSpacing(12)
            self.settings[name] = (caption, widget)
        self.points_buttons = {
            "edit": button("Edit points", self.edit_points),
            "add": button("Add point", self.add_point),
            "cut": button("Cut corner", self.cut_corner),
            "remove": button("Remove point", self.remove_point)}
        self.points_buttons["edit"].setToolTip("Turn this shape into one with corners to drag "
                                               "(or double-click it)")
        self.points_buttons["add"].setToolTip("A new point after the selected one (or double-click "
                                              "on a line)")
        for widget in self.points_buttons.values():
            settings.addWidget(widget)
        settings.addStretch()

        options = QHBoxLayout()
        layout.addLayout(options)
        self.ask = QCheckBox("Ask me to press a control as soon as I place it")
        self.ask.setChecked(True)
        options.addWidget(self.ask)
        options.addSpacing(14)
        self.snap = QCheckBox("Snap to grid")
        self.snap.setChecked(True)
        self.snap.toggled.connect(lambda on: setattr(self.board, "snap", on))
        options.addWidget(self.snap)
        options.addSpacing(14)
        self.grid = QCheckBox("Show grid")
        self.grid.setToolTip("Guide lines while drawing; they are not printed")
        self.grid.setChecked(self.service.config["box_grid"])
        self.grid.toggled.connect(self._grid_changed)
        options.addWidget(self.grid)
        options.addSpacing(14)
        faces_row = QHBoxLayout()                # the box itself: sizes and sides
        faces_row.addWidget(button("Box sizes…", self.edit_sizes))
        faces_row.addSpacing(14)
        faces_row.addWidget(QLabel("Box colour"))
        self.box_colour = ColourBox(self.colour_box)
        faces_row.addWidget(self.box_colour)
        faces_row.addSpacing(14)
        self.faces = QCheckBox("Top, bottom and sides")
        self.faces.setToolTip("Show the box unfolded, to place what is not on the front")
        self.faces.toggled.connect(lambda _: self._update())
        faces_row.addWidget(self.faces)
        faces_row.addSpacing(14)
        self.lock = QCheckBox("Same height on all sides")
        self.lock.setToolTip("Dragging the edge of one side sizes all four. The top and bottom "
                             "always have the front's width, the sides its length.")
        self.lock.setChecked(True)
        self.lock.toggled.connect(self._lock_changed)
        faces_row.addWidget(self.lock)
        faces_row.addSpacing(22)
        faces_row.addWidget(QLabel("Sides:"))
        self.side_checks: dict[str, QCheckBox] = {}
        for side in panel.SIDES:
            check = QCheckBox(side.title())
            check.setChecked(True)
            check.setToolTip(f"Untick to leave the {side} out, e.g. where the box is mounted")
            check.toggled.connect(lambda on, s=side: self.show_side(s, on))
            faces_row.addWidget(check)
            self.side_checks[side] = check
        faces_row.addStretch()
        self.axes = QCheckBox("Detect knobs and sliders that move an axis")
        self.axes.setChecked(True)
        self.axes.toggled.connect(self._axes_changed)
        options.addWidget(self.axes)
        options.addStretch()
        options.addWidget(button("Use a photo…", self._choose_photo))
        self.drawn_button = button("Use drawn panel", self._clear_photo)
        options.addWidget(self.drawn_button)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setAlignment(Qt.AlignCenter)
        self.banner.setMinimumHeight(52)
        layout.addWidget(self.banner)
        layout.insertLayout(layout.indexOf(self.banner), faces_row)

        middle = QHBoxLayout()
        layout.addLayout(middle, 1)
        self.board = Board()
        self.board.placed.connect(self.add_object)
        self.board.chosen.connect(self.choose)
        self.board.drag_started.connect(self._remember)
        self.board.geometry_changed.connect(self.set_geometry)
        self.board.spot_clicked.connect(self.click_photo)
        self.board.spot_moved.connect(self._move_spot)
        self.board.nudged.connect(self.nudge)
        self.board.drawn.connect(self.add_shape)
        self.board.draft_changed.connect(self._drafting)
        self.board.point_chosen.connect(self.choose_point)
        self.board.point_dragged.connect(self.move_point)
        self.board.insert_requested.connect(self.insert_point)
        self.board.convert_requested.connect(self.edit_points)
        self.board.drag_started.connect(self._note_origin)
        self.board.depth_dragged.connect(self.drag_depth)
        self.board.grid = self.grid.isChecked()
        middle.addWidget(self.board, 3)

        side = QVBoxLayout()
        middle.addLayout(side, 3)
        device_row = QHBoxLayout()
        self.device_label = hint("")
        device_row.addWidget(self.device_label, 1)
        device_row.addWidget(button("Change device", self._forget_device))
        device_row.addWidget(button("Rescan", self.open_controllers))
        side.addLayout(device_row)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Control", "Does", "Input", "Name (editable)"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 90)
        self.table.setColumnWidth(2, 90)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.cellClicked.connect(
            lambda row, _: self.choose(*self.table.item(row, 0).data(Qt.UserRole)))
        self.table.itemChanged.connect(self._rename)
        side.addWidget(self.table, 1)

        edit = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.setMinimumWidth(130)
        self.kind.activated.connect(lambda _: self.change_type(self.kind.currentData()))
        edit.addWidget(self.kind)
        self.label = QLineEdit()
        self.label.setPlaceholderText("label, e.g. Gear")
        self.label.textEdited.connect(self._relabel)
        self.label.returnPressed.connect(self.board.setFocus)
        edit.addWidget(self.label, 1)
        side.addLayout(edit)
        edit = QHBoxLayout()
        self.press_button = button("Press this input", self.press_again)
        self.all_button = button("Press all", self.wire_selected)
        self.skip_button = button("Skip", self.skip)
        self.clear_button = button("Unwire", self.clear_input)
        for widget in (self.press_button, self.all_button, self.skip_button, self.clear_button):
            edit.addWidget(widget)
        edit.addStretch()
        side.addLayout(edit)
        edit = QHBoxLayout()
        self.copy_button = button("Duplicate", self.duplicate_selected)
        self.delete_button = button("Delete", self.delete_selected)
        edit.addWidget(self.copy_button)
        edit.addWidget(self.delete_button)
        edit.addStretch()
        edit.addWidget(QLabel("or set by hand:"))
        self.manual = QComboBox()
        for key in MANUAL_KEYS:
            self.manual.addItem(key_label(key), key)
        self.manual.activated.connect(lambda _: self.assign(self.manual.currentData()))
        edit.addWidget(self.manual)
        side.addLayout(edit)

        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.auto = QCheckBox("DCS-Bindings recognises this device name automatically")
        bottom.addWidget(self.auto)
        bottom.addStretch()
        bottom.addWidget(button("Close", self.close))
        bottom.addWidget(button("Save button box", self.save, primary=True))

        QShortcut(QKeySequence(Qt.Key_Escape), self, self._escape)
        QShortcut(QKeySequence(Qt.Key_Delete), self.board, self._delete_key,
                  context=Qt.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key_R), self.board, self.rotate_selected,
                  context=Qt.WidgetShortcut)
        QShortcut(QKeySequence.Undo, self, self.undo)
        QShortcut(QKeySequence("Ctrl+D"), self, self.duplicate_selected)

    # -- model ---------------------------------------------------------------
    def _reset_model(self):
        self.item: Item | None = None
        self.item_id = ""
        self.objects: list[dict] = []
        self.names: dict[str, str] = {}
        self.photo_points: dict[str, list] = {}
        self.photo: Path | None = None
        self.device_id = ""
        self.selected = -1
        self.slot = ""
        self.vertex = -1                         # selected point of a free shape or line
        self.box = panel.default_box()           # sizes of the faces
        self.side = "right"                      # the side last sized
        self.origin: tuple | None = None         # objects and box when a drag began
        self.spot: tuple | None = None           # where the photo was clicked
        self.history: list = []
        self.typing = None                       # object whose label is being typed
        self.dirty = False

    def keys(self) -> list[str]:
        return sorted(panel.spots(self.objects), key=key_sort)

    def current(self) -> dict | None:
        return self.objects[self.selected] if 0 <= self.selected < len(self.objects) else None

    def current_key(self) -> str:
        item = self.current()
        return item["inputs"].get(self.slot, "") if item else ""

    def owner(self, key: str) -> tuple[int, str]:
        for index, item in enumerate(self.objects):
            for slot, wired in item["inputs"].items():
                if wired == key:
                    return index, slot
        return -1, ""

    def points(self) -> dict:
        if self.photo:
            return self.photo_points
        return {k: [x, y] for k, (x, y, _) in panel.spots(self.objects).items()}

    def load_box(self, box_id: str):
        self.cancel()
        self.board.cancel_draft()
        self._reset_model()
        box = self.service.hardware.components.get(box_id)
        if box and box.custom:
            self.item, self.item_id = box, box.id
            image_id = f"hw:{box.id}"
            self.names = {**box.controls, **self.service.config["control_names"].get(image_id, {})}
            self.photo = self.service.images.selected(image_id)
            saved = self.service.hotspot_views(image_id)
            if self.photo:
                self.photo_points = {k: list(v) for k, v in saved.get(str(self.photo), {}).items()}
            if box.drawing:
                self.box = panel.box_of(box.drawing)
                self.objects = copy.deepcopy(panel.objects_of(box.drawing))
            else:                                # saved by a version without drawing
                marked = dict(box.panel)
                for key, (x, y) in self.photo_points.items():
                    marked.setdefault(key, [x, y, "button"])
                self.objects = panel.from_panel(marked)
                for item in self.objects:
                    item["text"] = self.names.get(next(iter(item["inputs"].values())), "")
        else:
            self.item_id = self.service.hardware.new_custom_id()
        self._show_box_state(bool(panel.sides(self.objects, self.box))
                             or self.box != panel.default_box())
        self.name.setText(self.item.name if self.item else "")
        self.auto.setChecked(bool(self.item.match) if self.item else True)
        self.boxes.clear()
        self.boxes.addItem("New button box", "")
        for entry in self.service.custom_boxes():
            self.boxes.addItem(entry.name, entry.id)
        self.boxes.setCurrentIndex(max(0, self.boxes.findData(self.item.id if self.item else "")))
        if self.item:
            self._find_saved_device()
        self.dirty = False
        self._update()

    def _find_saved_device(self):
        wanted = device_name_from_match(self.item.match)
        if wanted and self.reader:
            matches = [g for g, n in self.reader.names.items() if n == wanted]
            if len(matches) == 1:
                self.device_id = matches[0]
        for key, value in self.service.config["hardware_overrides"].items():
            if value == self.item.id and (found := re.search(r"\{([^}]+)\}", key)):
                self.device_id = found[1].upper()

    def _discard_ok(self) -> bool:
        return not self.dirty or QMessageBox.question(
            self, TOOL_NAME, "Discard the unsaved changes to this box?") == QMessageBox.Yes

    def _switch_box(self):
        wanted = self.boxes.currentData()
        if not self._discard_ok():
            self.boxes.setCurrentIndex(max(0, self.boxes.findData(
                self.item.id if self.item else "")))
            return
        self.load_box(wanted)

    # -- undo ------------------------------------------------------------------
    def _remember(self):
        self.typing = None
        state = copy.deepcopy((self.objects, self.names, self.photo_points, self.box))
        if not self.history or self.history[-1] != state:
            self.history = [*self.history, state][-UNDO_LIMIT:]

    def undo(self):
        if self.board.draft:                     # while drawing: take back one point
            self.board.drop_point()
            return
        self.cancel()
        if not self.history:
            self._say("Nothing to undo.", "info")
            return
        self.objects, self.names, self.photo_points, self.box = self.history.pop()
        self._show_box_state(self.faces.isChecked())
        self.typing = None
        self.selected, self.slot, self.vertex = -1, "", -1
        self._changed()

    # -- controllers -----------------------------------------------------------
    def open_controllers(self):
        if not self.listen:
            return
        if self.reader:
            self.reader.close()
        self.reader = ControllerReader(int(self.winId()))
        self.detector.reset()
        if self.item and not self.device_id:
            self._find_saved_device()
        self._update()

    def _tick(self):
        now = time.monotonic()
        if self.waiting:
            self.board.blink = int(now * 3) % 2 == 0
            self.board.update()
        elif self.board.flash and now > self._flash_until:
            self.board.flash = ""
            self.board.update()
        if not self.reader:
            return
        states = self.reader.read()
        # Once the box is known, other controllers (a stick being bumped) are ignored.
        if self.device_id:
            states = {k: v for k, v in states.items() if k == self.device_id}
        elif not self.waiting:
            return
        if found := self.detector.feed(now, states):
            self.input_seen(*found)

    def input_seen(self, device_id: str, key: str):
        if self.waiting:
            if self._taken(key):
                self.flash(key)
                self._say(f"{key_label(key)} is already on the panel"
                          f"{f' as “{self.names[key]}”' if self.names.get(key) else ''}. "
                          f"Use a different one, press Skip, or Esc to stop.", "warn")
                return
            if not self.device_id:
                self.device_id = device_id
                name = self.reader.names.get(device_id, "") if self.reader else ""
                twins = sum(n == name for n in self.reader.names.values()) if self.reader else 1
                if not self.item:
                    self.auto.setChecked(twins == 1 and not re.match(r"(?i)generic|usb", name))
            self.assign(key)
        elif self.owner(key)[0] >= 0:
            self.choose(*self.owner(key))
            self.flash(key)
            self._say(f"You pressed {key_label(key)}"
                      f"{f' – “{self.names[key]}”' if self.names.get(key) else ''}.", "ok")
        else:
            self._say(f"{key_label(key)} is not on the panel yet: place a control, or select "
                      f"one and press it again.", "info")

    def flash(self, key: str):
        self.board.flash = key
        self._flash_until = time.monotonic() + 0.9
        self.board.update()

    def _forget_device(self):
        self.device_id = ""
        self.detector.reset()
        self._update()

    def _axes_changed(self, on: bool):
        self.detector.axes = on
        self.detector.reset()

    # -- drawing and wiring --------------------------------------------------
    def set_tool(self, tool: str):
        self.board.finish_draft()                # keep what was being drawn
        self.cancel()
        for choice in self.tool_group.buttons():
            choice.setChecked(choice.property("tool") == tool)
        self.board.set_tool(tool)
        if tool != SELECT:                       # the settings shown now belong to the tool
            self.selected, self.slot, self.vertex = -1, "", -1
        self._update()

    def _chosen_option(self, name: str, value):
        if value == CUSTOM:
            picked = QColorDialog.getColor(parent=self, title="Choose a colour")
            if not picked.isValid():
                self._show_options()
                return
            value = picked.name()
        self.set_option(name, value)

    def set_option(self, name: str, value):
        """A setting of the selected object, and of the next one drawn."""
        item = self.current()
        applies = bool(item) and name in self._options_for(item["type"])
        if name in ("colour", "fill"):
            self.colours[name, item["type"] if applies else self.board.tool] = value
        elif name == "horizontal":
            (self.turned.add if value else self.turned.discard)(
                item["type"] if applies else self.board.tool)
        else:
            kind = item["type"] if applies else self.board.tool
            self.defaults["path_corner" if name == "corner" and kind in panel.PATH_TYPES
                          else name] = value
        self.board.corner = self.defaults["corner"]
        if not applies:
            self._show_options()
            return
        self.cancel()
        if name == "horizontal":
            if panel.horizontal(item) != value:
                self._remember()
                before = {slot: panel.input_name(item, slot) for slot in item["inputs"]}
                panel.turn(item)
                for slot, key in item["inputs"].items():
                    # "Gear Up" becomes "Gear Left"; names typed by hand stay.
                    if before[slot] and self.names.get(key) == before[slot]:
                        self.names[key] = panel.input_name(item, slot)
        elif name in ("colour", "fill"):
            if item.get(name, "") != value:
                self._remember()
                panel.configure(item, **{name: value})
        elif item.get(name) != value:
            self._remember()
            item[name] = value
            if name == "positions":
                width, height = panel.standard_size("dial", value)
                item.update(w=round(width / panel.SIZE[0], 4), h=round(height / panel.SIZE[1], 4))
                for slot in [s for s in item["inputs"] if s not in panel.slots(item)]:
                    key = item["inputs"].pop(slot)       # inputs of positions that are gone
                    self.names.pop(key, None)
                    self.photo_points.pop(key, None)
                if self.slot not in panel.slots(item):
                    self.slot = next(iter(item["inputs"]), panel.slots(item)[0])
        self._changed()

    @staticmethod
    def _options_for(kind: str) -> tuple[str, ...]:
        own = {"square": ("corner", "fill"), "rect": ("corner", "fill"), "circle": ("fill",),
               "poly": ("corner", "fill"), "line": ("corner",),
               "dial": ("positions",), **{k: ("horizontal",) for k in panel.TURNABLE}}.get(kind, ())
        return (*own, "colour") if kind in panel.TYPES else own

    def rotate_selected(self):
        item = self.current()
        if item and item["type"] in panel.TURNABLE:
            self.set_option("horizontal", not panel.horizontal(item))
            self._show_options()

    def _show_options(self):
        """Offer the settings of the selected object, else of the tool in hand."""
        item = self.current()
        kind = item["type"] if item else self.board.tool
        wanted = self._options_for(kind)
        for name, (caption, widget) in self.settings.items():
            shown = name in wanted
            caption.setVisible(shown)
            widget.setVisible(shown)
            if not shown:
                continue
            if name in ("colour", "fill"):
                value = item.get(name, "") if item else self.colours.get((name, kind), "")
                if widget.findData(value) < 0:            # a colour of the player's own
                    widget.insertItem(widget.count() - 1, value, value)
                    widget.setItemData(widget.count() - 2, QColor(value), Qt.DecorationRole)
            elif name == "horizontal":
                value = panel.horizontal(item) if item else kind in self.turned
            elif item:
                value = item[name]
            else:
                value = self.defaults["path_corner" if name == "corner"
                                      and kind in panel.PATH_TYPES else name]
            widget.blockSignals(True)
            if isinstance(widget, QSpinBox):
                widget.setValue(value)
            else:
                widget.setCurrentIndex(widget.findData(value))
            widget.blockSignals(False)

    def _new_object(self, kind: str, x: float, y: float, w=None, h=None) -> dict:
        if kind in self.turned and w is None:
            width, height = panel.DEFAULT_SIZE[kind]
            w, h = height / panel.SIZE[0], width / panel.SIZE[1]
        return panel.make(kind, x, y, w, h, corner=self.defaults["corner"],
                          positions=self.defaults["positions"],
                          colour=self.colours.get(("colour", kind), ""),
                          fill=self.colours.get(("fill", kind), ""))

    def add_object(self, kind: str, x: float, y: float, w=None, h=None):
        self.cancel()
        self._remember()
        self.objects.append(self._new_object(kind, x, y, w, h))
        self.selected, self.slot = len(self.objects) - 1, ""
        self.dirty = True
        if kind in panel.CONTROL_TYPES:
            self.slot = panel.slots(self.current())[0]
            if self.ask.isChecked():
                self.wire_selected()
                return
        self._update()

    # -- free shapes and lines ---------------------------------------------------
    def add_shape(self, kind: str, points: list):
        self.cancel()
        self._remember()
        self.objects.append(panel.make_path(
            kind, points, corner=self.defaults["path_corner"],
            colour=self.colours.get(("colour", self.board.tool), ""),
            fill=self.colours.get(("fill", self.board.tool), "")))
        self.selected, self.slot, self.vertex = len(self.objects) - 1, "", -1
        self.board.setFocus()
        self._changed()
        self._say("Drag a point to reshape it, double-click a line to add one, or use Cut corner.",
                  "ok")

    def _drafting(self, count: int):
        if count:
            end = "click the first one to close it" if self.board.tool == "poly" else \
                "double-click or Enter ends the line"
            self._say(f"{count} point(s): {end}. Shift keeps it straight, Backspace takes one "
                      f"back, Esc stops.", "wait")
        else:
            self._update()

    def _path(self) -> dict | None:
        item = self.current()
        return item if item and item["type"] in panel.PATH_TYPES else None

    def choose_point(self, number: int):
        self.vertex = number
        self._update()

    def move_point(self, index: int, number: int, x: float, y: float):
        item = self.objects[index]
        item["points"][number] = [round(x, 4), round(y, 4)]
        panel.fit(item)
        self.dirty = True
        self._redraw()

    def insert_point(self, index: int, edge: int, x: float, y: float):
        self._remember()
        self.selected, self.vertex = index, panel.insert_point(self.objects[index], edge, (x, y))
        self._changed()

    def edit_points(self, index: int | None = None):
        if index is not None and not isinstance(index, bool):
            self.choose(index)
        item = self.current()
        if not item or item["type"] not in ("square", "rect", "circle"):
            return
        self._remember()
        panel.to_path(item)
        self.vertex = -1
        self._changed()
        self._say("Drag the points. Double-click a line to add one; Cut corner slants a corner.",
                  "ok")

    def add_point(self):
        item = self._path()
        if not item:
            return
        edge = max(0, min(self.vertex, panel.edges(item) - 1))
        a, b = item["points"][edge], item["points"][(edge + 1) % len(item["points"])]
        self.insert_point(self.selected, edge, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2)

    def cut_corner(self):
        item = self._path()
        if not item or self.vertex < 0:
            self._say("Click the corner point you want to cut off first.", "info")
            return
        self._remember()
        if panel.cut_corner(item, self.vertex):
            self.vertex = -1
            self._changed()
        else:
            self._say("The end of a line is not a corner.", "info")

    def remove_point(self):
        item = self._path()
        if not item or self.vertex < 0:
            self._say("Click the point you want to remove first.", "info")
            return
        self._remember()
        if panel.remove_point(item, self.vertex):
            self.vertex = -1
            self._changed()
        else:
            self._say("It needs these points; use Delete to remove the whole thing.", "info")

    def _delete_key(self):
        if self._path() and self.vertex >= 0:
            self.remove_point()
        else:
            self.delete_selected()

    def _grid_changed(self, on: bool):
        self.board.grid = on
        self.board.update()
        try:
            self.service.config.load()           # take over anything saved meanwhile
            self.service.config["box_grid"] = on
            self.service.config.save()
        except OSError:
            pass                                 # only the preference is lost

    # -- the box itself -------------------------------------------------------
    def _show_box_state(self, faces: bool):
        """Make the two checkboxes match the box, without acting on it."""
        same = len(set(self.box["depth"].values())) == 1
        for check, on in ((self.faces, faces), (self.lock, same),
                          *((c, s not in self.box["hidden"]) for s, c in self.side_checks.items())):
            check.blockSignals(True)
            check.setChecked(on)
            check.blockSignals(False)
        self.box_colour.set_value(self.box["colour"])

    def colour_box(self, value: str):
        if value == (self.box["colour"] or ""):
            return
        self.cancel()
        self._remember()
        self.box = {**self.box, "colour": value or None}
        self._changed()

    def show_side(self, side: str, on: bool):
        if on == (side not in self.box["hidden"]):
            return
        if not on and side in panel.sides(self.objects, self.box):
            self._show_box_state(self.faces.isChecked())
            self._say(f"There is something on the {side} side: move or delete it first.", "warn")
            return
        hidden = set(self.box["hidden"]) ^ {side}
        self.cancel()
        self.board.cancel_draft()
        self._remember()
        self.box = {**self.box, "hidden": [s for s in panel.SIDES if s in hidden]}
        self._changed()

    def set_box(self, new: dict):
        """Change the sizes of the box; what is on it moves along."""
        self.cancel()
        self.board.cancel_draft()
        self._remember()
        panel.refit(self.objects, self.box, new)
        self.box, self.vertex = new, -1
        self._show_box_state(True)
        self._changed()

    def edit_sizes(self):
        if self.photo:
            self._say("Sizes are for the drawn box; press 'Use drawn panel' first.", "info")
            return
        dialog = BoxSizeDialog(self, self.box, panel.sides(self.objects, self.box))
        if dialog.exec():
            self.set_box(dialog.box())

    def _note_origin(self):
        self.origin = copy.deepcopy((self.objects, self.box))

    def drag_depth(self, side: str, pixels: int):
        if not self.origin:
            return
        if self.snap.isChecked():
            pixels = round(pixels / GRID) * GRID
        objects, box = copy.deepcopy(self.origin)
        new = panel.set_depth(box, side, pixels, self.lock.isChecked())
        panel.refit(objects, box, new)           # from the start, so nothing drifts
        self.objects[:], self.box, self.side = objects, new, side
        self.dirty = True
        self._update()
        mm = new["mm"]
        self._say(f"{side.title()} side: {mm[side]:g} mm high"
                  f"{' (all sides)' if self.lock.isChecked() else ''}.", "ok")

    def _lock_changed(self, on: bool):
        depths = self.box["depth"]
        if on and len(set(depths.values())) > 1:
            self.set_box(panel.set_depth(self.box, self.side, depths[self.side], True))

    def _on_box(self, x: float, y: float) -> tuple[float, float]:
        """A position kept on the faces, whether they are shown or not."""
        x, y = panel.clamp(x, y, panel.sheet(panel.SIDES, self.box),
                           (self.box["width"], self.box["height"]))
        return round(x, 4), round(y, 4)

    def click_photo(self, x: float, y: float):
        """On a photo you point at a control instead of drawing it."""
        if self.waiting:                             # just move the waiting spot
            self.spot = self.board.pending = (x, y)
            self.board.update()
            return
        key = self.current_key()
        if key and key not in self.photo_points:     # place a wired input on this photo
            self._remember()
            self.photo_points[key] = [round(x, 4), round(y, 4)]
            self._changed()
            return
        self._remember()
        kind = self.board.tool if self.board.tool in panel.CONTROL_TYPES else "button"
        self.objects.append(self._new_object(kind, x, y))
        self.selected, self.spot = len(self.objects) - 1, (x, y)
        self.dirty = True
        self.wire_selected()

    def choose(self, index: int, slot: str = ""):
        self.cancel()
        self.vertex = -1
        if 0 <= index < len(self.objects):
            item = self.objects[index]
            self.selected = index
            self.slot = slot or next(iter(item["inputs"]), next(iter(panel.slots(item)), ""))
        else:
            self.selected, self.slot = -1, ""
        self.spot = None
        self._update()
        if self.photo and self.current_key() and self.current_key() not in self.photo_points:
            self._say("This input has no spot on the photo yet: click where it is.", "info")

    def _order(self, index: int, wired_only: bool = False) -> list[tuple[int, str]]:
        """The inputs of one control in the order to ask for them."""
        item = self.objects[index]
        slots = [s for s in panel.slots(item) if not wired_only or s in item["inputs"]]
        if item["type"] == "dial" and slots[:1] == ["p1"]:
            slots = slots[1:] + slots[:1]   # it rests on 1 at the start, so ask for that last
        return [(index, slot) for slot in slots]

    def wire_selected(self):
        item = self.current()
        if not item or item["type"] not in panel.CONTROL_TYPES:
            self._say("Select a control first.", "info")
            return
        self.cancel(keep=True)
        self.queue, self.done = self._order(self.selected), set()
        self._next()

    def press_again(self):
        if not self.current() or not self.slot:
            self._say("Select a control first.", "info")
            return
        self.cancel(keep=True)
        self.queue, self.done = [(self.selected, self.slot)], set()
        self._next()

    def remap_all(self):
        """Ask for every input again, e.g. for a box somebody else drew."""
        self.cancel()
        controls = [i for i, o in enumerate(self.objects) if o["type"] in panel.CONTROL_TYPES]
        if not controls:
            self._say("There are no controls on the panel yet.", "info")
            return
        # A box that came with wiring is asked for what is wired; an empty one for everything.
        wired = any(self.objects[i]["inputs"] for i in controls)
        self.queue = [pair for i in controls for pair in self._order(i, wired_only=wired)]
        self.done = set()
        self._forget_device()                    # the first press tells which box is yours
        self._next()

    def _taken(self, key: str) -> bool:
        """Is this input in use in a way the selected input may not take it over?

        An input that already has something may swap with another one, unless that one was
        pressed in this same round.
        """
        owner, here = self.owner(key), (self.selected, self.slot)
        if owner[0] < 0 or owner == here:
            return False
        return owner in self.done or not self.current_key()

    def skip(self):
        if self.waiting:
            self._next()

    def _next(self):
        """Ask for the next input in the queue, or finish."""
        if not self.queue:
            self._finish()
            return
        self.selected, self.slot = self.queue.pop(0)
        item = self.current()
        self.waiting = True
        if self.photo:
            self.board.pending = self.spot or self.photo_points.get(
                item["inputs"].get(self.slot), (item["x"], item["y"]))
        else:                                   # show where this input will sit
            self.board.pending = panel.slot_point(
                {**item, "inputs": dict.fromkeys(panel.slots(item))}, self.slot)
        self.detector.reset()
        if self.reader:                      # note what is already held, right now
            states = self.reader.read()
            if self.device_id:
                states = {k: v for k, v in states.items() if k == self.device_id}
            self.detector.feed(time.monotonic(), states)
        self._update()
        verb = ASK[self.slot]
        if panel.sideways(self.current()):
            verb = {"up": "flip it LEFT", "down": "flip it RIGHT"}.get(self.slot, verb)
        if item["type"] in ("knob", "pot") and self.slot == "press":
            verb = "push the knob in"
        elif item["type"] == "slider":
            verb = "move the slider"
        elif self.slot == "p2" and (self.selected, "p1") in self.queue:
            verb = "start with the dial on position 1, then turn it to position 2"
        more = f"  {len(self.queue)} more after this." if self.queue else ""
        who = "" if self.device_id else " (this also tells which device your box is)"
        kind = panel.TYPE_NAMES[item["type"]]
        name = f"{item['text']} ({kind})" if item["text"] else kind
        self._say(f"{name}: {verb}{who} …   Skip if it sends nothing, Esc stops.{more}", "wait")

    def _finish(self):
        item = self.current()
        self.waiting, self.board.pending, self.spot = False, None, None
        wired = item["inputs"] if item else {}
        if self.slot not in wired:
            self.slot = next(iter(wired), self.slot)
        self._update()
        if wired:
            self.label.setFocus()
            self.label.selectAll()
            got = ", ".join(key_label(k) for k in wired.values())
            self._say(f"Got it: {got}. Type a label if you like, then place the next control.", "ok")
        else:
            self._say("Not wired yet. Select it and use Press all when you like.", "info")

    def cancel(self, keep: bool = False):
        if not getattr(self, "waiting", False):
            return
        self.waiting, self.queue, self.board.pending = False, [], None
        if keep:
            return
        item = self.current()
        if self.photo and self.spot and item and not item["inputs"]:
            self.objects.pop(self.selected)          # nothing to show for it on the photo
            self.selected, self.slot = -1, ""
        self.spot = None
        self._update()

    def _escape(self):
        if self.board.draft:
            self.board.cancel_draft()
            self._update()
        elif self.vertex >= 0:
            self.choose_point(-1)
        elif self.waiting:
            self.cancel()
        elif self.selected >= 0:
            self.choose(-1)
        else:
            self.set_tool(SELECT)

    def assign(self, key: str):
        """Give the selected input this button or axis."""
        item = self.current()
        if not item or item["type"] not in panel.CONTROL_TYPES or not self.slot:
            self._say("Select a control first.", "info")
            return
        if self._taken(key):
            self._say(f"{key_label(key)} is already used by another control.", "warn")
            return
        analog = key in AXIS_KEYS
        if analog and item["type"] == "knob" and item["inputs"]:
            self._say(f"{key_label(key)} is an axis, and an encoder sends buttons. Use a potmeter "
                      f"for it.", "warn")
            return
        self._remember()
        # What it sends tells what it is, as long as nothing is wired to it yet.
        if not item["inputs"] and analog and item["type"] in ("button", "knob"):
            self.queue = [q for q in self.queue if q[0] != self.selected or q[1] == "press"]
            self._become(item, "pot")
            self.slot = "axis"
        elif not item["inputs"] and not analog and item["type"] == "pot" and self.slot == "axis":
            if self.waiting:
                others = [q for q in self.queue if q[0] != self.selected]
                self.queue = [(self.selected, "right"), (self.selected, "press"), *others]
            self._become(item, "knob")
            self.slot = "left"
        old, other = item["inputs"].get(self.slot), self.owner(key)
        swapped = other[0] >= 0 and other != (self.selected, self.slot)
        if swapped:                              # names and photo spots stay with their control
            self.objects[other[0]]["inputs"][other[1]] = old
            for table in (self.names, self.photo_points):
                mine, theirs = table.pop(old, None), table.pop(key, None)
                if mine is not None:
                    table[key] = mine
                if theirs is not None:
                    table[old] = theirs
        elif old and old != key:
            for table in (self.names, self.photo_points):
                if old in table:
                    table[key] = table.pop(old)
        item["inputs"][self.slot] = key
        self.done.add((self.selected, self.slot))
        if not self.names.get(key) and panel.input_name(item, self.slot):
            self.names[key] = panel.input_name(item, self.slot)
        if self.photo and self.spot and key not in self.photo_points:
            dx, dy = panel.offset(item, self.slot)
            self.photo_points[key] = [round(min(1.0, max(0.0, self.spot[0] + dx)), 4),
                                      round(min(1.0, max(0.0, self.spot[1] + dy)), 4)]
        self.detector.reset()
        self.dirty = True
        if self.waiting:
            self._next()
        else:
            self._update()
            self._say(f"Got it: {key_label(key)}.", "ok")
        self.flash(key)

    @staticmethod
    def _become(item: dict, kind: str):
        width, height = panel.DEFAULT_SIZE[kind]
        item.update(type=kind, w=round(width / panel.SIZE[0], 4),
                    h=round(height / panel.SIZE[1], 4))

    def change_type(self, kind: str):
        item = self.current()
        if not item or kind == item["type"]:
            return
        self.cancel()
        self._remember()
        wired = list(item["inputs"].values())
        if kind in panel.PATH_TYPES:
            if item["type"] not in panel.PATH_TYPES:
                panel.to_path(item)
            item["type"], self.vertex = kind, -1
            panel.configure(item)
            self._changed()
            return
        item["type"] = kind
        panel.configure(item, self.defaults["corner"], self.defaults["positions"])
        if kind in panel.CONTROL_TYPES:
            width, height = panel.standard_size(kind, item.get("positions", 0))
            item.update(w=round(width / panel.SIZE[0], 4), h=round(height / panel.SIZE[1], 4))
        slots = list(panel.slots(item))
        item["inputs"] = dict(zip(slots, wired))
        for key in wired[len(slots):]:                   # no room left for these
            self.names.pop(key, None)
            self.photo_points.pop(key, None)
        self.slot = next(iter(item["inputs"]), next(iter(slots), ""))
        self._changed()

    def set_geometry(self, index: int, x: float, y: float, w: float, h: float):
        item = self.objects[index]
        values = [*self._on_box(x, y), panel.span(w, 0), panel.span(h, 1)]
        if item["type"] in panel.PATH_TYPES:
            panel.reshape(item, *values, area=panel.sheet(panel.SIDES, self.box))
        else:
            item.update(zip("xywh", values))
        self.dirty = True
        self._redraw()

    def nudge(self, dx: int, dy: int):
        item = self.current()
        if item:
            self._remember()
            step = GRID if self.snap.isChecked() else 2
            if self._path() and self.vertex >= 0:
                x, y = item["points"][self.vertex]
                self.move_point(self.selected, self.vertex,
                                *self._on_box(x + dx * step / panel.SIZE[0],
                                              y + dy * step / panel.SIZE[1]))
                return
            self.set_geometry(self.selected, item["x"] + dx * step / panel.SIZE[0],
                              item["y"] + dy * step / panel.SIZE[1], item["w"], item["h"])

    def _move_spot(self, key: str, x: float, y: float):
        self.photo_points[key] = [round(x, 4), round(y, 4)]
        self.dirty = True
        self._redraw()

    def _relabel(self, text: str):
        item = self.current()
        if not item:
            return
        if self.typing is not item:
            self._remember()
            self.typing = item
        before = {slot: panel.input_name(item, slot) for slot in item["inputs"]}
        item["text"] = text.strip()
        for slot, key in item["inputs"].items():
            # Names that came from the label follow it; names typed by hand stay.
            if self.names.get(key, "") in ("", before[slot]):
                self.names[key] = panel.input_name(item, slot)
        self.dirty = True
        self._fill_table()
        self._redraw()

    def _rename(self, cell: QTableWidgetItem):
        if cell.column() != 3:
            return
        index, slot = self.table.item(cell.row(), 0).data(Qt.UserRole)
        key = self.objects[index]["inputs"].get(slot)
        if key and cell.text().strip() != self.names.get(key, ""):
            self._remember()
            self.names[key] = cell.text().strip()
            self.dirty = True
            self._redraw()

    def clear_input(self):
        self.cancel()
        item = self.current()
        if not item or not self.current_key():
            return
        self._remember()
        key = item["inputs"].pop(self.slot)
        self.names.pop(key, None)
        self.photo_points.pop(key, None)
        self._changed()

    def duplicate_selected(self):
        self.cancel()
        item = self.current()
        if not item:
            return
        self._remember()
        twin = copy.deepcopy(item)
        twin["inputs"] = {}
        shift = item["w"] + 2 * GRID / panel.SIZE[0]
        right = item["x"] + shift
        edge = (self.box["width"] + self.box["depth"]["right"]) / panel.SIZE[0]
        across = round(right if right < edge else item["x"] - shift, 4)
        if twin["type"] in panel.PATH_TYPES:
            panel.reshape(twin, across, twin["y"], twin["w"], twin["h"],
                          panel.sheet(panel.SIDES, self.box))
        else:
            twin["x"] = across
        self.objects.append(twin)
        self.selected, self.vertex = len(self.objects) - 1, -1
        self.slot = next(iter(panel.slots(twin)), "")
        self._changed()

    def delete_selected(self):
        self.cancel()
        item = self.current()
        if not item:
            return
        self._remember()
        for key in item["inputs"].values():
            self.names.pop(key, None)
            self.photo_points.pop(key, None)
        self.objects.pop(self.selected)
        self.selected, self.slot, self.vertex = -1, "", -1
        self._changed()

    def _choose_photo(self):
        pattern = " ".join(f"*{e}" for e in ALLOWED_UPLOADS)
        name, _ = QFileDialog.getOpenFileName(self, "Photo of your button box", "",
                                              f"Images ({pattern})")
        if name:
            self.set_photo(Path(name))

    def set_photo(self, path: Path):
        try:
            if path.suffix.lower() not in ALLOWED_UPLOADS:
                raise ValueError("supported formats are PNG, JPG, JPEG and WEBP")
            decode_image(path.read_bytes())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, TOOL_NAME, f"{path.name}: {exc}")
            return
        self.cancel()
        self.photo, self.photo_points, self.selected, self.slot = path, {}, -1, ""
        self.history = []
        self._changed()
        if self.keys():
            self._say("Photo added. Select each input in the list and click it on the photo.",
                      "info")

    def _clear_photo(self):
        self.cancel()
        self.photo, self.photo_points = None, {}
        self.history = []
        self._changed()

    # -- display ---------------------------------------------------------------
    def _changed(self):
        self.dirty = True
        self._update()

    def _say(self, text: str, kind: str = "info"):
        theme = self.service.config["theme"]
        border = {"wait": colour(theme, "warn"), "warn": colour(theme, "bad"),
                  "ok": colour(theme, "accent")}.get(kind, colour(theme, "border"))
        self.banner.setStyleSheet(
            f"border: 2px solid {border}; border-radius: 8px; padding: 8px; font-size: 13pt;")
        self.banner.setText(text)

    def _fill_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        counts: dict[str, int] = {}
        for index, item in enumerate(self.objects):
            kind = item["type"]
            if kind not in panel.CONTROL_TYPES:
                continue
            counts[kind] = counts.get(kind, 0) + 1
            title = item["text"] or f"{panel.TYPE_NAMES[kind]} {counts[kind]}"
            if panel.face(item, self.box):
                title += f" ({panel.face(item, self.box)})"
            for slot in panel.slots(item):
                key = item["inputs"].get(slot, "")
                row = self.table.rowCount()
                self.table.insertRow(row)
                missing = "  (not on photo)" if self.photo and key and \
                    key not in self.photo_points else ""
                texts = (title, panel.slot_name(item, slot),
                         (key_label(key) if key else "—") + missing, self.names.get(key, ""))
                for column, text in enumerate(texts):
                    cell = QTableWidgetItem(text)
                    if column != 3 or not key:
                        cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                    self.table.setItem(row, column, cell)
                self.table.item(row, 0).setData(Qt.UserRole, (index, slot))
                if (index, slot) == (self.selected, self.slot):
                    self.table.selectRow(row)
                    self.table.scrollToItem(self.table.item(row, 0))
        self.table.blockSignals(False)

    def _redraw(self):
        if self.photo:
            self.board.background = QPixmap(str(self.photo))
            self.board.sheet, self.board.front = (0, 0, *panel.SIZE), panel.SIZE
            self.board.depths = {}
        else:
            shown = set(panel.SIDES) if self.faces.isChecked() \
                else panel.sides(self.objects, self.box)
            image, _ = schematics.custom_panel(panel.spots(self.objects), self.names,
                                               drawing=self.objects or [], sides=shown,
                                               box=self.box)
            self.board.background = pixmap(image)
            self.board.sheet = panel.sheet(shown, self.box)
            self.board.front = (self.box["width"], self.box["height"])
            self.board.depths = {s: self.box["depth"][s] for s in panel.SIDES
                                 if s in shown and s not in self.box["hidden"]}
        self.board.drawing_enabled = self.photo is None
        self.board.objects = self.objects
        self.board.points = dict(self.points())
        self.board.selected = self.selected
        self.board.vertex = self.vertex
        self.board.current = self.current_key()
        self.board.update()

    def _update(self):
        if not hasattr(self, "board"):
            return
        self._fill_table()
        self._redraw()
        self._show_options()
        item = self.current()
        control = bool(item) and item["type"] in panel.CONTROL_TYPES
        self.kind.clear()
        if item:
            if control:
                kinds = panel.CONTROL_TYPES
            elif item["type"] == "line":
                kinds = ("line", "poly") if len(item["points"]) >= 3 else ("line",)
            elif item["type"] == "poly":
                kinds = ("poly", "line")
            else:
                kinds = ("square", "rect", "circle", "poly")
            for value in kinds:
                self.kind.addItem(panel.TYPE_NAMES[value], value)
            self.kind.setCurrentIndex(self.kind.findData(item["type"]))
        self.kind.setEnabled(bool(item))
        kind = item["type"] if item else ""
        self.points_buttons["edit"].setVisible(kind in ("square", "rect", "circle"))
        for name in ("add", "cut", "remove"):
            self.points_buttons[name].setVisible(kind in panel.PATH_TYPES)
            self.points_buttons[name].setEnabled(name == "add" or self.vertex >= 0)
        self.label.setEnabled(bool(item))
        text = item["text"] if item else ""
        if self.label.text().strip() != text:
            self.label.setText(text)
        for widget, enabled in ((self.press_button, control), (self.all_button, control),
                                (self.skip_button, self.waiting), (self.manual, control),
                                (self.clear_button, bool(self.current_key())),
                                (self.copy_button, bool(item)), (self.delete_button, bool(item))):
            widget.setEnabled(enabled)
        if self.current_key():
            self.manual.setCurrentIndex(max(0, self.manual.findData(self.current_key())))
        self.drawn_button.setEnabled(self.photo is not None)
        self.faces.setEnabled(self.photo is None)
        self.lock.setEnabled(self.photo is None)
        self.box_colour.setEnabled(self.photo is None)
        for check in self.side_checks.values():
            check.setEnabled(self.photo is None and self.faces.isChecked())
        for choice in self.tool_group.buttons():        # no drawing on top of a photo
            choice.setEnabled(not self.photo or choice.property("tool") not in panel.SHAPE_TYPES)
        names = self.reader.names if self.reader else {}
        if self.reader and self.reader.error:
            text = self.reader.error
        elif self.device_id:
            found = names.get(self.device_id)
            text = f"Box device: {' '.join(found.split())} [{self.device_id[:8]}]" if found else \
                f"Box device [{self.device_id[:8]}] is not plugged in."
        else:
            text = f"{len(names)} controller(s) listening. The first press picks your box."
        self.device_label.setText(text)
        if not self.waiting and not item:
            self._say("Click a control's place on your photo, then press it." if self.photo else
                      "Pick a control, click where it sits, then press it on your box. "
                      "Drag to draw squares, rectangles and circles; click point by point for "
                      "free shapes and lines.", "info")

    # -- save and share ----------------------------------------------------------
    def _device(self) -> Device | None:
        if not self.device_id:
            return None
        name = self.reader.names.get(self.device_id) if self.reader else None
        if name is None:
            return None
        key = self.service.device_key(name, self.device_id)
        return Device(key, name.strip(), self.device_id, connected=True)

    def _main_app_open(self) -> bool:
        if self.from_app or sys.platform != "win32":
            return False
        try:
            listing = subprocess.run(["tasklist", "/NH", "/FO", "CSV"], capture_output=True,
                                     text=True, errors="replace", timeout=20,
                                     creationflags=subprocess.CREATE_NO_WINDOW).stdout.lower()
        except (OSError, subprocess.SubprocessError):
            return False
        return '"dcs-bindings.exe"' in listing

    def save(self) -> bool:
        self.cancel()
        if not self.name.text().strip():
            self._say("Give the box a name first (top of the window).", "warn")
            self.name.setFocus()
            return False
        if not self.objects:
            self._say("The panel is empty: place a button, knob or switch first.", "warn")
            return False
        if self._main_app_open():
            QMessageBox.warning(self, TOOL_NAME, "Close DCS-Bindings first, or open this tool "
                                "from its Hardware Detection page; otherwise it would undo the save.")
            return False
        item = Item(self.item_id, self.name.text().strip(),
                    match=list(self.item.match) if self.item else [],
                    controls={k: v for k, v in self.names.items() if v},
                    panel=panel.spots(self.objects),
                    drawing=panel.with_box(self.box, copy.deepcopy(self.objects)))
        try:
            self.service.config.load()           # take over anything saved meanwhile
            self.service.save_box(item, self._device(), self.auto.isChecked(), self.photo,
                                  dict(self.photo_points))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, TOOL_NAME, f"Could not save: {exc}")
            return False
        keep_device, history = self.device_id, self.history
        self.load_box(item.id)
        self.device_id, self.history = keep_device, history
        self._update()
        self._say(f"Saved “{item.name}”. DCS-Bindings now knows this box.", "ok")
        return True

    def _import(self):
        if not self._discard_ok():
            return
        name, _ = QFileDialog.getOpenFileName(self, "Import button box", "",
                                              f"DCS button box (*{EXTENSION})")
        if not name:
            return
        try:
            self.service.config.load()
            item, note = self.service.import_box(Path(name))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, TOOL_NAME, f"Import failed: {exc}")
            return
        self.load_box(item.id)
        self._say(f"Imported “{item.name}”. Edit whatever you like, or press 'Remap all controls' "
                  f"to wire it to your own box. Save when done.", "ok")
        if note:
            QMessageBox.information(self, TOOL_NAME, note)

    def _export(self):
        if (self.dirty or not self.item) and not self.save():
            return
        safe = re.sub(r"[^\w -]", "_", self.item.name).strip() or "box"
        name, _ = QFileDialog.getSaveFileName(
            self, "Export button box", str(Path.home() / "Documents" / (safe + EXTENSION)),
            f"DCS button box (*{EXTENSION})")
        if not name:
            return
        if not name.lower().endswith(EXTENSION):
            name += EXTENSION
        try:
            self.service.export_box(self.item.id, Path(name))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, TOOL_NAME, f"Export failed: {exc}")
            return
        self._say(f"Exported to {name}", "ok")

    def closeEvent(self, event):
        if not self._discard_ok():
            event.ignore()
            return
        self.timer.stop()
        if self.reader:
            self.reader.close()
            self.reader = None
        event.accept()


def _option(arguments: list[str], name: str) -> str:
    return arguments[arguments.index(name) + 1] \
        if name in arguments and arguments.index(name) + 1 < len(arguments) else ""


def run(arguments: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if arguments is None else arguments
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(str(DATA / "app.ico")))
    window = ButtonBoxTool(box_id=_option(arguments, "--box"),
                           device_guid=_option(arguments, "--device"),
                           from_app="--from-app" in arguments)
    window.show()
    if report := _option(arguments, "--selftest"):
        # Packaging check: open the window, read the controllers once, write what was seen.
        def check():
            states = window.reader.read() if window.reader else {}
            Path(report).write_text(
                f"controllers: {len(window.reader.names)}; readable: {len(states)}; "
                f"error: {window.reader.error or 'none'}\n"
                f"RESULT: {'OK' if not window.reader.error else 'FAILED'}", encoding="utf-8")
            app.quit()
        QTimer.singleShot(800, check)
    return app.exec()
