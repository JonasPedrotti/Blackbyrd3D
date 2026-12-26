"""Direction arrows stand the same distance apart on the screen on every
curve: a seam of a few millimetres shows one in its middle, a long one
shows many."""

import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.ui.viewport import ARROW_GAP_PX, arrows_that_fit


class _Eye:
    """A view that draws one world unit as `scale` pixels."""

    def __init__(self, scale):
        self.scale = scale

    def project(self, pts, width, height):
        pts = np.asarray(pts, float)
        return np.column_stack([pts[:, 0] * self.scale,
                                pts[:, 1] * self.scale, pts[:, 2]])


def _along(length, n=12):
    step = length / (n + 1)
    return np.column_stack([np.linspace(step, length - step, n),
                            np.zeros(n), np.zeros(n)])


def test_a_short_curve_gets_one_arrow():
    assert arrows_that_fit(_along(2), _Eye(10), 800, 600, ARROW_GAP_PX) == 1


def test_twice_as_long_gets_about_twice_as_many():
    short = arrows_that_fit(_along(60), _Eye(10), 800, 600, ARROW_GAP_PX)
    long = arrows_that_fit(_along(120), _Eye(10), 800, 600, ARROW_GAP_PX)
    assert short > 12 / 4 and abs(long - 2 * short) <= 2


def test_in_between_they_stand_evenly_and_far_enough_apart():
    fit = arrows_that_fit(_along(20), _Eye(10), 800, 600, ARROW_GAP_PX)
    assert fit > 1
    line = g.make_line((0, 0, 0), (20, 0, 0))
    xs = [p[0] for p, _ in g.direction_arrows(line, fit)]
    steps = np.diff(xs)
    assert np.allclose(steps, steps[0])
    assert steps[0] * 10 >= ARROW_GAP_PX


def test_one_arrow_stands_in_the_middle():
    line = g.make_line((0, 0, 0), (20, 0, 0))
    (p, _), = g.direction_arrows(line, 1)
    assert abs(p[0] - 10) < 1e-6
