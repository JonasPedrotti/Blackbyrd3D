"""`meshtobrep` gives an extruded spline its one exact face back.

Facets that all stand square to one axis trace a profile across it, however
the mesh runs along it. Runs of that profile on one circle are cylinders;
the stretches between them that bend on become one spline swept along the
axis, as a gear's involute flanks or a wavy wall. A few facets of a spline
come near a circle too, so a short arc has to fit its circle snugly and be
cut into equal chords, the way a CAD export cuts one. A fillet along such a
wall's edge is a ball rolled along it, found from the wall.

The meshes come straight from the kernel's triangulation, as a CAD program
writes an STL, with every node on the exact surface.
"""

import math
from collections import Counter

import numpy as np
import pytest
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge,
                                BRepBuilderAPI_MakeFace,
                                BRepBuilderAPI_MakeVertex,
                                BRepBuilderAPI_MakeWire)
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.GC import GC_MakeArcOfCircle
from OCP.GeomAPI import GeomAPI_Interpolate
from OCP.TColgp import TColgp_HArray1OfPnt
from OCP.gp import gp_Pnt, gp_Vec

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.mesh import MeshShape, solid_from_mesh
from blackbyrd3d.core.occ import BRepAdaptor_Surface
from tests.test_meshtobrep_makes_tori_and_fillets import _cad_mesh


class _Profile:
    """Edges across Z that share their corners, as a sketch's do."""

    def __init__(self):
        self.corners = {}
        self.edges = []

    def corner(self, p):
        key = (round(p[0], 9), round(p[1], 9))
        if key not in self.corners:
            self.corners[key] = BRepBuilderAPI_MakeVertex(
                gp_Pnt(p[0], p[1], 0)).Vertex()
        return self.corners[key]

    def spline(self, pts):
        arr = TColgp_HArray1OfPnt(1, len(pts))
        for i, (x, y) in enumerate(pts):
            arr.SetValue(i + 1, gp_Pnt(x, y, 0))
        fit = GeomAPI_Interpolate(arr, False, 1e-9)
        fit.Perform()
        self.edges.append(BRepBuilderAPI_MakeEdge(
            fit.Curve(), self.corner(pts[0]), self.corner(pts[-1])).Edge())

    def arc(self, a, mid, b):
        curve = GC_MakeArcOfCircle(gp_Pnt(a[0], a[1], 0),
                                   gp_Pnt(mid[0], mid[1], 0),
                                   gp_Pnt(b[0], b[1], 0)).Value()
        self.edges.append(BRepBuilderAPI_MakeEdge(
            curve, self.corner(a), self.corner(b)).Edge())

    def line(self, a, b):
        self.edges.append(BRepBuilderAPI_MakeEdge(self.corner(a),
                                                  self.corner(b)).Edge())

    def extruded(self, height):
        wire = BRepBuilderAPI_MakeWire()
        for e in self.edges:
            wire.Add(e)
        face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
        return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, height)).Shape()


def _turned(p, a):
    c, s = math.cos(a), math.sin(a)
    return (c * p[0] - s * p[1], s * p[0] + c * p[1])


def _gear(teeth, module, height, bore):
    """Involute flanks between a tip and a root circle, round a bore."""
    pitch = teeth * module / 2
    base = pitch * math.cos(math.radians(20))
    tip, root = pitch + module, base * 1.0001

    def involute(t):
        return (base * (math.cos(t) + t * math.sin(t)),
                base * (math.sin(t) - t * math.cos(t)))

    flank = [involute(t) for t in np.linspace(
        math.sqrt((root / base) ** 2 - 1), math.sqrt((tip / base) ** 2 - 1),
        9)]
    at_pitch = involute(math.sqrt((pitch / base) ** 2 - 1))
    half = math.pi / (2 * teeth) + math.atan2(at_pitch[1], at_pitch[0])
    step = 2 * math.pi / teeth
    sketch = _Profile()
    for k in range(teeth):
        c = k * step
        rising = [_turned(p, c - half) for p in flank]
        falling = [_turned((p[0], -p[1]), c + half) for p in flank]
        sketch.spline(rising)
        sketch.arc(rising[-1], _turned((tip, 0), c), falling[-1])
        sketch.spline(falling[::-1])
        sketch.arc(falling[0], _turned((root, 0), c + step / 2),
                   _turned(flank[0], (k + 1) % teeth * step - half))
    return g.boolean_difference(sketch.extruded(height),
                                g.make_cylinder((0, 0, -1), bore, height + 2))


def _kinds(shape):
    return Counter(str(BRepAdaptor_Surface(f).GetType()).split("_")[-1]
                   for f in g.faces_of(shape))


def _rebuilt(exact, stl=False):
    mesh = _cad_mesh(exact)
    if stl:
        mesh = MeshShape(np.asarray(mesh.vertices, np.float32).astype(float),
                         mesh.triangles)
    shape, _display = solid_from_mesh(mesh)
    assert g.is_valid(shape)
    assert g.volume(shape) == pytest.approx(g.volume(exact), rel=1e-4)
    return shape


