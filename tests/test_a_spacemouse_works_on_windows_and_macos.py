"""A SpaceMouse drives the view on Windows and macOS too (#178).

Linux reads it through spacenavd or evdev. Windows now reads the device's
HID reports through Raw Input, and macOS the 3Dconnexion driver's device
states through its framework. Neither has been tried on real hardware, so
what is tested here is that both turn the same deflection into the same
motion evdev does, which was calibrated in the hand, and that buttons
press and release once each.
"""

from __future__ import annotations

import ctypes
import struct

import pytest

from blackbyrd3d.ui import spacemouse as sm
from blackbyrd3d.ui import spacemouse_mac as mac
from blackbyrd3d.ui import spacemouse_win as win


def _evdev_motion(values):
    """What the evdev reader made of six raw axes before it shared
    hid_motion: the calibrated reference."""
    order = (0, 2, 1, 3, 5, 4)
    sign = (1, -1, -1, 1, -1, -1)
    motion = [0.0] * 6
    for code, value in enumerate(values):
        motion[order[code]] += value * sign[code] * (sm._FULL / 500.0)
    return motion


AXES = (120, -40, 300, -7, 55, -350)


# -- the HID reports Windows hands over ---------------------------------------

def test_a_six_axis_report_moves_as_evdev_does():
    motion, buttons = sm.HidReports().read(
        struct.pack("<B6h", 1, *AXES))
    assert motion == pytest.approx(_evdev_motion(AXES))
    assert buttons == []


def test_older_devices_send_translation_and_rotation_apart():
    reports = sm.HidReports()
    moved, _ = reports.read(struct.pack("<B3h", 1, *AXES[:3]))
    assert moved == pytest.approx(_evdev_motion(AXES[:3] + (0, 0, 0)))
    together, _ = reports.read(struct.pack("<B3h", 2, *AXES[3:]))
    assert together == pytest.approx(_evdev_motion(AXES))
    again, _ = reports.read(struct.pack("<B3h", 1, 0, 0, 0))
    assert again == pytest.approx(_evdev_motion((0, 0, 0) + AXES[3:])), (
        "a translation report must not clear the held rotation")


def test_a_button_presses_and_releases_once():
    reports = sm.HidReports()
    assert reports.read(bytes([3, 0b10, 0])) == (None, [(1, True)])
    assert reports.read(bytes([3, 0b10, 0])) == (None, [])
    assert reports.read(bytes([3, 0b01, 0])) == (None, [(0, True),
                                                        (1, False)])


def test_an_unknown_report_is_ignored():
    assert sm.HidReports().read(bytes([7, 1, 2, 3])) == (None, [])
    assert sm.HidReports().read(b"") == (None, [])


def test_a_raw_input_buffer_holds_its_reports_in_turn():
    header = 24
    first = struct.pack("<B6h", 1, *AXES)
    second = struct.pack("<B6h", 1, *(-v for v in AXES))
    buf = (struct.pack("<II", win.RIM_TYPEHID, 0) + bytes(header - 8)
           + struct.pack("<II", len(first), 2) + first + second)
    assert win.hid_reports_in(buf, header) == [first, second]


def test_a_raw_input_buffer_that_is_not_a_hid_device_holds_nothing():
    buf = struct.pack("<II", 0, 0) + bytes(16) + struct.pack("<II", 13, 1)
    assert win.hid_reports_in(buf + bytes(13), 24) == []
    assert win.hid_reports_in(b"\x02", 24) == []


class _Navigator:
    def __init__(self):
        self._hid = sm.HidReports()
        self.applied = []
        self.source = None

    def _apply(self, motion, buttons):
        self.applied.append((motion, buttons))

    hid_report = sm.SpaceMouseNavigator.hid_report


def test_wm_input_reaches_the_navigator(monkeypatch):
    report = struct.pack("<B6h", 1, *AXES)
    buf = (struct.pack("<II", win.RIM_TYPEHID, 0)
           + bytes(win.HEADER_SIZE - 8)
           + struct.pack("<II", len(report), 1) + report)
    monkeypatch.setattr(win, "_read_rawinput", lambda handle: buf)
    nav = _Navigator()
    filt = win._RawInputFilter()
    filt.listeners.add(nav)
    msg = win.MSG(None, win.WM_INPUT, 0, 1234)
    result = filt.nativeEventFilter(b"windows_generic_MSG",
                                    ctypes.addressof(msg))
    assert result == (False, 0), "WM_INPUT must still reach Windows"
    assert len(nav.applied) == 1
    assert nav.applied[0][0] == pytest.approx(_evdev_motion(AXES))


def test_other_messages_are_left_alone(monkeypatch):
    monkeypatch.setattr(win, "_read_rawinput",
                        lambda handle: pytest.fail("read a non-input msg"))
    nav = _Navigator()
    filt = win._RawInputFilter()
    filt.listeners.add(nav)
    msg = win.MSG(None, 0x0200, 0, 0)               # WM_MOUSEMOVE
    filt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))
    assert nav.applied == []


