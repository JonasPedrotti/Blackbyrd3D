"""A start,end fillet changes its radius at an even rate along the edge.

The kernel's own two-radius blend ran an S between the radii, so on a
straight box edge the fillet's borders came out as S curves instead of
the straight lines a linearly growing radius makes.
"""
import numpy as np

from blackbyrd3d.core import geometry as g


def test_the_borders_of_a_start_end_fillet_are_straight():
    box = g.make_box((0, 0, 0), 40, 20, 20)
    edge = next(e for e in g.edges_of(box)
                if abs(g.curve_length(e) - 40) < 1e-6)
    out = g.fillet_edges(box, (1.0, 8.0), edges=[edge])
    worst = 0.0
    for e in g.edges_of(out):
        pts = np.asarray(g.sample_curve(e, 41), float)
        if np.ptp(pts[:, 0]) < 39:
            continue
        a, b = pts[0], pts[-1]
        off = np.linalg.norm(np.cross(pts - a, b - a), axis=1)
        worst = max(worst, float(off.max() / np.linalg.norm(b - a)))
    assert worst < 0.01
