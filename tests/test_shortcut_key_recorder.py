"""Clicking a shortcut cell records the next key combination pressed."""

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QKeySequenceEdit

from tests.test_default_shortcuts import open_window  # noqa: F401
from tests.test_shortcut_settings import _dialog, _fire, _row


def _click_key_cell(dialog, row):
    table = dialog.key_table
    dialog.show()
    QApplication.processEvents()
    rect = table.visualRect(table.model().index(row, 0))
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                     pos=rect.center())
    QApplication.processEvents()
    editors = table.findChildren(QKeySequenceEdit)
    assert editors, "Clicking a shortcut cell should start key recording"
    return editors[0]


def test_pressing_keys_in_a_shortcut_cell_rebinds_it(open_window, monkeypatch):
    window = open_window()
    dialog = _dialog(window)
    row = _row(dialog, "Ctrl+G")
    recorder = _click_key_cell(dialog, row)
    QTest.keyClick(recorder, Qt.Key.Key_K,
                   Qt.KeyboardModifier.ControlModifier |
                   Qt.KeyboardModifier.ShiftModifier)
    QApplication.processEvents()
    assert dialog.key_table.item(row, 0).text() == "Ctrl+Shift+K"
    assert not dialog.key_table.findChildren(QKeySequenceEdit) or \
        not dialog.key_table.findChildren(QKeySequenceEdit)[0].isVisible()
    dialog.hide()
    assert _fire(window, monkeypatch, "Ctrl+Shift+K") == ["group"]


def test_leaving_the_recorder_without_a_key_keeps_the_binding(open_window):
    window = open_window()
    dialog = _dialog(window)
    row = _row(dialog, "Ctrl+G")
    recorder = _click_key_cell(dialog, row)
    QTest.keyClick(recorder, Qt.Key.Key_Escape)
    QApplication.processEvents()
    assert dialog.key_table.item(row, 0).text() == "Ctrl+G"
    dialog.close()
