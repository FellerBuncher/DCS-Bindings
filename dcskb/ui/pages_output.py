"""Grip selection, image review, generation/preview and installation."""
from __future__ import annotations

import tempfile
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QListWidget,
                               QListWidgetItem, QMessageBox, QTreeWidgetItem, QVBoxLayout)
from PIL import Image, ImageDraw

from ..core import installer, schematics
from ..core.hardware import NO_GRIP
from ..core.images import ALLOWED_UPLOADS
from .box_editor import ButtonBoxEditor
from .callout_editor import CalloutEditor
from .grip_numbers import GripNumbersDialog
from .pdf_import import PdfImportDialog
from .common import Page, ScaledImage, button, fix_column, hint, pixmap, tree
from .theme import colour


class OwnedGripsPage(Page):
    title = "Your Grips"
    explanation = ("Tick the stick and collective grips you own. The next step then offers only "
                   "those. If you tick nothing for a kind of grip, all of that kind are listed.")

    def __init__(self, window):
        super().__init__(window)
        self.table = tree(["Grip", "Type"])
        self.table.itemChanged.connect(self._toggled)
        self.body.addWidget(self.table, 1)
        self.count = hint("")
        self.body.addWidget(self.count)

    def enter(self):
        self.table.blockSignals(True)
        self.table.clear()
        owned = self.service.config["owned_grips"]
        for slot, label in (("stick", "Stick grip"), ("collective", "Collective grip")):
            for grip in self.service.hardware.grips_for(slot):
                item = QTreeWidgetItem(self.table, [grip.name, label])
                item.setData(0, Qt.UserRole, grip.id)
                item.setCheckState(0, Qt.Checked if grip.id in owned else Qt.Unchecked)
        self.table.blockSignals(False)
        self._count()

    def _toggled(self, item, column):
        if column == 0:
            self.service.set_grip_owned(item.data(0, Qt.UserRole), item.checkState(0) == Qt.Checked)
            self.window.invalidate()
            self._count()

    def _count(self):
        number = len(self.service.config["owned_grips"])
        self.count.setText(f"{number} grip(s) ticked." if number else
                           "Nothing ticked yet: the next step will list every grip.")


class GripPage(Page):
    title = "Grip Selection"
    explanation = ("Grips are interchangeable, so tell the wizard which one sits on each base for "
                   "every aircraft. Choices are remembered and can be changed at any time. A grip may "
                   "send different button numbers on each base: set them with 'Button numbers on this "
                   "base', and names and callouts follow the grip.")

    def __init__(self, window):
        super().__init__(window)
        row = QHBoxLayout()
        row.addWidget(button("Copy selected row's grip to all aircraft", self._copy))
        row.addWidget(button("Button numbers on this base…", self._numbers))
        row.addStretch()
        self.body.addLayout(row)
        self.table = tree(["Aircraft", "Base", "Grip"], 1)
        fix_column(self.table, 2, 260)
        self.body.addWidget(self.table, 1)
        self.empty = hint("")
        self.body.addWidget(self.empty)

    def enter(self):
        self.table.clear()
        for module in self.window.selected_modules():
            for device in self.service.included_devices(module):
                component = self.service.component_for(device)
                if not component or not component.slot:
                    continue
                item = QTreeWidgetItem(self.table, [module.name, self.service.device_label(device)])
                item.setData(0, Qt.UserRole, (module, device))
                combo = QComboBox()
                combo.addItem("No grip / not listed", NO_GRIP)
                current = self.service.grip_id(module, device)
                for grip, owned in self.service.grip_choices(component.slot, current):
                    combo.addItem(grip.name if owned else f"{grip.name}  (not in your grips)",
                                  grip.id)
                combo.setCurrentIndex(max(0, combo.findData(current)))
                combo.currentIndexChanged.connect(
                    lambda _, c=combo, m=module, d=device: self._set_grip(m, d, c.currentData()))
                self.table.setItemWidget(item, 2, combo)
        self.empty.setText("" if self.table.topLevelItemCount() else
                           "None of the selected devices takes an interchangeable grip.")

    def _numbers(self):
        item = self.table.currentItem()
        if not item:
            self.window.status("Select an aircraft and base first.")
            return
        module, device = item.data(0, Qt.UserRole)
        profile = self.service.profile(module, device)
        if not profile.grip:
            self.window.status("Choose a grip for that row first.")
            return
        if profile.grip.id == profile.component.native_grip:
            self.window.status("This is the base's own grip: its numbers are already known.")
            return
        names, reference = self.service.grip_reference(profile.grip)
        if reference == profile.callout_id or not names:
            QMessageBox.information(
                self, "Grip not described yet",
                f"The app does not know the switches of the {profile.grip.name} yet. Name them once "
                f"with 'Callouts & names' on the Image Review step (on any base). After that you can "
                f"set the numbers for other bases here.")
            return
        dialog = GripNumbersDialog(self, self.service, profile)
        if dialog.exec():
            self.service.set_grip_numbers(profile, dialog.mapping())
            self.window.invalidate()
            self.window.status(f"Button numbers saved for {profile.grip.name} on "
                               f"{profile.component.full_name}.")

    def _set_grip(self, module, device, grip_id):
        self.service.set_grip(module, device, grip_id)
        self.window.invalidate()

    def _copy(self):
        item = self.table.currentItem()
        if not item:
            self.window.status("Select a row first.")
            return
        module, device = item.data(0, Qt.UserRole)
        grip = self.service.grip_id(module, device)
        for other in self.window.selected_modules():
            if device.key in other.bindings:
                self._set_grip(other, device, grip)
        self.enter()


