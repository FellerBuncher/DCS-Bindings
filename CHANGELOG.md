# Changelog

## 1.5.0 - 2026-12-30

- Added a [license](LICENSE): free to use and share unchanged, not to change.
- At startup the app looks on GitHub for a newer version and, if there is one, shows a button that
  opens its download page. Switch it off on the *Welcome* step.
- *Your Setup* asks whether you have a throttle, a collective or both. An earlier answer is kept.
- *Module Review* offers throttle, collective or both per aircraft only if you have both; with one
  of them the choice is gone.
- **Missing functions…** advises per aircraft which functions are on none of your controllers.

## 1.4.1 - 2026-12-13

- Both exes are much smaller, about 43 MB instead of 113 MB: OpenCV, NumPy and unused parts of
  Qt are no longer packed. The blur check for pictures now uses Pillow.

## 1.4.0 - 2026-12-13

- DCS-ButtonBox: 2-pos and 3-pos switches can be rotated to sit sideways, like sliders (*Rotate*, or
  the R key). A sideways switch has Left and Right instead of Up and Down.

## 1.3.0 - 2026-12-13

- DCS-ButtonBox: **Box sizes…** draws a box from width, length and height, with a choice of
  edges. Drag a side's edge to change its height, locked to the same on all sides if wanted.
- DCS-ButtonBox: single sides can be left out, and the whole box can have a colour.
- Version 1.2.0 and older show such a box with the standard sizes and no colour.

## 1.2.0 - 2026-12-13

- DCS-ButtonBox: controls and shapes on the top, bottom and sides of the box, shown unfolded around
  the front, also on the kneeboard pages. Version 1.1.0 would pull them onto the front.

## 1.1.0 - 2026-12-12

### DCS-ButtonBox
- Draw the panel in the tool: squares, rectangles, circles, free shapes and lines, with draggable
  points, cut-off corners, rounded corners, a colour per object, fill colours and a grid that can
  be shown or hidden.
- Buttons, digital encoders, analog potmeters, sliders, 2 to 30 position dials and 2-position and
  3-position switches. Each control asks for its own inputs; move, resize, duplicate and undo.
- **Remap all controls** wires an imported box to your own hardware.
- Boxes saved by 1.0.0 open unchanged.

### Kneeboards
- Combine controllers on shared pages, with a preview, and leave bindings off or reword them.
- Only changed pages are generated again, with a list of what changed; bindings edited in DCS are
  noticed.
- Saved setups, including an automatic one of the last generation.

## 1.0.0 - 2026-12-03

First release.

### Kneeboards
- Reads the controller bindings of the installed DCS modules, including DCS's default bindings;
  keyboard and mouse are left out.
- Kneeboard pages per aircraft and device: labelled drawing or table, day or night.
- Install into `Saved Games\DCS\Kneeboard`, per aircraft and page; nothing is overwritten without
  a choice.
- Desktop PDF listing which grips to use for each module, planes and helicopters apart.

### Hardware
- 129 controllers and grips, most with picture links; search or upload your own pictures and place
  callouts on them.
- Grip choice per aircraft, owned grips, throttle and/or collective per module.
- Positions for like devices (Left, Right, Bottom, ...), printed on their pages.
- DCS-ButtonBox: build your own button box by clicking a spot and pressing the button; export and
  import boxes.

### Looking after your bindings
- Back up DCS's controls folder and restore it per aircraft.
- Warnings for double bindings.
- Clean up files left behind by old controller IDs.
