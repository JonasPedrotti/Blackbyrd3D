"""Three points give the frame a robot takes its user frame from: the
origin, a point along x, a point on the plus y side. Points in the model
read in that frame as the robot reads them."""

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import toolpath


def test_three_points_give_the_frame():
    o, x, y, z = toolpath.frame_from((10, 10, 0), (50, 10, 0), (20, 40, 0))
    assert o == pytest.approx((10, 10, 0))
    assert (x, y, z) == (pytest.approx((1, 0, 0)), pytest.approx((0, 1, 0)),
                         pytest.approx((0, 0, 1)))


def test_the_third_point_need_not_be_square():
    _o, x, y, z = toolpath.frame_from((0, 0, 0), (0, 30, 0), (-5, 2, 0))
    assert x == pytest.approx((0, 1, 0))
    assert y == pytest.approx((-1, 0, 0))
    assert z == pytest.approx((0, 0, 1))


def test_a_point_reads_in_the_frame():
    frame = toolpath.frame_from((10, 10, 5), (10, 50, 5), (0, 10, 5))
    assert toolpath.in_frame(frame, (10, 20, 8))[0] == pytest.approx(
        (10, 0, 3))


def test_three_points_on_one_line_make_no_frame():
    with pytest.raises(g.GeometryError):
        toolpath.frame_from((0, 0, 0), (10, 0, 0), (20, 0, 0))