class ImagePage(Page):
    title = "Image Review"
    explanation = ("One picture per piece of hardware. Search online or upload your own PNG, JPG or "
                   "WEBP files, pick the one to use, then place callouts on it. Devices with a "
                   "built-in diagram already have callouts. Downloaded pictures belong to their "
                   "owners: keep them for personal use.")

    def __init__(self, window):
        super().__init__(window)
        row = QHBoxLayout()
        row.addWidget(button("Find missing images online", self._search_all, primary=True))
        row.addWidget(button("Search selected", self._search_one))
        row.addWidget(button("Open web search", self._browser))
        row.addWidget(button("Upload images…", self._upload))
        row.addWidget(button("Drawing from PDF…", self._from_pdf))
        row.addWidget(button("Callouts && names…", self._callouts))
        row.addStretch()
        self.body.addLayout(row)
        self.notice = hint("", "warning")
        self.body.addWidget(self.notice)
        split = QHBoxLayout()
        self.body.addLayout(split, 1)
        self.items = tree(["Hardware", "Image"])
        self.items.currentItemChanged.connect(lambda *_: self._show_candidates())
        split.addWidget(self.items, 3)
        right = QVBoxLayout()
        split.addLayout(right, 2)
        self.preview = ScaledImage("Select a device")
        right.addWidget(self.preview, 1)
        self.candidates = QComboBox()
        self.candidates.currentIndexChanged.connect(self._pick)
        right.addWidget(self.candidates)

    def enter(self):
        current = self.items.currentItem()
        wanted = current.data(0, Qt.UserRole).callout_id if current else None
        self.items.clear()
        missing = []
        theme = self.service.config["theme"]
        for profile in self.service.profiles(self.window.selected_modules()):
            state, detail = self.service.image_state(profile)
            name = profile.grip.name + " on " + profile.hardware_name if profile.grip \
                else profile.hardware_name
            item = QTreeWidgetItem(self.items, [name, f"{state}: {detail}"])
            item.setData(0, Qt.UserRole, profile)
            if state in ("missing", "poor"):
                item.setForeground(1, QColor(colour(theme, "warn")))
                missing.append(name)
            if profile.callout_id == wanted:
                self.items.setCurrentItem(item)
        if not self.items.currentItem() and self.items.topLevelItemCount():
            self.items.setCurrentItem(self.items.topLevelItem(0))
        self.notice.setText(
            f"No suitable image yet for: {', '.join(missing)}. Search online or upload one or more "
            f"images - otherwise those pages show the table only." if missing else "")

    def _profile(self):
        item = self.items.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def _show_candidates(self):
        profile = self._profile()
        self.candidates.blockSignals(True)
        self.candidates.clear()
        if profile:
            selected = self.service.images.selected(profile.image_id)
            self.candidates.addItem("No photo (use built-in diagram or table only)", None)
            for number, path in enumerate(self.service.images.files(profile.image_id), 1):
                self.candidates.addItem(f"Image {number}", str(path))
                if path == selected:
                    self.candidates.setCurrentIndex(number)
        self.candidates.blockSignals(False)
        self._draw()

    def _pick(self):
        profile = self._profile()
        if profile:
            data = self.candidates.currentData()
            self.service.images.select(profile.image_id, Path(data) if data else None)
            self.window.invalidate()
            self.enter()

    def _draw(self):
        profile = self._profile()
        if not profile:
            self.preview.show_pixmap(None)
            return
        path = self.service.images.selected(profile.image_id)
        if path:
            self.preview.show_pixmap(QPixmap(str(path)))
            return
        panel = profile.component.panel if profile.component else {}
        drawn = (schematics.custom_panel(panel, profile.controls) if panel
                 else schematics.build(profile.layout))
        if drawn:
            image, spots = drawn
            draw = ImageDraw.Draw(image)
            for x, y in spots.values():
                x, y = x * image.width, y * image.height
                draw.ellipse((x - 12, y - 12, x + 12, y + 12), fill=(200, 70, 30))
            self.preview.show_pixmap(pixmap(image))
        else:
            self.preview.show_pixmap(None, "No image yet.\nSearch online or upload one.")

    # -- actions -----------------------------------------------------------------
    def _allowed_online(self) -> bool:
        config = self.service.config
        if not config["online_search"]:
            return False
        return QMessageBox.question(
            self, "Search online",
            "The product names of these devices will be sent to an image search engine and "
            "pictures will be downloaded into the app's cache. Continue?") == QMessageBox.Yes

    def _acquire(self, profiles):
        if not profiles:
            self.window.status("Every device already has an image or diagram.")
            return
        if not self._allowed_online():
            return

        def work(log, progress):
            for index, profile in enumerate(profiles):
                progress(index, len(profiles))
                if not self.service.images.acquire(profile.image_id, profile.search_item, log=log):
                    log(f"No suitable image found for {profile.search_item.full_name}.")
            progress(len(profiles), len(profiles))

        self.window.invalidate()
        self.window.run_task("Searching for images", work, lambda _: self.enter())

    def _search_all(self):
        unique = {}
        for profile in self.service.profiles(self.window.selected_modules()):
            if not self.service.images.files(profile.image_id) and (profile.component or profile.grip):
                unique.setdefault(profile.image_id, profile)
        self._acquire(list(unique.values()))

    def _search_one(self):
        if profile := self._profile():
            self._acquire([profile])

    def _browser(self):
        """Fallback: the player picks a picture in their browser, then uploads it."""
        if profile := self._profile():
            query = profile.search_item.search or profile.search_item.full_name
            url = QUrl("https://duckduckgo.com/")
            url.setQuery(f"q={quote_plus(query)}&iax=images&ia=images")
            QDesktopServices.openUrl(url)

    def _upload(self):
        profile = self._profile()
        if not profile:
            return
        pattern = " ".join(f"*{ext}" for ext in ALLOWED_UPLOADS)
        files, _ = QFileDialog.getOpenFileNames(self, f"Images for {profile.hardware_name}", "",
                                                f"Images ({pattern})")
        errors = []
        for name in files:
            try:
                self.service.images.upload(profile.image_id, Path(name))
                self.window.invalidate()
            except (ValueError, OSError) as exc:
                errors.append(f"{Path(name).name}: {exc}")
        if errors:
            self.window.warn("Some files were not added:\n" + "\n".join(errors))
        self.service.config.save()
        self.enter()

    def _from_pdf(self):
        profile = self._profile()
        if not profile:
            return
        name, _ = QFileDialog.getOpenFileName(self, "Manual or guide with a drawing", "",
                                              "PDF documents (*.pdf)")
        if not name:
            return
        dialog = PdfImportDialog(self, Path(name))
        if not dialog.exec():
            return
        try:
            with tempfile.TemporaryDirectory() as folder:
                drawing = Path(folder) / "drawing.png"
                if not dialog.result_image().save(str(drawing)):
                    raise OSError("the drawing could not be written")
                self.service.images.upload(profile.image_id, drawing)
        except (OSError, ValueError) as exc:
            self.window.warn(f"The drawing was not added: {exc}")
            return
        self.service.config.save()
        self.window.invalidate()
        self.enter()
        self.window.status("Drawing added. Now use 'Callouts & names' to mark the controls.")

    def _callouts(self):
        profile = self._profile()
        if not profile:
            return
        if profile.component and profile.component.custom:
            if ButtonBoxEditor(self, self.service, profile.component, profile.device).exec():
                self.window.invalidate()
                self.enter()
            return
        keys = set()
        for module in self.window.selected_modules():
            for device in self.service.included_devices(module):
                if self.service.profile(module, device).callout_id == profile.callout_id:
                    keys.update(b.key for b in module.bindings[device.key])
        image, points = self.service.callout_base(profile)
        names = self.service.config["control_names"].get(profile.callout_id, {})
        defaults = {k: v for k, v in profile.controls.items() if k not in names}
        dialog = CalloutEditor(self, profile.hardware_name, image, points, keys, names, defaults)
        if dialog.exec():
            self.window.invalidate()
            self.service.save_callouts(profile, dialog.names(names), image, dialog.points())
            self.enter()


