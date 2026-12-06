import pytest

from blackbyrd3d.ui.viewport import angle_step_point


def test_shift_takes_the_diagonal():
    u, v, free = angle_step_point(0, 0, 10, 9, 45.0)
    assert u == pytest.approx(9.5) and v == pytest.approx(9.5)
    assert free == (False, False)


def test_shift_still_takes_the_axis_near_it():
    assert angle_step_point(1, 1, 11, 3, 45.0) == (11, 1, (True, False))
    assert angle_step_point(1, 1, 2, -9, 45.0) == (1, -9, (False, True))


def test_ortho_keeps_right_angles():
    assert angle_step_point(0, 0, 10, 9, 90.0) == (10, 0, (True, False))
