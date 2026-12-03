"""Back up DCS's controls and put an earlier backup back."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit,
                               QMessageBox, QTreeWidgetItem, QVBoxLayout)

from ..core import backup, cleanup
from .common import button, hint, tree


def _summary(difference: backup.Difference) -> str:
    if difference.identical:
        return "same as now"
    parts = [f"{len(found)} {what}" for found, what in
             ((difference.changed, "changed since"), (difference.missing, "deleted since"),
              (difference.added, "new since")) if found]
    return ", ".join(parts)


class BackupDialog(QDialog):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window
        self.service = window.service
        self.changed = False                 # something was restored: read the bindings again
        self.others: list[backup.Backup] = []        # opened from elsewhere
        self.setWindowTitle("Back up / restore bindings")
        self.resize(980, 640)

        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "A backup holds everything in DCS's controls folder (Config\\Input): every aircraft, "
            "every controller, modifiers and axis settings."))
        self.where = hint("")
        layout.addWidget(self.where)
        row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("optional note, e.g. 'before moving the MFDs'")
        row.addWidget(self.name, 1)
        row.addWidget(button("Back up now", self._create, primary=True))
        layout.addLayout(row)

        self.list = tree(["Made", "Aircraft", "Files", "Note"], 3)
        self.list.currentItemChanged.connect(lambda *_: self._show())
        layout.addWidget(self.list, 2)
        row = QHBoxLayout()
        row.addWidget(button("Open another backup file…", self._open_file))
        row.addWidget(button("Change backup folder…", self._choose_folder))
        row.addWidget(button("Show folder", self._show_folder))
        row.addStretch()
        layout.addLayout(row)

        layout.addWidget(hint("Restore from the selected backup. Tick the aircraft to put back:"))
        self.aircraft = tree(["Aircraft", "Compared with now"], 1)
        layout.addWidget(self.aircraft, 3)
        self.remove = QCheckBox("Also remove binding files that were made after this backup")
        self.remove.setToolTip("For an exact return to that moment. They stay in the automatic "
                               "backup made just before restoring.")
        self.remove.toggled.connect(lambda _: self._show())
        layout.addWidget(self.remove)
        self.note = hint("", "warning")
        layout.addWidget(self.note)
        row = QHBoxLayout()
        row.addWidget(button("Tick all", lambda: self._tick(True)))
        row.addWidget(button("Tick none", lambda: self._tick(False)))
        row.addStretch()
        self.restore_button = button("Restore ticked aircraft", self._restore, primary=True)
        row.addWidget(self.restore_button)
        row.addWidget(button("Close", self.accept))
        layout.addLayout(row)
        self.refresh()

    # -- the list of backups -----------------------------------------------------
    def refresh(self, select: Path | None = None):
        installation = self.service.current_installation()
        self.where.setText(
            f"DCS controls: {installation.input_dir if installation else 'no DCS found'}\n"
            f"Backups: {self.service.config.backup_dir}")
        found = self.service.backups()
        known = {b.path for b in found}
        self.entries = found + [b for b in self.others if b.path not in known]
        self.list.blockSignals(True)
        self.list.clear()
        for index, entry in enumerate(self.entries):
            item = QTreeWidgetItem(self.list, [entry.created, str(len(entry.aircraft)),
                                               str(len(entry.files)), entry.note])
            item.setData(0, Qt.UserRole, index)
            item.setToolTip(0, str(entry.path))
            if entry.path == select:
                self.list.setCurrentItem(item)
        if not self.list.currentItem() and self.entries:
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self.list.blockSignals(False)
        self._show()

    def _selected(self) -> backup.Backup | None:
        item = self.list.currentItem()
        return self.entries[item.data(0, Qt.UserRole)] if item else None

    def _show(self):
        entry, installation = self._selected(), self.service.current_installation()
        ticked = {self.aircraft.topLevelItem(i).data(0, Qt.UserRole):
                  self.aircraft.topLevelItem(i).checkState(0) == Qt.Checked
                  for i in range(self.aircraft.topLevelItemCount())
                  if not self.aircraft.topLevelItem(i).isDisabled()}    # the player's choices
        same_backup = entry is not None and getattr(self, "_shown", None) == entry.path
        self._shown = entry.path if entry else None
        self.aircraft.clear()
        self.restore_button.setEnabled(False)
        if not entry or not installation:
            self.note.setText("" if installation else "No DCS installation was found.")
            return
        try:
            differences = backup.compare(installation, entry)
        except OSError as exc:
            self.note.setText(f"Could not compare: {exc}")
            return
        for difference in differences:
            item = QTreeWidgetItem(self.aircraft, [difference.name, _summary(difference)])
            item.setData(0, Qt.UserRole, difference.folder)
            # Something to put back, or (if asked for) something to take away.
            useful = bool(difference.changed or difference.missing
                          or (self.remove.isChecked() and difference.added))
            checked = ticked.get(difference.folder, useful) if same_backup else useful
            item.setCheckState(0, Qt.Checked if checked and useful else Qt.Unchecked)
            item.setDisabled(not useful)
        self.differences = differences
        usable = any(not self.aircraft.topLevelItem(i).isDisabled()
                     for i in range(self.aircraft.topLevelItemCount()))
        self.restore_button.setEnabled(usable)
        notes = []
        if entry.installation and entry.installation != installation.label:
            notes.append(f"This backup was made from '{entry.installation}', you are looking at "
                         f"'{installation.label}'.")
        if not usable:
            notes.append("Nothing to restore: your bindings are as they were in this backup.")
        self.note.setText("\n".join(notes))

    def _tick(self, on: bool):
        for index in range(self.aircraft.topLevelItemCount()):
            item = self.aircraft.topLevelItem(index)
            if not item.isDisabled():
                item.setCheckState(0, Qt.Checked if on else Qt.Unchecked)

    # -- actions -------------------------------------------------------------------
    def _create(self):
        try:
            made = self.service.back_up(self.name.text())
        except (OSError, ValueError) as exc:
            self.window.warn(f"No backup was made: {exc}")
            return
        self.name.clear()
        self.refresh(made.path)
        self.window.status(f"Backed up {len(made.files)} files to {made.path}")
        self.note.setText(f"Backup made: {made.path.name} ({len(made.files)} files).")

    def _open_file(self):
        name, _ = QFileDialog.getOpenFileName(self, "Open backup", str(self.service.config.backup_dir),
                                              "Bindings backup (*.zip)")
        if not name:
            return
        try:
            entry = backup.read(Path(name))
        except ValueError as exc:
            self.window.warn(f"{Path(name).name}: {exc}")
            return
        self.others.append(entry)
        self.refresh(entry.path)

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Folder for backups",
                                                  str(self.service.config.backup_dir))
        if folder:
            self.service.config["backup_dir"] = str(Path(folder))
            self.service.config.save()
            self.refresh()

    def _show_folder(self):
        folder = self.service.config.backup_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.window.warn(str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _restore(self):
        entry = self._selected()
        folders = {self.aircraft.topLevelItem(i).data(0, Qt.UserRole)
                   for i in range(self.aircraft.topLevelItemCount())
                   if self.aircraft.topLevelItem(i).checkState(0) == Qt.Checked}
        if not entry or not folders:
            self.note.setText("Tick at least one aircraft.")
            return
        if cleanup.dcs_running():
            QMessageBox.warning(self, "DCS is running",
                                "Close DCS first: it rewrites its controls when it exits.")
            return
        chosen = [d for d in self.differences if d.folder in folders]
        written = sum(len(d.changed) + len(d.missing) for d in chosen)
        removed = sum(len(d.added) for d in chosen) if self.remove.isChecked() else 0
        names = ", ".join(d.name for d in chosen[:8]) + ("…" if len(chosen) > 8 else "")
        question = (f"Restore {len(chosen)} aircraft from the backup of {entry.created}?\n\n"
                    f"{names}\n\n{written} file(s) will be put back"
                    + (f" and {removed} newer file(s) removed" if removed else "")
                    + ". Your present bindings are backed up automatically first.")
        if QMessageBox.question(self, "Restore bindings", question) != QMessageBox.Yes:
            return
        try:
            previous, report = self.service.restore_backup(entry, folders, self.remove.isChecked())
        except (OSError, ValueError) as exc:
            self.window.warn(f"Nothing was restored: {exc}")
            return
        self.changed = True
        for kind, entries in report.items():
            for line in entries:
                self.window.log(f"{kind}: {line}")
        self.refresh(entry.path)
        summary = f"{len(report['restored'])} file(s) restored, {len(report['removed'])} removed."
        if previous:
            summary += f" The state before is saved as '{previous.path.name}'."
        if report["failed"]:
            summary += f" {len(report['failed'])} FAILED: " + "; ".join(report["failed"][:3])
        self.note.setText(summary)
        self.window.status(summary)
