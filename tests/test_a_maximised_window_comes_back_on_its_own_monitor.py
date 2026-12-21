"""Restored from minimised, a maximised window still sits at -32000 while
Windows asks for its client area: that is nearest the leftmost monitor, and
taking that one put the client area on the wrong screen."""

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32",
                                reason="Windows only")


def test_the_work_area_is_of_the_monitor_the_window_goes_to():
    import ctypes
    from ctypes import wintypes

    from blackbyrd3d.ui.title_bar import _Win32

    works = {1: (-2560, 0, 0, 1400), 2: (0, 0, 2560, 1400)}

    class User32:
        def IsZoomed(self, hwnd):
            return 1

        def MonitorFromWindow(self, hwnd, flags):
            return 1                    # where the minimised window is parked

        def MonitorFromRect(self, rect, flags):
            r = rect._obj
            return 1 if (r.left + r.right) / 2 < 0 else 2

        def GetMonitorInfoW(self, monitor, info):
            info._obj.rcWork = wintypes.RECT(*works[monitor])
            return 1

    win = _Win32()
    win.ct, win.wt, win.user32 = ctypes, wintypes, User32()
    for proposed, work in (((-8, -8, 2568, 1408), works[2]),
                           ((-2568, -8, 8, 1408), works[1])):
        rect = wintypes.RECT(*proposed)
        msg = wintypes.MSG()
        msg.message = win.WM_NCCALCSIZE
        msg.wParam = 1
        msg.lParam = ctypes.addressof(rect)
        assert win.handle(None, ctypes.addressof(msg)) == 0
        assert (rect.left, rect.top, rect.right, rect.bottom) == work
