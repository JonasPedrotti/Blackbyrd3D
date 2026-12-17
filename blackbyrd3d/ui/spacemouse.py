"""3Dconnexion SpaceMouse navigation.

One source per platform, no third-party dependencies:

1. **spacenavd** on Linux (preferred): speaks the FreeSpacenav daemon's
   socket protocol directly (``/var/run/spnav.sock``, override with the
   ``SPNAV_SOCKET`` env var). Display-server agnostic — works on X11
   and Wayland — and inherits the daemon's calibration and deadzones.
2. **evdev fallback** on Linux: reads the kernel input device straight
   from ``/dev/input/eventN`` (found via ``/proc/bus/input/devices``)
   using only the stdlib. Needs read access to the device node (usually
   the ``input`` group).
3. **3Dconnexion driver** on Windows (spacemouse_win): its SiApp
   library, as CAD programs use it; **Raw Input**, the device's HID
   reports, where the driver is not installed or until it delivers.
4. **3DconnexionClient** on macOS (spacemouse_mac): the driver's own
   framework, which holds the device there.

Raw Input is tried on real hardware, SiApp and macOS not yet; Raw Input
and macOS go through the same HID mapping as evdev (`hid_motion`).

Every source only reports where the puck is; a timer moves the camera
from that, scaled by the time passed. Applying each report as a step
made the speed hang on the report rate, and Windows hands over every
HID report where evdev drops repeats, so the view raced off there.

Through the driver (SiApp, 3DconnexionClient) its per-program settings
apply, set in the 3Dconnexion app like those of every other program.
Raw Input, spacenavd and evdev have no such settings, so the same
choices (sensitivity, per-axis on, speed and invert, dominant, zoom on
push/pull or lift) live in Settings > Mouse for them, config
``spacemouse.axes`` and friends.

Mapping (turntable camera, the app has no roll):
  - slide left/right  -> pan X
  - lift up/down      -> pan Y
  - push/pull         -> zoom
  - tilt (pitch)      -> orbit elevation
  - twist (yaw)       -> orbit azimuth
  - roll              -> ignored
By default the model follows the hand, as in CAD programs: slide right
and it moves right, push away and it shrinks. Config
``spacemouse.moves = "camera"`` turns every axis round so the hand
steers the eye instead.
Buttons run commands (config ``spacemouse.buttons``; defaults:
0 = zoomextents, 1 = perspective). In a paper layout, slide pans the
sheet and push/pull zooms it.

With something selected the puck moves the selection instead, as in
Solid Edge (config ``spacemouse.selection``, on by default): slide, lift
and push move it along the view, tilt, twist and roll turn it about the
gumball's pivot. The panes draw it moved while the puck is held, and it
is changed, as one undo step, once the puck is back at rest. The mouse
keeps orbiting the view meanwhile.
"""

from __future__ import annotations

import os
import socket
import struct
import sys
import time

import numpy as np
from PySide6.QtCore import QObject, QSocketNotifier, QTimer

SPNAV_SOCKET = os.environ.get("SPNAV_SOCKET", "/var/run/spnav.sock")

# spacenavd wire protocol: fixed 32-byte packets of 8 native int32s.
# type 0 = motion: x, y, z, rx, ry, rz, period(ms)
# type 1 = button press, type 2 = button release: data[0] = button no.
_EVENT = struct.Struct("iiiiiiii")
_FULL = 350.0                    # nominal full deflection from spacenavd

# per-second rates at sensitivity 1.0 and full deflection
_PAN_PX = 500.0
_ORBIT_PX = 330.0
_ZOOM_STEPS = 10.0

_DEADZONE = 0.04         # of full deflection: rest noise, a light touch
_CURVE = 1.5             # >1 gives small deflections finer control
_TICK_MS = 16
_STALE = 3.0             # seconds without a report: assume the puck rests

