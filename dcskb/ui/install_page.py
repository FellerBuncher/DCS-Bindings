"""Choose, per aircraft, which kneeboard pages go into DCS, then copy them safely."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QMessageBox, QTreeWidgetItem

from ..core import installer
from ..core.service import GRIP_FILE
from .common import Page, ScaledImage, button, fix_column, hint, tree

STATES = {"new": "new file", "identical": "already installed", "conflict": "FILE EXISTS"}
ACTIONS = (("Skip", installer.SKIP), ("Replace", installer.REPLACE),
           ("Rename new file", installer.RENAME))


class InstallPage(Page):
    title = "Installation"
    explanation = ("Tick the aircraft to install and, under each, the pages you want in its DCS "
                   "kneeboard. Your ticks are remembered. Existing files are never overwritten "
                   "unless you choose Replace for them.")

    def __init__(self, window):
        super().__init__(window)
        self.items: list[installer.InstallItem] = []
        self.stale: list[Path] = []
        self.resolutions: dict[Path, str] = {}
        self.expanded: set[str] = set()
        self.summary = hint("")
        self.body.addWidget(self.summary)

        row = QHBoxLayout()
        row.addWidget(button("All pages of this aircraft", lambda: self._pages(True)))
        row.addWidget(button("No pages", lambda: self._pages(False)))
        row.addSpacing(16)
        row.addWidget(hint("Existing files:"))
        for text, value in (("Replace", installer.REPLACE), ("Skip", installer.SKIP),
                            ("Rename", installer.RENAME)):
            row.addWidget(button(text, lambda v=value: self._all(v)))
        row.addStretch()
        self.install_button = button("Install", self.install, primary=True)
        row.addWidget(self.install_button)
        self.body.addLayout(row)

        split = QHBoxLayout()
        self.body.addLayout(split, 1)
        self.table = tree(["Aircraft / page", "State", "If it exists"])
        self.table.setRootIsDecorated(True)
        fix_column(self.table, 2, 150)
        self.table.itemChanged.connect(self._ticked)
        self.table.currentItemChanged.connect(lambda item, _: self._show_preview(item))
        self.table.itemExpanded.connect(lambda item: self._remember_open(item, True))
        self.table.itemCollapsed.connect(lambda item: self._remember_open(item, False))
        split.addWidget(self.table, 3)
        self.preview = ScaledImage("Select a page to preview it")
        split.addWidget(self.preview, 2)
        self.remove_stale = QCheckBox("")
        self.body.addWidget(self.remove_stale)

    # -- building --------------------------------------------------------------
    def _chosen(self) -> list:
        return [r for r in self.window.generated
                if self.window.module_state(r.module)["install"]]

    def enter(self):
        if not self.window.generated:             # still right from an earlier run
            self.window.generated = self.service.last_pages(self.window.selected_modules())
        current = self.table.currentItem()
        selected = current.data(0, Qt.UserRole) if current else None
        wanted = self._chosen()
        self.items = self.service.install_plan(wanted) if wanted else []
        for item in self.items:
            item.resolution = self.resolutions.get(item.target, item.resolution)
        by_source: dict[Path, list] = {}
        for item in self.items:
            by_source.setdefault(item.source, []).append(item)

        self.table.blockSignals(True)
        self.table.clear()
        reselect = None
        for result in self.window.generated:
            module = result.module
            install = self.window.module_state(module)["install"]
            ticked = sum(self.service.page_selected(result, i) for i in range(len(result.files)))
            parent = QTreeWidgetItem(self.table, [
                f"{module.name}   ({ticked if install else 0} of {len(result.files)} pages)"])
            parent.setData(0, Qt.UserRole, ("module", result, None))
            parent.setCheckState(0, Qt.Checked if install else Qt.Unchecked)
            parent.setExpanded(module.folder in self.expanded)
            for index, label in enumerate(result.labels):
                child = QTreeWidgetItem(parent, [label])
                child.setData(0, Qt.UserRole, ("page", result, index))
                page_on = self.service.page_selected(result, index)
                child.setCheckState(0, Qt.Checked if page_on else Qt.Unchecked)
                child.setDisabled(not install)
                targets = by_source.get(result.files[index], [])
                if targets:
                    self._describe(child, targets)
                else:
                    child.setText(1, "not installed")
                if selected and selected[0] == "page" and selected[1] is result \
                        and selected[2] == index:
                    reselect = child
        for item in self.items:
            if item.target.name == GRIP_FILE:
                row = QTreeWidgetItem(self.table, [GRIP_FILE])
                self._describe(row, [item])
        if reselect:
            self.table.setCurrentItem(reselect)
        self.table.blockSignals(False)
        self._summarise()

    def _describe(self, row: QTreeWidgetItem, targets: list):
        """State of one page; aircraft variants get a copy each and share the choice."""
        statuses = {t.status for t in targets}
        status = "conflict" if "conflict" in statuses else \
            "new" if "new" in statuses else "identical"
        copies = f"  ({len(targets)} folders)" if len(targets) > 1 else ""
        row.setText(1, STATES[status] + copies)
        row.setToolTip(0, "\n".join(str(t.target) for t in targets))
        if status != "conflict":
            return
        combo = QComboBox()
        for text, value in ACTIONS:
            combo.addItem(text, value)
        conflicting = [t for t in targets if t.status == "conflict"]
        combo.setCurrentIndex(combo.findData(conflicting[0].resolution))
        combo.currentIndexChanged.connect(
            lambda _, c=combo, items=conflicting: self._resolve(items, c.currentData()))
        self.table.setItemWidget(row, 2, combo)

    def _summarise(self):
        installation = self.service.current_installation()
        root = installation.kneeboard_dir
        self.stale = self.service.outdated_pages(self.window.generated, self.items)
        conflicts = sum(i.status == "conflict" for i in self.items)
        pages = len({i.source for i in self.items if i.target.suffix == ".png"})
        if not self.window.generated:
            self.summary.setText("Nothing has been generated yet.")
        elif self.items:
            self.summary.setText(f"Destination: {root}\n{pages} page(s) ticked, {len(self.items)} "
                                 f"file(s) to place, {conflicts} already present with different "
                                 f"content.")
        else:
            self.summary.setText("Tick an aircraft to install its pages. They are also in your "
                                 "output folder.")
        self.install_button.setEnabled(bool(self.items) or bool(self.stale))
        self.remove_stale.setChecked(False)
        self.remove_stale.setVisible(bool(self.stale))
        self.remove_stale.setText(f"Also delete {len(self.stale)} page(s) installed earlier that "
                                  f"are not ticked or no longer produced")
        self.remove_stale.setToolTip("\n".join(map(str, self.stale)))

    # -- interaction -------------------------------------------------------------
    def _remember_open(self, item, opened: bool):
        data = item.data(0, Qt.UserRole)
        if data:
            folder = data[1].module.folder
            (self.expanded.add if opened else self.expanded.discard)(folder)

    def _ticked(self, item, column):
        data = item.data(0, Qt.UserRole)
        if column != 0 or not data:
            return
        kind, result, index = data
        on = item.checkState(0) == Qt.Checked
        if kind == "module":
            self.window.set_module_state(result.module, install=on)
            if on:
                self.expanded.add(result.module.folder)
        else:
            self.service.set_page_selected(result, index, on)
        QTimer.singleShot(0, self.enter)       # rebuild after the signal has finished

    def _pages(self, on: bool):
        item = self.table.currentItem()
        data = item.data(0, Qt.UserRole) if item else None
        if not data:
            self.window.status("Select an aircraft or one of its pages first.")
            return
        result = data[1]
        for index in range(len(result.files)):
            self.service.set_page_selected(result, index, on)
        if on:
            self.window.set_module_state(result.module, install=True)
        self.expanded.add(result.module.folder)
        self.enter()

    def _show_preview(self, item):
        data = item.data(0, Qt.UserRole) if item else None
        if data and data[0] == "page":
            self.preview.show_pixmap(QPixmap(str(data[1].files[data[2]])))
        else:
            self.preview.show_pixmap(None)

    def _resolve(self, items: list, resolution: str):
        for item in items:
            item.resolution = resolution
            self.resolutions[item.target] = resolution

    def _all(self, resolution: str):
        self._resolve([i for i in self.items if i.status == "conflict"], resolution)
        self.enter()

    # -- installing --------------------------------------------------------------
    def install(self):
        replaced = sum(i.status == "conflict" and i.resolution == installer.REPLACE
                       for i in self.items)
        delete = self.stale if self.remove_stale.isChecked() else []
        message = f"Copy pages into DCS now?\n\n{replaced} existing file(s) will be replaced."
        if delete:
            message += f"\n{len(delete)} page(s) will be permanently deleted from DCS."
        if QMessageBox.question(self, "Install kneeboards", message) != QMessageBox.Yes:
            return
        items = list(self.items)

        def work(log, progress):
            report = installer.execute(items, self.service.install_manifest)
            for path in delete:
                try:
                    path.unlink()
                    log(f"removed {path.name}")
                except OSError as exc:
                    report["failed"].append(f"{path}: {exc}")
            for kind, paths in report.items():
                for path in paths:
                    log(f"{kind}: {path}")
            return report

        def finished(report):
            self.resolutions.clear()
            self.enter()
            text = ", ".join(f"{len(v)} {k}" for k, v in report.items() if v) or "nothing to do"
            self.window.status(f"Installation finished: {text}.")
            if report["failed"]:
                self.window.warn("Some files could not be written (is DCS running, or the folder "
                                 "read-only?):\n" + "\n".join(report["failed"][:8]))

        self.window.run_task("Installing", work, finished)
