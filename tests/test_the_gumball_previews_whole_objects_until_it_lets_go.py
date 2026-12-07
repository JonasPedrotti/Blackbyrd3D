"""A gumball drag of whole objects shows them moved and changes them once.

Rebuilding every dragged object on every mouse move told every panel,
cache and buffer about it each time, and a drag through a large drawing
stuttered. The panes now draw the objects through a matrix while the drag
lasts, as Rhino does, and the change is made when the button comes up.
"""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import Qt

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport, carried

NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def pane(_qapp):
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(900, 700)
    vp.grid_snap = False
    vp.camera.target = np.zeros(3)
    vp.camera.distance = 40.0
    box = scene.add(g.make_box((1, 2, 3), 4, 2, 2))
    vp.selection.set([box.id])
    return vp, box.id


def _begin(vp, handle):
    assert vp.gumball.begin_drag(handle, vp.width() / 2, vp.height() / 2,
                                 NONE)


def _corners(shape):
    lo, hi = g.bbox(shape)
    return np.array([[x, y, z] for x in (lo[0], hi[0])
                     for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])


@pytest.mark.parametrize("handle, value", [
    (("move", 0), 7.5), (("rot", 2), 30.0), (("scale", 1), 1.5)])
def test_the_drag_changes_nothing_until_it_ends(pane, handle, value):
    vp, oid = pane
    before = vp.scene.get(oid).shape
    revision = vp.scene.revision
    _begin(vp, handle)
    vp.gumball.apply_scalar(value)
    assert vp.scene.get(oid).shape is before
    assert vp.scene.revision == revision
    shown = vp.selection.live_preview[oid]
    vp.gumball.end_drag()
    assert not vp.selection.live_preview
    after = vp.scene.get(oid).shape
    # the box drawn is the box made: a box's bounds are its corners'
    moved = _corners(before) @ shown[:3, :3].T + shown[:3, 3]
    lo, hi = g.bbox(after)
    assert np.allclose(moved.min(axis=0), lo, atol=1e-6)
    assert np.allclose(moved.max(axis=0), hi, atol=1e-6)


def test_a_cancelled_drag_leaves_the_objects_where_they_were(pane):
    vp, oid = pane
    before = vp.scene.get(oid).shape
    _begin(vp, ("move", 2))
    vp.gumball.apply_scalar(4.0)
    vp.gumball.cancel_drag()
    assert not vp.selection.live_preview
    assert np.allclose(g.bbox(vp.scene.get(oid).shape), g.bbox(before))


def test_the_drawn_matrices_carry_the_object(pane):
    vp, oid = pane
    _begin(vp, ("rot", 2))
    vp.gumball.apply_scalar(30.0)
    model = vp.selection.live_preview[oid]
    vp.gumball.cancel_drag()
    mvp = np.random.default_rng(1).normal(size=(4, 4))
    anchor = np.array([100.0, -50.0, 3.0])
    clip = np.array([0.3, -0.2, 0.9, 4.0])
    omvp, _view, (oclip,) = carried(mvp, mvp, [clip], anchor, model)
    local = np.array([1.5, -2.0, 0.25])
    world = model[:3, :3] @ (local + anchor) + model[:3, 3]
    assert np.allclose(omvp @ np.append(local, 1.0),
                       mvp @ np.append(world, 1.0), rtol=1e-5, atol=1e-4)
    assert float(oclip @ np.append(local, 1.0)) == pytest.approx(
        float(clip @ np.append(world, 1.0)), rel=1e-5, abs=1e-4)