# -- the device states the Mac driver hands over -------------------------------

def test_the_device_state_is_laid_out_as_the_driver_writes_it():
    s = mac.ConnexionDeviceState
    assert ctypes.sizeof(s) == 48
    assert s.axis.offset == 30
    assert s.buttons.offset == 44


def _state(client=7, command=mac.CMD_HANDLE_AXIS, axes=AXES, buttons=0):
    state = mac.ConnexionDeviceState()
    state.client, state.command, state.buttons = client, command, buttons
    state.axis[:] = axes
    return state


def test_a_mac_axis_state_moves_as_evdev_does():
    motion, buttons = mac.ConnexionStates(7).read(_state())
    assert motion == pytest.approx(_evdev_motion(AXES))
    assert buttons == []


def test_a_state_for_another_client_is_ignored():
    assert mac.ConnexionStates(7).read(_state(client=8)) == (None, [])


def test_mac_buttons_press_and_release_once():
    states = mac.ConnexionStates(7)
    press = _state(command=mac.CMD_HANDLE_BUTTONS, buttons=0b100)
    release = _state(command=mac.CMD_HANDLE_BUTTONS, buttons=0)
    assert states.read(press) == (None, [(2, True)])
    assert states.read(release) == (None, [(2, False)])


def test_the_driver_s_message_reaches_the_navigator():
    client = mac._Client(lib=None)
    client.states = mac.ConnexionStates(7)
    nav = _Navigator()
    client.listeners.add(nav)
    state = _state()
    client._message(0, mac.MSG_DEVICE_STATE, ctypes.addressof(state))
    client._message(0, 0x12345678, ctypes.addressof(state))
    assert len(nav.applied) == 1
    assert nav.applied[0][0] == pytest.approx(_evdev_motion(AXES))


def test_the_process_name_is_a_pascal_string():
    assert mac.pascal_name("python3") == b"\x07python3"


# -- the 3Dconnexion driver's SiApp events on Windows --------------------------

def _si_event(kind, axes=(0,) * 6, current=0, key=0):
    event = bytearray(win._SI_EVENT_SIZE)
    struct.pack_into("<i", event, 0, kind)
    if kind in (win.SI_BUTTON_PRESS_EVENT, win.SI_BUTTON_RELEASE_EVENT):
        struct.pack_into("<I", event, win._SI_KEY_AT, key)
    else:
        struct.pack_into("<I", event, win._SI_CURRENT_AT, current)
        struct.pack_into("<6i", event, win._SI_AXES_AT, *axes)
    return bytes(event)


def _si_axes(values):
    """The HID axes as the driver hands them over: X right, Y up, Z
    toward the user, the rotations about those."""
    x, y, z, rx, ry, rz = values
    return (x, -z, y, rx, -rz, ry)


def test_a_driver_motion_moves_as_evdev_does():
    motion, buttons = win.SiEvents().read(
        _si_event(win.SI_MOTION_EVENT, _si_axes(AXES)))
    assert motion == pytest.approx(_evdev_motion(AXES))
    assert buttons == []


def test_the_driver_s_zero_event_lets_the_view_rest():
    motion, _ = win.SiEvents().read(_si_event(win.SI_ZERO_EVENT))
    assert motion == [0.0] * 6


def test_driver_buttons_count_from_one():
    events = win.SiEvents()
    _, buttons = events.read(_si_event(win.SI_BUTTON_EVENT, current=0b10))
    assert buttons == [(0, True)]
    _, buttons = events.read(_si_event(win.SI_BUTTON_EVENT, current=0))
    assert buttons == [(0, False)]


def test_a_driver_function_runs_its_command_once():
    events = win.SiEvents()
    _, buttons = events.read(_si_event(win.SI_BUTTON_PRESS_EVENT, key=2))
    assert buttons == [("zoomextents", True)]
    _, buttons = events.read(_si_event(win.SI_BUTTON_EVENT, current=0b10))
    assert buttons == [], "the same press as a bitmask runs nothing more"
    _, buttons = events.read(_si_event(win.SI_BUTTON_PRESS_EVENT, key=14))
    assert buttons == [(1, True)], "Button 2 is spacemouse.buttons 1"


class _SiLib:
    def __init__(self, event):
        self.event = event
        self.asked = 0

    def SiGetEventWinInit(self, *_):
        pass

    def SiGetEvent(self, _handle, _flags, _get, out):
        self.asked += 1
        if self.event is None:
            return 1
        ctypes.memmove(out, self.event, len(self.event))
        return win.SI_IS_EVENT


def _send(filt, hwnd, message=0xC123, time=1):
    msg = win.MSG(hwnd, message, 0, 0, time)
    return filt.nativeEventFilter(b"windows_generic_MSG",
                                  ctypes.addressof(msg))


