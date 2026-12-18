"""A trim on the side of its surface whose poles turn back a hair at its
start. Rhino calls a trim iso only when it is straight, so it marked such
a solid's brep invalid and the solid went to Rhino as a mesh."""

from __future__ import annotations

from OCP.Geom2d import Geom2d_BSplineCurve
from OCP.gp import gp_Pnt2d
from OCP.TColgp import TColgp_Array1OfPnt2d
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

from blackbyrd3d.fileio import rhino_brep

_BOUNDS = (-10.0, 100.0, 0.0, 50.0)


def _trim(xs):
    poles = TColgp_Array1OfPnt2d(1, len(xs))
    for i, x in enumerate(xs):
        poles.SetValue(i + 1, gp_Pnt2d(x, 0.0))
    knots = TColStd_Array1OfReal(1, 2)
    knots.SetValue(1, 0.0)
    knots.SetValue(2, 1.0)
    mults = TColStd_Array1OfInteger(1, 2)
    mults.SetValue(1, len(xs))
    mults.SetValue(2, len(xs))
    return Geom2d_BSplineCurve(poles, knots, mults, len(xs) - 1)


def test_a_straight_trim_on_the_side_is_iso():
    assert rhino_brep._iso(_trim([0.0, 20.0, 50.0, 90.0]), _BOUNDS) \
        == rhino_brep._S_ISO


def test_a_trim_that_turns_back_is_not():
    assert rhino_brep._iso(_trim([0.0, -0.001, 50.0, 90.0]), _BOUNDS) \
        == rhino_brep._NOT_ISO
