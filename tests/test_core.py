"""Core tests against a synthetic DCS tree (no real installation needed)."""
import io
import json
import math
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from dcskb.core import combined, missing, panel, schematics, setups, update
from dcskb.core import backup, cleanup, images, installer, luatable, reminder
from dcskb.core.detect import connected_devices, detect_installations
from dcskb.core.gripmap import suggest, translate
from dcskb.core.guide import build_labels
from dcskb.core.hardware import HardwareDatabase, Item
from dcskb.core.livepad import PressDetector, State
from dcskb.core.models import Binding, DcsInstallation, Device, Module, ScanResult
from dcskb.core.naming import key_label
from dcskb.core.parser import Scanner, apply_diff, mark_connections
from dcskb.core.render import PageSet, Row, render_pages
from dcskb.core.service import KneeboardService
from dcskb.core.storage import Config

GUID = "{11111111-2222-3333-4444-555555555555}"
STICK = f"Joystick - HOTAS Warthog {GUID}"

DIFF = """local diff = {
    ["keyDiffs"] = {
        ["d1"] = { ["name"] = "Weapon Release", ["added"] = { [1] = { ["key"] = "JOY_BTN2" } } },
        ["d2"] = { ["name"] = "Trim Up", ["added"] = { [1] = { ["key"] = "JOY_BTN5",
                     ["reformers"] = { [1] = "JOY_BTN4" } } } },
        ["d3"] = { ["name"] = "Old Default", ["removed"] = { [1] = { ["key"] = "JOY_BTN1" } } },
    },
}
return diff
"""

DEFAULT_LUA = r"""
local cockpit = folder.."../../../Cockpit/"
dofile(cockpit.."devices.lua")
return {
  keyCommands = {
    {combos = {{key = 'JOY_BTN1'}}, down = iCommandX, name = _('Old Default'), category = _('HOTAS')},
    {combos = {{key = 'JOY_BTN7'}}, down = devices.THING + 1, name = _('Lights 10\%'), category = _('HOTAS')},
    {combos = {{key = 'JOY_BTN_POV1_U'}}, name = _('View Up'), category = _('View')},
    {name = _('Unbound'), category = {_('HOTAS')}},
  },
  axisCommands = {
    {combos = defaultDeviceAssignmentFor('roll'), action = iCommandPlaneRoll, name = _('Roll')},
  },
}
"""


@pytest.fixture
def dcs(tmp_path):
    saved = tmp_path / "Saved Games" / "DCS"
    joystick = saved / "Config" / "Input" / "FA-18C_hornet" / "joystick"
    joystick.mkdir(parents=True)
    (joystick / f"{STICK}.diff.lua").write_text(DIFF)
    (joystick / f"Broken Thing {GUID}.diff.lua").write_text("local diff = {{{")
    (joystick / "Template Only.diff.lua").write_text(DIFF)
    (joystick / f"3Dconnexion KMJ Emulator {GUID}.diff.lua").write_text(DIFF)

    install = tmp_path / "DCS World"
    profile = install / "Mods" / "aircraft" / "FA-18C"
    (profile / "Input" / "FA-18C" / "joystick").mkdir(parents=True)
    (profile / "entry.lua").write_text(
        "InputProfiles =\n{\n ['FA-18C_hornet'] = current_mod_path .. '/Input/FA-18C/',\n}\n")
    (profile / "Input" / "FA-18C" / "joystick" / "default.lua").write_text(DEFAULT_LUA)
    return DcsInstallation("DCS", saved, install)


def actions(module, key):
    return {(b.key, b.action, b.source) for b in module.bindings[key]}


def test_lua_data_parser():
    table = luatable.parse('return {a = 1, ["b"] = {"x", -2.5, true}, } -- c')
    assert table["a"] == 1
    assert luatable.as_list(table["b"]) == ["x", -2.5, True]
    with pytest.raises(luatable.LuaParseError):
        luatable.parse('return os.execute("calc")')


def test_diff_moves_combo_away_from_default():
    commands = [{"name": "A", "category": "", "combos": [{"key": "JOY_BTN1", "reformers": ()}]},
                {"name": "B", "category": "", "combos": []}]
    apply_diff(commands, {"x": {"name": "B", "added": {1: {"key": "JOY_BTN1"}}}})
    assert commands[0]["combos"] == []
    assert commands[1]["combos"][0]["key"] == "JOY_BTN1"


def test_scan_merges_defaults_and_survives_bad_files(dcs):
    result = Scanner(dcs).scan()
    module = result.modules[0]
    assert (module.name, module.kneeboard_id) == ("F/A-18C", "FA-18C_hornet")
    broken = f"Broken Thing {GUID}"
    assert sorted(module.bindings) == [broken, STICK]    # template and emulator skipped
    assert any("corrupted" in w for w in result.warnings)
    assert {b.source for b in module.bindings[broken]} == {"default"}   # recovery
    found = actions(module, STICK)
    assert ("JOY_BTN2", "Weapon Release", "user") in found
    assert ("JOY_BTN7", r"Lights 10\%", "default") in found or \
        ("JOY_BTN7", "Lights 10%", "default") in found
    assert ("JOY_X", "Roll", "default") in found
    assert not any(a in ("Old Default", "View Up", "Unbound") for _, a, _ in found)
    modified = next(b for b in module.bindings[STICK] if b.action == "Trim Up")
    assert modified.modifiers == ("JOY_BTN4",)


def test_scan_without_install_folder(dcs):
    dcs.install_dir = None
    module = Scanner(dcs).scan().modules[0]
    assert {b.source for b in module.bindings[STICK]} == {"user"}


def test_lua_sandbox_cannot_reach_system(dcs, tmp_path):
    marker = tmp_path / "owned.txt"
    default = dcs.install_dir / "Mods/aircraft/FA-18C/Input/FA-18C/joystick/default.lua"
    default.write_text(f"io.open([[{marker}]], 'w') os.execute('calc') python.eval('1') "
                       "return {keyCommands = {}}")
    Scanner(dcs).scan()
    assert not marker.exists()


def test_missing_installation_and_log(tmp_path):
    assert detect_installations(tmp_path) == []
    assert connected_devices(DcsInstallation("DCS", tmp_path)) is None
    result = Scanner(DcsInstallation("DCS", tmp_path, None)).scan()
    assert result.modules == [] and result.warnings


def test_hardware_identification():
    database = HardwareDatabase()
    assert database.identify("Joystick - HOTAS Warthog").id == "tm_warthog_stick"
    assert database.identify("Throttle - HOTAS Warthog").kind == "throttle"
    assert database.identify("F16 MFD 2").kind == "mfd"
    assert database.identify("LEFT VPC Rotor TCS PLUS").slot == "collective"
    assert database.identify("Generic   USB  Joystick") is None
    base = database.identify("WINWING Orion Joystick Base 2 + JGRIP-F16")
    assert database.suggest_grip(base, "WINWING Orion Joystick Base 2 + JGRIP-F16") == "grip_ww_f16ex"


def test_bad_hardware_pack_is_ignored(tmp_path):
    (tmp_path / "bad.json").write_text('{"components": [{"id": "x", "name": "x", "match": ["("]}]}')
    database = HardwareDatabase(tmp_path)
    assert database.warnings and "x" not in database.components


def test_corrupt_config_is_backed_up(tmp_path):
    (tmp_path / "config.json").write_text("{not json")
    config = Config(tmp_path)
    assert config.warning and config["theme"] == "dark"
    assert list(tmp_path.glob("config.corrupt-*.json"))
    config.save()
    assert json.loads((tmp_path / "config.json").read_text())["schema"] == 1


def test_installer_never_overwrites_without_choice(tmp_path):
    source = tmp_path / "new.png"
    source.write_bytes(b"new")
    target = tmp_path / "kb" / "page.png"
    target.parent.mkdir()
    target.write_bytes(b"old")
    manifest = tmp_path / "installed.json"

    items = installer.plan([(source, target)])
    assert items[0].status == "conflict" and items[0].resolution == installer.SKIP
    assert installer.execute(items, manifest)["skipped"] and target.read_bytes() == b"old"

    items[0].resolution = installer.RENAME
    installer.execute(items, manifest)
    assert (target.parent / "page (2).png").read_bytes() == b"new"
    assert target.read_bytes() == b"old"

    items[0].resolution = installer.REPLACE
    assert installer.execute(items, manifest)["replaced"] and target.read_bytes() == b"new"
    assert installer.stale_files(manifest, {target.parent}, set()).count(target) == 1
    target.write_bytes(b"user edit")
    assert target not in installer.stale_files(manifest, {target.parent}, set())


def test_installer_file_appearing_after_plan_is_kept(tmp_path):
    source = tmp_path / "a.png"
    source.write_bytes(b"a")
    items = installer.plan([(source, tmp_path / "b.png")])
    (tmp_path / "b.png").write_bytes(b"late")
    assert installer.execute(items, tmp_path / "m.json")["skipped"]
    assert (tmp_path / "b.png").read_bytes() == b"late"


def test_end_to_end_generate_and_install(dcs, tmp_path):
    config = Config(tmp_path / "home")
    config["output_dir"] = str(tmp_path / "out")
    service = KneeboardService(config)
    service.installations = [dcs]
    service.run_scan(dcs, log=lambda m: None)
    module = service.scan.modules[0]

    results = service.generate([module], log=lambda m: None)
    assert results[0].files and len(results[0].files) == len(results[0].labels)
    with Image.open(results[0].files[0]) as page:
        assert page.size == (1536, 2048)
    text = (tmp_path / "out" / "GripAssignments.txt").read_text()
    assert "F/A-18C\nStick Grip: TM Warthog Grip\nCollective Grip: None" in text

    unrelated = tmp_path / "out" / "FA-18C_hornet" / "my notes.png"
    unrelated.write_bytes(b"keep")
    service.generate([module], log=lambda m: None)
    assert unrelated.read_bytes() == b"keep"

    plan = service.install_plan(results)
    installer.execute(plan, service.install_manifest)
    assert list((dcs.kneeboard_dir / "FA-18C_hornet").glob("DCSKB_*.png"))
    assert {i.status for i in service.install_plan(results)} == {"identical"}

    device = service.scan.devices[STICK]
    service.set_grip(module, device, "grip_virpil_alpha_prime")
    profile = service.profile(module, device)
    assert profile.controls == {} and profile.layout == ""   # not the factory grip
    assert "Virpil Alpha Prime" in service.grip_assignment_text([module])
    assert Config(tmp_path / "home")["grips"]["FA-18C_hornet"][STICK] == "grip_virpil_alpha_prime"


