"""Save the choices made in the app under a name, and go back to them."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QInputDialog, QMessageBox, QTreeWidgetItem,
                               QVBoxLayout)

from ..core import setups
from .common import button, hint, tree


class SetupsDialog(QDialog):
    def __init__(self, parent, service):
        super().__init__(parent)
        self.service = service
        self.loaded = ""                  # name of the setup that was loaded
        self.setWindowTitle("Saved setups")
        self.resize(640, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "A setup holds everything you chose here: aircraft, grips, positions, names, "
            "callouts, page layout and shared pages. The one used for your last generation is "
            "kept by itself. Your DCS bindings are saved with 'Back up / restore bindings'."))
        self.table = tree(["Setup", "Saved", ""])
        self.table.itemDoubleClicked.connect(lambda *_: self.load())
        self.table.currentItemChanged.connect(lambda *_: self._buttons())
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(button("Save current as…", self.save_as, primary=True))
        self.load_button = button("Load", self.load)
        self.delete_button = button("Delete", self.delete)
        row.addWidget(self.load_button)
        row.addWidget(self.delete_button)
        row.addStretch()
        row.addWidget(button("Close", self.accept))
        layout.addLayout(row)
        self._fill()

    def _fill(self, select: str = ""):
        self.table.clear()
        for setup in setups.listing(self.service.config):
            same = "same as now" if setups.is_current(self.service.config, setup.path) else ""
            item = QTreeWidgetItem(self.table, [setup.name, setup.saved.replace("T", "  "), same])
            item.setData(0, Qt.UserRole, setup)
            if setup.name == select or not self.table.currentItem():
                self.table.setCurrentItem(item)
        self._buttons()

    def _current(self) -> setups.Setup | None:
        item = self.table.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def _buttons(self):
        setup = self._current()
        self.load_button.setEnabled(setup is not None)
        self.delete_button.setEnabled(bool(setup) and not setup.automatic)

    def save_as(self):
        current = self._current()
        name, ok = QInputDialog.getText(self, "Save setup", "Name of this setup:",
                                        text="" if not current or current.automatic
                                        else current.name)
        name = " ".join(name.split())
        if not ok or not name:
            return
        if any(not s.automatic and s.name.lower() == name.lower()
               for s in setups.listing(self.service.config)) and QMessageBox.question(
                self, "Save setup", f"Replace the setup “{name}”?") != QMessageBox.Yes:
            return
        try:
            setups.save(self.service.config, name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save setup", f"Not saved: {exc}")
            return
        self._fill(name)

    def load(self):
        setup = self._current()
        if not setup:
            return
        if QMessageBox.question(
                self, "Load setup", f"Replace your present choices with “{setup.name}”? Save them "
                "first if you want to keep them.") != QMessageBox.Yes:
            return
        try:
            setups.apply(self.service.config, setup.path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Load setup", f"Not loaded: {exc}")
            return
        self.loaded = setup.name
        self.accept()

    def delete(self):
        setup = self._current()
        if setup and not setup.automatic and QMessageBox.question(
                self, "Delete setup", f"Delete “{setup.name}”?") == QMessageBox.Yes:
            setups.delete(self.service.config, setup.path)
            self._fill()
