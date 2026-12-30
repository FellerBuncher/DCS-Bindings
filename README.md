# DCS-Bindings

Windows desktop app that turns your DCS World controller bindings into kneeboard pages, one set per
aircraft, and optionally installs them into `Saved Games\DCS\Kneeboard`.

## Download

Take `DCS-Bindings.exe` (and, to build button boxes separately, `DCS-ButtonBox.exe`) from the
latest [release](https://github.com/FellerBuncher/DCS-Bindings/releases/latest). Needs 64-bit
Windows 10 or 11. Changes per version are in [CHANGELOG.md](CHANGELOG.md).

At startup the app asks GitHub for the latest release. If that is newer, a button at the top opens
its download page; nothing is downloaded or replaced by itself. Untick *Look for a newer version* on
the *Welcome* step to switch it off. The check only sees **public** releases, in the repository named
in `dcskb/core/update.py`.

## Single .exe

`DCS-Bindings.exe` runs on its own, without Python. Copy it anywhere; settings stay
in `%APPDATA%\DCSKneeboardGenerator`. The first seconds of each start are spent unpacking. The file
is not code-signed, so Windows SmartScreen or antivirus may warn on another PC.

Rebuild after code changes with `build.ps1`. To check a build without touching DCS or your
settings: `DCS-Bindings.exe --selftest report.txt`.

## Start from source

Double-click `run.bat`. On a new machine it creates `.venv` and installs `requirements.txt` first
(Python 3.10+ required).

## Use

1. **Welcome** - optionally choose a header logo.
2. **DCS Detection** - press *Read bindings*.
3. **Hardware Detection** - confirm each controller; pick a match for unrecognised ones, and set
   a *Position* for like devices.
   *Connected* is what Windows reports now. Bindings left under an earlier ID of a controller are
   hidden as old entries (tick *Show old entries* to see them).
4. **Your Setup** - say whether you have a throttle, a collective or both.
5. **Module Review** - tick aircraft and choose *Generate only* or *Generate and install*.
   If you have both a throttle and a collective, also choose which each aircraft uses, or
   *Throttle + collective*; helicopters start on *Collective*, everything else on *Throttle*.
6. **Your Grips** - tick the grips you own.
7. **Grip Selection** - say which grip is on each stick and collective base, per aircraft.
8. **Image Review** - search or upload pictures; *Callouts & names* places labels on a photo.
9. **Kneeboard Generation** - generate and preview. Output goes to `Documents\DCS Kneeboards`,
   and *DCS-Bindings - Grips per module.pdf* is saved to your desktop.
10. **Installation** - tick the aircraft and the pages of each that go into DCS (remembered),
    review conflicts (Skip, Replace, Rename), then *Install*.

## Cleaning up old controllers

**Hardware Detection > Clean up old controllers** lists controller IDs that are not plugged in but
still have binding files. Old IDs are pre-ticked; merely unplugged devices are not. Files are moved
to `Saved Games\DCS\DCS-Bindings-Backups`, never deleted, and **Restore this cleanup** puts them
back. Where the plugged-in controller of the same name has no file for an aircraft, the old one can
be copied to it first. DCS must be closed.

## Positions of like controllers

Next to *Recognised as*, *Position* says where a controller sits: Left, Right, Center, Top, Bottom,
Inner/Outer left or right, a corner, or any text you type. It is printed large on that device's
kneeboard pages, used in file names and lists, and sets the page order from left to right. Not sure
which row is which? Press **Which one is which?** and then a button on the device.

## Backing up and restoring bindings

**Back up / restore bindings** (top right) zips DCS's whole `Config\Input` folder into
`Documents\DCS-Bindings Backups`. To restore, pick a backup and tick the aircraft; each shows how it
differs from now. DCS must be closed. The present state is backed up automatically first, so a
restore can be undone. Files made after the backup are kept unless you ask to remove them.

## Double bindings

After reading the bindings the app warns about:

- one axis function driven by several axes (often DCS's own default pitch or roll on a panel);
- one button or axis with several functions;
- a modifier button that also has a function of its own;
- optionally, one function on several buttons (usually on purpose).

**Module Review** shows the count per aircraft and highlights the rows; **Double bindings…** lists
them, saves the list as text and lets you mark one as on purpose. The app does not change your
bindings: clear them in DCS. Plugged-in controllers are asked which axes they really have, so DCS
defaults on non-existing axes are ignored. Unplugged controllers are not checked.

## Missing functions

**Module Review** also counts the basic functions of each aircraft that are on none of your
controllers: flight axes, trim, trigger, weapon release, countermeasures, radio, gear, flaps and so
on. **Missing functions…** lists them with the names to look for in DCS, can add the other switches
DCS files under the stick, throttle or collective, and lets you mark one as not needed. The advice
only contains functions DCS offers for that aircraft, so it needs the DCS program folder and
*default bindings* included. Functions are recognised by name, so an oddly named one can be missed.
Keyboard and mouse bindings are not looked at.

## What is remembered

Every choice is saved as you make it. At the next start the app reads your bindings again and
returns to the step you were on, with the same window size.

## Page layouts

**Guide layout** (default) looks like a flight guide: the hardware drawing in the middle, one label
per switch with an arrow, and modifier combinations in red underneath. It needs marked controls: a
built-in diagram, your own button box, or a picture you marked with *Callouts & names*. Mark several
pictures of one device to get a page for each. Devices with nothing marked fall back to the **table
layout**.

**Drawing from PDF** (Image Review) cuts a drawing out of a manual you own: frame it, erase the
printed labels, then mark the controls. For the Warthog stick and throttle,
`tools\import_warthog_drawings.py "<A-10C Warthog Guide.pdf>"` does this from pages 8 and 9. The
artwork stays in your settings folder and is not part of the app; it belongs to its authors.

## Swapping grips

A grip is a set of switches; the base it sits on decides which button numbers they send. Name and
mark a grip once (*Callouts & names*), then for another base use **Grip Selection > Button numbers
on this base**. *Suggest from my bindings* proposes numbers from functions you have bound on both.
Until you save that screen the app shows plain button numbers rather than guessing. Built in:
Warthog grip on the MOZA AB9 (trim hat sent as buttons 28-31, as seen in real bindings; MOZA
Cockpit can change this). No numbering is built in for the Virpil Rotor TCS collective, and
a base's own extra buttons are not carried between grips.

## Only what changed, and saved setups

Generating again keeps every page that would come out the same and redraws only the rest (*Redo
unchanged pages* forces all of them). **Kneeboard Generation** lists, per aircraft, what changed
since the last time. Bindings you change in DCS are noticed when you switch back to the app, and
after a restart the pages of an unchanged setup are there without generating.

**Saved setups…** (top bar) stores all your choices under a name, to switch back later. The setup of
your last generation is saved automatically. DCS bindings and button box definitions are not part of
a setup.

## Fewer pages: combine controllers

On **Kneeboard Generation**, *Combine & edit pages…* puts several controllers on shared pages: each
gets a small drawing and a compact list, in one or two columns. *Suggest* puts the MFD frames
together and the other small panels together. Per shared page you set the title, columns and text
size; per controller the drawing size and order. You can also leave single bindings off a page or
reword them (per aircraft; this applies to normal pages too). The preview on the right shows the
result and the page count; *Cancel* changes nothing.

## Your own button boxes: DCS-ButtonBox

A separate program, `dist\DCS-ButtonBox.exe` (or *New button box* on **Hardware Detection**, which
opens it too).

1. Pick **Button**, **Encoder** (digital knob: a button per click), **Potmeter** (analog knob:
   an axis), **Dial** (a selector; type 2 to 30 in *Positions*), **Slider**
   **2-pos switch** or **3-pos switch** and click where it sits. A slider or switch can be mounted
   sideways: set *Rotate*, or press **R**. A sideways switch asks for left and right.
2. The tool asks for each thing it can send (switch up, down, middle; encoder left, right, push; potmeter
   turn, push).
   Do it on your box; *Skip* the ones that send nothing. A knob or slider that moves an axis is
   recognised by itself. The first press also picks the device.
3. Type its label (for example *Gear*; the inputs become *Gear Up*, *Gear Down*) and place the
   next one. Press *Save button box*.

Drag with **Square**, **Rectangle** or **Circle** to draw frames and outlines, with a caption if you
like; *Corners* sets how round squares and rectangles are, and *Fill* colours a shape. *Colour* gives
any control or outline its own colour. **Select / move** drags and resizes; arrow keys nudge, Ctrl+D duplicates, *Delete* removes,
Ctrl+Z undoes. Untick *Ask me to press…* to draw the whole panel first and wire it afterwards with
*Press all*. The drawing is what appears on the kneeboard pages.

While nothing is waiting, pressing a control on the box lights up its marker, so you can check your
work. *Use a photo* lets you point at the controls on a picture instead of drawing them. **Free shape** and **Line** draw point by point (click the first point to close a shape; Enter or a
double click ends a line; Shift keeps a segment level, upright or diagonal). Drag the points to
reshape, double-click a line to add one, or use **Cut corner**; a square, rectangle or circle gets
points with **Edit points** or a double click in *Select / move*. **Show grid** draws guide lines
that are not printed.

**Top, bottom and sides** unfolds the box around its front, for controls you cannot see head-on.
Place and draw there as on the front, or drag things across. Sides that have something on them
appear on the kneeboard pages too.
**Box sizes…** draws the box from its width, length and height in mm, with sharp or rounded
edges. The top and bottom always have the front's width and the sides its length; drag the grip on
a side's outer edge to change its height, on all four at once while **Same height on all sides** is
ticked. Untick a side under **Sides** to leave it out, for instance the one the box is mounted on. **Box colour** paints the whole box; lettering turns
light on dark colours.

**Export**
and **Import** share a box as one `.dcsbox` file. Whoever imports it can edit
everything, or press **Remap all controls** to keep the drawing and names and press each control on
their own box. The tool only reads controllers; it does not take
them away from DCS.

## Limits worth knowing

- **Button names and built-in diagrams** exist for the Thrustmaster Warthog stick (on its own base),
  Warthog throttle and Cougar MFD. Every other combination shows DCS button numbers until you name
  the controls and place callouts in *Callouts & names*. Button numbers depend on base *and* grip,
  so the app does not guess them.
- The built-in diagrams are schematic: positions are indicative, not a scale drawing.
- **Online pictures:** many controllers have a photo link checked by eye in `hardware.json`; the
  rest are searched in flight-sim shops, then image search, and are unchecked. Some sites refuse
  automated requests. *Open web search* plus *Upload images* always works. Photos belong to their
  makers and are cached on your PC only.
- Matching patterns for hardware other than what DCS names clearly are untested; fix a wrong match
  on the Hardware Detection step.
- DCS.openbeta detection and multiple installations are covered by code, not tested on a real
  Open Beta install.

## Third-party components

The exes contain Python, [Qt for Python (PySide6)](https://doc.qt.io/qtforpython-6/) under the
LGPLv3, Pillow, Requests, Beautiful Soup, Lupa (with Lua) and the PyInstaller
bootloader, each under its own licence. No product photos are included. DCS World and the hardware
names belong to their owners; this tool is not affiliated with them.

## Tests

```
.venv\Scripts\python.exe -m pytest -q
```

Design details: [DESIGN.md](DESIGN.md).

## License

Free to use, but not to change: see [LICENSE](LICENSE). Parts made by others keep their own licences.