def _farthest(shape, exact, kind="Extrusion"):
    """How far the faces of that kind stray from the exact shape."""
    worst = 0.0
    for f in g.faces_of(shape):
        s = BRepAdaptor_Surface(f)
        if not str(s.GetType()).endswith(kind):
            continue
        v = 0.5 * (s.FirstVParameter() + s.LastVParameter())
        for u in np.linspace(s.FirstUParameter(), s.LastUParameter(), 40):
            spot = BRepBuilderAPI_MakeVertex(s.Value(u, v)).Vertex()
            worst = max(worst, BRepExtrema_DistShapeShape(spot, exact)
                        .Value())
    return worst


def test_a_wavy_side_is_one_face():
    sketch = _Profile()
    wave = [(40 + 3 * math.sin(i / 16 * 2 * math.pi), i * 30 / 16)
            for i in range(17)]
    sketch.line((0, 0), wave[0])
    sketch.spline(wave)
    sketch.line(wave[-1], (0, 30))
    sketch.line((0, 30), (0, 0))
    exact = sketch.extruded(6)
    shape = _rebuilt(exact)
    assert _kinds(shape) == {"Plane": 5, "SurfaceOfExtrusion": 1}
    assert _farthest(shape, exact) < 0.01


def test_a_star_of_curved_sides_has_no_arcs_in_them():
    """Short runs along a spline fit a circle closely; none is taken."""
    sketch = _Profile()
    tips = [_turned((25, 0), 2 * math.pi * k / 7) for k in range(7)]
    for k in range(7):
        a, b = tips[k], tips[(k + 1) % 7]
        mid = _turned((12, 0), 2 * math.pi * (k + 0.5) / 7)
        sketch.spline([a, (0.45 * (a[0] + mid[0]), 0.45 * (a[1] + mid[1])),
                       mid, (0.45 * (b[0] + mid[0]), 0.45 * (b[1] + mid[1])),
                       b])
    exact = sketch.extruded(8)
    shape = _rebuilt(exact)
    assert _kinds(shape) == {"Plane": 2, "SurfaceOfExtrusion": 7}
    assert _farthest(shape, exact) < 0.01


@pytest.mark.parametrize("stl", [False, True])
def test_a_gear_gets_its_involute_flanks_and_circles_back(stl):
    exact = _gear(teeth=12, module=2.0, height=6.0, bore=4.0)
    shape = _rebuilt(exact, stl)
    assert _kinds(shape) == {"Plane": 2, "SurfaceOfExtrusion": 24,
                             "Cylinder": 25}
    assert _farthest(shape, exact) < 0.005
    assert _farthest(shape, exact, "Cylinder") < 1e-4


def test_a_fillet_along_a_spline_edge_is_one_face():
    """The ball rolled along the wavy wall's top edge: its facets lie on
    one circle across the wall wherever they are along it."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    sketch = _Profile()
    wave = [(40 + 3 * math.sin(i / 16 * 2 * math.pi), i * 30 / 16)
            for i in range(17)]
    sketch.line((0, 0), wave[0])
    sketch.spline(wave)
    sketch.line(wave[-1], (0, 30))
    sketch.line((0, 30), (0, 0))
    plate = sketch.extruded(6)
    top = [e for e in g.edges_of(plate)
           if str(BRepAdaptor_Curve(e).GetType()).endswith("BSplineCurve")
           and abs(BRepAdaptor_Curve(e).Value(
               BRepAdaptor_Curve(e).FirstParameter()).Z() - 6) < 1e-6]
    exact = g.fillet_edges(plate, 1.0, edges=top)
    shape = _rebuilt(exact)
    assert _kinds(shape) == {"Plane": 5, "SurfaceOfExtrusion": 1,
                             "BSplineSurface": 1}
    assert _farthest(shape, exact, "BSplineSurface") < 0.005


def test_fillets_along_spline_edges_meet_in_mitres():
    """An S wall with all top edges rounded: the rolls along the curved
    sides and the rounds along the straight ends meet in mitre seams."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    sketch = _Profile()
    left = [(0, 0), (3, 5), (0, 10), (3, 15), (0, 20)]
    right = [(6, 20), (9, 15), (6, 10), (9, 5), (6, 0)]
    sketch.spline(left)
    sketch.line(left[-1], right[0])
    sketch.spline(right)
    sketch.line(right[-1], left[0])
    wall = sketch.extruded(8)
    ends = [(c, (c.FirstParameter(), c.LastParameter()))
            for c in map(BRepAdaptor_Curve, g.edges_of(wall))]
    top = [e for e, (c, ts) in zip(g.edges_of(wall), ends)
           if all(abs(c.Value(t).Z() - 8) < 1e-6 for t in ts)]
    exact = g.fillet_edges(wall, 1.0, edges=top)
    shape = _rebuilt(exact)
    assert _kinds(shape) == {"Plane": 4, "SurfaceOfExtrusion": 2,
                             "BSplineSurface": 2, "Cylinder": 2}
    assert _farthest(shape, exact, "BSplineSurface") < 0.005
    assert _farthest(shape, exact) < 0.005