class GeneratePage(Page):
    title = "Kneeboard Generation"
    explanation = ("Pages are written to your output folder first (not into DCS), together with "
                   "GripAssignments.txt. Click a page to preview it.")

    def __init__(self, window):
        super().__init__(window)
        row = QHBoxLayout()
        self.style_box = QComboBox()
        self.style_box.addItem("Day pages", "day")
        self.style_box.addItem("Night pages", "night")
        self.style_box.setCurrentIndex(max(0, self.style_box.findData(self.service.config["page_style"])))
        row.addWidget(self.style_box)
        self.layout_box = QComboBox()
        self.layout_box.addItem("Guide layout (labels around the drawing)", "guide")
        self.layout_box.addItem("Table layout (callouts and legend)", "table")
        self.layout_box.setCurrentIndex(
            max(0, self.layout_box.findData(self.service.config["page_layout"])))
        row.addWidget(self.layout_box)
        row.addWidget(button("Output folder…", self._folder))
        row.addWidget(button("Open folder", self._open))
        row.addStretch()
        row.addWidget(button("Generate kneeboards", self.generate, primary=True))
        self.body.addLayout(row)
        self.where = hint("")
        self.body.addWidget(self.where)
        split = QHBoxLayout()
        self.body.addLayout(split, 1)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda item, _: self._preview(item))
        split.addWidget(self.list, 2)
        self.preview = ScaledImage("No pages yet")
        split.addWidget(self.preview, 3)

    def enter(self):
        self.where.setText(f"Output folder: {self.service.config.output_dir}")
        self._fill()

    def _folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Output folder")
        if folder:
            self.service.config["output_dir"] = folder
            self.service.config.save()
            self.window.generated = []
            self.enter()

    def _open(self):
        self.service.config.output_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.service.config.output_dir)))

    def generate(self):
        modules = self.window.selected_modules()
        self.service.config["page_style"] = self.style_box.currentData()
        self.service.config["page_layout"] = self.layout_box.currentData()
        self.service.confirm_grips(modules)
        self.list.clear()
        self.preview.show_pixmap(None)

        def finished(results):
            self.window.generated = results
            self._fill()
            pages = sum(len(r.files) for r in results)
            self.window.status(f"Generated {pages} page(s) for {len(results)} module(s).")

        self.window.run_task(
            "Generating kneeboards",
            lambda log, progress: self.service.generate(modules, log, progress), finished)

    def _fill(self):
        self.list.clear()
        for result in self.window.generated:
            for path, label in zip(result.files, result.labels):
                item = QListWidgetItem(f"{result.module.name}  -  {label}")
                item.setData(Qt.UserRole, str(path))
                item.setToolTip(str(path))
                self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _preview(self, item):
        self.preview.show_pixmap(QPixmap(item.data(Qt.UserRole)) if item else None)

    def ready(self):
        return "" if self.window.generated else "Generate the kneeboards first."


