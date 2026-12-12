# Changelog

## Unreleased

- DCS-ButtonBox: draw the panel in the tool with squares, rectangles and circles, and place
  buttons, digital encoders, analog potmeters, sliders, 2 to 30 position dials, 2-position and 3-position switches. Squares and
  rectangles can have sharp to very round corners. Each control asks for its own inputs, with
  move, resize, duplicate and undo. Boxes saved by 1.0.0 open unchanged.
- DCS-ButtonBox: a colour per control and outline, and a fill colour for shapes.
- Only changed pages are generated again, with a list of what changed; bindings edited in DCS are
  noticed.
- Saved setups, including an automatic one of the last generation.
- DCS-ButtonBox: **Remap all controls** wires an imported box to your own hardware.
- DCS-ButtonBox: free shapes and lines drawn point by point, draggable points, cut-off corners and
  a grid that can be shown or hidden.
- Combine controllers on shared kneeboard pages, with a preview, and leave bindings off or reword
  them.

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