def test_upload_and_photo_callouts(tmp_path):
    config = Config(tmp_path)
    store = images.ImageStore(config)
    source = tmp_path / "panel.webp"
    Image.new("RGB", (900, 700), "grey").save(source)
    path = store.upload("dev:My Panel", source)
    assert store.selected("dev:My Panel") == path and path.suffix == ".png"
    (tmp_path / "fake.png").write_bytes(b"not an image")
    with pytest.raises(ValueError):
        store.upload("dev:My Panel", tmp_path / "fake.png")
    with pytest.raises(ValueError):
        store.upload("dev:My Panel", tmp_path / "config.json")

    rows = [Row(f"JOY_BTN{n}", "", [f"Function {n}"]) for n in range(1, 61)]
    spec = PageSet("Test", "Panel", "", rows, image=path,
                   hotspots={"JOY_BTN1": [0.2, 0.2], "JOY_BTN2": [0.8, 0.8]})
    assert len(render_pages(spec, "night")) >= 2


def test_downloads_refuse_private_addresses():
    for url in ("file:///c:/windows/win.ini", "http://127.0.0.1/x.png", "http://192.168.1.1/"):
        with pytest.raises(ValueError):
            images.assert_public_url(url)


def test_key_labels():
    assert key_label("JOY_BTN12") == "Btn 12"
    assert key_label("JOY_BTN_POV1_UL") == "POV1 Up-Left"


def test_custom_button_box(dcs, tmp_path):
    config = Config(tmp_path / "home")
    config["output_dir"] = str(tmp_path / "out")
    service = KneeboardService(config)
    service.run_scan(dcs, log=lambda m: None)
    module = service.scan.modules[0]
    device = service.scan.devices[STICK]

    box = Item(service.hardware.new_custom_id(), "My Panel", controls={"JOY_BTN2": "Red guard"},
               panel={"JOY_BTN2": [0.3, 0.3, "toggle"], "JOY_BTN5": [2, -1, "nonsense"]})
    service.save_box(box, device, auto_match=True)

    reloaded = KneeboardService(Config(tmp_path / "home"))
    saved = reloaded.custom_boxes()[0]
    assert saved.panel["JOY_BTN5"] == [1.0, 0.0, "button"]            # sanitised
    assert reloaded.hardware.identify(device.name).id == box.id       # beats built-in rule
    spec = service.page_set(module, device)
    assert spec.hardware == "My Panel" and spec.panel and spec.names["JOY_BTN2"] == "Red guard"
    assert service.generate([module], log=lambda m: None)[0].files

    photo = tmp_path / "box.jpg"
    Image.new("RGB", (800, 600), "black").save(photo)
    service.save_box(box, device, True, photo, {"JOY_BTN2": [0.5, 0.5]})
    assert service.page_set(module, device).hotspots == {"JOY_BTN2": [0.5, 0.5]}
    service.save_box(box, device, True, service.images.selected(f"hw:{box.id}"), {})
    assert service.page_set(module, device).hotspots == {}

    with pytest.raises(ValueError):
        service.save_box(Item(box.id, "  "), device, True)
    with pytest.raises(ValueError):
        service.delete_box("tm_cougar_mfd")                           # built-ins are safe
    service.delete_box(box.id)
    assert not service.custom_boxes()
    assert service.component_for(device).id == "tm_warthog_stick"


def test_guide_layout_groups_switches_and_keeps_every_binding(tmp_path):
    rows = [Row("JOY_BTN7", "TMS Up", ["Sensor Fwd"]), Row("JOY_BTN9", "TMS Down", ["Sensor Aft"]),
            Row("JOY_BTN2", "Release", ["Pickle", "[LShift] + Zoom"]), Row("JOY_BTN40", "", ["Spare"])]
    points = {"JOY_BTN7": [0.4, 0.3], "JOY_BTN9": [0.4, 0.3], "JOY_BTN2": [0.6, 0.2]}
    labels = {label.title: label for label in build_labels(rows, points)}
    hat = labels["Target management switch (TMS)"]
    assert [text for _, text in hat.lines] == ["Sensor Fwd", "Sensor Aft"]
    assert labels["Release"].lines == [("", "Pickle")]          # combo goes to the red notes

    drawing = tmp_path / "drawing.png"
    Image.new("RGB", (600, 700), "white").save(drawing)
    spec = PageSet("Jet", "Stick", "", rows, views=[(drawing, points), (drawing, {})])
    assert len(render_pages(spec, "day", "guide")) == 1         # unmarked drawing adds no page
    many = [Row(f"JOY_BTN{n}", f"Control {n}", ["A rather long function name " * 3])
            for n in range(1, 61)]
    crowded = PageSet("Jet", "Box", "", many, views=[(drawing, {r.key: [0.5, 0.5] for r in many})])
    assert len(render_pages(crowded, "night", "guide")) > 1     # overflow continues
    assert render_pages(PageSet("Jet", "Box", "", many), "day", "guide")   # no drawing: table


def test_hotspots_per_drawing_and_old_format(tmp_path):
    config = Config(tmp_path)
    service = KneeboardService(config)
    config["hotspots"]["x"] = {"image": "a.png", "points": {"JOY_BTN1": [0.1, 0.1]}}
    assert list(service.hotspot_views("x")) == ["a.png"]
    service.write_hotspots("x", "b.png", {"JOY_BTN2": [0.2, 0.2]})
    assert sorted(service.hotspot_views("x")) == ["a.png", "b.png"]
    service.write_hotspots("x", "a.png", {})
    service.write_hotspots("x", "b.png", {})
    assert "x" not in config["hotspots"]


def test_grip_numbers_translate_names_and_callouts(dcs, tmp_path):
    service = KneeboardService(Config(tmp_path / "home"))
    service.run_scan(dcs, log=lambda m: None)
    module, device = service.scan.modules[0], service.scan.devices[STICK]
    service.set_override(STICK, "moza_ab9")
    service.set_grip(module, device, "grip_tm_warthog")
    controls = service.profile(module, device).controls          # built-in AB9 map
    assert controls["JOY_BTN28"] == "Trim Hat Up" and "JOY_BTN_POV1_U" not in controls
    assert controls["JOY_BTN2"] == "Weapon Release"

    service.set_grip(module, device, "grip_virpil_alpha_prime")
    assert service.profile(module, device).controls == {}        # unknown: no guessing
    picture = tmp_path / "grip.png"
    Image.new("RGB", (700, 700), "white").save(picture)
    stored = service.images.upload("grip:grip_virpil_alpha_prime", picture)
    on_ab9 = service.profile(module, device)
    service.save_callouts(on_ab9, {"JOY_BTN2": "Pickle", "JOY_BTN3": "Pinky"}, stored,
                          {"JOY_BTN2": [0.5, 0.5]})
    service.set_override(STICK, "virpil_warbrd_base")            # grip moves to another base
    moved = service.profile(module, device)
    assert moved.controls == {} and service.views(moved) == []   # until numbers are confirmed
    service.set_grip_numbers(moved, {"JOY_BTN2": "JOY_BTN7", "JOY_BTN3": ""})
    moved = service.profile(module, device)
    assert moved.controls == {"JOY_BTN7": "Pickle"}
    assert service.views(moved) == [(stored, {"JOY_BTN7": [0.5, 0.5]})]


def test_translate_and_suggest():
    assert translate({"A": 1, "B": 2, "C": 3}, {"A": "B", "C": ""}) == {"B": 1}

    def bound(**actions):
        return [Binding(key, action) for action, key in actions.items()]

    modules = [Module(f"m{i}", "m", "m", {"ref": bound(Fire="JOY_BTN1", Hat="JOY_BTN_POV1_U"),
                                          "dev": bound(Fire="JOY_BTN1", Hat=key)})
               for i, key in enumerate(("JOY_BTN28", "JOY_BTN28", "JOY_BTN28", "JOY_BTN5"))]
    found = suggest(modules, ["ref"], "dev")
    assert found["JOY_BTN_POV1_U"] == ("JOY_BTN28", 3, 4)
    assert "JOY_BTN_POV1_U" not in suggest(modules[1:], ["ref"], "dev")       # only 2 of 3
    assert found["JOY_BTN1"] == ("JOY_BTN1", 4, 4)


def test_export_and_import_button_box(tmp_path):
    maker = KneeboardService(Config(tmp_path / "a"))
    box = Item(maker.hardware.new_custom_id(), "Radio Panel", match=[r"^My\ Box\ \(v2\)$"],
               controls={"JOY_BTN1": "COMM 1"}, panel={"JOY_BTN1": [0.2, 0.2, "rotary"]})
    maker.hardware.save_custom(box)
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (800, 600), "navy").save(photo)
    stored = maker.images.upload(f"hw:{box.id}", photo)
    maker.write_hotspots(f"hw:{box.id}", stored, {"JOY_BTN1": [0.4, 0.4]})
    shared = tmp_path / "radio.dcsbox"
    maker.export_box(box.id, shared)

    other = KneeboardService(Config(tmp_path / "b"))
    item, note = other.import_box(shared)
    assert not note and item.id != box.id and item.controls == {"JOY_BTN1": "COMM 1"}
    assert other.hardware.identify("My Box (v2)").id == item.id
    copied = other.images.selected(f"hw:{item.id}")
    assert other.hotspot_views(f"hw:{item.id}")[str(copied)] == {"JOY_BTN1": [0.4, 0.4]}
    again, note = other.import_box(shared)                 # same name twice
    assert again.name == "Radio Panel (2)" and note
    with pytest.raises(ValueError):
        maker.export_box("tm_cougar_mfd", tmp_path / "no.dcsbox")


