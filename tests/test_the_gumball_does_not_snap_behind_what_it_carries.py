"""What the gumball drags covers what lies behind it, so that is not snapped to.

The dragged object follows the cursor and hides whatever is behind it on
screen; a snap there lands on something you cannot see. It covers from where
the drag alone puts it, not from where a snap would, or the snap would hide
itself and let go again on the next move.
"""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import Qt

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport

SIZE = (900, 700)
NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def pane(_qapp):
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(*SIZE)
    vp.grid_snap = False
    vp.set_view("front")
    vp.camera.target = np.zeros(3)
    vp.camera.distance = 80.0
    vp.set_display_mode("shaded")
    box = scene.add(g.make_box((-2, -10, -2), 4, 4, 4))
    vp.selection.set([box.id])
    return vp


def _screen(vp, point):
    return vp._eye().project(np.asarray([point], float), vp.width(),
                             vp.height())[0, :2]


def _drag(vp, handle, to):
    gb = vp.gumball
    anchor = gb.anchor_and_axes()[0]
    assert gb.begin_drag(handle, *_screen(vp, anchor), NONE)
    gb.drag_to(*_screen(vp, to), NONE)
    snap = vp._active_snap
    gb.cancel_drag()
    return snap


@pytest.mark.parametrize("handle", [("center", 0), ("move", 0)])
def test_an_end_behind_the_dragged_box_does_not_snap(pane, handle):
    pane.scene.add(g.make_line((20, 10, 0), (20, 10, 30)))
    assert _drag(pane, handle, (20, 10, 0)) is None


@pytest.mark.parametrize("handle", [("center", 0), ("move", 0)])
def test_an_end_in_front_of_the_dragged_box_snaps(pane, handle):
    pane.scene.add(g.make_line((20, -20, 0), (20, -20, 30)))
    hit = _drag(pane, handle, (20, -20, 0))
    assert hit[1] == "end"
    assert hit[0] == pytest.approx((20, -20, 0))


def test_an_end_beside_the_dragged_box_snaps(pane):
    pane.scene.add(g.make_line((20, 10, 10), (20, 10, 30)))
    hit = _drag(pane, ("move", 0), (20, 10, 10))
    assert hit[1] == "end"
    assert hit[0] == pytest.approx((20, 10, 10))


def test_in_wireframe_the_dragged_box_hides_nothing(pane):
    pane.set_display_mode("wireframe")
    pane.scene.add(g.make_line((20, 10, 0), (20, 10, 30)))
    assert _drag(pane, ("center", 0), (20, 10, 0))[1] == "end"
