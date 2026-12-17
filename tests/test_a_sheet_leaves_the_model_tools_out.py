"""On a sheet the toolbar leaves out what only makes a model: planes,
surfaces, solids, booleans and CAM. Back in model space they return, and
what the user hid or showed themselves is left as it was."""

from __future__ import annotations

import pytest

import blackbyrd3d.commands  # registers all commands  # noqa: F401
from blackbyrd3d.app import MainWindow
from blackbyrd3d.core.layout import Layout

MODEL_ONLY = {"planes", "surfaces", "solids", "booleans", "cam"}


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    w = MainWindow()
    lay = Layout(name="Sheet1")
    w.scene.layouts.append(lay)
    yield w, lay
    w.mark_saved()
    w.close()


def _off(w):
    palette = w._tool_strip.widget()
    return {key for i, (key, _) in enumerate(w._tool_categories)
            if palette._off(i)}


def test_a_sheet_hides_the_model_tools(win):
    w, lay = win
    w._set_toolbar_category_shown("cam", True)
    before = _off(w)
    assert not before & MODEL_ONLY
    w.switch_space(lay.id)
    assert _off(w) == (before | MODEL_ONLY) - {"layout"}
    assert w._toolbar_category_shown("cam")
    w.switch_space("model")
    assert _off(w) == before


def test_what_the_user_hid_stays_hidden_on_either_side(win):
    w, lay = win
    w._set_toolbar_category_shown("curves", False)
    before = _off(w)
    assert "curves" in before
    w.switch_space(lay.id)
    assert _off(w) == (before | MODEL_ONLY) - {"layout"}
    w.switch_space("model")
    assert _off(w) == before
