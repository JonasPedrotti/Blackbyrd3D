"""SpaceMouse on Windows: through the 3Dconnexion driver, or Raw Input.

With the driver (3DxWare) installed, the program signs on to it through
its SiApp library, as CAD programs do. The driver then hands over the
motion with its own per-program settings already applied: speed, axes
on and off, invert, dominant, zoom direction and the button functions
set in the 3Dconnexion app for Blackbyrd3D.

Raw Input listens alongside until the driver's first event, so a driver
that signs on but hands over nothing still leaves a working puck.

Without the driver, the program asks Windows for the input of every
multi-axis controller, which is what a 3Dconnexion device says it is,
and reads the reports out of WM_INPUT as they reach whichever of its
windows has the focus. Settings > Mouse then holds those settings.
"""

from __future__ import annotations

import atexit
import ctypes
import glob
import os
import struct
import weakref

from .spacemouse import button_changes, si_motion

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

WM_INPUT = 0x00FF
WM_REGISTERED_FIRST = 0xC000
RID_INPUT = 0x10000003
RIM_TYPEHID = 2
USAGE_PAGE_GENERIC = 0x01
USAGE_MULTI_AXIS = 0x08


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", ctypes.c_ushort),
                ("usUsage", ctypes.c_ushort),
                ("dwFlags", ctypes.c_uint32),
                ("hwndTarget", ctypes.c_void_p)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", ctypes.c_uint32),
                ("dwSize", ctypes.c_uint32),
                ("hDevice", ctypes.c_void_p),
                ("wParam", ctypes.c_size_t)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint32)]


HEADER_SIZE = ctypes.sizeof(RAWINPUTHEADER)


def hid_reports_in(buf: bytes, header_size: int = HEADER_SIZE) -> list[bytes]:
    """The HID reports one RAWINPUT holds: a header, then the size of each
    report and their count, then the reports one after another."""
    if len(buf) < header_size + 8:
        return []
    if struct.unpack_from("<I", buf, 0)[0] != RIM_TYPEHID:
        return []
    size, count = struct.unpack_from("<II", buf, header_size)
    start = header_size + 8
    if size == 0 or start + size * count > len(buf):
        return []
    return [buf[start + i * size:start + (i + 1) * size]
            for i in range(count)]


def _read_rawinput(handle) -> bytes:
    user32 = ctypes.windll.user32
    size = ctypes.c_uint(0)
    user32.GetRawInputData(ctypes.c_void_p(handle), RID_INPUT, None,
                           ctypes.byref(size), HEADER_SIZE)
    if not size.value:
        return b""
    buf = ctypes.create_string_buffer(size.value)
    got = user32.GetRawInputData(ctypes.c_void_p(handle), RID_INPUT, buf,
                                 ctypes.byref(size), HEADER_SIZE)
    if got in (0, 0xFFFFFFFF):
        return b""
    return buf.raw[:got]


class _RawInputFilter(QAbstractNativeEventFilter):
    """Hands each multi-axis HID report to every listening navigator,
    until the driver, if signed on, has shown that it delivers."""

    def __init__(self, driver=None):
        super().__init__()
        self.listeners = weakref.WeakSet()
        self.driver = driver

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            try:
                msg = MSG.from_address(int(message))
                if msg.message == WM_INPUT and not (
                        self.driver is not None and self.driver.alive):
                    for report in hid_reports_in(_read_rawinput(msg.lParam)):
                        for navigator in list(self.listeners):
                            navigator.source = RAW_INPUT
                            navigator.hid_report(report)
            except Exception:                              # noqa: BLE001
                pass            # a bad report must not break the event loop
        return False, 0


# -- the driver's SiApp library ------------------------------------------------

SI_ANY_DEVICE = -1
SI_EVENT = 0x0001
SI_IS_EVENT = 0
SI_BUTTON_EVENT = 1
SI_MOTION_EVENT = 2
SI_COMBO_EVENT = 3
SI_ZERO_EVENT = 4
SI_BUTTON_PRESS_EVENT = 12
SI_BUTTON_RELEASE_EVENT = 13

