"""DCS-ButtonBox: build a button box by clicking where a control is and then pressing it."""
from __future__ import annotations

import math
import re
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QRadioButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from .. import __version__
from ..core import schematics
from ..core.boxshare import EXTENSION, device_name_from_match
from ..core.hardware import SHAPES, Item
from ..core.images import ALLOWED_UPLOADS, decode_image
from ..core.livepad import AXIS_KEYS, ControllerReader, PressDetector
from ..core.models import Device
from ..core.naming import key_label, key_sort
from ..core.render import badge_text
from ..core.service import KneeboardService
from .common import button, hint, pixmap
from .theme import colour, stylesheet

TOOL_NAME = "DCS-ButtonBox"
DATA = Path(__file__).resolve().parent.parent / "data"
SHAPE_NAMES = {"button": "Button", "toggle": "Toggle switch", "rotary": "Knob / rotary"}
MANUAL_KEYS = [f"JOY_BTN{n}" for n in range(1, 129)] + \
    [f"JOY_BTN_POV{h}_{w}" for h in (1, 2, 3, 4) for w in "URDL"] + list(AXIS_KEYS)
RADIUS = 15


class Board(QWidget):
    """The panel (or photo) with a marker per control."""
    clicked_empty = Signal(float, float)
    selected = Signal(str)
    moved = Signal(str, float, float)

    def __init__(self):
        super().__init__()
        self.background = QPixmap()
        self.points: dict[str, list] = {}
        self.current = ""
        self.flash = ""
        self.pending: tuple | None = None
        self.blink = False
        self._dragging = ""
        self.setMinimumSize(520, 560)
        self.setCursor(Qt.PointingHandCursor)

    def area(self) -> QRectF:
        if self.background.isNull():
            return QRectF()
        size = self.background.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def centre(self, point) -> QPointF:
        area = self.area()
        return QPointF(area.x() + point[0] * area.width(), area.y() + point[1] * area.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.background.isNull():
            return
        painter.drawPixmap(self.area().toRect(), self.background)
        painter.setFont(QFont("Segoe UI", 9, QFont.Bold))
        for key, point in self.points.items():
            fill = "#1d8a4c" if key == self.flash else \
                "#1668a8" if key == self.current else "#c8461e"
            radius = RADIUS + 7 if key == self.flash else RADIUS
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(QColor("white"), 2))
            centre = self.centre(point)
            painter.drawEllipse(centre, radius, radius)
            painter.drawText(QRectF(centre.x() - 20, centre.y() - 10, 40, 20),
                             Qt.AlignCenter, badge_text(key))
        if self.pending:
            centre = self.centre(self.pending)
            painter.setBrush(QColor("#e6a23c" if self.blink else "#fff2d6"))
            painter.setPen(QPen(QColor("#a4650a"), 3))
            painter.drawEllipse(centre, RADIUS + 6, RADIUS + 6)
            painter.setPen(QColor("#222222"))
            painter.drawText(QRectF(centre.x() - 20, centre.y() - 10, 40, 20), Qt.AlignCenter, "?")

    def _spot(self, position):
        area = self.area()
        if area.isEmpty():
            return None
        return (min(1.0, max(0.0, (position.x() - area.x()) / area.width())),
                min(1.0, max(0.0, (position.y() - area.y()) / area.height())))

    def mousePressEvent(self, event):
        self.setFocus()
        if event.button() != Qt.LeftButton or not self.area().contains(event.position()):
            return
        for key, point in reversed(list(self.points.items())):
            delta = self.centre(point) - event.position()
            if math.hypot(delta.x(), delta.y()) <= RADIUS:
                self._dragging = key
                self._pressed_at = event.position()
                self.selected.emit(key)
                return
        if spot := self._spot(event.position()):
            self.clicked_empty.emit(*spot)

    def mouseMoveEvent(self, event):
        if not self._dragging or (event.position() - self._pressed_at).manhattanLength() < 5:
            return
        if spot := self._spot(event.position()):
            self.moved.emit(self._dragging, *spot)

    def mouseReleaseEvent(self, event):
        self._dragging = ""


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
        self.retarget = ""                       # existing control that is being re-pressed
        self._flash_until = 0.0
        self.setWindowTitle(f"{TOOL_NAME} {__version__}")
        self.setWindowIcon(QIcon(str(DATA / "app.ico")))
        self.resize(1200, 780)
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
        top.addWidget(button("Import…", self._import))
        top.addWidget(button("Export…", self._export))

        tools = QHBoxLayout()
        layout.addLayout(tools)
        tools.addWidget(QLabel("What you add next:"))
        self.shape_group = QButtonGroup(self)
        for value in SHAPES:
            radio = QRadioButton(SHAPE_NAMES[value])
            radio.setProperty("shape", value)
            self.shape_group.addButton(radio)
            tools.addWidget(radio)
        self.shape_group.buttons()[0].setChecked(True)
        tools.addSpacing(18)
        self.axes = QCheckBox("Detect knobs and sliders that move an axis")
        self.axes.setChecked(True)
        self.axes.toggled.connect(self._axes_changed)
        tools.addWidget(self.axes)
        tools.addStretch()
        tools.addWidget(button("Use a photo…", self._choose_photo))
        self.drawn_button = button("Use drawn panel", self._clear_photo)
        tools.addWidget(self.drawn_button)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.banner.setAlignment(Qt.AlignCenter)
        self.banner.setMinimumHeight(52)
        layout.addWidget(self.banner)

        middle = QHBoxLayout()
        layout.addLayout(middle, 1)
        self.board = Board()
        self.board.clicked_empty.connect(self.click_panel)
        self.board.selected.connect(self.select)
        self.board.moved.connect(self._move)
        middle.addWidget(self.board, 3)

        side = QVBoxLayout()
        middle.addLayout(side, 2)
        device_row = QHBoxLayout()
        self.device_label = hint("")
        device_row.addWidget(self.device_label, 1)
        device_row.addWidget(button("Change device", self._forget_device))
        device_row.addWidget(button("Rescan", self.open_controllers))
        side.addLayout(device_row)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Input", "Name", "Type"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 100)
        self.table.setColumnWidth(2, 120)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.cellClicked.connect(
            lambda row, _: self.select(self.table.item(row, 0).data(Qt.UserRole)))
        side.addWidget(self.table, 1)

        edit = QHBoxLayout()
        edit.addWidget(QLabel("Label"))
        self.label = QLineEdit()
        self.label.setPlaceholderText("what is printed on the box")
        self.label.textEdited.connect(self._relabel)
        self.label.returnPressed.connect(self.board.setFocus)
        edit.addWidget(self.label, 1)
        side.addLayout(edit)
        edit = QHBoxLayout()
        edit.addWidget(button("Press again", self.press_again))
        edit.addWidget(button("Delete", self.delete_selected))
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

        QShortcut(QKeySequence(Qt.Key_Escape), self, self.cancel)
        QShortcut(QKeySequence(Qt.Key_Delete), self.board, self.delete_selected,
                  context=Qt.WidgetShortcut)

    # -- model ---------------------------------------------------------------
    def _reset_model(self):
        self.item: Item | None = None
        self.item_id = ""
        self.names: dict[str, str] = {}
        self.shapes: dict[str, str] = {}
        self.panel_points: dict[str, list] = {}
        self.photo_points: dict[str, list] = {}
        self.photo: Path | None = None
        self.device_id = ""
        self.current = ""
        self.dirty = False

    def keys(self) -> list[str]:
        return sorted(set(self.shapes) | set(self.names), key=key_sort)

    def points(self) -> dict:
        return self.photo_points if self.photo else self.panel_points

    def load_box(self, box_id: str):
        self.cancel()
        self._reset_model()
        box = self.service.hardware.components.get(box_id)
        if box and box.custom:
            self.item, self.item_id = box, box.id
            image_id = f"hw:{box.id}"
            self.names = {**box.controls, **self.service.config["control_names"].get(image_id, {})}
            for key, (x, y, shape) in box.panel.items():
                self.panel_points[key], self.shapes[key] = [x, y], shape
            self.photo = self.service.images.selected(image_id)
            saved = self.service.hotspot_views(image_id)
            if self.photo:
                self.photo_points = {k: list(v) for k, v in saved.get(str(self.photo), {}).items()}
            for key in [*self.names, *self.photo_points]:
                self.shapes.setdefault(key, "button")
        else:
            self.item_id = self.service.hardware.new_custom_id()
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
            owner = key if key in self.shapes and key != self.retarget else ""
            if owner:
                self.flash(key)
                self._say(f"{key_label(key)} is already on the panel"
                          f"{f' as “{self.names[key]}”' if self.names.get(key) else ''}. "
                          f"Press a different one, or Esc to cancel.", "warn")
                return
            if not self.device_id:
                self.device_id = device_id
                name = self.reader.names.get(device_id, "") if self.reader else ""
                twins = sum(n == name for n in self.reader.names.values()) if self.reader else 1
                if not self.item:
                    self.auto.setChecked(twins == 1 and not re.match(r"(?i)generic|usb", name))
            self.assign(key)
        elif key in self.shapes:
            self.select(key)
            self.flash(key)
            self._say(f"You pressed {key_label(key)}"
                      f"{f' – “{self.names[key]}”' if self.names.get(key) else ''}.", "ok")
        else:
            self._say(f"{key_label(key)} is not on the panel yet: click where it is, then press "
                      f"it again.", "info")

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

    # -- editing -------------------------------------------------------------
    def click_panel(self, x: float, y: float):
        if self.waiting:                             # just move the waiting spot
            self.board.pending = (x, y)
            self.board.update()
            return
        if self.current and self.current not in self.points():
            self.points()[self.current] = [round(x, 4), round(y, 4)]    # place on this view
            self._changed()
            return
        self.retarget = ""
        self._wait((x, y))

    def press_again(self):
        if not self.current:
            self._say("Select a control first.", "info")
            return
        self.retarget = self.current
        self._wait(tuple(self.points().get(self.current, (0.5, 0.5))))

    def _wait(self, spot):
        self.waiting = True
        self.board.pending = spot
        self.detector.reset()
        if self.reader:                      # note what is already held, right now
            states = self.reader.read()
            if self.device_id:
                states = {k: v for k, v in states.items() if k == self.device_id}
            self.detector.feed(time.monotonic(), states)
        self._update()
        shape = self.shape_group.checkedButton().property("shape")
        verb = {"button": "press the button", "toggle": "flip the switch",
                "rotary": "turn the knob"}[shape]
        who = "on your box" if self.device_id else "on your box (this also tells which device it is)"
        self._say(f"Now {verb} {who} …   (Esc cancels)", "wait")

    def cancel(self):
        if getattr(self, "waiting", False):
            self.waiting, self.retarget = False, ""
            self.board.pending = None
            self._update()

    def assign(self, key: str):
        """Give the waiting spot, or the selected control, this input."""
        old = self.retarget if self.waiting else self.current
        if self.waiting and not old:                 # a new control
            spot = self.board.pending
            if key not in self.shapes:
                self.shapes[key] = self.shape_group.checkedButton().property("shape")
                if key in AXIS_KEYS and self.shapes[key] == "button":
                    self.shapes[key] = "rotary"
            self.points()[key] = [round(spot[0], 4), round(spot[1], 4)]
        elif old and old != key:                     # renumber an existing control
            if key in self.shapes:
                self._say(f"{key_label(key)} is already used by another control.", "warn")
                return
            for table in (self.shapes, self.names, self.panel_points, self.photo_points):
                if old in table:
                    table[key] = table.pop(old)
        elif not old:
            return
        self.waiting, self.retarget, self.board.pending = False, "", None
        self.current = key
        self.detector.reset()
        self._changed()
        self.flash(key)
        self.label.setFocus()
        self.label.selectAll()
        self._say(f"Got it: {key_label(key)}. Type its label if you like, then click the next "
                  f"control.", "ok")

    def select(self, key: str):
        self.cancel()
        self.current = key
        self._update()
        if key not in self.points():
            self._say("This control has no spot on this view: click where it is.", "info")

    def _move(self, key: str, x: float, y: float):
        self.points()[key] = [round(x, 4), round(y, 4)]
        self.dirty = True
        self._redraw()

    def _relabel(self, text: str):
        if self.current:
            self.names[self.current] = text.strip()
            self.dirty = True
            self._fill_table()
            self._redraw()

    def delete_selected(self):
        self.cancel()
        if not self.current:
            return
        for table in (self.shapes, self.names, self.panel_points, self.photo_points):
            table.pop(self.current, None)
        self.current = ""
        self._changed()

    def _set_shape(self, key: str, shape: str):
        self.shapes[key] = shape
        self.dirty = True
        self._redraw()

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
        self.photo, self.photo_points, self.current = path, {}, ""
        self._changed()
        if self.shapes:
            self._say("Photo added. Select each control in the list and click it on the photo.",
                      "info")

    def _clear_photo(self):
        self.cancel()
        self.photo, self.photo_points = None, {}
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
        self.table.setRowCount(0)
        for row, key in enumerate(self.keys()):
            self.table.insertRow(row)
            first = QTableWidgetItem(key_label(key))
            first.setData(Qt.UserRole, key)
            self.table.setItem(row, 0, first)
            missing = "" if key in self.points() else "   (not placed)"
            self.table.setItem(row, 1, QTableWidgetItem(self.names.get(key, "") + missing))
            shape = QComboBox()
            for value in SHAPES:
                shape.addItem(SHAPE_NAMES[value].split()[0], value)
            shape.setCurrentIndex(SHAPES.index(self.shapes.get(key, "button")))
            shape.activated.connect(
                lambda _, c=shape, k=key: self._set_shape(k, c.currentData()))
            self.table.setCellWidget(row, 2, shape)
            if key == self.current:
                self.table.selectRow(row)

    def _redraw(self):
        if self.photo:
            self.board.background = QPixmap(str(self.photo))
        else:
            panel = {k: [x, y, self.shapes.get(k, "button")]
                     for k, (x, y) in self.panel_points.items()}
            image, _ = schematics.custom_panel(panel, self.names)
            self.board.background = pixmap(image)
        self.board.points = dict(self.points())
        self.board.current = self.current
        self.board.update()

    def _update(self):
        if not hasattr(self, "board"):
            return
        self._fill_table()
        self._redraw()
        self.label.setEnabled(bool(self.current))
        if self.label.text().strip() != self.names.get(self.current, ""):
            self.label.setText(self.names.get(self.current, ""))
        if self.current:
            self.manual.setCurrentIndex(max(0, self.manual.findData(self.current)))
        self.drawn_button.setEnabled(self.photo is not None)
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
        if not self.waiting and not self.current:
            self._say("Click on the panel where a control sits, then press it on your box.", "info")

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
        if not self.shapes:
            self._say("Add at least one control first: click the panel, then press it.", "warn")
            return False
        if self._main_app_open():
            QMessageBox.warning(self, TOOL_NAME, "Close DCS-Bindings first, or open this tool "
                                "from its Hardware Detection page; otherwise it would undo the save.")
            return False
        item = Item(self.item_id, self.name.text().strip(),
                    match=list(self.item.match) if self.item else [],
                    controls={k: v for k, v in self.names.items() if v and k in self.shapes},
                    panel={k: [x, y, self.shapes[k]] for k, (x, y) in self.panel_points.items()
                           if k in self.shapes})
        if not item.panel:                       # photo-only boxes still keep types
            item.panel = {k: [x, y, self.shapes[k]] for k, (x, y) in self.photo_points.items()}
        try:
            self.service.config.load()           # take over anything saved meanwhile
            self.service.save_box(item, self._device(), self.auto.isChecked(), self.photo,
                                  dict(self.photo_points))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, TOOL_NAME, f"Could not save: {exc}")
            return False
        keep_device = self.device_id
        self.load_box(item.id)
        self.device_id = keep_device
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
