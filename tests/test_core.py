"""Core tests against a synthetic DCS tree (no real installation needed)."""
import io
import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from dcskb.core import cleanup, images, installer, luatable, reminder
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

    # Not answered yet: a collective was found, so helicopters default to it.
    assert service.has_collective()
    assert used(apache) == ["C", "S"] and used(hornet) == ["S", "T"]
    assert "Apache" in service.grip_assignments([apache])[0][2]

    service.set_left_hand(hornet, "both")
    assert used(hornet) == ["C", "S", "T"]
    service.set_has_collective(False)
    assert used(apache) == ["S", "T"] and used(hornet) == ["S", "T"]
    assert service.grip_assignments([apache])[0][2] == "None"
    assert Config(tmp_path)["has_collective"] is False          # remembered

    service.set_has_collective(True)
    assert service.left_hand(hornet) == "both"                  # the earlier choice survived
    service.reset_left_hands()
    assert (service.left_hand(apache), service.left_hand(hornet)) == ("collective", "throttle")

    del service.scan.devices[devices["C"].key]
    service.config["has_collective"] = None
    assert not service.has_collective() and service.left_hand(apache) == "throttle"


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
