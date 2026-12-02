"""A trim edge is aimed at from either side: a click a few pixels into the
hole, where no face is under the cursor, picks the edge as one on the face
side does."""

import math

import numpy as np
import pytest

import blackbyrd3d.commands  # registers commands  # noqa: F401
from blackbyrd3d.core import geometry as g


@pytest.fixture
def window(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "as"))
    QApplication.instance() or QApplication([])
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    try:
        yield w
    finally:
        w.processor.cancel()
        w.mark_saved()
        w.close()


def _disc_with_hole():
    disc = g.planar_face(g.make_circle((0, 0, 0), 5))
    return g.boolean_difference(disc, g.planar_face(
        g.make_circle((2, 0, 0), 1)))


def _setup(w):
    pane = w.viewport
    pane.resize(640, 480)
    pane.camera.set_standard_view("top")
    srf = w.scene.add(_disc_with_hole())
    pane.zoom_extents()
    w.processor.run("untrim")
    return pane, srf


def _px(pane, x):
    px, py, _z = pane.camera.project(np.array([[x, 0.0, 0.0]]),
                                     pane.width(), pane.height())[0]
    return float(px), float(py)


def test_a_click_just_inside_the_hole_removes_it(window):
    from PySide6.QtCore import Qt
    pane, srf = _setup(window)
    px, py = _px(pane, 3.0)
    pane.last_click_px = (px - 4.0, py)       # in the hole, 4 px off the edge
    assert not pane.pick_hits(*pane.last_click_px)

    window._on_empty_clicked(Qt.KeyboardModifier.NoModifier, pane)

    shape = window.scene.get(srf.id).shape
    assert not g.trim_loops(shape)[1]
    assert g.surface_area(shape) == pytest.approx(math.pi * 25, rel=1e-4)
    assert window.processor.busy


def test_a_click_in_the_middle_of_the_hole_picks_nothing(window):
    from PySide6.QtCore import Qt
    pane, srf = _setup(window)
    pane.last_click_px = _px(pane, 2.0)

    window._on_empty_clicked(Qt.KeyboardModifier.NoModifier, pane)

    assert len(g.trim_loops(window.scene.get(srf.id).shape)[1]) == 1
    assert window.processor.busy
