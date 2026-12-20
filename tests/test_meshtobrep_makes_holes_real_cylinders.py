"""`meshtobrep` gives a printed part its round holes back as cylinders.

After the flat faces are merged, a hole is still a ring of narrow strips,
84 faces where the part had one. Strips that turn a little from one to the
next and whose corners lie on one circle are rebuilt as one exact cylinder,
and the flat faces round them get real circles and arcs (upstream #184).
What isn't clearly a cylinder, or doesn't end on planes square to its
axis, stays faceted, and the part is still a valid solid either way.
"""

import math
from collections import Counter

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.mesh import MeshShape, mesh_from_brep, solid_from_mesh
from blackbyrd3d.core.occ import BRepAdaptor_Surface

box, cylinder = g.make_box, g.make_cylinder
union, minus = g.boolean_union, g.boolean_difference


def _kinds(shape):
    return Counter(str(BRepAdaptor_Surface(f).GetType()).split("_")[-1]
                   for f in g.faces_of(shape))


def _converted(exact):
    shape, _display = solid_from_mesh(mesh_from_brep(exact))
    assert g.is_valid(shape)
    return shape


def _radii(shape):
    return sorted(round(BRepAdaptor_Surface(f).Cylinder().Radius(), 6)
                  for f in g.faces_of(shape)
                  if str(BRepAdaptor_Surface(f).GetType()).endswith(
                      "Cylinder"))


def test_a_drilled_plate_has_its_holes_back_at_their_size():
    plate = box((0, 0, 0), 60, 30, 6)
    for x in (15, 30, 45):
        plate = minus(plate, cylinder((x, 15, -1), 3, 8))
    shape = _converted(plate)
    assert _kinds(shape) == {"Plane": 6, "Cylinder": 3}
    assert _radii(shape) == [3.0, 3.0, 3.0]
    assert g.volume(shape) == pytest.approx(g.volume(plate), rel=1e-6)


def test_a_boss_and_a_counterbore():
    boss = union(box((0, 0, 0), 30, 30, 5), cylinder((15, 15, 5), 6, 10))
    assert _kinds(_converted(boss))["Cylinder"] == 1
    bore = minus(minus(box((0, 0, 0), 30, 30, 10),
                       cylinder((15, 15, -1), 3, 12)),
                 cylinder((15, 15, 6), 6, 5))
    shape = _converted(bore)
    assert _radii(shape) == [3.0, 6.0]
    assert g.volume(shape) == pytest.approx(g.volume(bore), rel=1e-6)


def test_rounded_corners_become_quarter_cylinders():
    corners = [cylinder((x, y, 0), 5, 5) for x in (5, 35) for y in (5, 15)]
    plate = union(box((0, 5, 0), 40, 10, 5), box((5, 0, 0), 30, 20, 5))
    for c in corners:
        plate = union(plate, c)
    shape = _converted(plate)
    assert _kinds(shape) == {"Plane": 6, "Cylinder": 4}
    assert g.volume(shape) == pytest.approx(g.volume(plate), rel=1e-6)


def test_a_slot_has_two_half_cylinders():
    slot = union(union(box((10, 5, -1), 20, 10, 12),
                       cylinder((10, 10, -1), 5, 12)),
                 cylinder((30, 10, -1), 5, 12))
    shape = _converted(minus(box((0, 0, 0), 40, 20, 10), slot))
    assert _kinds(shape) == {"Plane": 8, "Cylinder": 2}


def test_arcs_running_tangent_into_each_other():
    """Two round ends joined by concave arcs, as an STL stores it in floats:
    each arc ends a hair off its neighbour's circle, so the two share one
    corner. With no flat side, the arc the chain starts in stays whole."""
    from tests.test_meshtobrep_makes_tori_and_fillets import _cad_mesh
    big, small, half = 4.2, 2.4, 5.0
    h = math.sqrt((big + small) ** 2 - half ** 2)
    tx, ty = half * big / (big + small), h * big / (big + small)

    def touch(sx, sy):
        return (15 + sx * (half - tx), 15 + sy * ty, -1)

    arcs = [g.make_arc_3pt(touch(-1, 1), (15 - half - big, 15, -1),
                           touch(-1, -1)),
            g.make_arc_3pt(touch(-1, -1), (15, 15 - h + small, -1),
                           touch(1, -1)),
            g.make_arc_3pt(touch(1, -1), (15 + half + big, 15, -1),
                           touch(1, 1)),
            g.make_arc_3pt(touch(1, 1), (15, 15 + h - small, -1),
                           touch(-1, 1))]
    hole = g.extrude(g.join_curves(arcs), (0, 0, 1), 8, cap=True)
    plate = minus(box((0, 0, 0), 30, 30, 6), hole)
    mesh = _cad_mesh(plate)
    stl = MeshShape(np.asarray(mesh.vertices, np.float32).astype(float),
                    mesh.triangles)
    shape, _ = solid_from_mesh(stl)
    assert g.is_valid(shape)
    assert _kinds(shape) == {"Plane": 6, "Cylinder": 4}
    assert _radii(shape) == pytest.approx([2.4, 2.4, 4.2, 4.2], abs=1e-5)
    assert g.volume(shape) == pytest.approx(g.volume(plate), rel=1e-6)


