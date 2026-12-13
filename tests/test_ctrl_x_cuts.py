"""Ctrl+X cuts: the picked objects go to the clipboard and out of the model,
and Ctrl+V brings them back."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.test_default_shortcuts import _lines, open_window, press  # noqa: F401


def test_ctrl_x_cuts_and_ctrl_v_brings_them_back(open_window):
    window = open_window()
    window.selection.set(_lines(window))
    press(window, "Ctrl+X")
    assert QApplication.clipboard().text() == "2 objects copied in Blackbyrd3D"
    assert window.scene.all() == []
    assert not window.processor.busy
    press(window, "Ctrl+V")
    assert len(window.scene.all()) == 2


def test_ctrl_x_from_an_empty_command_line_cuts_the_objects(open_window):
    window = open_window()
    window.selection.set(_lines(window))
    window.command_line.input.setFocus(Qt.FocusReason.OtherFocusReason)
    QApplication.processEvents()
    QTest.keySequence(window.command_line.input, QKeySequence("Ctrl+X"))
    QApplication.processEvents()
    assert window.scene.all() == []


def test_ctrl_x_with_nothing_picked_deletes_nothing(open_window):
    window = open_window()
    _lines(window)
    window.selection.set([])
    press(window, "Ctrl+X")
    assert len(window.scene.all()) == 2


def test_settings_from_before_get_ctrl_x(open_window):
    window = open_window({"shortcut_defaults_version": 4,
                          "shortcuts": {"Ctrl+C": "clipboardcopy"}})
    assert window.cfg.get("shortcuts")["Ctrl+X"] == "clipboardcut"
