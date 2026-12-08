"""Whole objects picked alongside held faces, edges or corners move with
them: the gumball sits in the middle of everything picked, the whole
objects are shown where they go while dragging and changed on release,
Alt leaves copies of them, and Escape leaves them where they were."""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import Qt

import blackbyrd3d.commands  # registers all commands  # noqa: F401
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.gumball import CONE1, SHAFT0
from blackbyrd3d.ui.viewport import Viewport

NONE = Qt.KeyboardModifier.NoModifier
ALT = Qt.KeyboardModifier.AltModifier


@pytest.fixture
def pane(_qapp):
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(800, 600)
    vp.set_view("top")
    vp.grid_snap = False
    vp.camera.target = np.array([15.0, 3.0, 0.0])
    vp.camera.distance = 60.0
    return vp


def _screen(vp, pt):
    scr = vp._eye().project(np.asarray([pt], float), vp.width(), vp.height())
    return float(scr[0][0]), float(scr[0][1])


def _top(shape):
    faces = g.faces_of(shape)
    return max(range(len(faces)), key=lambda i: g.centroid(faces[i])[2])


def _picked(pane):
    held = pane.scene.add(g.make_box((0, 0, 0), 10, 6, 10), name="Held")
    whole = pane.scene.add(g.make_box((20, 0, 0), 4, 4, 4), name="Whole")
    pane.selection.toggle_subobject(held.id, "face", _top(held.shape))
    pane.selection.toggle(whole.id)
    return held, whole


def _drag_x(pane, mods, cancel=False):
    gb = pane.gumball
    anchor, axes = gb.anchor_and_axes()
    at = anchor + axes[0] * (SHAFT0 + CONE1) / 2 * gb._size_world(anchor)
    assert gb.begin_drag(("move", 0), *_screen(pane, at), mods)
    gb.drag_to(*_screen(pane, at + axes[0] * 2.0), mods)
    yield gb
    if cancel:
        gb.cancel_drag()
    else:
        gb.end_drag()


def _xmin(pane, oid):
    return float(g.bbox(pane.scene.get(oid).shape)[0][0])


def test_the_gumball_sits_in_the_middle_of_everything_picked(pane):
    _picked(pane)
    anchor, _axes = pane.gumball.anchor_and_axes()
    assert np.allclose(anchor[:2], (14.5, 2.0))


def test_a_whole_object_moves_with_a_held_face(pane):
    held, whole = _picked(pane)
    before = whole.shape
    drag = _drag_x(pane, NONE)
    next(drag)
    assert pane.scene.get(whole.id).shape is before, "nothing moved mid-drag"
    assert whole.id in (pane.selection.live_preview or {})
    next(drag, None)
    assert not pane.selection.live_preview
    assert np.isclose(_xmin(pane, whole.id), 22.0, atol=1e-4)
    corners = {tuple(round(c, 4) for c in p)
               for p in g.vertex_points(pane.scene.get(held.id).shape)}
    assert (12.0, 0.0, 10.0) in corners and (10.0, 0.0, 0.0) in corners
    assert pane.selection.is_selected(whole.id)


def test_alt_leaves_a_copy_of_the_whole_object(pane):
    _held, whole = _picked(pane)
    count = len(pane.scene.objects)
    for _ in _drag_x(pane, ALT):
        pass
    assert np.isclose(_xmin(pane, whole.id), 20.0, atol=1e-4)
    new = [o for o in pane.scene.objects.values()
           if o.name != "Held" and o.id != whole.id]
    assert len(pane.scene.objects) > count
    assert any(np.isclose(float(g.bbox(o.shape)[0][0]), 22.0,
                          atol=1e-4) for o in new)


def test_escape_leaves_the_whole_object_where_it_was(pane):
    _held, whole = _picked(pane)
    before = whole.shape
    for _ in _drag_x(pane, NONE, cancel=True):
        pass
    assert pane.scene.get(whole.id).shape is before
    assert not pane.selection.live_preview
