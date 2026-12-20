"""Intersect of free-form surfaces gives curves of few control points, not
the polyline of every step the intersection walked, and they still lie on
both surfaces within the tolerance."""

import pytest

from blackbyrd3d.core import geometry as g, occ
from blackbyrd3d.core.tolerance import tol
from OCP.GeomAbs import GeomAbs_CurveType


def _poles(edge) -> int:
    ad = occ.edge_adaptor(edge)
    if ad.GetType() == GeomAbs_CurveType.GeomAbs_Line:
        return 2
    return ad.BSpline().NbPoles()


def _check(a, b, most):
    (curve,) = g.intersect_shapes(a, b)
    (edge,) = g.edges_of(curve)
    assert _poles(edge) <= most
    pts = g.sample_curve(edge, 40)
    for shape in (a, b):
        assert max(g.distance_point_to_shape(shape, p) for p in pts) \
            <= tol()
    return edge


def test_a_curved_intersection_has_few_control_points():
    twisted = g.corner_surface([(0, 1, 0), (4, -1, 0), (4, 1, 10), (0, -1, 10)])
    slanted = g.corner_surface([(-1, -3, 3), (6, -3, 7), (6, 3, 7), (-1, 3, 3)])
    _check(twisted, slanted, most=12)


def test_a_straight_intersection_is_a_line():
    twisted = g.corner_surface(
        [(0, 0.03, 0), (4, -0.03, 0), (4, 0.03, 20), (0, -0.03, 20)])
    wall = g.corner_surface([(1, -1, -1), (1, 1, -1), (1, 1, 21), (1, -1, 21)])
    edge = _check(twisted, wall, most=2)
    assert g.curve_length(edge) == pytest.approx(20, abs=0.01)
