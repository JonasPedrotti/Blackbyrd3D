"""`meshtobrep` gives countersinks, chamfers, drill points and domes their
exact cones and spheres back.

Facets whose normals all make one angle with an axis, and whose corners
move away from it evenly, are a cone; facets whose corners all lie at one
distance from a centre are a sphere. Both are rebuilt as one exact face
like the cylinders, ending on circles square to their axis, or at a cone's
tip or a sphere's pole.
"""

from collections import Counter

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.mesh import mesh_from_brep, solid_from_mesh
from blackbyrd3d.core.occ import BRepAdaptor_Surface

box, cylinder, cone = g.make_box, g.make_cylinder, g.make_cone
sphere, union, minus = g.make_sphere, g.boolean_union, g.boolean_difference


def _kinds(shape):
    return Counter(str(BRepAdaptor_Surface(f).GetType()).split("_")[-1]
                   for f in g.faces_of(shape))


def _converted(exact):
    shape, _display = solid_from_mesh(mesh_from_brep(exact))
    assert g.is_valid(shape)
    assert g.volume(shape) == pytest.approx(g.volume(exact), rel=1e-6)
    return shape


def _plate():
    return box((0, 0, 0), 40, 40, 10)


def test_a_countersink_is_a_cone_over_a_cylinder():
    part = minus(minus(_plate(), cylinder((20, 20, -1), 3, 12)),
                 cone((20, 20, 6), 3, 8, 5))
    assert _kinds(_converted(part)) == {"Plane": 6, "Cone": 1,
                                        "Cylinder": 1}


def test_a_chamfered_boss():
    part = union(_plate(), union(cylinder((20, 20, 10), 8, 6),
                                 cone((20, 20, 16), 8, 6, 2)))
    assert _kinds(_converted(part)) == {"Plane": 7, "Cylinder": 1,
                                        "Cone": 1}


def test_a_drilled_hole_ends_in_a_cone_to_its_tip():
    depth = 3 * 0.6
    part = minus(minus(_plate(), cylinder((20, 20, 4), 3, 7)),
                 cone((20, 20, 4 - depth), 0, 3, depth))
    assert _kinds(_converted(part))["Cone"] == 1


def test_a_cone_and_a_frustum():
    assert _kinds(_converted(cone((0, 0, 0), 10, 0, 15))) == {"Plane": 1,
                                                              "Cone": 1}
    assert _kinds(_converted(cone((0, 0, 0), 10, 4, 15))) == {"Plane": 2,
                                                              "Cone": 1}


def test_a_dome_and_a_hemisphere():
    dome = union(_plate(), minus(sphere((20, 20, 0), 15),
                                 box((0, 0, -20), 40, 40, 30)))
    assert _kinds(_converted(dome)) == {"Plane": 6, "Sphere": 1}
    half = union(_plate(), minus(sphere((20, 20, 10), 8), _plate()))
    shape = _converted(half)
    assert _kinds(shape) == {"Plane": 6, "Sphere": 1}
    radius = [BRepAdaptor_Surface(f).Sphere().Radius()
              for f in g.faces_of(shape)
              if str(BRepAdaptor_Surface(f).GetType()).endswith("Sphere")]
    assert radius == [pytest.approx(8.0, abs=1e-5)]


def test_a_ball():
    assert _kinds(_converted(sphere((0, 0, 0), 10))) == {"Sphere": 1}


def test_cones_and_spheres_take_booleans():
    part = minus(minus(_plate(), cylinder((20, 20, -1), 3, 12)),
                 cone((20, 20, 6), 3, 8, 5))
    shape = _converted(part)
    assert g.is_valid(minus(shape, sphere((0, 0, 10), 5)))
    ball = _converted(sphere((0, 0, 0), 10))
    assert g.volume(minus(ball, box((0, -20, -20), 20, 40, 40))) \
        == pytest.approx(g.volume(ball) / 2, rel=1e-6)
