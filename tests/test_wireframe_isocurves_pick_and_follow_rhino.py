"""Isocurves sit where Rhino puts them, and a wireframe click on one
selects the surface.

Rhino draws an isocurve at each interior knot and one in the middle of a
direction that is a single span. Every face used to get three a side.
"""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.core.tessellate import _face_isocurves
from blackbyrd3d.ui.viewport import Viewport


def _isos(shape):
    return sum(len(_face_isocurves(f)) for f in g.faces_of(shape))


def test_a_cylinder_has_its_quarter_lines_and_one_ring():
    assert _isos(g.make_cylinder((0, 0, 0), 40, 30)) == 4


def test_a_sphere_has_its_quarter_meridians_and_the_equator():
    assert _isos(g.make_sphere((0, 0, 0), 20)) == 4


def test_a_single_span_surface_has_one_each_way():
    profile = g.make_control_curve([(0, 0, 0), (50, 40, 0), (100, 0, 0)])
    assert _isos(g.extrude(profile, (0, 0, 1), 30)) == 2


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def pane(app):
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(900, 700)
    try:
        yield vp, scene
    finally:
        vp.deleteLater()
        QApplication.processEvents()


def _on_the_mid_ring(vp, scene, mode):
    """Pick a front view of a cylinder halfway up, between its quarter
    lines: only the ring isocurve is near."""
    cyl = scene.add(g.make_cylinder((0, 0, 0), 40, 30), name="Cyl")
    vp.display_mode = mode
    vp.set_view("front")
    vp.zoom_extents()
    QApplication.processEvents()
    on_surface = np.array([[20.0, -np.sqrt(40**2 - 20**2), 15.0]])
    x, y, _ = vp._eye().project(on_surface,
                                vp.width(), vp.height())[0]
    return cyl, vp.pick_object(x, y)


def test_a_wireframe_click_on_an_isocurve_selects_the_surface(pane):
    vp, scene = pane
    cyl, picked = _on_the_mid_ring(vp, scene, "wireframe")
    assert picked == cyl.id


def test_with_isocurves_hidden_the_click_misses(pane):
    vp, scene = pane
    vp.set_isocurves(False)
    _cyl, picked = _on_the_mid_ring(vp, scene, "wireframe")
    assert picked is None
