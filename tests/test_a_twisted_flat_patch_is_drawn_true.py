"""A large patch twisted a few centimetres out of flat is drawn within the
tolerance of where it lies, not as two triangles that stray from it."""

import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.gp import gp_Pnt
from OCP.TColgp import TColgp_Array2OfPnt

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.tessellate import tessellate
from blackbyrd3d.core.tolerance import tol


def _twisted_patch(twist=0.034):
    poles = TColgp_Array2OfPnt(1, 2, 1, 2)
    poles.SetValue(1, 1, gp_Pnt(0, twist, 0))
    poles.SetValue(2, 1, gp_Pnt(4.3, -twist, 0))
    poles.SetValue(1, 2, gp_Pnt(0, -twist, 19.3))
    poles.SetValue(2, 2, gp_Pnt(4.3, twist, 19.3))
    return BRepBuilderAPI_MakeFace(
        Geom_BezierSurface(poles), 1e-7).Face()


def _worst_stray(shape, mesh):
    v = np.asarray(mesh.local, np.float64) + np.asarray(mesh.origin)
    t = v[np.asarray(mesh.triangles)]
    probes = np.concatenate([t.mean(1), (t[:, 0] + t[:, 1]) / 2,
                             (t[:, 1] + t[:, 2]) / 2, (t[:, 0] + t[:, 2]) / 2])
    return max(g.distance_point_to_shape(shape, tuple(p)) for p in probes)


def test_a_twisted_patch_is_drawn_within_the_tolerance():
    patch = _twisted_patch()
    mesh = tessellate(patch)
    assert _worst_stray(patch, mesh) <= tol() * 1.5
    assert len(mesh.triangles) < 400, "and still cheap to draw"


def test_a_flat_patch_keeps_its_two_triangles():
    mesh = tessellate(_twisted_patch(twist=0.0))
    assert len(mesh.triangles) == 2