# SiSpwEvent: int type, then SiSpwData: the button words last, current,
# pressed, released, then six long axes. A press event holds the
# function's number (V3DKey) right after the type.
_SI_TYPE = struct.Struct("<i")
_SI_CURRENT = struct.Struct("<I")
_SI_CURRENT_AT = 8
_SI_AXES = struct.Struct("<6i")
_SI_AXES_AT = 20
_SI_KEY_AT = 4

# opaque to the program: the library fills them, so room to spare
_SI_EVENT_SIZE = 16384
_SI_OPEN_SIZE = 4096
_SI_GET_SIZE = 256

# Functions the driver's button settings offer (V3DKey), as commands;
# "Button 1".."Button 10" stand for the buttons in spacemouse.buttons.
V3DK_COMMANDS = {2: "zoomextents", 3: "top", 4: "left", 5: "right",
                 6: "front", 7: "bottom", 8: "back", 11: "isometric"}
V3DK_BUTTON_1 = 13
V3DK_BUTTON_10 = 22


class SiEvents:
    """The driver's SiApp events, as navigator input.

    The driver reports buttons twice over: as a bitmask, and as the
    function the button is set to in its settings. Once a function has
    come, the bitmask is left alone so a press runs one command."""

    def __init__(self):
        self.buttons = 0
        self.functions = False

    def read(self, event: bytes):
        """(motion, buttons) for one event; motion None if it moved
        nothing. A button is its number in spacemouse.buttons, or the
        command its driver function stands for."""
        if len(event) < _SI_AXES_AT + _SI_AXES.size:
            return None, []
        kind = _SI_TYPE.unpack_from(event, 0)[0]
        motion = None
        buttons = []
        if kind in (SI_MOTION_EVENT, SI_COMBO_EVENT):
            motion = si_motion(_SI_AXES.unpack_from(event, _SI_AXES_AT))
        elif kind == SI_ZERO_EVENT:
            motion = [0.0] * 6
        if kind in (SI_BUTTON_EVENT, SI_COMBO_EVENT) and not self.functions:
            mask = _SI_CURRENT.unpack_from(event, _SI_CURRENT_AT)[0] >> 1
            buttons = button_changes(self.buttons, mask)
            self.buttons = mask
        elif kind in (SI_BUTTON_PRESS_EVENT, SI_BUTTON_RELEASE_EVENT):
            self.functions = True
            key = _SI_CURRENT.unpack_from(event, _SI_KEY_AT)[0]
            pressed = kind == SI_BUTTON_PRESS_EVENT
            if V3DK_BUTTON_1 <= key <= V3DK_BUTTON_10:
                buttons = [(key - V3DK_BUTTON_1, pressed)]
            elif key in V3DK_COMMANDS:
                buttons = [(V3DK_COMMANDS[key], pressed)]
        return motion, buttons


def _siapp_candidates() -> list[str]:
    found = ["siappdll.dll"]
    for root in {os.environ.get("ProgramFiles"),
                 os.environ.get("ProgramW6432")} - {None}:
        found += sorted(glob.glob(os.path.join(
            root, "3Dconnexion", "**", "siappdll.dll"), recursive=True),
            key=lambda p: "64" not in p)
    return found


def _load_siapp():
    for path in _siapp_candidates():
        try:
            return ctypes.CDLL(path)
        except OSError:
            continue
    return None


