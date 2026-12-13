"""Type the measurements of a simple box and have it drawn."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QGridLayout,
                               QHBoxLayout, QLabel, QSpinBox, QVBoxLayout)

from ..core import panel, schematics
from .common import button, hint, pixmap

PREVIEW = 360
CUSTOM = "custom"


class ColourBox(QComboBox):
    """The standard colours and one of the player's own, for the whole box."""

    def __init__(self, changed):
        super().__init__()
        self._changed, self._value = changed, ""
        self.setMinimumWidth(130)
        self.addItem("Standard", "")
        for name, value in panel.COLOURS:
            self._add(self.count(), name, value)
        self.addItem("Custom…", CUSTOM)
        self.activated.connect(lambda _: self._picked())

    def _add(self, row: int, text: str, value: str):
        self.insertItem(row, text, value)
        self.setItemData(row, QColor(value), Qt.DecorationRole)

    def value(self) -> str:
        return self._value

    def set_value(self, value: str | None):
        self._value = value or ""
        if self.findData(self._value) < 0:
            self._add(self.count() - 1, self._value, self._value)
        self.setCurrentIndex(self.findData(self._value))

    def _picked(self):
        value = self.currentData()
        if value == CUSTOM:
            picked = QColorDialog.getColor(parent=self, title="Colour of the box")
            value = picked.name() if picked.isValid() else self._value
        self.set_value(value)
        self._changed(self._value)


class BoxSizeDialog(QDialog):
    def __init__(self, parent, box: dict, occupied: set = frozenset()):
        super().__init__(parent)
        self.setWindowTitle("Box sizes")
        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "Width is left to right and length top to bottom, both of the front. Height is how "
            "far the sides go back. What is already on the box moves along."))
        row = QHBoxLayout()
        layout.addLayout(row)
        form = QGridLayout()
        row.addLayout(form)
        mm = panel.mm_of(box)

        def field(title: str, value: float, line: int) -> tuple[QLabel, QSpinBox]:
            caption, spin = QLabel(title), QSpinBox()
            spin.setRange(10, 2000)
            spin.setSuffix(" mm")
            spin.setMinimumWidth(110)
            spin.setValue(round(value))
            spin.valueChanged.connect(lambda _: self._preview())
            form.addWidget(caption, line, 0)
            form.addWidget(spin, line, 1)
            return caption, spin

        self.width_ = field("Width", mm["width"], 0)[1]
        self.length = field("Length", mm["length"], 1)[1]
        equal = len({mm[s] for s in panel.SIDES}) == 1
        self._height_label, self.height_ = field("Height", mm["top"], 2)
        self.same = QCheckBox("Same height on all sides")
        self.same.setChecked(equal)
        self.same.toggled.connect(self._same_changed)
        form.addWidget(self.same, 3, 0, 1, 2)
        self._rows = {side: field(f"{side.title()} height", mm[side], 4 + n)
                      for n, side in enumerate(panel.SIDES)}
        self.heights = {side: spin for side, (_, spin) in self._rows.items()}
        form.addWidget(QLabel("Sides"), 9, 0, Qt.AlignTop)
        boxes = QGridLayout()
        form.addLayout(boxes, 9, 1)
        self.shown: dict[str, QCheckBox] = {}
        for number, side in enumerate(panel.SIDES):
            check = QCheckBox(side.title())
            check.setChecked(side not in box["hidden"])
            if side in occupied:                     # something is on it
                check.setEnabled(False)
                check.setToolTip("Move or delete what is on this side to leave it out")
            check.toggled.connect(lambda _: self._preview())
            boxes.addWidget(check, number // 2, number % 2)
            self.shown[side] = check
        form.addWidget(QLabel("Edges"), 8, 0)
        self.corners = QComboBox()
        for number, name in enumerate(panel.CORNER_NAMES):
            self.corners.addItem(name, number)
        self.corners.setCurrentIndex(2 if box["corner"] is None else box["corner"])
        self.corners.currentIndexChanged.connect(lambda _: self._preview())
        form.addWidget(self.corners, 8, 1)
        form.addWidget(QLabel("Colour"), 10, 0)
        self.colour = ColourBox(lambda _: self._preview())
        self.colour.set_value(box["colour"])
        form.addWidget(self.colour, 10, 1)
        form.setRowStretch(11, 1)

        self.preview = QLabel()
        self.preview.setFixedSize(PREVIEW, PREVIEW)
        self.preview.setAlignment(Qt.AlignCenter)
        row.addWidget(self.preview)

        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button("Cancel", self.reject))
        buttons.addWidget(button("Draw this box", self.accept, primary=True))
        layout.addLayout(buttons)
        self._same_changed(equal)

    def _same_changed(self, on: bool):
        for widget in (self._height_label, self.height_):
            widget.setVisible(on)
        for caption, spin in self._rows.values():
            caption.setVisible(not on)
            if not on and not spin.isVisible():      # start from the common height
                spin.setValue(self.height_.value())
            spin.setVisible(not on)
        if on:
            self.height_.setValue(self.heights["top"].value())
        self._preview()

    def box(self) -> dict:
        heights = {side: self.height_.value() if self.same.isChecked() else spin.value()
                   for side, spin in self.heights.items()}
        return panel.box_from_mm({"width": self.width_.value(), "length": self.length.value(),
                                  **heights}, self.corners.currentData(),
                                 [s for s, check in self.shown.items() if not check.isChecked()],
                                 self.colour.value())

    def _preview(self):
        if not hasattr(self, "preview"):
            return
        image, _ = schematics.custom_panel({}, {}, drawing=[], sides=panel.SIDES, box=self.box())
        self.preview.setPixmap(pixmap(image).scaled(
            PREVIEW, PREVIEW, Qt.KeepAspectRatio, Qt.SmoothTransformation))
