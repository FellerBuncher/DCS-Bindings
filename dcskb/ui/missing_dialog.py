"""Advise per aircraft which functions have no control yet; the player may wave them off."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QTreeWidgetItem, QVBoxLayout)

from ..core import missing
from .common import button, hint, tree
from .theme import colour

NAMES_SHOWN = 12


class MissingDialog(QDialog):
    def __init__(self, parent, window, module=None):
        super().__init__(parent)
        self.window = window
        self.service = window.service
        self.setWindowTitle("Missing functions")
        self.resize(1000, 640)
        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "Functions the aircraft has in DCS that are on none of your controllers. It is advice: "
            "keyboard and mouse are not looked at, so mark what you do that way as not needed. Bind "
            "the rest in DCS under Options > Controls, using the names listed under each entry, and "
            "press 'Read again'."))
        row = QHBoxLayout()
        self.aircraft = QComboBox()
        self._fill(module.name if module is not None else "")
        self.aircraft.currentIndexChanged.connect(lambda _: self.refresh())
        row.addWidget(self.aircraft)
        self.switches = QCheckBox("Also show other stick, throttle and collective switches")
        self.switches.toggled.connect(lambda _: self.refresh())
        row.addWidget(self.switches)
        self.hidden = QCheckBox("Show those marked as not needed")
        self.hidden.toggled.connect(lambda _: self.refresh())
        row.addWidget(self.hidden)
        row.addStretch()
        layout.addLayout(row)
        self.table = tree(["Missing function"])
        self.table.setRootIsDecorated(True)
        self.table.setWordWrap(True)
        self.table.currentItemChanged.connect(lambda *_: self._selection())
        layout.addWidget(self.table, 1)
        self.note = hint("")
        layout.addWidget(self.note)
        row = QHBoxLayout()
        self.mark = button("Mark as not needed", self._mark)
        row.addWidget(self.mark)
        row.addWidget(button("Read again", self._reread))
        row.addWidget(button("Save as text…", self._save))
        row.addStretch()
        row.addWidget(button("Close", self.accept, primary=True))
        layout.addLayout(row)
        self.refresh()

    def _fill(self, wanted: str):
        self.aircraft.clear()
        self.aircraft.addItem("All aircraft", None)
        for entry in self.service.scan.modules:
            self.aircraft.addItem(entry.name, entry)
        self.aircraft.setCurrentIndex(max(0, self.aircraft.findText(wanted)))

    def _modules(self):
        module = self.aircraft.currentData()
        return [module] if module else None

    def refresh(self):
        self.window.refresh_axes()
        self.shown = [m for m in self.service.missing_functions(self._modules())
                      if (m.kind == "basic" or self.switches.isChecked())
                      and (not m.unneeded or self.hidden.isChecked())]
        theme = self.service.config["theme"]
        self.table.clear()
        groups: dict[str, list] = {}
        for index, entry in enumerate(self.shown):
            groups.setdefault(entry.aircraft, []).append(index)
        for aircraft, indexes in sorted(groups.items(), key=lambda g: g[0].lower()):
            top = QTreeWidgetItem(self.table, [f"{aircraft}  ({len(indexes)})"])
            for index in indexes:
                entry = self.shown[index]
                text = f"{missing.KINDS[entry.kind]}:  {entry.subject}"
                if entry.unneeded:
                    text += "   (not needed)"
                item = QTreeWidgetItem(top, [text])
                if entry.important:
                    item.setForeground(0, QColor(colour(theme, "warn")))
                details = [f"In DCS: {name}" for name in entry.names[:NAMES_SHOWN]]
                if len(entry.names) > NAMES_SHOWN:
                    details.append(f"… and {len(entry.names) - NAMES_SHOWN} more like these")
                details += [f"Already mapped: {name}" for name in entry.mapped]
                for detail in details:
                    QTreeWidgetItem(item, [detail]).setData(0, Qt.UserRole, index)
                item.setData(0, Qt.UserRole, index)
            top.setExpanded(len(groups) == 1 or len(self.shown) <= 40)
        text = f"{len(self.shown)} listed." if self.shown else "Nothing to advise."
        if unknown := self.service.without_function_list(self._modules()):
            text += (" No advice possible, because DCS's own list of functions could not be read "
                     "(is the DCS program folder set, with default bindings included, on the DCS "
                     "Detection step?): " + ", ".join(unknown) + ".")
        self.note.setText(text)
        self._selection()

    def _selected(self):
        item = self.table.currentItem()
        index = item.data(0, Qt.UserRole) if item else None
        return self.shown[index] if index is not None else None

    def _selection(self):
        entry = self._selected()
        self.mark.setEnabled(entry is not None)
        self.mark.setText("Needed after all" if entry and entry.unneeded else "Mark as not needed")

    def _mark(self):
        entry = self._selected()
        if entry:
            self.service.set_unneeded(entry, not entry.unneeded)
            self.refresh()

    def _reread(self):
        self.window.rescan(self._reload)

    def _reload(self):
        self.aircraft.blockSignals(True)
        self._fill(self.aircraft.currentText())
        self.aircraft.blockSignals(False)
        self.refresh()

    def _save(self):
        name, _ = QFileDialog.getSaveFileName(
            self, "Save list", str(Path.home() / "Documents" / "DCS missing functions.txt"),
            "Text (*.txt)")
        if not name:
            return
        try:
            Path(name).write_text(missing.report_text(self.shown), encoding="utf-8")
        except OSError as exc:
            self.window.warn(f"Could not save: {exc}")
            return
        self.window.status(f"Saved {name}")
