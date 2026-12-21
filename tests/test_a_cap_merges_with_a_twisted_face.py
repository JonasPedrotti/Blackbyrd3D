"""A cap over a notch in a slightly twisted face stayed a face of its own:
the big face has no plane, so nothing was coplanar with it."""

import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.gp import gp_Pnt
from OCP.TColgp import TColgp_Array2OfPnt

from blackbyrd3d.core import geometry as g

TWIST = 0.05


def _twisted_with_cap(lift=0.0, turned=False):
    """A 10 x 10 face twisted by TWIST, its far edge closed by a flat
    triangle whose tip is `lift` off the face's surface."""
    poles = TColgp_Array2OfPnt(1, 2, 1, 2)
    for i in range(2):
        for j in range(2):
            poles.SetValue(i + 1, j + 1,
                           gp_Pnt(10 * i, 10 * j, TWIST * i * j))
    big = BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles),
                                  0, 1, 0, 0.95, 1e-7).Face()
    ring = [(0, 9.5, 0), (10, 9.5, 0.95 * TWIST), (0, 10, lift)]
    cap = BRepBuilderAPI_MakeFace(
        g.make_polyline(ring + ring[:1]), True).Face()
    shell = g.join_surfaces([big, cap])
    return shell.Reversed() if turned else shell


@pytest.mark.parametrize("turned", [False, True])
def test_the_cap_becomes_part_of_the_face(turned):
    shell = _twisted_with_cap(turned=turned)
    assert len(g.faces_of(shell)) == 2
    merged = g.merge_coplanar_faces(shell)
    assert len(g.faces_of(merged)) == 1
    assert g.is_valid(merged)
    assert g.surface_area(merged) == pytest.approx(97.5, rel=1e-4)


def test_a_cap_off_the_face_stays():
    shell = _twisted_with_cap(lift=0.05)
    assert len(g.faces_of(g.merge_coplanar_faces(shell))) == 2
