"""List double bindings per aircraft and let the player mark the intended ones."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QTreeWidgetItem, QVBoxLayout)

from ..core import conflicts
from .common import button, hint, tree
from .theme import colour


class DoublesDialog(QDialog):
    def __init__(self, parent, window, module=None):
        super().__init__(parent)
        self.window = window
        self.service = window.service
        self.setWindowTitle("Double bindings")
        self.resize(1000, 640)
        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "Places where DCS does two things at once. Nothing is changed here: fix them in DCS "
            "under Options > Controls (select the cell, then Clear), or mark them as on purpose. "
            "Afterwards use 'Read again'."))
        row = QHBoxLayout()
        self.aircraft = QComboBox()
        self.aircraft.addItem("All aircraft", None)
        for entry in self.service.scan.modules:
            self.aircraft.addItem(entry.name, entry)
        if module is not None:
            self.aircraft.setCurrentIndex(max(0, self.aircraft.findText(module.name)))
        self.aircraft.currentIndexChanged.connect(lambda _: self.refresh())
        row.addWidget(self.aircraft)
        self.twice = QCheckBox("Also show one function on several buttons")
        self.twice.toggled.connect(lambda _: self.refresh())
        row.addWidget(self.twice)
        self.hidden = QCheckBox("Show those marked as on purpose")
        self.hidden.toggled.connect(lambda _: self.refresh())
        row.addWidget(self.hidden)
        row.addStretch()
        layout.addLayout(row)
        self.table = tree(["Double binding"])
        self.table.setRootIsDecorated(True)
        self.table.setWordWrap(True)
        self.table.currentItemChanged.connect(lambda *_: self._selection())
        layout.addWidget(self.table, 1)
        self.note = hint("")
        layout.addWidget(self.note)
        row = QHBoxLayout()
        self.mark = button("Mark as on purpose", self._mark)
        row.addWidget(self.mark)
        row.addWidget(button("Read again", self._reread))
        row.addWidget(button("Save as text…", self._save))
        row.addStretch()
        row.addWidget(button("Close", self.accept, primary=True))
        layout.addLayout(row)
        self.refresh()

    def _listed(self) -> list:
        module = self.aircraft.currentData()
        return [c for c in self.service.double_bindings([module] if module else None)
                if (c.kind != "twice" or self.twice.isChecked())
                and (not c.intended or self.hidden.isChecked())]

    def refresh(self):
        self.window.refresh_axes()
        self.shown = self._listed()
        theme = self.service.config["theme"]
        self.table.clear()
        groups: dict[str, list] = {}
        for index, conflict in enumerate(self.shown):
            groups.setdefault(conflict.aircraft, []).append(index)
        for aircraft, indexes in sorted(groups.items(), key=lambda g: g[0].lower()):
            top = QTreeWidgetItem(self.table, [f"{aircraft}  ({len(indexes)})"])
            for index in indexes:
                conflict = self.shown[index]
                text = f"{conflicts.KINDS[conflict.kind]}:  {conflict.subject}"
                if conflict.intended:
                    text += "   (on purpose)"
                item = QTreeWidgetItem(top, [text])
                item.setData(0, Qt.UserRole, index)
                if conflict.serious:
                    item.setForeground(0, QColor(colour(theme, "warn")))
                for detail in conflict.details:
                    QTreeWidgetItem(item, [detail]).setData(0, Qt.UserRole, index)
                item.setExpanded(len(self.shown) <= 40)
            top.setExpanded(True)
        unchecked = self.service.unchecked_controllers()
        text = f"{len(self.shown)} listed." if self.shown else "No double bindings found."
        if unchecked:
            text += " Not checked because they are unplugged: " + ", ".join(unchecked) + "."
        self.note.setText(text)
        self._selection()

    def _selected(self):
        item = self.table.currentItem()
        index = item.data(0, Qt.UserRole) if item else None
        return self.shown[index] if index is not None else None

    def _selection(self):
        conflict = self._selected()
        self.mark.setEnabled(conflict is not None)
        self.mark.setText("Not on purpose after all" if conflict and conflict.intended
                          else "Mark as on purpose")

    def _mark(self):
        conflict = self._selected()
        if conflict:
            self.service.set_intended(conflict, not conflict.intended)
            self.refresh()

    def _reread(self):
        self.window.rescan(self._reload)

    def _reload(self):
        wanted = self.aircraft.currentText()
        self.aircraft.blockSignals(True)
        self.aircraft.clear()
        self.aircraft.addItem("All aircraft", None)
        for entry in self.service.scan.modules:
            self.aircraft.addItem(entry.name, entry)
        self.aircraft.setCurrentIndex(max(0, self.aircraft.findText(wanted)))
        self.aircraft.blockSignals(False)
        self.refresh()

    def _save(self):
        name, _ = QFileDialog.getSaveFileName(
            self, "Save list", str(Path.home() / "Documents" / "DCS double bindings.txt"),
            "Text (*.txt)")
        if not name:
            return
        try:
            Path(name).write_text(conflicts.report_text(self.shown), encoding="utf-8")
        except OSError as exc:
            self.window.warn(f"Could not save: {exc}")
            return
        self.window.status(f"Saved {name}")
