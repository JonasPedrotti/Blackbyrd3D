"""The gumball's scale box along a clipping plane's normal sets its slab.

A flat plane has nothing to scale that way, so the box there scales the
thickness instead; a plane without one gets a slab as far out as the box
is dragged. A clipping plane is not grown into a solid, so the gumball
offers no extrude box on it.
"""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import clipping
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport

NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def pane():
    QApplication.instance() or QApplication([])
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(800, 600)
    vp.grid_snap = False
    vp.camera.distance = 60.0
    return vp


def _plane(vp, **clip):
    face = g.planar_face(g.make_polyline(
        [(-5, -5, 0), (5, -5, 0), (5, 5, 0), (-5, 5, 0)], closed=True))
    obj = vp.scene.add(face, name="Clip")
    vp.scene.update(obj.id, clip_plane={"enabled": True, **clip})
    vp.selection.set([obj.id])
    return obj.id


def _screen(vp, point):
    scr = vp.camera.project(np.asarray([point], float),
                            vp.width(), vp.height())
    return float(scr[0][0]), float(scr[0][1])


def _normal_axis(vp):
    _anchor, axes = vp.gumball.anchor_and_axes()
    return next(i for i in range(3)
                if abs(float(np.dot(axes[i], (0, 0, 1)))) > 0.999)


def _scale(vp, factor):
    anchor, axes = vp.gumball.anchor_and_axes()
    i = _normal_axis(vp)
    size = vp.gumball._size_world(anchor)
    start = anchor + np.asarray(axes[i], float) * size
    assert vp.gumball.begin_drag(("scale", i), *_screen(vp, start), NONE)
    vp.gumball.drag_to(*_screen(vp, anchor + (start - anchor) * factor),
                       NONE)


def _thickness(vp, oid):
    return clipping.thickness(vp.scene.get(oid).clip_plane)


def test_scaling_along_the_normal_scales_the_slab(pane):
    oid = _plane(pane, thickness=2.0)
    shape = pane.scene.get(oid).shape
    _scale(pane, 2.0)
    pane.gumball.end_drag()

    assert _thickness(pane, oid) == pytest.approx(4.0, rel=1e-3)
    assert pane.scene.get(oid).shape is shape


def test_a_plane_without_a_slab_gets_one(pane):
    oid = _plane(pane)
    _scale(pane, 2.0)
    pane.gumball.end_drag()

    assert _thickness(pane, oid) > 0.0


def test_a_cancelled_drag_keeps_the_slab(pane):
    oid = _plane(pane, thickness=2.0)
    _scale(pane, 3.0)
    pane.gumball.cancel_drag()

    assert _thickness(pane, oid) == 2.0


def test_a_typed_factor_scales_the_slab(pane):
    oid = _plane(pane, thickness=2.0)
    anchor, _axes = pane.gumball.anchor_and_axes()
    assert pane.gumball.begin_drag(("scale", _normal_axis(pane)),
                                   *_screen(pane, anchor), NONE)
    pane.gumball.type_char("3")
    assert pane.gumball.commit_typed()

    assert _thickness(pane, oid) == pytest.approx(6.0)


def _box_out(vp):
    """How far from the plane the scale box along its normal stands."""
    anchor, axes = vp.gumball.anchor_and_axes()
    size = vp.gumball._size_world(anchor)
    return vp.gumball.scale_reach(anchor, axes, size)[_normal_axis(vp)] * size


def test_the_box_stands_at_the_slabs_face(pane):
    _plane(pane, thickness=30.0)
    assert _box_out(pane) == pytest.approx(15.0)


def test_the_box_follows_the_slab_while_it_is_dragged(pane):
    oid = _plane(pane, thickness=30.0)
    _scale(pane, 2.0)

    assert _thickness(pane, oid) == pytest.approx(60.0, rel=1e-3)
    assert _box_out(pane) == pytest.approx(_thickness(pane, oid) / 2.0)


def test_a_turned_planes_box_stands_at_the_slabs_face(pane):
    oid = _plane(pane, thickness=30.0)
    obj = pane.scene.get(oid)
    pane.scene.replace_shape(oid, g.rotate(obj.shape, (0, 0, 0), (1, 0, 0), 30.0))
    pane.selection.set([oid])
    pane.gumball.set_align("object")
    anchor, axes = pane.gumball.anchor_and_axes()
    n = pane.gumball._plane_normal(pane.scene.get(oid).shape)
    i = int(np.argmax(np.abs(np.asarray(axes, float) @ n)))
    size = pane.gumball._size_world(anchor)
    assert pane.gumball.scale_reach(anchor, axes, size)[i] * size \
        == pytest.approx(15.0, rel=1e-3)


def test_a_clipping_plane_offers_no_extrude(pane):
    _plane(pane)
    assert not any(kind == "ext" for kind, _i in pane.gumball.handles())
