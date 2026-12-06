"""Shortcuts and Aliases have their own entries under Tools, each opening
Settings on its page, so nobody has to know they live inside Settings."""

from __future__ import annotations

import json

import pytest

from blackbyrd3d.ui.settings_dialog import SettingsDialog


@pytest.fixture
def window(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({}))
    monkeypatch.setenv("BYRD3D_CONFIG", str(cfg))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "autosave"))
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    yield w
    w._saved_revision = w.scene.revision
    w.close()


def _tools_action(window, label):
    tools = next(m for m in window._menus
                 if m.title().replace("&", "") == "Tools")
    return next(a for a in tools.actions() if a.text() == label)


@pytest.mark.parametrize("label, page", [
    ("Shortcuts...", "Shortcuts"),
    ("Aliases...", "Aliases"),
])
def test_the_entry_opens_settings_on_its_page(window, monkeypatch, label, page):
    shown = []
    monkeypatch.setattr(
        SettingsDialog, "exec",
        lambda self: shown.append(self.sidebar.currentItem().text()))
    _tools_action(window, label).trigger()
    assert shown == [page]


def test_settings_still_opens_on_the_first_page(window, monkeypatch):
    shown = []
    monkeypatch.setattr(
        SettingsDialog, "exec",
        lambda self: shown.append(self.sidebar.currentRow()))
    _tools_action(window, "Settings...").trigger()
    assert shown == [0]
