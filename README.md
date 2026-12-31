<div align="center">

<img src="assets/logo-256.png" alt="" width="96">

# Blackbyrd3D

**Open-source NURBS modelling for Rhino users and 3D CAD designers.**<br>
One program for 2D drawing and 3D planning, from first sketch to finished plan.<br>
With the commands and `.3dm` files you know, on its own OpenCASCADE kernel.<br>
Linux, Windows and macOS. Free.

Built on [Serpentine3D](https://github.com/chisomobanzi/Serpentine3D) by Chisomo Banzi.

[**Website**](https://www.blackbyrd3d.com/) · [**Download**](#download) · [Documentation](docs/index.md) · [Coming from Rhino?](docs/coming-from-rhino.md) · [Roadmap](ROADMAP.md) · [Issues](https://github.com/JonasPedrotti/Blackbyrd3D/issues)

https://github.com/user-attachments/assets/a65425a0-7c4d-4b4c-b75c-a25835626488

</div>

<p align="center">
  <img src="https://img.shields.io/github/downloads/JonasPedrotti/Blackbyrd3D/total?label=downloads%20total"
       alt="Downloads in total">
  <img src="https://img.shields.io/github/downloads/JonasPedrotti/Blackbyrd3D/latest/total?label=downloads%20latest"
       alt="Downloads of the current version">
</p>

## What it does

<table>
  <tr><td><b>Model</b></td><td>Exact NURBS curves, surfaces and solids</td></tr>
  <tr><td><b>Draw</b></td><td><a href="docs/howto/drawings.md">Sheets</a> in any size with live details, dimensions and hatching, out as PDF or DXF</td></tr>
  <tr><td><b>Work as in Rhino</b></td><td>More than 200 <a href="docs/reference/commands.md">commands</a> with the names, shortcuts and tools you know</td></tr>
  <tr><td><b>Exchange</b></td><td><code>.3dm</code>, STEP, DXF, SVG, OBJ, FBX and STL in and out, <a href="docs/reference/file-formats.md">and more</a></td></tr>
  <tr><td><b>Assemble</b></td><td><a href="#assembly">Joints</a> that let the parts of a model move</td></tr>
  <tr><td><b>Automate</b></td><td><a href="#wyrm">Wyrm</a> node editor, <a href="docs/howto/scripting.md">Python scripts</a>, <a href="docs/howto/ai-mcp.md">AI assistants over MCP</a></td></tr>
</table>

## Better than in Rhino

<table>
  <tr><td><b>Moving parts</b></td><td>Hinges and sliders built in, without plugin</td></tr>
  <tr><td><b>Far from the origin</b></td><td>Clean display at survey coordinates</td></tr>
  <tr><td><b>Smart symbols</b></td><td>Level marks, scale bars and north arrows</td></tr>
  <tr><td><b>Better workflows</b></td><td>Many little quality-of-life features</td></tr>
  <tr><td><b>MeshToBrep</b></td><td>Meshes become solids with real holes and fillets</td></tr>
</table>

Not here yet: SubD, a production render engine and some specialist commands.
[The full list](docs/coming-from-rhino.md#not-here-yet).

## How it differs from Serpentine3D

Blackbyrd3D started from Serpentine3D and has been shaped by professional
work ever since: real projects and plans, real client files, and whatever gets in the way
gets fixed.<br>
That is where the reworked interface, [Wyrm](#wyrm), [Assembly](#assembly),
the many new and fixed commands, the better `.3dm` and DXF import and the
smaller file sizes come from.

## Download

| Platform      | Download                                                                                                                           | Size        | Notes                                                                                                                                                               |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Linux**     | [Blackbyrd3D-x86_64.AppImage](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-x86_64.AppImage)   | 284&nbsp;MB | Make it executable and run it. Nothing to install.                                                                                                                  |
| **Linux ARM** | [Blackbyrd3D-aarch64.AppImage](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-aarch64.AppImage) | 259&nbsp;MB | 64-bit ARM with glibc 2.39 or newer, such as Ubuntu 24.04 or Fedora 40. E57 import is not available there yet.                                                      |
| **Windows**   | [Blackbyrd3D-Setup-x86_64.exe](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-Setup-x86_64.exe) | 118&nbsp;MB | Unsigned for now: choose **More info**, then **Run anyway**.                                                                                                        |
| **macOS**     | [Blackbyrd3D-arm64.dmg](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-arm64.dmg)               | 205&nbsp;MB | Apple Silicon, macOS 14 or newer. Not notarized yet: on first launch macOS blocks it, then open **System Settings > Privacy & Security** and click **Open Anyway**. |

On Linux, make the AppImage executable and start it:

```bash
chmod +x Blackbyrd3D-x86_64.AppImage   # allow it to run, once
./Blackbyrd3D-x86_64.AppImage          # start it
```

On ARM:

```bash
chmod +x Blackbyrd3D-aarch64.AppImage   # allow it to run, once
./Blackbyrd3D-aarch64.AppImage          # start it
```

Needs a GPU with OpenGL 3.3.

[Install guide](docs/getstarted/install.md) · [Release notes](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest) · [Privacy](docs/privacy.md) · [Code signing policy](docs/code-signing.md)

## Examples

Four examples open from the welcome screen, or any time from Help >
Examples, so there is something to try before you draw a line.

|                                                                                                                                                                 |                                                                                                                                                                   |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| <img src="assets/examples/quarter.png" alt="A city quarter, half in plaster colour and half ghosted, with a clipping plane cutting open a building and the garage under it">            | <img src="assets/examples/flange.png" alt="Workshop drawing of a flanged hub: front view with countersunk holes and keyway, section A-A hatched and dimensioned"> |
| **3D modelling** with solids, boolean operations, clipping planes, blocks, subobject transformation and display modes.                                          | **2D drafting** with lineweights, material hatches, dimensions, level marks and text.                                                                             |
| <img src="assets/examples/arm-sheet.png" alt="Workshop drawing of an excavator arm: side view, top view and bucket linkage, with dimensions and a shaded view"> | <img src="assets/examples/scan.png" alt="Lidar point cloud of the mountain village Soglio on its terrace above the valley, coloured from the orthophoto">         |
| **Workshop sheets** with live views of the solid model, import & export Layout and scale bars & north arrows.                                                   | **Point clouds** from E57 and PLY with millions of points, and JGW pictures, in real-world coordinates. Example © swisstopo.                                      |

## Wyrm

Wyrm is a visual node editor for parametric modelling. Wire components into
a graph, pick objects from the model as inputs, drag a number slider and
watch the geometry follow. Data flows as trees of branches, with graft,
flatten and reverse on any port, so one graph can handle a single curve or
hundreds of them.

<img src="assets/examples/wyrm.png" alt="The Wyrm example graph docked under the viewport: points lifted into a terrain mesh, cut into contours and labelled, each shown in its own colour">

Grasshopper users will feel at home: the wires, the data trees and even the
short names you type to find a component work the way you know. Some of the
roundabout steps are gone, though. One Divide Curve splits by count or by
length, and one Custom Preview sets colour, opacity and line width.

## Assembly

Put parts together and watch them move.

|                                                                  | Command    | What it does                                                                                                                           |
| :--------------------------------------------------------------: | ---------- | -------------------------------------------------------------------------------------------------------------------------------------- |
|   <img src="assets/icons/mate.png" alt="Mate icon" width="36">   | **Mate**   | Brings one part to another by a face, an edge or a corner. A screw lands in its hole with two clicks, and Copy puts one in every hole. |
|  <img src="assets/icons/hinge.png" alt="Hinge icon" width="36">  | **Hinge**  | Joins two parts so that one turns on the other, like a door or a lever.                                                                |
| <img src="assets/icons/slider.png" alt="Slider icon" width="36"> | **Slider** | Joins two parts so that one slides along the other, like a drawer or a piston.                                                         |
|   <img src="assets/icons/pose.png" alt="Pose icon" width="36">   | **Pose**   | Moves the parts on their joints: drag them in the model, type a value or use a SpaceMouse.                                             |

The Joints panel lists every joint with a slider, a home position and
limits. A right-click on the toolbar shows the Assembly tools there.

<img src="assets/examples/arm-joints.png" alt="The excavator arm in Pose: the stick lit up with its hinge axis, the Joints panel with a slider for every joint on the right">

Closed mechanisms move as one. In the excavator arm from the welcome
screen, push a cylinder and the boom lifts, or pull the bucket and its
linkage and cylinder follow. Joints are optional and hold nothing back:
every part can still be edited as before.

Many thanks to [Pr0polis](https://github.com/Pr0polis) for the ideas behind
this, worked out in
[blackbyrd3d-assembly-kinematik](https://github.com/Pr0polis/blackbyrd3d-assembly-kinematik).

## Roadmap

<table>
  <tr><td><b>Solid basics</b></td><td>Nearly there</td><td>Fixing and testing until what is there is reliable</td></tr>
  <tr><td><b>Expanding the base</b></td><td>In progress</td><td>More commands for modelling and drafting</td></tr>
  <tr><td><b>Wyrm</b></td><td>In progress</td><td>More components, loops and large graphs</td></tr>
  <tr><td><b>Assembly</b></td><td>In progress</td><td>Gears, motors and whole chains of joints that follow</td></tr>
  <tr><td><b>Laser</b></td><td>Next</td><td>Cutting and engraving on Ruida controllers</td></tr>
  <tr><td><b>CAM</b></td><td>Later</td><td>Simple CNC toolpaths for GRBL</td></tr>
</table>

What each step means: [ROADMAP.md](ROADMAP.md).

## How it is made

I have spent thousands of hours in Rhino, on 2D plans, 3D planning, point cloud surveys and product design. So I know exactly how a program like this has to work for a good workflow.

The architecture, features and design decisions come from me, and AI helps with writing the code. Every change is manually tested in the running app, alongside an automated test suite. The branding and visual identity are designed by hand.

It is also not a hobby project that gets dropped next month.
I use Blackbyrd3D for my own professional work every day, so I'm personally invested in making it better and keeping it actively maintained.

You can see that commitment reflected in the activity graph on my [GitHub profile](https://github.com/JonasPedrotti/).

## Give it a try

Open one of your own files and see how far you get. Blackbyrd3D is young and
you will run into bugs, so tell me what breaks and what you miss: every
[issue](https://github.com/JonasPedrotti/Blackbyrd3D/issues) gets read and
shapes what comes next. Sample files and documentation fixes help too.

Issues help more than pull requests. If you want to work on the code, please
open an issue first and see [CONTRIBUTING.md](CONTRIBUTING.md).

**Blackbyrd3D is free and open source, and always will be.** It is MIT
licensed, and everything in its installers is open source: no subscription, no
licence server, no account. What is free today stays free.

To fund the work, I plan to offer services and separate, optional add-ons. They
will never be part of this repository or its installers, and Blackbyrd3D is
complete without them.

## More of my work

Curious what else I make? My other projects are at
[jonas-pedrotti.com](https://jonas-pedrotti.com/en/).
