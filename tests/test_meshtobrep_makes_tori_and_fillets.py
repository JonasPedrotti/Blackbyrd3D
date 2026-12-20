"""`meshtobrep` gives fillets their exact faces back, tori among them.

Every facet normal of a surface turned round an axis meets the axis, which
finds a torus's axis; its tube follows from a circle across it. Fillets run
tangent into their neighbours, so the facets of a fillet, the face it
rounds and the corner where fillets meet all fall into one region. That
region is taken apart from seeds of similar facets, each grown while the
facets fit, with any frayed edge peeled off where two shapes meet tangent.

The meshes here come straight from the kernel's triangulation, as a CAD
program writes an STL, with every node on the exact surface.
"""

from collections import Counter

import numpy as np
import pytest
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_Orientation
from OCP.TopLoc import TopLoc_Location

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.mesh import MeshShape, solid_from_mesh
from blackbyrd3d.core.occ import BRepAdaptor_Curve, BRepAdaptor_Surface

box, cylinder, union = g.make_box, g.make_cylinder, g.boolean_union


def _cad_mesh(shape):
    BRepMesh_IncrementalMesh(shape, 0.05, False, 0.2, True)
    points, triangles = [], []
    for face in g.faces_of(shape):
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        move = loc.Transformation()
        base = len(points)
        for i in range(1, tri.NbNodes() + 1):
            p = tri.Node(i).Transformed(move)
            points.append((p.X(), p.Y(), p.Z()))
        flip = face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
        for i in range(1, tri.NbTriangles() + 1):
            a, b, c = (base + k - 1 for k in tri.Triangle(i).Get())
            triangles.append((a, c, b) if flip else (a, b, c))
    return MeshShape(np.array(points), np.array(triangles))


def _kinds(shape):
    return Counter(str(BRepAdaptor_Surface(f).GetType()).split("_")[-1]
                   for f in g.faces_of(shape))


def _rebuilt(exact):
    shape, _display = solid_from_mesh(_cad_mesh(exact))
    assert g.is_valid(shape)
    assert g.volume(shape) == pytest.approx(g.volume(exact), rel=1e-6)
    return shape


def _flat_edges_at(shape, z):
    out = []
    for e in g.edges_of(shape):
        c = BRepAdaptor_Curve(e)
        ends = (c.Value(c.FirstParameter()), c.Value(c.LastParameter()))
        if all(abs(p.Z() - z) < 1e-6 for p in ends):
            out.append(e)
    return out


def test_a_torus():
    shape = _rebuilt(g.make_torus((0, 0, 0), 30, 8))
    assert _kinds(shape) == {"Torus": 1}


def test_half_a_ring_on_a_plate():
    plate = box((0, 0, 0), 80, 80, 5)
    ring = g.boolean_difference(g.make_torus((40, 40, 5), 25, 6),
                                box((0, 0, -10), 80, 80, 15))
    assert _kinds(_rebuilt(union(plate, ring))) == {"Plane": 7, "Torus": 1}


def test_a_boss_filleted_into_its_plate():
    boss = union(box((0, 0, 0), 40, 40, 8), cylinder((20, 20, 8), 6, 12))
    circles = [e for e in _flat_edges_at(boss, 8)
               if str(BRepAdaptor_Curve(e).GetType()).endswith("Circle")]
    shape = _rebuilt(g.fillet_edges(boss, 2.0, edges=circles))
    assert _kinds(shape) == {"Plane": 7, "Torus": 1, "Cylinder": 1}


def test_a_box_filleted_all_round():
    shape = _rebuilt(g.fillet_edges(box((0, 0, 0), 40, 30, 10), 2.0))
    assert _kinds(shape) == {"Plane": 6, "Cylinder": 12, "Sphere": 8}