class _SiAppFilter(QAbstractNativeEventFilter):
    """Asks the driver about each registered window message and hands
    what it says to every listening navigator.

    The driver's message is a registered one; which window or thread it
    is posted to is the library's business, so that is not checked."""

    def __init__(self, lib, handle):
        super().__init__()
        self.lib = lib
        self.handle = handle
        self.alive = False
        self.events = SiEvents()
        self.listeners = weakref.WeakSet()
        self._get = ctypes.create_string_buffer(_SI_GET_SIZE)
        self._event = ctypes.create_string_buffer(_SI_EVENT_SIZE)
        self._last = None

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b"windows_generic_MSG",
                                 b"windows_dispatcher_MSG"):
            try:
                self._message(MSG.from_address(int(message)))
            except Exception:                              # noqa: BLE001
                pass            # a bad event must not break the event loop
        return False, 0

    def _message(self, msg):
        if msg.message < WM_REGISTERED_FIRST:
            return
        key = (msg.message, msg.wParam, msg.lParam, msg.time)
        if key == self._last:
            return              # Qt shows some messages to filters twice
        self.lib.SiGetEventWinInit(self._get, msg.message, msg.wParam,
                                   msg.lParam)
        if self.lib.SiGetEvent(self.handle, 0, self._get,
                               self._event) != SI_IS_EVENT:
            return
        self._last = key
        self.alive = True
        motion, buttons = self.events.read(self._event.raw)
        if motion is None and not buttons:
            return
        for navigator in list(self.listeners):
            navigator.source = DRIVER
            navigator._apply(motion, buttons)


def _open_siapp(hwnd: int):
    lib = _load_siapp()
    if lib is None:
        return None
    try:
        lib.SiInitialize.restype = ctypes.c_int
        lib.SiOpenWinInit.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.SiOpenWinInit.restype = None
        lib.SiOpen.argtypes = [ctypes.c_char_p, ctypes.c_int,
                               ctypes.c_void_p, ctypes.c_int,
                               ctypes.c_void_p]
        lib.SiOpen.restype = ctypes.c_void_p
        lib.SiGetEventWinInit.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                          ctypes.c_size_t, ctypes.c_ssize_t]
        lib.SiGetEventWinInit.restype = None
        lib.SiGetEvent.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                   ctypes.c_void_p, ctypes.c_void_p]
        lib.SiGetEvent.restype = ctypes.c_int
        if lib.SiInitialize() != 0:
            return None
        data = ctypes.create_string_buffer(_SI_OPEN_SIZE)
        lib.SiOpenWinInit(data, hwnd)
        handle = lib.SiOpen(b"Blackbyrd3D", SI_ANY_DEVICE, None, SI_EVENT,
                            data)
    except (AttributeError, OSError):
        return None
    if not handle:
        lib.SiTerminate()
        return None

    def close():
        lib.SiClose(ctypes.c_void_p(handle))
        lib.SiTerminate()
    atexit.register(close)
    return _SiAppFilter(lib, handle)


_filters = None
_source = None
DRIVER = "3Dconnexion driver"
RAW_INPUT = "Windows Raw Input"


def _register_raw_input() -> bool:
    device = RAWINPUTDEVICE(USAGE_PAGE_GENERIC, USAGE_MULTI_AXIS, 0, None)
    try:
        return bool(ctypes.windll.user32.RegisterRawInputDevices(
            ctypes.byref(device), 1, ctypes.sizeof(device)))
    except (AttributeError, OSError):
        return False


def listen(navigator, hwnd: int | None = None) -> str | None:
    """Send this navigator the SpaceMouse's input: through the driver
    when it takes the main window hwnd, with Raw Input standing in until
    the driver delivers, else through Raw Input alone. The source's
    name, or None if neither would have it."""
    global _filters, _source
    if _filters is None:
        driver = _open_siapp(hwnd) if hwnd else None
        raw = _RawInputFilter(driver) if _register_raw_input() else None
        if driver is None and raw is None:
            return None
        _filters = [f for f in (driver, raw) if f is not None]
        _source = DRIVER if driver is not None else RAW_INPUT
        for f in _filters:
            QCoreApplication.instance().installNativeEventFilter(f)
    for f in _filters:
        f.listeners.add(navigator)
    return _source


def driver_silent() -> bool:
    """True when the driver signed on but has handed over nothing yet."""
    return any(isinstance(f, _SiAppFilter) and not f.alive
               for f in _filters or ())
