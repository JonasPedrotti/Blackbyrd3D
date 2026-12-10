"""A clipping plane makes the cut, so it never cuts itself away.

Its own rectangle lies exactly in the plane it cuts with, where rounding
decides on which side each pixel falls: drawn through its own clip, the
frame came and went in pieces. The pane finds the plane's own cut among
the ones it draws with and leaves it out for that plane alone.
"""

from __future__ import annotations

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport


def _plane(scene, z):
    rect = g.planar_face(g.make_polyline(
        [(-20, -20, z), (20, -20, z), (20, 20, z), (-20, 20, z)],
        closed=True))
    obj = scene.add(rect, name="Clip")
    scene.update(obj.id, clip_plane={"enabled": True})
    return obj


@pytest.fixture
def pane(_qapp):
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(900, 700)
    vp.set_view("top")
    return vp


def _matches(clips, own):
    return [k for k, c in enumerate(clips)
            if any(np.allclose(c, e, atol=1e-5) for e in own)]


def test_a_plane_finds_its_own_cut(pane):
    plane = _plane(pane.scene, 0)
    own = pane._own_clips(plane)
    assert len(own) == 1
    assert _matches(pane._clip_vectors(), own) == [0]


def test_each_plane_finds_only_its_own_cut(pane):
    low = _plane(pane.scene, 0)
    high = _plane(pane.scene, 5)
    clips = pane._clip_vectors()
    assert len(clips) == 2
    found_low = _matches(clips, pane._own_clips(low))
    found_high = _matches(clips, pane._own_clips(high))
    assert len(found_low) == len(found_high) == 1
    assert found_low != found_high
