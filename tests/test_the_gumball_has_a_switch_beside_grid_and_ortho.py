"""The gumball is switched on and off from the bar under the command line.

Grid and Ortho have a button there, and the gumball had only the `gumball`
command, which nobody finds. The button is the same switch: it saves beside
the gumball's alignment, every pane follows it, the command moves the
button too, and a click on it mid-command leaves the command running.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def window():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.viewport.gumball.set_enabled(True)
    try:
        yield w
    finally:
        w.viewport.gumball.set_enabled(True)
        w.mark_saved()
        w.close()


def test_the_bar_has_a_gumball_button_that_shows_it_is_on(window):
    button = window.osnap_bar._gumball
    assert button.text() == "Gumball"
    assert button.isCheckable()
    assert button.isChecked()


def test_the_button_switches_the_gumball_off_and_on_in_every_pane(window):
    button = window.osnap_bar._gumball
    button.setChecked(False)
    assert all(not vp.gumball.enabled for vp in window.all_viewports())
    button.setChecked(True)
    assert all(vp.gumball.enabled for vp in window.all_viewports())


def test_switching_it_off_keeps_the_alignment(window):
    gb = window.viewport.gumball
    align = gb.align
    gb.set_align("world")
    try:
        window.osnap_bar._gumball.setChecked(False)
        assert not gb.enabled
        assert gb.align == "world"
    finally:
        gb.set_align(align)


def test_the_command_moves_the_button(window):
    button = window.osnap_bar._gumball
    window.run_command("gumball")
    assert not window.viewport.gumball.enabled
    assert not button.isChecked()
    window.run_command("gumball")
    assert button.isChecked()


def test_the_command_mid_pick_leaves_the_pick_running(window):
    window.run_command("move")
    assert window.processor.busy
    window.run_command("gumball")
    assert window.processor.busy
    assert not window.osnap_bar._gumball.isChecked()
    window.processor.cancel()