def test_a_cylinder_at_an_angle():
    shape = _converted(cylinder((0, 0, 0), 5, 20, (1, 1, 1)))
    assert _kinds(shape) == {"Plane": 2, "Cylinder": 1}


def test_the_result_takes_booleans_and_fillets():
    plate = minus(box((0, 0, 0), 40, 20, 6), cylinder((20, 10, -1), 4, 8))
    shape = _converted(plate)
    cut = minus(shape, cylinder((5, 5, -1), 2, 10))
    assert g.is_valid(cut)
    assert g.is_valid(g.fillet_edges(shape, 1.0))


def _prism(sides, radius=10.0, height=5.0):
    a = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    ring = np.stack([radius * np.cos(a), radius * np.sin(a),
                     np.zeros(sides)], 1)
    v = np.vstack([ring, ring + (0, 0, height),
                   [[0, 0, 0], [0, 0, height]]])
    t = []
    for i in range(sides):
        j = (i + 1) % sides
        t += [[i, j, sides + j], [i, sides + j, sides + i],
              [2 * sides, j, i], [2 * sides + 1, sides + i, sides + j]]
    return MeshShape(v, np.array(t))


def test_a_sixteen_sided_prism_stays_a_prism():
    shape, _ = solid_from_mesh(_prism(16))
    assert _kinds(shape) == {"Plane": 18}


def test_crossing_holes_stay_faceted_but_solid():
    part = minus(minus(box((0, 0, 0), 30, 30, 30),
                       cylinder((15, 15, -1), 4, 32)),
                 cylinder((-1, 15, 15), 4, 32, (1, 0, 0)))
    shape = _converted(part)
    assert "Cylinder" not in _kinds(shape)
    assert shape.ShapeType() == shape.ShapeType().TopAbs_SOLID


def test_merge_faces_no_leaves_the_facets():
    plate = minus(box((0, 0, 0), 40, 20, 6), cylinder((20, 10, -1), 4, 8))
    shape, _ = solid_from_mesh(mesh_from_brep(plate), merge=False)
    assert "Cylinder" not in _kinds(shape)


def _uneven_cylinder(radius, height, top, bottom):
    """A cylinder whose two rings hold a different number of corners, so
    its side is a fan of leaning triangles rather than upright strips."""
    at = np.arange(top) * 2 * np.pi / top
    ab = (np.arange(bottom) + 0.3) * 2 * np.pi / bottom
    v = [(radius * np.cos(a), radius * np.sin(a), height) for a in at] + \
        [(radius * np.cos(a), radius * np.sin(a), 0.0) for a in ab] + \
        [(0, 0, height), (0, 0, 0)]
    t, i, j = [], 0, 0
    while i < top or j < bottom:
        ahead_top = at[(i + 1) % top] + (2 * np.pi if i + 1 >= top else 0)
        ahead_bottom = ab[(j + 1) % bottom] + \
            (2 * np.pi if j + 1 >= bottom else 0)
        if j >= bottom or (i < top and ahead_top < ahead_bottom):
            t.append((i % top, top + j % bottom, (i + 1) % top))
            i += 1
        else:
            t.append((i % top, top + j % bottom, top + (j + 1) % bottom))
            j += 1
    t += [(top + bottom, k, (k + 1) % top) for k in range(top)]
    t += [(top + bottom + 1, top + (k + 1) % bottom, top + k)
          for k in range(bottom)]
    return MeshShape(np.array(v), np.array(t))


def test_a_side_of_leaning_triangles_is_still_a_cylinder():
    shape, _ = solid_from_mesh(_uneven_cylinder(3.0, 0.6, 24, 16))
    assert _kinds(shape) == {"Plane": 2, "Cylinder": 1}
    assert g.volume(shape) == pytest.approx(np.pi * 9 * 0.6, rel=1e-9)
