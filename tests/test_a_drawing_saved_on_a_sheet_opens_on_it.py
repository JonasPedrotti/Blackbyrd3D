"""A drawing saved while a sheet was open opens on that sheet again, and
one saved in model space opens in model space."""

from __future__ import annotations

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import Layout
from blackbyrd3d.fileio.native import save_scene


@pytest.fixture
def window():
    w = MainWindow()
    w.resize(1200, 800)
    yield w
    w.mark_saved()
    w.close()


def _drawing(w):
    w.scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    lay = Layout(name="Sheet1")
    w.scene.layouts.append(lay)
    w.scene.notify()
    return lay


def test_saved_on_a_sheet_it_opens_on_it(window, tmp_path):
    lay = _drawing(window)
    window.switch_space(lay.id)
    path = str(tmp_path / "on_sheet.byrd")
    save_scene(window.scene, path)
    window.switch_space("model")
    window._open_path(path)
    assert window.space == lay.id
    assert window.viewport.space == lay.id


def test_saved_in_the_model_it_opens_there(window, tmp_path):
    lay = _drawing(window)
    path = str(tmp_path / "in_model.byrd")
    save_scene(window.scene, path)
    window.switch_space(lay.id)
    window._open_path(path)
    assert window.space == "model"
