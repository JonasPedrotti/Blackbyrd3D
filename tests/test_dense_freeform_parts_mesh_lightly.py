"""Parts with dense freeform faces, as a robot maker's STEP brings them,
are meshed and drawn without slivers or a felt of isocurves: few
triangles where the eye cannot tell, at most a handful of isocurves each
way, and the same curves where the face is as the kernel says."""

import numpy as np
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import tessellate


def _dense_patch(n=60):
    """A gently waved B-spline face with `n` knots each way."""
    from OCP.Geom import Geom_BSplineSurface
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Pnt
    poles = TColgp_Array2OfPnt(1, n + 2, 1, n + 2)
    for i in range(1, n + 3):
        for j in range(1, n + 3):
            poles.SetValue(i, j, gp_Pnt(i * 2.0, j * 2.0,
                                        np.sin(i * 0.3) * np.cos(j * 0.2)))
    knots = TColStd_Array1OfReal(1, n)
    mults = TColStd_Array1OfInteger(1, n)
    for k in range(1, n + 1):
        knots.SetValue(k, (k - 1) / (n - 1))
        mults.SetValue(k, 4 if k in (1, n) else 1)
    surf = Geom_BSplineSurface(poles, knots, knots, mults, mults, 3, 3)
    return BRepBuilderAPI_MakeFace(surf, 1e-6).Face()


def test_a_dense_face_is_drawn_with_few_isocurves():
    face = _dense_patch()
    tessellate.tessellate(face)
    lines = tessellate._face_isocurves(face)
    assert 2 <= len(lines) <= 2 * tessellate._ISO_MOST


def test_isocurves_stop_where_the_kernel_says_the_face_ends():
    box = g.make_box((0, 0, 0), 40, 40, 40)
    hole = g.make_cylinder((20, 20, -1), 8, 42, (0, 0, 1))
    part = g.boolean_difference(box, hole)
    tessellate.tessellate(part)
    from blackbyrd3d.core.occ import (BRepAdaptor_Surface,
                                      BRepTopAdaptor_FClass2d, TopAbs_State,
                                      gp_Pnt2d)
    for face in g.faces_of(part):
        surf = BRepAdaptor_Surface(face)
        u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
        v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
        rng = np.random.default_rng(3)
        uv = np.column_stack([rng.uniform(u0, u1, 400),
                              rng.uniform(v0, v1, 400)])
        ours = tessellate._inside_mesh(face, uv)
        assert ours is not None
        kernel = BRepTopAdaptor_FClass2d(face, 1e-9)
        theirs = np.array([kernel.Perform(gp_Pnt2d(u, v))
                           == TopAbs_State.TopAbs_IN for u, v in uv])
        assert np.mean(ours == theirs) > 0.98


def test_a_tiny_rounding_on_a_big_part_takes_few_triangles():
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
    from OCP.BRepTools import BRepTools
    plate = g.make_box((0, 0, 0), 400, 400, 20)
    fillet = BRepFilletAPI_MakeFillet(plate)
    for edge in g.edges_of(plate):
        fillet.Add(0.3, edge)
    rounded = fillet.Shape()
    fine = tessellate.MIN_SIZE
    try:
        tessellate.MIN_SIZE = 1e-9
        BRepTools.Clean_s(rounded)
        before = len(tessellate.tessellate(rounded).triangles)
    finally:
        tessellate.MIN_SIZE = fine
    BRepTools.Clean_s(rounded)
    after = len(tessellate.tessellate(rounded).triangles)
    assert after < before / 2
