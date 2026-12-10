"""Parts held on two objects move together with one gumball drag.

Reported with an edge of one box and the top of another held: lifting
them moved only the top, because the box with the edge had a hole in its
top. Leaning that top fitted a plane through the hole's corners too,
which stay put while the front rises, and there is no such plane. A
hole's corners follow the leaning face; only its outer rim decides it.
"""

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


def _holed_box(x=0.0):
    return g.boolean_difference(g.make_box((x, 0, 0), 10, 10, 6),
                                g.make_box((x + 3, 3, -1), 4, 4, 10))


def _edge_at(shape, at):
    for i, e in enumerate(g.edges_of(shape)):
        if np.allclose(g.centroid(e), at, atol=1e-6):
            return i
    raise KeyError("no edge there")


def _top(shape):
    faces = g.faces_of(shape)
    return max(range(len(faces)), key=lambda i: g.centroid(faces[i])[2])


def _corners(shape):
    return {tuple(round(c, 4) for c in p) for p in g.vertex_points(shape)}


def test_lifting_an_edge_tilts_a_top_with_a_hole():
    box = _holed_box()
    out = g.move_parts(box, [], [_edge_at(box, (5, 0, 6))], (0, 0, 2))

    assert g.is_valid(out) and g.shape_kind(out) == "solid"
    assert len(g.faces_of(out)) == len(g.faces_of(box))
    corners = _corners(out)
    assert {(0, 0, 8), (10, 0, 8), (0, 10, 6), (10, 10, 6)} <= corners
    # the hole's corners sit on the tilted top
    assert {(3, 3, 7.4), (7, 3, 7.4), (3, 7, 6.6), (7, 7, 6.6)} <= corners


@pytest.fixture
def pane(_qapp):
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(800, 600)
    vp.set_view("front")
    vp.grid_snap = False
    vp.camera.target = np.array([15.0, 0.0, 3.0])
    vp.camera.distance = 80.0
    return vp


def _screen(vp, pt):
    scr = vp._eye().project(np.asarray([pt], float), vp.width(), vp.height())
    return float(scr[0][0]), float(scr[0][1])


def test_an_edge_and_a_face_on_two_boxes_rise_together(pane):
    a = pane.scene.add(_holed_box(0.0))
    b = pane.scene.add(_holed_box(20.0))
    pane.selection.toggle_subobject(a.id, "edge", _edge_at(a.shape, (5, 0, 6)))
    pane.selection.toggle_subobject(b.id, "face", _top(b.shape))
    gb = pane.gumball
    anchor, axes = gb.anchor_and_axes()
    up = next(i for i, ax in enumerate(axes) if abs(ax[2]) > 0.9)
    at = anchor + axes[up] * (SHAFT0 + CONE1) / 2 * gb._size_world(anchor)

    assert gb.begin_drag(("move", up), *_screen(pane, at), NONE)
    gb.drag_to(*_screen(pane, at + axes[up] * 2.0 * np.sign(axes[up][2])),
               NONE)
    gb.end_drag()

    lifted = _corners(pane.scene.get(a.id).shape)
    assert {(0, 0, 8), (10, 0, 8), (0, 10, 6), (10, 10, 6)} <= lifted
    raised = _corners(pane.scene.get(b.id).shape)
    assert {(20, 0, 8), (30, 10, 8), (23, 3, 8), (27, 7, 8)} <= raised
    held = pane.selection.subobjects
    assert {oid for oid, _k, _i in held} == {a.id, b.id}
