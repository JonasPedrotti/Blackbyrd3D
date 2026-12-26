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


def test_a_named_angle_wins_over_the_nearest():
    u, v, free = angle_step_point(0, 0, 10, 9, 45.0, 0.0)
    assert (u, v, free) == (10, 0, (True, False))


def test_step_is_chosen_where_it_is_drawn():
    from blackbyrd3d.ui.viewport import step_on_screen
    # +X drawn flat to the right, the diagonal steeply down: a cursor a
    # little below the right goes along X
    tips = [(110, 101), (103, 110), (100, 110), None]
    assert step_on_screen((100, 100), tips, (200, 120)) == 0
    assert step_on_screen((100, 100), tips, (100, 100)) is None
