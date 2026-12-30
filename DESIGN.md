# Design

## 1. Architecture

```
main.py
dcskb/
  core/                 business logic, no Qt imports
    detect.py           Saved Games, install folder (registry), connected devices (dcs.log)
    luatable.py         data-only Lua table parser for user files
    dcs_defaults.py     sandboxed evaluation of the default bindings shipped with DCS
    parser.py           merge defaults + diffs -> Module / Binding
    modules.py          input folder -> display name, kneeboard folder(s)
    naming.py           key and action normalisation
    hardware.py         hardware / grip database and matching
    images.py           providers, safe download, cache, quality, uploads
    schematics.py       built-in vector diagrams with control positions
    render.py           page layout (Pillow)
    installer.py        plan / execute copy with conflict handling
    storage.py          JSON configuration
    update.py           is there a newer release on GitHub (asks only, installs nothing)
    service.py          KneeboardService: the only API the UI uses
    models.py           dataclasses
  data/                 hardware.json, modules.json
  ui/                   PySide6 wizard
tests/test_core.py
```

Dependencies point one way: `ui -> core.service -> core.*`.

## 2. Storage

JSON, because it is readable and hand-editable and the data is small. Root:
`%APPDATA%\DCSKneeboardGenerator` (override with `DCSKB_HOME`).

| Path | Content |
|---|---|
| `config.json` | all choices (below) |
| `images\<item>\*.png` | cached and uploaded pictures, re-encoded |
| `installed.json` | files this app copied into DCS, with SHA-256 |
| `hardware.d\*.json` | optional user hardware packs |

`config.json` keys: `theme`, `logo`, `saved_games`, `install_dir`, `output_dir`,
`include_defaults`, `online_search`, `check_updates`, `page_style`, `hardware_overrides` (device -> component),
`excluded_devices`, `included_devices`, `custom_names`, `positions` (device -> where it sits),
`intended_doubles`, `unneeded_functions`, `hand_controls` (throttle/collective/both owned),
`left_hand` (module -> the same three, used only when both are owned), `backup_dir`, `grips` (module -> device -> grip),
`images` (item -> files, selected), `hotspots` (callout id -> image, points 0..1),
`control_names`, `modules` (selected, install).

A device is identified by its full DCS name including GUID. Images are keyed `grip:<id>`,
`hw:<id>` or `dev:<name>`; callouts and names are keyed by base + grip. A damaged config is copied
aside and defaults are used. Writes are atomic.

