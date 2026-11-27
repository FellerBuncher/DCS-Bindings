"""Cut a hardware drawing out of a PDF the player owns (a manual or flight guide)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QRadioButton, QSpinBox,
                               QVBoxLayout, QWidget)

from .common import button, hint

RENDER_WIDTH = 3200


def render_page(document: QPdfDocument, number: int, width: int = RENDER_WIDTH) -> QImage:
    """Page ``number`` (0-based) on white paper."""
    size = document.pagePointSize(number)
    if size.isEmpty():
        return QImage()
    rendered = document.render(number, QSize(width, int(width * size.height() / size.width())))
    paper = QImage(rendered.size(), QImage.Format_RGB32)
    paper.fill(QColor("white"))
    painter = QPainter(paper)
    painter.drawImage(0, 0, rendered)
    painter.end()
    return paper


class _Sheet(QWidget):
    """Shows the page; dragging selects the crop area or erases."""

    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.crop = QRectF()                 # image pixels
        self.erasing = False
        self.history: list[QImage] = []
        self._start: QPointF | None = None
        self._band = QRectF()
        self.setMinimumSize(760, 480)

    def set_image(self, image: QImage):
        self.image, self.crop, self.history = image, QRectF(), []
        self.update()

    def _area(self) -> QRectF:
        if self.image.isNull():
            return QRectF()
        size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())

    def _to_image(self, point: QPointF) -> QPointF:
        area = self._area()
        scale = self.image.width() / area.width()
        return QPointF(min(max(point.x() - area.x(), 0), area.width()) * scale,
                       min(max(point.y() - area.y(), 0), area.height()) * scale)

    def _to_widget(self, rect: QRectF) -> QRectF:
        area = self._area()
        scale = area.width() / self.image.width()
        return QRectF(area.x() + rect.x() * scale, area.y() + rect.y() * scale,
                      rect.width() * scale, rect.height() * scale)

    def paintEvent(self, event):
        if self.image.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(self._area(), self.image)
        for rect, colour in ((self.crop, "#1d8a4c"), (self._band, "#c8461e")):
            if not rect.isEmpty():
                painter.setPen(QPen(QColor(colour), 2, Qt.DashLine))
                painter.drawRect(self._to_widget(rect))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.image.isNull():
            self._start = self._to_image(event.position())

    def mouseMoveEvent(self, event):
        if self._start is not None:
            self._band = QRectF(self._start, self._to_image(event.position())).normalized()
            self.update()

    def mouseReleaseEvent(self, event):
        if self._start is None:
            return
        rect = QRectF(self._start, self._to_image(event.position())).normalized()
        self._start, self._band = None, QRectF()
        if rect.width() > 4 and rect.height() > 4:
            if self.erasing:
                self.history.append(self.image.copy())
                del self.history[:-20]
                painter = QPainter(self.image)
                painter.fillRect(rect, QColor("white"))
                painter.end()
            else:
                self.crop = rect
        self.update()

    def undo(self):
        if self.history:
            self.image = self.history.pop()
            self.update()


class PdfImportDialog(QDialog):
    def __init__(self, parent, path: Path):
        super().__init__(parent)
        self.setWindowTitle(f"Drawing from {path.name}")
        self.resize(1100, 760)
        self.document = QPdfDocument(self)
        error = self.document.load(str(path))

        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "Choose the page, drag a frame around the drawing, then switch to Erase and drag over "
            "any printed labels you do not want. The drawing stays on this PC; it belongs to its "
            "author, so keep it for your own use."))
        row = QHBoxLayout()
        row.addWidget(hint("Page"))
        self.page = QSpinBox()
        self.page.setRange(1, max(1, self.document.pageCount()))
        row.addWidget(self.page)
        select = QRadioButton("Select drawing")
        select.setChecked(True)
        erase = QRadioButton("Erase")
        row.addWidget(select)
        row.addWidget(erase)
        self.sheet = _Sheet()
        row.addWidget(button("Undo erase", self.sheet.undo))
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(self.sheet, 1)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        erase.toggled.connect(lambda on: setattr(self.sheet, "erasing", on))
        self.page.valueChanged.connect(self._show)
        if error != QPdfDocument.Error.None_:
            layout.insertWidget(1, hint("This PDF could not be opened (damaged or "
                                        "password protected).", "warning"))
            box.button(QDialogButtonBox.Ok).setEnabled(False)
        else:
            self._show(1)

    def _show(self, number: int):
        self.sheet.set_image(render_page(self.document, number - 1))

    def result_image(self) -> QImage:
        """The framed part of the page, or the whole page."""
        crop = self.sheet.crop
        return self.sheet.image if crop.isEmpty() else self.sheet.image.copy(crop.toAlignedRect())