def test_import_rejects_bad_files(tmp_path):
    service = KneeboardService(Config(tmp_path / "home"))
    bad = tmp_path / "x.dcsbox"
    bad.write_bytes(b"not a zip")
    with pytest.raises(ValueError):
        service.import_box(bad)
    for body in ("[]", '{"type": "other"}', "{broken",
                 '{"type": "dcs-button-box", "schema": 1, "name": ""}'):
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("box.json", body)
        with pytest.raises(ValueError):
            service.import_box(bad)
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("box.json", '{"type":"dcs-button-box","schema":1,"name":"n",'
                                     '"device_name":"Joystick - HOTAS Warthog"}')
        archive.writestr("../evil.txt", "x")
    item, note = service.import_box(bad)
    assert item.match == [] and "already recognised" in note      # cannot hijack hardware
    assert not list(tmp_path.rglob("evil.txt"))
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("box.json", '{"type":"dcs-button-box","schema":1,"name":"p"}')
        archive.writestr("photo.png", b"junk")
    before = len(service.custom_boxes())
    with pytest.raises(ValueError):
        service.import_box(bad)
    assert len(service.custom_boxes()) == before                  # nothing half-imported


def test_owned_grips_limit_choices(dcs, tmp_path):
    service = KneeboardService(Config(tmp_path / "home"))
    service.run_scan(dcs, log=lambda m: None)
    module, device = service.scan.modules[0], service.scan.devices[STICK]
    everything = len(service.hardware.grips_for("stick"))
    assert len(service.grip_choices("stick")) == everything

    service.set_grip_owned("grip_virpil_alpha", True)
    assert [g.id for g, _ in service.grip_choices("stick")] == ["grip_virpil_alpha"]
    assert len(service.grip_choices("collective")) > 1          # none ticked: show all
    assert service.grip_id(module, device) == "grip_virpil_alpha"   # only one it can be

    service.set_grip(module, device, "grip_tm_f18")             # an earlier choice is kept
    offered = {g.id: owned for g, owned in service.grip_choices("stick", "grip_tm_f18")}
    assert offered == {"grip_virpil_alpha": True, "grip_tm_f18": False}
    service.set_grip_owned("grip_virpil_alpha", False)
    assert Config(tmp_path / "home")["owned_grips"] == []


def test_reviewed_photo_ends_the_search(tmp_path, monkeypatch):
    store = images.ImageStore(Config(tmp_path))
    buffer = io.BytesIO()
    Image.new("RGB", (800, 800), "teal").save(buffer, "PNG")
    monkeypatch.setattr(images, "fetch", lambda url, session, limit=0: buffer.getvalue())

    class Unwanted(images.ImageProvider):
        def search(self, item, session):
            raise AssertionError("must not be asked")

    item = Item("x", "Thing", image_urls=["https://example.com/thing.png"])
    got = store.acquire("hw:x", item, providers=[images.ReviewedPhotoProvider(), Unwanted()])
    assert len(got) == 1 and store.selected("hw:x") == got[0]


def test_grip_reminder_pdf(dcs, tmp_path):
    config = Config(tmp_path / "home")
    config["output_dir"] = str(tmp_path / "out")
    service = KneeboardService(config)
    service.run_scan(dcs, log=lambda m: None)
    module = service.scan.modules[0]
    target = tmp_path / "desktop" / reminder.FILE_NAME

    service.generate([module], log=lambda m: None)
    assert target.read_bytes().startswith(b"%PDF")
    assert service.grip_assignments([module]) == [("F/A-18C", "TM Warthog Grip", "None")]
    assert service.write_grip_reminder([module]) == target          # replaces its own file

    target.write_bytes(b"someone else's file")
    other = service.write_grip_reminder([module])
    assert other != target and target.read_bytes() == b"someone else's file"
    assert service.write_grip_reminder([module]) == other           # does not pile up copies
    many = [(f"Module {n}", "Throttle", "A", "B") for n in range(80)]
    assert len(reminder.render([("Planes", many), ("Helicopters", many[:3])])) > 1
    assert len(reminder.render([("Planes", []), ("Helicopters", [])])) == 1


def test_reminder_keeps_grip_of_a_base_left_out_of_the_pages(dcs, tmp_path):
    service = KneeboardService(Config(tmp_path / "home"))
    service.run_scan(dcs, log=lambda m: None)
    module, device = service.scan.modules[0], service.scan.devices[STICK]
    service.set_grip(module, device, "grip_virpil_alpha")
    for other in list(service.scan.devices.values()):
        service.set_included(other, False)
    assert service.grip_assignments([module]) == [("F/A-18C", "Virpil Alpha", "None")]


def test_old_ids_of_a_controller_are_flagged():
    def device(guid, used):
        return Device(f"Stick {{{guid}}}", "Stick", guid, last_used=used)

    devices = {d.guid: d for d in (device("AAA", 1), device("BBB", 5), device("CCC", 3))}
    mark_connections(devices, set())                      # none attached: keep the newest
    assert [g for g, d in devices.items() if not d.stale] == ["BBB"]
    mark_connections(devices, {"Stick {aaa}"})            # attached one wins, any letter case
    assert devices["AAA"].connected and not devices["AAA"].stale
    assert devices["BBB"].stale and devices["CCC"].stale
    mark_connections(devices, {"Stick {AAA}", "Stick {CCC}"})     # two real twins
    assert not devices["CCC"].stale and devices["BBB"].stale
    mark_connections(devices, None)                       # unknown: hide nothing
    assert not any(d.stale for d in devices.values())


def test_windows_attachment_beats_the_log(dcs, monkeypatch):
    monkeypatch.setattr("dcskb.core.detect.attached_controllers",
                        lambda: [("Joystick - HOTAS Warthog", GUID.strip("{}"))])
    result = Scanner(dcs).scan()
    assert result.devices[STICK].connected is True
    assert list(result.devices).count(STICK) == 1         # no second entry for the same ID


def test_one_entry_per_controller_whatever_the_letter_case(dcs, monkeypatch):
    mixed = "{ABCDEF00-1111-11ea-8001-444553540000}"
    first = dcs.input_dir / "FA-18C_hornet" / "joystick"
    (first / f"Pad {mixed}.diff.lua").write_text(DIFF)
    # A second aircraft where this controller has only default bindings.
    second = dcs.input_dir / "Su-27" / "joystick"
    second.mkdir(parents=True)
    (second / f"{STICK}.diff.lua").write_text(DIFF)
    (dcs.install_dir / "Mods/aircraft/FA-18C/entry.lua").write_text(
        "InputProfiles =\n{\n ['FA-18C_hornet'] = current_mod_path .. '/Input/FA-18C/',\n"
        " ['su-27'] = current_mod_path .. '/Input/FA-18C/',\n}\n")
    monkeypatch.setattr("dcskb.core.detect.attached_controllers",
                        lambda: [("Pad", mixed.strip("{}").upper())])
    result = Scanner(dcs).scan()
    assert [k for k in result.devices if k.startswith("Pad ")] == [f"Pad {mixed}"]
    assert all(k == f"Pad {mixed}" for m in result.modules for k in m.bindings if k.startswith("Pad "))


def test_bindings_left_under_an_old_id_are_reported(tmp_path):
    service = KneeboardService(Config(tmp_path))
    old = Device("Collective {OLD}", "Collective", "OLD", connected=False, stale=True)
    new = Device("Collective {NEW}", "Collective", "NEW", connected=True)
    bound = [Binding("JOY_BTN1", "Fire")]
    apache = Module("a", "Apache", "a", {old.key: bound})
    shark = Module("k", "Shark", "k", {old.key: bound, new.key: bound})
    service.scan = ScanResult(None, [apache, shark], {old.key: old, new.key: new})
    assert service.stranded_bindings() == [(old, ["Apache"])]
    new.connected = False
    assert service.stranded_bindings() == []


def test_cleanup_moves_copies_and_restores(tmp_path):
    saved = tmp_path / "DCS"
    root = saved / "Config" / "Input"
    old, new = "{AAAAAAAA-0000-11ea-8001-444553540000}", "{BBBBBBBB-0000-11ea-8001-444553540000}"

    def put(aircraft, key, text):
        path = root / aircraft / "joystick" / f"{key}.diff.lua"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    apache_old = put("AH-64D_BLK_II_PLT", f"Collective {old}", "apache")
    shark_old = put("ka-50", f"Collective {old}", "old shark")
    shark_new = put("ka-50", f"Collective {new}", "new shark")
    other = put("ka-50", "Stick {CCCCCCCC-0000-11ea-8001-444553540000}", "unplugged stick")
    (root / "AH-64D_BLK_II_PLT" / "modifiers.lua").write_text(f"device = Collective {old}")
    installation = DcsInstallation("DCS", saved)
    attached = {f"Collective {new.upper()}"}

    assert cleanup.inventory(installation, None) == []          # unknown: touch nothing
    found = cleanup.inventory(installation, attached)
    stale = [c for c in found if c.device.stale]
    assert [c.device.name for c in stale] == ["Collective"] and len(found) == 2
    assert stale[0].aircraft_only_here == ["AH-64D (Pilot)"]

    backup, report = cleanup.clean(installation, stale, transfer=True)
    copied = root / "AH-64D_BLK_II_PLT" / "joystick" / f"{stale[0].successor}.diff.lua"
    assert copied.read_text() == "apache" and not apache_old.exists() and not shark_old.exists()
    assert shark_new.read_text() == "new shark" and other.exists()
    assert not report["failed"] and report["notes"]               # modifier warning
    assert backup.parent.name == cleanup.BACKUP_FOLDER and cleanup.backups(installation) == [backup]

    result = cleanup.restore(installation, backup)
    assert apache_old.read_text() == "apache" and shark_old.read_text() == "old shark"
    assert not copied.exists() and not result["failed"]
    assert cleanup.backups(installation) == []