In the output folder: `<kneeboard folder>\DCSKB_*.png`, `GripAssignments.txt`, and
`generated.json` (so regeneration only removes the app's own earlier files).

## 3. UI wireframe

```
+--------------------------------------------------------------+
| [logo] DCS-BINDINGS                             [Light/Dark] |
+----------------+---------------------------------------------+
| 1 Welcome      | Page title                                  |
| 2 Detection    | Plain-language explanation                  |
| 3 Hardware     |                                             |
| 4 Modules      | step content                                |
| 5 Your Grips   |                                             |
| 6 Grips        |                                             |
| 7 Images       |                                             |
| 8 Generation   |                                             |
| 9 Installation |                                             |
+----------------+---------------------------------------------+
| status message        [progress] [Show log] [Back] [Next]    |
| (collapsible log)                                            |
+--------------------------------------------------------------+
```

| Page | Content |
|---|---|
| Welcome | step overview, logo, settings path, recovery warnings |
| DCS Detection | installation dropdown, browse buttons, defaults toggle, result table |
| Hardware | Use checkbox, DCS name, connected, "Recognised as" dropdown, label |
| Modules | module list with install choice; binding detail table below |
| Your Grips | tick the grips you own (limits the next page) |
| Grips | aircraft x base x grip table, copy-to-all |
| Images | hardware list with image state; preview, candidate dropdown, search/upload/callouts |
| Generation | day/night, output folder, page list and preview |
| Installation | destination list, state, per-file Skip/Replace/Rename, outdated-page option |

## 4. Application flow

`detect -> scan -> identify -> setup -> select modules -> owned grips -> grips -> images/callouts -> generate -> install`

Moving forward checks each earlier page's `ready()`. Changing anything that affects page content
discards the generated set. Long work runs in a `Task` on the Qt thread pool; navigation is locked
meanwhile and signals are delivered queued to the UI thread. Errors surface as a dialog plus log
entry, and the step can be retried.

## 5. Class structure

| Class | Responsibility |
|---|---|
| `DcsInstallation`, `Device`, `Module`, `Binding`, `ScanResult` | data |
| `Scanner` | walk input folders, produce a `ScanResult` |
| `DcsDefaults` | evaluate default profiles per aircraft and device |
| `HardwareDatabase`, `Item` | components and grips |
| `ImageProvider` (+ `ProductPageProvider`, `BingProvider`, `WikimediaProvider`), `ImageStore` | pictures |
| `PageSet`, `Row` | renderer input |
| `InstallItem` | one planned copy |
| `conflicts.Conflict`, `Controller` | double bindings (`core/conflicts.py`, read only) |
| `missing.Missing`, `Basic` | advice on unbound functions (`core/missing.py`, read only): `BASICS` are name patterns matched against `Module.functions`, the command list of the DCS profile |
| `backup.Backup`, `Difference` | zip of `Config\Input` with SHA-256 per file; restore makes a safety backup first (`core/backup.py`) |
| `Config` | persistence |
| `KneeboardService`, `Profile`, `GeneratedModule` | application logic |
| `MainWindow`, `Page` subclasses, `Task`, `CalloutEditor` | UI |

## 6. DCS parsing

- Installations: `Saved Games\DCS` and `DCS.openbeta` (known-folder API, so relocated folders
  work); program folder from `HKCU\SOFTWARE\Eagle Dynamics`.
- Per aircraft: `Config\Input\<profile>\joystick\<Device {GUID}>.diff.lua`. Keyboard, mouse,
  head trackers and GUID-less template files are ignored.
- Diffs only record changes, so defaults are read from the install: `entry.lua` maps the input
  folder to a module profile; `<Device>.lua` or `default.lua` is evaluated; then the user's diff is
  applied. As in DCS, the module's `<Device>.diff.lua` template applies only without a user diff.
- Diff entries are matched to commands by name rather than DCS's numeric command hash. Commands
  sharing a name share the match.
- Default camera ("View") assignments are omitted; user-made ones are kept.
- Security: user files are parsed as data and never executed. Default profiles from the install run
  in Lua 5.1 with no `io`, `os`, `require` or Python access, and can only read inside the install.
- Connected devices come from DirectInput enumeration (same instance GUIDs DCS uses), falling back
  to `dcs.log`. Per device name, unattached GUIDs are old entries when another is attached; if none
  is, all but the most recently used. Old entries are unticked and hidden. A disconnected GUID
  without user button bindings is dropped from a module.
- Modules not installed any more still list the user's diffs.

## 7. Image acquisition

Order: manufacturer product page (`og:image`, URLs in `hardware.json`), image search, Wikimedia.
Search results must contain at least two words of the product name. Only public http(s)
addresses are fetched (every redirect re-checked), 15 MB and 40 MP caps, decode and re-encode with
Pillow. Quality = resolution plus a Laplacian blur check (Pillow); ranking favours manufacturer
domains, size and relevance. The user confirms before anything is sent online (product names only)
and has the final choice; uploads always take precedence.

## 8. Rendering

1536x2048 (DCS's 3:4 kneeboard), day and night palettes, Bahnschrift/Segoe UI at 29-70 px.
Diagram priority: photo with user callouts, built-in schematic, plain photo, none. Up to 22 bound
controls get labelled boxes with leader lines; beyond that numbered badges only. Every page set
ends with a complete table (input, control name, function), continued over as many pages as needed.
Modifier combinations read `[Btn 4] + Function`.

`core/guide.py` is the default layout: controls sharing a name prefix ("TMS Up", "TMS Down") or a
spot become one label, labels are stacked in two columns without overlap, and overflow continues on
a new page. Callouts are stored per picture, `hotspots[id].views[path]`, one page per marked picture.

## 9. Installation

Targets `Saved Games\DCS\Kneeboard\<unit type>` (variants sharing a profile, such as SA342, get a
copy each). `plan()` marks files new, identical or conflicting; conflicts default to Skip.
`execute()` re-checks each target, writes via a temporary file and collects failures. Outdated pages
are deleted only on request and only if unchanged since the app installed them.
`GripAssignments.txt` is also copied to the Kneeboard root.

`core/cleanup.py` is the only code that changes DCS input files, and only on request: it moves files
of unattached IDs to `DCS-Bindings-Backups\<time>` with a record written before each move,
optionally copies to the single attached twin first (never overwriting), refuses while DCS runs,
and restores without replacing newer files.

## 10. Extending

- New hardware: add a JSON file to `hardware.d` with `components` / `grips` entries
  (`match` regexes, `slot`, `controls`, `native_grip`, `urls`, `search`).
- New image source: subclass `ImageProvider` and append to `images.PROVIDERS`.
- New aircraft naming: `data/modules.json`.
- New diagram: add a builder to `schematics.BUILDERS`.
- Home-made boxes: DCS-ButtonBox (`ui/box_tool.py`, entry `buttonbox.py`; `core/livepad.py` reads
  DirectInput state and turns it into DCS keys) writes one hardware pack per box (`custom: true`).
  `drawing` is the list of shapes and controls (`core/panel.py`: type, centre, size, text, and one
  slot per input); `panel` (key -> x, y, shape) is derived from it and is what callouts use.
  `ui/panel_board.py` is the drawing surface. Custom definitions take priority over built-in
  matching; `schematics.custom_panel` draws them.
- Change detection: `core/history.py` keeps a signature per set of pages in `<home>/last_pages.json`
  (inputs: the `PageSet`, picture file stamps, style and layout; bump `PAGE_VERSION` when drawing
  changes). `generate` reuses a set whose signature and files still match. `core/setups.py` saves
  the choice keys of the config under `<home>/setups/`.
- Shared pages: config `page_groups` (devices, title, columns, text), `page_drawing` (device ->
  size) and `page_edits` (module -> device -> key -> hide/text, applied in `page_set`).
  `KneeboardService.page_jobs` decides what gets pages of its own; `core/combined.py` flows a
  group down the columns; `ui/combine_dialog.py` edits it with a live preview.

## 11. Future enhancements

- Capture button presses (DirectInput) to place callouts and name controls by pressing them.
- Community packs: verified button maps and annotated photos per base + grip.
- Modifier layers as separate pages; filter by category (HOTAS only, for example).
- Optional search API key for dependable image search.
- Watch `Config\Input` and offer to regenerate after binding changes.
- PyInstaller build and installer.
