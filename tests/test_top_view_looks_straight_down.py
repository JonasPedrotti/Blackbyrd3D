"""Top looks straight down, so things at different heights stack up.

A plan from a 3dm has its annotation at one height and the building at
another. Top used to lean a tenth of a degree off vertical, and F1 slid a
level mark 2.4 units off the line it sits on 1392 units below.
"""

import math

import numpy as np
import pytest

from blackbyrd3d.core.layout import DetailView, detail_view_name
from blackbyrd3d.ui.camera import STANDARD_VIEWS, Camera
from blackbyrd3d.ui.layout_view import LayoutView, detail_direction


def _screen(proj, view, p):
    clip = proj @ view @ np.array([*p, 1.0])
    return clip[:2] / clip[3]


@pytest.mark.parametrize("name", ["top", "bottom"])
def test_the_named_view_is_a_pole(name):
    assert abs(STANDARD_VIEWS[name][1]) == pytest.approx(math.pi / 2)


def test_f1_stacks_points_at_different_heights():
    cam = Camera()
    cam.target = np.array([0.0, 0.0, 700.0])
    cam.distance = 50.0
    cam.set_standard_view("top")
    proj, view = cam.proj_matrix(800, 600), cam.view_matrix()
    low = _screen(proj, view, (10.0, 5.0, 0.0))
    high = _screen(proj, view, (10.0, 5.0, 1392.41))
    assert high == pytest.approx(low, abs=1e-9)


def test_top_keeps_x_right_and_y_up():
    cam = Camera()
    cam.set_standard_view("top")
    right, up = cam.right_up()
    assert right == pytest.approx([1, 0, 0], abs=1e-9)
    assert up == pytest.approx([0, 1, 0], abs=1e-9)


def test_a_detail_saved_leaning_draws_straight_down():
    det = DetailView(w=100, h=80, azimuth=-math.pi / 2,
                     elevation=math.radians(89.9), target=[0, 0, 700],
                     scale_denom=1.0)
    d, _right, _up = detail_direction(det)
    assert d == pytest.approx([0, 0, 1], abs=1e-12)
    proj, view = LayoutView.detail_matrices(None, det, det.w, det.h)
    low = _screen(proj, view, (10.0, 5.0, 0.0))
    high = _screen(proj, view, (10.0, 5.0, 1392.41))
    assert high == pytest.approx(low, abs=1e-9)
    assert detail_view_name(det) == "Top"