def test_cleanup_restore_never_replaces_newer_files(tmp_path):
    saved = tmp_path / "DCS"
    path = saved / "Config/Input/ka-50/joystick/Pad {AAAAAAAA-0000-11ea-8001-444553540000}.diff.lua"
    path.parent.mkdir(parents=True)
    path.write_text("before")
    installation = DcsInstallation("DCS", saved)
    backup, _ = cleanup.clean(installation, cleanup.inventory(installation, set()), transfer=True)
    assert not path.exists()
    path.write_text("made by DCS later")
    result = cleanup.restore(installation, backup)
    assert path.read_text() == "made by DCS later" and result["kept"]
    assert cleanup.backups(installation) == [backup]              # still restorable

    record = backup / cleanup.RECORD
    record.write_text(json.dumps({"moved": ["../../evil.diff.lua"]}))
    assert cleanup.restore(installation, backup)["failed"]


def test_throttle_or_collective_per_module(tmp_path):
    service = KneeboardService(Config(tmp_path))
    names = {"T": "Throttle - HOTAS Warthog", "C": "LEFT VPC Rotor TCS PLUS",
             "S": "Joystick - HOTAS Warthog"}
    devices = {k: Device(f"{v} {{{k}}}", v, k, connected=True) for k, v in names.items()}
    bound = {d.key: [Binding("JOY_BTN1", "Fire")] for d in devices.values()}
    apache, hornet = Module("AH-64D_BLK_II_PLT", "AH-64D", "a", dict(bound)), \
        Module("FA-18C_hornet", "F/A-18C", "f", dict(bound))
    service.scan = ScanResult(None, [apache, hornet], {d.key: d for d in devices.values()})
    service.config["grips"] = {apache.folder: {devices["C"].key: "grip_virpil_apache"}}

    def used(module):
        return sorted(d.guid for d in service.included_devices(module))

    # Not answered yet: both were found, so helicopters default to the collective.
    assert service.hand_controls() == "both" and service.chooses_left_hand()
    assert used(apache) == ["C", "S"] and used(hornet) == ["S", "T"]
    assert "Apache" in service.grip_assignments([apache])[0][2]

    service.set_left_hand(hornet, "both")
    assert used(hornet) == ["C", "S", "T"]
    service.set_hand_controls("throttle")
    assert not service.chooses_left_hand()
    assert used(apache) == ["S", "T"] and used(hornet) == ["S", "T"]
    assert service.grip_assignments([apache])[0][2] == "None"
    assert Config(tmp_path)["hand_controls"] == "throttle"      # remembered

    service.set_hand_controls("collective")
    assert not service.chooses_left_hand()
    assert used(apache) == ["C", "S"] and used(hornet) == ["C", "S"]

    service.set_hand_controls("both")
    assert service.left_hand(hornet) == "both"                  # the earlier choice survived
    service.reset_left_hands()
    assert (service.left_hand(apache), service.left_hand(hornet)) == ("collective", "throttle")

    throttle = service.scan.devices.pop(devices["T"].key)
    service.config["hand_controls"] = ""
    assert service.hand_controls() == service.left_hand(hornet) == "collective"
    service.scan.devices[throttle.key] = throttle
    del service.scan.devices[devices["C"].key]
    assert not service.has_collective() and service.left_hand(apache) == "throttle"


@pytest.mark.parametrize("old, new", [(True, "both"), (False, "throttle"), (None, "")])
def test_collective_answer_of_older_versions_is_kept(tmp_path, old, new):
    (tmp_path / "config.json").write_text(json.dumps({"has_collective": old}))
    config = Config(tmp_path)
    assert config["hand_controls"] == new and "has_collective" not in config.data

    saved = setups.save(config, "Old")
    data = json.loads(saved.read_text())
    del data["settings"]["hand_controls"]
    data["settings"]["has_collective"] = old
    saved.write_text(json.dumps(data))
    assert setups.is_current(config, saved)
    setups.apply(config, saved)
    assert config["hand_controls"] == new


HORNET_LUA = r"""
local hotas = {_('Special'), _('HOTAS')}
return {
  keyCommands = {
    {combos = {{key = 'JOY_BTN1'}}, name = _('Gun Trigger - SECOND DETENT (Press to shoot)'), category = hotas},
    {name = _('Weapon Release Button'), category = _('Stick')},
    {name = _('Sensor Switch - Fwd'), category = hotas},
    {name = _('Sensor Switch - Aft'), category = hotas},
    {name = _('Sensor Switch - FWD else AFT'), category = hotas},
    {name = _('RAID Button'), category = _('Throttle Grip')},
    {name = _('Landing Gear Control Handle - DOWN'), category = _('Left Panel')},
    {name = _('Landing Gear Warning Light Test'), category = _('Left Panel')},
    {name = _('Obscure Knob'), category = _('Right Panel')},
    {name = _('Camera Trim'), category = _('View Cockpit')},
  },
  axisCommands = {
    {combos = defaultDeviceAssignmentFor('roll'), name = _('Roll')},
    {name = _('Pitch')},
    {name = _('Radar Pitch Knob')},
    {name = _('Thrust')},
    {combos = {{key = 'JOY_Z'}}, name = _('Throttle Designator Controller - Horizontal Axis')},
  },
}
"""


def missing_setup(dcs, tmp_path):
    profile = dcs.install_dir / "Mods" / "aircraft" / "FA-18C" / "Input" / "FA-18C" / "joystick"
    (profile / "default.lua").write_text(HORNET_LUA)
    (dcs.input_dir / "FA-18C_hornet" / "joystick" / f"{STICK}.diff.lua").write_text(
        """return {["keyDiffs"] = {["d1"] = {["name"] = "Sensor Switch - Fwd",
           ["added"] = {[1] = {["key"] = "JOY_BTN5"}}}}}""")
    service = KneeboardService(Config(tmp_path / "home"))
    service.run_scan(dcs, log=lambda _: None)
    return service


def test_missing_functions_are_advised(dcs, tmp_path):
    service = missing_setup(dcs, tmp_path)
    found = service.missing_functions()
    # Only what the aircraft has and is unbound; no trim, because only a camera has that name.
    assert [m.subject for m in found if m.important] == \
        ["Pitch", "Throttle", "Weapon release", "Landing gear"]
    assert found[0].names == ["Pitch"]
    assert found[3].names == ["Landing Gear Control Handle - DOWN"]
    others = {m.subject: m for m in found if m.kind != "basic"}
    assert set(others) == {"RAID Button", "Sensor Switch"}
    assert others["Sensor Switch"].kind == "partly"
    assert others["Sensor Switch"].names == ["Sensor Switch - Aft"]
    assert others["Sensor Switch"].mapped == ["Sensor Switch - Fwd"]
    assert "in DCS: Thrust" in missing.report_text(found)

    service.set_unneeded(found[0], True)
    again = missing_setup(dcs, tmp_path)
    assert [m.subject for m in again.missing_functions() if m.unneeded] == ["Pitch"]
    assert "Pitch" not in [m.subject for m in again.missing_functions() if m.important]


def test_default_axis_the_controller_lacks_does_not_count_as_mapped(dcs, tmp_path):
    service = missing_setup(dcs, tmp_path)
    service.axes = {GUID.strip("{}"): set()}
    assert "Roll" in [m.subject for m in service.missing_functions()]


def test_unplugged_controllers_keep_their_functions(dcs, tmp_path):
    service = missing_setup(dcs, tmp_path)
    before = [m.ident for m in service.missing_functions()]
    for device in service.scan.devices.values():
        device.connected = False
    assert [m.ident for m in service.missing_functions()] == before


def test_no_advice_without_the_functions_of_dcs(dcs, tmp_path):
    dcs.install_dir = None
    service = KneeboardService(Config(tmp_path / "home"))
    service.run_scan(dcs, log=lambda _: None)
    assert service.missing_functions() == []
    assert service.without_function_list() == ["F/A-18C"]


@pytest.mark.parametrize("name, switch", [
    ("TMS Switch - UP", "TMS Switch"), ("HOTAS Boat Switch Forward", "HOTAS Boat Switch"),
    ("Trigger, 1st Detent", "Trigger"), ("RAID Button", "RAID Button"), ("Up", "Up"),
    ("Cyclic - Flare Dispense Button", "Cyclic - Flare Dispense Button"),
    ("Collective - Polarity Switch - Up/B", "Collective - Polarity Switch")])
def test_switch_names(name, switch):
    assert missing.switch_of(name) == switch


def test_planes_and_helicopters_are_separated():
    modules = [Module(f, f, f) for f in ("FA-18C_hornet", "AH-64D_BLK_II_PLT", "UH-1H", "A-10C",
                                         "ka-50", "mi-8mt", "SA342 Pilot", "F-14_RIO")]
    groups = dict(KneeboardService.by_aircraft_type(modules))
    assert [m.folder for m in groups["Planes"]] == ["FA-18C_hornet", "A-10C", "F-14_RIO"]
    assert len(groups["Helicopters"]) == 5


def test_crowded_wide_panel_uses_the_table_layout(tmp_path):
    wide = tmp_path / "panel.png"
    Image.new("RGB", (1500, 600), "grey").save(wide)
    rows = [Row(f"JOY_BTN{n}", f"Key {n}", ["Function"]) for n in range(1, 31)]
    points = {r.key: [(n % 10) / 10, n / 40] for n, r in enumerate(rows)}
    crowded = PageSet("Jet", "Panel", "", rows, image=wide, hotspots=points, views=[(wide, points)])
    guide, table = (render_pages(crowded, "day", layout) for layout in ("guide", "table"))
    assert [p.tobytes() for p in guide] == [p.tobytes() for p in table]
    few = PageSet("Jet", "Panel", "", rows[:6], image=wide, hotspots=points, views=[(wide, points)])
    assert render_pages(few, "day", "guide")[0].tobytes() != \
        render_pages(few, "day", "table")[0].tobytes()


