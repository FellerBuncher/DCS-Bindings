"""Which DCS button does each grip switch send on this base?"""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHeaderView, QHBoxLayout,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..core.naming import key_label
from .common import button, hint

CHOICES = [f"JOY_BTN{n}" for n in range(1, 129)] + \
          [f"JOY_BTN_POV{p}_{d}" for p in (1, 2) for d in "URDL"]


class GripNumbersDialog(QDialog):
    def __init__(self, parent, service, profile):
        super().__init__(parent)
        self.service, self.profile = service, profile
        self.setWindowTitle(f"{profile.grip.name} on {profile.component.full_name}")
        self.resize(760, 680)
        names, _ = service.grip_reference(profile.grip)
        current = service.grip_numbers(profile)

        layout = QVBoxLayout(self)
        layout.addWidget(hint(
            "A grip's switches can send different button numbers on each base. Set the number each "
            "switch sends here; names and callouts then follow the grip. Check the numbers on "
            "DCS's controls screen or in the base's own software: press a switch and watch what "
            "lights up."))
        self.table = QTableWidget(len(names), 3)
        self.table.setHorizontalHeaderLabels(["Grip switch", "Sends on this base", "From bindings"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(1, 180)
        self.table.setColumnWidth(2, 220)
        self.keys = list(names)
        self.combos: list[QComboBox] = []
        for row, key in enumerate(self.keys):
            self.table.setItem(row, 0, QTableWidgetItem(f"{names[key]}   ({key_label(key)})"))
            self.table.setItem(row, 2, QTableWidgetItem(""))
            combo = QComboBox()
            combo.addItem("Not sent", "")
            for choice in CHOICES:
                combo.addItem(key_label(choice), choice)
            target = (current or {}).get(key, key)
            combo.setCurrentIndex(max(0, combo.findData(target)))
            self.combos.append(combo)
            self.table.setCellWidget(row, 1, combo)
        layout.addWidget(self.table, 1)
        self.note = hint("Not confirmed yet: names are only used after you press Save."
                         if current is None else "")
        layout.addWidget(self.note)

        row = QHBoxLayout()
        row.addWidget(button("Suggest from my bindings", self._suggest))
        row.addStretch()
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        row.addWidget(box)
        layout.addLayout(row)

    def _suggest(self):
        found = self.service.suggest_grip_numbers(self.profile)
        changed = 0
        for row, key in enumerate(self.keys):
            if key not in found:
                self.table.item(row, 2).setText("")
                continue
            target, votes, total = found[key]
            self.table.item(row, 2).setText(f"{key_label(target)}  ({votes} of {total})")
            index = self.combos[row].findData(target)
            if index >= 0 and index != self.combos[row].currentIndex():
                self.combos[row].setCurrentIndex(index)
                changed += 1
        self.note.setText(
            f"{len(found)} switch(es) matched, {changed} changed. Check them before saving: a vote "
            f"is only as good as the bindings behind it." if found else
            "No function is bound on both this base and the grip's reference base.")

    def mapping(self) -> dict:
        """Only entries that differ from the reference numbering."""
        return {key: combo.currentData() for key, combo in zip(self.keys, self.combos)
                if combo.currentData() != key}
