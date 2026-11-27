# DCS-Bindings

Windows desktop app that turns your DCS World controller bindings into kneeboard pages, one set per
aircraft, and optionally installs them into `Saved Games\DCS\Kneeboard`.

## Single .exe

`dist\DCS-Bindings.exe` runs on its own, without Python. Copy it anywhere; settings stay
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
3. **Hardware Detection** - confirm each controller; pick a match for unrecognised ones.
   *Connected* is what Windows reports now. Bindings left under an earlier ID of a controller are
   hidden as old entries (tick *Show old entries* to see them).
4. **Your Setup** - say whether you have a collective.
5. **Module Review** - tick aircraft and choose *Generate only* or *Generate and install*.
   Helicopters start on *Collective* (if you have one), everything else on *Throttle*; change
   any row, including *Throttle + collective*.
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

## Your own button boxes

On **Hardware Detection** press *New button box*: name it, pick the DCS device it appears as, set
the number of buttons (plus hat and axes), name the controls, and arrange them on a drawn panel or
on your own photo. Click to place, drag to move. Edit or delete it with the buttons next to it.

**Export** writes a box (names, layout, photo and callouts) to one `.dcsbox` file to share;
**Import** adds one.

Each box is saved as `%APPDATA%\DCSKneeboardGenerator\hardware.d\custom_*.json`. The box must have at least
one binding in DCS to appear as a device.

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

## Tests

```
.venv\Scripts\python.exe -m pytest -q
```

Design details: [DESIGN.md](DESIGN.md).
