<div align="center">

<img src="assets/logo-256.png" alt="" width="96">

# Blackbyrd3D

**Open-source NURBS modelling for Rhino users and 3D CAD designers.**<br>
One program for 2D drawing and 3D planning, from first sketch to finished plan.<br>
With the commands and `.3dm` files you know, on its own OpenCASCADE kernel.<br>
Linux, Windows and macOS. Free.

Built on [Serpentine3D](https://github.com/chisomobanzi/Serpentine3D) by Chisomo Banzi.

[**Download**](#download) · [Documentation](docs/index.md) · [Coming from Rhino?](docs/coming-from-rhino.md) · [Roadmap](ROADMAP.md) · [Issues](https://github.com/JonasPedrotti/Blackbyrd3D/issues)

<img src="assets/splash.png" alt="The Blackbyrd3D splash screen" width="560">

<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/3DM-26272b?style=flat-square" alt="3DM"></a>
<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/STEP-26272b?style=flat-square" alt="STEP"></a>
<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/DXF-26272b?style=flat-square" alt="DXF"></a>
<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/SVG-26272b?style=flat-square" alt="SVG"></a>
<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/OBJ-26272b?style=flat-square" alt="OBJ"></a>
<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/FBX-26272b?style=flat-square" alt="FBX"></a>
<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/STL-26272b?style=flat-square" alt="STL"></a>
<a href="docs/reference/file-formats.md"><img src="https://img.shields.io/badge/3MF-26272b?style=flat-square" alt="3MF"></a>

</div>

<p align="center">
  <img src="https://img.shields.io/github/downloads/JonasPedrotti/Blackbyrd3D/total?label=downloads%20total"
       alt="Downloads in total">
  <img src="https://img.shields.io/github/downloads/JonasPedrotti/Blackbyrd3D/latest/total?label=downloads%20latest"
       alt="Downloads of the current version">
</p>

## What it does

- **Exact geometry.** NURBS curves, surfaces and solids on the OpenCASCADE
  kernel, not meshes. Rhino `.3dm`, STEP, DXF, SVG, OBJ, FBX and STL in and
  out; glTF, USD and 3MF out; E57 point clouds in.
- **A command line that speaks Rhino.** `loft`, `setpt`, `filletedge`,
  `booleanunion` and more than 200 others, with Rhino's aliases, object
  snaps, layers and a gumball that pushes faces and rounds edges by hand.
- **Drawings from the model.** A4 to A0 sheets with live detail views,
  hidden-line views, dimensions, level marks, hatching and title blocks,
  printed to vector PDF.
- **Headless.** Script it in the built-in editor, batch it with
  `byrd3d-batch`, or let any MCP client drive a live session. See the
  [scripting guide](docs/howto/scripting.md) and the
  [assistant and MCP guide](docs/howto/ai-mcp.md).

## How it differs from Serpentine3D

Blackbyrd3D started from Serpentine3D and has changed a fair bit, with
tens of thousands of lines of code added or rewritten across some 700 files:

- **Interface.** A reworked UI with new icons, new popups and better
  workflows.
- **Commands.** Many new commands, and existing ones fixed.
- **Interoperability.** New file types, and better import of Rhino `.3dm`
  and DXF files.
- **[Wyrm](#wyrm).** A node editor for driving the model from a graph.
- **[Assembly](#assembly).** Joints that let the parts of a model move.

## Examples

Four examples open from the welcome screen, or any time from Help >
Examples, so there is something to try before you draw a line.

| | |
| --- | --- |
| <img src="assets/examples/quarter.png" alt="A city quarter, half in plaster colour and half ghosted, with a clipping plane cutting open a building"> | <img src="assets/examples/flange.png" alt="Workshop drawing of a flanged hub: front view with countersunk holes and keyway, section A-A hatched and dimensioned"> |
| **3D modelling** with solids, boolean operations, clipping planes, blocks, subobject transformation and display modes. | **2D drafting** with lineweights, material hatches, dimensions, level marks and text. |
| <img src="assets/examples/arm-sheet.png" alt="Workshop drawing of an excavator arm: side view, top view and bucket linkage, with dimensions and a shaded view"> | <img src="assets/examples/scan.png" alt="Lidar point cloud of the mountain village Soglio on its terrace above the valley, coloured from the orthophoto"> |
| **Workshop sheets** with live views of the solid model at 1:25. | **Point clouds** and JGW pictures in real-world coordinates, far from the origin. Data © swisstopo. |

## Wyrm

Wyrm is a visual node editor for parametric modelling. Wire components into
a graph, pick objects from the model as inputs, drag a number slider and
watch the geometry follow. Data flows as trees of branches, with graft,
flatten and reverse on any port, so one graph can handle a single curve or
hundreds of them.

<img src="assets/examples/wyrm.png" alt="The Wyrm example graph docked under the viewport: points lifted into a terrain mesh, cut into contours and labelled, each shown in its own colour">

The example graph on Wyrm's start page turns a set of points into a terrain,
cuts it into contours and tags the main ones with their height. Custom
Preview components give the terrain, the contours and the labels a colour
of their own.

## Assembly

Put parts together and watch them move.

| | Command | What it does |
| :---: | --- | --- |
| <img src="assets/icons/mate.png" alt="Mate icon" width="36"> | **Mate** | Brings one part to another by a face, an edge or a corner. A screw lands in its hole with two clicks, and Copy puts one in every hole. |
| <img src="assets/icons/hinge.png" alt="Hinge icon" width="36"> | **Hinge** | Joins two parts so that one turns on the other, like a door or a lever. |
| <img src="assets/icons/slider.png" alt="Slider icon" width="36"> | **Slider** | Joins two parts so that one slides along the other, like a drawer or a piston. |
| <img src="assets/icons/pose.png" alt="Pose icon" width="36"> | **Pose** | Moves the parts on their joints: drag them in the model, type a value or use a SpaceMouse. |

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

## Download

| Platform    | Download                                                                                                                           | Size        | Notes                                                                                                                                                               |
| ----------- | ---------------------------------------------------------------------------------------------------------------------------------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Linux**   | [Blackbyrd3D-x86_64.AppImage](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-x86_64.AppImage)   | 271&nbsp;MB | Make it executable and run it. Nothing to install.                                                                                                                  |
| **Linux ARM** | [Blackbyrd3D-aarch64.AppImage](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-aarch64.AppImage) | 246&nbsp;MB | 64-bit ARM with glibc 2.39 or newer, such as Ubuntu 24.04 or Fedora 40. E57 import is not available there yet.                                                      |
| **Windows** | [Blackbyrd3D-Setup-x86_64.exe](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-Setup-x86_64.exe) | 107&nbsp;MB | Unsigned for now: choose **More info**, then **Run anyway**.                                                                                                        |
| **macOS**   | [Blackbyrd3D-arm64.dmg](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-arm64.dmg)   | 191&nbsp;MB | Apple Silicon, macOS 14 or newer. Not notarized yet: on first launch macOS blocks it, then open **System Settings > Privacy & Security** and click **Open Anyway**. |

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

On a Wayland desktop it runs through XWayland, so panels can be torn off and
docked again. Set `BYRD3D_WAYLAND=1` to run it on Wayland directly. Known
issues, seen on COSMIC: once Wyrm has been docked and torn off again, its
floating window can no longer be dragged by its title bar, and dialogs open
where the desktop places them rather than centred on the window.

Each build carries the OpenCASCADE kernel and its own Python, and needs a GPU
with OpenGL 3.3. Headless use works anywhere. [Release notes](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest) · [Privacy](docs/privacy.md) · [Code signing](docs/code-signing.md)

## Give it a try

Download it, open one of your own files and see how far you get. Then let
me know: what works, what breaks, what you miss. Every
[issue](https://github.com/JonasPedrotti/Blackbyrd3D/issues) gets read, and real world feedback shapes what
comes next.

Fair warning: Blackbyrd3D is young, and you will run into bugs. With your
help, they get fixed. Thanks in advance!

## Documentation

| Start here                                         | How-to                                    | Reference                                        |
| -------------------------------------------------- | ----------------------------------------- | ------------------------------------------------ |
| [Install](docs/getstarted/install.md)              | [Drawings](docs/howto/drawings.md)        | [Commands](docs/reference/commands.md)           |
| [Your first model](docs/getstarted/first-model.md) | [Scripting](docs/howto/scripting.md)      | [File formats](docs/reference/file-formats.md)   |
| [Coming from Rhino](docs/coming-from-rhino.md)     | [Assistant and MCP](docs/howto/ai-mcp.md) | [Keyboard](docs/reference/keyboard.md)           |
|                                                    | [3D printing](docs/howto/3d-printing.md)  | [How it works](docs/explanation/how-it-works.md) |

## Roadmap

| Milestone                 | Progress                         |
| ------------------------- | -------------------------------- |
| **1. Solid basics**       | `██████████████████░░` 90&nbsp;% |
| **2. Expanding the base** | `████████████░░░░░░░░` 60&nbsp;% |
| **3. Wyrm**               | `████████░░░░░░░░░░░░` 40&nbsp;% |
| **4. Laser**              | `██░░░░░░░░░░░░░░░░░░` 10&nbsp;% |
| **5. CAM**                | `█░░░░░░░░░░░░░░░░░░░` 5&nbsp;%  |

The numbers are a very rough estimate. They can and will change.
What each step means: [ROADMAP.md](ROADMAP.md).

## Is this AI slop?

Fair question, so a straight answer: Blackbyrd3D is indeed written with a lot
of help from AI. Pretending otherwise would be dishonest.

But there is vibe coding and there is using AI as a tool. One is prompting until
something seems legit and shipping whatever comes out.
The other is deciding what gets built and how it should behave, then going back and forth between
testing by hand and working with the AI until it does exactly what it
should. Blackbyrd3D is made the second way.
And not everything comes from a prompt: the branding, for example, is
designed by hand.

Every change is tested by hand in the running app, on top of an automated
test suite. Mistakes can still slip through, as in any software. If you find
one, please [open an issue](https://github.com/JonasPedrotti/Blackbyrd3D/issues).

## Build from source

You need Python 3.10 or later and Git. The geometry kernel comes as a pip
package (`cadquery-ocp`), so there is nothing to compile and no conda or
system packages to install.

Linux and macOS:

```bash
git clone https://github.com/JonasPedrotti/Blackbyrd3D
cd Blackbyrd3D
python3 -m venv .venv                # a Python environment just for Blackbyrd3D
.venv/bin/pip install -e ".[dev]"    # the app and its test tools
.venv/bin/byrd3d                     # start the app
```

Windows (PowerShell):

```powershell
git clone https://github.com/JonasPedrotti/Blackbyrd3D
cd Blackbyrd3D
py -m venv .venv                       # a Python environment just for Blackbyrd3D
.venv\Scripts\pip install -e ".[dev]"  # the app and its test tools
.venv\Scripts\byrd3d                   # start the app
```

How to run the tests, and how CI runs them:
[CONTRIBUTING.md](CONTRIBUTING.md#running-the-tests).

## Support

Blackbyrd3D is free and always will be: no subscription, no licence server, no
"upgrade to Pro".

Bug reports, sample files and documentation fixes help the most. See
[CONTRIBUTING.md](CONTRIBUTING.md) for how to help, and
[Not here yet](docs/coming-from-rhino.md#not-here-yet) for what is missing.

MIT licensed.
