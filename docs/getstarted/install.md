# Install

## Download

Each build bundles the OpenCASCADE kernel and Python runtime — nothing else
to install.

| Platform | Download |
|---|---|
| **Linux** | [`Blackbyrd3D-x86_64.AppImage`](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-x86_64.AppImage) — `chmod +x` and run |
| **Linux ARM** (64-bit, glibc 2.39 or newer, such as Ubuntu 24.04 or Fedora 40) | [`Blackbyrd3D-aarch64.AppImage`](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-aarch64.AppImage) - `chmod +x` and run. E57 import is not available there yet. |
| **Windows** | [`Blackbyrd3D-Setup-x86_64.exe`](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-Setup-x86_64.exe) - installer ([Privacy](../privacy.md)). Unsigned for now: choose **More info**, then **Run anyway**. Signing through [SignPath Foundation](https://signpath.org) is planned, see the [Code signing policy](../code-signing.md) |
| **macOS** (Apple Silicon, macOS 14 or newer) | [`Blackbyrd3D-arm64.dmg`](https://github.com/JonasPedrotti/Blackbyrd3D/releases/latest/download/Blackbyrd3D-arm64.dmg) - drag to Applications, then on first launch **System Settings > Privacy & Security > Open Anyway** |

On Linux, give the AppImage a home of its own before the first start,
since the app menu entry points at that file:

```bash
mkdir -p ~/Applications
mv ~/Downloads/Blackbyrd3D-x86_64.AppImage ~/Applications/
chmod +x ~/Applications/Blackbyrd3D-x86_64.AppImage
~/Applications/Blackbyrd3D-x86_64.AppImage
```

The first start adds Blackbyrd3D to the app menu. *Help > Remove
Blackbyrd3D from the App Menu* takes it out again. On ARM, use
`Blackbyrd3D-aarch64.AppImage` in the commands above.

On a Wayland desktop it runs through XWayland, so panels can be torn off and
docked again. Set `BYRD3D_WAYLAND=1` to run it on Wayland directly. Known
issues, seen on COSMIC: once Wyrm has been docked and torn off again, its
floating window can no longer be dragged by its title bar, and dialogs open
where the desktop places them rather than centred on the window.

The GUI needs a GPU with OpenGL 3.3 drivers (any normal desktop). Headless
use (`byrd3d-batch`, the MCP server, file conversion) works anywhere.

## From source

Requires Python 3.10+. Works on Linux, Windows and macOS.

```bash
git clone https://github.com/JonasPedrotti/Blackbyrd3D
cd Blackbyrd3D
python3 -m venv .venv
.venv/bin/pip install -e .        # or: uv pip install -e .
.venv/bin/byrd3d
```

The heavy dependency is `cadquery-ocp` (the OpenCASCADE kernel); everything
installs from PyPI wheels — no conda, no compiler. The full test suite passes
on all three platforms.

## Entry points

| Command | What it starts |
|---|---|
| `byrd3d` | the GUI |
| `byrd3d file.byrd` | the GUI with a file |
| `byrd3d-batch script.py` | headless scripting (no display needed) |
| `byrd3d-mcp` | the MCP server for AI clients |

## AppImage

A self-contained AppImage recipe lives in `packaging/appimage`:

```bash
./packaging/appimage/build-appimage.sh
```

## SpaceMouse

On **Linux**, 3Dconnexion devices work out of the box when
[spacenavd](https://spacenav.sourceforge.net/) is running
(`sudo apt install spacenavd`). Blackbyrd3D speaks the daemon's socket
directly, on X11 and Wayland alike.

On **Windows** and **macOS**, Blackbyrd3D talks to the 3Dconnexion
driver (3DxWare) like any CAD program, so the settings you make for it in
the 3Dconnexion app apply: speed, axes, invert, dominant, zoom direction
and the buttons. On Windows without the driver, the device is read
directly and those settings live in *Settings → Mouse* instead. The
same happens if the driver signs on but hands over no motion: Blackbyrd3D
then reads the device directly, and `spacemouse` says so. macOS needs
the driver.

Driver support is new and not yet tried on real hardware. If your device
moves the wrong way or not at all, please open an
[Issue](https://github.com/JonasPedrotti/Blackbyrd3D/issues/new/choose)
with the output of `spacemouse` > `Diag`.

Slide to pan, push/pull to zoom, tilt/twist to orbit; buttons default to
Fit and Perspective. As in CAD programs, the model follows your hand:
slide right and it moves right, push away and it gets smaller.
Without a driver (Linux, Windows without 3DxWare), whether the puck
moves the model or the camera, overall speed and,
per axis, on/off, speed and invert live in *Settings → Mouse*, along with
Dominant and whether push/pull or lift zooms.
With something selected the puck moves that instead, and in `pose` it moves
the part you click on its joint: turn the cap for a hinge, push it for a
slider. The `spacemouse` command shows status and a live axis readout (`Diag`).

## Configuration

Settings live in `~/.config/blackbyrd3d/config.json` (edit through
*Tools → Settings*). A `template.byrd` in the same directory becomes
the startup template. Autosaves land in `~/.blackbyrd3d/autosave` and
are offered for recovery after a crash.