# the navigator's axes that move the view, in its order, with the
# labels Settings shows; roll (rz) has nothing to drive in a turntable
AXES = (("pan_x", 0, "Pan left/right"),
        ("pan_y", 1, "Pan up/down"),
        ("zoom", 2, "Zoom"),
        ("tilt", 3, "Tilt"),
        ("twist", 4, "Twist"))
_ORBIT_RAD = 0.008       # radians per orbit pixel, as Camera.orbit turns

_LEGACY_INVERT = {"pan_x": "invert_pan", "pan_y": "invert_pan",
                  "zoom": "invert_zoom", "tilt": "invert_orbit",
                  "twist": "invert_orbit"}


def axis_settings(cfg, name: str) -> dict:
    """One axis's on, speed and invert, the older group-wide invert keys
    standing in until the axis has its own."""
    own = cfg.get("spacemouse", "axes", name, default=None) or {}
    legacy = bool(cfg.get("spacemouse", _LEGACY_INVERT[name],
                          default=False))
    return {"on": bool(own.get("on", True)),
            "speed": float(own.get("speed", 1.0)),
            "invert": bool(own.get("invert", legacy))}


def _shape(v: float) -> float:
    a = min(abs(v), 1.0)
    if a <= _DEADZONE:
        return 0.0
    a = ((a - _DEADZONE) / (1.0 - _DEADZONE)) ** _CURVE
    return a if v > 0 else -a


_DRIVER_AXIS = {"on": True, "speed": 1.0, "invert": False}


def navigation(held, cfg, driver: bool = False) -> dict:
    """What the held deflection asks of the view, per axis, in -1..1
    times the axis's speed: deadzone, curve, zoom axis, dominant, on and
    invert applied. With the driver those, and camera mode, are its
    business: the model follows the hand as in CAD, and the driver's
    invert turns any axis round."""
    v = [x / _FULL for x in held]
    if not driver and cfg.get("spacemouse", "zoom_axis",
                              default="push") == "lift":
        v[1], v[2] = v[2], v[1]
    settings = {name: (_DRIVER_AXIS if driver else axis_settings(cfg, name))
                for name, _, _ in AXES}
    out = {name: (_shape(v[i]) if settings[name]["on"] else 0.0)
           for name, i, _ in AXES}
    if not driver and cfg.get("spacemouse", "dominant", default=False):
        top = max(out, key=lambda k: abs(out[k]))
        out = {k: (val if k == top else 0.0) for k, val in out.items()}
    camera = not driver and cfg.get("spacemouse", "moves",
                                    default="object") == "camera"
    return {k: val * settings[k]["speed"]
            * (-1.0 if settings[k]["invert"] != camera else 1.0)
            for k, val in out.items()}


def object_motion(held, cfg, driver: bool = False) -> dict:
    """What the held deflection asks of a selection: navigation's axes,
    always following the hand, and roll, which a turntable view has no
    use for but a part being turned does."""
    nav = navigation(held, cfg, driver)
    if not driver and cfg.get("spacemouse", "moves",
                              default="object") == "camera":
        nav = {k: -v for k, v in nav.items()}
    on = driver or cfg.get("spacemouse", "axes", "tilt", "on", default=True)
    nav["roll"] = _shape(held[5] / _FULL) if on else 0.0
    return nav


def moves_selection(cfg) -> bool:
    return bool(cfg.get("spacemouse", "selection", default=True))


def _turn(axis, angle: float) -> np.ndarray:
    """A 3x3 rotation by `angle` radians about the unit `axis`."""
    a = np.asarray(axis, float)
    k = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * (k @ k)


def carry_step(nav: dict, camera, pivot, k: float, viewport_h: int):
    """The 4x4 one tick of the puck moves a selection by, in world space,
    turning about `pivot`.

    Each axis does to the selection what it would do to the whole model
    as a view move, so the part follows the hand the way the model does:
    slide and lift along the screen, push away from the eye, tilt about
    the screen's horizontal, twist about its vertical, roll about the
    line of sight.
    """
    (right, up, fwd), shift, (tilt, twist, roll) = _screen_step(
        nav, camera, pivot, k, viewport_h)
    pivot = np.asarray(pivot, float)
    rot = _turn(fwd, roll) @ _turn(up, twist) @ _turn(right, tilt)
    m = np.eye(4)
    m[:3, :3] = rot
    m[:3, 3] = pivot - rot @ pivot + shift
    return m


