"""Moving or turning a curve puts its geometry under a new location rather
than copying it: copying was most of moving a floor plan of sixteen
thousand curves."""

import numpy as np

from blackbyrd3d.core import geometry as g


def test_a_moved_curve_keeps_its_geometry_and_lands_where_it_was_sent():
    line = g.make_line((0, 0, 0), (100, 0, 0))
    moved = g.translate(line, (5, 7, 0))
    lo, hi = g.bbox(moved)
    assert np.allclose(lo[:2], (5, 7), atol=1e-6)
    assert np.allclose(hi[:2], (105, 7), atol=1e-6)
    assert moved.IsPartner(line)
