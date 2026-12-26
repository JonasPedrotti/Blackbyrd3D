"""Flat faces a hair out of line merged only on solids without a curved face:
with one, the kernel's own merge ran, which wants the planes exact."""

import math

import pytest

from blackbyrd3d.core import geometry as g


def _slab(turn=0.0, shift=0.0):
    """A slab with one side in two pieces, the second turned by `turn` or
    leaning out by `shift`, and a round hole through it."""
    out = 10 * math.sin(turn) + shift
    corners = [(0, 0), (10, 0), (20, -out), (20, 10), (0, 10)]
    ring = [(x, y, 0.0) for x, y in corners]
    slab = g.extrude(g.make_polyline(ring + ring[:1]), (0, 0, 1), 5, cap=True)
    drill = g.extrude(g.make_circle((10, 5, -1), 2), (0, 0, 1), 7, cap=True)
    return g.boolean_difference(slab, drill)


@pytest.mark.parametrize("turn, shift", [(0, 0), (4e-10, 0), (1e-7, 0),
                                         (0, 5e-4)])
def test_the_split_side_becomes_one(turn, shift):
    solid = _slab(turn, shift)
    merged = g.merge_coplanar_faces(solid)
    assert len(g.faces_of(merged)) == 7
    assert g.shape_kind(merged) == "solid" and g.is_valid(merged)
    assert g.volume(merged) == pytest.approx(g.volume(solid), rel=1e-4)


def test_a_real_bend_stays():
    solid = _slab(math.radians(5))
    assert len(g.faces_of(g.merge_coplanar_faces(solid))) == 8
