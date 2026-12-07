"""A view saved in a Rhino file comes in the right way up.

Our views keep world Z up and cannot roll. Rhino leaves a Perspective
turned to look down a little past the vertical, its up vector pointing
back over the pole; read from its direction alone it came in turned half
round. Looking straight up, the up vector was read as if looking down.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from blackbyrd3d.fileio.rhino import camera_angles
from blackbyrd3d.ui.camera import Camera


def _screen_up(direction, up):
    azimuth, elevation = camera_angles(direction, up)
    camera = Camera()
    camera.azimuth, camera.elevation = azimuth, elevation
    return camera.view_matrix()[1, :3]


def test_a_perspective_just_past_looking_down_keeps_its_up():
    # as Rhino saved it: looking down, leaning toward -y, up still +y
    screen_up = _screen_up((0.0005, -0.0105, -0.99995),
                           (-0.047, 0.9988, -0.0105))
    assert screen_up[1] > 0.99


def test_straight_down_puts_rhinos_up_at_the_top():
    assert _screen_up((0, 0, -1), (1, 0, 0))[0] == pytest.approx(1.0)


def test_straight_up_puts_rhinos_up_at_the_top():
    assert _screen_up((0, 0, 1), (0, 1, 0))[1] == pytest.approx(1.0)


def test_an_ordinary_view_looks_where_it_looked():
    d = np.array([-1.0, 1.0, -1.0]) / math.sqrt(3)
    azimuth, elevation = camera_angles(d, (0, 0, 1))
    assert azimuth == pytest.approx(math.atan2(-d[1], -d[0]))
    assert elevation == pytest.approx(math.asin(-d[2]))
