"""A round face squashed flat keeps edges of no length in its outline, and
the kernel's merge crashed the whole program on them."""

import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
from OCP.BRepTools import BRepTools_ReShape
from OCP.Geom2d import Geom2d_Line
from OCP.gp import gp_Dir2d, gp_Pnt2d
from OCP.ShapeAnalysis import ShapeAnalysis_Surface
from OCP.TopAbs import TopAbs_Orientation

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ


def _with_dead_edge(face):
    """`face` with an edge of no length at one of its corners."""
    builder = BRep_Builder()
    wire = occ.to_wire(occ.TopoDS_Iterator(face).Value())
    corner = occ.TopExp.FirstVertex_s(
        occ.to_edge(occ.TopoDS_Iterator(wire).Value()))
    at = ShapeAnalysis_Surface(BRep_Tool.Surface_s(face)).ValueOfUV(
        BRep_Tool.Pnt_s(corner), 1e-6)
    dead = occ.TopoDS_Edge()
    builder.MakeEdge(dead)
    line = Geom2d_Line(gp_Pnt2d(at.X(), at.Y()), gp_Dir2d(1, 0))
    builder.UpdateEdge(dead, line, face, 1e-7)
    builder.Range(dead, 0.0, 1e-9)
    builder.Degenerated(dead, True)
    builder.Add(dead, corner.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
    builder.Add(dead, corner.Oriented(TopAbs_Orientation.TopAbs_REVERSED))
    outline = occ.TopoDS_Wire()
    builder.MakeWire(outline)
    edges = occ.TopoDS_Iterator(wire)
    while edges.More():
        builder.Add(outline, edges.Value())
        edges.Next()
    builder.Add(outline, dead)
    outline.Closed(True)
    reshape = BRepTools_ReShape()
    reshape.Replace(wire, outline)
    return reshape.Apply(face)


def _bar():
    bar = g.boolean_union(g.make_box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0),
                          g.make_box((10.0, 0.0, 0.0), 10.0, 10.0, 10.0))
    bar = BRepBuilderAPI_NurbsConvert(bar, True).Shape()
    face = next(f for f in g.faces_of(bar)
                if abs(g.flat_normal(f)[2]) > 0.9)
    reshape = BRepTools_ReShape()
    reshape.Replace(face, _with_dead_edge(face))
    return reshape.Apply(bar)


def test_a_flat_face_with_a_dead_edge_merges():
    bar = _bar()
    assert any(BRep_Tool.Degenerated_s(e) for e in g.edges_of(bar))
    merged = g.merge_coplanar_faces(bar)
    assert len(g.faces_of(merged)) == 6
    assert not any(BRep_Tool.Degenerated_s(e) for e in g.edges_of(merged))
    assert g.shape_kind(merged) == "solid" and g.is_valid(merged)
    assert g.volume(merged) == pytest.approx(2000.0, rel=1e-6)
