"""The drawing surface of DCS-ButtonBox.

The board only reports what the mouse did; the window owns the objects and changes them.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from ..core import panel
from ..core.render import badge_text

RADIUS = 13
HANDLE = 6
SELECT = "select"
GRID = 20                                # drawing pixels


class Board(QWidget):
    """The panel (or photo): shapes and controls, with a marker per wired input."""
    placed = Signal(str, float, float, object, object)   # type, x, y, w, h (None = standard)
    chosen = Signal(int, str)                            # object (-1 = none), slot
    drag_started = Signal()
    geometry_changed = Signal(int, float, float, float, float)
    spot_clicked = Signal(float, float)                  # on a photo
    spot_moved = Signal(str, float, float)
    nudged = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.background = QPixmap()
        self.objects: list[dict] = []
        self.points: dict[str, list] = {}
        self.selected = -1
        self.current = ""
        self.flash = ""
        self.pending: tuple | None = None
        self.blink = False
        self.tool = "button"
        self.snap = True
        self.drawing_enabled = True              # False while a photo is shown
        self.corner = panel.DEFAULT_CORNER       # for the preview while drawing
        self._drag: tuple | None = None          # (kind, start position, detail)
        self._moved = False
        self._band: QRectF | None = None
        self.setMinimumSize(480, 540)
        self.setFocusPolicy(Qt.StrongFocus)
        self.set_tool(self.tool)

    def set_tool(self, tool: str):
        self.tool = tool
        self.setCursor(Qt.ArrowCursor if tool == SELECT else Qt.CrossCursor)

    # -- coordinates -----------------------------------------------------------
    def area(self) -> QRectF:
        if self.background.isNull():
            return QRectF()
        size = self.background.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def centre(self, point) -> QPointF:
        area = self.area()
        return QPointF(area.x() + point[0] * area.width(), area.y() + point[1] * area.height())

    def outline(self, item: dict) -> QRectF:
        area = self.area()
        width, height = item["w"] * area.width(), item["h"] * area.height()
        middle = self.centre((item["x"], item["y"]))
        return QRectF(middle.x() - width / 2, middle.y() - height / 2, width, height)

    def _spot(self, position) -> tuple[float, float] | None:
        area = self.area()
        if area.isEmpty():
            return None
        return (min(1.0, max(0.0, (position.x() - area.x()) / area.width())),
                min(1.0, max(0.0, (position.y() - area.y()) / area.height())))

    def _snapped(self, spot: tuple[float, float]) -> tuple[float, float]:
        if not (self.snap and self.drawing_enabled):
            return spot
        return tuple(min(1.0, max(0.0, round(v * size / GRID) * GRID / size))
                     for v, size in zip(spot, panel.SIZE))

    # -- painting ----------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.background.isNull():
            return
        painter.drawPixmap(self.area().toRect(), self.background)
        if self.drawing_enabled and 0 <= self.selected < len(self.objects):
            box = self.outline(self.objects[self.selected])
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#1668a8"), 2, Qt.DashLine))
            painter.drawRect(box.adjusted(-3, -3, 3, 3))
            painter.setPen(QPen(QColor("white"), 1))
            painter.setBrush(QColor("#1668a8"))
            painter.drawRect(self._handle(box))
        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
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
        if self._band:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#1668a8"), 2, Qt.DashLine))
            if self.tool == "circle":
                painter.drawEllipse(self._band)
            else:
                radius = panel.CORNERS[self.corner] * self.area().width() / panel.SIZE[0]
                painter.drawRoundedRect(self._band, radius, radius)
        if self.pending:
            centre = self.centre(self.pending)
            painter.setBrush(QColor("#e6a23c" if self.blink else "#fff2d6"))
            painter.setPen(QPen(QColor("#a4650a"), 3))
            painter.drawEllipse(centre, RADIUS + 4, RADIUS + 4)
            painter.setPen(QColor("#222222"))
            painter.drawText(QRectF(centre.x() - 20, centre.y() - 10, 40, 20), Qt.AlignCenter, "?")

    @staticmethod
    def _handle(box: QRectF) -> QRectF:
        corner = box.bottomRight() + QPointF(3, 3)
        return QRectF(corner.x() - HANDLE, corner.y() - HANDLE, HANDLE * 2, HANDLE * 2)

    # -- hit testing ---------------------------------------------------------------
    def _marker_at(self, position) -> str:
        for key, point in reversed(list(self.points.items())):
            delta = self.centre(point) - position
            if math.hypot(delta.x(), delta.y()) <= RADIUS:
                return key
        return ""

    def object_at(self, position) -> int:
        """Controls lie on top of shapes; among overlapping shapes the smallest wins."""
        hits = [(item["type"] in panel.SHAPE_TYPES, item["w"] * item["h"], -index, index)
                for index, item in enumerate(self.objects)
                if self.outline(item).contains(position)]
        return min(hits)[3] if hits else -1

    def _owner(self, key: str) -> tuple[int, str]:
        for index, item in enumerate(self.objects):
            for slot, wired in item["inputs"].items():
                if wired == key:
                    return index, slot
        return -1, ""

    # -- mouse and keys --------------------------------------------------------------
    def mousePressEvent(self, event):
        self.setFocus()
        position = event.position()
        if event.button() != Qt.LeftButton or self.area().isEmpty():
            return
        self._moved = False
        if self.drawing_enabled and 0 <= self.selected < len(self.objects):
            box = self.outline(self.objects[self.selected])
            if self._handle(box).adjusted(-3, -3, 3, 3).contains(position):
                self._drag = ("resize", position, self.selected)
                return
        if not self.area().contains(position):
            return
        if key := self._marker_at(position):
            index, slot = self._owner(key)
            self.chosen.emit(index, slot)
            if not self.drawing_enabled:
                self._drag = ("spot", position, key)
            elif index >= 0:
                self._drag = ("move", position, (index, dict(self.objects[index])))
            return
        if not self.drawing_enabled:
            if spot := self._spot(position):
                self.spot_clicked.emit(*spot)
            return
        if self.tool in panel.SHAPE_TYPES:
            self._drag = ("draw", position, None)
            return
        index = self.object_at(position)
        # A control tool may put a control inside a frame, but selects an existing control.
        if index >= 0 and (self.tool == SELECT
                           or self.objects[index]["type"] in panel.CONTROL_TYPES):
            self.chosen.emit(index, "")
            self._drag = ("move", position, (index, dict(self.objects[index])))
        elif self.tool == SELECT:
            self.chosen.emit(-1, "")
        elif spot := self._spot(position):
            x, y = self._snapped(spot)
            self.placed.emit(self.tool, x, y, None, None)

    def mouseMoveEvent(self, event):
        if not self._drag:
            return
        kind, start, detail = self._drag
        position = event.position()
        if not self._moved and (position - start).manhattanLength() < 5:
            return
        first, self._moved = not self._moved, True
        area = self.area()
        if kind == "draw":
            self._band = self._shape_rect(start, position)
            self.update()
        elif kind == "spot":
            if spot := self._spot(position):
                self.spot_moved.emit(detail, *spot)
        elif kind == "move":
            index, origin = detail
            if first:
                self.drag_started.emit()
            delta = position - start
            x, y = self._snapped((min(1.0, max(0.0, origin["x"] + delta.x() / area.width())),
                                  min(1.0, max(0.0, origin["y"] + delta.y() / area.height()))))
            self.geometry_changed.emit(index, x, y, origin["w"], origin["h"])
        else:
            if first:
                self.drag_started.emit()
                self._drag = ("resize", start, (detail, dict(self.objects[detail])))
            self._resize(position)

    def _resize(self, position):
        index, origin = self._drag[2]
        area = self.area()
        box = self.outline(origin)
        smallest = panel.MIN_SIZE * area.width() / panel.SIZE[0]
        width = max(smallest, position.x() - box.left())
        height = max(smallest, position.y() - box.top())
        if origin["type"] not in ("rect", "slider"):     # everything else keeps its proportions
            factor = max(width / box.width(), height / box.height())
            width, height = box.width() * factor, box.height() * factor
        w, h = min(1.0, width / area.width()), min(1.0, height / area.height())
        self.geometry_changed.emit(index, origin["x"] + (w - origin["w"]) / 2,
                                   origin["y"] + (h - origin["h"]) / 2, w, h)

    def _shape_rect(self, start, end) -> QRectF:
        area = self.area()

        def corner(position):
            spot = self._snapped(self._spot(position))
            return self.centre(spot)

        first, second = corner(start), corner(end)
        if self.tool != "rect":                                  # square and circle
            side = max(abs(second.x() - first.x()), abs(second.y() - first.y()))
            side = min(side, area.width(), area.height())
            second = QPointF(first.x() + math.copysign(side, end.x() - start.x()),
                             first.y() + math.copysign(side, end.y() - start.y()))
        return QRectF(first, second).normalized()

    def mouseReleaseEvent(self, event):
        drag, self._drag = self._drag, None
        band, self._band = self._band, None
        if not drag or drag[0] != "draw":
            return
        area = self.area()
        smallest = panel.MIN_SIZE * area.width() / panel.SIZE[0]
        if band and min(band.width(), band.height()) >= smallest:
            middle = self._spot(band.center())
            self.placed.emit(self.tool, *middle, band.width() / area.width(),
                             band.height() / area.height())
        elif spot := self._spot(drag[1]):                        # a plain click
            self.placed.emit(self.tool, *self._snapped(spot), None, None)
        self.update()

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1),
                Qt.Key_Down: (0, 1)}.get(event.key())
        if step and self.selected >= 0 and self.drawing_enabled:
            self.nudged.emit(*step)
        else:
            super().keyPressEvent(event)
