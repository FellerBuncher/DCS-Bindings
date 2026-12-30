"""Shared widgets and the background worker."""
from __future__ import annotations

import traceback

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QHeaderView, QLabel, QPushButton, QTreeWidget, QVBoxLayout, QWidget


class _Signals(QObject):
    log = Signal(str)
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)


class Task(QRunnable):
    """Run ``function(log, progress)`` off the UI thread."""

    def __init__(self, function):
        super().__init__()
        self.function = function
        self.signals = _Signals()

    def run(self):
        try:
            result = self.function(self.signals.log.emit, self.signals.progress.emit)
        except Exception as exc:
            self.signals.log.emit(traceback.format_exc())
            self.signals.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.signals.done.emit(result)


class Page(QWidget):
    """Base wizard page: title, plain-language explanation, content."""
    title = ""
    explanation = ""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.service = window.service
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(22, 18, 22, 12)
        self.body.setSpacing(10)
        heading = QLabel(self.title)
        heading.setObjectName("pageTitle")
        self.body.addWidget(heading)
        self.intro = hint(self.explanation)
        self.body.addWidget(self.intro)

    def enter(self) -> None:
        """Refresh from the model each time the page is shown."""

    def ready(self) -> str:
        """Empty when the user may continue, otherwise why not."""
        return ""


def hint(text: str, name: str = "hint") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def button(text: str, handler, primary: bool = False) -> QPushButton:
    widget = QPushButton(text)
    if primary:
        widget.setObjectName("primary")
    widget.clicked.connect(lambda _=False: handler())
    return widget


def tree(headers: list[str], stretch: int = 0) -> QTreeWidget:
    widget = QTreeWidget()
    widget.setHeaderLabels(headers)
    widget.setRootIsDecorated(False)
    header = widget.header()
    header.setStretchLastSection(False)
    for column in range(len(headers)):
        header.setSectionResizeMode(column, QHeaderView.Stretch if column == stretch
                                    else QHeaderView.ResizeToContents)
    return widget


def fix_column(widget: QTreeWidget, column: int, width: int) -> None:
    """Columns holding dropdowns need an explicit width."""
    widget.header().setSectionResizeMode(column, QHeaderView.Interactive)
    widget.setColumnWidth(column, width)


def pixmap(image: Image.Image) -> QPixmap:
    rgba = image.convert("RGBA")
    data = rgba.tobytes("raw", "RGBA")
    return QPixmap.fromImage(QImage(data, rgba.width, rgba.height, rgba.width * 4,
                                    QImage.Format_RGBA8888).copy())


class ScaledImage(QLabel):
    """Label that keeps a pixmap fitted to its size."""

    def __init__(self, placeholder: str = ""):
        super().__init__(placeholder)
        self.placeholder = placeholder
        self.source: QPixmap | None = None
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(240, 240)
        self.setWordWrap(True)

    def show_pixmap(self, source: QPixmap | None, placeholder: str | None = None):
        self.source = source
        if source is None or source.isNull():
            self.source = None
            self.setText(placeholder or self.placeholder)
        else:
            self._fit()

    def _fit(self):
        if self.source:
            self.setPixmap(self.source.scaled(self.size(), Qt.KeepAspectRatio,
                                              Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()
