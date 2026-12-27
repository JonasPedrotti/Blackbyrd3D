# Roadmap

Where Blackbyrd3D is heading, in rough order. There are no dates, and
priorities can shift as the project grows.

If you run into problems, please open an
[Issue](https://github.com/JonasPedrotti/Blackbyrd3D/issues/new/choose).
I read every issue, and I try
to prioritise them: crashes and lost work first, then bugs that block real
work, then everything else.

## 1. Solid basics

Fixing, testing and more fixing. Before anything new gets built on top, what
is already there has to be reliable: reported bugs and the ones still hiding
get fixed, a growing test suite keeps them fixed, and Windows, macOS and
Linux work the same way. The rough edges in the interface, file handling and
performance get smoothed out along the way.

- Sign the Windows installer, through SignPath Foundation's free programme
  for open source, so Windows stops warning about an unknown publisher.
- Linux: let a torn-off Wyrm window be dragged by its title bar again after
  it was docked once, and centre dialogs on COSMIC, which places windows
  itself.

## 2. Expanding the base

More commands for modelling and drafting, so everyday work does not run
into missing tools. That means the core modelling commands that are still
missing, more dimensions, annotations and layout tools, and better import
and export for common file formats.

- An anaglyph stereo view for red and cyan glasses, with adjustable eye
  separation and focal length.
- Translations of the interface into other languages.

## 3. Wyrm

Grow the node editor into a real way to build and drive models. That takes
more components for geometry, math, lists and data, more ways to drive the
model from a graph and feed results back into it, better handling of large
graphs and clearer feedback when something fails.

- Loops: run part of a graph again and again, each pass building on the
  last, for growth, relaxation and other step by step forms.
- Switch between a horizontal and a vertical workflow: the graph runs from
  left to right or from top to bottom, whichever you prefer.

## 4. Assembly

Mate, Hinge, Slider, Gear, Pose with Shift+drag for a whole chain, and
motors with Play are there. Next, moving a mechanism gets easier.

- Send a part to a target point and let the joints work out how to get there.
- Cams: a follower that moves along a given curve.
- Animation: a simple timeline for parts, joints and the camera. Move the
  playhead, pose the model, set a keyframe, and Blackbyrd3D fills in the
  motion between.
- More joints: a ball joint, and a screw that moves along as it turns.
- Exploded view: pull an assembly apart to show how it goes together, in the
  model and on a sheet.
- Parts list: count the parts of an assembly and put the list on a sheet,
  with numbered balloons pointing at the parts.

## 5. Laser

Laser cutting and engraving, primarily for **Ruida controllers**.

- Clean 2D output, with what is cut and what is engraved kept apart.
- Speed, power and passes per layer.
- A preview that shows the job and its order before it runs.
- Direct communication with your laser: send jobs, frame the work area and
  control the machine right from Blackbyrd3D.

## 6. CAM

Basic CNC toolpaths, primarily for **GRBL** controllers, including the
popular Arduino Nano based boards.

You pick your machine once, and Blackbyrd3D only shows what that machine
needs. Simple jobs stay simple, more detail is there when you ask for it.

- Simple 2D and 2.5D toolpaths: profiles, pockets and drilling.
- Tool and material settings with sensible defaults.
- G-code output that GRBL understands, and a preview of the toolpath.
- Run G-code on a machine modelled in Blackbyrd3D, such as a 3D printer, and
  watch its axes move.
- Robot arms, such as the Dobot Nova 5, as another machine: the same simple
  2.5D workflow with the tool held upright, and the workpiece measured once
  in a guided step.
- More detail for robot arms only on request: a tilted tool, orientation
  along a surface, single poses, and the real robot moving live in the
  viewport.
- Paths a tool runs along, the same for every machine: picked as edges,
  drawn on the parts or found where parts meet, the tool angled half way
  between the two faces and tipped along the path. Welding seams with a
  robot arm come first, then a program for the robot.
- Five-axis milling on the same paths, with the machine chosen once and the
  same steps from path to program.

Ideas and requests are welcome on
[GitHub](https://github.com/JonasPedrotti/Blackbyrd3D).
