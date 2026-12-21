"""An edge ending partway along the straight side of a twisted face puts a
kink in that side when it moves. The face was fitted smoothly round the
kink, too far off it for any move over a few centimetres."""

import numpy as np
import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.gp import gp_Pnt
from OCP.TColgp import TColgp_Array2OfPnt

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ


def _walls_on_a_twisted_band():
    """Two walls in line, and below both one band leaning ever further."""
    corners = [[(0, 0, 0), (0, 0, 1)], [(4, 0.4, 0), (4, 0, 1)]]
    poles = TColgp_Array2OfPnt(1, 2, 1, 2)
    for i, side in enumerate(corners, start=1):
        for j, p in enumerate(side, start=1):
            poles.SetValue(i, j, gp_Pnt(*map(float, p)))
    ring = g.make_polyline([(0, 0, 0), (4, 0.4, 0), (4, 0, 1), (1.5, 0, 1),
                            (0, 0, 1), (0, 0, 0)])
    band = BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles),
                                   occ.to_wire(ring), True).Face()
    walls = [BRepBuilderAPI_MakeFace(occ.to_wire(g.make_polyline(
        [(a, 0, 1), (b, 0, 1), (b, 0, 3), (a, 0, 3), (a, 0, 1)])), True).Face()
        for a, b in ((0, 1.5), (1.5, 4))]
    return g.join_surfaces([band, *walls])


def _moved(shape, delta):
    edge = next(i for i, e in enumerate(g.edges_of(shape))
                if g.centroid(e) == pytest.approx((1.5, 0, 2), abs=1e-6))
    matrix = np.column_stack([np.eye(3), delta])
    return g.deform_parts(shape, [], [edge], [], matrix)


def _edge_tolerance(shape):
    return max(BRep_Tool.Tolerance_s(occ.to_edge(e))
               for e in g.edges_of(shape))


@pytest.mark.parametrize("delta", [(0, 0.5, 0), (0, -0.5, 0), (0.4, 0.4, 0),
                                   (0, 0, 0.3)])
def test_the_edge_moves_and_the_faces_meet_it(delta):
    shape = _walls_on_a_twisted_band()
    assert g.shape_kind(shape) == "surface" and len(g.faces_of(shape)) == 3
    out = _moved(shape, delta)
    assert g.is_valid(out) and g.shape_kind(out) == "surface"
    assert len(g.free_boundaries(out)) == 1
    assert _edge_tolerance(out) < 0.011
    assert any(g.centroid(e) == pytest.approx(np.add((1.5, 0, 2), delta),
                                              abs=1e-6)
               for e in g.edges_of(out))


def test_loose_corners_do_not_let_the_edges_go():
    shape = _walls_on_a_twisted_band()
    for corner in g.vertices_of(shape):
        BRep_Builder().UpdateVertex(occ.to_vertex(corner), 0.4)
    assert _edge_tolerance(_moved(shape, (0, 0.2, 0))) < 0.011
