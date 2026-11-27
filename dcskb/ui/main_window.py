"""Window chrome: header, step list, pages, progress, log and navigation."""
from __future__ import annotations

import ctypes
import sys
import traceback
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..core.service import KneeboardService
from .common import Task, button
from .pages_output import GeneratePage, GripPage, ImagePage, InstallPage, OwnedGripsPage
from .pages_setup import DetectionPage, HardwarePage, ModulePage, WelcomePage
from .theme import stylesheet

DATA = Path(__file__).resolve().parent.parent / "data"
PAGES = [WelcomePage, DetectionPage, HardwarePage, ModulePage, OwnedGripsPage, GripPage, ImagePage,
         GeneratePage, InstallPage]


class MainWindow(QMainWindow):
    def __init__(self, service: KneeboardService | None = None):
        super().__init__()
        self.service = service or KneeboardService()
        self.generated: list = []
        self.busy = False
        self._task = None
        self.index = 0
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(QIcon(str(DATA / "app.ico")))
        self.resize(1180, 820)

        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setCentralWidget(root)
        outer.addWidget(self._header())

        middle = QHBoxLayout()
        middle.setSpacing(0)
        outer.addLayout(middle, 1)
        self.steps = QListWidget()
        self.steps.setObjectName("steps")
        self.steps.setFixedWidth(220)
        self.steps.setFocusPolicy(Qt.NoFocus)
        middle.addWidget(self.steps)
        self.stack = QStackedWidget()
        middle.addWidget(self.stack, 1)
        self.pages = [cls(self) for cls in PAGES]
        for number, page in enumerate(self.pages, 1):
            self.steps.addItem(f"{number}   {page.title}")
            self.stack.addWidget(page)
        self.steps.currentRowChanged.connect(self.go_to)
        outer.addWidget(self._footer())

        self.apply_theme()
        self.set_logo(self.service.config["logo"], save=False)
        self.steps.setCurrentRow(0)

    # -- layout --------------------------------------------------------------
    def _header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("header")
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 8, 16, 8)
        self.logo = QLabel()
        row.addWidget(self.logo)
        title = QLabel("DCS KNEEBOARD GENERATOR")
        title.setObjectName("appTitle")
        row.addWidget(title)
        row.addStretch()
        self.theme_button = button("", self.toggle_theme)
        row.addWidget(self.theme_button)
        return header

    def _footer(self) -> QWidget:
        footer = QFrame()
        footer.setObjectName("footer")
        column = QVBoxLayout(footer)
        column.setContentsMargins(16, 8, 16, 10)
        top = QHBoxLayout()
        self.status_label = QLabel("Ready.")
        self.status_label.setObjectName("status")
        self.status_label.setWordWrap(True)
        top.addWidget(self.status_label, 1)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(240)
        self.progress.hide()
        top.addWidget(self.progress)
        self.log_button = button("Show log", self.toggle_log)
        self.back_button = button("Back", lambda: self.steps.setCurrentRow(self.index - 1))
        self.next_button = button("Next", lambda: self.steps.setCurrentRow(self.index + 1), primary=True)
        for widget in (self.log_button, self.back_button, self.next_button):
            top.addWidget(widget)
        column.addLayout(top)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        self.log_view.setFixedHeight(150)
        self.log_view.hide()
        column.addWidget(self.log_view)
        return footer

    # -- navigation ----------------------------------------------------------
    def go_to(self, row: int):
        if row < 0 or row >= len(self.pages):
            return
        if self.busy:
            row = self.index
        # Moving forward requires every earlier step to be satisfied.
        for number in range(self.index, row):
            try:
                if number != self.index:
                    self.pages[number].enter()
                reason = self.pages[number].ready()
            except Exception as exc:
                self.log(traceback.format_exc())
                reason = f"This step could not be prepared: {exc}"
            if reason:
                self._show_page(number)
                self.status(reason)
                return
        self._show_page(row)

    def _show_page(self, row: int):
        self.index = row
        self.steps.blockSignals(True)
        self.steps.setCurrentRow(row)
        self.steps.blockSignals(False)
        self.stack.setCurrentIndex(row)
        self.back_button.setEnabled(row > 0 and not self.busy)
        self.next_button.setEnabled(row < len(self.pages) - 1 and not self.busy)
        try:
            self.pages[row].enter()
        except Exception as exc:
            self.log(traceback.format_exc())
            self.warn(f"This step could not be shown: {exc}\nYou can go back and try again.")

    # -- shared state ----------------------------------------------------------
    def invalidate(self):
        """A choice that affects page content changed: pages must be regenerated."""
        self.generated = []

    def module_state(self, module) -> dict:
        state = self.service.config["modules"].get(module.folder, {})
        return {"selected": bool(state.get("selected", False)),
                "install": bool(state.get("install", False))}

    def set_module_state(self, module, **changes):
        state = {**self.module_state(module), **changes}
        self.service.config["modules"][module.folder] = state
        self.service.config.save()
        if "selected" in changes:
            self.generated = []

    def selected_modules(self) -> list:
        if not self.service.scan:
            return []
        return [m for m in self.service.scan.modules if self.module_state(m)["selected"]]

    # -- feedback ------------------------------------------------------------
    def log(self, message: str):
        self.log_view.appendPlainText(f"{datetime.now():%H:%M:%S}  {message.rstrip()}")

    def status(self, message: str):
        self.status_label.setText(message)
        self.log(message)

    def warn(self, message: str):
        self.log(message)
        QMessageBox.warning(self, APP_NAME, message)

    def toggle_log(self):
        visible = not self.log_view.isVisible()
        self.log_view.setVisible(visible)
        self.log_button.setText("Hide log" if visible else "Show log")

    def run_task(self, title: str, function, on_done):
        if self.busy:
            return
        self._set_busy(True)
        self.status(f"{title}…")
        self.progress.setRange(0, 0)
        self.progress.show()
        task = Task(function)
        task.setAutoDelete(False)
        self._task = task

        def progress(done, total):
            self.progress.setRange(0, max(total, 1))
            self.progress.setValue(done)

        def done(result):
            self._set_busy(False)
            self.status(f"{title} finished.")
            try:
                on_done(result)
            except Exception as exc:
                self.log(traceback.format_exc())
                self.warn(str(exc))

        def failed(message):
            self._set_busy(False)
            self.status(f"{title} failed.")
            self.warn(f"{title} failed: {message}\n\nSee the log for details. You can correct the "
                      f"problem and try again.")

        # Queued delivery keeps all widget updates on the UI thread.
        task.signals.log.connect(self.log, Qt.QueuedConnection)
        task.signals.progress.connect(progress, Qt.QueuedConnection)
        task.signals.done.connect(done, Qt.QueuedConnection)
        task.signals.failed.connect(failed, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    def _set_busy(self, busy: bool):
        self.busy = busy
        self.stack.setEnabled(not busy)
        self.steps.setEnabled(not busy)
        self.back_button.setEnabled(not busy and self.index > 0)
        self.next_button.setEnabled(not busy and self.index < len(self.pages) - 1)
        if not busy:
            self.progress.hide()

    # -- appearance ------------------------------------------------------------
    def apply_theme(self):
        theme = self.service.config["theme"]
        self.setStyleSheet(stylesheet(theme))
        self.theme_button.setText("Light mode" if theme == "dark" else "Dark mode")

    def toggle_theme(self):
        self.service.config["theme"] = "light" if self.service.config["theme"] == "dark" else "dark"
        self.service.config.save()
        self.apply_theme()

    def choose_logo(self):
        name, _ = QFileDialog.getOpenFileName(self, "Header logo", "",
                                              "Images (*.png *.jpg *.jpeg *.webp)")
        if name:
            self.set_logo(name)

    def set_logo(self, path: str, save: bool = True):
        image = QPixmap(path) if path and Path(path).is_file() else QPixmap()
        if path and image.isNull():
            self.log(f"Logo could not be loaded: {path}")
        if image.isNull():                  # the application's own badge
            image = QPixmap(str(DATA / "logo.png"))
        self.logo.setPixmap(image.scaled(220, 52, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        if save:
            self.service.config["logo"] = path
            self.service.config.save()

    def closeEvent(self, event):
        if self.busy:
            self.status("Please wait for the current operation to finish before closing.")
            event.ignore()
            return
        try:
            self.service.config.save()
        except OSError as exc:
            self.log(f"Settings could not be saved: {exc}")
        event.accept()


def run() -> int:
    if sys.platform == "win32":     # own taskbar icon when started through Python
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DCSKneeboardGenerator")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(str(DATA / "app.ico")))
    window = MainWindow()

    def excepthook(kind, value, trace):
        window.log("".join(traceback.format_exception(kind, value, trace)))
        window.status(f"Unexpected error: {value}. The application is still running; see the log.")

    sys.excepthook = excepthook
    window.show()
    return app.exec()