def joint_step(nav: dict, camera, pivot, k: float, viewport_h: int) -> tuple:
    """(shift, turn) of one tick as two world vectors, for a part that can
    only follow some of it: `turn` runs along its axis, as long as its
    angle."""
    axes, shift, angles = _screen_step(nav, camera, pivot, k, viewport_h)
    return shift, np.asarray(angles) @ np.asarray(axes)


def _screen_step(nav, camera, pivot, k, viewport_h):
    """The screen's right, up and forward, the shift, and the angles about
    the three."""
    right, up = camera.right_up()
    fwd = np.cross(up, right)
    pivot = np.asarray(pivot, float)
    if camera.projection == "parallel":
        depth = camera.distance
    else:
        depth = max(float(np.dot(pivot - camera.position, fwd)), 1e-6)
    per_px = 2.0 * depth * np.tan(np.radians(camera.fov) / 2) / max(
        viewport_h, 1)
    shift = (nav["pan_x"] * right + nav["pan_y"] * up
             + nav["zoom"] * fwd) * _PAN_PX * k * per_px
    angle = _ORBIT_PX * _ORBIT_RAD * k
    return (right, up, fwd), shift, (
        nav["tilt"] * angle, nav["twist"] * angle,
        nav.get("roll", 0.0) * angle)


def rigid(m) -> np.ndarray:
    """`m` with its turn made a clean rotation again: many small steps
    multiplied together drift from one."""
    u, _s, vt = np.linalg.svd(m[:3, :3])
    out = np.array(m, float)
    out[:3, :3] = u @ vt
    return out


# The axes whose sign the move to object mode turned round; twist already
# went the CAD way.
_FLIPPED_FOR_OBJECT = ("pan_x", "pan_y", "zoom", "tilt")


def upgrade_settings(section: dict):
    """Carry settings from before object mode over unchanged in feel.

    Back then the view followed the camera on every axis but twist, and
    CAD users ticked invert on those four to get the model to follow the
    hand. Whoever inverted anything keeps exactly the motion they had,
    now with fewer ticks; whoever left it alone gets the new default."""
    if "moves" in section:
        return
    section["moves"] = "object"
    cfg = _Section(section)
    old = {name: axis_settings(cfg, name) for name, _, _ in AXES}
    if not any(a["invert"] for a in old.values()):
        return
    for name in _FLIPPED_FOR_OBJECT:
        old[name]["invert"] = not old[name]["invert"]
    section["axes"] = old
    for key in set(_LEGACY_INVERT.values()):
        section.pop(key, None)


class _Section:
    def __init__(self, section):
        self.section = section

    def get(self, _group, *keys, default=None):
        node = self.section
        for k in keys:
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node


# The device's own HID axes (X, Y, Z, Rx, Ry, Rz, as evdev and Raw Input
# number them) into the navigator's order and signs. Y is push/pull and Z
# lift on the device, the other way round from spacenavd.
_HID_ORDER = (0, 2, 1, 3, 5, 4)
_HID_SIGN = (1, -1, -1, 1, -1, -1)
_HID_SCALE = _FULL / 500.0


def hid_motion(axes) -> list[float]:
    """Raw HID axis values, as (axis number, value) pairs, in the
    navigator's six-axis order."""
    motion = [0.0] * 6
    for code, value in axes:
        if 0 <= code < 6:
            motion[_HID_ORDER[code]] += (value * _HID_SIGN[code]
                                         * _HID_SCALE)
    return motion


# The driver's SiApp axes (X right, Y up, Z toward the user, rotations
# about those) into the navigator's order and signs.
_SI_SIGN = (1, 1, -1, 1, 1, -1)


