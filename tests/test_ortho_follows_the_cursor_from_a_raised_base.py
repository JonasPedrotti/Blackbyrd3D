"""Ortho from a raised base points where the cursor points.

Move a box by a corner on top of another box with Shift held and the
cursor off to the left: the point ran off along the other axis. Ortho
picked its axis from where the cursor hits the ground, which in a
perspective view lies far to one side of the raised base, not from the
cursor at the base's own height.
"""

import numpy as np
import pytest

from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


def _persp_vp(scene):
    from blackbyrd3d.ui.viewport import Viewport
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(900, 700)
    vp.camera.target = np.zeros(3)
    vp.camera.distance = 3000.0
    vp.camera.set_standard_view("perspective")
    vp.point_axis = None
    return vp


def _px(vp, world):
    scr = vp.camera.project(np.asarray([world], float),
                            vp.width(), vp.height())[0]
    return float(scr[0]), float(scr[1])


@pytest.mark.parametrize("offset", [(-600.0, 0.0), (0.0, -600.0),
                                    (600.0, 0.0), (0.0, 600.0)])
def test_ortho_from_a_raised_base_follows_the_cursor(offset):
    scene = Scene()
    vp = _persp_vp(scene)
    vp.set_point_mode(True)
    vp.ortho = True
    base = np.array([200.0, -300.0, 900.0])
    vp.snap_base = tuple(base)
    aim = base + np.array([offset[0], offset[1], 0.0])
    p = vp.world_point_at(*_px(vp, aim))
    assert p is not None
    assert p == pytest.approx(tuple(aim), abs=1.0)