def test_a_rounded_plate_with_its_top_edge_filleted():
    plate = union(box((0, 6, 0), 60, 28, 8), box((6, 0, 0), 48, 40, 8))
    for x in (6, 54):
        for y in (6, 34):
            plate = union(plate, cylinder((x, y, 0), 6, 8))
    plate = g.unify_same_domain(plate)
    shape = _rebuilt(g.fillet_edges(plate, 2.0,
                                    edges=_flat_edges_at(plate, 8)))
    assert _kinds(shape) == {"Plane": 6, "Cylinder": 8, "Torus": 4}


def _from_stl(exact):
    """As _rebuilt, from corners rounded to the floats an STL stores."""
    mesh = _cad_mesh(exact)
    stl = MeshShape(np.asarray(mesh.vertices, np.float32).astype(float),
                    mesh.triangles)
    shape, _display = solid_from_mesh(stl)
    assert g.is_valid(shape)
    assert g.volume(shape) == pytest.approx(g.volume(exact), rel=1e-6)
    return shape


def test_corners_rounded_twice_the_edge_fillet():
    """A corner of radius 2 under an edge fillet of 1 is a torus whose
    tube reaches its axis; only its outer side is used, and that is kept."""
    plate = union(box((0, 2, 0), 19, 16, 5), box((2, 0, 0), 15, 20, 5))
    for x in (2, 17):
        for y in (2, 18):
            plate = union(plate, cylinder((x, y, 0), 2, 5))
    plate = g.unify_same_domain(plate)
    shape = _from_stl(g.fillet_edges(plate, 1.0,
                                     edges=_flat_edges_at(plate, 5)))
    assert _kinds(shape) == {"Plane": 6, "Cylinder": 8, "Torus": 4}


def test_a_fillet_running_tangent_into_a_wall():
    """The fillet ends on a block's face where it is tangent to the side
    below it, and that face comes to a point with no angle at all."""
    rounding = g.boolean_difference(box((18, 6.5, 4), 2, 56, 2),
                                    cylinder((18, 6.5, 4), 1, 56, (0, 1, 0)))
    plate = g.boolean_difference(box((0, 0, 0), 19, 62, 5), rounding)
    part = union(plate, box((0, 0, 0), 19, 6.5, 13))
    assert _kinds(_from_stl(part))["Cylinder"] == 1


def _ends(edge):
    curve = BRepAdaptor_Curve(edge)
    return [curve.Value(curve.FirstParameter()),
            curve.Value(curve.LastParameter())]


def test_a_fillet_cut_off_by_a_slanted_face():
    """The fillet ends on a plane at a slant to its axis: the edge there
    is the ellipse where the two meet, shared by both faces."""
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    block = box((0, 0, 0), 30, 20, 10)
    back = [e for e in _flat_edges_at(block, 10)
            if all(abs(p.Y() - 20) < 1e-6 for p in _ends(e))]
    block = g.fillet_edges(block, 3.0, edges=back)
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)), 0.5)
    tilt = gp_Trsf()
    tilt.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0.3)
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(6, 0, 0))
    cutter = BRepBuilderAPI_Transform(box((-20, -5, -5), 20, 40, 40),
                                      shift.Multiplied(tilt).Multiplied(turn),
                                      True).Shape()
    shape = _from_stl(g.boolean_difference(block, cutter))
    assert _kinds(shape) == {"Plane": 7, "Cylinder": 1}


def test_an_opening_with_its_fillets_meeting_in_mitres():
    """Four fillets round the inside of an opening meet at its corners
    along a mitre, each cut off by the next."""
    plate = g.boolean_difference(box((0, 0, 0), 30, 40, 5),
                                 box((8, 8, -1), 14, 24, 7))
    inner = [e for e in _flat_edges_at(plate, 5)
             if all(7.9 < c < 32.1 for p in _ends(e)[:1]
                    for c in (p.X(), p.Y()))]
    shape = _from_stl(g.fillet_edges(plate, 1.0, edges=inner))
    assert _kinds(shape) == {"Plane": 10, "Cylinder": 4}
