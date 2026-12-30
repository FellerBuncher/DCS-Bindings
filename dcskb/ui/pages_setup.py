"""Welcome, DCS detection, hardware detection and module review."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QInputDialog,
                               QLineEdit, QMessageBox, QRadioButton, QTreeWidgetItem)

from ..core import detect
from ..core.boxshare import EXTENSION
from ..core.livepad import ControllerReader, PressDetector
from ..core.naming import key_label, key_sort
from ..core.service import LEFT_HAND, POSITION_LENGTH, POSITIONS
from .cleanup_dialog import CleanupDialog
from .common import Page, button, fix_column, hint, tree
from .doubles_dialog import DoublesDialog
from .missing_dialog import MissingDialog
from .theme import colour


class WelcomePage(Page):
    title = "Welcome"
    explanation = ("This wizard turns your DCS controller bindings into kneeboard pages for every "
                   "aircraft. Nothing is written into your DCS folders until you confirm it on the "
                   "last step.")

    def __init__(self, window):
        super().__init__(window)
        for number, text in enumerate((
                "Find DCS and read the bindings of every module",
                "Recognise your controllers and let you correct them",
                "Choose which grip is on each base, per aircraft",
                "Collect pictures of your hardware and place callouts",
                "Generate pages, preview them and optionally install them"), 1):
            self.body.addWidget(QLabel(f"  {number}.   {text}"))
        self.body.addSpacing(12)
        row = QHBoxLayout()
        row.addWidget(button("Choose header logo…", window.choose_logo))
        row.addWidget(button("Use default logo", lambda: window.set_logo("")))
        row.addStretch()
        self.body.addLayout(row)
        self.updates = QCheckBox("Look for a newer version on GitHub at startup")
        self.updates.setChecked(self.service.config["check_updates"])
        self.updates.toggled.connect(self._updates)
        self.body.addWidget(self.updates)
        self.body.addWidget(hint(f"Your choices are saved in {window.service.config.path}"))
        if window.service.config.warning:
            self.body.addWidget(hint(window.service.config.warning, "warning"))
        for warning in window.service.hardware.warnings:
            self.body.addWidget(hint(warning, "warning"))
        self.body.addStretch()

    def _updates(self, wanted):
        self.service.config["check_updates"] = wanted
        self.service.config.save()
        if wanted:
            self.window.check_for_update()


class DetectionPage(Page):
    title = "DCS Detection"
    explanation = ("Pick the DCS installation to read. The Saved Games folder holds your bindings; "
                   "the program folder supplies the default bindings you never had to change.")

    def __init__(self, window):
        super().__init__(window)
        self.choice = QComboBox()
        self.choice.currentIndexChanged.connect(self._chosen)
        row = QHBoxLayout()
        row.addWidget(self.choice, 1)
        row.addWidget(button("Detect again", self.refresh))
        row.addWidget(button("Browse Saved Games…", self._browse_saved))
        row.addWidget(button("Browse DCS program…", self._browse_install))
        self.body.addLayout(row)
        self.details = hint("")
        self.body.addWidget(self.details)
        self.defaults = QCheckBox("Include DCS default bindings (recommended)")
        self.defaults.setChecked(self.service.config["include_defaults"])
        self.body.addWidget(self.defaults)
        self.scan_button = button("Read bindings", self.scan, primary=True)
        row = QHBoxLayout()
        row.addWidget(self.scan_button)
        row.addWidget(button("Back up / restore bindings…", window.open_backups))
        row.addStretch()
        self.body.addLayout(row)
        self.result = tree(["Module", "Devices", "Bindings"])
        self.body.addWidget(self.result, 1)

    def enter(self):
        if not self.service.installations:
            self.refresh()

    def refresh(self):
        self.service.detect()
        current = self.service.current_installation()
        self.choice.blockSignals(True)
        self.choice.clear()
        for inst in self.service.installations:
            self.choice.addItem(f"{inst.label}  -  {inst.saved_games}", inst)
        if current:
            self.choice.setCurrentIndex(self.service.installations.index(current))
        self.choice.blockSignals(False)
        self._describe()

    def _chosen(self, index):
        inst = self.choice.itemData(index)
        if inst:
            self.service.config["saved_games"] = str(inst.saved_games)
            self.service.scan = None
            self.result.clear()
        self._describe()

    def _describe(self):
        inst = self.choice.currentData()
        self.scan_button.setEnabled(inst is not None)
        if not inst:
            self.details.setText("No DCS installation was found. Start DCS once so it creates its "
                                 "Saved Games folder, or browse to that folder yourself.")
            return
        program = inst.install_dir or ("not found - only your custom bindings will be listed. "
                                       "Use 'Browse DCS program'.")
        found = len(self.service.installations)
        self.details.setText(f"{found} installation(s) found.\nSaved Games: {inst.saved_games}\n"
                             f"Program folder: {program}")

    def _browse_saved(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose your Saved Games\\DCS folder")
        if not folder:
            return
        if not detect.installation_from_folder(Path(folder)):
            self.window.warn("That folder has no Config\\Input subfolder, so it is not a DCS "
                             "Saved Games folder.")
            return
        self.service.config["saved_games"] = str(Path(folder))
        self.refresh()

    def _browse_install(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose the DCS World program folder")
        if not folder:
            return
        if not detect.is_install_dir(Path(folder)):
            self.window.warn("That folder has no Mods\\aircraft subfolder.")
            return
        self.service.config["install_dir"] = str(Path(folder))
        self.service.config.save()
        self.refresh()

    def scan(self, then=None):
        inst = self.choice.currentData()
        if not inst:
            return
        self.service.config["include_defaults"] = self.defaults.isChecked()
        self.result.clear()
        self.window.invalidate()
        self.window.run_task(
            "Reading DCS bindings",
            lambda log, progress: self.service.run_scan(inst, log, progress),
            lambda _: self._scanned(then))

    def _scanned(self, then):
        self.show_scan()
        self.service.config["remember_session"] = True
        self.service.config.save()
        if then:
            then()

    def show_scan(self):
        self.window.refresh_axes()
        self.result.clear()
        scan = self.service.scan
        for module in scan.modules:
            QTreeWidgetItem(self.result, [module.name, str(len(module.bindings)), str(module.count())])
        for warning in scan.warnings:
            self.window.log(f"Warning: {warning}")
        extra = f"  {len(scan.warnings)} warning(s) - see the log." if scan.warnings else ""
        doubles = [c for c in self.service.double_bindings() if c.serious]
        if doubles:
            extra += (f"  WARNING: {len(doubles)} double binding(s) in "
                      f"{len({c.module for c in doubles})} aircraft - see Module Review.")
        self.window.status(f"Found {len(scan.modules)} modules and {len(scan.devices)} devices.{extra}")

    def ready(self):
        if not self.service.scan or not self.service.scan.modules:
            return "Press 'Read bindings' first. At least one module with bindings is needed."
        return ""


class HardwarePage(Page):
    title = "Hardware Detection"
    explanation = ("Controllers found in your bindings (keyboard and mouse are ignored). Untick "
                   "devices you do not want pages for. Where recognition failed, choose the matching "
                   "hardware. Set a position for like devices (left MFD, bottom MFD, ...): it is "
                   "printed on their kneeboard pages.")

    def __init__(self, window):
        super().__init__(window)
        self.notice = hint("", "warning")
        self.body.addWidget(self.notice)
        row = QHBoxLayout()
        row.addWidget(button("New button box…", self._new_box, primary=True))
        row.addWidget(button("Edit button box…", self._edit_box))
        row.addWidget(button("Delete button box", self._delete_box))
        row.addWidget(button("Export…", self._export_box))
        row.addWidget(button("Import…", self._import_box))
        row.addStretch()
        self.body.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(button("Check connections again", self._recheck))
        self.show_old = QCheckBox("Show old entries")
        self.show_old.setToolTip("Binding files left behind under an earlier ID of a controller.")
        self.show_old.setChecked(self.service.config["show_old_entries"])
        self.show_old.toggled.connect(self._show_old_toggled)
        row.addWidget(self.show_old)
        row.addWidget(button("Clean up old controllers…", self._clean_up))
        self.find_button = button("Which one is which? Press a button on it", self._find)
        row.addWidget(self.find_button)
        row.addStretch()
        self.body.addLayout(row)
        self.table = tree(["Use", "Device name in DCS", "Connected", "Recognised as", "Position",
                           "Label"], 1)
        fix_column(self.table, 3, 260)
        fix_column(self.table, 4, 140)
        fix_column(self.table, 5, 120)
        self.table.itemChanged.connect(self._toggled)
        self.body.addWidget(self.table, 1)
        self.reader: ControllerReader | None = None
        self.detector = PressDetector(axes=False)
        self.deadline = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self._poll)

    def enter(self):
        scan = self.service.scan
        self.table.blockSignals(True)
        self.table.clear()
        unknown = 0
        old = sum(d.stale for d in scan.devices.values())
        self.show_old.setText(f"Show old entries ({old})")
        self.show_old.setVisible(old > 0)
        for device in sorted(scan.devices.values(), key=lambda d: (d.connected is False, d.name)):
            # An old entry the player ticked stays visible, so it can be unticked again.
            if device.stale and not self.show_old.isChecked() \
                    and not self.service.is_included(device):
                continue
            connected = {True: "yes", False: "no", None: "unknown"}[device.connected]
            if device.stale:
                connected = "old entry"
            item = QTreeWidgetItem(self.table, ["", f"{' '.join(device.name.split())}  [{device.short_guid}]",
                                                connected])
            item.setData(0, Qt.UserRole, device)
            item.setCheckState(0, Qt.Checked if self.service.is_included(device) else Qt.Unchecked)
            component = self.service.component_for(device)
            combo = QComboBox()
            combo.addItem("Not identified - please select…" if not component else "Automatic", "")
            for option in sorted(self.service.hardware.components.values(), key=lambda c: c.full_name):
                combo.addItem(option.full_name, option.id)
            if component:
                combo.setCurrentIndex(combo.findData(component.id))
            else:
                unknown += 1
            combo.currentIndexChanged.connect(
                lambda _, c=combo, d=device: self._override(d, c.currentData()))
            self.table.setItemWidget(item, 3, combo)
            self.table.setItemWidget(item, 4, self._position_box(device))
            label = QLineEdit(self.service.config["custom_names"].get(device.key, ""))
            label.setPlaceholderText("optional name")
            label.editingFinished.connect(lambda w=label, d=device: self._rename(d, w.text()))
            self.table.setItemWidget(item, 5, label)
        self.table.blockSignals(False)
        notes = self.service.position_clashes()
        if unknown:
            notes.append(f"{unknown} controller(s) could not be identified automatically. Please "
                         f"select the matching hardware or provide images later.")
        for device, aircraft in self.service.stranded_bindings():
            names = ", ".join(aircraft[:5]) + ("…" if len(aircraft) > 5 else "")
            notes.append(f"{' '.join(device.name.split())}: bindings for {names} are stored under "
                         f"an old ID [{device.short_guid}], so DCS is probably not using them. "
                         f"Check that aircraft's controls in DCS.")
        self.notice.setText("\n".join(notes))

    # -- position ----------------------------------------------------------------
    def _position_box(self, device):
        box = QComboBox()
        box.setEditable(True)               # any other wording may be typed
        box.setInsertPolicy(QComboBox.NoInsert)
        box.addItems(["", *POSITIONS])
        box.lineEdit().setPlaceholderText("not set")
        box.lineEdit().setMaxLength(POSITION_LENGTH)
        box.setCurrentText(self.service.position(device))
        box.activated.connect(lambda _, b=box, d=device: self._place(d, b.currentText()))
        box.lineEdit().editingFinished.connect(
            lambda b=box, d=device: self._place(d, b.currentText()))
        return box

    def _place(self, device, text):
        before = self.service.position(device)
        self.service.set_position(device.key, text)
        if self.service.position(device) != before:
            self.window.invalidate()
            QTimer.singleShot(0, self.enter)    # after the box has finished emitting

    # -- which row is which physical device ------------------------------------------
    def _find(self):
        if self.reader:
            self._stop_finding("Stopped listening.")
            return
        self.reader = ControllerReader(int(self.window.winId()))
        if self.reader.error or not self.reader.names:
            self._stop_finding(self.reader.error or "No controllers are plugged in.")
            return
        self.detector.reset()
        self.deadline = time.monotonic() + 30
        self.find_button.setText("Listening… press a button (click to stop)")
        self.window.status("Press any button on the device you want to find.")
        self.timer.start()

    def _poll(self):
        if time.monotonic() > self.deadline:
            self._stop_finding("No button was pressed.")
            return
        found = self.detector.feed(time.monotonic(), self.reader.read())
        if not found:
            return
        identity, key = found[0].lower(), found[1]
        name = " ".join(self.reader.names.get(found[0], "that controller").split())
        for index in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(index)
            if item.data(0, Qt.UserRole).guid.lower() == identity:
                self.table.setCurrentItem(item)
                self.table.scrollToItem(item)
                self.table.itemWidget(item, 4).setFocus()
                self._stop_finding(f"{key_label(key)} pressed on the highlighted row: {name}. "
                                   f"Set its position now.")
                return
        self._stop_finding(f"That was {name}, which has no row here (it has no bindings).")

    def _stop_finding(self, message=""):
        self.timer.stop()
        if self.reader:
            self.reader.close()
            self.reader = None
        self.find_button.setText("Which one is which? Press a button on it")
        if message:
            self.window.status(message)

    def hideEvent(self, event):
        self._stop_finding()
        super().hideEvent(event)

    def _clean_up(self):
        dialog = CleanupDialog(self, self.window)
        dialog.exec()
        if dialog.changed:                  # binding files moved: read them again
            self.window.invalidate()
            installation = self.service.current_installation()
            self.window.run_task(
                "Reading DCS bindings again",
                lambda log, progress: self.service.run_scan(installation, log, progress),
                lambda _: self.enter())

    def _show_old_toggled(self, on):
        self.service.config["show_old_entries"] = on
        self.service.config.save()
        self.enter()

    def _recheck(self):
        self.service.refresh_connections()
        self.window.invalidate()
        self.enter()
        self.window.status("Connections checked.")

    # -- custom button boxes -----------------------------------------------------
    def _device(self):
        item = self.table.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def _selected_box(self):
        """The custom box of the selected row, else the only one there is."""
        device = self._device()
        component = self.service.component_for(device) if device else None
        if component and component.custom:
            return component, device
        boxes = self.service.custom_boxes()
        if len(boxes) == 1 and not device:
            return boxes[0], None
        if len(boxes) > 0:
            names = [b.name for b in boxes]
            name, chosen = QInputDialog.getItem(self, "Button box", "Which button box?",
                                                names, 0, False)
            if chosen:
                return boxes[names.index(name)], None
        else:
            self.window.status("You have not made a button box yet.")
        return None, None

    def _open_editor(self, item, device):
        self.window.open_box_tool(item.id if item else "", device.guid if device else "")

    def _new_box(self):
        self._open_editor(None, self._device())

    def _edit_box(self):
        item, device = self._selected_box()
        if item:
            self._open_editor(item, device)

    def _delete_box(self):
        item, _ = self._selected_box()
        if not item:
            return
        question = (f"Delete the button box '{item.name}', its control names and layout? "
                    f"This cannot be undone.")
        if QMessageBox.question(self, "Delete button box", question) != QMessageBox.Yes:
            return
        try:
            self.service.delete_box(item.id)
        except (OSError, ValueError) as exc:
            self.window.warn(f"Could not delete it: {exc}")
            return
        self.window.invalidate()
        self.enter()

    def _export_box(self):
        item, _ = self._selected_box()
        if not item:
            return
        safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in item.name).strip() or "box"
        name, _ = QFileDialog.getSaveFileName(
            self, "Export button box", str(Path.home() / "Documents" / (safe + EXTENSION)),
            f"DCS button box (*{EXTENSION})")
        if not name:
            return
        if not name.lower().endswith(EXTENSION):
            name += EXTENSION
        try:
            self.service.export_box(item.id, Path(name))
        except (OSError, ValueError) as exc:
            self.window.warn(f"Export failed: {exc}")
            return
        self.window.status(f"Exported to {name}. It includes the photo if the box has one.")

    def _import_box(self):
        names, _ = QFileDialog.getOpenFileNames(self, "Import button box", "",
                                                f"DCS button box (*{EXTENSION})")
        notes = []
        for name in names:
            try:
                item, note = self.service.import_box(Path(name))
            except (OSError, ValueError) as exc:
                notes.append(f"{Path(name).name}: {exc}")
                continue
            self.window.status(f"Imported button box '{item.name}'.")
            if note:
                notes.append(note)
        if names:
            self.window.invalidate()
            self.enter()
        if notes:
            self.window.warn("\n\n".join(notes))

    def _toggled(self, item, column):
        if column == 0:
            self.service.set_included(item.data(0, Qt.UserRole), item.checkState(0) == Qt.Checked)
            self.window.invalidate()

    def _override(self, device, component_id):
        self.service.set_override(device.key, component_id)
        self.window.invalidate()
        # Refresh after the dropdown has finished emitting.
        QTimer.singleShot(0, self.enter)

    def _rename(self, device, text):
        names = self.service.config["custom_names"]
        if text.strip():
            names[device.key] = text.strip()
        else:
            names.pop(device.key, None)
        self.service.config.save()
        self.window.invalidate()


class SetupPage(Page):
    title = "Your Setup"
    explanation = ("What do you have for your left hand? Only what you have gets kneeboard pages. "
                   "With both, you choose per aircraft on the next step; helicopters start on the "
                   "collective, everything else on the throttle.")
    ANSWERS = {"throttle": "I have a throttle", "collective": "I have a collective",
               "both": "I have both a throttle and a collective"}
    FOUND = {"throttle": "No collective was found in your devices.",
             "collective": "A collective and no throttle were found in your devices.",
             "both": "A throttle and a collective were found in your devices."}

    def __init__(self, window):
        super().__init__(window)
        self.answers = {}
        for value, text in self.ANSWERS.items():
            choice = QRadioButton(text)
            choice.clicked.connect(lambda _=False, v=value: self._answer(v))
            self.body.addWidget(choice)
            self.answers[value] = choice
        self.found = hint("")
        self.body.addWidget(self.found)
        self.body.addStretch()

    def enter(self):
        self.answers[self.service.hand_controls()].setChecked(True)
        text = self.FOUND[self.service.detected_controls()]
        if not self.service.config["hand_controls"]:
            text += " The answer above is preselected from that; change it if it is wrong."
        self.found.setText(text)

    def _answer(self, value):
        self.service.set_hand_controls(value)
        self.window.invalidate()
        self.enter()

    def ready(self):
        if not self.service.config["hand_controls"]:            # passing the page confirms it
            self.service.set_hand_controls(self.service.hand_controls())
        return ""


class ModulePage(Page):
    title = "Module Review"
    explanation = ("Tick the aircraft to generate. Choose 'Generate and install' to copy pages into "
                   "DCS later. Select a module to inspect its bindings.")
    BOTH = (" Say for each whether you fly it with the throttle, the collective or both: only those "
            "get pages.")

    def __init__(self, window):
        super().__init__(window)
        row = QHBoxLayout()
        row.addWidget(button("Select all", lambda: self._all(True)))
        row.addWidget(button("Select none", lambda: self._all(False)))
        self.reset = button("Reset throttle / collective to defaults", self._reset)
        row.addWidget(self.reset)
        row.addWidget(button("Double bindings…", self._doubles))
        row.addWidget(button("Missing functions…", self._missing))
        row.addStretch()
        self.body.addLayout(row)
        self.warning = hint("", "warning")
        self.body.addWidget(self.warning)
        self.modules = tree(["Module", "Bindings", "Throttle / collective", "After generating",
                             "Double bindings", "Missing functions"])
        fix_column(self.modules, 2, 200)
        fix_column(self.modules, 3, 180)
        self.modules.itemChanged.connect(self._toggled)
        self.modules.currentItemChanged.connect(lambda item, _: self._details(item))
        self.body.addWidget(self.modules, 3)
        self.bindings = tree(["Device", "Input", "Function", "Source"], 2)
        self.body.addWidget(self.bindings, 2)

    def enter(self):
        choose = self.service.chooses_left_hand()       # with only one there is nothing to ask
        self.intro.setText(self.explanation + (self.BOTH if choose else ""))
        self.reset.setVisible(choose)
        self.modules.setColumnHidden(2, not choose)
        self.modules.blockSignals(True)
        self.modules.clear()
        for module in self.service.scan.modules:
            state = self.window.module_state(module)
            item = QTreeWidgetItem(self.modules, [module.name, str(module.count())])
            item.setData(0, Qt.UserRole, module)
            item.setCheckState(0, Qt.Checked if state["selected"] else Qt.Unchecked)
            if choose:
                hand = QComboBox()
                for value, text in LEFT_HAND.items():
                    hand.addItem(text, value)
                hand.setCurrentIndex(hand.findData(self.service.left_hand(module)))
                hand.currentIndexChanged.connect(
                    lambda _, c=hand, m=module: self._set_hand(m, c.currentData()))
                self.modules.setItemWidget(item, 2, hand)
            combo = QComboBox()
            combo.addItem("Generate only", False)
            combo.addItem("Generate and install", True)
            combo.setCurrentIndex(1 if state["install"] else 0)
            combo.currentIndexChanged.connect(
                lambda _, c=combo, m=module: self.window.set_module_state(m, install=c.currentData()))
            self.modules.setItemWidget(item, 3, combo)
        self.modules.blockSignals(False)
        self.bindings.clear()
        self._count()

    def _count(self):
        self.window.refresh_axes()
        found = [c for c in self.service.double_bindings() if c.serious]
        advised = [m for m in self.service.missing_functions() if m.important]
        theme = self.service.config["theme"]
        self.marked = {}
        for index in range(self.modules.topLevelItemCount()):
            item = self.modules.topLevelItem(index)
            mine = [c for c in found if c.module == item.data(0, Qt.UserRole).folder]
            item.setText(4, f"⚠ {len(mine)}" if mine else "none")
            item.setForeground(4, QColor(colour(theme, "warn" if mine else "muted")))
            item.setToolTip(4, "\n".join(c.subject for c in mine[:12]))
            module = item.data(0, Qt.UserRole)
            open_ = [m.subject for m in advised if m.module == module.folder]
            item.setText(5, str(len(open_)) if open_ else "none" if module.functions else "unknown")
            item.setForeground(5, QColor(colour(theme, "warn" if open_ else "muted")))
            item.setToolTip(5, "\n".join(open_) if module.functions else
                            "DCS's own list of functions for this aircraft could not be read.")
        for conflict in found:
            for where in conflict.inputs:
                self.marked.setdefault((conflict.module, *where), []).append(conflict.subject)
        self.warning.setText(
            f"⚠ {len(found)} double binding(s) in {len({c.module for c in found})} aircraft. "
            f"Press 'Double bindings…' to see them." if found else "")
        self.warning.setVisible(bool(found))

    def _doubles(self):
        item = self.modules.currentItem()
        DoublesDialog(self, self.window, item.data(0, Qt.UserRole) if item else None).exec()
        if self.service.scan:
            self._count()
            self._details(self.modules.currentItem())

    def _missing(self):
        item = self.modules.currentItem()
        MissingDialog(self, self.window, item.data(0, Qt.UserRole) if item else None).exec()
        if self.service.scan:
            self._count()
            self._details(self.modules.currentItem())

    def _toggled(self, item, column):
        if column == 0:
            self.window.set_module_state(item.data(0, Qt.UserRole),
                                         selected=item.checkState(0) == Qt.Checked)

    def _set_hand(self, module, value):
        self.service.set_left_hand(module, value)
        self.window.invalidate()
        self._details(self.modules.currentItem())

    def _reset(self):
        self.service.reset_left_hands()
        self.window.invalidate()
        self.enter()
        self.window.status("Helicopters use the collective, others the throttle.")

    def _all(self, selected):
        for index in range(self.modules.topLevelItemCount()):
            self.modules.topLevelItem(index).setCheckState(0, Qt.Checked if selected else Qt.Unchecked)

    def _details(self, item):
        self.bindings.clear()
        if not item:
            return
        module = item.data(0, Qt.UserRole)
        for device in self.service.included_devices(module):
            label = self.service.device_label(device)
            for binding in sorted(module.bindings[device.key], key=lambda b: key_sort(b.key)):
                modifiers = "".join(f"{key_label(m) if m.startswith('JOY_') else m} + "
                                    for m in binding.modifiers)
                row = QTreeWidgetItem(self.bindings, [
                    label, modifiers + key_label(binding.key), binding.action,
                    "yours" if binding.source == "user" else "DCS default"])
                doubled = getattr(self, "marked", {}).get((module.folder, device.key, binding.key))
                if doubled:
                    row.setText(3, f"⚠ double · {row.text(3)}")
                    for column in range(4):
                        row.setForeground(column, QColor(colour(self.service.config["theme"], "warn")))
                        row.setToolTip(column, "Double binding: " + ", ".join(doubled))

    def ready(self):
        return "" if self.window.selected_modules() else "Tick at least one module."
