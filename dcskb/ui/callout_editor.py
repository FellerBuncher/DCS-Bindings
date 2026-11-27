"""Place callouts on a photo and name the physical controls."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..core.naming import key_label, key_sort
from ..core.render import badge_text
from .common import button, hint


class _Canvas(QWidget):
    clicked = Signal(float, float)

    def __init__(self, path):
        super().__init__()
        self.image = QPixmap(str(path)) if path else QPixmap()
        self.points: dict[str, list[float]] = {}
        self.current = ""
        self.setMinimumSize(520, 520)

    def _rect(self) -> QRectF:
        if self.image.isNull():
            return QRectF()
        size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        area = self._rect()
        if area.isEmpty():
            painter.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap,
                             "No photo for this device.\nYou can still name the controls.")
            return
        painter.drawPixmap(area.toRect(), self.image)
        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
        for key, (x, y) in self.points.items():
            centre = QPointF(area.x() + x * area.width(), area.y() + y * area.height())
            painter.setBrush(QColor("#1d8a4c" if key == self.current else "#c8461e"))
            painter.setPen(QColor("white"))
            painter.drawEllipse(centre, 13, 13)
            painter.drawText(QRectF(centre.x() - 15, centre.y() - 10, 30, 20),
                             Qt.AlignCenter, badge_text(key))

    def mousePressEvent(self, event):
        area = self._rect()
        position = event.position()
        if event.button() == Qt.LeftButton and area.contains(position):
            self.clicked.emit((position.x() - area.x()) / area.width(),
                              (position.y() - area.y()) / area.height())


class CalloutEditor(QDialog):
    def __init__(self, parent, title: str, image, points: dict, keys: set[str], names: dict,
                 defaults: dict):
        super().__init__(parent)
        self.setWindowTitle(f"Callouts and control names - {title}")
        self.resize(1080, 680)
        self.defaults = defaults
        self.keys = sorted(keys, key=key_sort)

        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "Select a control on the right, then click its position on the photo; the next control "
            "is selected automatically. Type in the Name column to label the physical control."))
        row = QHBoxLayout()
        layout.addLayout(row, 1)
        self.canvas = _Canvas(image)
        self.canvas.points = {k: list(v) for k, v in points.items()}
        self.canvas.clicked.connect(self._place)
        row.addWidget(self.canvas, 3)

        side = QVBoxLayout()
        row.addLayout(side, 2)
        self.table = QTableWidget(len(self.keys), 3)
        self.table.setHorizontalHeaderLabels(["Input", "Name", "Placed"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        for index, key in enumerate(self.keys):
            for column, text in enumerate((key_label(key), names.get(key, defaults.get(key, "")), "")):
                item = QTableWidgetItem(text)
                if column != 1:
                    item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                self.table.setItem(index, column, item)
        self.table.currentCellChanged.connect(lambda row_, *_: self._select(row_))
        side.addWidget(self.table, 1)
        tools = QHBoxLayout()
        tools.addWidget(button("Remove callout", self._remove))
        tools.addWidget(button("Clear all callouts", self._clear))
        side.addLayout(tools)

        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self._refresh()
        if self.keys:
            self.table.selectRow(0)
            self._select(0)

    def _select(self, row: int):
        self.canvas.current = self.keys[row] if 0 <= row < len(self.keys) else ""
        self.canvas.update()

    def _place(self, x: float, y: float):
        row = self.table.currentRow()
        if row < 0:
            return
        self.canvas.points[self.keys[row]] = [round(x, 4), round(y, 4)]
        self._refresh()
        if row + 1 < len(self.keys):
            self.table.setCurrentCell(row + 1, 0)

    def _remove(self):
        self.canvas.points.pop(self.canvas.current, None)
        self._refresh()

    def _clear(self):
        self.canvas.points.clear()
        self._refresh()

    def _refresh(self):
        for index, key in enumerate(self.keys):
            self.table.item(index, 2).setText("yes" if key in self.canvas.points else "")
        self.canvas.update()

    def points(self) -> dict:
        return self.canvas.points

    def names(self, existing: dict) -> dict:
        """Only names that differ from the database are stored."""
        result = dict(existing)
        for index, key in enumerate(self.keys):
            text = self.table.item(index, 1).text().strip()
            if text and text != self.defaults.get(key, ""):
                result[key] = text
            else:
                result.pop(key, None)
        return result
