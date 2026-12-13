"""The drawing surface of DCS-ButtonBox.

The board only reports what the mouse did; the window owns the objects and changes them.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QRegion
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
    drawn = Signal(str, object)                          # path type, points
    draft_changed = Signal(int)                          # points placed so far
    point_chosen = Signal(int)                           # of the selected path
    point_dragged = Signal(int, int, float, float)       # object, point, x, y
    insert_requested = Signal(int, int, float, float)    # object, edge, x, y
    convert_requested = Signal(int)                      # square etc. -> points
    depth_dragged = Signal(str, int)                     # side, how deep in drawing pixels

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
        self.grid = False                        # guide lines, never printed
        self.sheet = (0, 0, *panel.SIZE)         # what the background shows, in front pixels
        self.front = panel.SIZE                  # size of the front face in it
        self.depths: dict = {}                   # side -> depth, for the sides shown
        self.vertex = -1                         # selected point of the selected path
        self.draft: list[tuple] = []             # points of the path being drawn
        self.hover: tuple | None = None
        self.drawing_enabled = True              # False while a photo is shown
        self.corner = panel.DEFAULT_CORNER       # for the preview while drawing
        self._drag: tuple | None = None          # (kind, start position, detail)
        self._moved = False
        self._band: QRectF | None = None
        self.setMinimumSize(480, 540)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)              # the next edge follows the mouse
        self.set_tool(self.tool)

    def set_tool(self, tool: str):
        self.tool = tool
        self.setCursor(Qt.ArrowCursor if tool == SELECT else Qt.CrossCursor)

    # -- drawing point by point ----------------------------------------------------
    def finish_draft(self):
        """Keep the path if it has enough points, else drop it."""
        points, self.draft, self.hover = self.draft, [], None
        if points and len(points) >= panel.MIN_POINTS.get(self.tool, 99):
            self.drawn.emit(self.tool, points)
        self.update()

    def cancel_draft(self):
        self.draft, self.hover = [], None
        self.update()

    def drop_point(self):
        if self.draft:
            self.draft.pop()
            self.draft_changed.emit(len(self.draft))
            self.update()

    def _next_point(self, position, straight: bool) -> tuple[float, float]:
        """Where a click would put the next point; Shift keeps it level, upright or diagonal."""
        spot = self._snapped(self._spot(position))
        if not (straight and self.draft):
            return spot
        last = self.draft[-1]
        dx, dy = ((a - b) * size for a, b, size in zip(spot, last, panel.SIZE))
        if abs(dx) > 2 * abs(dy):
            dy = 0
        elif abs(dy) > 2 * abs(dx):
            dx = 0
        else:
            side = max(abs(dx), abs(dy))
            dx, dy = math.copysign(side, dx), math.copysign(side, dy)
        return panel.clamp(*(v + d / size for v, d, size in zip(last, (dx, dy), panel.SIZE)),
                           self.sheet, self.front)

    def _near(self, spot, position, reach: int = 10) -> bool:
        delta = self.centre(spot) - position
        return math.hypot(delta.x(), delta.y()) <= reach

    def _draw_click(self, position, straight: bool):
        if len(self.draft) > 1 and self._near(self.draft[0], position):
            if len(self.draft) >= 3:                     # back at the start: a closed shape
                points, self.draft, self.hover = self.draft, [], None
                self.drawn.emit("poly", points)
                self.update()
            return
        spot = self._next_point(position, straight)
        if (not self.draft or spot != self.draft[-1]) and len(self.draft) < panel.MAX_POINTS:
            self.draft.append(spot)
            self.draft_changed.emit(len(self.draft))
        self.update()

    def _selected_path(self) -> dict | None:
        if self.drawing_enabled and 0 <= self.selected < len(self.objects) \
                and self.objects[self.selected]["type"] in panel.PATH_TYPES:
            return self.objects[self.selected]
        return None

    def _pixels(self, item: dict) -> list[tuple]:
        return [(p.x(), p.y()) for p in (self.centre(spot) for spot in item["points"])]

    # -- coordinates -----------------------------------------------------------
    def area(self) -> QRectF:
        if self.background.isNull():
            return QRectF()
        size = self.background.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def centre(self, point) -> QPointF:
        area = self.area()
        x, y, width, height = self.sheet
        return QPointF(area.x() + (point[0] * panel.SIZE[0] - x) / width * area.width(),
                       area.y() + (point[1] * panel.SIZE[1] - y) / height * area.height())

    def outline(self, item: dict) -> QRectF:
        area = self.area()
        width = item["w"] * panel.SIZE[0] / self.sheet[2] * area.width()
        height = item["h"] * panel.SIZE[1] / self.sheet[3] * area.height()
        middle = self.centre((item["x"], item["y"]))
        return QRectF(middle.x() - width / 2, middle.y() - height / 2, width, height)

    def _spot(self, position) -> tuple[float, float] | None:
        area = self.area()
        if area.isEmpty():
            return None
        x, y, width, height = self.sheet
        return panel.clamp((x + (position.x() - area.x()) / area.width() * width) / panel.SIZE[0],
                           (y + (position.y() - area.y()) / area.height() * height) / panel.SIZE[1],
                           self.sheet, self.front)

    def _across(self, pixels: float) -> float:
        """A distance on screen as a fraction of the front's width."""
        return pixels / self.area().width() * self.sheet[2] / panel.SIZE[0]

    def _down(self, pixels: float) -> float:
        return pixels / self.area().height() * self.sheet[3] / panel.SIZE[1]

    def _snapped(self, spot: tuple[float, float]) -> tuple[float, float]:
        if not (self.snap and self.drawing_enabled):
            return spot
        return panel.clamp(*(round(v * size / GRID) * GRID / size
                             for v, size in zip(spot, panel.SIZE)), self.sheet, self.front)

    # -- painting ----------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.background.isNull():
            return
        painter.drawPixmap(self.area().toRect(), self.background)
        if self.grid and self.drawing_enabled:
            self._paint_grid(painter)
        if self.drawing_enabled and 0 <= self.selected < len(self.objects):
            item = self.objects[self.selected]
            box = self.outline(item)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#1668a8"), 2, Qt.DashLine))
            painter.drawRect(box.adjusted(-3, -3, 3, 3))
            painter.setPen(QPen(QColor("white"), 1))
            painter.setBrush(QColor("#1668a8"))
            painter.drawRect(self._handle(box, item["type"] in panel.PATH_TYPES))
            if item["type"] in panel.PATH_TYPES:
                for number, spot in enumerate(item["points"]):
                    painter.setPen(QPen(QColor("#1668a8"), 2))
                    painter.setBrush(QColor("#e6a23c" if number == self.vertex else "white"))
                    painter.drawEllipse(self.centre(spot), 6, 6)
        if self.draft:
            painter.setPen(QPen(QColor("#1668a8"), 2))
            ahead = [self.centre(spot) for spot in self.draft]
            for a, b in zip(ahead, ahead[1:]):
                painter.drawLine(a, b)
            if self.hover:
                painter.setPen(QPen(QColor("#1668a8"), 1, Qt.DashLine))
                painter.drawLine(ahead[-1], self.centre(self.hover))
            painter.setPen(QPen(QColor("#1668a8"), 2))
            for number, point in enumerate(ahead):
                painter.setBrush(QColor("#e6a23c" if number == 0 else "white"))
                painter.drawEllipse(point, 5, 5)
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
        for side, handle in self._depth_handles():
            painter.setPen(QPen(QColor("white"), 1))
            painter.setBrush(QColor("#1668a8"))
            painter.drawRoundedRect(handle, 3, 3)
        if self._band:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#1668a8"), 2, Qt.DashLine))
            if self.tool == "circle":
                painter.drawEllipse(self._band)
            else:
                radius = panel.CORNERS[self.corner] * self.area().width() / self.sheet[2]
                painter.drawRoundedRect(self._band, radius, radius)
        if self.pending:
            centre = self.centre(self.pending)
            painter.setBrush(QColor("#e6a23c" if self.blink else "#fff2d6"))
            painter.setPen(QPen(QColor("#a4650a"), 3))
            painter.drawEllipse(centre, RADIUS + 4, RADIUS + 4)
            painter.setPen(QColor("#222222"))
            painter.drawText(QRectF(centre.x() - 20, centre.y() - 10, 40, 20), Qt.AlignCenter, "?")

    def _paint_grid(self, painter):
        area, (x0, y0, width, height) = self.area(), self.sheet
        painter.save()                           # not over the empty corners between sides
        across, down = (self.front[0], 0, x0, width), (self.front[1], 1, y0, height)
        faces = QRegion()
        for size, axis, start, total in (across, down):
            span = area.height() if axis else area.width()
            low = (-start) / total * span
            front = size / total * span
            faces |= QRegion(QRectF(area.x(), area.y() + low, area.width(), front).toRect() if axis
                             else QRectF(area.x() + low, area.y(), front, area.height()).toRect())
        painter.setClipRegion(faces)
        for number in range(x0 // GRID + 1, (x0 + width) // GRID):
            painter.setPen(QPen(QColor(22, 104, 168, 90 if number % 5 == 0 else 40), 1))
            x = area.x() + (number * GRID - x0) / width * area.width()
            painter.drawLine(QPointF(x, area.y()), QPointF(x, area.bottom()))
        for number in range(y0 // GRID + 1, (y0 + height) // GRID):
            painter.setPen(QPen(QColor(22, 104, 168, 90 if number % 5 == 0 else 40), 1))
            y = area.y() + (number * GRID - y0) / height * area.height()
            painter.drawLine(QPointF(area.x(), y), QPointF(area.right(), y))
        painter.restore()

    def _depth_handles(self) -> list[tuple[str, QRectF]]:
        """A grip on the outer edge of every side shown, to make it deeper or shallower."""
        if not self.drawing_enabled or self.draft or not self.depths:
            return []
        width, height = (v / size for v, size in zip(self.front, panel.SIZE))
        result = []
        for side, deep in self.depths.items():
            upright = side in ("left", "right")
            spot = (-deep / panel.SIZE[0], height / 2) if side == "left" else \
                (width + deep / panel.SIZE[0], height / 2) if side == "right" else \
                (width / 2, -deep / panel.SIZE[1]) if side == "top" else \
                (width / 2, height + deep / panel.SIZE[1])
            centre = self.centre(spot)
            x = min(self.width() - 5, max(5, centre.x()))
            y = min(self.height() - 5, max(5, centre.y()))
            w, h = (9, 36) if upright else (36, 9)
            result.append((side, QRectF(x - w / 2, y - h / 2, w, h)))
        return result

    @staticmethod
    def _handle(box: QRectF, path: bool = False) -> QRectF:
        # Further out for paths, so that it never covers a point.
        corner = box.bottomRight() + (QPointF(14, 14) if path else QPointF(3, 3))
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
                if self._covers(item, position)]
        return min(hits)[3] if hits else -1

    def _covers(self, item: dict, position) -> bool:
        if item["type"] not in panel.PATH_TYPES:
            return self.outline(item).contains(position)
        points, closed = self._pixels(item), item["type"] == "poly"
        return panel.nearest_edge(points, closed, position.x(), position.y())[1] <= 8 \
            or closed and panel.inside(points, position.x(), position.y())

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
        if event.button() == Qt.RightButton and self.draft:
            self.drop_point()
            return
        if event.button() != Qt.LeftButton or self.area().isEmpty():
            return
        self._moved = False
        straight = bool(event.modifiers() & Qt.ShiftModifier)
        if self.draft:
            if self.area().contains(position):
                self._draw_click(position, straight)
            return
        for side, handle in self._depth_handles():
            if handle.adjusted(-3, -3, 3, 3).contains(position):
                scale = self.area().width() / self.sheet[2]
                self._drag = ("depth", position, (side, self.depths[side], scale))
                return
        if item := self._selected_path():
            for number, spot in reversed(list(enumerate(item["points"]))):
                if self._near(spot, position):
                    self.point_chosen.emit(number)
                    self._drag = ("point", position, (self.selected, number))
                    return
        if self.drawing_enabled and 0 <= self.selected < len(self.objects):
            item = self.objects[self.selected]
            box = self.outline(item)
            if self._handle(box, item["type"] in panel.PATH_TYPES) \
                    .adjusted(-3, -3, 3, 3).contains(position):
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
        if self.tool in panel.PATH_TYPES:
            self.chosen.emit(-1, "")
            self._draw_click(position, straight)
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

    def mouseDoubleClickEvent(self, event):
        position = event.position()
        if event.button() != Qt.LeftButton or not self.drawing_enabled \
                or not self.area().contains(position):
            return
        if self.draft:
            if self._near(self.draft[-1], position):     # twice on the same spot: finished
                self.finish_draft()
            else:
                self.mousePressEvent(event)
            return
        if item := self._selected_path():
            points = self._pixels(item)
            edge, distance = panel.nearest_edge(points, item["type"] == "poly", position.x(),
                                                position.y())
            on_point = any(self._near(spot, position) for spot in item["points"])
            if distance <= 8 and not on_point:
                self.insert_requested.emit(self.selected, edge,
                                           *self._snapped(self._spot(position)))
                return
        index = self.object_at(position)
        if self.tool == SELECT and index >= 0 \
                and self.objects[index]["type"] in ("square", "rect", "circle"):
            self.convert_requested.emit(index)
            return
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.draft:
            if self.area().contains(event.position()):
                self.hover = self._next_point(event.position(),
                                              bool(event.modifiers() & Qt.ShiftModifier))
                self.update()
            return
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
        elif kind == "depth":
            side, deep, scale = detail
            if first:
                self.drag_started.emit()
            delta = position - start
            out = {"left": -delta.x(), "right": delta.x(), "top": -delta.y(),
                   "bottom": delta.y()}[side]
            self.depth_dragged.emit(side, int(deep + out / scale))
        elif kind == "point":
            if first:
                self.drag_started.emit()
            self.point_dragged.emit(*detail, *self._snapped(self._spot(position)))
        elif kind == "spot":
            if spot := self._spot(position):
                self.spot_moved.emit(detail, *spot)
        elif kind == "move":
            index, origin = detail
            if first:
                self.drag_started.emit()
            delta = position - start
            # A path snaps by its top left corner, so that its points stay on the grid.
            half = (origin["w"] / 2, origin["h"] / 2) if origin["type"] in panel.PATH_TYPES \
                else (0, 0)
            left, top = self._snapped(panel.clamp(
                origin["x"] - half[0] + self._across(delta.x()),
                origin["y"] - half[1] + self._down(delta.y()), self.sheet, self.front))
            x, y = left + half[0], top + half[1]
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
        smallest = panel.MIN_SIZE * area.width() / self.sheet[2]
        width = max(smallest, position.x() - box.left())
        height = max(smallest, position.y() - box.top())
        if origin["type"] not in ("rect", "slider", *panel.PATH_TYPES):     # everything else keeps its proportions
            factor = max(width / box.width(), height / box.height())
            width, height = box.width() * factor, box.height() * factor
        w, h = panel.span(self._across(width), 0), panel.span(self._down(height), 1)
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
        smallest = panel.MIN_SIZE * area.width() / self.sheet[2]
        if band and min(band.width(), band.height()) >= smallest:
            middle = self._spot(band.center())
            self.placed.emit(self.tool, *middle, self._across(band.width()),
                             self._down(band.height()))
        elif spot := self._spot(drag[1]):                        # a plain click
            self.placed.emit(self.tool, *self._snapped(spot), None, None)
        self.update()

    def keyPressEvent(self, event):
        if self.draft and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finish_draft()
            return
        if self.draft and event.key() == Qt.Key_Backspace:
            self.drop_point()
            return
        step = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1),
                Qt.Key_Down: (0, 1)}.get(event.key())
        if step and self.selected >= 0 and self.drawing_enabled:
            self.nudged.emit(*step)
        else:
            super().keyPressEvent(event)