class InstallPage(Page):
    title = "Installation"
    explanation = ("Review what will be copied into your DCS Kneeboard folders. Existing files are "
                   "never overwritten unless you choose Replace for them.")

    def __init__(self, window):
        super().__init__(window)
        self.items: list[installer.InstallItem] = []
        self.stale: list[Path] = []
        self.summary = hint("")
        self.body.addWidget(self.summary)
        row = QHBoxLayout()
        row.addWidget(hint("All existing files:"))
        for text, value in (("Replace", installer.REPLACE), ("Skip", installer.SKIP),
                            ("Rename", installer.RENAME)):
            row.addWidget(button(text, lambda v=value: self._all(v)))
        row.addStretch()
        row.addWidget(button("Refresh", self.enter))
        self.install_button = button("Install", self.install, primary=True)
        row.addWidget(self.install_button)
        self.body.addLayout(row)
        self.table = tree(["Destination", "State", "Action"])
        fix_column(self.table, 2, 170)
        self.body.addWidget(self.table, 1)
        self.remove_stale = QCheckBox("")
        self.body.addWidget(self.remove_stale)

    def enter(self):
        wanted = [r for r in self.window.generated if self.window.module_state(r.module)["install"]]
        self.items = self.service.install_plan(wanted) if wanted else []
        folders = {i.target.parent for i in self.items}
        self.stale = installer.stale_files(self.service.install_manifest, folders,
                                           {i.target for i in self.items})
        self.table.clear()
        root = self.service.current_installation().kneeboard_dir
        states = {"new": "new file", "identical": "already installed", "conflict": "FILE EXISTS"}
        for item in self.items:
            row = QTreeWidgetItem(self.table, [str(item.target.relative_to(root)), states[item.status]])
            row.setToolTip(0, str(item.target))
            if item.status == "conflict":
                combo = QComboBox()
                for text, value in (("Skip", installer.SKIP), ("Replace", installer.REPLACE),
                                    ("Rename new file", installer.RENAME)):
                    combo.addItem(text, value)
                combo.setCurrentIndex(combo.findData(item.resolution))
                combo.currentIndexChanged.connect(
                    lambda _, c=combo, i=item: setattr(i, "resolution", c.currentData()))
                self.table.setItemWidget(row, 2, combo)
        conflicts = sum(i.status == "conflict" for i in self.items)
        if self.items:
            self.summary.setText(f"Destination: {root}\n{len(self.items)} file(s), "
                                 f"{conflicts} already present with different content.")
        else:
            self.summary.setText("No module is set to 'Generate and install' (see Module Review), or "
                                 "nothing has been generated. Your pages are in the output folder.")
        self.install_button.setEnabled(bool(self.items))
        self.remove_stale.setChecked(False)
        self.remove_stale.setVisible(bool(self.stale))
        self.remove_stale.setText(f"Also delete {len(self.stale)} outdated page(s) that this app "
                                  f"installed earlier")
        self.remove_stale.setToolTip("\n".join(map(str, self.stale)))

    def _all(self, resolution):
        for item in self.items:
            if item.status == "conflict":
                item.resolution = resolution
        for index, item in enumerate(self.items):
            combo = self.table.itemWidget(self.table.topLevelItem(index), 2)
            if combo:
                combo.setCurrentIndex(combo.findData(item.resolution))

    def install(self):
        replaced = sum(i.status == "conflict" and i.resolution == installer.REPLACE for i in self.items)
        delete = self.stale if self.remove_stale.isChecked() else []
        message = f"Copy pages into DCS now?\n\n{replaced} existing file(s) will be replaced."
        if delete:
            message += f"\n{len(delete)} outdated page(s) will be permanently deleted."
        if QMessageBox.question(self, "Install kneeboards", message) != QMessageBox.Yes:
            return
        items = list(self.items)

        def work(log, progress):
            report = installer.execute(items, self.service.install_manifest)
            for path in delete:
                try:
                    path.unlink()
                    log(f"removed outdated {path.name}")
                except OSError as exc:
                    report["failed"].append(f"{path}: {exc}")
            for kind, paths in report.items():
                for path in paths:
                    log(f"{kind}: {path}")
            return report

        def finished(report):
            self.enter()
            text = ", ".join(f"{len(v)} {k}" for k, v in report.items() if v) or "nothing to do"
            self.window.status(f"Installation finished: {text}.")
            if report["failed"]:
                self.window.warn("Some files could not be written (is DCS running, or the folder "
                                 "read-only?):\n" + "\n".join(report["failed"][:8]))

        self.window.run_task("Installing", work, finished)