def si_motion(axes) -> list[float]:
    """The six SiApp axis values in the navigator's order."""
    return [v * s * _HID_SCALE for v, s in zip(axes, _SI_SIGN)]


def button_changes(old: int, new: int) -> list[tuple[int, bool]]:
    """The presses and releases between two button bitmasks."""
    changed = old ^ new
    return [(bit, bool(new >> bit & 1))
            for bit in range(max(changed.bit_length(), 0))
            if changed >> bit & 1]


class HidReports:
    """A 3Dconnexion device's HID input reports, as navigator input.

    Report 1 is the translation, or all six axes on newer devices; report
    2 the rotation; report 3 the buttons as a bitmask. Each axis report is
    a deflection, not a step, so the axes a report leaves out keep the
    value they had.
    """

    def __init__(self):
        self.buttons = 0
        self.held = [0.0] * 6

    def read(self, report: bytes):
        """(all six held axes, buttons) after one report; the axes None
        if it carried none."""
        if not report:
            return None, []
        rid = report[0]
        axes = ()
        if rid == 1 and len(report) >= 13:
            axes = enumerate(struct.unpack_from("<6h", report, 1))
        elif rid == 1 and len(report) >= 7:
            axes = enumerate(struct.unpack_from("<3h", report, 1))
        elif rid == 2 and len(report) >= 7:
            axes = ((i + 3, v) for i, v
                    in enumerate(struct.unpack_from("<3h", report, 1)))
        elif rid == 3:
            mask = int.from_bytes(report[1:], "little")
            changes = button_changes(self.buttons, mask)
            self.buttons = mask
            return None, changes
        else:
            return None, []
        for code, value in axes:
            slot = _HID_ORDER[code]
            self.held[slot] = hid_motion(((code, value),))[slot]
        return list(self.held), []


_DIAL_TIMEOUT = 0.5   # seconds; a daemon that is there answers at once


def _dial_spacenavd(path: str):
    """A connected, non-blocking socket to spacenavd, or None.

    A daemon that is running but wedged, its listen queue full and nothing
    being accepted, makes a plain blocking connect wait for ever. That
    froze the whole program at launch, and again on every retry, for
    anyone whose daemon got into that state. So the connect is given a
    moment and then given up, and the program carries on without the
    SpaceMouse until the next retry.
    """
    if not hasattr(socket, "AF_UNIX") or not os.path.exists(path):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(_DIAL_TIMEOUT)
        s.connect(path)
        s.setblocking(False)
        return s
    except OSError:                  # refused, gone, or timed out
        s.close()
        return None


# sources whose driver applies its own per-program settings
DRIVER_SOURCES = ("3Dconnexion driver", "3DconnexionClient")


