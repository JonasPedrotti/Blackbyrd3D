"""An edge can sit under a location that its curve undoes with one of its
own, as in some imported solids. The curve was read under the first alone,
off the edge's corners, and neither of those corners would move."""

import pytest
from OCP.BRep import BRep_Builder
from OCP.gp import gp_Trsf, gp_Vec
from OCP.TopLoc import TopLoc_Location

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ


def test_a_curve_is_read_where_its_edge_is():
    edge = occ.to_edge(g.edges_of(g.make_line((0, 0, 2), (4, 0, 2)))[0])
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(0, 0, 5))
    up = TopLoc_Location(trsf)
    BRep_Builder().UpdateEdge(edge, occ.edge_adaptor(edge).Curve().Curve(),
                              up.Inverted(), 1e-7)
    edge = occ.to_edge(edge.Located(up))
    assert g.centroid(edge) == pytest.approx((2, 0, 2))
    curve = g._bspline_of_edge(edge)
    assert curve.StartPoint().Coord() == pytest.approx((0, 0, 2))
    assert curve.EndPoint().Coord() == pytest.approx((4, 0, 2))


def test_a_moved_curve_is_read_where_it_went():
    edge = g.translate(g.make_line((0, 0, 0), (4, 0, 0)), (1, 2, 3))
    curve = g._bspline_of_edge(occ.to_edge(g.edges_of(edge)[0]))
    assert curve.StartPoint().Coord() == pytest.approx((1, 2, 3))
    assert curve.EndPoint().Coord() == pytest.approx((5, 2, 3))


def test_a_moved_polyline_with_an_arc_rounds_as_before():
    curve = g.join_curves([
        g.make_polyline([(0, 0, 0), (10, 0, 0)]),
        g.make_arc_3pt((10, 0, 0), (14, 5, 0), (10, 10, 0)),
        g.make_polyline([(10, 10, 0), (0, 10, 0)])])
    still = g.fillet_corners(curve, 1.0)
    moved = g.fillet_corners(g.translate(curve, (100, 50, 7)), 1.0)
    assert g.curve_length(moved) == pytest.approx(g.curve_length(still))
    assert g.bbox(moved)[0] == pytest.approx((100, 50, 7), abs=1e-3)