def test_choose_which_pages_are_installed(dcs, tmp_path):
    config = Config(tmp_path / "home")
    config["output_dir"] = str(tmp_path / "out")
    service = KneeboardService(config)
    service.installations = [dcs]
    service.run_scan(dcs, log=lambda m: None)
    module = service.scan.modules[0]
    config["modules"][module.folder] = {"selected": True, "install": True}
    results = service.generate([module], log=lambda m: None)
    result = results[0]
    assert len(result.keys) == len(result.files) >= 2

    def pages(items):
        return sorted(i.source.name for i in items if i.target.suffix == ".png")

    everything = service.install_plan(results)
    assert len(pages(everything)) == len(result.files)          # all ticked by default
    installer.execute(everything, service.install_manifest)

    service.set_page_selected(result, 0, False)
    chosen = service.install_plan(results)
    assert result.files[0].name not in pages(chosen)
    assert [p.name for p in service.outdated_pages(results, chosen)] == [result.files[0].name]
    config["modules"][module.folder]["install"] = False
    assert service.outdated_pages(results, []) == []            # untouched aircraft stay

    again = service.generate([module], log=lambda m: None)      # choice survives regeneration
    assert not service.page_selected(again[0], 0)
    assert Config(tmp_path / "home")["skipped_pages"]
    service.set_page_selected(again[0], 0, True)
    assert not config["skipped_pages"]


def test_two_controllers_of_one_model_are_chosen_separately(tmp_path):
    config = Config(tmp_path / "home")
    config["output_dir"] = str(tmp_path / "out")
    service = KneeboardService(config)
    devices = [Device(f"F16 MFD {n} {{{n}}}", f"F16 MFD {n}", str(n), connected=True)
               for n in (1, 2)]
    module = Module("FA-18C_hornet", "F/A-18C", "FA-18C_hornet",
                    {d.key: [Binding("JOY_BTN1", f"Left {d.guid}")] for d in devices})
    service.scan = ScanResult(None, [module], {d.key: d for d in devices})
    result = service.generate([module], log=lambda m: None)[0]
    assert len(set(result.keys)) == 2 and len(set(result.labels)) == 2
    service.set_page_selected(result, 0, False)
    assert [service.page_selected(result, i) for i in (0, 1)] == [False, True]


def held(*buttons, povs=("",), axes=(0,) * 8):
    return State(frozenset(buttons), tuple(povs), tuple(axes))


def detect(*frames, axes=True, step=0.1):
    detector = PressDetector(axes)
    for number, frame in enumerate(frames):
        if found := detector.feed(number * step, {"box": frame}):
            return found[1]
    return None


def test_press_detector():
    assert detect(held(), held(5)) == "JOY_BTN5"
    assert detect(held(3), held(3), held(3, 7)) == "JOY_BTN7"        # switches already on
    assert detect(held(), held()) is None
    assert detect(held(), held(povs=("R",))) == "JOY_BTN_POV1_R"
    # A switch that was on and is flipped off is reported after a moment ...
    assert detect(held(9), *[held()] * 8) == "JOY_BTN9"
    # ... unless it clicks into another position first (three-way switch).
    assert detect(held(9), held(), held(10)) == "JOY_BTN10"
    moved = (40000,) + (0,) * 7
    assert detect(held(), *[held(axes=moved)] * 8) == "JOY_X"
    assert detect(held(), held(axes=moved), held(4, axes=moved)) == "JOY_BTN4"   # button wins
    assert detect(held(), *[held(axes=moved)] * 8, axes=False) is None
    assert detect(held(), *[held(axes=(900,) + (0,) * 7)] * 8) is None             # drift


def test_press_detector_tells_devices_apart():
    detector = PressDetector()
    assert detector.feed(0, {"a": held(), "b": held(2)}) is None
    assert detector.feed(1, {"a": held(), "b": held(2, 3)}) == ("b", "JOY_BTN3")


@pytest.mark.parametrize("name, expected", [
    ("Joystick - HOTAS Warthog", "tm_warthog_stick"), ("Throttle - HOTAS Warthog", "tm_warthog_throttle"),
    ("F16 MFD 3", "tm_cougar_mfd"), ("T.16000M", "tm_t16000"), ("TWCS Throttle", "tm_twcs"),
    ("T.Flight Hotas X", "tm_hotas_x"), ("F-16C Viper TQS", "tm_viper_tqs"),
    ("Thrustmaster HOTAS Cougar", "tm_cougar_stick"), ("Logitech Extreme 3D", "logi_extreme3d"),
    ("X56 H.O.T.A.S. Throttle", "logi_x56_throttle"), ("CH PRO PEDALS USB ", "ch_pedals"),
    ("CH PRO THROTTLE USB ", "ch_throttle"), ("SideWinder Force Feedback 2 Joystick", "ms_sidewinder"),
    ("RIGHT VPC Panel #1", "virpil_panel"), ("LEFT VPC Panel #2", "virpil_panel2"),
    ("RIGHT VPC Control Panel 3", "virpil_panel3"), ("LEFT VPC SharKa-50 Panel", "virpil_sharka_panel"),
    ("LEFT VPC Rotor TCS PLUS", "virpil_collective"), ("RIGHT VPC Stick WarBRD", "virpil_warbrd_base"),
    ("MOZA AB9 FFB Base", "moza_ab9"), ("MOZA MTP Throttle Panel", "moza_mtp"),
    ("MOZA MTLP Take-off Landing Pane", "moza_mtlp"), ("MOZA MRP Rudder Pedals", "moza_mrp"),
    ("WINWING ICP", "ww_icp"), ("WINWING UFC1 + HUD1", "ww_ufc"), ("WINWING MFD1-A", "ww_mfd"),
    ("WINWING F18 TAKEOFF PANEL", "ww_panel"), ("WINWING SKYWALKER Metal Rudder Pedals", "ww_pedals"),
    ("WINWING THROTTLE BASE2 + F18 HANDLE", "ww_orion_throttle"),
    ("WINWING JOYSTICK BASE2 + JGRIP-F16", "ww_orion_stick"),
    ("WINCTRL URSA MINOR Combat Joystick R", "ww_ursa_stick"),
    ("WINCTRL URSA MINOR Combat Throttle Metal.EX", "ww_ursa_throttle"),
    ("VKBSim Gladiator NXT R ", "vkb_gladiator"), ("VPforce Rhino FFB Rudder", "vpforce_rudder"),
    ("TC Apache MPD Left", "tc_mfbb"), ("Total Controls Apache KU", "tc_apache_ku"),
    ("A10C UFC", "a10c_ufc"),
])
def test_device_names_dcs_knows_are_recognised(name, expected):
    assert HardwareDatabase().identify(name).id == expected


def mfd_setup(tmp_path):
    """Two like MFD frames and a stick; one aircraft."""
    saved = tmp_path / "Saved Games" / "DCS"
    joystick = saved / "Config" / "Input" / "FA-18C_hornet" / "joystick"
    joystick.mkdir(parents=True)
    names = [f"F16 MFD {n} {{{c * 8}-2222-3333-4444-555555555555}}" for n, c in ((1, "A"), (2, "B"))]
    for name in names:
        (joystick / f"{name}.diff.lua").write_text(
            'local d = {["keyDiffs"] = {["a"] = {["name"] = "OSB 1", '
            '["added"] = {[1] = {["key"] = "JOY_BTN1"}}}}} return d')
    service = KneeboardService(Config(tmp_path / "home"))
    service.config["output_dir"] = str(tmp_path / "out")
    service.config["backup_dir"] = str(tmp_path / "backups")
    installation = DcsInstallation("DCS", saved)
    service.installations = [installation]
    service.scan = Scanner(installation, include_defaults=False).scan()
    return service, installation, joystick, names


def test_positions_tell_like_controllers_apart(tmp_path):
    service, _, _, names = mfd_setup(tmp_path)
    first, second = (service.scan.devices[n] for n in names)
    module = service.scan.modules[0]
    assert "[AAAAAAAA]" in service.device_label(first)
    # Same bindings and no positions: only one page is worth printing.
    assert len(service.generate([module], lambda m: None)[0].files) == 1

    service.set_position(first.key, "right")
    service.set_position(second.key, "  left ")
    assert service.device_label(first) == "Thrustmaster MFD Cougar – Right" \
        or service.device_label(first).endswith(" – Right")
    assert "[" not in service.device_label(first) + service.device_label(second)
    assert [d.key for d in service.included_devices(module)] == [second.key, first.key]
    assert service.page_set(module, first).position == "Right"
    result = service.generate([module], lambda m: None)[0]
    assert len(result.files) == 2
    assert result.files[0].name.endswith("_Left_p1.png") or "_Left_" in result.files[0].name
    assert "Right" in result.labels[1]

    service.set_position(second.key, "Right")
    assert service.position_clashes() and "[" in service.device_label(first)
    service.set_position(second.key, "")
    assert service.position(second) == "" and not service.position_clashes()


@pytest.mark.parametrize("layout", ["guide", "table"])
def test_position_is_printed_on_the_page(tmp_path, layout):
    picture = tmp_path / "frame.png"
    Image.new("RGB", (600, 600), "white").save(picture)
    def render(position):
        spec = PageSet("F/A-18C", "MFD", "", [Row("JOY_BTN1", "OSB 1", ["Menu"])], image=picture,
                       views=[(picture, {"JOY_BTN1": (0.5, 0.5)})], position=position)
        return render_pages(spec, "day", layout)[0].tobytes()
    assert render("Left") != render("") and render("Left") != render("Bottom")