def test_a_driver_event_reaches_the_navigator_once():
    lib = _SiLib(_si_event(win.SI_MOTION_EVENT, _si_axes(AXES)))
    filt = win._SiAppFilter(lib, 1)
    nav = _Navigator()
    filt.listeners.add(nav)
    assert _send(filt, 0x500) == (False, 0)
    _send(filt, 0x500)                  # Qt hands the same message on twice
    assert len(nav.applied) == 1
    assert nav.applied[0][0] == pytest.approx(_evdev_motion(AXES))
    assert nav.source == win.DRIVER


def test_a_driver_message_to_no_window_still_counts():
    """A message posted to the thread rather than the window has no
    hwnd; the driver's event must not be dropped for that."""
    filt = win._SiAppFilter(
        _SiLib(_si_event(win.SI_MOTION_EVENT, _si_axes(AXES))), 1)
    nav = _Navigator()
    filt.listeners.add(nav)
    _send(filt, None)
    assert len(nav.applied) == 1


def test_a_message_that_is_not_the_driver_s_moves_nothing():
    lib = _SiLib(None)
    filt = win._SiAppFilter(lib, 1)
    nav = _Navigator()
    filt.listeners.add(nav)
    _send(filt, 0x500, message=0x000F)
    assert lib.asked == 0, "only registered messages are asked about"
    _send(filt, 0x500)
    assert nav.applied == []


def _fake_app(monkeypatch, installed):
    monkeypatch.setattr(win, "QCoreApplication", type(
        "App", (), {"instance": staticmethod(lambda: type(
            "I", (), {"installNativeEventFilter":
                      staticmethod(installed.append)})())}))


def test_without_the_driver_raw_input_takes_over(monkeypatch):
    monkeypatch.setattr(win, "_filters", None)
    monkeypatch.setattr(win, "_load_siapp", lambda: None)
    monkeypatch.setattr(win, "_register_raw_input", lambda: True)
    installed = []
    _fake_app(monkeypatch, installed)
    assert win.listen(_Navigator(), 0x500) == win.RAW_INPUT
    assert [type(f) for f in installed] == [win._RawInputFilter]


def _wm_input(monkeypatch, filt):
    report = struct.pack("<B6h", 1, *AXES)
    buf = (struct.pack("<II", win.RIM_TYPEHID, 0)
           + bytes(win.HEADER_SIZE - 8)
           + struct.pack("<II", len(report), 1) + report)
    monkeypatch.setattr(win, "_read_rawinput", lambda handle: buf)
    msg = win.MSG(None, win.WM_INPUT, 0, 1234)
    filt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))


def test_raw_input_stands_in_while_the_driver_stays_silent(monkeypatch):
    """The driver signed on, but no event came: the puck moved nothing
    at all until Raw Input listened alongside."""
    monkeypatch.setattr(win, "_filters", None)
    driver = win._SiAppFilter(_SiLib(None), 1)
    monkeypatch.setattr(win, "_open_siapp", lambda hwnd: driver)
    monkeypatch.setattr(win, "_register_raw_input", lambda: True)
    installed = []
    _fake_app(monkeypatch, installed)
    nav = _Navigator()
    assert win.listen(nav, 0x500) == win.DRIVER
    raw = installed[1]
    assert isinstance(raw, win._RawInputFilter)
    assert win.driver_silent()
    _wm_input(monkeypatch, raw)
    assert len(nav.applied) == 1
    assert nav.source == win.RAW_INPUT, "the program's own settings apply"


def test_once_the_driver_delivers_raw_input_steps_aside(monkeypatch):
    driver = win._SiAppFilter(
        _SiLib(_si_event(win.SI_MOTION_EVENT, _si_axes(AXES))), 1)
    raw = win._RawInputFilter(driver)
    nav = _Navigator()
    driver.listeners.add(nav)
    raw.listeners.add(nav)
    _send(driver, 0x500)
    _wm_input(monkeypatch, raw)
    assert len(nav.applied) == 1, "the motion must not come twice"
    assert nav.source == win.DRIVER


def test_the_driver_s_settings_replace_the_program_s():
    class Cfg:
        values = {("spacemouse", "dominant"): True,
                  ("spacemouse", "moves"): "camera",
                  ("spacemouse", "zoom_axis"): "lift",
                  ("spacemouse", "axes", "pan_x"): {"on": False}}

        def get(self, *keys, default=None):
            return self.values.get(keys, default)

    held = [sm._FULL, 0, sm._FULL / 2, 0, 0, 0]
    own = sm.navigation(held, Cfg())
    assert own["pan_x"] == 0.0
    driven = sm.navigation(held, Cfg(), driver=True)
    assert driven["pan_x"] == pytest.approx(1.0)
    assert driven["zoom"] != 0.0, "no dominant, no lift swap with the driver"
    assert driven["pan_x"] > 0, "the model follows the hand with the driver"
