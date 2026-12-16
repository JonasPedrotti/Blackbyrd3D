"""MergeAllCoplanarFaces on a solid from Rhino: its flat faces are NURBS
surfaces, not planes, and the seam between two of them has to go as well."""

from __future__ import annotations

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ
from blackbyrd3d.core.coplanar import on_common_planes


def _nurbs(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def _bar():
    return g.boolean_union(g.make_box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0),
                           g.make_box((10.0, 0.0, 0.0), 10.0, 10.0, 10.0))


def _valid(shape):
    from OCP.BRepCheck import BRepCheck_Analyzer
    return BRepCheck_Analyzer(shape).IsValid()


def _assert_bar(shape):
    assert len(g.faces_of(shape)) == 6
    assert occ.map_shapes(shape, occ.EDGE).Extent() == 12
    assert g.shape_kind(shape) == "solid"
    assert _valid(shape)
    assert g.volume(shape) == pytest.approx(2000.0, rel=1e-6)


def test_flat_nurbs_neighbours_merge():
    bar = _nurbs(_bar())
    assert len(g.faces_of(bar)) == 10
    _assert_bar(g.merge_coplanar_faces(bar))


def test_they_merge_far_from_the_origin():
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf, gp_Vec
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(6.8e8, 5.1e9, 1.4e6))
    far = BRepBuilderAPI_Transform(_nurbs(_bar()), trsf, True).Shape()
    merged = g.merge_coplanar_faces(far)
    assert len(g.faces_of(merged)) == 6
    assert _valid(merged)


def test_they_merge_in_a_shape_that_was_moved_and_turned():
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location
    turn, shift = gp_Trsf(), gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(1, 2, 3), gp_Dir(1, 1, 0)), 0.7)
    shift.SetTranslation(gp_Vec(30, -20, 5))
    moved = _nurbs(_bar()).Moved(TopLoc_Location(shift.Multiplied(turn)))
    merged = g.merge_coplanar_faces(moved)
    _assert_bar(merged)
    for a, b in zip(g.bbox(merged), g.bbox(moved)):
        assert a == pytest.approx(b, abs=1e-3)


def test_a_hole_across_the_seam_stays():
    drilled = g.boolean_difference(
        _bar(), g.make_cylinder((10.0, 5.0, -1.0), 2.0, 12.0))
    merged = g.merge_coplanar_faces(_nurbs(drilled))
    assert _valid(merged)
    assert g.volume(merged) == pytest.approx(g.volume(drilled), rel=1e-5)
    flat = [f for f in g.faces_of(merged) if g.flat_normal(f) is not None]
    assert len(flat) == 6


def test_nothing_to_merge_is_left_alone():
    for shape in (g.make_box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0),
                  g.make_sphere((0.0, 0.0, 0.0), 5.0)):
        nurbs = _nurbs(shape)
        assert on_common_planes(nurbs) is nurbs