def conflict_setup(tmp_path):
    saved = tmp_path / "Saved Games" / "DCS"
    folder = saved / "Config" / "Input" / "FA-18C_hornet"
    (folder / "joystick").mkdir(parents=True)
    folder.joinpath("modifiers.lua").write_text(
        'local m = {["JOY_BTN4"] = {["device"] = "Stick {%s}", ["key"] = "JOY_BTN4", '
        '["switch"] = false}} return m' % GUID.strip("{}"))
    module = Module("FA-18C_hornet", "F/A-18C", "FA-18C_hornet")
    stick, panel = f"Stick {GUID}", "Panel {99999999-2222-3333-4444-555555555555}"
    module.bindings[stick] = [
        Binding("JOY_BTN1", "Fire"), Binding("JOY_BTN1", "Jettison"),
        Binding("JOY_BTN2", "Trim", modifiers=("JOY_BTN4",)), Binding("JOY_BTN4", "Chaff"),
        Binding("JOY_BTN8", "Fire"),
        Binding("JOY_BTN9", "A", source="default"), Binding("JOY_BTN9", "B", source="default"),
        Binding("JOY_BTN_POV1_U", "Trim Up"),
        Binding("JOY_Y", "Pitch", is_axis=True, source="default")]
    module.hidden[stick] = [Binding("JOY_BTN_POV1_U", "View Up", source="default")]
    module.bindings[panel] = [Binding("JOY_Y", "Pitch", is_axis=True, source="default")]
    scan = ScanResult(DcsInstallation("DCS", saved), [module],
                      {k: Device(k, k.split(" {")[0], k.split("{")[1][:-1], True)
                       for k in (stick, panel)})
    service = KneeboardService(Config(tmp_path / "home"))
    service.scan = scan
    return service, panel


def test_double_bindings_are_found(tmp_path):
    service, panel = conflict_setup(tmp_path)
    found = service.double_bindings()
    assert [c.kind for c in found] == ["axis", "input", "input", "modifier", "twice"]
    assert found[0].subject == "Pitch" and len(found[0].details) == 2
    subjects = " ".join(c.subject for c in found if c.kind == "input")
    assert "Btn 1" in subjects and "POV1 Up" in subjects      # also against a hidden view default
    assert "Btn 9" not in subjects                            # DCS's own doubles are left alone
    assert found[-1].subject == "Fire" and not found[-1].serious

    service.set_intended(found[1], True)
    again = KneeboardService(Config(service.config.home))
    again.scan = service.scan
    assert [c.intended for c in again.double_bindings()].count(True) == 1


def test_default_axes_a_controller_does_not_have_are_no_conflict(tmp_path):
    service, panel = conflict_setup(tmp_path)
    service.axes = {service.scan.devices[panel].guid.lower(): set()}
    assert "axis" not in [c.kind for c in service.double_bindings()]
    service.axes = {service.scan.devices[panel].guid.lower(): {"JOY_Y"}}
    assert "axis" in [c.kind for c in service.double_bindings()]
    service.scan.devices[panel].connected = False
    assert "axis" not in [c.kind for c in service.double_bindings()]


def test_back_up_and_restore_bindings(tmp_path, monkeypatch):
    monkeypatch.setattr("dcskb.core.backup.dcs_running", lambda: False)
    service, installation, joystick, names = mfd_setup(tmp_path)
    first, second = (joystick / f"{n}.diff.lua" for n in names)
    long_name = joystick.parent / ("modifiers.lua")
    long_name.write_text("local m = {} return m")
    original = first.read_text()
    made = service.back_up("before")
    assert len(made.files) == 3 and made.note == "before" and made.aircraft == ["FA-18C_hornet"]

    first.write_text("changed")
    second.unlink()
    extra = joystick / "New Thing.diff.lua"
    extra.write_text("new")
    previous, report = service.restore_backup(made, {"FA-18C_hornet"})
    assert first.read_text() == original and second.is_file() and extra.is_file()
    assert len(report["restored"]) == 2 and not report["failed"]
    assert previous.path.exists() and len(service.backups()) == 2
    # The automatic backup undoes the restore; an exact return also removes newer files.
    second.write_text("edited again")
    service.restore_backup(previous, {"FA-18C_hornet"}, remove_added=True)
    assert first.read_text() == "changed" and not second.exists() and extra.is_file()

    service.restore_backup(made, set())                      # nothing ticked: nothing happens
    assert first.read_text() == "changed"
    monkeypatch.setattr("dcskb.core.backup.dcs_running", lambda: True)
    with pytest.raises(ValueError, match="close DCS"):
        service.restore_backup(made, {"FA-18C_hornet"})


@pytest.mark.parametrize("name", ["../evil.lua", "a/../../evil.lua", "C:/evil.lua", "a\\evil.lua"])
def test_backup_with_unsafe_paths_is_refused(tmp_path, name):
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Input/" + name, "x")
        archive.writestr("backup.json", json.dumps({"schema": 1, "files": {name: "0"}}))
    with pytest.raises(ValueError):
        backup.read(path)
    assert backup.backups(tmp_path) == []


def test_damaged_backup_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr("dcskb.core.backup.dcs_running", lambda: False)
    service, installation, joystick, names = mfd_setup(tmp_path)
    made = service.back_up()
    target = joystick / f"{names[0]}.diff.lua"
    target.write_text("mine")
    with zipfile.ZipFile(made.path) as archive:
        entries = {n: archive.read(n) for n in archive.namelist()}
    with zipfile.ZipFile(made.path, "w") as archive:
        for entry, data in entries.items():
            archive.writestr(entry, b"tampered" if entry.endswith(".diff.lua") else data)
    with pytest.raises(ValueError, match="damaged"):
        service.restore_backup(made, {"FA-18C_hornet"})
    assert target.read_text() == "mine" and len(service.backups()) == 1


def test_panel_drawing_inputs_follow_their_object():
    switch = panel.make("switch3", 0.5, 0.5)
    switch.update(text="Gear", inputs={"up": "JOY_BTN1"})
    assert panel.spots([switch])["JOY_BTN1"] == [0.5, 0.5, "toggle"]      # alone: in the middle
    switch["inputs"]["down"] = "JOY_BTN2"
    spots = panel.spots([switch])
    assert spots["JOY_BTN1"][1] < 0.5 < spots["JOY_BTN2"][1]
    assert panel.input_name(switch, "mid") == "Gear Mid"

    old = {"JOY_BTN1": [0.2, 0.2, "button"], "JOY_BTN2": [0.5, 0.5, "toggle"],
           "JOY_X": [0.8, 0.8, "rotary"]}
    assert panel.spots(panel.from_panel(old)) == old                      # saved by 1.0.0

    bad = [{"type": "laser", "x": 0, "y": 0, "w": 1, "h": 1}, "nonsense",
           {"type": "knob", "x": "?", "y": 0, "w": 1, "h": 1},
           {"type": "button", "x": 5, "y": -1, "w": 0.1, "h": 0.1, "text": 7,
            "inputs": {"press": "../x", "left": "JOY_BTN3"}},
           {"type": "button", "x": 0.5, "y": 0.5, "w": 0.1, "h": 0.1,
            "inputs": {"press": "JOY_BTN4"}},
           {"type": "button", "x": 0.6, "y": 0.5, "w": 0.1, "h": 0.1,
            "inputs": {"press": "JOY_BTN4"}}]
    cleaned = panel.clean(bad)
    assert [o["inputs"] for o in cleaned] == [{}, {"press": "JOY_BTN4"}, {}]
    assert (cleaned[0]["x"], cleaned[0]["y"], cleaned[0]["text"]) == (2.0, -1.0, "")  # no further than a face


def test_drawn_box_is_saved_shared_and_rendered(tmp_path):
    maker = KneeboardService(Config(tmp_path / "a"))
    frame = panel.make("rect", 0.5, 0.3, 0.8, 0.4, "ENGINE START")
    knob = panel.make("knob", 0.5, 0.3, text="Heading")
    knob["inputs"] = {"left": "JOY_BTN1", "right": "JOY_BTN2"}
    box = Item(maker.hardware.new_custom_id(), "Drawn", drawing=[frame, knob],
               panel=panel.spots([frame, knob]))
    maker.hardware.save_custom(box)
    shared = tmp_path / "drawn.dcsbox"
    maker.export_box(box.id, shared)
    other = KneeboardService(Config(tmp_path / "b"))
    item, _ = other.import_box(shared)
    reloaded = KneeboardService(Config(tmp_path / "b")).custom_boxes()[0]
    assert item.drawing == reloaded.drawing == [frame, knob]

    image, spots = schematics.custom_panel(item.panel, {}, drawing=item.drawing)
    assert set(spots) == {"JOY_BTN1", "JOY_BTN2"}
    plain, _ = schematics.custom_panel(item.panel, {}, drawing=[knob])
    assert image.tobytes() != plain.tobytes()                             # the frame is drawn


def test_dials_sliders_and_corners():
    dial = panel.make("dial", 0.5, 0.5, positions=5)
    assert panel.slots(dial) == ("p1", "p2", "p3", "p4", "p5")
    dial.update(text="Mode", inputs={s: f"JOY_BTN{n}" for n, s in enumerate(panel.slots(dial), 1)})
    spots = panel.spots([dial])
    xs = [spots[f"JOY_BTN{n}"][0] for n in range(1, 6)]
    assert xs[0] < 0.5 < xs[-1] and len({tuple(s[:2]) for s in spots.values()}) == 5
    assert panel.input_name(dial, "p4") == "Mode Pos 4"
    assert panel.clean([dial]) == [dial]
    fewer = panel.clean([{**dial, "positions": 3}])[0]
    assert list(fewer["inputs"]) == ["p1", "p2", "p3"]
    assert panel.clean([{**dial, "positions": 40}])[0]["positions"] == 3

    frame = panel.make("rect", 0.5, 0.5, 0.6, 0.4, corner=0)
    assert panel.clean([frame])[0]["corner"] == 0
    assert panel.clean([{**frame, "corner": "x"}])[0]["corner"] == panel.DEFAULT_CORNER
    sharp, _ = schematics.custom_panel({}, {}, drawing=[frame])
    round_, _ = schematics.custom_panel({}, {}, drawing=[{**frame, "corner": 3}])
    assert sharp.tobytes() != round_.tobytes()

    slider = panel.make("slider", 0.5, 0.5)
    slider["inputs"] = {"axis": "JOY_Z"}
    assert not panel.horizontal(slider) and panel.spots([slider])["JOY_Z"] == [0.5, 0.5, "rotary"]
    schematics.custom_panel(panel.spots([slider]), {}, drawing=[slider])

    rows = [Row(f"JOY_BTN{n}", f"Mode Pos {n}", [f"Setting {n}"]) for n in (3, 1, 2)]
    labels = build_labels(rows, {f"JOY_BTN{n}": [0.5, 0.5] for n in (1, 2, 3)})
    assert [(l.title, [p for p, _ in l.lines]) for l in labels] == [("Mode", ["1", "2", "3"])]


