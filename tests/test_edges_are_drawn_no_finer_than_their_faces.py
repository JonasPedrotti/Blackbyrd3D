"""A curved edge is sampled by angle, so a bolt hole of four millimetres had
as many segments as a flange. Drawn, a solid's edges are no finer than its
faces are meshed; what they are kept as is not touched."""

import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import tessellate
from blackbyrd3d.core.tessellate import thinned_edges


def test_a_small_circle_keeps_its_ends_and_stays_joined():
    t = np.linspace(0, 2 * np.pi, 361)
    pts = np.c_[2 * np.cos(t), 2 * np.sin(t), np.zeros_like(t)]
    circle = np.stack([pts[:-1], pts[1:]], axis=1)
    line = np.array([[[10, 0, 0], [20, 0, 0]]], float)
    out = thinned_edges(np.concatenate([circle, line]),
                        np.r_[np.zeros(360, int), [1]], 0.5)
    assert 20 < len(out) < 40
    assert np.allclose(out[0, 0], (2, 0, 0))
    assert np.allclose(out[-2, 1], (2, 0, 0), atol=1e-9)
    assert np.allclose(out[:-2, 1], out[1:-1, 0])
    assert np.allclose(out[-1], line[0])


def test_a_solid_with_a_small_hole_draws_fewer_edge_segments():
    plate = g.make_box((0, 0, 0), 200, 200, 10)
    hole = g.make_cylinder((100, 100, -1), 2, 12)
    mesh = tessellate.tessellate(g.boolean_difference(plate, hole))
    drawn = mesh.drawn_edges()
    assert len(drawn) < len(mesh.local_edges) / 2
    lo, hi = drawn.reshape(-1, 3).min(axis=0), drawn.reshape(-1, 3).max(axis=0)
    assert np.allclose(lo, (0, 0, 0), atol=1e-3)
    assert np.allclose(hi, (200, 200, 10), atol=1e-3)
