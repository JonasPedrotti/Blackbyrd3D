"""Docking a side panel anywhere leaves the window the size it was (#2).

The command line ends in line with the panel column on the right. Measured
to a panel on another side, or to a tab behind another, that inset was as
wide as the window, which grew to fit it, which made the inset wider still.
"""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.ui.viewport import Viewport


@pytest.fixture
def win(_qapp, monkeypatch):
    monkeypatch.setattr(Viewport, "paintGL", lambda self: None)
    w = MainWindow()
    w.resize(1800, 900)
    w.show()
    QTest.qWait(600)
    yield w
    w.close()


def _assert_stays(win, width):
    for _ in range(4):
        QTest.qWait(150)
        assert win.width() == width


@pytest.mark.parametrize("area", ["Left", "Top", "Bottom", "Right"])
def test_a_panel_docked_on_any_side_does_not_grow_the_window(win, area):
    width = win.width()
    win.addDockWidget(getattr(Qt.DockWidgetArea, f"{area}DockWidgetArea"),
                      win._layer_dock)
    _assert_stays(win, width)


def test_both_panels_docked_on_the_left_do_not_grow_the_window(win):
    width = win.width()
    for dock in win._panel_docks:
        win.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    _assert_stays(win, width)
    assert win.command_workspace.toggle_box.minimumWidth() == 0


def test_panels_stacked_as_tabs_do_not_grow_the_window(win):
    width = win.width()
    win.tabifyDockWidget(win._prop_dock, win._layer_dock)
    _assert_stays(win, width)


@pytest.mark.parametrize("area", ["Left", "Top", "Bottom", "Right"])
def test_the_window_still_resizes_with_a_panel_docked_there(win, area):
    """A panel along the top or bottom is as wide as the window. Held as
    the column's width, it kept the window from ever getting smaller."""
    held = win._panel_width
    win.addDockWidget(getattr(Qt.DockWidgetArea, f"{area}DockWidgetArea"),
                      win._layer_dock)
    QTest.qWait(600)
    assert win._panel_width == held
    for width in (2200, 1800):
        win.resize(width, 900)
        _assert_stays(win, width)
        assert win._prop_dock.width() == held