@pytest.mark.parametrize("positions", [2, 12, 13, 30])
def test_dial_positions_stay_apart(positions):
    dial = panel.make("dial", 0.5, 0.5, positions=positions)
    dial["inputs"] = {s: f"JOY_BTN{n}" for n, s in enumerate(panel.slots(dial), 1)}
    assert len(panel.slots(dial)) == positions and panel.clean([dial]) == [dial]
    points = [(x * 900, y * 1000) for x, y, _ in panel.spots([dial]).values()]
    assert min(math.dist(a, b) for i, a in enumerate(points) for b in points[i + 1:]) > 40


def test_object_colours():
    button = panel.make("button", 0.5, 0.5, colour="#d0342c", fill="#000000")
    frame = panel.make("rect", 0.5, 0.5, 0.8, 0.8, fill="#2470c2")
    assert button["colour"] == "#d0342c" and "fill" not in button and frame["fill"] == "#2470c2"
    assert "colour" not in panel.clean([{**button, "colour": "red; drop"}])[0]
    assert "colour" not in panel.configure(dict(button), colour="")
    image, _ = schematics.custom_panel({}, {}, drawing=[frame, button])
    assert image.getpixel((450, 200))[:3] == (0x24, 0x70, 0xc2)
    assert image.getpixel((450, 462))[:3] == (0xd0, 0x34, 0x2c)


def test_shared_pages_and_printed_text(dcs, tmp_path):
    second = "Joystick - HOTAS Warthog {99999999-2222-3333-4444-555555555555}"
    folder = dcs.input_dir / "FA-18C_hornet" / "joystick"
    (folder / f"{second}.diff.lua").write_text(DIFF)
    config = Config(tmp_path / "home")
    config["output_dir"] = str(tmp_path / "out")
    service = KneeboardService(config)
    service.run_scan(dcs, log=lambda m: None)
    module = service.scan.modules[0]
    keys = [d.key for d in service.included_devices(module)]
    assert STICK in keys and second in keys
    apart = service.generate([module], log=lambda m: None)[0]
    assert [index for index, _ in service.page_jobs(module)] == [None] * len(keys)

    order = [second] + [k for k in keys if k != second]
    config["page_groups"] = [{"devices": order + ["Gone {0}"], "title": "Both sticks",
                              "columns": 2, "text": "normal"}]
    jobs = service.page_jobs(module)
    assert [(i, [d.key for d in m]) for i, m in jobs] == [(0, order)]
    together = service.generate([module], log=lambda m: None)[0]
    assert len(together.files) < len(apart.files)
    assert any("Both sticks: " in label for label in together.labels)
    assert all(p.is_file() for p in together.files)
    assert not any(p.exists() for p in apart.files if p not in together.files)

    device = service.scan.devices[STICK]
    before = service.page_set(module, device).rows
    first, other = before[0].key, before[1].key
    service.set_page_edit(module, device, first, text="  My wording  ")
    service.set_page_edit(module, device, other, hide=True)
    rows = {r.key: r.actions for r in service.page_set(module, device).rows}
    assert rows[first] == ["My wording"] and other not in rows
    assert len(service.page_set(module, device, edited=False).rows) == len(before)
    service.set_page_edit(module, device, first)
    service.set_page_edit(module, device, other)
    assert config["page_edits"] == {}


@pytest.mark.parametrize("columns", [1, 2])
def test_shared_pages_keep_every_binding(columns):
    rows = [Row(f"JOY_BTN{n}", "", [f"Function {n}"]) for n in range(1, 61)]
    members = [combined.Member(PageSet("Jet", f"Panel {n}", "", list(rows)), "medium")
               for n in (1, 2, 3)]
    drawn = []
    original = combined._row
    combined._row = lambda flow, layout, *a: (drawn.append(layout), original(flow, layout, *a))
    try:
        pages = combined.render_combined("Jet", "All panels", members, columns=columns)
    finally:
        combined._row = original
    assert len(drawn) == 180 and all(p.size == (1536, 2048) for p in pages)
    assert len(pages) == (5 if columns == 1 else 3)


def test_unchanged_pages_are_kept_and_changes_are_listed(dcs, tmp_path):
    config = Config(tmp_path / "home")
    config["output_dir"] = str(tmp_path / "out")
    service = KneeboardService(config)
    service.run_scan(dcs, log=lambda m: None)
    module = service.scan.modules[0]
    assert [c.status for c in service.changes([module])] == ["new"]
    assert service.last_pages([module]) == []

    first = service.generate([module], log=lambda m: None)[0]
    assert first.status == "new" and first.kept == 0
    stamps = {p: p.stat().st_mtime_ns for p in first.files}
    assert [c.status for c in service.changes([module])] == ["unchanged"]

    again = KneeboardService(Config(tmp_path / "home"))                  # after a restart
    again.run_scan(dcs, log=lambda m: None)
    module = again.scan.modules[0]
    restored = again.last_pages([module])[0]
    assert (restored.files, restored.labels, restored.keys) == (first.files, first.labels, first.keys)
    second = again.generate([module], log=lambda m: None)[0]
    assert second.status == "unchanged" and second.kept == len(first.files)
    assert {p: p.stat().st_mtime_ns for p in second.files} == stamps
    forced = again.generate([module], log=lambda m: None, force=True)[0]
    assert forced.kept == 0 and forced.files == first.files

    # one binding reworded: only that controller is redone, and the change is named
    device = again.scan.devices[STICK]
    key = again.page_set(module, device).rows[0].key
    again.set_page_edit(module, device, key, text="Something else")
    change = again.changes([module])[0]
    assert change.status == "changed" and any("Something else" in line for line in change.lines)
    assert again.last_pages([module]) == []
    third = again.generate([module], log=lambda m: None)[0]
    assert third.status == "changed" and 0 < third.kept < len(third.files)
    assert all(p.is_file() for p in third.files)

    third.files[0].unlink()                                             # page removed by hand
    assert again.changes([module])[0].status == "changed"
    assert all(p.is_file() for p in again.generate([module], log=lambda m: None)[0].files)


def test_blurry_pictures_are_noticed(tmp_path):
    from PIL import ImageDraw, ImageFilter

    from dcskb.core.images import quality

    picture = Image.new("RGB", (800, 600), "white")
    draw = ImageDraw.Draw(picture)
    for x in range(0, 800, 20):
        draw.line((x, 0, x, 600), fill="black", width=4)
    picture.save(tmp_path / "sharp.png")
    picture.filter(ImageFilter.GaussianBlur(12)).save(tmp_path / "soft.png")
    assert quality(tmp_path / "sharp.png")[0] == "good"
    assert quality(tmp_path / "soft.png") == ("poor", "looks blurry (800x600)")


def test_bindings_edited_in_dcs_are_noticed(dcs, tmp_path):
    service = KneeboardService(Config(tmp_path / "home"))
    service.installations = [dcs]
    service.run_scan(dcs, log=lambda m: None)
    assert not service.bindings_changed_on_disk()
    path = dcs.input_dir / "FA-18C_hornet" / "joystick" / f"{STICK}.diff.lua"
    path.write_text(DIFF + "\n-- edited")
    assert service.bindings_changed_on_disk()


def test_saved_setups(tmp_path):
    config = Config(tmp_path / "home")
    config["page_style"] = "night"
    config["positions"] = {"a": "Left"}
    mine = setups.save(config, "  Night   flying ")
    setups.keep_last(config)
    config["page_style"], config["positions"] = "day", {}
    listed = setups.listing(config)
    assert [(s.name, s.automatic) for s in listed] == \
        [(setups.LAST_NAME, True), ("Night flying", False)]
    assert not setups.is_current(config, mine)
    setups.apply(config, mine)
    assert config["page_style"] == "night" and config["positions"] == {"a": "Left"}
    assert setups.is_current(Config(tmp_path / "home"), mine)

    mine.write_text('{"settings": {"positions": "nonsense"}}')          # hand-edited
    setups.apply(config, mine)
    assert config["positions"] == {} and config["page_style"] == "day"
    mine.write_text("{")
    with pytest.raises(ValueError):
        setups.apply(config, mine)
    setups.delete(config, mine)
    assert not mine.exists()
    with pytest.raises(ValueError):
        setups.save(config, "  ")


def test_encoders_and_potmeters():
    encoder, pot = panel.make("knob", 0.3, 0.5), panel.make("pot", 0.3, 0.5)
    assert panel.slots(encoder) == ("left", "right", "press")
    assert panel.slots(pot) == ("axis", "press")
    old = {**encoder, "inputs": {"axis": "JOY_Z", "press": "JOY_BTN1"}}   # earlier build
    cleaned = panel.clean([old])[0]
    assert cleaned["type"] == "pot" and cleaned["inputs"] == old["inputs"]
    kinds = [o["type"] for o in panel.from_panel(
        {"JOY_X": [0.2, 0.2, "rotary"], "JOY_BTN1": [0.5, 0.5, "rotary"]})]
    assert kinds == ["pot", "knob"]
    a, _ = schematics.custom_panel({}, {}, drawing=[encoder])
    b, _ = schematics.custom_panel({}, {}, drawing=[pot])
    assert a.tobytes() != b.tobytes()


