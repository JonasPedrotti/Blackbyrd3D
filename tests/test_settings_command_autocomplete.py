"""Typing in a Command cell of Settings offers the matching command names."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QTableWidgetItem

from blackbyrd3d.ui.settings_dialog import SettingsDialog
from tests.test_default_shortcuts import open_window  # noqa: F401


def _suggestions(dialog, table, typed):
    table.insertRow(table.rowCount())
    row = table.rowCount() - 1
    table.setItem(row, 0, QTableWidgetItem("sc"))
    table.setItem(row, 1, QTableWidgetItem(""))
    dialog.show()
    QApplication.processEvents()
    table.editItem(table.item(row, 1))
    QApplication.processEvents()
    editor = table.findChild(QLineEdit)
    assert editor is not None and editor.completer() is not None, \
        "The Command cell should offer command names while typing"
    QTest.keyClicks(editor, typed)
    QApplication.processEvents()
    completer = editor.completer()
    model = completer.completionModel()
    found = [model.index(r, 0).data() for r in range(model.rowCount())]
    # an open popup outliving its window can take the worker down with it
    completer.popup().hide()
    table.setFocus()
    dialog.close()
    QApplication.processEvents()
    return found


@pytest.mark.parametrize("table", ["alias_table", "key_table", "chord_table"])
def test_command_cell_suggests_matching_commands(open_window, table):
    window = open_window()
    dialog = SettingsDialog(window)
    found = _suggestions(dialog, getattr(dialog, table), "sc")
    assert "scale" in found and "scale2d" in found
    assert all(name.startswith("sc") for name in found)
