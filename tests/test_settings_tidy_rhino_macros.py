"""Rhino's '! _Move _Vertical' reads as 'move vertical' in Settings."""

import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.ui.settings_dialog import SettingsDialog
from blackbyrd3d.utils.config import parse_shortcuts, tidy_macro
from tests.test_default_shortcuts import open_window  # noqa: F401
from tests.test_shortcut_settings import _dialog, _fire, _row


@pytest.mark.parametrize("macro,tidy", [
    ("! _Move _Vertical", "move vertical"),
    ("!_Move _Vertical", "move vertical"),
    ("_Undo", "undo"),
    ("move -5", "move -5"),
    ("zoomextents", "zoomextents"),
])
def test_tidy_macro(macro, tidy):
    assert tidy_macro(macro) == tidy


def test_imported_rhino_shortcuts_are_tidied():
    assert parse_shortcuts("Ctrl+R=! _Move _Vertical") == \
        {"Ctrl+R": "move vertical"}
    assert parse_shortcuts('{"Ctrl+R": "! _Move _Vertical"}') == \
        {"Ctrl+R": "move vertical"}


def test_stored_rhino_macro_shows_tidy_and_still_runs(open_window, monkeypatch):
    window = open_window()
    window.cfg.set("shortcuts", {**window.cfg.get("shortcuts"),
                                 "Ctrl+R": "! _move _vertical"})
    window.apply_user_shortcuts()
    dialog = _dialog(window)
    assert dialog.key_table.item(_row(dialog, "Ctrl+R"), 1).text() == \
        "move vertical"
    dialog.key_table.item(_row(dialog, "Ctrl+G"), 1).setText("! _Group")
    QApplication.processEvents()
    assert dialog.key_table.item(_row(dialog, "Ctrl+G"), 1).text() == "group"
    assert window.cfg.get("shortcuts")["Ctrl+R"] == "move vertical"
    assert _fire(window, monkeypatch, "Ctrl+R") == ["move vertical"]


def test_typed_alias_macro_is_tidied(open_window):
    window = open_window()
    dialog = SettingsDialog(window)
    dialog._add_row(dialog.alias_table, "mv", "x")
    dialog.alias_table.item(dialog.alias_table.rowCount() - 1, 1) \
        .setText("! _Move _Vertical")
    assert window.cfg.get("aliases")["mv"] == "move vertical"