class SpaceMouseNavigator(QObject):
    """Owns the event source and drives the active viewport's camera."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.cfg = window.cfg
        self.sock = None
        self._notifier = None
        self._buf = b""
        self.source = None            # see status()
        self._hid = HidReports()
        self.held = [0.0] * 6
        self._held_at = 0.0
        self._last_tick = 0.0
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(_TICK_MS)
        self._tick_timer.timeout.connect(self._tick)
        self.diag_until = 0.0
        self._diag_last = 0.0
        # the selection the puck is carrying, while it is off rest
        self._carry = None
        # Pose's hand while the puck moves a part on its joint, False when
        # this push is the view's, None at rest
        self._posing = None
        # quiet retry so plugging in later just works
        self._retry = QTimer(self)
        self._retry.setInterval(5000)
        self._retry.timeout.connect(self._connect)
        self._connect()
        if self.source is None:
            self._retry.start()

    # ------------------------------------------------------------ wiring

    def _connect(self):
        if self.source is not None:
            return
        if sys.platform == "win32":
            from . import spacemouse_win
            try:
                hwnd = int(self.window.winId())
            except (AttributeError, TypeError):
                hwnd = None
            source = spacemouse_win.listen(self, hwnd)
            if source:
                self.source = source
                self._retry.stop()
            return
        if sys.platform == "darwin":
            from . import spacemouse_mac
            if spacemouse_mac.listen(self):
                self.source = "3DconnexionClient"
                self._retry.stop()
            return
        fd = None
        s = _dial_spacenavd(SPNAV_SOCKET)
        if s is not None:
            self.sock = s
            fd = s.fileno()
            self.source = "spacenavd"
        if fd is None:
            fd = self._open_evdev()
            if fd is not None:
                self.source = "evdev"
        if fd is None:
            return
        self._retry.stop()
        self._notifier = QSocketNotifier(fd, QSocketNotifier.Type.Read,
                                         self)
        self._notifier.activated.connect(self._read)

    def _open_evdev(self):
        try:
            with open("/proc/bus/input/devices", encoding="utf-8") as f:
                block_name, node = "", None
                for line in f:
                    if line.startswith("N: Name="):
                        block_name = line.lower()
                    elif line.startswith("H: Handlers=") and (
                            "3dconnexion" in block_name
                            or "spacemouse" in block_name
                            or "spacenavigator" in block_name):
                        for tok in line.split("=", 1)[1].split():
                            if tok.startswith("event"):
                                node = "/dev/input/" + tok
                        if node:
                            break
            if node is None:
                return None
            self._evdev_fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
            return self._evdev_fd
        except OSError:
            return None

    def attach_socket(self, sock):
        """Test hook: drive the navigator from an existing socket."""
        self._retry.stop()
        self.sock = sock
        sock.setblocking(False)
        self.source = "spacenavd"
        self._notifier = QSocketNotifier(sock.fileno(),
                                         QSocketNotifier.Type.Read, self)
        self._notifier.activated.connect(self._read)

    @property
    def driver(self) -> bool:
        """True when the 3Dconnexion driver's own settings apply."""
        return self.source in DRIVER_SOURCES

    def status(self) -> str:
        if self.source is None:
            if sys.platform == "darwin":
                return ("no SpaceMouse source: is the 3Dconnexion driver "
                        "(3DxWare) installed?")
            if sys.platform == "win32":
                return "no SpaceMouse source: Raw Input is unavailable"
            return ("no SpaceMouse source — is spacenavd running? "
                    f"(looked for {SPNAV_SOCKET} and /dev/input)")
        if self.source in DRIVER_SOURCES:
            return "connected through the 3Dconnexion driver"
        if self.source == "Windows Raw Input":
            from . import spacemouse_win
            if spacemouse_win.driver_silent():
                return (f"listening via {self.source}: the 3Dconnexion "
                        "driver signed on but has sent nothing")
            return f"listening via {self.source}"
        return f"connected via {self.source}"

    def hid_report(self, report: bytes):
        """One HID input report from a platform source."""
        motion, buttons = self._hid.read(report)
        if motion is not None or buttons:
            self._apply(motion, buttons)

    # ------------------------------------------------------------ events

    def _read(self):
        if self.source == "spacenavd":
            try:
                while True:
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        self._disconnect()
                        return
                    self._buf += chunk
            except BlockingIOError:
                pass
            except OSError:
                self._disconnect()
                return
            motion = None
            buttons = []
            while len(self._buf) >= 32:
                ev = _EVENT.unpack(self._buf[:32])
                self._buf = self._buf[32:]
                if ev[0] == 0:
                    motion = [float(v) for v in ev[1:7]]
                elif ev[0] in (1, 2):
                    buttons.append((ev[1], ev[0] == 1))
            self._apply(motion, buttons)
        else:
            self._read_evdev()

    def _read_evdev(self):
        # struct input_event on 64-bit: 2 longs (timeval) + H type +
        # H code + i value = 24 bytes; raw axes span roughly +-500
        motion = None
        buttons = []
        try:
            while True:
                data = os.read(self._evdev_fd, 24 * 64)
                if not data:
                    break
                for off in range(0, len(data) - 23, 24):
                    _, _, etype, code, value = struct.unpack_from(
                        "qqHHi", data, off)
                    if etype == 3 and code < 6:          # EV_ABS
                        if motion is None:
                            motion = list(self.held)
                        slot = _HID_ORDER[code]
                        motion[slot] = hid_motion(((code, value),))[slot]
                    elif etype == 1 and value in (0, 1):  # EV_KEY
                        buttons.append((code - 0x100, value == 1))
        except BlockingIOError:
            pass
        except OSError:
            self._disconnect()
            return
        self._apply(motion, buttons)

    def _disconnect(self):
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier = None
        self.sock = None
        self.source = None
        self._rest()
        self._retry.start()

    # ------------------------------------------------------------ mapping

    def _apply(self, motion, buttons):
        """Take in where the puck now is (None: unchanged) and any button
        presses."""
        if not self.cfg.get("spacemouse", "enabled", default=True):
            self._rest()
            return
        for num, pressed in buttons:
            if pressed:
                self._button(num)
        if motion is None:
            return
        self.held = [float(v) for v in motion]
        self._held_at = time.monotonic()
        if time.time() < self.diag_until:
            self._diag()
        if any(object_motion(self.held, self.cfg, self.driver).values()):
            if not self._tick_timer.isActive():
                self._last_tick = time.monotonic()
                self._tick_timer.start()
        else:
            self._tick_timer.stop()
            self.land()

    def _rest(self):
        self.held = [0.0] * 6
        self._tick_timer.stop()
        self.land()

    def _diag(self):
        now = time.time()
        if now - self._diag_last <= 0.25:
            return
        self._diag_last = now
        x, y, z, rx, ry, rz = (v / _FULL for v in self.held)
        self.window.ctx.echo(
            f"[spacemouse via {self.source}] slide {x:+.2f},{y:+.2f} push {z:+.2f} "
            f"tilt {rx:+.2f} twist {ry:+.2f} roll {rz:+.2f}")

    def _tick(self):
        now = time.monotonic()
        if (now - self._held_at > _STALE
                or not self.cfg.get("spacemouse", "enabled", default=True)):
            self._rest()
            return
        dt = min(max(now - self._last_tick, 0.0), 0.05)
        self._last_tick = now
        self.move(dt)

    def move(self, dt: float):
        """Move the active view, or the selection, by the held deflection
        over dt seconds."""
        if not any(object_motion(self.held, self.cfg, self.driver).values()):
            return
        nav = navigation(self.held, self.cfg, self.driver)
        sens = 1.0 if self.driver else float(
            self.cfg.get("spacemouse", "sensitivity", default=1.0))
        k = sens * dt
        vp = self.window.active_viewport
        if self._posing is None:
            self._posing = self._pose_hand(vp) or False
        if self._posing:
            motion = object_motion(self.held, self.cfg, self.driver)
            self._posing.nudge(vp, lambda at: joint_step(
                motion, vp.camera, at, k, vp.height()))
            return
        if self._carry is not None or self._carries(vp):
            self._carry_by(vp, k)
            return
        if vp.space != "model":
            lv = vp.layout_view
            per_mm = _PAN_PX * k / max(lv.px_per_mm, 1e-6)
            lv.pan[0] -= nav["pan_x"] * per_mm
            lv.pan[1] -= nav["pan_y"] * per_mm
            if nav["zoom"]:
                lv.wheel(-nav["zoom"] * _ZOOM_STEPS * k * 4,
                         vp.width() / 2, vp.height() / 2)
            vp.update()
            return

        cam = vp.camera
        # the model follows the hand; signs checked on real hardware
        # (spacenavd, and Windows Raw Input with a CAD user)
        if nav["pan_x"] or nav["pan_y"]:
            cam.pan(nav["pan_x"] * _PAN_PX * k,
                    -nav["pan_y"] * _PAN_PX * k, vp.height())
        if nav["zoom"]:
            cam.zoom(-nav["zoom"] * _ZOOM_STEPS * k)
        if nav["tilt"] or nav["twist"]:
            cam.orbit(nav["twist"] * _ORBIT_PX * k,
                      nav["tilt"] * _ORBIT_PX * k)
        vp.update()

    # ------------------------------------------------------- the selection

    def _carries(self, vp) -> bool:
        """Whether the puck moves the selection rather than the view: on
        in the settings, whole objects picked, in a model pane, and
        nothing else under way that holds them."""
        if not moves_selection(self.cfg) or vp.space != "model":
            return False
        if getattr(vp, "_detail_eye", lambda: None)() is not None:
            return False
        sel = self.window.selection
        if not sel.ids or sel.subobjects or sel.cloud_points:
            return False
        if getattr(sel, "live_preview", None):
            return False
        processor = getattr(self.window, "processor", None)
        return not (processor is not None and processor.busy)

    def _pose_hand(self, vp):
        """Pose's hand when it has taken a part for the puck to move. While
        the mouse drags one the puck stays with the view."""
        if (not moves_selection(self.cfg) or vp.space != "model"
                or getattr(vp, "_detail_eye", lambda: None)() is not None):
            return None
        request = getattr(getattr(self.window, "processor", None),
                          "request", None)
        hand = getattr(request, "hand", None)
        return hand if hand is not None and hand.ready else None

    def _carry_by(self, vp, k: float):
        sel = self.window.selection
        carry = self._carry
        if carry is not None and set(sel.ids) != set(carry["originals"]):
            self.land()
            return
        if carry is None:
            objs = sel.objects()
            boxes = np.array([o.bbox() for o in objs], float)
            middle = (boxes[:, 0].min(axis=0) + boxes[:, 1].max(axis=0)) / 2
            pivot = getattr(sel, "gumball_pivot", None)
            if pivot is not None and pivot[0] == frozenset(sel.ids):
                middle = np.asarray(pivot[1], float)
            self.window.history.checkpoint("spacemouse move", "model")
            carry = self._carry = {
                "originals": {o.id: o.shape for o in objs},
                "pivot": middle, "matrix": np.eye(4)}
        nav = object_motion(self.held, self.cfg, self.driver)
        step = carry_step(nav, vp.camera, carry["pivot"], k, vp.height())
        carry["matrix"] = step @ carry["matrix"]
        carry["pivot"] = step[:3, :3] @ carry["pivot"] + step[:3, 3]
        matrix = carry["matrix"]
        sel.live_preview = {oid: matrix for oid in carry["originals"]}
        self._repaint()

    def land(self):
        """Give the carried selection the move it was drawn with."""
        posing, self._posing = self._posing, None
        if posing:
            posing.put_down()
        carry, self._carry = self._carry, None
        if carry is None:
            return
        sel = self.window.selection
        sel.live_preview = None
        matrix = rigid(carry["matrix"])
        scene = self.window.scene
        if np.allclose(matrix, np.eye(4), atol=1e-9):
            self.window.history.discard_checkpoint()
        else:
            from ..core import geometry as g
            with scene.batched():
                for oid, original in carry["originals"].items():
                    if scene.get(oid) is None:
                        continue
                    try:
                        scene.replace_shape(oid, g.apply_matrix(original,
                                                                matrix))
                    except g.GeometryError:
                        pass
            pivot = getattr(sel, "gumball_pivot", None)
            if pivot is not None:
                at = matrix[:3, :3] @ np.asarray(pivot[1], float) \
                    + matrix[:3, 3]
                sel.gumball_pivot = (pivot[0], tuple(float(c) for c in at))
        self._repaint()

    def _repaint(self):
        panes = getattr(self.window, "all_viewports", None)
        for pane in (panes() if panes else [self.window.active_viewport]):
            pane.update()

    def _button(self, num):
        cmds = self.cfg.get("spacemouse", "buttons",
                            default={"0": "zoomextents",
                                     "1": "perspective"}) or {}
        cmd = num if isinstance(num, str) else cmds.get(str(num))
        if cmd and not self.window.processor.busy:
            self.window.run_command(cmd)
