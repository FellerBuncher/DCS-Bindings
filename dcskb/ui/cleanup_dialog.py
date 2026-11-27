"""Choose old controller IDs to move out of DCS, or bring them back."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QMessageBox,
                               QTreeWidgetItem, QVBoxLayout)

from ..core import cleanup, detect
from .common import button, hint, tree


class CleanupDialog(QDialog):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window
        self.installation = window.service.current_installation()
        self.changed = False
        self.setWindowTitle("Clean up old controllers")
        self.resize(940, 520)

        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "These controller IDs are not plugged in but still have binding files in DCS. Ticked "
            "ones are moved (not deleted) to a backup folder next to your DCS settings, and can be "
            "restored here. Plug in everything you still use first, and close DCS."))
        self.table = tree(["Remove", "Controller", "Last changed", "Files",
                           "Aircraft that only this ID covers"], 4)
        layout.addWidget(self.table, 1)
        self.transfer = QCheckBox("First copy those aircraft's bindings to the plugged-in "
                                  "controller of the same name")
        self.transfer.setChecked(True)
        layout.addWidget(self.transfer)
        self.note = hint("", "warning")
        layout.addWidget(self.note)

        row = QHBoxLayout()
        self.history = QComboBox()
        self.history.setMinimumWidth(220)
        row.addWidget(self.history)
        self.restore_button = button("Restore this cleanup", self._restore)
        row.addWidget(self.restore_button)
        row.addStretch()
        self.clean_button = button("Move ticked to backup", self._clean, primary=True)
        row.addWidget(self.clean_button)
        row.addWidget(button("Close", self.accept))
        layout.addLayout(row)
        self.refresh()

    def refresh(self):
        connected = detect.connected_devices(self.installation)
        self.candidates = cleanup.inventory(self.installation, connected)
        self.table.clear()
        for candidate in self.candidates:
            device = candidate.device
            when = datetime.fromtimestamp(device.last_used).strftime("%Y-%m-%d") \
                if device.last_used else "?"
            only = ", ".join(candidate.aircraft_only_here)
            if not candidate.successor:
                only = "(no plugged-in controller of this name)"
            kind = "old ID" if device.stale else "not plugged in"
            item = QTreeWidgetItem(self.table, [
                "", f"{' '.join(device.name.split())}  [{device.short_guid}]  - {kind}",
                when, str(len(candidate.files)), only or "none"])
            item.setToolTip(4, only)
            # Only IDs superseded by another are proposed; an unplugged device may return.
            item.setCheckState(0, Qt.Checked if device.stale else Qt.Unchecked)

        self.history.clear()
        for folder in cleanup.backups(self.installation):
            self.history.addItem(folder.name, folder)
        self.restore_button.setEnabled(self.history.count() > 0)
        self.history.setEnabled(self.history.count() > 0)
        self.clean_button.setEnabled(bool(self.candidates))
        if connected is None:
            self.note.setText("It cannot be determined what is plugged in, so nothing is listed.")
        elif not self.candidates:
            self.note.setText("No old controllers found.")
        else:
            self.note.setText("")

    def selected(self) -> list:
        return [c for index, c in enumerate(self.candidates)
                if self.table.topLevelItem(index).checkState(0) == Qt.Checked]

    def _dcs_closed(self) -> bool:
        if cleanup.dcs_running():
            QMessageBox.warning(self, "DCS is running",
                                "Close DCS first: it rewrites its controls when it exits.")
            return False
        return True

    def _clean(self):
        chosen = self.selected()
        if not chosen:
            self.note.setText("Tick at least one controller.")
            return
        if not self._dcs_closed():
            return
        files = sum(len(c.files) for c in chosen)
        copies = sum(len(c.only_here) for c in chosen if c.successor) \
            if self.transfer.isChecked() else 0
        lost = sum(len(c.only_here) if c.successor else len(c.files) for c in chosen) - copies
        names = "\n".join(f"  {' '.join(c.device.name.split())} [{c.device.short_guid}]"
                          for c in chosen)
        message = (f"Move {files} binding file(s) of these controllers to a backup?\n\n{names}\n\n"
                   f"{copies} file(s) will first be copied to the plugged-in controller.")
        if lost > 0:
            message += (f"\n{lost} file(s) have no plugged-in replacement: those bindings will "
                        f"exist only in the backup until you restore them.")
        if QMessageBox.question(self, "Clean up", message) != QMessageBox.Yes:
            return
        try:
            folder, report = cleanup.clean(self.installation, chosen, self.transfer.isChecked())
        except OSError as exc:
            self.window.warn(f"Nothing was changed: {exc}")
            return
        self._finish(report, f"{len(report['moved'])} file(s) moved to {folder}, "
                             f"{len(report['copied'])} copied.")

    def _restore(self):
        folder = self.history.currentData()
        if not folder or not self._dcs_closed():
            return
        if QMessageBox.question(self, "Restore", f"Put the files of cleanup {folder.name} "
                                                 f"back into DCS?") != QMessageBox.Yes:
            return
        try:
            report = cleanup.restore(self.installation, folder)
        except (OSError, ValueError) as exc:
            self.window.warn(f"Could not restore: {exc}")
            return
        self._finish(report, f"{len(report['restored'])} file(s) restored.")

    def _finish(self, report: dict, summary: str):
        self.changed = True
        for kind, entries in report.items():
            for entry in entries:
                self.window.log(f"{kind}: {entry}")
        self.refresh()
        extra = report.get("notes", []) + report.get("kept", []) + report.get("failed", [])
        self.note.setText("\n".join([summary, *extra[:6]]))
        self.window.status(summary)
