"""MergeAllCoplanarFaces on a solid whose flat sliver carries an edge of no
length: OCCT's UnifySameDomain crashed the app merging it into its
neighbour."""
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS_Shape

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.coplanar import without_points_on_planes

DATA = Path(__file__).parent / "data" / "plane_face_with_degenerated_edge.brep"


def _solid():
    shape = TopoDS_Shape()
    BRepTools.Read_s(shape, str(DATA), BRep_Builder())
    return shape


def test_unify_same_domain_merges_instead_of_crashing():
    shape = _solid()
    out = g.unify_same_domain(shape)
    assert g.is_valid(out)
    assert len(g.faces_of(out)) < len(g.faces_of(shape))
    assert abs(g.volume(out) - g.volume(shape)) < 1e-3


def test_only_flat_faces_lose_their_points():
    shape = _solid()
    stripped = without_points_on_planes(shape)
    assert stripped is not shape
    assert g.is_valid(stripped)
    assert len(g.faces_of(stripped)) == len(g.faces_of(shape))
    clean = without_points_on_planes(stripped)
    assert clean is stripped