def test_free_shapes_and_lines():
    shape = panel.make_path("poly", [(0.1, 0.1), (0.5, 0.1), (0.5, 0.5), (0.1, 0.5)],
                            fill="#2470c2")
    assert (shape["x"], shape["y"], shape["w"], shape["h"]) == (0.3, 0.3, 0.4, 0.4)
    assert panel.cut_corner(shape, 0) and len(shape["points"]) == 5
    assert panel.insert_point(shape, 2, (0.6, 0.3)) == 3 and shape["w"] == 0.5
    assert panel.remove_point(shape, 3) and len(shape["points"]) == 5
    triangle = panel.make_path("poly", [(0, 0), (1, 0), (0, 1)])
    assert not panel.remove_point(triangle, 0)

    line = panel.make_path("line", [(0.1, 0.8), (0.9, 0.8)], fill="#2470c2")
    assert line["h"] == 0 and "fill" not in line and not panel.cut_corner(line, 0)
    panel.reshape(line, 0.9, 0.5, line["w"], line["h"])          # pushed off: stays on the box
    assert line["points"] == [[0.4444, 0.5], [1.2444, 0.5]]      # up to the edge of the right side

    for kind, count in (("rect", 4), ("circle", 16)):
        turned = panel.to_path(panel.make(kind, 0.5, 0.5, 0.4, 0.2))
        assert turned["type"] == "poly" and len(turned["points"]) == count
        assert (turned["w"], turned["h"]) == (0.4, 0.2)
    rounded = {**shape, "corner": 2}
    assert len(panel.path(rounded)) > len(panel.path(shape))
    assert panel.inside(panel.path(shape), 270, 300) and not panel.inside(panel.path(shape), 5, 5)

    drawing = [shape, line]
    assert panel.clean(drawing) == drawing
    broken = [{"type": "poly", "points": [[0, 0], [1, 1]]}, {"type": "line", "points": "x"},
              {"type": "line", "points": [[0, "a"], [1, 1]]}, {"type": "poly"}]
    assert panel.clean(broken) == []
    plain, _ = schematics.custom_panel({}, {}, drawing=[])
    drawn, _ = schematics.custom_panel({}, {}, drawing=[{**shape, "text": "A"},
                                                        {**line, "text": "B"}])
    assert plain.tobytes() != drawn.tobytes()


def test_top_bottom_and_sides():
    front = panel.make("button", 0.5, 0.5)
    top, left = panel.make("button", 0.5, -0.1), panel.make("button", -0.1, 0.5)
    assert [panel.face(o) for o in (front, top, left)] == ["", "top", "left"]
    assert panel.sides([front]) == set() and panel.sides([front, top, left]) == {"top", "left"}
    assert panel.make("button", -9, 9)["x"] == -1.0               # at most a whole face out
    assert panel.sheet(set()) == (0, 0, 900, 1000)
    assert panel.sheet(panel.SIDES) == (-220, -220, 1340, 1440)
    x, y = panel.clamp(-0.2, -0.05, panel.sheet(panel.SIDES))
    assert x == -0.2 and y == 0                                  # out of the empty corner
    top["inputs"], front["inputs"] = {"press": "JOY_BTN1"}, {"press": "JOY_BTN2"}
    drawing = [front, top]
    assert panel.clean(drawing) == drawing
    image, spots = schematics.custom_panel(panel.spots(drawing), {}, drawing=drawing)
    assert image.size == (900, 1220)
    assert spots["JOY_BTN1"] == pytest.approx((0.5, 120 / 1220), abs=1e-3)
    assert spots["JOY_BTN2"] == pytest.approx((0.5, 720 / 1220), abs=1e-3)
    plain, _ = schematics.custom_panel({}, {}, drawing=[front])
    assert plain.size == (900, 1000)                             # a flat box looks as before


def test_box_sizes():
    mm = {"width": 200, "length": 150, "top": 60, "bottom": 60, "left": 60, "right": 60}
    box = panel.box_from_mm(mm, 2)
    assert (box["width"], box["height"]) == (900, 680)           # same shape, on the grid
    assert set(box["depth"].values()) == {280}
    assert panel.sheet(panel.SIDES, box) == (-280, -280, 1460, 1240)

    plain = panel.default_box()
    on_top, front = panel.make("button", 0.5, -0.11), panel.make("button", 0.5, 0.5)
    on_right = panel.make("rect", (900 + 110) / 900, 0.5, 100 / 900, 0.5)
    drawing = [on_top, front, on_right]
    panel.refit(drawing, plain, box)
    assert [panel.face(o, box) for o in drawing] == ["top", "", "right"]
    assert front["y"] == pytest.approx(0.34) and front["w"] == 0.1       # controls keep their size
    assert on_top["y"] == pytest.approx(-0.14)                   # still in the middle of the top
    assert on_right["h"] == pytest.approx(0.34)                  # as long, relative to the front
    assert panel.sides(drawing, box) == {"top", "right"}

    stored = panel.with_box(box, drawing)
    assert stored[0]["type"] == "box" and panel.clean(stored) == stored
    assert panel.box_of(panel.clean(stored)) == box
    assert panel.with_box(plain, drawing) == drawing             # nothing extra for a plain box
    image, _ = schematics.custom_panel({}, {}, drawing=stored)
    assert image.size == (900 + 280, 680 + 280)

    deeper = panel.set_depth(box, "top", 300, every=True)
    assert set(deeper["depth"].values()) == {300} and len(set(deeper["mm"].values()) - {200, 150}) == 1
    one = panel.set_depth(box, "top", 9999, every=False)
    assert one["depth"]["top"] == 1000 and one["depth"]["left"] == 280

    odd = [{"type": "box", "width": "x", "height": 5, "depth": {"top": True}, "corner": 9,
            "mm": {"width": -1}}]
    read = panel.box_of(odd)
    assert (read["width"], read["height"], read["depth"]["top"], read["corner"], read["mm"]) == \
        (900, 100, 220, None, None)
    marked = [{**front, "full": True}]                          # from an unreleased build
    assert panel.box_of(panel.clean(marked))["depth"] == {"top": 1000, "bottom": 1000,
                                                          "left": 900, "right": 900}


def test_sides_can_be_left_out():
    box = {**panel.default_box(), "hidden": ["left", "bottom"]}
    assert panel.sheet(panel.SIDES, box) == (0, -220, 1120, 1220)
    front = panel.make("button", 0.5, 0.5)
    stored = panel.with_box(box, [front])
    assert panel.box_of(panel.clean(stored))["hidden"] == ["bottom", "left"]     # in fixed order
    image, _ = schematics.custom_panel({}, {}, drawing=stored, sides=panel.SIDES)
    assert image.size == (1120, 1220)
    # a file that hides a side with something on it keeps the side
    on_left = panel.make("button", -0.1, 0.5)
    cleaned = panel.clean(panel.with_box(box, [on_left]))
    assert panel.box_of(cleaned)["hidden"] == ["bottom"]
    mm = dict.fromkeys(("width", "length", *panel.SIDES), 100)
    assert panel.box_from_mm(mm, 0, ["right"])["hidden"] == ["right"]


def test_box_colour():
    box = {**panel.default_box(), "colour": "#22262a"}
    drawing = panel.with_box(box, [panel.make("button", 0.5, 0.5, text="Fire")])
    assert panel.clean(drawing) == drawing and panel.box_of(drawing)["colour"] == "#22262a"
    image, _ = schematics.custom_panel({}, {}, drawing=drawing, sides=panel.SIDES)
    assert image.getpixel((300, 300))[:3] == (34, 38, 42)        # the front
    assert image.getpixel((600, 100))[:3] == (34, 38, 42)        # and the top
    assert panel.box_of([{"type": "box", "colour": "red"}])["colour"] is None
    mm = dict.fromkeys(("width", "length", *panel.SIDES), 100)
    assert panel.box_from_mm(mm, 0, colour="#2470c2")["colour"] == "#2470c2"


def test_switches_turn_sideways():
    switch = panel.make("switch3", 0.5, 0.5)
    switch["text"] = "Gear"
    switch["inputs"] = {"up": "JOY_BTN1", "down": "JOY_BTN2", "mid": "JOY_BTN3"}
    upright = panel.spots([switch])
    panel.turn(switch)
    assert panel.sideways(switch)
    assert [panel.slot_name(switch, s) for s in ("up", "down", "mid")] == ["Left", "Right", "Middle"]
    assert panel.input_name(switch, "up") == "Gear Left"
    turned = panel.spots([switch])
    assert turned["JOY_BTN1"][0] < 0.5 < turned["JOY_BTN2"][0]
    assert turned["JOY_BTN1"][1] == turned["JOY_BTN2"][1] == 0.5
    kept = panel.clean([switch])
    assert panel.sideways(kept[0]) and panel.spots(kept) == turned
    panel.turn(switch)
    assert not panel.sideways(switch) and panel.spots([switch]) == upright


def github_answers(monkeypatch, status=200, data=None, error=None):
    def get(url, **options):
        assert url == update.LATEST and options["timeout"]
        if error:
            raise error
        response = update.requests.Response()
        response.status_code = status
        response._content = json.dumps(data).encode()
        return response
    monkeypatch.setattr(update.requests, "get", get)


@pytest.mark.parametrize("tag, newer", [
    ("v1.4.2", True), ("v1.10.0", True), ("2.0", True), ("v1.4.1", False), ("v1.4", False),
    ("v1.3.9", False)])
def test_newer_release_is_noticed(monkeypatch, tag, newer):
    github_answers(monkeypatch, data={"tag_name": tag, "html_url": "https://evil.example/"})
    release = update.newer_release("1.4.1")
    assert bool(release) == newer
    if newer:
        assert release.version == tag.lstrip("v")
        assert release.page == f"https://github.com/{update.REPOSITORY}/releases/tag/{tag}"


def test_same_version_written_differently_is_not_newer(monkeypatch):
    github_answers(monkeypatch, data={"tag_name": "v1.5.0"})
    assert update.newer_release("1.5") is None


@pytest.mark.parametrize("answer", [
    {"status": 404, "data": {"message": "Not Found"}}, {"status": 403, "data": {}},
    {"data": {"tag_name": "../../evil"}}, {"data": {}}, {"data": []},
    {"error": update.requests.ConnectionError("offline")}])
def test_failed_update_check_is_reported_as_such(monkeypatch, answer):
    github_answers(monkeypatch, **answer)
    with pytest.raises(ValueError):
        update.newer_release("1.4.1")
