"""Design a home-made button box: link it to a DCS device, name and arrange its controls."""
from __future__ import annotations

import math
import re
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import schematics
from ..core.hardware import SHAPES, Item
from ..core.images import ALLOWED_UPLOADS, decode_image
from ..core.models import Device
from ..core.naming import key_label, key_sort
from ..core.render import badge_text
from .common import button, hint, pixmap

AXES = ("JOY_X", "JOY_Y", "JOY_Z", "JOY_RX", "JOY_RY", "JOY_RZ", "JOY_SLIDER1", "JOY_SLIDER2")
HAT = tuple(f"JOY_BTN_POV1_{d}" for d in "URDL")
RADIUS = 13


class _Board(QWidget):
    """Photo or drawn panel with draggable control markers."""
    placed = Signal(float, float)        # position for the selected control
    picked = Signal(str)                 # an existing marker was clicked

    def __init__(self):
        super().__init__()
        self.background = QPixmap()
        self.points: dict[str, list] = {}
        self.current = ""
        self._dragging = ""
        self.setMinimumSize(460, 520)

    def area(self) -> QRectF:
        if self.background.isNull():
            return QRectF()
        size = self.background.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def _centre(self, point) -> QPointF:
        area = self.area()
        return QPointF(area.x() + point[0] * area.width(), area.y() + point[1] * area.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.background.isNull():
            return
        painter.drawPixmap(self.area().toRect(), self.background)
        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
        for key, point in self.points.items():
            centre = self._centre(point)
            painter.setBrush(QColor("#1d8a4c" if key == self.current else "#c8461e"))
            painter.setPen(QColor("white"))
            painter.drawEllipse(centre, RADIUS, RADIUS)
            painter.drawText(QRectF(centre.x() - 15, centre.y() - 10, 30, 20),
                             Qt.AlignCenter, badge_text(key))

    def _normalised(self, position) -> tuple[float, float] | None:
        area = self.area()
        if area.isEmpty():
            return None
        x = (position.x() - area.x()) / area.width()
        y = (position.y() - area.y()) / area.height()
        return min(1.0, max(0.0, x)), min(1.0, max(0.0, y))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self.area().contains(event.position()):
            return
        for key, point in reversed(list(self.points.items())):
            delta = self._centre(point) - event.position()
            if math.hypot(delta.x(), delta.y()) <= RADIUS:
                self._dragging = key
                self.picked.emit(key)
                return
        if spot := self._normalised(event.position()):
            self.placed.emit(*spot)

    def mouseMoveEvent(self, event):
        if self._dragging and (spot := self._normalised(event.position())):
            self.points[self._dragging] = [round(spot[0], 4), round(spot[1], 4)]
            self.update()

    def mouseReleaseEvent(self, event):
        if self._dragging:
            self._dragging = ""
            self.picked.emit(self.current)       # redraw the panel under the moved marker


class ButtonBoxEditor(QDialog):
    def __init__(self, parent, service, item: Item | None = None, device: Device | None = None):
        super().__init__(parent)
        self.service = service
        self.item = item
        self.item_id = item.id if item else service.hardware.new_custom_id()
        self.setWindowTitle("Edit button box" if item else "New button box")
        self.resize(1120, 760)

        self.names: dict[str, str] = {}
        self.shapes: dict[str, str] = {}
        self.panel_points: dict[str, list] = {}
        self.photo_points: dict[str, list] = {}
        self.photo: Path | None = None
        self._load_existing()

        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "Describe your box: pick the DCS device it shows up as, set how many buttons it has, "
            "then name each control. Click the panel to place the selected control and drag "
            "markers to move them. Add a photo to place the controls on a picture instead."))
        row = QHBoxLayout()
        layout.addLayout(row, 1)
        left = QVBoxLayout()
        row.addLayout(left, 5)
        right = QVBoxLayout()
        row.addLayout(right, 5)

        form = QFormLayout()
        left.addLayout(form)
        self.name = QLineEdit(item.name if item else "")
        self.name.setPlaceholderText("e.g. My startup panel")
        form.addRow("Name", self.name)

        self.device = QComboBox()
        self.device.addItem("Not linked to a device yet", None)
        for entry in sorted((service.scan.devices.values() if service.scan else []),
                            key=lambda d: d.name.lower()):
            state = "" if entry.connected is not False else "  (not connected)"
            self.device.addItem(f"{' '.join(entry.name.split())}  [{entry.short_guid}]{state}", entry)
        linked = device
        if linked is None and item:
            linked = next(iter(service.devices_using(item.id)), None)
        for index in range(1, self.device.count()):
            if linked and self.device.itemData(index).key == linked.key:
                self.device.setCurrentIndex(index)
        form.addRow("DCS device", self.device)

        self.auto = QCheckBox("Recognise this device name automatically")
        self.auto.setChecked(bool(item.match) if item else
                             not (linked and re.match(r"(?i)generic|usb", linked.name)))
        self.auto.setToolTip("Leave off when several different boxes report the same name.")
        form.addRow("", self.auto)

        self.count = QSpinBox()
        self.count.setRange(0, 128)
        form.addRow("Buttons", self.count)
        self.hat = QCheckBox("Has a POV hat")
        form.addRow("", self.hat)
        axes = QHBoxLayout()
        self.axes: dict[str, QCheckBox] = {}
        for key in AXES:
            box = QCheckBox(key_label(key).replace(" Axis", "").replace("Slider ", "S"))
            self.axes[key] = box
            axes.addWidget(box)
        axes.addStretch()
        form.addRow("Axes", axes)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Input", "Name", "Shape"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 100)
        self.table.setColumnWidth(2, 110)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        left.addWidget(self.table, 1)

        photo_row = QHBoxLayout()
        photo_row.addWidget(button("Add photo…", self._choose_photo))
        self.remove_photo = button("Use drawn panel", self._clear_photo)
        photo_row.addWidget(self.remove_photo)
        photo_row.addStretch()
        right.addLayout(photo_row)
        self.board = _Board()
        right.addWidget(self.board, 1)
        tools = QHBoxLayout()
        tools.addWidget(hint("Columns"))
        self.columns = QSpinBox()
        self.columns.setRange(1, 8)
        self.columns.setValue(4)
        tools.addWidget(self.columns)
        tools.addWidget(button("Auto-arrange", self.auto_arrange))
        tools.addWidget(button("Remove marker", self._remove_marker))
        tools.addWidget(button("Clear markers", self._clear_markers))
        tools.addStretch()
        right.addLayout(tools)

        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self.save)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self._suggest_inputs()
        self._rebuild()
        self.count.valueChanged.connect(lambda _: self._rebuild())
        self.hat.toggled.connect(lambda _: self._rebuild())
        for check in self.axes.values():
            check.toggled.connect(lambda _: self._rebuild())
        self.device.currentIndexChanged.connect(lambda _: self._device_changed())
        self.table.currentCellChanged.connect(lambda *_: self._selected())
        self.table.itemChanged.connect(self._renamed)
        self.board.placed.connect(self._place)
        self.board.picked.connect(self._picked)

    # -- model -----------------------------------------------------------------
    def _load_existing(self):
        if not self.item:
            return
        image_id = f"hw:{self.item.id}"
        self.names = {**self.item.controls,
                      **self.service.config["control_names"].get(image_id, {})}
        for key, (x, y, shape) in self.item.panel.items():
            self.panel_points[key] = [x, y]
            self.shapes[key] = shape
        self.photo = self.service.images.selected(image_id)
        saved = self.service.config["hotspots"].get(image_id, {})
        if self.photo and saved.get("image") == str(self.photo):
            self.photo_points = {k: list(v) for k, v in saved.get("points", {}).items()}

    def _linked(self) -> Device | None:
        return self.device.currentData()

    def _known_keys(self) -> set[str]:
        linked = self._linked()
        bound = self.service.keys_for(linked.key) if linked else set()
        return bound | set(self.names) | set(self.panel_points) | set(self.photo_points)

    def _suggest_inputs(self):
        keys = self._known_keys()
        numbers = [int(m[1]) for k in keys if (m := re.fullmatch(r"JOY_BTN(\d+)", k))]
        self.count.setValue(max(numbers) if numbers else (0 if keys else 12))
        self.hat.setChecked(any(k in keys for k in HAT))
        for key, check in self.axes.items():
            check.setChecked(key in keys)

    def _device_changed(self):
        self._suggest_inputs()
        self._rebuild()

    def keys(self) -> list[str]:
        keys = {f"JOY_BTN{n}" for n in range(1, self.count.value() + 1)}
        if self.hat.isChecked():
            keys.update(HAT)
        keys.update(k for k, check in self.axes.items() if check.isChecked())
        # Anything else DCS has bound on this device (extra hats, "off" states).
        linked = self._linked()
        if linked:
            keys.update(k for k in self.service.keys_for(linked.key)
                        if not re.fullmatch(r"JOY_BTN\d+", k) and k not in AXES and k not in HAT)
        return sorted(keys, key=key_sort)

    # -- table -----------------------------------------------------------------
    def _rebuild(self):
        selected = self._key()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for row, key in enumerate(self.keys()):
            self.table.insertRow(row)
            label = QTableWidgetItem(key_label(key))
            label.setData(Qt.UserRole, key)
            label.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
            self.table.setItem(row, 0, label)
            self.table.setItem(row, 1, QTableWidgetItem(self.names.get(key, "")))
            shape = QComboBox()
            for value in SHAPES:
                shape.addItem(value.capitalize(), value)
            shape.setCurrentIndex(SHAPES.index(self.shapes.get(key, "button")))
            shape.currentIndexChanged.connect(
                lambda _, c=shape, k=key: self._set_shape(k, c.currentData()))
            self.table.setCellWidget(row, 2, shape)
        self.table.blockSignals(False)
        keys = self.keys()
        if keys:
            self.table.setCurrentCell(keys.index(selected) if selected in keys else 0, 0)
        self._redraw()

    def _key(self) -> str:
        item = self.table.item(self.table.currentRow(), 0)
        return item.data(Qt.UserRole) if item else ""

    def _renamed(self, item):
        if item.column() == 1:
            key = self.table.item(item.row(), 0).data(Qt.UserRole)
            self.names[key] = item.text().strip()
            self._redraw()

    def _set_shape(self, key: str, shape: str):
        self.shapes[key] = shape
        self._redraw()

    def _selected(self):
        self.board.current = self._key()
        self.board.update()

    # -- board -----------------------------------------------------------------
    def _points(self) -> dict:
        return self.photo_points if self.photo else self.panel_points

    def _panel(self) -> dict:
        keys = set(self.keys())
        return {k: [x, y, self.shapes.get(k, "button")]
                for k, (x, y) in self.panel_points.items() if k in keys}

    def _redraw(self):
        keys = set(self.keys())
        if self.photo:
            self.board.background = QPixmap(str(self.photo))
        else:
            image, _ = schematics.custom_panel(self._panel(), self.names)
            self.board.background = pixmap(image)
        self.board.points = {k: v for k, v in self._points().items() if k in keys}
        self.board.current = self._key()
        self.remove_photo.setEnabled(self.photo is not None)
        self.board.update()

    def _place(self, x: float, y: float):
        key = self._key()
        if not key:
            return
        self._points()[key] = [round(x, 4), round(y, 4)]
        self._redraw()
        if self.table.currentRow() + 1 < self.table.rowCount():
            self.table.setCurrentCell(self.table.currentRow() + 1, 0)

    def _picked(self, key: str):
        # Dragging edits the board's copy; write it back and redraw underneath.
        self._points().update(self.board.points)
        keys = self.keys()
        if key in keys:
            self.table.setCurrentCell(keys.index(key), 0)
        if not self.board._dragging:
            self._redraw()

    def auto_arrange(self):
        keys = self.keys()
        if not keys:
            return
        columns = self.columns.value()
        rows = math.ceil(len(keys) / columns)
        points = self._points()
        points.clear()
        for index, key in enumerate(keys):
            row, column = divmod(index, columns)
            points[key] = [round((column + 0.5) / columns, 4),
                           round(0.04 + (row + 0.45) * 0.92 / rows, 4)]
        self._redraw()

    def _remove_marker(self):
        self._points().pop(self._key(), None)
        self._redraw()

    def _clear_markers(self):
        self._points().clear()
        self._redraw()

    def _choose_photo(self):
        pattern = " ".join(f"*{ext}" for ext in ALLOWED_UPLOADS)
        name, _ = QFileDialog.getOpenFileName(self, "Photo of your button box", "",
                                              f"Images ({pattern})")
        if name:
            self.set_photo(Path(name))

    def set_photo(self, path: Path):
        try:
            decode_image(path.read_bytes())
            if path.suffix.lower() not in ALLOWED_UPLOADS:
                raise ValueError("supported formats are PNG, JPG, JPEG and WEBP")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Photo", f"{path.name}: {exc}")
            return
        self.photo = path
        self.photo_points = {}
        self._redraw()

    def _clear_photo(self):
        self.photo = None
        self.photo_points = {}
        self._redraw()

    # -- save ------------------------------------------------------------------
    def save(self):
        keys = set(self.keys())
        if not self.name.text().strip():
            QMessageBox.warning(self, "Button box", "Please give the button box a name.")
            return
        if not self.photo and not self._panel():
            self.auto_arrange()             # always give the page a diagram
        item = Item(self.item_id, self.name.text().strip(),
                    match=list(self.item.match) if self.item else [],
                    controls={k: v for k, v in self.names.items() if v and k in keys},
                    panel=self._panel())
        try:
            self.service.save_box(
                item, self._linked(), self.auto.isChecked(), self.photo,
                {k: v for k, v in self.photo_points.items() if k in keys})
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Button box", f"Could not save: {exc}")
            return
        self.accept()
