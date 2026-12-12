"""Choose which controllers share kneeboard pages, edit what is printed, and see the result.

The dialog changes the settings in memory so that the preview is exactly what generation will
produce; Cancel puts them back, Save writes them.
"""
from __future__ import annotations

import copy
import json

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ..core import combined
from ..core.naming import key_label, key_sort
from ..core.render import render_pages
from .common import ScaledImage, button, hint, pixmap

GROUPS = 6
SETTINGS = ("page_groups", "page_drawing", "page_edits")


def group_name(index: int) -> str:
    return f"Shared page {chr(ord('A') + index)}"


class CombineDialog(QDialog):
    def __init__(self, parent, service, modules: list):
        super().__init__(parent)
        self.service = service
        self.modules = modules
        self.before = {name: copy.deepcopy(service.config[name]) for name in SETTINGS}
        self.cache: dict[str, list] = {}          # what was rendered -> pages
        self.pages: list = []                     # (job number, image) of this aircraft
        self.page = 0
        self.current = ""                         # device key
        groups = service.config["page_groups"]
        while len(groups) < GROUPS:
            groups.append({"devices": [], "title": "", "columns": 2, "text": "normal"})
        seen: dict = {}
        for module in modules:
            for device in service.included_devices(module):
                seen.setdefault(device.key, device)
        self.devices = seen
        self.setWindowTitle("Combine and edit kneeboard pages")
        self.resize(1400, 900)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self._build()
        self.current = next(iter(self.devices), "")
        self._fill_devices()
        self._fill_group()
        self._fill_bindings()
        self.refresh()

    # -- layout --------------------------------------------------------------
    def _build(self):
        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        layout.addLayout(left, 5)
        right = QVBoxLayout()
        layout.addLayout(right, 4)

        left.addWidget(hint("Put controllers on the same shared page to print fewer pages. This "
                            "applies to every aircraft. Controllers on their own pages keep the "
                            "usual layout."))
        row = QHBoxLayout()
        row.addWidget(QLabel("Preview aircraft"))
        self.aircraft = QComboBox()
        for module in self.modules:
            self.aircraft.addItem(module.name, module.folder)
        self.aircraft.currentIndexChanged.connect(lambda _: self._aircraft_changed())
        row.addWidget(self.aircraft, 1)
        left.addLayout(row)

        self.table = self._table(["Controller", "Goes on", "Drawing"], 0)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(2, 130)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.currentCellChanged.connect(lambda r, *_: self._select_row(r))
        left.addWidget(self.table, 3)
        row = QHBoxLayout()
        self.up = button("Move up", lambda: self._move(-1))
        self.down = button("Move down", lambda: self._move(1))
        row.addWidget(self.up)
        row.addWidget(self.down)
        row.addStretch()
        row.addWidget(button("Suggest", self.suggest))
        row.addWidget(button("All on own pages", self.separate))
        left.addLayout(row)

        self.group_label = QLabel()
        self.group_label.setObjectName("pageTitle")
        left.addWidget(self.group_label)
        row = QHBoxLayout()
        self.title = QLineEdit()
        self.title.setPlaceholderText("Title on the page (empty = the controller names)")
        self.title.setMaxLength(80)
        self.title.textEdited.connect(lambda t: self._group_setting("title", t, later=True))
        row.addWidget(self.title, 1)
        self.columns = QComboBox()
        self.columns.addItem("Two columns", 2)
        self.columns.addItem("One column", 1)
        self.columns.activated.connect(
            lambda _: self._group_setting("columns", self.columns.currentData()))
        row.addWidget(self.columns)
        self.size = QComboBox()
        for value, name in combined.TEXT_NAMES.items():
            self.size.addItem(name, value)
        self.size.activated.connect(lambda _: self._group_setting("text", self.size.currentData()))
        row.addWidget(self.size)
        left.addLayout(row)

        self.binding_label = hint("")
        left.addWidget(self.binding_label)
        self.bindings = self._table(["Print", "Input", "Printed text (click to change)"], 2)
        self.bindings.setColumnWidth(0, 60)
        self.bindings.setColumnWidth(1, 120)
        self.bindings.itemChanged.connect(self._binding_changed)
        left.addWidget(self.bindings, 4)
        row = QHBoxLayout()
        row.addWidget(button("Restore this controller's text", self.restore_text))
        row.addStretch()
        row.addWidget(button("Cancel", self.reject))
        row.addWidget(button("Save", self.accept, primary=True))
        left.addLayout(row)

        self.summary = QLabel()
        self.summary.setObjectName("pageTitle")
        self.summary.setAlignment(Qt.AlignCenter)
        right.addWidget(self.summary)
        self.preview = ScaledImage("Nothing to print")
        right.addWidget(self.preview, 1)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("◀ Previous", lambda: self.turn(-1)))
        self.number = QLabel()
        row.addWidget(self.number)
        row.addWidget(button("Next ▶", lambda: self.turn(1)))
        row.addStretch()
        right.addLayout(row)

    @staticmethod
    def _table(headers: list[str], stretch: int) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        return table

    # -- helpers ---------------------------------------------------------------
    def module(self):
        folder = self.aircraft.currentData()
        return next(m for m in self.modules if m.folder == folder)

    def group(self) -> dict | None:
        index = self.service.group_of(self.current)
        return None if index is None else self.service.config["page_groups"][index]

    def _order(self) -> list[str]:
        """Shared pages first, in their own order, then the controllers on their own."""
        shared = [k for g in self.service.config["page_groups"]
                  for k in g["devices"] if k in self.devices]
        return shared + [k for k in self.devices if k not in shared]

    # -- controllers -------------------------------------------------------------
    def _fill_devices(self):
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for row, key in enumerate(self._order()):
            self.table.insertRow(row)
            item = QTableWidgetItem(self.service.device_label(self.devices[key]))
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 0, item)
            where = QComboBox()
            where.addItem("Own pages", None)
            for index in range(GROUPS):
                where.addItem(group_name(index), index)
            where.setCurrentIndex(max(0, where.findData(self.service.group_of(key))))
            where.activated.connect(lambda _, k=key, c=where: self.place(k, c.currentData()))
            self.table.setCellWidget(row, 1, where)
            drawing = QComboBox()
            for value, name in combined.DRAWING_NAMES.items():
                drawing.addItem(name, value)
            drawing.setCurrentIndex(drawing.findData(
                self.service.config["page_drawing"].get(key, "medium")))
            drawing.setEnabled(self.service.group_of(key) is not None)
            drawing.activated.connect(lambda _, k=key, c=drawing: self.set_drawing(k, c.currentData()))
            self.table.setCellWidget(row, 2, drawing)
            if key == self.current:
                self.table.setCurrentCell(row, 0)
        self.table.blockSignals(False)

    def _select_row(self, row: int):
        item = self.table.item(row, 0)
        if not item:
            return
        self.current = item.data(Qt.UserRole)
        self._fill_group()
        self._fill_bindings()
        self._show_job_of(self.current)

    def place(self, key: str, index: int | None):
        for group in self.service.config["page_groups"]:
            if key in group["devices"]:
                group["devices"].remove(key)
        if index is not None:
            self.service.config["page_groups"][index]["devices"].append(key)
        self.current = key
        self._fill_devices()
        self._fill_group()
        self.refresh()

    def set_drawing(self, key: str, size: str):
        self.service.config["page_drawing"][key] = size
        self.current = key
        self.refresh()

    def _move(self, step: int):
        group = self.group()
        if not group:
            return
        keys = group["devices"]
        at = keys.index(self.current)
        to = at + step
        if 0 <= to < len(keys):
            keys[at], keys[to] = keys[to], keys[at]
            self._fill_devices()
            self.refresh()

    def suggest(self):
        """MFD frames on one page, the other small panels on another; stick and throttle alone."""
        self.separate(refresh=False)
        small: dict[str, str] = {}
        for key, device in self.devices.items():
            component = self.service.component_for(device)
            kind = component.kind if component else "other"
            if kind not in ("stick", "throttle", "collective"):
                small[key] = kind
        frames = [k for k, kind in small.items() if kind == "mfd"]
        others = [k for k in small if k not in frames]
        if len(frames) < 2:
            others, frames = frames + others, []
        groups = [g for g in (frames, others) if len(g) > 1]
        for index, keys in enumerate(groups):
            self.service.config["page_groups"][index]["devices"] = keys
        self._fill_devices()
        self._fill_group()
        self.refresh()

    def separate(self, refresh: bool = True):
        for group in self.service.config["page_groups"]:
            group["devices"] = [k for k in group["devices"] if k not in self.devices]
        if refresh:
            self._fill_devices()
            self._fill_group()
            self.refresh()

    # -- shared page settings ------------------------------------------------------
    def _fill_group(self):
        group, index = self.group(), self.service.group_of(self.current)
        for widget in (self.title, self.columns, self.size, self.up, self.down):
            widget.setEnabled(group is not None)
        self.group_label.setText(group_name(index) if group else "On its own pages")
        self.title.setText(group.get("title", "") if group else "")
        self.columns.setCurrentIndex(self.columns.findData(group.get("columns", 2) if group else 2))
        self.size.setCurrentIndex(self.size.findData(group.get("text", "normal") if group else "normal"))

    def _group_setting(self, name: str, value, later: bool = False):
        if group := self.group():
            group[name] = value
            if later:
                self.timer.start(400)
            else:
                self.refresh()

    # -- printed text --------------------------------------------------------------
    def _fill_bindings(self):
        self.bindings.blockSignals(True)
        self.bindings.setRowCount(0)
        module, device = self.module(), self.devices.get(self.current)
        rows = []
        if device and device in self.service.included_devices(module):
            rows = sorted(self.service.page_set(module, device, edited=False).rows,
                          key=lambda r: key_sort(r.key))
        edits = self.service.config["page_edits"].get(module.folder, {}).get(self.current, {})
        for number, row in enumerate(rows):
            self.bindings.insertRow(number)
            change = edits.get(row.key, {})
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            tick.setCheckState(Qt.Unchecked if change.get("hide") else Qt.Checked)
            tick.setData(Qt.UserRole, (row.key, " / ".join(row.actions)))
            self.bindings.setItem(number, 0, tick)
            name = QTableWidgetItem(key_label(row.key))
            name.setFlags(name.flags() & ~Qt.ItemIsEditable)
            name.setToolTip(row.control)
            self.bindings.setItem(number, 1, name)
            text = QTableWidgetItem(change.get("text") or " / ".join(row.actions))
            text.setToolTip(" / ".join(row.actions))
            self.bindings.setItem(number, 2, text)
        who = self.service.device_label(device) if device else ""
        self.binding_label.setText(
            f"{who} in {module.name}: untick to leave a binding off, or reword it. This changes "
            f"only this aircraft." if rows else f"{who} has no bindings in {module.name}.")
        self.bindings.blockSignals(False)

    def _binding_changed(self, cell: QTableWidgetItem):
        row = cell.row()
        if cell.column() == 1 or not self.bindings.item(row, 2):
            return
        tick = self.bindings.item(row, 0)
        key, original = tick.data(Qt.UserRole)
        text = self.bindings.item(row, 2).text().strip()
        self.service.set_page_edit(self.module(), self.devices[self.current], key,
                                   hide=tick.checkState() != Qt.Checked,
                                   text="" if text == original else text)
        self.timer.start(300)

    def restore_text(self):
        module = self.module()
        self.service.config["page_edits"].get(module.folder, {}).pop(self.current, None)
        self._fill_bindings()
        self.refresh()

    def _aircraft_changed(self):
        self.page = 0
        self._fill_bindings()
        self.refresh()

    # -- preview ---------------------------------------------------------------------
    def _render(self, module, group, members) -> list:
        config = self.service.config
        settings = [module.folder, config["page_style"], config["page_layout"],
                    [d.key for d in members],
                    [config["page_edits"].get(module.folder, {}).get(d.key) for d in members]]
        if group is not None:
            settings += [config["page_groups"][group],
                         [config["page_drawing"].get(d.key) for d in members]]
        signature = json.dumps(settings, sort_keys=True)
        if signature not in self.cache:
            if group is not None:
                pages = self.service.render_group(module, group, members)
            else:
                spec = self.service.page_set(module, members[0])
                pages = render_pages(spec, config["page_style"], config["page_layout"]) \
                    if spec.rows else []
            self.cache[signature] = pages
        return self.cache[signature]

    def refresh(self):
        self.timer.stop()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            module = self.module()
            self.pages = [(members, image) for group, members in self.service.page_jobs(module)
                          for image in self._render(module, group, members)]
            apart = sum(len(self._render(module, None, [d]))
                        for d in self.service.included_devices(module))
        finally:
            QApplication.restoreOverrideCursor()
        count = len(self.pages)
        self.summary.setText(f"{count} page(s) for this aircraft" +
                             (f"  (was {apart})" if apart != count else ""))
        self.page = min(self.page, max(0, count - 1))
        self._show_job_of(self.current, keep=True)

    def _show_job_of(self, key: str, keep: bool = False):
        """Turn to the pages that carry this controller."""
        mine = [n for n, (members, _) in enumerate(self.pages)
                if any(d.key == key for d in members)]
        if mine and not (keep and self.page in mine):
            self.page = mine[0]
        self._show()

    def turn(self, step: int):
        if self.pages:
            self.page = (self.page + step) % len(self.pages)
            self._show()

    def _show(self):
        self.preview.show_pixmap(pixmap(self.pages[self.page][1]) if self.pages else None)
        self.number.setText(f"Page {self.page + 1} of {len(self.pages)}" if self.pages else "")

    # -- closing -------------------------------------------------------------------------
    def _trim(self):
        groups = self.service.config["page_groups"]
        while groups and not groups[-1]["devices"]:
            groups.pop()

    def accept(self):
        self.timer.stop()
        self._trim()
        self.service.config.save()
        super().accept()

    def reject(self):
        self.timer.stop()
        for name, value in self.before.items():
            self.service.config[name] = value
        super().reject()
