"""Geometry construction and interrogation on top of the OCCT kernel.

Every builder takes plain Python tuples/floats and returns a TopoDS_Shape.
Points are (x, y, z) tuples throughout; vectors likewise.
"""

from __future__ import annotations

import math
import struct
import warnings
import weakref

from . import blocks, occ
from .tolerance import tight, tol
from .occ import (
    gp_Pnt, gp_Vec, gp_Dir, gp_Ax1, gp_Ax2, gp_Trsf, gp_GTrsf, gp_Circ,
    gp_Elips, gp_XYZ, gp_Mat,
    TopoDS_Shape, TopoDS_Compound, TopExp_Explorer, TopLoc_Location,
    BRep_Builder,
    BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Transform,
    BRepBuilderAPI_GTransform, BRepBuilderAPI_Copy,
    BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol, BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeSphere, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeTorus,
    BRepAlgoAPI_Fuse, BRepAlgoAPI_Cut, BRepAlgoAPI_Common,
    BRepOffsetAPI_ThruSections, BRepOffsetAPI_MakePipe,
    GC_MakeArcOfCircle, GC_MakeCircle,
    GeomAPI_Interpolate, GeomAPI_PointsToBSpline,
    Geom_BSplineCurve,
    TColgp_Array1OfPnt, TColgp_HArray1OfPnt, TColgp_Array1OfVec,
    TColStd_Array1OfReal, TColStd_Array1OfInteger, TColStd_HArray1OfBoolean,
    Bnd_Box, BRepCheck_Analyzer,
)

Point = tuple[float, float, float]


class GeometryError(Exception):
    """Raised when a geometric operation cannot be performed."""


def _pnt(p: Point) -> gp_Pnt:
    return gp_Pnt(float(p[0]), float(p[1]), float(p[2]))


def _vec(v: Point) -> gp_Vec:
    return gp_Vec(float(v[0]), float(v[1]), float(v[2]))


def _dir(v: Point) -> gp_Dir:
    try:
        return gp_Dir(float(v[0]), float(v[1]), float(v[2]))
    except Exception as exc:
        raise GeometryError(f"Invalid direction {v}: {exc}") from exc


def pnt_tuple(p: gp_Pnt) -> Point:
    return (p.X(), p.Y(), p.Z())


# --- curves -----------------------------------------------------------------

def make_line(p1: Point, p2: Point) -> TopoDS_Shape:
    if _pnt(p1).Distance(_pnt(p2)) < tight():
        raise GeometryError("Line endpoints are coincident")
    return BRepBuilderAPI_MakeEdge(_pnt(p1), _pnt(p2)).Edge()


def make_polyline(points: list[Point], closed: bool = False) -> TopoDS_Shape:
    if len(points) < 2:
        raise GeometryError("Polyline needs at least 2 points")
    wire = BRepBuilderAPI_MakeWire()
    pts = [_pnt(p) for p in points]
    if closed and pts[0].Distance(pts[-1]) > tight():
        pts.append(pts[0])
    for a, b in zip(pts, pts[1:]):
        if a.Distance(b) < tight():
            continue
        wire.Add(BRepBuilderAPI_MakeEdge(a, b).Edge())
    if not wire.IsDone():
        raise GeometryError("Failed to build polyline")
    return wire.Wire()


def make_circle(center: Point, radius: float,
                normal: Point = (0, 0, 1)) -> TopoDS_Shape:
    if radius <= 0:
        raise GeometryError("Circle radius must be positive")
    ax = gp_Ax2(_pnt(center), _dir(normal))
    return BRepBuilderAPI_MakeEdge(gp_Circ(ax, float(radius))).Edge()


def make_arc_3pt(p1: Point, p2: Point, p3: Point) -> TopoDS_Shape:
    arc = GC_MakeArcOfCircle(_pnt(p1), _pnt(p2), _pnt(p3))
    if not arc.IsDone():
        raise GeometryError("Cannot fit an arc through these points")
    return BRepBuilderAPI_MakeEdge(arc.Value()).Edge()


def make_arc_center(center: Point, start: Point, angle: float,
                    normal: Point = (0, 0, 1)) -> TopoDS_Shape:
    """Arc swept about `center` from `start`, `angle` radians about `normal`.

    Positive sweeps counterclockwise looking down the normal, negative the
    other way, which is what lets a typed -90 mean the quarter you meant.
    Built through three rotated copies of the start point rather than by
    trimming a circle, so there is no seam parameter to land on.
    """
    c = tuple(float(v) for v in center)
    r = math.dist(c, tuple(float(v) for v in start))
    if r < tight():
        raise GeometryError("Arc radius is zero")
    if abs(angle) < 1e-9:
        raise GeometryError("Zero sweep — no arc")
    if abs(angle) > 2 * math.pi - 1e-9:
        raise GeometryError("A full sweep is a circle, not an arc")
    ax = gp_Ax1(_pnt(c), _dir(normal))

    def turned(by: float) -> Point:
        tr = gp_Trsf()
        tr.SetRotation(ax, float(by))
        p = _pnt(start).Transformed(tr)
        return (p.X(), p.Y(), p.Z())

    return make_arc_3pt(start, turned(angle / 2), turned(angle))


def make_circle_3pt(p1: Point, p2: Point, p3: Point) -> TopoDS_Shape:
    """The one circle through three points, however they lean."""
    mk = GC_MakeCircle(_pnt(p1), _pnt(p2), _pnt(p3))
    if not mk.IsDone():
        raise GeometryError("Cannot fit a circle through these points")
    return BRepBuilderAPI_MakeEdge(mk.Value()).Edge()


def make_ellipse_axis(center: Point, xdir: Point, r1: float, r2: float,
                      normal: Point = (0, 0, 1),
                      start: float | None = None,
                      end: float | None = None) -> TopoDS_Shape:
    """Ellipse with its first axis pointed along `xdir`, radii r1 and r2.

    Unlike make_ellipse, which leaves the axes wherever the kernel puts
    them, this one is for when the axis was picked. gp_Elips insists the
    major radius comes first, so when the named axis is the short one the
    frame is turned a quarter rather than letting the radii swap and drag
    the axis with them.

    `start` and `end` trim it to an arc, measured in radians from `xdir`
    the way a DXF states one. The quarter turn above carries the parameter
    origin with it, so the trim turns by a quarter too.
    """
    if r1 <= 0 or r2 <= 0:
        raise GeometryError("Ellipse radii must be positive")
    n = _dir(normal)
    x = _dir(xdir)
    if r1 >= r2:
        ax = gp_Ax2(_pnt(center), n, x)
        el = gp_Elips(ax, float(r1), float(r2))
        shift = 0.0
    else:
        y = gp_Dir(n.Crossed(x).XYZ())
        ax = gp_Ax2(_pnt(center), n, y)
        el = gp_Elips(ax, float(r2), float(r1))
        shift = -math.pi / 2
    if start is None or end is None:
        return BRepBuilderAPI_MakeEdge(el).Edge()
    sweep = float(end) - float(start)
    if sweep <= 1e-12 or sweep >= 2 * math.pi - 1e-12:
        return BRepBuilderAPI_MakeEdge(el).Edge()
    return BRepBuilderAPI_MakeEdge(
        el, float(start) + shift, float(end) + shift).Edge()


def make_ellipse(center: Point, major_radius: float, minor_radius: float,
                 normal: Point = (0, 0, 1)) -> TopoDS_Shape:
    if minor_radius > major_radius:
        major_radius, minor_radius = minor_radius, major_radius
    if minor_radius <= 0:
        raise GeometryError("Ellipse radii must be positive")
    ax = gp_Ax2(_pnt(center), _dir(normal))
    return BRepBuilderAPI_MakeEdge(
        gp_Elips(ax, float(major_radius), float(minor_radius))).Edge()


def make_rectangle(corner1: Point, corner2: Point) -> TopoDS_Shape:
    """Axis-aligned rectangle in the world XY plane (z from corner1)."""
    x1, y1, z = corner1
    x2, y2, _ = corner2
    if abs(x2 - x1) < 1e-9 or abs(y2 - y1) < 1e-9:
        raise GeometryError("Degenerate rectangle")
    pts = [(x1, y1, z), (x2, y1, z), (x2, y2, z), (x1, y2, z)]
    return make_polyline(pts, closed=True)


def _unit_or_none(v) -> Point | None:
    if v is None:
        return None
    n = math.sqrt(sum(float(c) * c for c in v))
    return None if n < 1e-12 else tuple(float(c) / n for c in v)


def make_interp_curve(points: list[Point], closed: bool = False,
                      start_tangent: Point | None = None,
                      end_tangent: Point | None = None) -> TopoDS_Shape:
    """NURBS curve interpolated through the given points, optionally leaving
    the first point and arriving at the last one along given directions."""
    if len(points) < 2:
        raise GeometryError("Curve needs at least 2 points")
    n = len(points)
    arr = TColgp_HArray1OfPnt(1, n)
    for i, p in enumerate(points, start=1):
        arr.SetValue(i, _pnt(p))
    interp = GeomAPI_Interpolate(arr, closed, tol() * 0.01)
    t0, t1 = _unit_or_none(start_tangent), _unit_or_none(end_tangent)
    if not closed and n == 2 and bool(t0) != bool(t1):
        # OCCT leaves the free end with a zero tangent, a kink: mirror the
        # given one across the chord instead, which makes a clean arc
        c = _unit_or_none(tuple(b - a for a, b in zip(points[0], points[1])))
        if c:
            t = t0 or t1
            k = 2 * sum(x * y for x, y in zip(t, c))
            mirrored = tuple(k * y - x for x, y in zip(t, c))
            t0, t1 = (t0, mirrored) if t0 else (mirrored, t1)
    if not closed and (t0 or t1):
        vecs = TColgp_Array1OfVec(1, n)
        flags = TColStd_HArray1OfBoolean(1, n)
        for i in range(1, n + 1):
            vecs.SetValue(i, gp_Vec(0, 0, 0))
            flags.SetValue(i, False)
        if t0:
            vecs.SetValue(1, _vec(t0))
            flags.SetValue(1, True)
        if t1:
            vecs.SetValue(n, _vec(t1))
            flags.SetValue(n, True)
        interp.Load(vecs, flags, True)
    interp.Perform()
    if not interp.IsDone():
        raise GeometryError("Curve interpolation failed")
    return BRepBuilderAPI_MakeEdge(interp.Curve()).Edge()


def make_nurbs_curve(control_points: list[Point], degree: int = 3,
                     knots: list[float] | None = None,
                     weights: list[float] | None = None) -> TopoDS_Shape:
    """NURBS curve from the whole description: poles, weights and knots.

    make_control_curve invents a uniform clamped knot vector, which is what
    you want for poles somebody clicked and wrong for a curve that arrived
    in a file. A conic written as a NURBS keeps its shape in the weights
    and its parameterisation in the knots, so dropping either turns an
    exact ellipse into a blob that misses it by half a unit in ten
    (issue #28).

    Knots arrive flat, one entry per repeat, the way a DXF writes them;
    OCCT wants each distinct value once with its multiplicity beside it.
    """
    n = len(control_points)
    if n < 2:
        raise GeometryError("Need at least 2 control points")
    if not knots:
        raise GeometryError("Need a knot vector")

    values: list[float] = []
    mults: list[int] = []
    for k in knots:
        if values and abs(float(k) - values[-1]) < 1e-12:
            mults[-1] += 1
        else:
            values.append(float(k))
            mults.append(1)
    if sum(mults) != n + degree + 1:
        # only a clamped curve is described this way; anything else (a
        # periodic one, or a file that disagrees with itself) is not ours
        # to guess at
        raise GeometryError("Knot vector does not match the control points")

    poles = TColgp_Array1OfPnt(1, n)
    for i, p in enumerate(control_points, start=1):
        poles.SetValue(i, _pnt(p))
    karr = TColStd_Array1OfReal(1, len(values))
    marr = TColStd_Array1OfInteger(1, len(values))
    for i, (v, m) in enumerate(zip(values, mults), start=1):
        karr.SetValue(i, v)
        marr.SetValue(i, m)

    if weights:
        if len(weights) != n:
            raise GeometryError("One weight per control point, or none")
        warr = TColStd_Array1OfReal(1, n)
        for i, w in enumerate(weights, start=1):
            warr.SetValue(i, float(w))
        curve = Geom_BSplineCurve(poles, warr, karr, marr, degree, False)
    else:
        curve = Geom_BSplineCurve(poles, karr, marr, degree, False)
    return BRepBuilderAPI_MakeEdge(curve).Edge()


def make_control_curve(control_points: list[Point], degree: int = 3,
                       closed: bool = False,
                       start_tangent: Point | None = None,
                       end_tangent: Point | None = None) -> TopoDS_Shape:
    """NURBS curve from explicit control points.

    Open, the knots are uniform and clamped, so the curve starts and ends on
    its first and last poles and is pulled toward the rest. Closed, it is
    periodic instead: the poles are a ring with no first or last, so the
    curve runs through the seam as smoothly as anywhere else rather than
    meeting itself at a corner. Repeating the first point as the last would
    also close it, and would put a kink exactly where the eye looks first.
    """
    t0, t1 = _unit_or_none(start_tangent), _unit_or_none(end_tangent)
    if not closed and (t0 or t1) and len(control_points) >= 2:
        # a clamped curve leaves along its first leg of the control polygon,
        # so a tangent is one extra pole on that line, a third of the way out
        pts = [tuple(map(float, p)) for p in control_points]
        if t0:
            a, b = pts[0], pts[1]
            d = math.dist(a, b) / 3
            pts.insert(1, tuple(x + d * u for x, u in zip(a, t0)))
        if t1:
            a, b = pts[-1], pts[-2]
            d = math.dist(a, b) / 3
            pts.insert(len(pts) - 1, tuple(x - d * u for x, u in zip(a, t1)))
        control_points = pts
    n = len(control_points)
    if n < 2:
        raise GeometryError("Need at least 2 control points")
    poles = TColgp_Array1OfPnt(1, n)
    for i, p in enumerate(control_points, start=1):
        poles.SetValue(i, _pnt(p))
    if closed:
        if n < 3:
            raise GeometryError("Need at least 3 control points to close")
        # A periodic knot vector is unclamped and one longer than the poles,
        # every multiplicity 1: the ring joins back on itself.
        degree = max(1, min(degree, n))
        n_knots = n + 1
        knots = TColStd_Array1OfReal(1, n_knots)
        mults = TColStd_Array1OfInteger(1, n_knots)
        for i in range(1, n_knots + 1):
            knots.SetValue(i, float(i - 1))
            mults.SetValue(i, 1)
        curve = Geom_BSplineCurve(poles, knots, mults, degree, True)
        return BRepBuilderAPI_MakeEdge(curve).Edge()
    degree = max(1, min(degree, n - 1))
    n_knots = n - degree + 1
    knots = TColStd_Array1OfReal(1, n_knots)
    mults = TColStd_Array1OfInteger(1, n_knots)
    for i in range(1, n_knots + 1):
        knots.SetValue(i, float(i - 1) / (n_knots - 1) if n_knots > 1 else 0.0)
        mults.SetValue(i, degree + 1 if i in (1, n_knots) else 1)
    curve = Geom_BSplineCurve(poles, knots, mults, degree, False)
    return BRepBuilderAPI_MakeEdge(curve).Edge()


# --- wires / joining --------------------------------------------------------

def edges_of(shape) -> list:
    """The shape's edges, each once. A mesh, a point cloud or a picture has
    none of OpenCascade's, so it gives none: a mesh edge picked with
    Ctrl+Shift is not one a Brep tool can take."""
    if not isinstance(shape, TopoDS_Shape):
        return []
    out, seen = [], set()
    exp = TopExp_Explorer(shape, occ.EDGE)
    while exp.More():
        # a shell visits a shared edge once per face it belongs to, so dedupe.
        # On the edge, whose hash is OCC's own — same underlying shape and
        # placement, either orientation. Not on `TShape()`: that hands back a
        # fresh wrapper each call and hashes its address, so it says nothing
        # about the edge, and a freed address handed out again would collide
        # and lose one.
        edge = occ.to_edge(exp.Current())
        key = hash(edge)
        if key not in seen:
            seen.add(key)
            out.append(edge)
        exp.Next()
    return out


def vertices_of(shape) -> list:
    """The shape's corners, each once, in a stable order: what a
    Ctrl+Shift click on a point of a curve, a surface or a solid holds by
    its index. None for a mesh, as edges_of gives none."""
    if not isinstance(shape, TopoDS_Shape):
        return []
    out, seen = [], set()
    exp = TopExp_Explorer(shape, occ.VERTEX)
    while exp.More():
        vertex = occ.to_vertex(exp.Current())
        key = hash(vertex)
        if key not in seen:
            seen.add(key)
            out.append(vertex)
        exp.Next()
    return out


def _each_body(shape, faces, edges, vertices, apply):
    """Held parts of a compound of several bodies, reshaped body by body:
    rebuilding them as one would join faces that never meet. None when
    the shape is a single body."""
    if not isinstance(shape, TopoDS_Shape) or shape.ShapeType() != occ.COMPOUND:
        return None
    from OCP.TopoDS import TopoDS_Iterator
    children = []
    it = TopoDS_Iterator(shape)
    while it.More():
        children.append(it.Value())
        it.Next()
    if len(children) < 2:
        return None
    flist, elist, vlist = faces_of(shape), edges_of(shape), vertices_of(shape)
    held = ([flist[int(i)] for i in faces], [elist[int(i)] for i in edges],
            [vlist[int(i)] for i in vertices])

    def local(subs, picked):
        return [j for j, s in enumerate(subs) if any(s.IsSame(p) for p in picked)]

    parts = []
    for child in children:
        f = local(faces_of(child), held[0])
        e = local(edges_of(child), held[1])
        v = local(vertices_of(child), held[2])
        parts.append(apply(child, f, e, v) if f or e or v else child)
    return make_compound(parts)


def vertex_points(shape) -> list:
    """Where each of `vertices_of(shape)` is."""
    return [pnt_tuple(occ.point_of_vertex(v)) for v in vertices_of(shape)]


def curve_points(shape) -> list:
    """A curve's points a click can hold: its corners (vertex_points),
    then the kinks inside its edges, where a polyline kept as one edge of
    degree 1 turns. Held by index in this order."""
    out = vertex_points(shape)
    seen = {tuple(round(c, 9) for c in p) for p in out}
    for edge in edges_of(shape):
        try:
            bs = _bspline_of_edge(edge)
        except Exception:                                   # noqa: BLE001
            continue
        if bs.Degree() != 1:
            continue
        for j in range(2, bs.NbPoles()):
            p = pnt_tuple(bs.Pole(j))
            key = tuple(round(c, 9) for c in p)
            if key not in seen:
                seen.add(key)
                out.append(p)
    return out


def faces_of(shape) -> list:
    """The shape's faces; none for a mesh, a point cloud or a picture, as
    edges_of gives none."""
    if not isinstance(shape, TopoDS_Shape):
        return []
    out = []
    exp = TopExp_Explorer(shape, occ.FACE)
    while exp.More():
        out.append(occ.to_face(exp.Current()))
        exp.Next()
    return out


def loose_pieces(shape) -> list:
    """The separate solids a severed shape falls into, or [] if it is whole.

    A boolean that cuts right through hands back a compound holding one
    solid per piece, which is what says a cut fell through rather than
    merely notched something.

    Everything else comes back empty, and the two ways that happens are
    both deliberate. A lone solid has not been severed however many shells
    it has, so a solid with a void in it stays one object. And a compound
    holding anything other than solids is not ours to take apart, because
    handing back only the solids would quietly lose the rest.
    """
    if shape.ShapeType() != occ.COMPOUND:
        return []
    from .occ import TopoDS_Iterator
    out = []
    it = TopoDS_Iterator(shape)
    while it.More():
        out.append(it.Value())
        it.Next()
    if len(out) < 2 or any(p.ShapeType() != occ.SOLID for p in out):
        return []
    return [occ.to_solid(p) for p in out]


def to_wire(shape) -> TopoDS_Shape:
    """Promote an edge (or wire) to a wire."""
    st = shape.ShapeType()
    if st == occ.WIRE:
        return shape
    if st == occ.EDGE:
        mk = BRepBuilderAPI_MakeWire(occ.to_edge(shape))
        if not mk.IsDone():
            raise GeometryError("Failed to make wire from edge")
        return mk.Wire()
    raise GeometryError(f"Cannot convert {shape_kind(shape)} to wire")


def join_curves(shapes: list) -> TopoDS_Shape:
    """Join edges/wires into a single wire (must connect end-to-end)."""
    from OCP.TopTools import TopTools_ListOfShape

    edges = []
    for shape in shapes:
        if shape.ShapeType() not in (occ.EDGE, occ.WIRE):
            raise GeometryError("join expects curves")
        edges.extend(edges_of(shape))
    # Adding curves one by one silently discards an initially disconnected
    # piece, even if a later connector would join it. Submit the whole set.
    pending = TopTools_ListOfShape()
    for edge in edges:
        pending.Append(edge)
    mk = BRepBuilderAPI_MakeWire()
    mk.Add(pending)
    if not mk.IsDone() or len(edges_of(mk.Wire())) != len(edges):
        raise GeometryError("Curves do not connect end-to-end")
    return mk.Wire()


def _rough_volume(shape) -> float:
    """Volume to a relative 1e-3, a few times quicker than volume(): enough
    to tell an empty or inside-out solid."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, 1e-3, True)
    return props.Mass()


def join_surfaces(shapes: list, tolerance: float | None = None) -> TopoDS_Shape:
    """Sew touching surfaces into one polysurface, sealed to a solid if closed.

    This is Rhino's Join for surfaces: coincident edges are stitched so the
    pieces stop being separate objects, and a polysurface that ends up
    enclosing a volume becomes a solid. Surfaces that meet nothing come back
    still loose inside the result, so the caller reads joined_pieces() to
    tell a clean join from a partial one rather than trusting this to have
    merged everything it was handed.
    """
    from OCP.BRepCheck import BRepCheck_Shell, BRepCheck_Status

    from .occ import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    sew = BRepBuilderAPI_Sewing(tolerance or tol())
    # unbounded, it pairs two edges whose ends meet however far their
    # middles part, and stretches the edge across the gap
    sew.SetMaxTolerance(tol() * _MOST_GIVE)
    for s in shapes:
        sew.Add(s)
    sew.Perform()
    sewn = sew.SewedShape()
    if sewn is None or sewn.IsNull():
        raise GeometryError("Surfaces could not be joined")
    # A single closed shell is a solid waiting to happen. Only a closed one:
    # MakeSolid will wrap an open shell just as happily and hand back a
    # bogus volume, so the closedness check is what keeps a half-box a
    # surface rather than a lie about a solid.
    if sewn.ShapeType() == occ.SHELL:
        shell = occ.to_shell(sewn)
        if BRepCheck_Shell(shell).Closed() == BRepCheck_Status.BRepCheck_NoError:
            mk = BRepBuilderAPI_MakeSolid(shell)
            if mk.IsDone() and abs(_rough_volume(mk.Solid())) > 1e-12:
                return mk.Solid()
    return sewn


def joined_pieces(shape) -> list:
    """The separate pieces a join produced: one if it all stitched together.

    Sewing hands back a compound when some surfaces never met their
    neighbours, one child per piece that could not be merged into the rest.
    Anything that is not a compound is a single joined piece.
    """
    if shape.ShapeType() != occ.COMPOUND:
        return [shape]
    from .occ import TopoDS_Iterator
    out = []
    it = TopoDS_Iterator(shape)
    while it.More():
        out.append(it.Value())
        it.Next()
    return out


def merge_coplanar_faces(shape) -> TopoDS_Shape:
    """Fuse coplanar neighbours into single faces, seam edges and all.

    Rhino's MergeAllCoplanarFaces. A union of two boxes side by side comes
    back with each spanning side split into two coplanar strips; this fuses
    them so the box has its six faces again. It is a change of description,
    not of the solid, so the volume is left exactly where it was.

    A shape of planes and lines goes through core.coplanar, which does in
    seconds what took a converted mesh a minute and a half here. Anything
    else goes to ShapeUpgrade_UnifySameDomain, which does both halves of the
    tidy-up: unify the faces that share a surface, and unify the edges that
    share a curve so the redundant seams do not linger as splits.
    """
    from .coplanar import merge_flat
    merged = merge_flat(shape)
    if merged is not None:
        return merged.shape
    return unify_same_domain(shape)


def unify_same_domain(shape) -> TopoDS_Shape:
    """merge_coplanar_faces the slow way, for faces of any surface. Faces
    that would only make a broken one together stay apart."""
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    from .coplanar import (on_common_planes, on_neighbours_surface,
                           without_points_on_planes)
    laid = on_neighbours_surface(on_common_planes(
        without_points_on_planes(shape)))
    up = ShapeUpgrade_UnifySameDomain(laid, True, True, False)
    up.Build()
    out = up.Shape()
    if is_valid(out) or not is_valid(shape):
        return out
    check = BRepCheck_Analyzer(out)
    broken = occ.TopTools_IndexedMapOfShape()
    for face in faces_of(out):
        if not check.IsValid(face):
            broken.Add(face)
    apart = ShapeUpgrade_UnifySameDomain(laid, True, True, False)
    for face in faces_of(laid):
        if any(broken.Contains(f) for f in up.History().Modified(face)):
            for edge in edges_of(face):
                apart.KeepShape(edge)
    apart.Build()
    out = apart.Shape()
    return out if is_valid(out) else shape


def apply_matrix(shape, matrix):
    """Apply any 4x4 affine transform: rotation, translation, scale, shear.

    A gp_Trsf only holds similarities, and handed a matrix it cannot express
    it does not refuse — it quietly rounds to the nearest one it can, so a
    1x1x3 stretch used to come back a cube of the same volume. Anything that
    is not a similarity goes through gp_GTrsf instead, which costs more but
    means what it says. Block instances in a .3dm are routinely scaled
    unevenly, so this is a road well travelled.
    """
    return mover(matrix)(shape)


def mover(matrix):
    """A function applying `matrix` to a shape, as apply_matrix does, with
    what it needs worked out once: a move of a floor plan applies one
    matrix to sixteen thousand shapes."""
    import numpy as np
    m = np.asarray(matrix, float)
    own_way = _self_transforming()[0]
    found = _similarity_of(m)
    if found is None:
        gt = gp_GTrsf()
        gt.SetVectorialPart(gp_Mat(*m[:3, :3].flatten()))
        gt.SetTranslationPart(gp_XYZ(*m[:3, 3]))
        from OCP.BRepTools import BRepTools
        clean = BRepTools.Clean_s

        def move(shape):
            if isinstance(shape, own_way):
                return shape.transformed(m)
            if type(shape) in _OCC_SHAPES and shape.ShapeType() == occ.EDGE:
                # no face to lose its surface, which is what _gtransform
                # asks about for longer than the transform takes
                clean(shape)
                result = BRepBuilderAPI_GTransform(shape, gt, True)
                if not result.IsDone():
                    raise GeometryError("Non-uniform transform failed")
                return result.Shape()
            return _gtransform(shape, gt)
        return move
    trsf, rigid, location = found
    # a curve turned or moved keeps its geometry under a new location (see
    # _apply_trsf), asked for here with no more than that to ask
    curves = ({occ.EDGE: occ.TopoDS.Edge_s, occ.WIRE: occ.TopoDS.Wire_s}
              if rigid else {})
    # the type of most of them says it already, quicker than the kernel
    typed = ({occ.TopoDS_Edge: occ.TopoDS.Edge_s,
              occ.TopoDS_Wire: occ.TopoDS.Wire_s}
             if rigid else {})

    def move(shape):
        cast = typed.get(type(shape))
        if cast is not None and not shape.IsNull():
            return cast(shape.Moved(location))
        if isinstance(shape, own_way):
            return shape.transformed(m)
        cast = (curves.get(shape.ShapeType())
                if type(shape) in _OCC_SHAPES else None)
        if cast is not None:
            return cast(shape.Moved(location))
        return _apply_trsf(shape, trsf, rigid=rigid, location=location)
    return move


def shift_matrix(offset):
    """The 4x4 matrix that moves by `offset`."""
    import numpy as np
    matrix = np.eye(4)
    matrix[:3, 3] = offset
    return matrix


def is_similarity(matrix) -> bool:
    """Whether a 4x4 matrix keeps shapes in proportion: it moves, turns,
    mirrors and scales alike every way."""
    import numpy as np
    return _similarity_of(np.asarray(matrix, float)) is not None


def runs_straight(shape) -> bool:
    """Whether `shape` is one edge made of straight lines, whose drawn
    points stay exact under any linear map."""
    if type(shape) not in _OCC_SHAPES or shape.ShapeType() != occ.EDGE:
        return False
    adaptor = occ.edge_adaptor(occ.to_edge(shape))
    kind = adaptor.GetType()
    return (kind == occ.GeomAbs_CurveType.GeomAbs_Line
            or (kind == occ.GeomAbs_CurveType.GeomAbs_BSplineCurve
                and adaptor.Degree() == 1))


def placed(shape, matrix):
    """`shape` under `matrix`, its geometry shared under a new location
    when the matrix only turns and moves: for geometry nobody edits on its
    own, as a text's outlines, which were copied whole on every move."""
    import numpy as np
    found = _similarity_of(np.asarray(matrix, float))
    if found is not None and found[1] and blocks.shareable(shape):
        return blocks.moved(shape, found[0], found[2])
    return apply_matrix(shape, matrix)


def curve_endpoints(shape) -> tuple[Point, Point]:
    """(start, end) of an open edge or wire."""
    st = shape.ShapeType()
    if st == occ.EDGE:
        ad = occ.edge_adaptor(occ.to_edge(shape))
        p0 = ad.Value(ad.FirstParameter())
        p1 = ad.Value(ad.LastParameter())
        return ((p0.X(), p0.Y(), p0.Z()), (p1.X(), p1.Y(), p1.Z()))
    if st == occ.WIRE:
        from OCP.BRep import BRep_Tool
        from OCP.TopExp import TopExp
        from OCP.TopoDS import TopoDS_Vertex
        v1, v2 = TopoDS_Vertex(), TopoDS_Vertex()
        TopExp.Vertices_s(occ.to_wire(shape), v1, v2)
        p0 = BRep_Tool.Pnt_s(v1)
        p1 = BRep_Tool.Pnt_s(v2)
        return ((p0.X(), p0.Y(), p0.Z()), (p1.X(), p1.Y(), p1.Z()))
    raise GeometryError("Not a curve")


def close_curve(shape) -> TopoDS_Shape:
    """Close an open curve with a straight segment start-to-end."""
    if is_closed_curve(shape):
        raise GeometryError("Curve is already closed")
    a, b = curve_endpoints(shape)
    import math
    if math.dist(a, b) < tol() * 0.1:
        raise GeometryError("Curve ends already coincide")
    return join_curves([shape, make_line(b, a)])


def is_closed_curve(shape) -> bool:
    st = shape.ShapeType()
    if st == occ.EDGE:
        ad = occ.edge_adaptor(occ.to_edge(shape))
        p0 = ad.Value(ad.FirstParameter())
        p1 = ad.Value(ad.LastParameter())
        return p0.Distance(p1) < tol() * 0.1
    if st == occ.WIRE:
        return occ.to_wire(shape).Closed()
    return False


# --- surfaces ---------------------------------------------------------------

def extrude(shape, direction: Point, distance: float,
            cap: bool = False) -> TopoDS_Shape:
    """Extrude a curve into a surface (or a capped solid if closed+cap), a
    surface into a solid. A polysurface makes one solid, with no walls left
    inside where its faces meet. What would come out flat is refused."""
    d = _dir(direction)
    if abs(float(distance)) < tight():
        raise GeometryError("The extrusion needs a distance")
    if sweep_adds_nothing(shape, direction):
        raise GeometryError("This lies along the extrusion direction, so "
                            "extruding it would add nothing")
    vec = gp_Vec(d.X(), d.Y(), d.Z()).Multiplied(float(distance))
    base = shape
    sheet = shape_kind(shape) == "surface"
    if sheet and any(_folds_over(f, (d.X(), d.Y(), d.Z()))
                     for f in faces_of(shape)):
        raise GeometryError("This surface curves back on itself along the "
                            "extrusion direction, so the solid would run "
                            "through itself")
    if sheet and len(faces_of(shape)) > 1:
        try:
            whole = _swept_whole(shape, vec)
        except Exception as exc:                           # noqa: BLE001
            raise GeometryError("This polysurface does not extrude into a "
                                "clean solid") from exc
        if whole is None:
            raise GeometryError("This polysurface does not extrude into a "
                                "clean solid")
        return whole
    if cap and is_closed_curve(shape):
        base = planar_face(shape)
    result = BRepPrimAPI_MakePrism(base, vec)
    if not result.IsDone():
        raise GeometryError("Extrusion failed")
    out = result.Shape()
    if sheet and not (is_valid(out) and abs(_rough_volume(out)) > 0):
        raise GeometryError("This surface does not extrude into a clean solid")
    return out


def far_faces(solid, source, offset) -> list[int]:
    """Which faces of `solid`, swept from the surface `source` by `offset`,
    are its far end."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    far = math.sqrt(sum(float(v) ** 2 for v in offset))
    if far < tight():
        return []
    way = [float(v) / far for v in offset]
    there = translate(source, tuple(float(v) for v in offset))
    out = []
    for i, face in enumerate(faces_of(solid)):
        if _sweep_side(face, way) != 1:
            continue
        points = _points_within(face) or [_pnt(face_point_normal(face)[0])]
        near = BRepExtrema_DistShapeShape(
            occ.BRepBuilderAPI_MakeVertex(points[0]).Vertex(), there)
        if near.IsDone() and near.Value() <= tol():
            out.append(i)
    return out


def _swept_whole(shape, vec) -> TopoDS_Shape | None:
    """A polysurface swept along `vec` as one solid, or None when it does
    not come out as a sound one.

    Faces that meet and look the same way along the sweep go together,
    without the walls between them. A face the sweep runs within has no
    thickness to give and is left out: what stands on either side of it is
    joined there.
    """
    import numpy as np
    way = np.array([vec.X(), vec.Y(), vec.Z()]) / vec.Magnitude()
    faces = faces_of(shape)
    sides = [_sweep_side(f, way) for f in faces]
    emap = occ.map_shapes(shape, occ.EDGE)
    along = {}
    for i, face in enumerate(faces):
        for edge in edges_of(face):
            along.setdefault(emap.FindIndex(edge), set()).add(i)
    beside = [set() for _ in faces]
    for near in along.values():
        for i in near:
            beside[i] |= {j for j in near if sides[i] == sides[j] != 0}

    skins, done = [], set()
    for start, side in enumerate(sides):
        if side == 0 or start in done:
            continue
        group, queue = [], [start]
        done.add(start)
        while queue:
            i = queue.pop()
            group.append(faces[i])
            queue += beside[i] - done
            done |= beside[i]
        skins.append(_swept_skin(group, vec))
    if not skins:
        return None
    parts = [_solid_of(skin) for skin in skins]
    if len(parts) == 1:
        solid = parts[0]
    else:
        solid = None
        if len(set(sides) - {0}) == 1:
            level = [f for f, side in zip(faces, sides) if side == 0]
            solid = _joined_at(level, skins, way, sum(map(volume, parts)))
        if solid is None:
            solid = parts[0]
            for part in parts[1:]:
                solid = boolean_union(solid, part)
            solid = unwrap_compound(merge_coplanar_faces(solid))
    if shape_kind(solid) != "solid" or not is_valid(solid):
        return None
    if len(parts) == 1:
        return solid
    # a boolean can lose a piece and still hand back a valid solid
    sizes = [abs(volume(p)) for p in parts]
    got = volume(solid)
    if not max(sizes) * (1 - 1e-4) <= got <= sum(sizes) * (1 + 1e-4):
        return None
    if len(set(sides) - {0}) == 1 and not math.isclose(got, sum(sizes),
                                                       rel_tol=1e-4):
        return None
    return solid


def _joined_at(level: list, skins: list, way, want: float):
    """Solids given by their skins, side by side with flat walls against
    each other in the planes of the `level` faces, as one; None unless it
    closes and holds the volume `want`.

    The walls are taken from each other in their plane and the rest sewn:
    uniting the solids fails where a vault's curved faces run into its
    walls at a tangent.
    """
    import numpy as np

    from .coplanar import _flat_side
    planes = []
    for face in level:
        flat = _flat_side(face, tol())
        if flat is None:
            return None
        n = flat.normal - way * (flat.normal @ way)
        planes.append((flat.origin, n / np.linalg.norm(n)))
    sewn = _sewn_across(planes, [f for skin in skins for f in skin], want)
    return sewn and sewn[0]


def _sewn_across(planes: list, rest: list, want: float):
    """The faces `rest` of solids standing against each other in `planes`
    (an origin and a normal each) as one shape, and whether more than two
    faces meet at an edge of it; None unless it closes on the volume
    `want`."""
    import numpy as np
    from OCP.Geom import Geom_Plane

    from .coplanar import _flat_side, _laid_on
    from .occ import BRepBuilderAPI_Sewing
    for origin, n in planes:
        sheets = {s: Geom_Plane(occ.gp_Pnt(*origin.tolist()),
                                occ.gp_Dir(*(s * n).tolist()))
                  for s in (1, -1)}
        walls, others = {1: [], -1: []}, []
        for f in rest:
            side = _flat_side(f, tol())
            if side is None or abs(side.normal @ n) < 1 - 1e-6 or np.abs(
                    (side.points - origin) @ n).max() > tol():
                others.append(f)
                continue
            s = 1 if side.normal @ n > 0 else -1
            walls[s].append(_laid_on(sheets[s], f))
        if walls[1] and walls[-1]:
            rest = (others + _less(walls[1], walls[-1], sheets[1])
                    + _less(walls[-1], walls[1], sheets[-1]))
    sew = BRepBuilderAPI_Sewing(tol())
    for f in rest:
        sew.Add(f)
    sew.Perform()
    solids = [_solid_of(faces_of(s)) for s in joined_pieces(sew.SewedShape())]
    if sew.NbFreeEdges() or not math.isclose(
            sum(map(_rough_volume, solids)), want, rel_tol=1e-4):
        return None
    return (solids[0] if len(solids) == 1 else make_compound(solids),
            sew.NbMultipleEdges() > 0)


def _less(faces: list, taken: list, plane) -> list:
    """Faces on `plane` without the part `taken` covers, in one piece each
    where they touch."""
    from .coplanar import _laid_on
    turned = [_laid_on(plane, occ.to_face(f.Reversed())) for f in taken]
    # copies, since a boolean widens the tolerances of what it is given
    out = boolean_difference(copy_shape(make_compound(faces)),
                             copy_shape(make_compound(turned)))
    try:
        return faces_of(merge_coplanar_faces(out))
    except Exception:                                      # noqa: BLE001
        return faces_of(out)                  # in more pieces, but all there


def _sweep_side(face, way) -> int:
    """Which side of `face` a sweep along `way` leaves by, 1 for the one it
    faces and -1 for its back, or 0 when the sweep runs within it."""
    from OCP.TopAbs import TopAbs_Orientation
    most = max(_sweep_leans(face, way), key=abs, default=0.0)
    if abs(most) < 1e-6:
        return 0
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        most = -most
    return 1 if most > 0 else -1


def _folds_over(face, way) -> bool:
    """Does a sweep along `way` leave by both sides of `face`, as with a
    tube pushed sideways?"""
    leans = _sweep_leans(face, way)
    if not leans or min(leans) > -1e-3 or max(leans) < 1e-3:
        return False
    # only now the dearer question of which of them lie within the trim
    leans = _sweep_leans(face, way, inside=True)
    return bool(leans) and min(leans) < -1e-3 and max(leans) > 1e-3


def _sweep_leans(face, way, inside: bool = False) -> list:
    """How far the normal of the surface under `face` leans along `way`, at
    points across it, or only at those within its trim."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_State
    surf = BRepAdaptor_Surface(face)
    trim = BRepTopAdaptor_FClass2d(face, 1e-9) if inside else None
    u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
    v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
    out = []
    for a in (0.1, 0.3, 0.5, 0.7, 0.9):
        for b in (0.1, 0.3, 0.5, 0.7, 0.9):
            u, v = u0 + a * (u1 - u0), v0 + b * (v1 - v0)
            if trim is not None and (trim.Perform(gp_Pnt2d(u, v))
                                     != TopAbs_State.TopAbs_IN):
                continue
            props = BRepLProp_SLProps(surf, u, v, 1, 1e-9)
            if props.IsNormalDefined():
                n = props.Normal()
                out.append(n.X() * way[0] + n.Y() * way[1] + n.Z() * way[2])
    return out


def _swept_skin(faces: list, vec) -> list:
    """The outside of what faces that share edges sweep. The kernel makes a
    solid of each; a wall between two of them belongs to both, the skin to
    one."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Shell
    builder = BRep_Builder()
    sheet = TopoDS_Shell()
    builder.MakeShell(sheet)
    for face in faces:
        builder.Add(sheet, face)
    swept = BRepPrimAPI_MakePrism(sheet, vec).Shape()
    inside_out = _rough_volume(swept) < 0
    swept = faces_of(swept)
    fmap = occ.TopTools_IndexedMapOfShape()
    index = [fmap.Add(f) for f in swept]
    skin = [f for f, i in zip(swept, index) if index.count(i) == 1]
    return [occ.to_face(f.Reversed()) for f in skin] if inside_out else skin


def _solid_of(faces: list) -> TopoDS_Shape:
    """The solid that faces sharing their edges close off."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Shell

    from .occ import BRepBuilderAPI_MakeSolid
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for face in faces:
        builder.Add(shell, face)
    shell.Closed(True)
    solid = BRepBuilderAPI_MakeSolid(shell).Solid()
    if _rough_volume(solid) < 0:
        solid = occ.to_solid(solid.Reversed())
    return solid


def _contour_face(shape) -> TopoDS_Shape:
    """The face a closed planar curve bounds. A curve that crosses itself,
    as font outlines often do where a stem meets a bowl, makes no valid
    face; it is filled the way type is rasterised instead, by the nonzero
    winding rule."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    face = planar_face(shape)
    if BRepCheck_Analyzer(face).IsValid():
        return face
    try:
        return _untangled(shape, face)
    except Exception:                                      # noqa: BLE001
        return face


def _untangled(shape, face) -> TopoDS_Shape:
    """`face`'s self-crossing boundary cut into the cells it encloses, the
    ones it winds round kept and merged."""
    from OCP.BOPTools import BOPTools_AlgoTools3D
    from OCP.BRep import BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.ElSLib import ElSLib
    from OCP.GeomAdaptor import GeomAdaptor_Surface
    from OCP.IntTools import IntTools_Context
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.gp import gp_Pnt, gp_Pnt2d
    import numpy as np
    from .tessellate import _edge_polyline

    plane = GeomAdaptor_Surface(BRep_Tool.Surface_s(face)).Plane()
    wire = occ.to_wire(to_wire(shape))
    lo, hi = bbox(wire)
    reach = math.dist(lo, hi) + 1.0

    def uv(p):
        u, v = ElSLib.Parameters_s(plane, p)
        return u, v

    ring = []
    explorer = BRepTools_WireExplorer(wire)
    while explorer.More():
        edge = explorer.Current()
        pts = _edge_polyline(edge, reach * 1e-4)
        if pts is not None and len(pts) >= 2:
            if edge.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                pts = pts[::-1]
            ring.extend(uv(gp_Pnt(*map(float, p))) for p in pts)
        explorer.Next()
    ring = np.asarray(ring, float)
    if len(ring) < 3:
        raise GeometryError("Nothing to untangle")
    a, b = ring, np.roll(ring, -1, axis=0)

    def winding(x, y):
        up = (a[:, 1] <= y) & (b[:, 1] > y)
        down = (a[:, 1] > y) & (b[:, 1] <= y)
        side = ((b[:, 0] - a[:, 0]) * (y - a[:, 1])
                - (x - a[:, 0]) * (b[:, 1] - a[:, 1]))
        return int(np.sum(up & (side > 0)) - np.sum(down & (side < 0)))

    (u0, v0), (u1, v1) = ring.min(axis=0) - reach, ring.max(axis=0) + reach
    sheet = BRepBuilderAPI_MakeFace(plane, u0, u1, v0, v1).Face()
    splitter = BRepAlgoAPI_Splitter()
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(sheet)
    # each edge on its own: a single shape's crossings with itself are
    # not looked for
    for edge in edges_of(wire):
        tools.Append(edge)
    splitter.SetArguments(args)
    splitter.SetTools(tools)
    splitter.Build()
    if not splitter.IsDone():
        raise GeometryError("Could not cut the curve where it crosses itself")
    context = IntTools_Context()
    kept = []
    for cell in faces_of(splitter.Shape()):
        p, p2 = gp_Pnt(), gp_Pnt2d()
        if BOPTools_AlgoTools3D.PointInFace_s(cell, p, p2, context) != 0:
            continue
        if winding(*uv(p)):
            kept.append(cell)
    if not kept:
        raise GeometryError("The curve encloses nothing")
    merged = merge_planar_regions(kept)
    only = faces_of(merged)
    return only[0] if len(only) == 1 else merged


def _planar_region_items(shapes: list) -> list[tuple[int, TopoDS_Shape]]:
    """Filled regions described by closed planar boundary curves.

    A boundary inside another boundary is a hole.  A boundary inside that
    hole is material again, following the usual even-odd profile rule.  The
    source index keeps independently extruded regions in selection order.
    """
    faces = [_contour_face(shape) for shape in shapes]
    areas = [surface_area(face) for face in faces]
    boxes = [bbox(face) for face in faces]
    containers = [[] for _ in faces]
    gap = tol()

    def apart(a, b):
        return any(a[1][k] < b[0][k] - gap or b[1][k] < a[0][k] - gap
                   for k in range(3))

    # Only boundaries whose boxes meet can contain one another; testing
    # every pair with a boolean made a line of text quadratic to fill.
    for inner, inner_face in enumerate(faces):
        for outer, outer_face in enumerate(faces):
            if inner == outer or areas[outer] <= areas[inner] * (1.0 + 1e-9):
                continue
            if apart(boxes[inner], boxes[outer]):
                continue
            try:
                common = boolean_intersection(inner_face, outer_face)
            except GeometryError:
                continue
            if math.isclose(surface_area(common), areas[inner],
                            rel_tol=1e-7, abs_tol=tol() ** 2):
                containers[inner].append(outer)

    parents = [min(cs, key=areas.__getitem__) if cs else None
               for cs in containers]
    regions = []
    for index, face in enumerate(faces):
        if len(containers[index]) % 2:
            continue
        region = face
        for child, parent in enumerate(parents):
            if parent == index:
                region = boolean_difference(region, faces[child])
        regions.append((index, region))
    return regions


def planar_regions(shapes: list) -> list[TopoDS_Shape]:
    """Planar faces bounded by one or more closed curves, including holes."""
    return [face for _index, face in _planar_region_items(shapes)]


def extrude_profiles(shapes: list, direction: Point, distance: float,
                     cap: bool = False) -> list[TopoDS_Shape]:
    """Extrude several curves, treating nested capped curves as one profile."""
    from .text_object import TextShape
    from .dimension import DimensionShape
    from .level import LevelShape
    shapes = [curve for shape in shapes
              for curve in (shape.to_curves()
                            if isinstance(shape, (TextShape, DimensionShape,
                                                  LevelShape))
                            else [shape])]
    if not cap:
        return [extrude(shape, direction, distance, cap=False)
                for shape in shapes]

    closed = [(index, shape) for index, shape in enumerate(shapes)
              if is_closed_curve(shape)]
    outputs = [(index, extrude(shape, direction, distance, cap=False))
               for index, shape in enumerate(shapes)
               if not is_closed_curve(shape)]
    if closed:
        positions, closed_shapes = zip(*closed)
        outputs.extend(
            (positions[index], extrude(face, direction, distance, cap=False))
            for index, face in _planar_region_items(list(closed_shapes)))
    return [shape for _index, shape in sorted(outputs, key=lambda item: item[0])]


def extrude_tapered(shapes: list, direction: Point, distance: float,
                    angle_deg: float) -> list[TopoDS_Shape]:
    """Closed planar curves or flat surfaces extruded into solids whose
    sides lean in by `angle_deg` towards the far end, the way a mould
    wants them: the base stays as drawn and holes widen as the outside
    narrows. A negative angle flares the sides out instead."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
    from OCP.gp import gp_Pln
    if not -90.0 < float(angle_deg) < 90.0:
        raise GeometryError("The draft angle must lie between -90 and 90")
    flat = []
    for shape in shapes:
        kind = shape_kind(shape)
        if kind == "curve" and not is_closed_curve(shape):
            raise GeometryError("Only closed curves can be extruded tapered")
        if kind == "surface":
            if flat_normal(shape) is None:
                raise GeometryError(
                    "Only flat surfaces can be extruded tapered")
            # a plane drawn corner to corner is a flat Bezier patch, whose
            # sides the kernel cannot lean
            shape = flat_faces_as_planes(shape)
        flat.append(shape)
    solids = extrude_profiles(flat, direction, distance, cap=True)
    if abs(angle_deg) < 1e-9:
        return solids
    d = [float(v) for v in direction]
    reach = math.sqrt(sum(v * v for v in d))
    pull = tuple(v / reach * (1 if distance > 0 else -1) for v in d)
    angle = math.radians(float(angle_deg))
    out = []
    for solid in solids:
        # a prism's centroid sits halfway up, so the base is half a length back
        mid = centroid(solid)
        neutral = gp_Pln(_pnt(tuple(m - abs(distance) / 2 * u
                                    for m, u in zip(mid, pull))), _dir(pull))
        da = BRepOffsetAPI_DraftAngle(solid)
        for face in faces_of(solid):
            try:
                n = face_normal(face)
                if abs(abs(sum(a * b for a, b in zip(n, pull))) - 1) < 1e-9:
                    continue                                    # a cap
            except GeometryError:
                pass
            da.Add(face, _dir(pull), angle, neutral)
            if not da.AddDone():
                raise GeometryError("A side of this outline cannot be tapered")
        da.Build()
        if not da.IsDone() or da.Shape().IsNull():
            raise GeometryError("Tapering that steeply breaks the solid")
        result = unwrap_compound(da.Shape())
        if (abs(volume(result)) < tight()
                or not BRepCheck_Analyzer(result).IsValid()
                or not _sides_lean(result, pull, angle)):
            raise GeometryError("Tapering that steeply breaks the solid")
        out.append(result)
    return out


def _sides_lean(solid, pull, angle) -> bool:
    """Whether every side of a tapered solid leans the way it was drafted.
    A cone drafted past its tip comes back valid but as an hourglass, its
    upper half leaning the wrong way."""
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt, gp_Vec
    want = math.sin(angle)
    for face in faces_of(solid):
        try:
            n = face_normal(face)
            if abs(abs(sum(a * b for a, b in zip(n, pull))) - 1) < 1e-9:
                continue                                        # a cap
        except GeometryError:
            pass
        u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
        probe = BRepGProp_Face(face)
        for s in (0.05, 0.5, 0.95):
            for t in (0.05, 0.5, 0.95):
                p, vec = gp_Pnt(), gp_Vec()
                probe.Normal(u0 + s * (u1 - u0), v0 + t * (v1 - v0), p, vec)
                size = vec.Magnitude()
                if size < 1e-12:
                    continue
                lean = (vec.X() * pull[0] + vec.Y() * pull[1]
                        + vec.Z() * pull[2]) / size
                if lean * want < 0.5 * want * want:
                    return False
    return True


def _leans(face, pull) -> list:
    """How far the face's outward normal points along `pull`, sampled over
    the face: 0 on a vertical wall, 1 on a cap facing the pull."""
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt, gp_Vec
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    probe = BRepGProp_Face(face)
    out = []
    for s in (0.05, 0.25, 0.5, 0.75, 0.95):
        for t in (0.05, 0.25, 0.5, 0.75, 0.95):
            p, vec = gp_Pnt(), gp_Vec()
            probe.Normal(u0 + s * (u1 - u0), v0 + t * (v1 - v0), p, vec)
            size = vec.Magnitude()
            if size > 1e-12:
                out.append((vec.X() * pull[0] + vec.Y() * pull[1]
                            + vec.Z() * pull[2]) / size)
    return out


def _span_along(shape, pull) -> tuple:
    """(lowest, highest) of a shape along the unit direction `pull`, read
    from the geometry turned upright rather than from a skewed box."""
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, pull[2]))))
    upright = shape
    if tilt > 1e-9:
        axis = (pull[1], -pull[0], 0.0)
        if math.hypot(axis[0], axis[1]) < 1e-12:
            axis = (1.0, 0.0, 0.0)
        upright = rotate(shape, (0.0, 0.0, 0.0), axis, tilt)
    (_x0, _y0, lo), (_x1, _y1, hi) = bbox(upright)
    return lo, hi


def draft_solid(shape, pull: Point, angle_deg: float,
                neutral="Bottom", faces=None) -> tuple:
    """Every side of a solid that stands steeper than `angle_deg` to the
    pull direction leant to exactly that angle in one go, so the whole part
    comes out of a mould along `pull`. Each side keeps its own foot
    ("Bottom": it gets smaller towards its top) or its own top edge ("Top":
    it gets bigger towards its foot), so a boss standing on a plate keeps
    the outline it meets the plate with. A point as `neutral` is one
    neutral plane through it, square to the pull, where every side keeps
    its size. Faces the kernel cannot lean stay as they were.

    `faces`, a list of face indices, leans only those, steep or not; a
    face square to the pull, such as a cap, cannot lean and is skipped.

    Returns (result, faces drafted, faces left as they were)."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
    from OCP.gp import gp_Pln
    if not 0.0 < float(angle_deg) < 90.0:
        raise GeometryError("The draft angle must lie between 0 and 90")
    if shape_kind(shape) != "solid":
        raise GeometryError("Only closed solids can be drafted")
    size = math.sqrt(sum(float(v) * float(v) for v in pull))
    if size < 1e-12:
        raise GeometryError("The pull direction has no length")
    pull = tuple(float(v) / size for v in pull)
    angle = math.radians(float(angle_deg))
    want = math.sin(angle)
    steep, skipped = [], 0
    if faces is not None:
        every = faces_of(shape)
        for i in sorted(set(int(i) for i in faces)):
            if not 0 <= i < len(every):
                continue
            leans = _leans(every[i], pull)
            if leans and min(abs(v) for v in leans) > 1 - 1e-6:
                skipped += 1                         # a cap cannot lean
            else:
                steep.append(every[i])
    else:
        for face in faces_of(shape):
            leans = _leans(face, pull)
            if leans and max(abs(v) for v in leans) < want * (1 - 1e-6):
                steep.append(face)
    if not steep:
        if faces is not None:
            raise GeometryError("None of the picked faces can lean "
                                "along that pull")
        return shape, 0, 0
    fixed = None
    if not isinstance(neutral, str):
        fixed = gp_Pln(_pnt(tuple(float(v) for v in neutral)), _dir(pull))
    da = BRepOffsetAPI_DraftAngle(shape)
    drafted = []
    for face in steep:
        if any(face.IsSame(f) for f in drafted):
            continue
        try:
            if fixed is not None:
                plane = fixed
            else:
                lo, hi = _span_along(face, pull)
                level = lo if neutral == "Bottom" else hi
                plane = gp_Pln(_pnt(tuple(level * u for u in pull)),
                               _dir(pull))
            da.Add(face, _dir(pull), angle, plane)
            ok = da.AddDone()
        except Exception:                    # noqa: BLE001
            ok = False
        if ok:
            drafted.append(face)
        else:
            da.Remove(face)
            skipped += 1
    if not drafted:
        raise GeometryError("None of the sides can be leant by the kernel")
    try:
        da.Build()
    except Exception as exc:                 # noqa: BLE001
        raise GeometryError("Drafting that steeply breaks the solid") from exc
    if not da.IsDone() or da.Shape().IsNull():
        raise GeometryError("Drafting that steeply breaks the solid")
    result = unwrap_compound(da.Shape())
    if (abs(volume(result)) < tight()
            or not BRepCheck_Analyzer(result).IsValid()):
        raise GeometryError("Drafting that steeply breaks the solid")
    # A cone drafted past its tip comes back valid but as an hourglass.
    # The moved face is read as it sits in the result, which knows its
    # outward side; ModifiedShape alone may hand it back reversed.
    moved = [da.ModifiedShape(face) for face in drafted]
    for face in faces_of(result):
        if (any(face.IsSame(m) for m in moved if not m.IsNull())
                and min(_leans(face, pull)) < 0.5 * want):
            raise GeometryError("Drafting that steeply breaks the solid")
    return result, len(drafted), skipped


def extrude_tapered_upto(shapes: list, direction: Point, distance: float,
                         angle_deg: float) -> tuple[list, float]:
    """`extrude_tapered` as far as `distance` or, where the sides would run
    into each other before that, as far as they still make a solid.
    Returns (solids, the distance reached)."""
    try:
        return extrude_tapered(shapes, direction, distance,
                               angle_deg), distance
    except GeometryError as exc:
        failure = exc
    if not -90.0 < float(angle_deg) < 90.0 or abs(distance) < 1e-9:
        raise failure
    sign = 1.0 if distance > 0 else -1.0
    good, bad, best = 0.0, abs(distance), None
    for _ in range(24):
        mid = (good + bad) / 2
        try:
            best = extrude_tapered(shapes, direction, sign * mid, angle_deg)
            good = mid
        except GeometryError:
            bad = mid
    if best is None:
        raise failure
    return [drop_sliver_faces(s) for s in best], sign * good


def drop_sliver_faces(shape) -> TopoDS_Shape:
    """`shape` without the faces that have shrunk to almost a line or a
    point, its neighbours extended to close over where they were: the cap
    left on a taper run to its peak becomes the ridge or the tip itself.
    Hands `shape` back as it was when the kernel cannot do that cleanly."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
    from OCP.BRepCheck import BRepCheck_Analyzer
    lo, hi = bbox(shape)
    span = math.dist(lo, hi)
    slivers = []
    for face in faces_of(shape):
        area = occ.surface_properties(face).Mass()
        rim = occ.linear_properties(face).Mass()
        if rim > 0 and 2 * area / rim < 1e-5 * span:
            slivers.append(face)
    if not slivers:
        return shape
    df = BRepAlgoAPI_Defeaturing()
    df.SetShape(shape)
    for face in slivers:
        df.AddFaceToRemove(face)
    df.SetRunParallel(False)
    try:
        df.Build()
    except Exception:                                      # noqa: BLE001
        return shape
    if not df.IsDone() or df.Shape().IsNull():
        return shape
    # where several sides close over a tip they miss each other by a hair
    from OCP.ShapeFix import ShapeFix_Wireframe
    fw = ShapeFix_Wireframe(df.Shape())
    fw.SetPrecision(1e-5 * span)
    fw.ModeDropSmallEdges = True
    fw.FixSmallEdges()
    out = unwrap_compound(fw.Shape())
    # the neighbours may only close over a crumb, never grow somewhere new
    before = abs(volume(shape))
    if (not BRepCheck_Analyzer(out).IsValid()
            or abs(abs(volume(out)) - before) > 1e-4 * before):
        return shape
    return out


def _loose_curves_of(shape):
    """The separate curves inside a compound, or None if this is a single
    curve that can answer for itself. A compound holding exactly one wire or
    edge is that curve, so it answers directly rather than by recursion."""
    if shape.ShapeType() != occ.COMPOUND:
        return None
    from OCP.TopoDS import TopoDS_Iterator
    kids = []
    it = TopoDS_Iterator(shape)
    while it.More():
        kids.append(it.Value())
        it.Next()
    if len(kids) == 1 and kids[0].ShapeType() in (occ.WIRE, occ.EDGE):
        return None
    return kids


def sweep_adds_nothing(shape, direction: Point) -> bool:
    """Would extruding this shape that way leave it as flat as it started?

    A straight line swept along its own length is a longer line, and a flat
    surface swept within its own plane is that surface again: the prism is
    in the file but there is nothing of it to see, and nobody dragged for
    it. The gumball asks this once per axis so it only offers to grow a
    thing where growing it makes something.

    A bent curve has somewhere to go whichever way it is pushed, so the
    answer for it is always no, and so it is for a solid, which is not
    something a sweep can flatten.
    """
    d = [float(v) for v in direction]
    reach = math.sqrt(sum(v * v for v in d))
    if reach < 1e-9:
        return True                       # no sweep at all
    d = [v / reach for v in d]
    kind = shape_kind(shape)
    if kind == "curve":
        # One object can hold many separate curves: make2d hands back a
        # dozen loose edges in one, and so does exploding linework out of a
        # DXF. `shape_kind` rightly calls that a curve, but there is no one
        # pair of endpoints to measure, so ask each piece. Nothing is added
        # only if nothing any of them does adds anything.
        pieces = _loose_curves_of(shape)
        if pieces is not None:
            return all(sweep_adds_nothing(p, direction) for p in pieces)
        a, b = curve_endpoints(shape)
        span = [b[i] - a[i] for i in range(3)]
        chord = math.sqrt(sum(v * v for v in span))
        if chord < 1e-9:
            return False                  # closed, or a point: not straight
        if abs(curve_length(shape) - chord) > 1e-6 * chord:
            return False                  # bent, so the sweep is a surface
        u = [v / chord for v in span]
        cross = (u[1] * d[2] - u[2] * d[1], u[2] * d[0] - u[0] * d[2],
                 u[0] * d[1] - u[1] * d[0])
        return math.sqrt(sum(v * v for v in cross)) < 1e-6
    if kind == "surface":
        # Face by face as they come, not faces_of: the gumball asks this
        # while it paints, and a converted mesh has a hundred thousand faces
        # where the first one usually answers.
        exp = TopExp_Explorer(shape, occ.FACE)
        if not exp.More():
            return False
        while exp.More():
            try:
                n = face_normal(occ.to_face(exp.Current()))
            except GeometryError:
                # flat but kept as NURBS, as Rhino does, or a curved wall
                # that stands along the sweep
                if _sweep_side(occ.to_face(exp.Current()), d) != 0:
                    return False
                exp.Next()
                continue
            if abs(sum(n[i] * d[i] for i in range(3))) > 1e-6:
                return False
            exp.Next()
        return True
    return False


def revolve(shape, axis_point: Point, axis_dir: Point,
            angle_deg: float = 360.0) -> TopoDS_Shape:
    ax = gp_Ax1(_pnt(axis_point), _dir(axis_dir))
    result = BRepPrimAPI_MakeRevol(shape, ax, math.radians(float(angle_deg)))
    if not result.IsDone():
        raise GeometryError("Revolve failed")
    return result.Shape()


def loft(profiles: list, solid: bool = False, ruled: bool = False) -> TopoDS_Shape:
    if len(profiles) < 2:
        raise GeometryError("Loft needs at least 2 profile curves")
    lofter = BRepOffsetAPI_ThruSections(solid, ruled, tol() * 0.01)
    for p in profiles:
        lofter.AddWire(occ.to_wire(to_wire(p)))
    lofter.Build()
    if not lofter.IsDone():
        raise GeometryError("Loft failed")
    return lofter.Shape()


def sweep1(profile, rail) -> TopoDS_Shape:
    result = BRepOffsetAPI_MakePipe(occ.to_wire(to_wire(rail)), to_wire(profile))
    if not result.IsDone():
        raise GeometryError("Sweep failed")
    return result.Shape()


def planar_face(shape) -> TopoDS_Shape:
    """Planar surface from a closed planar curve."""
    if not is_closed_curve(shape):
        raise GeometryError("Curve must be closed to make a planar surface")
    wire = occ.to_wire(to_wire(shape))
    mk = BRepBuilderAPI_MakeFace(wire, True)
    if not mk.IsDone():
        raise GeometryError("Planar surface failed (curve may be non-planar)")
    return mk.Face()


def corner_surface(points) -> TopoDS_Shape:
    """A surface spanned by 3 or 4 corners, taken in order round its edge.

    Three make a flat triangle. Four make a bilinear patch, untrimmed, so
    four corners that do not lie in one plane still give a surface and its
    control points are the corners themselves.
    """
    pts = [_pnt(p) for p in points]
    if len(pts) not in (3, 4):
        raise GeometryError("A corner surface needs 3 or 4 points")
    for i in range(len(pts)):
        if pts[i].Distance(pts[i - 1]) < tight():
            raise GeometryError("Two corners are in the same place")
    span = gp_Vec(pts[0], pts[1]).Crossed(gp_Vec(pts[0], pts[2]))
    if span.Magnitude() < tight() ** 2:
        raise GeometryError("The corners lie on one line")
    if len(pts) == 3:
        return planar_face(make_polyline(
            [(p.X(), p.Y(), p.Z()) for p in pts], closed=True))
    from OCP.Geom import Geom_BezierSurface
    from OCP.TColgp import TColgp_Array2OfPnt
    poles = TColgp_Array2OfPnt(1, 2, 1, 2)
    poles.SetValue(1, 1, pts[0])
    poles.SetValue(2, 1, pts[1])
    poles.SetValue(2, 2, pts[2])
    poles.SetValue(1, 2, pts[3])
    mk = BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles), tight())
    if not mk.IsDone():
        raise GeometryError("Corner surface failed")
    return mk.Face()


def offset_curve(shape, distance: float, normal=None) -> TopoDS_Shape:
    """Offset a planar curve by a distance (sign picks the side).

    A straight line lies in no plane of its own, so it is offset in the
    plane with `normal`, the active CPlane's, when one is given.

    Corners stay sharp: the segments are extended until they meet rather
    than joined by an arc, so a rectangle offsets to a rectangle. Rounding
    them is a fillet, done afterwards if wanted.

    The sharp join gives up where a spline meets another segment at an
    angle, or at a corner too sharp to extend, and still says it is done:
    it hands back nothing, an open curve for a closed one, or a piece of
    the curve. A sharp corner is never shorter than an arc round the same
    corner, so the offset with arcs is the yardstick, and the one used when
    the sharp one comes back short.
    """
    line = _offset_straight(shape, distance, normal)
    if line is not None:
        return line
    ring = _offset_circle(shape, distance)
    if ring is not None:
        return ring
    poly = _offset_polyline(shape, distance, normal)
    if poly is not None:
        return poly
    from .occ import GeomAbs_JoinType
    wire = occ.to_wire(to_wire(shape))
    closed = is_closed_curve(shape)
    sharp = _offset_wire(wire, distance, GeomAbs_JoinType.GeomAbs_Intersection,
                         closed)
    rounded = _offset_wire(wire, distance, GeomAbs_JoinType.GeomAbs_Arc,
                           closed)
    if sharp is None and rounded is None:
        raise GeometryError("Offset failed (curve must be planar)")
    nothing = "Offset leaves nothing of the curve at that distance"
    # Offset in past its middle, a curve is gone, though a sharp join can
    # still leave a speck of a corner there.
    if rounded is not None and rounded[1] == 0:
        raise GeometryError(nothing)
    usable = [made for made in (sharp, rounded) if made is not None and made[1]]
    if not usable:
        raise GeometryError(nothing)
    if len(usable) == 2 and sharp[1] < rounded[1] * (1 - 1e-6):
        return rounded[0]
    return usable[0][0]


def _straight_run(shape):
    """A curve's two ends and its direction when it runs straight from one
    to the other, else None."""
    a, b = curve_endpoints(shape)
    span = math.dist(a, b)
    if span < tight() or abs(curve_length(shape) - span) > tight():
        return None
    return a, b, tuple((q - p) / span for p, q in zip(a, b))


def _offset_straight(shape, distance: float, normal):
    """A straight curve moved sideways in the plane with `normal`, or None
    when it isn't straight or no plane was given."""
    if normal is None:
        return None
    straight = _straight_run(shape)
    if straight is None:
        return None
    d, n = straight[2], normal
    side = _unit_or_none((n[1] * d[2] - n[2] * d[1],
                          n[2] * d[0] - n[0] * d[2],
                          n[0] * d[1] - n[1] * d[0]))
    if side is None:
        raise GeometryError(
            "Offset failed (the line is perpendicular to the CPlane)")
    return translate(shape, tuple(distance * c for c in side))


def _offset_circle(shape, distance: float):
    """A whole circle grown outward by `distance`, or None for any other
    curve. Drawn here, as the kernel brings the program down offsetting a
    lone circle to a radius under 1."""
    edges = edges_of(shape)
    if len(edges) != 1 or not is_closed_curve(shape):
        return None
    from OCP.GeomAbs import GeomAbs_CurveType
    ad = occ.edge_adaptor(edges[0])
    if ad.GetType() != GeomAbs_CurveType.GeomAbs_Circle:
        return None
    circ = ad.Circle()
    radius = circ.Radius() + distance
    if radius < tight():
        raise GeometryError(
            "Offset leaves nothing of the curve at that distance")
    return BRepBuilderAPI_MakeEdge(gp_Circ(circ.Position(), radius)).Edge()


def _polyline_corners(shape):
    """A curve of straight pieces as its corners in walking order, or None
    for a curve with anything bent in it."""
    from OCP.GeomAbs import GeomAbs_CurveType
    from OCP.TopAbs import TopAbs_Orientation
    try:
        edges = _ordered_edges(shape)
    except GeometryError:
        return None
    pts = []
    for edge in edges:
        ad = occ.edge_adaptor(edge)
        first, last = ad.FirstParameter(), ad.LastParameter()
        kind = ad.GetType()
        if kind == GeomAbs_CurveType.GeomAbs_Line:
            params = [first, last]
        elif (kind == GeomAbs_CurveType.GeomAbs_BSplineCurve
              and ad.BSpline().Degree() == 1):
            bs = ad.BSpline()
            params = [first] + [bs.Knot(k) for k in range(1, bs.NbKnots() + 1)
                                if first < bs.Knot(k) < last] + [last]
        else:
            return None
        piece = [pnt_tuple(ad.Value(u)) for u in params]
        if edge.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
            piece.reverse()
        if pts and math.dist(pts[-1], piece[0]) > tight():
            if math.dist(pts[-1], piece[-1]) > tight():
                return None
            piece.reverse()
        for q in piece:
            if not pts or math.dist(pts[-1], q) > tight():
                pts.append(q)
    return pts


def _offset_polyline(shape, distance: float, normal):
    """A curve of straight pieces offset with its corners kept sharp, or
    None to leave it to the kernel.

    Each piece moves out on its own line and meets its neighbours where
    the lines cross. A piece shorter than the distance on the inside of
    its corners turns round on the way out: it is dropped and its
    neighbours meet instead, as Rhino does. The kernel instead lost the
    rest of the curve there, sharp or rounded."""
    import numpy as np
    pts = _polyline_corners(shape)
    if pts is None or len(pts) < 2:
        return None
    closed = is_closed_curve(shape)
    if closed and math.dist(pts[0], pts[-1]) <= tight():
        pts = pts[:-1]
    plane = offset_plane(shape, normal if normal is not None else (0, 0, 1))
    if plane is None:
        return None
    o, n = (np.asarray(v, float) for v in plane)
    if normal is not None and float(np.dot(n, normal)) < 0:
        n = -n
    P3 = np.asarray(pts, float)
    if np.abs((P3 - o) @ n).max() > tight() * 10:
        return None
    u = np.cross(n, (1.0, 0.0, 0.0))
    if np.linalg.norm(u) < 0.5:
        u = np.cross(n, (0.0, 1.0, 0.0))
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    P = np.stack([(P3 - o) @ u, (P3 - o) @ v], axis=1)
    keep = [0]
    for i in range(1, len(P)):
        nxt = P[(i + 1) % len(P)] if (closed or i + 1 < len(P)) else None
        if nxt is not None:
            a, b = P[i] - P[keep[-1]], nxt - P[i]
            if (abs(a[0] * b[1] - a[1] * b[0])
                    <= 1e-12 * np.linalg.norm(a) * np.linalg.norm(b)
                    and float(a @ b) > 0):
                continue
        keep.append(i)
    P = P[keep]
    count = len(P) if closed else len(P) - 1
    if count < (3 if closed else 1) or len(P) > 2000:
        return None
    ends = np.roll(P, -1, axis=0)[:count]
    T = ends - P[:count]
    T /= np.linalg.norm(T, axis=1)[:, None]
    R = np.stack([T[:, 1], -T[:, 0]], axis=1)
    side = distance
    if closed:
        x, y = P[:, 0], P[:, 1]
        area = float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))
        if area < 0:
            side = -distance
    A = P[:count] + side * R
    nothing = "Offset leaves nothing of the curve at that distance"

    def meet(a, b):
        cross = T[a, 0] * T[b, 1] - T[a, 1] * T[b, 0]
        if abs(cross) < 1e-12:
            return None
        w = A[b] - A[a]
        return A[a] + T[a] * ((w[0] * T[b, 1] - w[1] * T[b, 0]) / cross)

    active = list(range(count))
    # where an open curve begins and ends once its end piece is dropped:
    # on the line that piece had, as its neighbour last met it
    head = tail = None
    while True:
        k = len(active)
        if k < (3 if closed else 1):
            raise GeometryError(nothing)
        corners = []
        for j in range(k if closed else k - 1):
            c = meet(active[j], active[(j + 1) % k])
            if c is None:
                return None
            corners.append(c)
        if closed:
            starts, stops = [corners[-1]] + corners[:-1], corners
        else:
            first, last = active[0], active[-1]
            starts = [A[first] if head is None else head] + corners
            stops = corners + [A[last] + T[last] * float(
                (P[last + 1] - P[last]) @ T[last]) if tail is None else tail]
        runs = [float((b - a) @ T[i]) for a, b, i in zip(starts, stops, active)]
        worst = min(range(k), key=runs.__getitem__)
        if runs[worst] > tight():
            break
        if not closed and k > 1 and worst == 0:
            head = corners[0]
        elif not closed and k > 1 and worst == k - 1:
            tail = corners[-1]
        del active[worst]
    out = np.array(starts + ([] if closed else [stops[-1]]))
    if _crosses_itself(out, closed):
        return None
    back = o + np.outer(out[:, 0], u) + np.outer(out[:, 1], v)
    return make_polyline([tuple(map(float, q)) for q in back], closed=closed)


def _crosses_itself(pts, closed: bool) -> bool:
    """Do two pieces of this 2D polyline that are not neighbours cross?"""
    import numpy as np
    a = pts if not closed else np.vstack([pts, pts[:1]])
    s0, s1 = a[:-1], a[1:]
    m = len(s0)
    if m < 3:
        return False
    d = s1 - s0

    def orient(p, q, r):
        return ((q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1])
                - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0]))

    i, j = np.triu_indices(m, 2)
    if closed:
        apart = ~((i == 0) & (j == m - 1))
        i, j = i[apart], j[apart]
    p, q, r, t = s0[i], s1[i], s0[j], s1[j]
    o1, o2 = orient(p, q, r), orient(p, q, t)
    o3, o4 = orient(r, t, p), orient(r, t, q)
    eps = tight() * (np.linalg.norm(d[i], axis=1) + np.linalg.norm(d[j], axis=1))
    return bool(np.any((o1 * o2 < -eps ** 2) & (o3 * o4 < -eps ** 2)))


def offset_plane(shape, normal) -> tuple[Point, Point] | None:
    """(origin, normal) of the plane offset_curve works in: the curve's
    own, or for a straight one the plane through it that is nearest the
    one with `normal`. None when there is none."""
    straight = _straight_run(shape)
    if straight is not None:
        d = straight[2]
        dot = sum(a * b for a, b in zip(normal, d))
        n = _unit_or_none(tuple(a - dot * b for a, b in zip(normal, d)))
        return (straight[0], n) if n is not None else None
    found = occ.BRepLib_FindSurface(occ.to_wire(to_wire(shape)), -1.0,
                                    True, False)
    if not found.Found():
        return None
    pln = found.Surface().Pln()
    return pnt_tuple(pln.Location()), pnt_tuple(pln.Axis().Direction())


def _offset_wire(wire, distance: float, join, closed: bool):
    """The kernel's offset with corners joined by `join`, or None if it
    failed. As (shape, length): the length is 0 when what came back is
    nothing, and None when it isn't the same kind of curve, every piece
    closed for a closed curve and open for an open one."""
    from .occ import BRepOffsetAPI_MakeOffset
    try:
        mk = BRepOffsetAPI_MakeOffset(wire, join, not closed)
        mk.Perform(float(distance))
    except Exception:                     # noqa: BLE001 - the kernel's own
        return None
    if not mk.IsDone() or mk.Shape().IsNull():
        return None
    made = mk.Shape()
    pieces = []
    exp = TopExp_Explorer(made, occ.WIRE)
    while exp.More():
        pieces.append(exp.Current())
        exp.Next()
    if not pieces:
        return made, 0.0
    if any(is_closed_curve(p) != closed for p in pieces):
        return made, None
    return made, curve_length(made)


def _curve_plane_normal(ea, eb) -> Point | None:
    """Normal of the plane the two edges already live on, when the edges
    say it themselves: two non-parallel lines span their own plane, and an
    arc carries its circle's axis. None when the edges leave it open."""
    import numpy as np
    from OCP.GeomAbs import GeomAbs_CurveType

    def line_dir(ad):
        p, v = gp_Pnt(), gp_Vec()
        ad.D1(ad.FirstParameter(), p, v)
        arr = np.array([v.X(), v.Y(), v.Z()], float)
        n = np.linalg.norm(arr)
        return arr / n if n > 1e-12 else None

    def plane_of_arc(edge):
        ad = occ.edge_adaptor(edge)
        if ad.GetType() != GeomAbs_CurveType.GeomAbs_Circle:
            return None
        circ = ad.Circle()
        d = circ.Axis().Direction()
        return np.array([d.X(), d.Y(), d.Z()], float)

    ad_a, ad_b = occ.edge_adaptor(ea), occ.edge_adaptor(eb)
    both_lines = (ad_a.GetType() == GeomAbs_CurveType.GeomAbs_Line
                  and ad_b.GetType() == GeomAbs_CurveType.GeomAbs_Line)
    if both_lines:
        d1, d2 = line_dir(ad_a), line_dir(ad_b)
        if d1 is not None and d2 is not None:
            n = np.cross(d1, d2)
            ln = np.linalg.norm(n)
            if ln > 1e-9:
                return tuple(n / ln)
        return None
    arc, other = ((ea, eb) if plane_of_arc(ea) is not None else (eb, ea))
    n = plane_of_arc(arc)
    if n is None:
        return None
    # the other edge must lie in the arc's plane: both endpoints and the
    # line's direction perpendicular to the axis
    ad_o = occ.edge_adaptor(other)
    p, v = gp_Pnt(), gp_Vec()
    ad_o.D1(ad_o.FirstParameter(), p, v)
    d = np.array([v.X(), v.Y(), v.Z()], float)
    nd = np.linalg.norm(d)
    if nd < 1e-12 or abs(float(np.dot(d, n))) / nd > 1e-6:
        return None
    c0 = occ.edge_adaptor(arc).Circle().Location()
    for t in (ad_o.FirstParameter(), ad_o.LastParameter()):
        ad_o.D1(t, p, v)
        off = np.array([p.X() - c0.X(), p.Y() - c0.Y(), p.Z() - c0.Z()])
        if abs(float(np.dot(off, n))) > 1e-6:
            return None
    return tuple(n)


def fillet_curves(edge_a, edge_b, radius: float, near: Point,
                  plane=None, near_b: Point | None = None) -> tuple:
    """Fillet two coplanar line/arc edges; returns (trimmed_a, arc, trimmed_b).

    A trimmed curve is None where the radius used all of it.

    `near` chooses the corner when the curves cross more than once, and
    `near_b` says where the second curve was clicked when that was
    somewhere else, which is what keeps the clicked side of a crossing.

    The curves are brought to their corner first (see corner_curves), so
    two that stop short of each other are carried out to it: the kernel's
    own fillet refuses a gap, and a drawing is full of lines that nearly
    meet.

    The fillet is built in the plane the curves live on, resolved in this
    order: the plane the edges themselves define (two lines, or an arc
    with the other edge lying in its plane), then `plane` — a normal
    vector or anything with a `.normal`, such as a CPlane — and finally
    world XY at the corner's height.
    """
    import numpy as np

    from .occ import ChFi2d_FilletAPI, gp_Pln
    if radius <= 0:
        raise GeometryError("Fillet radius must be positive")
    # A polyline is a wire: the corner is made in the edge that was
    # clicked, which is what `near` says.
    here_b = near if near_b is None else near_b
    clicked_a = occ.to_edge(edge_near(edge_a, near))
    clicked_b = occ.to_edge(edge_near(edge_b, here_b))
    ea, eb = clicked_a, clicked_b
    normal = _curve_plane_normal(ea, eb)
    if normal is None and plane is not None:
        n = getattr(plane, "normal", plane)
        normal = (float(n[0]), float(n[1]), float(n[2]))
        if math.hypot(*normal) < 1e-12:
            raise GeometryError("Fillet plane normal is degenerate")
    if normal is None:
        normal = (0.0, 0.0, 1.0)
    at = near
    whole_a, whole_b = edge_a, edge_b
    try:
        whole_a, whole_b = corner_curves(edge_a, edge_b, near, here_b)
        # Two curves can meet at both ends, as a half circle and its
        # diameter do: the corner is the one between the clicks.
        between = tuple((p + q) / 2 for p, q in zip(near, here_b))
        at = _shared_end(whole_a, whole_b, between) or near
        # The corner may have been reached by carrying a curve on, which
        # leaves it in two pieces: the one that meets the corner is the
        # one the arc is cut out of.
        ea = occ.to_edge(edge_near(whole_a, at))
        eb = occ.to_edge(edge_near(whole_b, at))
    except GeometryError:
        # Curves that already meet need no corner made. Ones that cannot
        # be brought to one have no fillet in them either, and the corner
        # step says that better than the kernel does.
        if _shared_end(ea, eb) is None:
            raise
    # The corner, not the click: the kernel chooses its solution by the
    # point it is given, and a click sits anywhere along the curve. Not
    # where two curves meet at both ends, though: there it rounds the end
    # it comes to first, whatever it is given, so it is only shown the
    # half of each that runs to this corner. Even then it can round that
    # corner from outside, as it does a half circle's left corner given
    # the diameter first, so it is asked both ways round and the arc kept
    # is the one that ends on both curves, then the one nearer a point just
    # inside the corner.
    ka, kb, pick = _without_location(ea), _without_location(eb), at
    twice = len(_shared_ends(ea, eb)) > 1
    if twice:
        ka, kb = _half_to(ea, at), _half_to(eb, at)
        pick = _just_inside(ka, kb, at)
    performed, best = False, None
    # A radius exactly as long as a side is at the kernel's limit: Linux's
    # build rounds the corner and stops a hair short of the side's end, and
    # Windows' and macOS's refuse it. Refused, it is asked again a hair
    # smaller, and the arc is drawn on to the end below, as it is when the
    # kernel stops short.
    radii = [float(radius)] + [float(radius) - f * tol() for f in (0.01, 0.1)
                               if float(radius) > f * tol()]
    for swapped in (False, True):
        first, second = (kb, ka) if swapped else (ka, kb)
        for r in radii:
            api = ChFi2d_FilletAPI(first, second,
                                   gp_Pln(_pnt(at), _dir(normal)))
            if api.Perform(r):
                break
        else:
            continue
        performed = True
        out_1, out_2 = occ.TopoDS_Edge(), occ.TopoDS_Edge()
        found = api.Result(_pnt(pick), out_1, out_2)
        if found.IsNull():
            continue
        away = float(np.linalg.norm(np.asarray(sample_curve(found, 3)[1])
                                    - np.asarray(pick, float)))
        off = not _runs_between(found, ka, kb)
        if best is None or (off, away) < best[0]:
            best = ((off, away), found) + ((out_2, out_1) if swapped
                                           else (out_1, out_2))
        if not off and not twice:
            break
    if not performed:
        raise GeometryError("Fillet failed: the radius is too large for "
                            "that corner, or the curves are not on one "
                            "plane")
    if best is None:
        raise GeometryError("Fillet produced no result near that corner")
    _away, arc, ea_out, eb_out = best
    # Only the arc is taken from the kernel. What it leaves of the two
    # curves is trimmed by its own reckoning, which keeps the stub beside
    # the corner rather than the side that was clicked; each curve is cut
    # back to the arc here instead, the way radius zero cuts them to the
    # corner. Which end of the arc is on which curve is read off what the
    # kernel left of them, which runs to it, and failing that off the
    # curves' far ends, which can't tell when both run out to one point.
    from OCP.BRep import BRep_Tool
    for_a, for_b = (_arc_ends_on(arc, ea_out, eb_out)
                    or _nearest_each(_curve_ends(arc),
                                     *_away_from(at, ka, kb)))
    ea_cut = _cut_back_to(ea, BRep_Tool.Curve_s(ea, 0.0, 0.0), for_a, at)
    eb_cut = _cut_back_to(eb, BRep_Tool.Curve_s(eb, 0.0, 0.0), for_b, at)
    if ea_cut is None or eb_cut is None:
        # The kernel stops its arc a hair short of the end of a curve
        # it uses up, which would leave the shape open by that hair: the
        # arc is drawn on to the end, where whatever comes next starts.
        if ea_cut is None:
            for_a = _far_end(ea, at)
        if eb_cut is None:
            for_b = _far_end(eb, at)
        arc = make_arc_3pt(for_a, tuple(sample_curve(arc, 3)[1]), for_b)
    return (_with_the_rest(whole_a, ea, ea_cut, for_a), arc,
            _with_the_rest(whole_b, eb, eb_cut, for_b))


def _cut_back_to(edge, carrier, arc_end: Point, corner: Point):
    """What is left of `edge` beside the arc: from where the arc meets it
    out to its far end, or None where a radius as long as the curve used
    all of it."""
    import numpy as np
    far = _far_end(edge, corner)
    if np.linalg.norm(np.asarray(arc_end) - np.asarray(far)) <= tol():
        return None
    return _cut_to_corner(edge, carrier, arc_end, far)


def _without_location(edge):
    """`edge` with its curve where it is, not moved there by a location,
    which the kernel's fillet does not look at."""
    from OCP.BRep import BRep_Tool
    if edge.Location().IsIdentity():
        return edge
    ad = occ.edge_adaptor(edge)
    made = BRepBuilderAPI_MakeEdge(BRep_Tool.Curve_s(edge, 0.0, 0.0),
                                   ad.FirstParameter(), ad.LastParameter())
    return occ.to_edge(made.Edge().Oriented(edge.Orientation()))


def _half_to(edge, corner: Point):
    """The half of `edge` that runs to `corner`, one of its ends."""
    import numpy as np
    from OCP.BRep import BRep_Tool
    ad = occ.edge_adaptor(edge)
    u0, u1 = ad.FirstParameter(), ad.LastParameter()
    mid = (u0 + u1) / 2
    start, _end = (np.asarray(p, float) for p in _curve_ends(edge))
    at_start = (np.linalg.norm(start - np.asarray(corner, float))
                <= np.linalg.norm(_end - np.asarray(corner, float)))
    a, b = (u0, mid) if at_start else (mid, u1)
    return BRepBuilderAPI_MakeEdge(BRep_Tool.Curve_s(edge, 0.0, 0.0),
                                   a, b).Edge()


def _runs_between(arc, edge_a, edge_b) -> bool:
    """Whether an arc starts on one of two curves and ends on the other,
    not out on what either would be if it were longer."""
    def on(point, edge):
        return distance_point_to_shape(edge, point) <= 10 * tol()

    p, q = _curve_ends(arc)
    return ((on(p, edge_a) and on(q, edge_b))
            or (on(q, edge_a) and on(p, edge_b)))


def _just_inside(edge_a, edge_b, corner: Point) -> Point:
    """A point between two curves a little way out from the corner they
    make: halfway between the points a hundredth of the way along each."""
    import numpy as np
    at = np.asarray(corner, float)
    steps = []
    for edge in (edge_a, edge_b):
        pts = np.asarray(sample_curve(edge, 101), float)
        if np.linalg.norm(pts[0] - at) > np.linalg.norm(pts[-1] - at):
            pts = pts[::-1]
        steps.append(pts[1])
    return tuple((steps[0] + steps[1]) / 2)


def _arc_ends_on(arc, out_a, out_b):
    """(the arc's end on curve a, its end on curve b), read off the pieces
    the kernel trimmed the curves to; None if those don't say."""
    import numpy as np
    if out_a.IsNull() or out_b.IsNull():
        return None
    on_a, on_b = _shared_end(arc, out_a), _shared_end(arc, out_b)
    if on_a is None or on_b is None or np.allclose(on_a, on_b):
        return None
    return on_a, on_b


def fillet_polyline_corner(curve, radius: float, near_a: Point,
                           near_b: Point, plane=None) -> tuple:
    """Fillet the corner between two meeting segments of the same curve.

    Returns (joined_curve, arc) so the caller can either replace the curve
    in place (Trim=Yes) or add the standalone arc (Trim=No).
    """
    edges = edges_of(curve)
    if len(edges) < 2:
        raise GeometryError("A curve cannot be filleted with itself.")
    ea = occ.to_edge(edge_near(curve, near_a))
    eb = occ.to_edge(edge_near(curve, near_b))
    if ea.IsSame(eb):
        raise GeometryError("A curve cannot be filleted with itself.")
    if _shared_end(ea, eb) is None:
        raise GeometryError("Those segments do not meet at a corner.")
    ea_cut, arc, eb_cut = fillet_curves(
        ea, eb, radius, near_a, plane=plane, near_b=near_b)
    rest = [e for e in edges if not e.IsSame(ea) and not e.IsSame(eb)]
    pieces = [p for p in (ea_cut, arc, eb_cut) if p is not None]
    return join_curves(pieces + rest), arc


def _with_the_rest(curve, clicked, cut, corner: Point):
    """The cut piece, carrying whatever else the curve is made of.

    Only one piece of a polyline makes the corner, and the others were
    drawn by somebody: the fillet has no business throwing them away.
    What lay the other side of the corner is gone, since that is the
    part the corner cut off, so the rest is gathered by walking out from
    the end the cut piece keeps. A piece the corner used up is None, and
    the rest then hangs off the corner itself; None comes back if there
    is no rest either.
    """
    start = corner if cut is None else _far_end(cut, corner)
    rest = _edges_through(curve, clicked, start)
    if not rest:
        return cut
    try:
        return join_curves(([] if cut is None else [cut]) + rest)
    except GeometryError:
        return cut


def _edges_through(curve, clicked, at: Point) -> list:
    """The edges of `curve`, bar `clicked`, that hang off the point `at`."""
    import numpy as np

    rest = [e for e in edges_of(curve) if not e.IsSame(clicked)]
    found, front = [], [np.asarray(at, float)]
    while front and rest:
        here = front.pop()
        for edge in list(rest):
            ends = [np.asarray(q, float) for q in _curve_ends(edge)]
            hit = next((i for i, q in enumerate(ends)
                        if float(np.linalg.norm(q - here)) <= tol()), None)
            if hit is not None:
                rest.remove(edge)
                found.append(edge)
                front.append(ends[1 - hit])
    return found


def _far_end(edge, corner: Point) -> Point:
    """The end of an edge that is not the corner.

    Which side to keep is settled by then: the corner step already cut
    each curve back to the side that was clicked, so what is left of it
    runs from the corner out to one end. A click near the corner itself
    sits in the piece the arc takes away, and would say the wrong thing.
    """
    import numpy as np
    at = np.asarray(corner, float)
    return max(_curve_ends(edge),
               key=lambda p: float(np.linalg.norm(np.asarray(p) - at)))


def _away_from(corner: Point, edge_a, edge_b) -> tuple:
    return _far_end(edge_a, corner), _far_end(edge_b, corner)


def _nearest_each(points, near_a: Point, near_b: Point) -> tuple:
    """Which of two points belongs to which click."""
    import numpy as np
    first, second = (np.asarray(p, float) for p in points)
    a, b = np.asarray(near_a, float), np.asarray(near_b, float)
    straight = (np.linalg.norm(first - a) + np.linalg.norm(second - b))
    crossed = (np.linalg.norm(second - a) + np.linalg.norm(first - b))
    if straight <= crossed:
        return tuple(first), tuple(second)
    return tuple(second), tuple(first)


def _shared_end(edge_a, edge_b, near: Point | None = None):
    """The point two edges meet at, or None if they do not; where they
    meet at both ends, the one nearer `near`."""
    import numpy as np
    met = _shared_ends(edge_a, edge_b)
    if not met:
        return None
    if near is None:
        return met[0]
    want = np.asarray(near, float)
    return min(met, key=lambda p: float(np.linalg.norm(np.asarray(p) - want)))


def _shared_ends(edge_a, edge_b) -> list:
    """Every point two edges meet at, end to end: none, one, or two."""
    import numpy as np
    met = []
    for pa in _curve_ends(edge_a):
        for pb in _curve_ends(edge_b):
            if np.linalg.norm(np.asarray(pa) - np.asarray(pb)) <= tol():
                p = tuple(float(c) for c in pa)
                if not any(np.allclose(p, q) for q in met):
                    met.append(p)
    return met


def edge_near(curve, point: Point):
    """The one edge of a curve that `point` lies nearest.

    A polyline is a wire of several edges, and a corner is made in one
    of them: the one that was clicked. A curve of a single edge answers
    with itself, so a caller never has to ask which kind it has.
    """
    import numpy as np
    edges = edges_of(curve)
    if not edges:
        raise GeometryError("That object has no curve in it")
    if len(edges) == 1:
        return edges[0]
    want = np.asarray(point, float)

    def _away(edge) -> float:
        pts = np.asarray(sample_curve(edge, 24), float)
        return float(np.linalg.norm(pts - want, axis=1).min())

    return min(edges, key=_away)


def nearest_ends(curve_a, curve_b) -> tuple:
    """The ends of two curves that lie nearest each other, as points.

    What a click would have said, for a pick that had no place on it:
    typed, scripted, or chosen from a list. Two curves are filleted at
    the corner they nearly make, and that is the corner their closest
    ends stand at.
    """
    import numpy as np
    ends_a = [np.asarray(p, float) for p in _curve_ends(curve_a)]
    ends_b = [np.asarray(p, float) for p in _curve_ends(curve_b)]
    pair = min(((a, b) for a in ends_a for b in ends_b),
               key=lambda e: float(np.linalg.norm(e[0] - e[1])))
    return tuple(float(c) for c in pair[0]), tuple(float(c) for c in pair[1])


def _curve_ends(curve) -> list:
    """A curve's two ends, or its middle where it has none (a circle)."""
    pts = sample_curve(curve, 3)
    return [tuple(pts[0]), tuple(pts[-1])]


def corner_curves(edge_a, edge_b, near_a: Point, near_b: Point) -> tuple:
    """Bring two curves to a sharp corner; returns (new_a, new_b).

    What Rhino's Fillet does at radius zero: the curves meet at the point
    their own geometry crosses at, each cut back to it or carried out to
    it, and each keeping the side that was clicked. `near_a` and `near_b`
    are those clicks, which say both which corner is meant, where two
    curves cross twice, and which piece of each curve to keep.

    Trimming and extending are the same act here, which is why there is
    only one: a curve's carrier runs on past its ends, so the piece
    between the crossing and the far end is simply taken from it, whether
    that is shorter than the curve was or longer.
    """
    import numpy as np
    from OCP.BRep import BRep_Tool

    ea = occ.to_edge(edge_near(edge_a, near_a))
    eb = occ.to_edge(edge_near(edge_b, near_b))
    ca = BRep_Tool.Curve_s(ea, 0.0, 0.0)
    cb = BRep_Tool.Curve_s(eb, 0.0, 0.0)
    if ca is None or cb is None:
        raise GeometryError("Those curves have no geometry to corner")

    # Where they cross as drawn; failing that where their carriers would
    # cross; failing that where they would if each ran on from its end.
    crossings = (_crossings_in(ea, eb) or _crossings_extended(ca, cb)
                 or _crossings_by_reaching_on(ea, eb))
    if not crossings:
        raise GeometryError("Those curves do not cross, even carried on "
                            "from their ends")
    want = (np.asarray(near_a, float) + np.asarray(near_b, float)) * 0.5
    best = min(crossings, key=lambda p: float(np.linalg.norm(p - want)))
    return (_with_the_rest(edge_a, ea, _cut_or_reach(ea, ca, best, near_a),
                           best),
            _with_the_rest(edge_b, eb, _cut_or_reach(eb, cb, best, near_b),
                           best))


def _crossings_in(edge_a, edge_b) -> list:
    """Every point two edges cross at, from the kernel's intersector.

    This is asked before the extrema below, because the extrema of the
    distance between two curves do not reliably find a crossing: the
    distance there is zero and a minimum, but the search is for points
    where the shortest link stands square to both curves, and on a
    spline it walks past the crossing often enough. A line or an arc has
    too simple a distance function for that to show; a drawn curve does
    not, which is why filleting one used to be refused.
    """
    import numpy as np
    from OCP.IntTools import IntTools_EdgeEdge

    inter = IntTools_EdgeEdge(edge_a, edge_b)
    inter.Perform()
    if not inter.IsDone():
        return []
    where = occ.edge_adaptor(edge_a)
    parts = inter.CommonParts()
    out = []
    for i in range(1, parts.Length() + 1):
        part = parts.Value(i)
        if part.Type() != occ.VERTEX:
            continue        # a stretch they run along: no one corner in it
        p = where.Value(part.VertexParameter1())
        out.append(np.array([p.X(), p.Y(), p.Z()]))
    return out


def _crossings_extended(curve_a, curve_b) -> list:
    """Where two curves' carriers cross, past the ends that were drawn.

    What makes a corner out of two lines that stop short of each other:
    a line's carrier is endless, an arc's goes round, and the crossing
    is read off those.
    """
    import numpy as np
    from OCP.GeomAPI import GeomAPI_ExtremaCurveCurve

    try:
        extrema = GeomAPI_ExtremaCurveCurve(curve_a, curve_b)
        count = extrema.NbExtrema()
    except Exception:                                   # noqa: BLE001
        return []           # curves running along each other: no crossing
    out = []
    for i in range(1, count + 1):
        if extrema.Distance(i) > tol():
            continue                      # they pass each other here
        p1, p2 = gp_Pnt(), gp_Pnt()
        extrema.Points(i, p1, p2)
        out.append(np.array([(p1.X() + p2.X()) / 2, (p1.Y() + p2.Y()) / 2,
                             (p1.Z() + p2.Z()) / 2]))
    return out


def _crossings_by_reaching_on(edge_a, edge_b) -> list:
    """Where two curves meet if each runs on from the end facing the other.

    A drawn curve stops where it stops. A line's carrier is endless and
    an arc's goes round, so two of those are carried out to their corner
    by geometry alone, but a spline has nothing further to read: two
    that never touch would have no corner at all. Running on straight,
    the way the curve was heading, is what the eye expects of them, and
    the straight run becomes part of what the fillet hands back.
    """
    end_a, end_b = nearest_ends(edge_a, edge_b)
    reach = _reach_for(edge_a, edge_b)
    ray_a = _end_ray(edge_a, end_a, reach)
    ray_b = _end_ray(edge_b, end_b, reach)
    out = []
    if ray_a is not None:
        out += _crossings_in(ray_a, edge_b)
    if ray_b is not None:
        out += _crossings_in(ray_b, edge_a)
    if ray_a is not None and ray_b is not None:
        out += _crossings_in(ray_a, ray_b)
    return out


def _reach_for(edge_a, edge_b) -> float:
    """How far a curve may be carried on: the size of what is being
    filleted, so a corner is looked for about the drawing rather than
    somewhere out of sight."""
    import numpy as np
    pts = np.asarray(list(sample_curve(edge_a, 12))
                     + list(sample_curve(edge_b, 12)), float)
    return float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))) or 1.0


def _end_ray(edge, at: Point, reach: float):
    """A straight edge running on from `at`, the way the curve ends there."""
    import numpy as np
    from OCP.gp import gp_Vec

    where = occ.edge_adaptor(edge)
    u0, u1 = where.FirstParameter(), where.LastParameter()
    here = np.asarray(at, float)
    at_start = (np.linalg.norm(_xyz(where.Value(u0)) - here)
                <= np.linalg.norm(_xyz(where.Value(u1)) - here))
    p, v = gp_Pnt(), gp_Vec()
    where.D1(u0 if at_start else u1, p, v)
    along = np.array([v.X(), v.Y(), v.Z()])
    length = float(np.linalg.norm(along))
    if length < 1e-12:
        return None
    along = along / length * (-1.0 if at_start else 1.0)   # out, not back
    return occ.to_edge(make_line(tuple(here), tuple(here + along * reach)))


def _xyz(point):
    """A kernel point as an array."""
    import numpy as np
    return np.array([point.X(), point.Y(), point.Z()])


def _cut_or_reach(edge, carrier, corner, near: Point):
    """What the corner leaves of a curve, carried on to it where needed.

    A curve whose own geometry reaches the corner is simply cut there.
    One whose does not keeps all of itself and gets a straight run to
    the corner, which is tangent to it, since that is how the corner was
    found in the first place.
    """
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve

    import numpy as np
    proj = GeomAPI_ProjectPointOnCurve(_pnt(corner), carrier)
    if proj.NbPoints() >= 1 and proj.LowerDistance() <= tol():
        return _cut_to_corner(edge, carrier, corner, near)
    at = np.asarray(corner, float)
    tip = min(_curve_ends(edge),
              key=lambda p: float(np.linalg.norm(np.asarray(p) - at)))
    return join_curves([edge, make_line(tip, corner)])


def _cut_to_corner(edge, carrier, corner, near: Point):
    """The piece of `edge`'s carrier from `corner` out past `near`."""
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve

    def _u(point) -> float:
        proj = GeomAPI_ProjectPointOnCurve(_pnt(point), carrier)
        if proj.NbPoints() < 1:
            raise GeometryError("Could not place that point on the curve")
        return float(proj.LowerDistanceParameter())

    ad = occ.edge_adaptor(edge)
    u0, u1 = ad.FirstParameter(), ad.LastParameter()
    u_corner, u_near = _u(corner), _u(near)
    if carrier.IsPeriodic():
        # Angles: the piece runs from the corner the way round that the
        # click lies, as far as the end it meets there.
        period = carrier.Period()
        if abs((u1 - u0) - period) < tight():
            # A closed curve has no end to stop at: the corner is the one
            # cut in it, and what is kept is everything from there round
            # to there again. Its seam is not something anyone drew.
            return BRepBuilderAPI_MakeEdge(carrier, u_corner,
                                           u_corner + period).Edge()
        ahead = (u1 - u_corner) % period        # to the end, going forward
        behind = (u_corner - u0) % period       # to the start, going back
        if (u_near - u_corner) % period <= ahead:
            span, a, b = ahead, u_corner, u_corner + ahead
        else:
            span, a, b = behind, u_corner - behind, u_corner
        if span < tight():
            raise GeometryError("Nothing of that curve is left to keep")
    else:
        u_end = u1 if u_near > u_corner else u0
        a, b = min(u_corner, u_end), max(u_corner, u_end)
        if b - a < tight():
            raise GeometryError("Nothing of that curve is left to keep")
    return BRepBuilderAPI_MakeEdge(carrier, a, b).Edge()


def _piece_end_tangent(edge, at_start: bool):
    """Unit tangent at one end of an edge, pointing into the piece."""
    import numpy as np
    ad = occ.edge_adaptor(edge)
    p = gp_Pnt()
    v = gp_Vec()
    u = ad.FirstParameter() if at_start else ad.LastParameter()
    ad.D1(u, p, v)
    t = np.array([v.X(), v.Y(), v.Z()], float)
    n = np.linalg.norm(t)
    if n < 1e-12:
        return t
    t /= n
    return t if at_start else -t


def _curve_in_place(adaptor):
    """The curve of an edge's adaptor where the edge is. The edge's own
    location does not tell: the curve in it may have another."""
    return adaptor.Curve().Curve().Transformed(adaptor.Trsf())


def _arc_parameter_at(edge, point: Point) -> float:
    """The parameter of `point` (a point on the arc) in the edge's own
    parameterization — the projector answers modulo the circle's period,
    so it is brought into the arc's span first."""
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
    ad = occ.edge_adaptor(edge)
    first = ad.FirstParameter()
    proj = GeomAPI_ProjectPointOnCurve(_pnt(point), _curve_in_place(ad))
    u = proj.LowerDistanceParameter()
    while u < first - 1e-12:
        u += 2 * math.pi
    while u > first + 2 * math.pi + 1e-12:
        u -= 2 * math.pi
    return min(max(u, first), ad.LastParameter())


def _trimmed_arc_piece(edge, p_from: Point, p_to: Point,
                       piece: int, radius: float,
                       label: str = "Fillet radius",
                       what: str = "rounds"):
    """The part of an arc edge running from p_from to p_to in the edge's
    own direction. A radius that eats the piece backwards is the rounds
    overlapping, refused with the piece's number."""
    u_from = _arc_parameter_at(edge, p_from)
    u_to = _arc_parameter_at(edge, p_to)
    if u_to <= u_from + 1e-9:
        raise GeometryError(
            f"{label} {radius:g} is too large: the {what} overlap "
            f"on piece {piece + 1} of the polyline")
    from OCP.Geom import Geom_TrimmedCurve
    base = _curve_in_place(occ.edge_adaptor(edge))
    trimmed = Geom_TrimmedCurve(base, u_from, u_to)
    return BRepBuilderAPI_MakeEdge(trimmed).Edge()


def _pieces_in_order(curve) -> list:
    """A polyline's pieces the way it runs: joined from lines drawn one by
    one, it lists them in any order."""
    from OCP.BRepTools import BRepTools_WireExplorer
    pieces = edges_of(curve)
    if curve.ShapeType() != occ.WIRE:
        return pieces
    walk, out = BRepTools_WireExplorer(occ.to_wire(curve)), []
    while walk.More():
        out.append(occ.to_edge(walk.Current()))
        walk.Next()
    return out if len(out) == len(pieces) else pieces


def _piece_between_corners(edge, before: tuple, after: tuple,
                           backwards: bool, piece: int, size: float,
                           label: str, what: str):
    """What is left of a piece cut back at both ends, `before` and `after`
    being its corners as (trimmed, arc or bevel, trimmed). `backwards` is a
    piece that was drawn against the way the polyline runs."""
    from OCP.GeomAbs import GeomAbs_CurveType
    p_from = _shared_end(before[1], before[2])
    p_to = _shared_end(after[1], after[0])
    if p_from is None or p_to is None:
        raise GeometryError(
            f"{label} {size:g} failed on piece {piece + 1} of the polyline")
    if backwards:
        p_from, p_to = p_to, p_from
    if occ.edge_adaptor(edge).GetType() != GeomAbs_CurveType.GeomAbs_Line:
        return _trimmed_arc_piece(edge, p_from, p_to, piece, size,
                                  label=label, what=what)
    start, end = curve_endpoints(edge)
    run = [b - a for a, b in zip(p_from, p_to)]
    if (sum(d * (b - a) for d, a, b in zip(run, start, end)) <= 0
            or math.hypot(*run) <= tight()):
        raise GeometryError(
            f"{label} {size:g} is too large: the {what} overlap "
            f"on piece {piece + 1} of the polyline")
    return make_line(p_from, p_to)


def fillet_corners(curve, radius: float) -> TopoDS_Shape:
    """Round every corner of a polyline in one go — Rhino's
    FilletCorners. Straight and arc pieces both round; a closed curve
    comes back closed, an open one keeps its ends, joints that are
    already smooth are left alone, and a radius that would make two
    rounds overlap is refused with the piece's number."""
    import numpy as np
    from OCP.GeomAbs import GeomAbs_CurveType

    if radius <= 0:
        raise GeometryError("Fillet radius must be positive")
    edges = _pieces_in_order(curve)
    line_t = GeomAbs_CurveType.GeomAbs_Line
    arc_t = GeomAbs_CurveType.GeomAbs_Circle
    for k, e in enumerate(edges):
        kind = occ.edge_adaptor(e).GetType()
        if kind not in (line_t, arc_t):
            raise GeometryError(
                "filletcorners rounds straight and arc pieces — piece "
                f"{k + 1} is neither")
    closed = is_closed_curve(curve)
    n = len(edges)
    ends = [curve_endpoints(e) for e in edges]
    corner_at = {}             # joint k (between k, k+1) -> (ta, arc, tb)
    met = set()                # (piece, at its start) ends already joined
    met_out = set()            # the ones a piece leaves by, to the next

    for k in range(n if closed else n - 1):
        j2 = (k + 1) % n
        a_start, a_end = ends[k]
        b_start, b_end = ends[j2]
        # the corner is whichever pairing of the pieces' ends sits closest;
        # which end each pairing uses is carried, not compared — the joined
        # ends can differ by a hair that == would call different
        best = None
        # end to start is tried first and kept on a tie: two pieces closing
        # on each other meet at both ends
        for a_at_start in (False, True):
            if (k, a_at_start) in met:
                continue
            p = a_start if a_at_start else a_end
            for b_at_start in (True, False):
                if (j2, b_at_start) in met:
                    continue
                q = b_start if b_at_start else b_end
                d2 = sum((x - y) ** 2 for x, y in zip(p, q))
                if best is None or d2 < best[0] - tol() ** 2:
                    best = (d2, p, a_at_start, b_at_start)
        d2, near, a_at_start, b_at_start = best
        if d2 > tol() ** 2:
            continue                     # the pieces do not touch here
        met |= {(k, a_at_start), (j2, b_at_start)}
        met_out.add((k, a_at_start))
        din = _piece_end_tangent(edges[k], at_start=a_at_start)
        dout = _piece_end_tangent(edges[j2], at_start=b_at_start)
        dot = float(np.dot(din, dout))
        if dot < -1 + 1e-9 or dot > 1 - 1e-9:
            continue                     # already smooth: nothing to round
        theta = math.acos(max(-1.0, min(1.0, dot)))
        if radius / math.tan(theta / 2) < tol():
            continue                     # corner too shallow to notice
        try:
            corner_at[k] = fillet_curves(edges[k], edges[j2], radius, near)
        except GeometryError as exc:
            raise GeometryError(
                f"Fillet radius {radius:g} is too large at the joint "
                f"after piece {k + 1}: {exc}")

    # each piece runs from the previous corner's exit to this corner's
    # entry; a radius that eats a whole piece is refused, with its number
    out = []
    for j in range(n):
        prev = (j - 1) % n
        rounded_in = j in corner_at
        rounded_out = (closed or j > 0) and prev in corner_at
        # None from a round that is there: it used the whole piece up
        entry = corner_at[j][0] if rounded_in else None
        exit_ = corner_at[prev][2] if rounded_out else None
        if not rounded_in and not rounded_out:
            out.append(edges[j])         # untouched piece, kept as built
        elif not rounded_out:
            if entry is not None:
                out.append(entry)        # already trimmed at its end
        elif not rounded_in:
            if exit_ is not None:
                out.append(exit_)        # already trimmed at its start
        elif entry is None or exit_ is None:
            raise GeometryError(
                f"Fillet radius {radius:g} is too large: the rounds "
                f"overlap on piece {j + 1} of the polyline")
        else:
            out.append(_piece_between_corners(
                edges[j], corner_at[prev], corner_at[j], (j, True) in met_out,
                j, radius, "Fillet radius", "rounds"))
        if j in corner_at:
            out.append(corner_at[j][1])
    return join_curves(out)


def edge_chain(shape, edge_index: int, angle_tol_deg: float = 20.0) -> list:
    """Indices of edges forming a tangent-continuous chain with the given
    edge (shared vertices with aligned tangents)."""
    import numpy as np
    edges = edges_of(shape)
    if not (0 <= edge_index < len(edges)):
        raise GeometryError("Edge index out of range")

    def end_data(edge):
        ad = occ.edge_adaptor(edge)
        out = []
        for t in (ad.FirstParameter(), ad.LastParameter()):
            p = gp_Pnt()
            v = gp_Vec()
            ad.D1(t, p, v)
            tv = np.array([v.X(), v.Y(), v.Z()])
            n = np.linalg.norm(tv)
            out.append((np.array([p.X(), p.Y(), p.Z()]),
                        tv / n if n > 1e-12 else tv))
        return out

    data = [end_data(e) for e in edges]
    cos_tol = math.cos(math.radians(angle_tol_deg))
    chain = {edge_index}
    grew = True
    while grew:
        grew = False
        for i in chain.copy():
            for j in range(len(edges)):
                if j in chain:
                    continue
                for (pi, ti) in data[i]:
                    for (pj, tj) in data[j]:
                        if (np.linalg.norm(pi - pj) < tol()
                                and abs(float(np.dot(ti, tj))) > cos_tol):
                            chain.add(j)
                            grew = True
    return sorted(chain)


def _straight_law_points(law: list, steps: int = 8) -> list:
    """A variable law's points redone as a dense polyline, so the
    kernel's interpolation between them runs straight from radius to
    radius instead of swinging through them."""
    out = []
    for (u1, r1), (u2, r2) in zip(law, law[1:]):
        for k in range(steps):
            t = k / steps
            out.append((u1 + t * (u2 - u1), r1 + t * (r2 - r1)))
    out.append(law[-1])
    return out


def sharp_edges(shape) -> list[int]:
    """Indices of the edges a fillet or chamfer can work on: where two faces
    meet at a corner, not smooth joins, seams or open borders."""
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
    from OCP.Standard import Standard_Failure
    mk = BRepFilletAPI_MakeFillet(shape)
    out = []
    for i, e in enumerate(edges_of(shape)):
        try:
            mk.Add(e)
            if mk.Contour(e) > 0:
                out.append(i)
        except Standard_Failure:
            continue
    return out


def fillet_edges(shape, radius=None, edges: list | None = None,
                 chamfer: bool = False, radii: list | None = None,
                 transition: str = "smooth") -> TopoDS_Shape:
    """Fillet (or chamfer) edges of a solid. edges=None means all edges.

    `radius` shapes the profile:

    - a single value: constant fillet, or one chamfer distance;
    - (r_start, r_end): a radius varying linearly along each tangent
      chain the picked edges form;
    - a list of (u, r) pairs with u running 0 to 1 along that chain: a
      variable fillet interpolating the radii through the given points,
      as many of them as the shape deserves.

    `radii` instead gives one constant size per picked edge, matched to
    `edges` in order — SolidWorks' constant fillets let neighbouring
    edges take different sizes, and so does this. Where picked edges
    merge into one tangent chain, the last of their radii rules it.

    The kernel extends each picked edge along its tangent neighbours into
    one contour, and a variable profile spans the whole contour — the way
    SolidWorks sweeps a variable-radius fillet over a smooth chain.
    `transition` says how such a profile runs between its points:
    "smooth" (the kernel's own interpolation, the default) or "straight"
    (radius to radius on a line) — SolidWorks' two transition types.
    A law point may take a zero radius where it ends the law — that
    reaches radii a constant fillet cannot fit, the way SolidWorks'
    variable fillet tapers to nothing at a chain's end. Variable profiles
    are fillet-only: a chamfer takes a single distance, or one per edge.

    The blend refuses to hand back a solid that fails its own checks: if
    the kernel builds but the result is broken, that is reported like any
    other failure, never returned. An invalid input gets one repair pass
    (ShapeFix) and the blend is retried on the repaired shape before the
    failure is reported.
    """
    r_pair = None
    law = None
    if isinstance(radius, (tuple, list)) and not (
            len(radius) > 0 and isinstance(radius[0], (tuple, list))):
        if len(radius) != 2:
            raise GeometryError(
                "A linear variable fillet takes (r_start, r_end); a "
                "multi-point one takes (u, r) pairs")
        r_pair = (float(radius[0]), float(radius[1]))
        if min(r_pair) <= 0:
            raise GeometryError("Radii must be positive")
    elif isinstance(radius, (tuple, list)):
        law = [(float(u), float(r)) for u, r in radius]
        if len(law) < 2:
            raise GeometryError("A variable fillet needs at least two "
                                "(u, radius) points")
        if any(not 0.0 <= u <= 1.0 for u, _ in law):
            raise GeometryError("Variable-fillet positions (u) run from "
                                "0 to 1 along the chain")
        if any(r < 0 for _, r in law):
            raise GeometryError("Radii cannot be negative")
        law.sort(key=lambda point: point[0])
        if any(r <= 0 for _, r in law[1:-1]) or (law[0][1] <= 0
                                                 and law[-1][1] <= 0):
            raise GeometryError(
                "A zero radius may end a variable law but not fill it — "
                "interior points need a positive radius, and at least "
                "one end must stay positive too")
    elif radius is not None and radius <= 0:
        raise GeometryError("Radius must be positive")
    if radii is not None:
        if edges is None or len(edges) != len(radii):
            raise GeometryError(
                "radii needs exactly one radius per picked edge")
        if any(r is None or r <= 0 for r in radii):
            raise GeometryError("Radii must be positive")
        if radius is None:
            radius = 0.0
    elif radius is None:
        raise GeometryError("A fillet needs a radius, or radii per edge")
    if chamfer and (r_pair is not None or law is not None):
        raise GeometryError("A chamfer takes a single distance — variable "
                            "profiles are fillet-only")
    if radii is not None and (r_pair is not None or law is not None):
        raise GeometryError(
            "Give either radii per edge, or a variable profile — not both")
    transition = str(transition).lower()
    if transition not in ("smooth", "straight"):
        raise GeometryError(
            "A variable fillet's transition is 'smooth' or 'straight'")
    verb = "Chamfer" if chamfer else "Fillet"
    try:
        return _fillet_edges_build(shape, radius, radii, r_pair, law, edges,
                                   chamfer, transition, verb)
    except _FilletBuildError as err:
        # an invalid input can make the blend fail or come out broken;
        # one repair pass and a rebuild before the failure stands. The
        # picked edges are handles into the ORIGINAL shape; a repair that
        # rebuilt the topology renames them, so they are re-resolved onto
        # the repaired solid — and when no honest stand-in exists, the
        # retry is skipped rather than fed edges it does not own.
        repaired = _repaired_input(shape)
        if repaired is not None:
            fixed_edges = (None if edges is None
                           else _edges_on_repaired(repaired, edges))
            if edges is None or fixed_edges is not None:
                try:
                    return _fillet_edges_build(repaired, radius, radii,
                                               r_pair, law, fixed_edges,
                                               chamfer, transition, verb)
                except _FilletBuildError:
                    pass  # the original failure is the honest one to report
        if (edges is not None and len(edges) > 1 and r_pair is None
                and law is None):
            out = _blend_one_by_one(shape, radius, radii, edges, chamfer,
                                    verb)
            if out is not None:
                return out
        raise err.as_geometry_error()


def _blend_one_by_one(shape, radius, radii, edges, chamfer, verb):
    """The edges blended one after another, or None if that fails too.
    Where two picked edges meet at a corner the kernel can build the pair
    broken while each alone comes out fine."""
    out = shape
    for k, edge in enumerate(edges):
        there = [c for c in edges_of(out) if all(
            distance_point_to_shape(edge, tuple(p)) <= tol()
            for p in sample_curve(c, 5)[1:4])]
        if not there:
            continue                     # blended along with an earlier one
        size = radii[k] if radii is not None else radius
        try:
            out = _fillet_edges_build(out, size, None, None, None, there,
                                      chamfer, "smooth", verb)
        except _FilletBuildError:
            return None
    return None if out is shape else out


def fillet_picked_edges(shape, size, edges: list,
                        chamfer: bool = False) -> tuple:
    """Fillet or chamfer these edges and no others. Returns (shape, whether
    it took more than them).

    The kernel carries a blend on along every edge that runs on smoothly,
    so a corner beside an earlier fillet took the next side with it. The
    rounding in the way is taken off a copy, the edges are blended there,
    and what that removed or added is done to `shape` itself. Where it can't
    be taken off the whole chain is blended. So it is for a size that varies,
    which is spread over the chain."""
    constant = isinstance(size, (int, float))
    if constant and size > 0 and shape_kind(shape) == "solid":
        beyond = _edges_run_on_to(shape, edges)
        if not beyond:
            return fillet_edges(shape, size, edges=edges,
                                chamfer=chamfer), False
        bare = _without_roundings(shape, edges, beyond)
        if bare is not None:
            plain, there = bare
            try:
                blended = fillet_edges(plain, size, edges=there,
                                       chamfer=chamfer)
            except GeometryError as exc:
                exc.blamed = []          # numbers of the copy's edges
                raise
            out = _same_change(shape, plain, blended)
            if out is not None:
                return out, False
        return fillet_edges(shape, size, edges=edges, chamfer=chamfer), True
    return fillet_edges(shape, size, edges=edges, chamfer=chamfer), False


def _edges_run_on_to(shape, edges: list) -> list:
    """The edges the kernel would blend along with `edges`, leaving out one
    that only bridges two of them."""
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
    from OCP.Standard import Standard_Failure
    mk = BRepFilletAPI_MakeFillet(shape)
    try:
        for e in edges:
            mk.Add(e)
        runs = [mk.Edge(c, k) for c in range(1, mk.NbContours() + 1)
                for k in range(1, mk.NbEdges(c) + 1)]
    except Standard_Failure:
        return []                        # the blend itself says what is wrong
    ends = [p for e in edges for p in _curve_ends(e)]

    def bridges(edge):
        return all(any(math.dist(p, q) <= tol() for q in ends)
                   for p in _curve_ends(edge))

    return [x for x in runs
            if not any(x.IsSame(e) for e in edges) and not bridges(x)]


def _without_roundings(shape, edges: list, beyond: list):
    """(`shape` without the faces that make `edges` run on smoothly, the
    edges standing in for them there), or None if that cannot be done."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, amap)
    keep = [f for e in edges if amap.Contains(e) for f in amap.FindFromKey(e)]
    gone = []
    for x in beyond:
        if any(_shared_ends(x, e) for e in edges):
            gone += [f for f in amap.FindFromKey(x)
                     if not any(f.IsSame(k) for k in keep + gone)]
    if not gone:
        return None
    op = BRepAlgoAPI_Defeaturing()
    op.SetShape(shape)
    for face in gone:
        op.AddFaceToRemove(face)
    try:
        op.Build()
        if not op.IsDone() or op.Shape().IsNull():
            return None
        plain = unwrap_compound(op.Shape())
    except Exception:                                      # noqa: BLE001
        return None
    if (shape_kind(plain) != "solid" or not is_valid(plain)
            or len(faces_of(plain)) >= len(faces_of(shape))):
        return None
    there = []
    for e in edges:
        inside = sample_curve(e, 5)[1:4]
        stand_in = next((c for c in edges_of(plain) if all(
            distance_point_to_shape(c, tuple(p)) <= tol()
            for p in inside)), None)
        if stand_in is None:
            return None
        if not any(stand_in.IsSame(t) for t in there):
            there.append(stand_in)
    return None if _edges_run_on_to(plain, there) else (plain, there)


def _same_change(shape, before, after):
    """`shape` with what `after` lost and gained against `before`, or None
    where that comes out broken or changes nothing. Nor where an inside
    corner meets an outside rounding or the other way about: what fills the
    one would stand up past the other as a fin."""
    out, changed = shape, False
    grew = volume(before) > volume(shape)
    for op, a, b in ((boolean_difference, before, after),
                     (boolean_union, after, before)):
        try:
            part = boolean_difference(a, b)
        except GeometryError:
            continue
        if abs(volume(part)) <= tol() ** 3:
            continue
        if grew != (op is boolean_difference):
            return None
        try:
            out, changed = op(out, part), True
        except GeometryError:
            return None
    out = unwrap_compound(out)
    if changed:
        out = _seams_merged(out, edges_of(shape))
    if not changed or shape_kind(out) != "solid" or not is_valid(out):
        return None
    return None if abs(volume(out) - volume(shape)) <= tol() ** 3 else out


def _seams_merged(shape, keep: list):
    """`shape` with the faces a boolean left in pieces whole again, the
    edges in `keep` staying."""
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    from .coplanar import without_points_on_planes
    op = ShapeUpgrade_UnifySameDomain(without_points_on_planes(shape),
                                      True, True, False)
    for edge in keep:
        op.KeepShape(edge)
    try:
        op.Build()
        out = unwrap_compound(op.Shape())
    except Exception:                                      # noqa: BLE001
        return shape
    return out if is_valid(out) else shape


def _repaired_input(shape):
    """ShapeFix over `shape` when it fails its own checks, or None when
    the input is fine (the common case — callers skip this cheaply) or
    cannot be repaired."""
    try:
        if is_valid(shape):
            return None
        from OCP.ShapeFix import ShapeFix_Shape
        sf = ShapeFix_Shape(shape)
        sf.Perform()
        fixed = sf.Shape()
    except Exception:
        return None
    return fixed if is_valid(fixed) else None


def _edges_on_repaired(repaired, edges):
    """The repaired shape's edges standing in for picked edges of the
    original — matched by endpoints (either way round) within tol(), the
    closest length breaking a tie — or None when the repair rebuilt the
    wire layout and some edge has no honest stand-in."""
    candidates = edges_of(repaired)
    out = []
    used = set()
    for e in edges:
        p, q = curve_endpoints(e)
        want = curve_length(e)
        best = None
        for k, c in enumerate(candidates):
            if k in used:
                continue
            c0, c1 = curve_endpoints(c)
            same = ((sum((a - b) ** 2 for a, b in zip(c0, p)) <= tol() ** 2
                     and sum((a - b) ** 2 for a, b in zip(c1, q)) <= tol() ** 2)
                    or (sum((a - b) ** 2 for a, b in zip(c0, q)) <= tol() ** 2
                        and sum((a - b) ** 2 for a, b in zip(c1, p)) <= tol() ** 2))
            if not same:
                continue
            gap = abs(curve_length(c) - want)
            if best is None or gap < best[0]:
                best = (gap, k)
        if best is None:
            return None
        k = best[1]
        used.add(k)
        out.append(candidates[k])
    return out


class _FilletBuildError(Exception):
    """A failed or broken blend build, carrying the kernel's blame."""

    def __init__(self, text, blamed):
        super().__init__(text)
        self.text = text
        self.blamed = blamed

    def as_geometry_error(self):
        err = GeometryError(self.text)
        err.blamed = self.blamed
        return err


def _fillet_edges_build(shape, radius, radii, r_pair, law, edges, chamfer,
                        transition, verb):
    """One blend attempt with the requested profile, validated before it
    is returned. Raises _FilletBuildError when the kernel fails or the
    built shape would not pass its own checks."""
    if chamfer:
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer
        mk = BRepFilletAPI_MakeChamfer(shape)
    else:
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
        mk = BRepFilletAPI_MakeFillet(shape)
    targets = edges if edges is not None else edges_of(shape)
    if not targets:
        raise GeometryError("No edges to fillet")
    from OCP.Standard import Standard_Failure
    failure = (f"{verb} failed — the radius or distance may be too large "
               "for the smallest edges; try a smaller value")
    try:
        if r_pair is None and law is None:
            if radii is not None:
                for e, r in zip(targets, radii):
                    mk.Add(float(r), e)
            else:
                for e in targets:
                    mk.Add(float(radius), e)
        else:
            # add bare, then give every contour the profile: the law spans
            # the chain rather than each piece of it
            for e in targets:
                mk.Add(e)
            from OCP.TColgp import TColgp_Array1OfPnt2d
            from OCP.gp import gp_Pnt2d
            # The kernel's own two-radius blend runs an S between them;
            # a start,end fillet is meant to change at an even rate.
            if r_pair is not None:
                points = _straight_law_points([(0.0, r_pair[0]),
                                               (1.0, r_pair[1])], steps=32)
            elif transition == "straight":
                points = _straight_law_points(law)
            else:
                points = law
            arr = TColgp_Array1OfPnt2d(1, len(points))
            for i, (u, r) in enumerate(points, start=1):
                arr.SetValue(i, gp_Pnt2d(u, r))
            for ic in range(1, mk.NbContours() + 1):
                mk.SetRadius(arr, ic, 1)
        if mk.NbContours() == 0:
            raise GeometryError(
                f"No sharp edges to {verb.lower()} — pick an edge where "
                "faces meet at a corner. Existing rounded edges cannot "
                "be resized with this tool.")
        mk.Build()
    except Standard_Failure as exc:
        text, blamed = _fillet_failure(verb, failure, mk, targets)
        raise _FilletBuildError(text, blamed) from exc
    if not mk.IsDone() or mk.Shape().IsNull():
        text, blamed = _fillet_failure(verb, failure, mk, targets)
        raise _FilletBuildError(text, blamed)
    result = unwrap_compound(mk.Shape())
    if not is_valid(result):
        raise _FilletBuildError(
            f"{verb} built a shape that fails its own solid checks — the "
            "radius collapses the narrow faces it runs against; try a "
            "smaller value", [])
    return result


def _blamed_targets(mk, targets) -> tuple[int, str | None, list[int]]:
    """(count, verdict, blamed indexes into targets): what the kernel
    blamed after a failed fillet build. StartsolFailure is the kernel's
    own verdict that a chain cannot even begin — the radius is too big
    for it; TwistedSurface and WalkingFailure name the other two ways a
    blend can die partway."""
    from OCP.ChFiDS import ChFiDS_ErrorStatus
    try:
        n = mk.NbFaultyContours()
    except Exception:
        return 0, None, []
    if n <= 0:
        return 0, None, []
    statuses = []
    blamed = set()
    for i in range(1, n + 1):
        try:
            ic = mk.FaultyContour(i)
            statuses.append(mk.StripeStatus(ic))
            for j in range(1, mk.NbEdges(ic) + 1):
                e = mk.Edge(ic, j)
                for k, t in enumerate(targets):
                    if t.IsSame(e):
                        blamed.add(k)
        except Exception:
            continue
    verdict = None
    if statuses and all(s == ChFiDS_ErrorStatus.ChFiDS_StartsolFailure
                        for s in statuses):
        verdict = "start"
    elif statuses and all(s == ChFiDS_ErrorStatus.ChFiDS_TwistedSurface
                          for s in statuses):
        verdict = "twisted"
    elif statuses and all(s == ChFiDS_ErrorStatus.ChFiDS_WalkingFailure
                          for s in statuses):
        verdict = "walking"
    return n, verdict, sorted(blamed)


def _fillet_failure(verb: str, failure: str, mk,
                    targets) -> tuple[str, list[int]]:
    """The generic failure line sharpened by what the kernel blamed, with
    the blamed edges' indexes for the caller to highlight."""
    n, verdict, blamed = _blamed_targets(mk, targets)
    if n and verdict == "start":
        text = (f"{verb} failed — the radius is too big for {n} of the "
                "picked chains, none of them could even start; try a "
                "smaller value")
    elif n and verdict == "twisted":
        text = (f"{verb} failed — the blend's surface twists along {n} of "
                "the picked chains, usually where the faces meet at a "
                "shallow angle; try a slightly different radius")
    elif n and verdict == "walking":
        text = (f"{verb} failed — the blend could not walk along {n} of "
                "the picked chains; the radius is likely too large for "
                "the faces it must cross")
    elif n:
        text = f"{verb} failed — {n} of the picked chains failed the blend"
    else:
        text = failure
    return text, blamed


def largest_fillet_radius(shape, radius, edges: list | None = None,
                          chamfer: bool = False, tries: int = 9):
    """The largest radius not greater than the requested one that the
    kernel actually builds, or None when even a hair-thin one fails.

    Bisects fillet_edges, so it costs a build per step: call it where a
    fillet already failed, never speculatively."""
    hi = float(radius)

    def builds(r):
        try:
            if edges is None:
                fillet_edges(shape, r, chamfer=chamfer)
            else:
                fillet_picked_edges(shape, r, edges, chamfer=chamfer)
            return True
        except GeometryError:
            return False

    if builds(hi):
        return hi
    lo = 0.0
    for _ in range(tries):
        mid = 0.5 * (lo + hi)
        if mid <= 0:
            break
        if builds(mid):
            lo = mid
        else:
            hi = mid
        if hi - lo <= max(1e-5, hi * 1e-3):
            break
    return lo if lo > 0 else None


def face_normal(face) -> Point:
    """Outward normal of a (near-)planar face, respecting orientation."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType
    from OCP.TopAbs import TopAbs_Orientation
    surf = BRepAdaptor_Surface(face)
    if surf.GetType() != GeomAbs_SurfaceType.GeomAbs_Plane:
        raise GeometryError("Face is not planar")
    d = surf.Plane().Axis().Direction()
    n = (d.X(), d.Y(), d.Z())
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        n = (-n[0], -n[1], -n[2])
    return n


def flat_normal(shape) -> Point | None:
    """The one normal all faces of `shape` share if they lie in one plane,
    whatever kind of surface carries them, else None."""
    from OCP.BRep import BRep_Tool
    from OCP.GeomLib import GeomLib_IsPlanarSurface
    from OCP.TopAbs import TopAbs_Orientation
    normal = None
    for face in faces_of(shape):
        check = GeomLib_IsPlanarSurface(BRep_Tool.Surface_s(face), tol())
        if not check.IsPlanar():
            return None
        d = check.Plan().Axis().Direction()
        n = (d.X(), d.Y(), d.Z())
        if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
            n = (-n[0], -n[1], -n[2])
        if normal is None:
            normal = n
        elif abs(abs(sum(a * b for a, b in zip(n, normal))) - 1.0) > 1e-9:
            return None
    return normal


def curve_normal(shape) -> Point | None:
    """The normal of the plane a curve lies in, or None for a straight one,
    which lies in many, and for one that lies in none."""
    own = getattr(shape, "plane_normal", None) or getattr(shape, "normal",
                                                          None)
    if own is not None:
        return tuple(float(v) for v in own)
    if not isinstance(shape, TopoDS_Shape):
        return None
    if shape.ShapeType() in (occ.EDGE, occ.WIRE) and _straight_run(shape):
        return None
    found = occ.BRepLib_FindSurface(shape, -1.0, True, False)
    if not found.Found():
        return None
    return pnt_tuple(found.Surface().Pln().Axis().Direction())


def _flat_freeform(face) -> bool:
    """A NURBS or Bezier face that lies flat, as Edge Surface makes from
    curves in one plane."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType
    from OCP.GeomLib import GeomLib_IsPlanarSurface
    if BRepAdaptor_Surface(face).GetType() not in (
            GeomAbs_SurfaceType.GeomAbs_BSplineSurface,
            GeomAbs_SurfaceType.GeomAbs_BezierSurface):
        return False
    return GeomLib_IsPlanarSurface(
        BRep_Tool.Surface_s(occ.to_face(face)), tol()).IsPlanar()


def _ends(edge):
    """An edge's first and last points, the way its curve runs."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.TopExp import TopExp
    edge = occ.to_edge(edge.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
    return (pnt_tuple(BRep_Tool.Pnt_s(TopExp.FirstVertex_s(edge))),
            pnt_tuple(BRep_Tool.Pnt_s(TopExp.LastVertex_s(edge))))


def _straight(edge) -> bool:
    """Whether `edge` runs straight from end to end, whatever curve it is
    made on."""
    a, b = _ends(edge)
    span = math.dist(a, b)
    if span <= tol():
        return False
    curve = occ.edge_adaptor(occ.to_edge(edge))
    t0, t1 = curve.FirstParameter(), curve.LastParameter()
    for k in range(1, 8):
        p = pnt_tuple(curve.Value(t0 + (t1 - t0) * k / 8))
        s = sum((p[i] - a[i]) * (b[i] - a[i]) for i in range(3)) / span
        foot = tuple(a[i] + (b[i] - a[i]) * s / span for i in range(3))
        if not 0 <= s <= span or math.dist(p, foot) > tol():
            return False
    return True


def _fresh_edge(edge):
    """A new edge on the same 3D curve as `edge`, carrying no curves on
    any surface: a straight one as a line, since Edge Surface hands back
    even its straight sides as NURBS curves, and the offset kernel faults
    on a face of those rather than failing."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_Orientation
    edge = occ.to_edge(edge.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
    if _straight(edge):
        a, b = _ends(edge)
        return BRepBuilderAPI_MakeEdge(_pnt(a), _pnt(b)).Edge()
    first, last = BRep_Tool.Range_s(edge)
    return BRepBuilderAPI_MakeEdge(BRep_Tool.Curve_s(edge, first, last),
                                   first, last).Edge()


def as_plane(face):
    """`face` as a plane over the same outline, facing the same way, when
    it lies flat on some other surface; `face` itself when it is a plane.
    The new face is built on new edges and shares none, so put it back
    among others by sewing (see `flat_faces_as_planes`). A side shrunk to
    a point, as Edge Surface leaves on a triangle, is dropped: a plane
    needs no such side. GeometryError when the face is curved."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.GeomAbs import GeomAbs_SurfaceType
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.gp import gp_Dir, gp_Pln
    face = occ.to_face(face)
    if (BRepAdaptor_Surface(face).GetType()
            == GeomAbs_SurfaceType.GeomAbs_Plane):
        return face
    if not _flat_freeform(face):
        raise GeometryError("Face is not flat")
    normal = face_point_normal(face)[1]
    forward = occ.to_face(face.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        normal = tuple(-v for v in normal)       # the surface's own way

    def rewired(wire):
        mk = BRepBuilderAPI_MakeWire()
        walk = BRepTools_WireExplorer(wire, forward)
        while walk.More():
            edge = walk.Current()
            if not BRep_Tool.Degenerated_s(edge):
                mk.Add(occ.to_edge(_fresh_edge(edge).Oriented(
                    edge.Orientation())))
            walk.Next()
        if not mk.IsDone():
            raise GeometryError("The flat face's edges do not close")
        return mk.Wire()

    outer = BRepTools.OuterWire_s(forward)
    mk = BRepBuilderAPI_MakeFace(
        gp_Pln(_pnt(centroid(face)), gp_Dir(*normal)), rewired(outer), True)
    exp = TopExp_Explorer(forward, occ.WIRE)
    while exp.More():
        wire = occ.to_wire(exp.Current())
        if not wire.IsSame(outer):
            mk.Add(rewired(wire))
        exp.Next()
    if not mk.IsDone():
        raise GeometryError("The flat face could not be rebuilt as a plane")
    fix = ShapeFix_Face(mk.Face())
    fix.Perform()
    return occ.to_face(fix.Face().Oriented(face.Orientation()))


_flattened = (None, None)       # the last shape flattened, and what it gave


def _count(shape, kind) -> int:
    n, exp = 0, TopExp_Explorer(shape, kind)
    while exp.More():
        n, _ = n + 1, exp.Next()
    return n


def flat_faces_as_planes(shape):
    """`shape` with each flat NURBS or Bezier face rebuilt as a plane over
    the same outline (see `as_plane`), sewn back in, every face keeping
    its place in the order; `shape` itself when there is no such face, or
    when the rebuilt shape would not hold together.

    A Gumball drag asks again on every mouse move with the same shape, so
    the last answer is kept."""
    global _flattened
    if _flattened[0] is not None and shape.IsEqual(_flattened[0]):
        return _flattened[1]
    faces = faces_of(shape)
    if not any(_flat_freeform(f) for f in faces):
        return shape
    out = shape
    try:
        if shape.ShapeType() == occ.FACE:
            out = as_plane(shape)
            if not BRepCheck_Analyzer(out).IsValid():
                out = shape
        else:
            out = _sewn_in_order(
                shape, [as_plane(f) if _flat_freeform(f) else f
                        for f in faces], 0)
    except GeometryError:
        out = shape
    _flattened = (shape, out)
    return out


def _sewn_in_order(shape, faces, ref: int):
    """`faces` sewn into what `shape` is, a surface or a solid, each face
    keeping its place in the order and `faces[ref]` facing the way it
    does now. GeometryError unless they hold together as `shape` did: as
    many faces, in as many pieces, valid, and closed if it was a solid."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepLib import BRepLib
    from OCP.TopoDS import TopoDS_Shell
    from .occ import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    st = shape.ShapeType()
    if st == occ.FACE and len(faces) == 1:
        if not BRepCheck_Analyzer(faces[0]).IsValid():
            raise GeometryError("The face would not hold together")
        return faces[0]
    if not (st == occ.SHELL or (st == occ.SOLID
                                and _count(shape, occ.SHELL) == 1)):
        raise GeometryError("Only one surface or one solid can be rebuilt")
    sew = BRepBuilderAPI_Sewing(tight())
    for f in faces:
        sew.Add(f)
    sew.Perform()
    shell, builder = TopoDS_Shell(), BRep_Builder()
    builder.MakeShell(shell)
    for f in faces:
        builder.Add(shell, sew.Modified(f))
    n, m = (face_point_normal(f)[1] for f in (faces[ref], faces_of(shell)[ref]))
    if sum(a * b for a, b in zip(n, m)) < 0:
        shell = occ.to_shell(shell.Reversed())
    out = shell
    if st == occ.SOLID:
        if not BRep_Tool.IsClosed_s(shell):
            raise GeometryError("The solid would not close")
        out = BRepBuilderAPI_MakeSolid(shell).Solid()
        BRepLib.OrientClosedSolid_s(out)
    if (len(faces_of(out)) != len(faces)
            or len(joined_pieces(out)) != len(joined_pieces(shape))
            or not BRepCheck_Analyzer(out).IsValid()):
        raise GeometryError("The faces would not hold together")
    return out


def _corner_points(shape) -> list:
    """Every corner of `shape`, once."""
    from OCP.BRep import BRep_Tool
    out = []
    exp = TopExp_Explorer(shape, occ.VERTEX)
    while exp.More():
        p = pnt_tuple(BRep_Tool.Pnt_s(occ.to_vertex(exp.Current())))
        if not any(math.dist(p, q) <= tol() for q in out):
            out.append(p)
        exp.Next()
    return out


def _newell(points):
    """The normal a loop of corners winds about, as long as its area."""
    n = [0.0, 0.0, 0.0]
    for p, q in zip(points, points[1:] + points[:1]):
        n[0] += (p[1] - q[1]) * (p[2] + q[2])
        n[1] += (p[2] - q[2]) * (p[0] + q[0])
        n[2] += (p[0] - q[0]) * (p[1] + q[1])
    return tuple(n)


def _twisted_quad(face) -> bool:
    """Whether `face` is the patch through four corners that
    `_face_following` leaves where a quad cannot stay flat: it follows
    its corners again the same way."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType
    surf = BRepAdaptor_Surface(occ.to_face(face))
    if surf.GetType() not in (GeomAbs_SurfaceType.GeomAbs_BezierSurface,
                              GeomAbs_SurfaceType.GeomAbs_BSplineSurface):
        return False
    if (surf.UDegree(), surf.VDegree(), surf.NbUPoles(),
            surf.NbVPoles()) != (1, 1, 2, 2):
        return False
    sides = edges_of(face)
    return (_count(face, occ.WIRE) == 1 and len(sides) == 4
            and all(_straight(e) for e in sides))


def _face_following(face, moving, d, twist: bool):
    """`face` rebuilt through where its corners go when those among
    `moving` are carried by `d` and the rest stay: an edge between two
    that go is carried with them, one between two that stay is kept, and
    one between a corner that goes and one that stays must be straight,
    and is drawn again between them. `face` must be flat, or a twisted
    quad this left before. It comes back a plane if its new outline lies
    in one, and otherwise, if `twist` and it has four sides and no holes,
    the twisted patch through its four corners; anything else is
    refused."""
    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.Geom import Geom_BezierSurface
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.gp import gp_Pln
    try:
        n, _ = _planar_frame(face)
    except GeometryError:
        if not _twisted_quad(face):
            raise GeometryError(
                "A curved face beside it would have to bend") from None
        n = face_point_normal(face)[1]
    reversed_ = face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
    if reversed_:
        n = tuple(-v for v in n)                # the surface's own way
    forward = occ.to_face(face.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(*d))

    def goes(p):
        return any(math.dist(p, q) <= tol() for q in moving)

    def rewired(wire):
        """The wire drawn again, its corners where they go, and those
        corners in order round it."""
        mk, corners, sides = BRepBuilderAPI_MakeWire(), [], []
        walk = BRepTools_WireExplorer(wire, forward)
        while walk.More():
            edge = occ.to_edge(walk.Current())
            walk.Next()
            if BRep_Tool.Degenerated_s(edge):
                continue
            a, b = _ends(edge)
            if goes(a) and goes(b):
                new = BRepBuilderAPI_Transform(_fresh_edge(edge), shift,
                                               True).Shape()
            elif goes(a) or goes(b):
                if not _straight(edge):
                    raise GeometryError(
                        "A curved edge beside it would have to bend")
                a, b = (tuple(p[k] + d[k] for k in range(3)) if goes(p)
                        else p for p in (a, b))
                new = BRepBuilderAPI_MakeEdge(_pnt(a), _pnt(b)).Edge()
            else:
                new = _fresh_edge(edge)
            new = occ.to_edge(new.Oriented(edge.Orientation()))
            mk.Add(new)
            sides.append(new)
            first, last = _ends(new)
            corners.append(first if edge.Orientation()
                           == TopAbs_Orientation.TopAbs_FORWARD else last)
        if not mk.IsDone():
            raise GeometryError("The edges of a face beside it do not close")
        return mk.Wire(), corners, sides

    outer = BRepTools.OuterWire_s(forward)
    wires = [rewired(outer)]
    exp = TopExp_Explorer(forward, occ.WIRE)
    while exp.More():
        wire = occ.to_wire(exp.Current())
        if not wire.IsSame(outer):
            wires.append(rewired(wire))
        exp.Next()

    # which way the new outline winds, as the old one did about `n`
    before = []
    walk = BRepTools_WireExplorer(outer, forward)
    while walk.More():
        if not BRep_Tool.Degenerated_s(occ.to_edge(walk.Current())):
            before.append(pnt_tuple(BRep_Tool.Pnt_s(walk.CurrentVertex())))
        walk.Next()
    sense = 1.0 if sum(a * b for a, b in zip(_newell(before), n)) >= 0 \
        else -1.0
    toward = np.asarray(_newell(wires[0][1]), float) * sense

    pts = []
    for _, _, sides in wires:
        for side in sides:
            curve = occ.edge_adaptor(side)
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            pts.extend(pnt_tuple(curve.Value(t0 + (t1 - t0) * k / 4))
                       for k in range(5))
    pts = np.asarray(pts, float)
    centre = pts.mean(axis=0)
    normal = np.linalg.svd(pts - centre)[2][-1]
    if float(np.dot(normal, toward)) < 0:
        normal = -normal
    if float(np.abs((pts - centre) @ normal).max()) <= tol():
        mk = BRepBuilderAPI_MakeFace(
            gp_Pln(_pnt(tuple(centre)), gp_Dir(*normal)), wires[0][0], True)
        for wire, _, _ in wires[1:]:
            mk.Add(wire)
        if not mk.IsDone():
            raise GeometryError("A face beside it could not be rebuilt")
        fix = ShapeFix_Face(mk.Face())
        fix.Perform()
        return occ.to_face(fix.Face().Oriented(face.Orientation()))

    corners = wires[0][1]
    if not twist or len(wires) > 1 or len(corners) != 4 \
            or not all(_straight(s) for s in wires[0][2]):
        raise GeometryError("Moving it would bend a face beside it")
    poles = TColgp_Array2OfPnt(1, 2, 1, 2)
    for (i, j), p in zip(((1, 1), (2, 1), (2, 2), (1, 2)), corners):
        poles.SetValue(i, j, _pnt(p))
    patch = Geom_BezierSurface(poles)
    mk = BRepBuilderAPI_MakeFace(patch, tight())
    if not mk.IsDone():
        raise GeometryError("A face beside it could not be rebuilt")
    built = mk.Face()
    p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    patch.D1(0.5, 0.5, p, du, dv)
    across = du.Crossed(dv)
    away = (across.X() * toward[0] + across.Y() * toward[1]
            + across.Z() * toward[2]) < 0
    return occ.to_face(built.Reversed() if away != reversed_ else built)


def _with_corners_moved(shape, moving, delta) -> TopoDS_Shape:
    """`shape` with the corners at the points `moving` carried by `delta`,
    the way a mesh modeller moves them: a face all of whose corners go is
    carried whole, a face none of whose corners go stays, and a face in
    between is rebuilt through where its corners went (see
    `_face_following`).

    This is the mesh modeller's rule done corner by corner, for where the
    kernel's draft cannot do it: on a surface, whose open edges have no
    face beyond them to lean, and beside a face lying flat next to the
    one moved, which no draft can turn to meet it (#176).

    A surface may be left with a face twisted through four corners, as a
    mesh modeller leaves a quad; a solid's faces all stay flat, or the
    move is refused, and so is one that runs a solid into itself."""
    d = tuple(float(v) for v in delta)
    solid = shape_kind(shape) == "solid"
    _unit(d)                                  # "Distance is zero"
    shift = gp_Trsf()
    shift.SetTranslation(gp_Vec(*d))
    out, whole, ref = [], 0, None
    for i, f in enumerate(faces_of(shape)):
        going = [any(math.dist(p, q) <= tol() for q in moving)
                 for p in _corner_points(f)]
        if not any(going):
            out.append(f)
        elif all(going):
            out.append(occ.to_face(
                BRepBuilderAPI_Transform(f, shift, True).Shape()))
            whole += 1
        else:
            out.append(_face_following(f, moving, d, not solid))
            continue
        if ref is None:
            ref = i                 # a face that keeps its shape, to face by
    if whole == len(out):
        return translate(shape, d)
    try:
        result = _sewn_in_order(shape, out, 0 if ref is None else ref)
    except GeometryError:
        raise
    except Exception as e:                    # the kernel's own complaints
        raise GeometryError("The faces beside it could not follow") from e
    if solid:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
        if not BRepAlgoAPI_Check(result, True, True).IsValid():
            raise GeometryError("Moving it that far runs the solid into "
                                "itself")
    return result


def move_face(shape, face_index: int, delta: Point) -> TopoDS_Shape:
    """Move a face of a surface or solid by `delta`, any way at all, the
    faces beside it following its corners (see `_with_corners_moved`).
    The Gumball's arrows do this where the kernel's draft cannot (#176)."""
    shape = flat_faces_as_planes(shape)     # a flat Edge Surface is a plane
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    return _with_corners_moved(shape, _corner_points(faces[face_index]),
                               delta)


def face_point_normal(face):
    """A representative surface point and outward unit normal on `face`,
    sampled at its mid-parameter — works for curved faces too (where the
    area centroid can fall off the surface, e.g. a full cylinder wall).
    Returns (point, normal) as 3-tuples; normal follows the face
    orientation (outward on a solid)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.TopAbs import TopAbs_Orientation
    surf = BRepAdaptor_Surface(face)
    u = 0.5 * (surf.FirstUParameter() + surf.LastUParameter())
    v = 0.5 * (surf.FirstVParameter() + surf.LastVParameter())
    props = BRepLProp_SLProps(surf, u, v, 1, 1e-7)
    if not props.IsNormalDefined():
        raise GeometryError("No surface normal at the sample point")
    p, n = props.Value(), props.Normal()
    normal = (n.X(), n.Y(), n.Z())
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        normal = (-normal[0], -normal[1], -normal[2])
    return (p.X(), p.Y(), p.Z()), normal


def mate_frame(face):
    """What a face offers to mate against: ("plane", point, outward
    normal) for a flat face, ("axis", point on the axis near the face,
    axis direction) for a cylinder or cone, else None. By its form, not
    its kind of surface: every face of a Rhino file may be a NURBS."""
    import numpy as np
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType as T
    surf = BRepAdaptor_Surface(face)
    kind = surf.GetType()
    try:
        p, n = face_point_normal(face)
    except GeometryError:
        return None
    if kind == T.GeomAbs_Plane:
        return "plane", p, face_normal(face)
    if kind == T.GeomAbs_Cylinder:
        ax, home = surf.Cylinder().Axis(), (0.0, 0.0, 0.0)
    elif kind == T.GeomAbs_Cone:
        ax, home = surf.Cone().Axis(), (0.0, 0.0, 0.0)
    elif kind in (T.GeomAbs_BSplineSurface, T.GeomAbs_BezierSurface):
        if _flat_freeform(face):
            return "plane", p, n
        ax, home = _round_axis(face, p), p
        if ax is None:
            return None
    else:
        return None
    o, d = ax.Location(), ax.Direction()
    o = np.array([o.X(), o.Y(), o.Z()]) + home
    d = np.array([d.X(), d.Y(), d.Z()])
    foot = o + float(np.dot(np.asarray(p) - o, d)) * d
    return "axis", tuple(float(c) for c in foot), tuple(float(c) for c in d)


def _round_axis(face, home):
    """The axis of a NURBS face that is a cylinder or cone within
    tolerance, measured from `home`, or None. Fitted at the origin: far
    out, at survey coordinates, the fit runs out of decimals."""
    from OCP.ShapeAnalysis import ShapeAnalysis_CanonicalRecognition
    from OCP.gp import gp_Cone, gp_Cylinder
    near = faces_of(translate(face, tuple(-c for c in home)))[0]
    for form, test in ((gp_Cylinder(), "IsCylinder"), (gp_Cone(), "IsCone")):
        if getattr(ShapeAnalysis_CanonicalRecognition(near), test)(
                tol(), form):
            return form.Axis()
    return None


def push_pull(shape, face_index: int, distance: float) -> TopoDS_Shape:
    """SketchUp-style push/pull: extrude a planar face of a solid outward
    (positive) or carve it inward (negative). A surface has no inside to
    add to or carve from, so there the face is carried out on new walls
    either way (#176)."""
    shape = flat_faces_as_planes(shape)     # a flat Edge Surface is a plane
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    face = faces[face_index]
    n = face_normal(face)
    if abs(distance) < tight():
        raise GeometryError("Distance is zero")
    d = float(distance)
    vec = gp_Vec(n[0], n[1], n[2]).Multiplied(abs(d))
    if d < 0:
        vec = gp_Vec(-n[0], -n[1], -n[2]).Multiplied(abs(d))
    prism = BRepPrimAPI_MakePrism(face, vec)
    if shape_kind(shape) == "surface":
        return _carried_on_walls(shape, face, prism)
    if d > 0:
        result = boolean_union(shape, prism.Shape())
    else:
        # Carving takes whatever lies on the prism, and the face itself does:
        # only a solid has the inside that puts it back.
        result = boolean_difference(shape, prism.Shape())
    return unwrap_compound(result)


def _carried_on_walls(shape, face, prism) -> TopoDS_Shape:
    """`shape` with `face` swapped for the far end of `prism`, the walls
    between the two joining it to the old outline, facing as before."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Shell
    from .occ import BRepBuilderAPI_Sewing
    near, far = prism.FirstShape(), prism.LastShape()
    walls = [f for f in faces_of(prism.Shape())
             if not f.IsSame(near) and not f.IsSame(far)]
    kept = [f for f in faces_of(shape) if not f.IsSame(face)]
    sew = BRepBuilderAPI_Sewing(tight())
    for f in kept + walls + faces_of(far):
        sew.Add(f)
    sew.Perform()
    out = unwrap_compound(sew.SewedShape())
    if out.ShapeType() == occ.SHELL:
        fix = ShapeFix_Shell(occ.to_shell(out))
        fix.Perform()
        out = unwrap_compound(fix.Shape())
    if (out.IsNull() or len(faces_of(out)) != len(kept) + len(walls) + 1
            or len(joined_pieces(out)) != len(joined_pieces(shape))
            or not BRepCheck_Analyzer(out).IsValid()):
        raise GeometryError("The face could not be carried out on walls")
    # Sewing settles which way the faces turn, and can settle on the other
    # way round from the surface it was given.
    there = centroid(far)
    moved = next(f for f in faces_of(out)
                 if math.dist(centroid(f), there) < tol())
    n, m = face_normal(face), face_normal(moved)
    if n[0] * m[0] + n[1] * m[1] + n[2] * m[2] < 0:
        out = out.Reversed()
    return out


def split_face(shape, face_index: int, curves: list) -> TopoDS_Shape:
    """`shape` with one face cut along `curves`, the pieces staying faces
    of the same object. A curve off the face is projected onto it along
    the face's normal at the point nearest the curve."""
    shape = unwrap_compound(shape)
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    face = faces[face_index]
    edges = []
    for curve in curves:
        edges += _onto_face(curve, face)
    if not edges:
        raise GeometryError("The curves do not reach the face")
    return _face_imprinted(shape, face, edges, "The curves do not cut the face "
                           "apart: they must cross it from edge to edge or "
                           "close on it")


def inset_face(shape, face_index: int, distance: float) -> TopoDS_Shape:
    """`shape` with a flat face split into a smaller copy of itself, its
    outline `distance` inside the old one, and the ring around it. Holes
    in the face grow by the same distance."""
    d = float(distance)
    if d < tight():
        raise GeometryError("The inset distance must be more than zero")
    shape = flat_faces_as_planes(unwrap_compound(shape))
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    face = faces[face_index]
    outline = inset_outline(face, d)
    links = _corner_links(face, outline)
    return _face_imprinted(shape, face, _wires_in(outline) + links,
                           "The inset could not be cut into the face")


def _corner_links(face, outline) -> list:
    """Lines from each corner of `face` to the corner of the inset outline
    it became, as Blender's inset draws them: they part the ring into flat
    pieces that lean when the inner face is moved. Only between straight
    outlines with as many corners each; a round one stays a whole ring."""
    from OCP.BRep import BRep_Tool
    links = []
    for wire, loop in zip(_wires_in(face), _wires_in(outline)):
        if not all(_straight(e) for e in edges_of(wire) + edges_of(loop)):
            continue
        outer = [BRep_Tool.Pnt_s(occ.to_vertex(v)).Coord()
                 for v in vertices_of(wire)]
        inner = [BRep_Tool.Pnt_s(occ.to_vertex(v)).Coord()
                 for v in vertices_of(loop)]
        if len(outer) < 3 or len(outer) != len(inner):
            continue
        pairs = [(p, min(inner, key=lambda q: math.dist(p, q)))
                 for p in outer]
        if len({q for _p, q in pairs}) != len(inner):
            continue
        links += [make_line(p, q) for p, q in pairs]
    return links


def inset_outline(face, distance: float) -> TopoDS_Shape:
    """The outline of a flat `face` drawn `distance` inside it, holes
    grown by as much: what insetface cuts into it."""
    d = float(distance)
    if d < tight():
        raise GeometryError("The inset distance must be more than zero")
    if flat_normal(face) is None:
        raise GeometryError("Only a flat face can be inset")
    # one wire at a time: the kernel offsets a ring with a square hole in
    # one go to nothing
    from OCP.BRepTools import BRepTools
    outer = BRepTools.OuterWire_s(occ.to_face(face))
    loops = []
    for wire in _wires_in(face):
        grow = -d if wire.IsSame(outer) else d
        loop = _wire_offset(wire, grow)
        if loop is None:
            raise GeometryError("The inset distance is too large for this "
                                "face")
        loops.append(loop)
    inner = make_compound(loops)
    if (not _inside_by(inner, face, d)
            or any(shapes_touch(a, b) for k, a in enumerate(loops)
                   for b in loops[k + 1:])):
        raise GeometryError("The inset distance is too large for this face")
    return inner


def _wire_offset(wire, distance):
    """The closed `wire` drawn `distance` outside itself on its plane, or
    None where it vanishes."""
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
    from OCP.GeomAbs import GeomAbs_JoinType
    from .occ import BRepBuilderAPI_MakeFace
    try:
        disc = BRepBuilderAPI_MakeFace(occ.to_wire(wire), True)
        if not disc.IsDone():
            return None
        mko = BRepOffsetAPI_MakeOffset(
            disc.Face(), GeomAbs_JoinType.GeomAbs_Intersection)
        mko.Perform(float(distance))
        out = mko.Shape() if mko.IsDone() else None
    except Exception:                                   # noqa: BLE001
        return None
    if out is None or out.IsNull() or not edges_of(out):
        return None
    wires = _wires_in(out)
    return wires[0] if len(wires) == 1 else None


def _inside_by(inner, face, d) -> bool:
    """Whether the outline `inner` keeps `d` off every edge of `face`, as a
    real inset does and one folded over itself does not."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    rim = make_compound(edges_of(face))
    gap = BRepExtrema_DistShapeShape(inner, rim)
    if not gap.IsDone() or gap.Value() < d - tol():
        return False
    return all(distance_point_to_shape(face, p) < tol()
               for e in edges_of(inner) for p in _edge_samples(e, 3))


def _edge_samples(edge, count: int) -> list:
    a = occ.edge_adaptor(occ.to_edge(edge))
    t0, t1 = a.FirstParameter(), a.LastParameter()
    out = []
    for k in range(count):
        p = a.Value(t0 + (k + 0.5) / count * (t1 - t0))
        out.append((p.X(), p.Y(), p.Z()))
    return out


def _onto_face(curve, face) -> list:
    """The edges of `curve` lying on `face`: as they are if they already
    do, else projected along the face's normal nearest the curve. []
    where it misses the face."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepProj import BRepProj_Projection
    edges = edges_of(curve)
    if all(distance_point_to_shape(face, p) < tol()
           for e in edges for p in _edge_samples(e, 4)):
        return edges
    near = BRepExtrema_DistShapeShape(curve, face)
    if not near.IsDone() or near.NbSolution() == 0:
        return []
    p = near.PointOnShape2(1)
    normal = _normal_near(face, (p.X(), p.Y(), p.Z()))
    if normal is None:
        return []
    try:
        proj = BRepProj_Projection(occ.to_wire(to_wire(curve)), face,
                                   _dir(normal))
    except Exception:                                   # noqa: BLE001
        return []
    # Over a face with a hole the curve lands in several pieces, all as near
    # to it; round a cylinder it lands on the far side too, further off.
    hits = []
    while proj.More():
        wire = proj.Current()
        hits.append((wire, BRepExtrema_DistShapeShape(wire, curve).Value()))
        proj.Next()
    if not hits:
        return []
    nearest = min(gap for _w, gap in hits)
    return [e for wire, gap in hits if gap < nearest + tol()
            for e in edges_of(wire)]


def _normal_near(face, point) -> Point | None:
    """The normal of `face` at the point of it nearest `point`."""
    from OCP.BRep import BRep_Tool
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.GeomLProp import GeomLProp_SLProps
    flat = flat_normal(face)
    if flat is not None:
        return flat
    surf = BRep_Tool.Surface_s(face)
    on = GeomAPI_ProjectPointOnSurf(_pnt(point), surf)
    if on.NbPoints() == 0:
        return None
    u, v = on.LowerDistanceParameters()
    props = GeomLProp_SLProps(surf, u, v, 1, tight())
    if not props.IsNormalDefined():
        return None
    n = props.Normal()
    return (n.X(), n.Y(), n.Z())


def _face_imprinted(shape, face, tools, refusal: str) -> TopoDS_Shape:
    """`shape` with `tools`, edges or wires lying on `face`, cut into it.
    Refused, with `refusal`, unless the face really came apart and the
    object is the same body as before: as many pieces, as much volume and
    area. The general splitter first, which takes curves crossing each
    other; where it spoils the body, as beside some holes, the face alone
    is split instead."""
    try:
        return _whole_after(shape, _general_split(shape, tools), refusal)
    except GeometryError:
        return _whole_after(shape, _face_split(shape, face, tools), refusal)


def _general_split(shape, tools):
    from OCP.TopTools import TopTools_ListOfShape
    from .occ import BRepAlgoAPI_Splitter
    args, edges = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(shape)
    for t in tools:
        for e in edges_of(t):
            edges.Append(e)
    sp = BRepAlgoAPI_Splitter()
    sp.SetArguments(args)
    sp.SetTools(edges)
    sp.SetFuzzyValue(tight())
    try:
        sp.Build()
    except Exception:                                   # noqa: BLE001
        return None
    return sp.Shape() if sp.IsDone() else None


def _face_split(shape, face, tools):
    from OCP.BRepFeat import BRepFeat_SplitShape
    split = BRepFeat_SplitShape(shape)
    try:
        for t in tools:
            if t.ShapeType() == occ.WIRE:
                split.Add(occ.to_wire(t), occ.to_face(face))
            else:
                for e in edges_of(t):
                    split.Add(occ.to_edge(e), occ.to_face(face))
        split.Build()
    except Exception:                                   # noqa: BLE001
        return None
    return split.Shape() if split.IsDone() else None


def _whole_after(shape, out, refusal: str) -> TopoDS_Shape:
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_Orientation
    if out is None or out.IsNull():
        raise GeometryError(refusal)
    out = unwrap_compound(out)
    if out.ShapeType() == occ.COMPOUND:
        # loose bits of the curves off the face come back beside the body
        kept = [s for s in joined_pieces(out) if faces_of(s)]
        out = unwrap_compound(make_compound(kept)) if kept else out
    loose = any(e.Orientation() in (TopAbs_Orientation.TopAbs_INTERNAL,
                                    TopAbs_Orientation.TopAbs_EXTERNAL)
                for f in faces_of(out) for e in _oriented_edges(f))
    if (out.IsNull() or loose
            or len(faces_of(out)) <= len(faces_of(shape))
            or out.ShapeType() != shape.ShapeType()
            or len(joined_pieces(out)) != len(joined_pieces(shape))
            or not BRepCheck_Analyzer(out).IsValid()):
        raise GeometryError(refusal)
    if shape.ShapeType() == occ.SOLID:
        before, after = volume(shape), volume(out)
        if abs(after - before) > 1e-6 * max(abs(before), 1.0):
            raise GeometryError(refusal)
    before, after = surface_area(shape), surface_area(out)
    if abs(after - before) > 1e-6 * max(before, 1.0):
        raise GeometryError(refusal)
    return out


def _wires_in(shape) -> list:
    from OCP.TopExp import TopExp_Explorer
    out = []
    ex = TopExp_Explorer(shape, occ.WIRE)
    while ex.More():
        out.append(ex.Current())
        ex.Next()
    return out


def _oriented_edges(face) -> list:
    from OCP.TopExp import TopExp_Explorer
    out = []
    ex = TopExp_Explorer(face, occ.EDGE)
    while ex.More():
        out.append(ex.Current())
        ex.Next()
    return out


def offset_faces(shape, offsets: dict) -> TopoDS_Shape:
    """Offset one or more faces of a solid at once, each along its own
    surface normal by its own distance (positive grows the solid). Adjacent
    faces extend (sharp) to meet the moved faces; planar and curved faces,
    and any mix, are handled together. `offsets` maps face_index ->
    distance — e.g. push a cylinder wall to change its radius, or grow a
    slab from both faces at once."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Mode
    from OCP.GeomAbs import GeomAbs_JoinType
    # A boolean hands its solid back in a compound, which the kernel takes
    # for loose faces and offsets into a shell (#160).
    shape = unwrap_compound(shape)
    faces = faces_of(shape)
    if not offsets:
        raise GeometryError("No faces to offset")
    for idx, dist in offsets.items():
        if not (0 <= idx < len(faces)):
            raise GeometryError("Face index out of range")
        if abs(float(dist)) < tight():
            raise GeometryError("Distance is zero")
    # The kernel faults on these rather than failing, and a fault takes
    # the whole app with it (#160), so they never reach it.
    if any(_closes_to_a_point(f) for f in faces):
        raise GeometryError("A face here closes to a point, where it has no "
                            "normal, so it cannot be offset")
    mko = BRepOffset_MakeOffset()
    mko.Initialize(shape, 0.0, tol(), BRepOffset_Mode.BRepOffset_Skin,
                   True, False, GeomAbs_JoinType.GeomAbs_Intersection,
                   False, False)
    for idx, dist in offsets.items():
        mko.SetOffsetOnFace(faces[idx], float(dist))
    try:
        mko.MakeOffsetShape()
    except Exception as exc:                 # noqa: BLE001
        raise GeometryError("Face offset failed") from exc
    out = mko.Shape()
    if not mko.IsDone() or out is None or out.IsNull():
        raise GeometryError("Face offset failed — a distance is probably too "
                            "large for its face")
    out = unwrap_compound(out)
    size = volume(out)
    # turned inside out is no better than flat, and the checker passes both
    if (abs(size) < tight() or size * _rough_volume(shape) < 0
            or not BRepCheck_Analyzer(out).IsValid()):
        raise GeometryError("Face offset produced an invalid solid")
    # One piece in, pieces out: the faces beside ran past each other and
    # the kernel kept what it could, scattered far beyond the shape (#160).
    if out.ShapeType() == occ.COMPOUND and shape.ShapeType() != occ.COMPOUND:
        raise GeometryError("Face offset broke the shape apart, so the "
                            "distance is probably too large")
    return out


def _closes_to_a_point(face) -> bool:
    """A freeform face with one side shrunk to a point, the way EdgeSrf
    makes a triangle. It has no normal at that point, and the offset
    kernel faults there instead of failing."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType
    if BRepAdaptor_Surface(face).GetType() not in (
            GeomAbs_SurfaceType.GeomAbs_BSplineSurface,
            GeomAbs_SurfaceType.GeomAbs_BezierSurface):
        return False
    return any(BRep_Tool.Degenerated_s(e) for e in edges_of(face))


def _walls_stand_square(shape, face, normal) -> bool:
    """Whether every face beside a planar `face` stands square to it all
    along their shared edge, so that moving the face along `normal` only
    lengthens or shortens them."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, amap)
    for edge in edges_of(face):
        beside = [f for f in amap.FindFromKey(edge) if not f.IsSame(face)]
        if len(beside) != 1:
            return False
        other = occ.to_face(beside[0])
        on_other = BRepAdaptor_Curve2d(edge, other)
        surface = BRepAdaptor_Surface(other)
        t0, t1 = on_other.FirstParameter(), on_other.LastParameter()
        for s in (0.1, 0.5, 0.9):
            uv = on_other.Value(t0 + s * (t1 - t0))
            props = BRepLProp_SLProps(surface, uv.X(), uv.Y(), 1, tight())
            if not props.IsNormalDefined():
                return False
            n = props.Normal()
            if abs(n.X() * normal[0] + n.Y() * normal[1]
                   + n.Z() * normal[2]) > 1e-6:
                return False
    return True


def offset_face(shape, face_index: int, distance: float) -> TopoDS_Shape:
    """Move one face along its surface normal.

    A planar face is carried rigidly while its neighbours lean to keep hold
    of its translated outline.  Curved faces retain the surface-offset
    behaviour used to grow, for example, a cylinder's wall.
    """
    out = _offset_face(shape, face_index, distance)
    # Beside a face on its own plane, split or inset out of it, the kernel
    # can merge the two back and hand the solid back as it was.
    if (shape_kind(shape) == "solid" and abs(float(distance)) >= tight()
            and abs(volume(out) - volume(shape))
            < 1e-9 * max(abs(volume(shape)), 1.0)):
        raise GeometryError("The face did not move")
    if not _far_faces_stay(shape, out, [face_index]):
        raise GeometryError("Moving the face carried faces it does not touch")
    # a move stretches what is there; new walls would be an extrusion. A
    # push or pull can leave walls split along their old edges, no new ones
    if len(faces_of(out)) > len(faces_of(shape)) and len(faces_of(
            merge_coplanar_faces(out))) > len(faces_of(
            merge_coplanar_faces(shape))):
        raise GeometryError("Moving the face would raise new walls")
    return out


def _far_faces_stay(before, after, held) -> bool:
    """Whether every face of `before` sharing no corner with the `held`
    faces is still in `after`, where it was. Checked only beside a face on
    the held face's own plane, where the kernel can take the whole plane
    along, as round an inset."""
    flist = faces_of(unwrap_compound(before))
    held_faces = [flist[int(i)] for i in held if 0 <= int(i) < len(flist)]
    if not any(_beside_on_its_plane(before, f) for f in held_faces):
        return True
    moving = {hash(v) for f in held_faces for v in _corners_of(f)}
    now = [(centroid(f), surface_area(f)) for f in faces_of(after)]
    for f in flist:
        if any(hash(v) in moving for v in _corners_of(f)):
            continue
        c, a = centroid(f), surface_area(f)
        if not any(math.dist(c, c2) < tol() and abs(a - a2) < tol()
                   for c2, a2 in now):
            return False
    return True


def _beside_on_its_plane(shape, face) -> bool:
    """Whether a flat `face` shares an edge with another face lying on the
    same plane, as the pieces of a split or inset face do."""
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    normal = flat_normal(face)
    if normal is None:
        return False
    here = centroid(face)
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, amap)
    for edge in edges_of(face):
        if not amap.Contains(edge):
            continue
        for other in amap.FindFromKey(edge):
            if other.IsSame(face):
                continue
            n = flat_normal(other)
            if n is None or abs(sum(a * b for a, b in zip(n, normal))) < 1 - 1e-9:
                continue
            if abs(sum((a - b) * c for a, b, c in
                       zip(centroid(other), here, normal))) < tol():
                return True
    return False


def _offset_face(shape, face_index: int, distance: float) -> TopoDS_Shape:
    d = float(distance)
    faces = faces_of(shape)
    if 0 <= face_index < len(faces) and abs(d) >= tight():
        normal = flat_normal(faces[face_index])
        try:
            along = normal and _held_end_carried(
                shape, [face_index], [], [], tuple(v * d for v in normal))
        except _EndBlocked:
            along = None                      # a push may still carve there
        if along:
            return along
    shape = flat_faces_as_planes(shape)     # a flat Edge Surface is a plane
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    if abs(d) < tight():
        raise GeometryError("Distance is zero")
    try:
        normal, point = _planar_frame(faces[face_index])
    except GeometryError:
        return offset_faces(shape, {face_index: d})

    delta = tuple(v * d for v in normal)
    try:
        adapted = _refit_outline(
            shape, face_index,
            lambda p: tuple(p[k] + delta[k] for k in range(3)))
    except GeometryError:
        # An outline with a curve in it, a hole say, among walls that all
        # stand square: they need only lengthen or shorten, which is a push
        # or a pull. The kernel's offset can fault on these (#160).
        from OCP.GeomAbs import GeomAbs_CurveType
        if (any(occ.edge_adaptor(occ.to_edge(e)).GetType()
                != GeomAbs_CurveType.GeomAbs_Line
                for e in edges_of(faces[face_index]))
                and _walls_stand_square(shape, faces[face_index], normal)):
            return push_pull(shape, face_index, d)
        return offset_faces(shape, {face_index: d})
    held = _face_on_plane(adapted, normal, point, near=point)
    adapted_faces = faces_of(adapted)
    held_index = next((i for i, face in enumerate(adapted_faces)
                       if face.IsSame(held)), None)
    if held_index is None:
        raise GeometryError("The moved face has gone")
    return offset_faces(adapted, {held_index: d})


def _planar_frame(face):
    """(unit normal, a point on the face) for a planar face, oriented
    outward; GeometryError for anything curved."""
    n = face_normal(face)
    length = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
    if length < tight():
        raise GeometryError("Face has no normal")
    n = (n[0] / length, n[1] / length, n[2] / length)
    return n, centroid(face)


def _draft(shape, face, hinge_point, hinge_dir, new_normal):
    """`face` turned about the line (hinge_point, hinge_dir), which lies in
    it, until its normal is `new_normal`; the faces beside it extend or
    trim to meet it. The kernel's draft-angle operation, which is exactly
    this with the words changed: the neutral plane is the one through the
    hinge that stands square to the face, and the draft direction is the
    way the normal leans.

    Returns (result, the face's new index)."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
    from OCP.gp import gp_Pln
    n, _ = _planar_frame(face)
    n2 = tuple(float(v) for v in new_normal)
    cosang = max(-1.0, min(1.0, sum(a * b for a, b in zip(n, n2))))
    angle = math.acos(cosang)
    if angle < 1e-9:
        raise GeometryError("Distance is zero")
    # which way the normal leans, within the face's own plane
    lean = tuple(n2[k] - cosang * n[k] for k in range(3))
    ll = math.sqrt(sum(v * v for v in lean))
    if ll < tight():
        raise GeometryError("The face would be turned right over")
    lean = tuple(v / ll for v in lean)
    a = hinge_dir
    neutral_n = (n[1] * a[2] - n[2] * a[1], n[2] * a[0] - n[0] * a[2],
                 n[0] * a[1] - n[1] * a[0])
    da = BRepOffsetAPI_DraftAngle(shape)
    try:
        da.Add(face, _dir(lean), angle, gp_Pln(_pnt(hinge_point),
                                              _dir(neutral_n)))
        da.Build()
    except Exception as exc:                 # noqa: BLE001
        raise GeometryError("The face cannot be turned that way") from exc
    if not da.IsDone() or da.Shape().IsNull():
        raise GeometryError("Turning the face that far breaks the solid")
    out = unwrap_compound(da.Shape())
    if abs(volume(out)) < tight() or not BRepCheck_Analyzer(out).IsValid():
        raise GeometryError("Turning the face that far breaks the solid")
    moved = da.ModifiedShape(face)
    idx = next((i for i, f in enumerate(faces_of(out)) if f.IsSame(moved)),
               None)
    return out, idx


def _rotated(v, axis, degrees):
    """`v` turned about `axis` (unit) by `degrees`: Rodrigues, in tuples."""
    k = axis
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    kv = (k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2],
          k[0] * v[1] - k[1] * v[0])
    kd = k[0] * v[0] + k[1] * v[1] + k[2] * v[2]
    return tuple(v[i] * c + kv[i] * s + k[i] * kd * (1 - c) for i in range(3))


def _rotate_face_rigidly(shape, face_index, pivot, axis, degrees):
    """Rotate one polygonal face and carry its incident vertices with it.

    Faces touching the held face are rebuilt from their updated boundary;
    this lets a side become a single ruled patch when its fixed far edge and
    rotated near edge are skew.  Faces outside that one-ring stay intact.
    """
    from OCP.BRepCheck import (
        BRepCheck_Analyzer, BRepCheck_Shell, BRepCheck_Status,
    )
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.GeomAbs import GeomAbs_CurveType
    from .occ import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing

    faces = faces_of(shape)
    held = faces[face_index]
    held_vertices = []
    exp = TopExp_Explorer(held, occ.VERTEX)
    while exp.More():
        vertex = occ.to_vertex(exp.Current())
        if not any(vertex.IsSame(other) for other in held_vertices):
            held_vertices.append(vertex)
        exp.Next()

    def is_held(vertex):
        return any(vertex.IsSame(other) for other in held_vertices)

    def turned_point(value):
        relative = tuple(value[k] - pivot[k] for k in range(3))
        turned = _rotated(relative, axis, degrees)
        return tuple(pivot[k] + turned[k] for k in range(3))

    rebuilt = []
    for face in faces:
        if face.IsSame(held):
            rebuilt.append(rotate(face, pivot, axis, degrees))
            continue
        outer = BRepTools.OuterWire_s(face)
        walk = BRepTools_WireExplorer(outer)
        points, edges, touches = [], [], False
        while walk.More():
            edge = occ.to_edge(walk.Current())
            vertex = occ.to_vertex(walk.CurrentVertex())
            point = pnt_tuple(occ.point_of_vertex(vertex))
            on_held = is_held(vertex)
            points.append(turned_point(point) if on_held else point)
            edges.append(edge)
            touches = touches or on_held
            walk.Next()
        if not touches:
            rebuilt.append(face)
            continue
        wires = []
        wire_exp = TopExp_Explorer(face, occ.WIRE)
        while wire_exp.More():
            wires.append(occ.to_wire(wire_exp.Current()))
            wire_exp.Next()
        if len(wires) != 1 or len(points) < 3:
            raise GeometryError("A face beside this one cannot be rebuilt")
        if any(occ.edge_adaptor(edge).GetType()
               != GeomAbs_CurveType.GeomAbs_Line for edge in edges):
            raise GeometryError("A curved face beside this one cannot adapt")
        boundary = make_polyline(points, closed=True)
        try:
            new_face = planar_face(boundary)
        except GeometryError:
            if len(points) != 4:
                new_face = patch_surface([boundary])
            else:
                from OCP.Geom import Geom_BezierSurface
                from OCP.TColgp import TColgp_Array2OfPnt
                poles = TColgp_Array2OfPnt(1, 2, 1, 2)
                poles.SetValue(1, 1, _pnt(points[0]))
                poles.SetValue(2, 1, _pnt(points[1]))
                poles.SetValue(2, 2, _pnt(points[2]))
                poles.SetValue(1, 2, _pnt(points[3]))
                new_face = BRepBuilderAPI_MakeFace(
                    Geom_BezierSurface(poles), tight()).Face()
        new_face = occ.to_face(new_face)
        before_n = face_point_normal(face)[1]
        after_n = face_point_normal(new_face)[1]
        if sum(a * b for a, b in zip(before_n, after_n)) < 0:
            new_face = occ.to_face(new_face.Reversed())
        rebuilt.append(new_face)

    sew = BRepBuilderAPI_Sewing(tight())
    for face in rebuilt:
        sew.Add(face)
    sew.Perform()
    sewn = sew.SewedShape()
    if sewn is None or sewn.IsNull() or sewn.ShapeType() != occ.SHELL:
        raise GeometryError("Rotating the face did not leave one shell")
    shell = occ.to_shell(sewn)
    if BRepCheck_Shell(shell).Closed() \
            != BRepCheck_Status.BRepCheck_NoError:
        raise GeometryError("Rotating the face left an open shell")
    solid_mk = BRepBuilderAPI_MakeSolid(shell)
    if not solid_mk.IsDone():
        raise GeometryError("The rotated shell could not become a solid")
    out = solid_mk.Solid()
    if (shape_kind(out) != "solid" or len(faces_of(out)) != len(faces)
            or not BRepCheck_Analyzer(out).IsValid()):
        raise GeometryError("Rotating the face did not leave a closed solid")
    return out


def tilt_face(shape, face_index: int, point: Point, axis: Point,
              degrees: float) -> TopoDS_Shape:
    """Turn a planar face of a solid about the line through `point` along
    `axis`, which must lie in the face.  Its outline turns rigidly and the
    faces beside it adapt to keep hold of those edges.  A draft angle, a lid
    propped open, a wall leaned back: all this."""
    shape = flat_faces_as_planes(shape)     # a flat Edge Surface is a plane
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    face = faces[face_index]
    n, _ = _planar_frame(face)                # raises for a curved face
    a = tuple(float(v) for v in axis)
    la = math.sqrt(sum(v * v for v in a))
    if la < tight():
        raise GeometryError("No axis to turn about")
    a = (a[0] / la, a[1] / la, a[2] / la)
    if abs(sum(x * y for x, y in zip(a, n))) > 1.0 - 1e-6:
        raise GeometryError("Turning a face about its own normal changes "
                            "nothing")
    if abs(float(degrees)) < 1e-9:
        raise GeometryError("Distance is zero")
    return _rotate_face_rigidly(shape, face_index,
                                tuple(float(v) for v in point), a,
                                float(degrees))


def edge_faces(shape, edge_index: int) -> list:
    """Indices of the faces an edge sits between."""
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    edges = edges_of(shape)
    if not (0 <= edge_index < len(edges)):
        raise GeometryError("Edge index out of range")
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, amap)
    beside = list(amap.FindFromKey(edges[edge_index]))
    return [i for i, f in enumerate(faces_of(shape))
            if any(f.IsSame(b) for b in beside)]


def edge_line(edge):
    """(midpoint, unit direction) of a straight edge; GeometryError for a
    curve."""
    from OCP.GeomAbs import GeomAbs_CurveType
    if occ.edge_adaptor(occ.to_edge(edge)).GetType() \
            != GeomAbs_CurveType.GeomAbs_Line:
        raise GeometryError("Only a straight edge can be moved")
    p0, p1 = curve_endpoints(edge)
    d = tuple(b - a for a, b in zip(p0, p1))
    ld = math.sqrt(sum(v * v for v in d))
    if ld < tight():
        raise GeometryError("Edge has no length")
    return (tuple((a + b) / 2 for a, b in zip(p0, p1)),
            (d[0] / ld, d[1] / ld, d[2] / ld))


def _face_hinge(face, mid, edge_dir):
    """Where a face turns when an edge of it is moved: the line parallel to
    the edge through the corner of the face farthest from it, so the far
    side of the face stays put and the near side follows the edge."""
    best, best_d = None, -1.0
    exp = TopExp_Explorer(face, occ.VERTEX)
    while exp.More():
        p = pnt_tuple(occ.point_of_vertex(occ.to_vertex(exp.Current())))
        exp.Next()
        v = tuple(a - b for a, b in zip(p, mid))
        along = sum(a * b for a, b in zip(v, edge_dir))
        perp = tuple(v[k] - along * edge_dir[k] for k in range(3))
        d = math.sqrt(sum(x * x for x in perp))
        if d > best_d:
            best, best_d = p, d
    if best is None or best_d < tight():
        raise GeometryError("The face has no far side to turn about")
    return best


def move_edge(shape, edge_index: int, delta: Point) -> TopoDS_Shape:
    """Move a straight edge of a solid or surface by `delta`. Each of the
    two planar faces it sits between turns about its own far side until it
    holds the edge's new line, so the faces beside them stretch or trim to
    suit. Lift the top-front edge of a box and the top tilts while the
    front just gets taller; push it outward and it is the front that leans.
    On a surface, where they cannot turn that way, the faces on its
    corners follow them instead (see `_with_corners_moved`).

    A move along the edge's own line is refused: the line is the same line
    and nothing would change."""
    from OCP.BRep import BRep_Tool
    try:
        return _edge_drafted(shape, edge_index, delta)
    except GeometryError:
        if shape_kind(shape) == "solid":
            raise
        edge = edges_of(shape)[edge_index]    # in range, or it raised that
        if BRep_Tool.Degenerated_s(occ.to_edge(edge)):
            raise
        if _along_itself(edge, delta):
            raise GeometryError("Distance is zero") from None
    # corners are where they are, however the faces are rebuilt
    return _with_corners_moved(flat_faces_as_planes(shape),
                               _corner_points(edge), delta)


def _along_itself(edge, delta) -> bool:
    """Whether `delta` runs along a straight `edge`'s own line."""
    if not _straight(edge):
        return False
    a, b = _ends(edge)
    e = _unit(tuple(b[k] - a[k] for k in range(3)))
    along = sum(delta[k] * e[k] for k in range(3))
    return math.dist(tuple(delta[k] - along * e[k] for k in range(3)),
                     (0, 0, 0)) < tight()


def _edge_drafted(shape, edge_index: int, delta: Point) -> TopoDS_Shape:
    """`move_edge` by turning the two faces on the edge."""
    edges = edges_of(shape)
    if not (0 <= edge_index < len(edges)):
        raise GeometryError("Edge index out of range")
    mid, e = edge_line(edges[edge_index])
    d = tuple(float(v) for v in delta)
    along = sum(a * b for a, b in zip(d, e))
    across = tuple(d[k] - along * e[k] for k in range(3))
    if math.sqrt(sum(v * v for v in across)) < tight():
        raise GeometryError("Distance is zero")
    target = tuple(mid[k] + d[k] for k in range(3))
    beside = edge_faces(shape, edge_index)
    if len(beside) != 2:
        raise GeometryError("The edge does not sit between two faces")
    faces = faces_of(shape)
    plan = []                                 # (normal, hinge, new normal)
    for fi in beside:
        n, _ = _planar_frame(faces[fi])       # raises for a curved face
        hinge = _face_hinge(faces[fi], mid, e)
        span = tuple(target[k] - hinge[k] for k in range(3))
        n2 = (span[1] * e[2] - span[2] * e[1], span[2] * e[0] - span[0] * e[2],
              span[0] * e[1] - span[1] * e[0])
        ln = math.sqrt(sum(v * v for v in n2))
        if ln < tight():
            raise GeometryError("The edge cannot be moved into its own face")
        n2 = tuple(v / ln for v in n2)
        if sum(a * b for a, b in zip(n2, n)) < 0:
            n2 = tuple(-v for v in n2)
        plan.append((n, hinge, n2))
    out = shape
    for n, hinge, n2 in plan:
        if abs(sum(a * b for a, b in zip(n, n2))) > 1.0 - 1e-12:
            continue                      # this face already holds the line
        face = _face_on_plane(out, n, hinge, near=target)
        out, _ = _draft(out, face, hinge, e, n2)
    return out


class _EndBlocked(GeometryError):
    """The other end of the solid is in the way of the one being moved."""


def _held_end_carried(shape, faces, edges, vertices, delta):
    """`_end_carried` for held parts, None as well where it fails for any
    reason but the other end being in the way."""
    shape = unwrap_compound(shape)
    flist, elist, corners = faces_of(shape), edges_of(shape), vertices_of(shape)
    if (any(not 0 <= int(i) < len(flist) for i in faces)
            or any(not 0 <= int(i) < len(elist) for i in edges)
            or any(not 0 <= int(i) < len(corners) for i in vertices)
            or len(faces) == len(flist)):
        return None
    moving = {hash(v) for sub in ([flist[int(i)] for i in faces]
                                  + [elist[int(i)] for i in edges])
              for v in _corners_of(sub)}
    moving |= {hash(corners[int(i)]) for i in vertices}
    try:
        return _end_carried(shape, moving, delta)
    except _EndBlocked:
        raise
    except GeometryError:
        return None


def _end_carried(shape, moving: set, delta) -> TopoDS_Shape | None:
    """A solid with the corners whose hashes are `moving` carried along its
    own flat walls, or None where that is not all there is to it.

    The walls only get longer or shorter, so they are drawn anew with their
    outlines. The kernel's offset and draft want every face beside a moved
    one to be a plane between straight edges, and the side of a vault is
    not."""
    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.Geom import Geom_Plane
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.gp import gp_Dir, gp_Pln

    from .coplanar import _flat_side
    if shape_kind(shape) != "solid" or shape.ShapeType() != occ.SOLID:
        return None
    delta = np.asarray(delta, float)
    far = float(np.linalg.norm(delta))
    if far < tight():
        return None
    way = delta / far
    carried, walls, still = [], [], []
    for face in faces_of(shape):
        own = [hash(v) in moving for v in _corners_of(face)]
        (carried if own and all(own) else walls if any(own)
         else still).append(face)
    flats = [_flat_side(f, tol()) for f in walls]
    if not carried or any(s is None or abs(float(s.normal @ way)) > 1e-6
                          for s in flats):
        return None
    if all(isinstance(BRep_Tool.Surface_s(f), Geom_Plane)
           and all(_straight(e) for e in edges_of(f)) for f in walls):
        return None                           # the kernel's own ground

    def at(edge, last):
        curve = occ.edge_adaptor(edge)
        return np.array(curve.Value(curve.LastParameter() if last else
                                    curve.FirstParameter()).Coord())

    redrawn = {}

    def drawn(edge):
        key = hash(edge)
        if key not in redrawn:
            edge = occ.to_edge(edge.Oriented(
                TopAbs_Orientation.TopAbs_FORWARD))
            own = [hash(v) in moving for v in _corners_of(edge)]
            if not any(own):
                redrawn[key] = edge
            elif all(own):
                redrawn[key] = occ.to_edge(translate(edge, tuple(delta)))
            else:
                a, b = at(edge, False), at(edge, True)
                first = own[0] if len(own) == 2 else None
                span = b - a
                length = float(np.linalg.norm(span))
                if (first is None or not _straight(edge) or length < tight()
                        or abs(float(span @ way)) < length * (1 - 1e-9)):
                    raise GeometryError("An edge beside the end leans")
                c, d = (a + delta, b) if first else (a, b + delta)
                if float((d - c) @ span) < tight() * length:
                    raise _EndBlocked("This end would pass the other one")
                redrawn[key] = BRepBuilderAPI_MakeEdge(
                    _pnt(tuple(c.tolist())), _pnt(tuple(d.tolist()))).Edge()
        return redrawn[key]

    def outline(wire, face):
        mk = BRepBuilderAPI_MakeWire()
        walk = BRepTools_WireExplorer(wire, face)
        n = 0
        while walk.More():
            edge = walk.Current()
            mk.Add(occ.to_edge(drawn(edge).Oriented(edge.Orientation())))
            n += 1
            walk.Next()
        if not mk.IsDone() or len(edges_of(mk.Wire())) != n:
            raise GeometryError("A wall's outline does not close")
        return mk.Wire()

    made = []
    for face, side in zip(walls, flats):
        outer = BRepTools.OuterWire_s(face)
        mk = BRepBuilderAPI_MakeFace(
            gp_Pln(_pnt(tuple(side.origin.tolist())),
                   gp_Dir(*side.normal.tolist())), outline(outer, face), True)
        exp = TopExp_Explorer(face, occ.WIRE)
        while exp.More():
            wire = occ.to_wire(exp.Current())
            if not wire.IsSame(outer):
                mk.Add(outline(wire, face))
            exp.Next()
        if not mk.IsDone():
            raise GeometryError("A wall could not be redrawn")
        fix = ShapeFix_Face(mk.Face())
        fix.Perform()
        made.append(fix.Face())
    ends = [occ.to_face(translate(f, tuple(delta))) for f in carried]
    if still:
        near = BRepExtrema_DistShapeShape(make_compound(ends),
                                          make_compound(still))
        was = BRepExtrema_DistShapeShape(make_compound(carried),
                                         make_compound(still))
        if near.Value() <= tol() < was.Value():
            raise _EndBlocked("This end would run into the rest of the "
                              "solid")
    # each face where it was in the order, for what is held by its number
    now = {hash(f): n for f, n in zip(walls + carried + still,
                                      made + ends + still)}
    order = faces_of(shape)
    ref = next(i for i, f in enumerate(order) if hash(f) == hash(carried[0]))
    out = _sewn_in_order(shape, [now[hash(f)] for f in order], ref)
    push = gp_Vec(*delta.tolist())
    grown = 0.0
    for face in carried:
        side = _flat_side(face, tol())
        if side is not None:
            grown += surface_area(face) * float(side.normal @ delta)
        else:
            grown += _sweep_side(face, way) * abs(_rough_volume(
                BRepPrimAPI_MakePrism(face, push).Shape()))
    if not math.isclose(_rough_volume(out), _rough_volume(shape) + grown,
                        rel_tol=1e-4):
        raise GeometryError("The end could not be carried there")
    return out


def move_parts(shape, faces, edges, delta: Point,
               vertices=()) -> TopoDS_Shape:
    """Move a set of faces, edges and corners of a solid together by
    `delta`.

    Moving the parts one after another double counts: moving one tilts
    the faces beside it, which carries the next held part some of the way
    before it is moved its full distance again, so four rim edges moved up
    5 made a box 20 high. The question is which corners move, not where
    each part goes in turn. Every corner of a held face or edge moves by
    `delta`. A face all of whose corners move is carried whole, which is
    an offset along its normal; a face none of whose corners move stays;
    a face in between leans to the one plane through its moved and unmoved
    corners, or the move is refused if there is no such plane. The leans
    are done first, each face once, and then the offsets in one operation,
    so the neighbours extend along their new planes rather than being
    pushed straight and left with a kink.

    With one face or one edge held this is what push, slide and move_edge
    already did; with every face held it is a translation. On a surface,
    where the faces in between cannot lean that way, they are rebuilt
    through the moving corners instead (see `_with_corners_moved`).
    """
    out = _move_parts(shape, faces, edges, delta, vertices)
    if not edges and not len(vertices) and not _far_faces_stay(
            shape, out, faces):
        raise GeometryError("Moving those carried faces they do not touch")
    return out


def _move_parts(shape, faces, edges, delta, vertices):
    split = _each_body(shape, faces, edges, vertices,
                       lambda c, f, e, v: move_parts(c, f, e, delta, vertices=v))
    if split is not None:
        return split
    along = _held_end_carried(shape, faces, edges, vertices, delta)
    if along is not None:
        return along
    try:
        return _parts_drafted(shape, faces, edges, delta, vertices)
    except GeometryError:
        if shape_kind(shape) == "solid":
            raise
        flist, elist = faces_of(shape), edges_of(shape)
        points = vertex_points(shape)
        if (not faces and not edges and not vertices
                or any(not 0 <= int(i) < len(flist) for i in faces)
                or any(not 0 <= int(i) < len(elist) for i in edges)
                or any(not 0 <= int(i) < len(points) for i in vertices)
                or not faces and not vertices
                and all(_along_itself(elist[int(i)], delta)
                        for i in edges)):
            raise
    moving = []
    for part in ([flist[int(i)] for i in faces]
                 + [elist[int(i)] for i in edges]):
        moving += [p for p in _corner_points(part)
                   if not any(math.dist(p, q) <= tol() for q in moving)]
    moving += [tuple(points[int(i)]) for i in vertices
               if not any(math.dist(points[int(i)], q) <= tol()
                          for q in moving)]
    return _with_corners_moved(flat_faces_as_planes(shape), moving, delta)


def _parts_drafted(shape, faces, edges, delta: Point,
                   vertices=()) -> TopoDS_Shape:
    """`move_parts` by leaning the faces in between with the kernel's
    draft, and offsetting the held ones."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    d = tuple(float(v) for v in delta)
    _unit(d)                                  # "Distance is zero"
    flist = faces_of(shape)
    elist = edges_of(shape)
    corners_at = vertex_points(shape)
    held_f = {int(i) for i in faces}
    held_e = {int(i) for i in edges}
    held_v = {int(i) for i in vertices}
    if any(not (0 <= i < len(flist)) for i in held_f):
        raise GeometryError("Face index out of range")
    if any(not (0 <= i < len(elist)) for i in held_e):
        raise GeometryError("Edge index out of range")
    if any(not (0 <= i < len(corners_at)) for i in held_v):
        raise GeometryError("Point index out of range")
    if not held_f and not held_e and not held_v:
        raise GeometryError("Nothing held to move")
    if len(held_f) == len(flist):
        return translate(shape, d)

    def key(p):
        return (round(p[0], 6), round(p[1], 6), round(p[2], 6))

    def corners(sub):
        out = []
        exp = TopExp_Explorer(sub, occ.VERTEX)
        while exp.More():
            p = BRep_Tool.Pnt_s(occ.to_vertex(exp.Current()))
            out.append((p.X(), p.Y(), p.Z()))
            exp.Next()
        return out

    moving = set()
    for i in held_f:
        moving.update(key(p) for p in corners(flist[i]))
    for i in held_e:
        moving.update(key(p) for p in corners(elist[i]))
    for i in held_v:
        moving.add(key(corners_at[i]))

    drafts = []                               # (n, hinge, axis, n2, near)
    offsets = {}                              # face index -> distance
    for fi, face in enumerate(flist):
        pts = corners(face)
        mine = [key(p) in moving for p in pts]
        if not any(mine):
            continue
        n, _ = _planar_frame(face)            # raises for a curved face
        if all(mine):
            along = sum(a * b for a, b in zip(d, n))
            if abs(along) > tight():
                offsets[fi] = along
            continue
        rim = corners(BRepTools.OuterWire_s(occ.to_face(face)))
        rim_mine = [key(p) in moving for p in rim]
        if any(rim_mine) and len(rim) < len(pts):
            # a hole's corners follow the leaning plane, they do not pin it
            pts, mine = rim, rim_mine
        # a leaning face: the one plane through where its corners will be
        import numpy as np
        target = np.array([[p[k] + (d[k] if m else 0.0) for k in range(3)]
                           for p, m in zip(pts, mine)], float)
        centre = target.mean(axis=0)
        _, sv, vt = np.linalg.svd(target - centre)
        n2 = vt[-1]
        if len(pts) > 3 and sv[-1] > tol() * 10:
            raise GeometryError(
                "Moving those together would bend a face beside them")
        n2 = tuple(float(v) for v in n2)
        if sum(a * b for a, b in zip(n2, n)) < 0:
            n2 = tuple(-v for v in n2)
        if sum(a * b for a, b in zip(n2, n)) > 1.0 - 1e-10:
            continue                          # the plane already holds them
        fixed = [p for p, m in zip(pts, mine) if not m]
        near = tuple(float(v) for v in
                     target[[m for m in mine]].mean(axis=0))
        hinge = max(fixed, key=lambda p: math.dist(p, near))
        axis = _unit((n[1] * n2[2] - n[2] * n2[1], n[2] * n2[0] - n[0] * n2[2],
                      n[0] * n2[1] - n[1] * n2[0]))
        drafts.append((n, hinge, axis, n2, near))
    if not drafts and not offsets:
        raise GeometryError("Distance is zero")

    out = shape
    for n, hinge, axis, n2, near in drafts:
        face = _face_on_plane(out, n, hinge, near=near)
        out, _ = _draft(out, face, hinge, axis, n2)
    if offsets:
        # the held faces' planes are untouched by the leans, so each is
        # found again by its plane on whatever the leans left behind
        again = {}
        now = faces_of(out)
        for fi, along in offsets.items():
            n, c = _planar_frame(flist[fi])
            face = _face_on_plane(out, n, c, near=c)
            again[next(i for i, f in enumerate(now) if f.IsSame(face))] = along
        out = offset_faces(out, again)
    return out


def _face_on_plane(shape, normal, point, near):
    """The planar face of `shape` lying in the plane (point, normal), the
    one nearest `near` if the plane carries more than one."""
    best, best_d = None, math.inf
    for f in faces_of(shape):
        try:
            n, c = _planar_frame(f)
        except GeometryError:
            continue
        if sum(a * b for a, b in zip(n, normal)) < 1.0 - 1e-6:
            continue
        off = sum((c[k] - point[k]) * normal[k] for k in range(3))
        if abs(off) > tol() * 10:
            continue
        d = math.dist(c, near)
        if d < best_d:
            best, best_d = f, d
    if best is None:
        raise GeometryError("The face beside the edge has gone")
    return best


def _unit(v):
    length = math.sqrt(sum(x * x for x in v))
    if length < tight():
        raise GeometryError("Distance is zero")
    return tuple(x / length for x in v)


def _refit_outline(shape, face_index: int, moved) -> TopoDS_Shape:
    """Carry every edge of a planar face to `moved(point)` of itself, and
    turn each face beside it until it holds the edge's new line.

    `moved` must keep straight edges straight (a translation or a scale
    does). A neighbour keeps the corner of itself farthest from the edge
    where it is, so its far side stays put and its near side follows: the
    mesh modeller's rule, where the faces beside a dragged face lean to
    keep hold of it. Two neighbours cannot share one draft, so they are
    turned one after the other, each found again on the solid the last
    one left behind by the plane it is still in.
    """
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    face = faces[face_index]
    _planar_frame(face)                       # raises for a curved face
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, amap)
    plan, seen = [], []
    for edge in edges_of(face):
        mid, direction = edge_line(edge)      # raises for a curved edge
        p0, p1 = curve_endpoints(edge)
        q0, q1 = moved(p0), moved(p1)
        new_dir = _unit(tuple(b - a for a, b in zip(q0, q1)))
        beside = [f for f in amap.FindFromKey(edge) if not f.IsSame(face)]
        if len(beside) != 1:
            raise GeometryError("The face is not part of a closed solid")
        other = occ.to_face(beside[0])      # the map hands back plain shapes
        if any(other.IsSame(s) for s in seen):
            raise GeometryError("A face beside this one touches it twice")
        seen.append(other)
        n, _ = _planar_frame(other)           # raises for a curved neighbour
        hinge = _face_hinge(other, mid, direction)
        span = tuple(h - q for h, q in zip(hinge, q0))
        n2 = (new_dir[1] * span[2] - new_dir[2] * span[1],
              new_dir[2] * span[0] - new_dir[0] * span[2],
              new_dir[0] * span[1] - new_dir[1] * span[0])
        try:
            n2 = _unit(n2)
        except GeometryError:
            raise GeometryError("The edge would land on the far side of the "
                                "face beside it") from None
        if sum(a * b for a, b in zip(n2, n)) < 0:
            n2 = tuple(-v for v in n2)
        if sum(a * b for a, b in zip(n2, n)) > 1.0 - 1e-10:
            continue                          # already holds the new line
        axis = _unit((n[1] * n2[2] - n[2] * n2[1], n[2] * n2[0] - n[0] * n2[2],
                      n[0] * n2[1] - n[1] * n2[0]))
        near = tuple((a + b) / 2 for a, b in zip(q0, q1))
        plan.append((n, hinge, axis, n2, near))
    if not plan:
        raise GeometryError("Distance is zero")
    out = shape
    for n, hinge, axis, n2, near in plan:
        other = _face_on_plane(out, n, hinge, near=near)
        out, _ = _draft(out, other, hinge, axis, n2)
    return out


def slide_face(shape, face_index: int, delta: Point) -> TopoDS_Shape:
    """Slide a planar face of a solid or surface within its own plane by
    `delta`; the faces beside it lean to keep hold of its edges, so a box
    shears. On a surface, where they cannot lean that way, they follow
    its corners (see `_with_corners_moved`). The part of `delta` along the
    normal is refused rather than dropped: that is a move, and the arrow
    along the normal does it."""
    shape = flat_faces_as_planes(shape)     # a flat Edge Surface is a plane
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    n, _ = _planar_frame(faces[face_index])
    d = tuple(float(v) for v in delta)
    out_of_plane = sum(a * b for a, b in zip(d, n))
    if abs(out_of_plane) > tight():
        raise GeometryError("A face slides within its own plane; the arrow "
                            "along the normal moves it out of it")
    _unit(d)                                  # "Distance is zero" for nothing
    try:
        return _refit_outline(shape, face_index,
                              lambda p: tuple(a + b for a, b in zip(p, d)))
    except GeometryError:
        if shape_kind(shape) == "solid":
            raise
    return _with_corners_moved(shape, _corner_points(faces[face_index]), d)


def scale_face(shape, face_index: int, factor: float,
               axis: Point | None = None) -> TopoDS_Shape:
    """Scale a planar face of a solid about its own centre, within its own
    plane, every way or along `axis` only; the faces beside it lean to keep
    hold of its edges, so a box tapers to a frustum or flares."""
    shape = flat_faces_as_planes(shape)     # a flat Edge Surface is a plane
    faces = faces_of(shape)
    if not (0 <= face_index < len(faces)):
        raise GeometryError("Face index out of range")
    face = faces[face_index]
    n, c = _planar_frame(face)
    k = float(factor)
    if k <= tight():
        raise GeometryError("Factor must be positive")
    if abs(k - 1.0) < 1e-9:
        raise GeometryError("Distance is zero")
    if axis is None:
        def moved(p):
            return tuple(c[i] + (p[i] - c[i]) * k for i in range(3))
    else:
        a = tuple(float(v) for v in axis)
        along = sum(x * y for x, y in zip(a, n))
        try:
            a = _unit(tuple(a[i] - along * n[i] for i in range(3)))
        except GeometryError:
            raise GeometryError("Scaling a face along its own normal changes "
                                "nothing") from None

        def moved(p):
            t = sum((p[i] - c[i]) * a[i] for i in range(3)) * (k - 1.0)
            return tuple(p[i] + a[i] * t for i in range(3))
    return _refit_outline(shape, face_index, moved)


def face_long_direction(face) -> Point | None:
    """Unit direction of the longest straight edge of a face, or None when
    it has no straight edges."""
    from OCP.GeomAbs import GeomAbs_CurveType
    best, best_len = None, 0.0
    for e in edges_of(face):
        if occ.edge_adaptor(occ.to_edge(e)).GetType() \
                != GeomAbs_CurveType.GeomAbs_Line:
            continue
        p0, p1 = curve_endpoints(e)
        d = tuple(b - a for a, b in zip(p0, p1))
        ld = math.sqrt(sum(v * v for v in d))
        if ld > best_len:
            best, best_len = (d[0] / ld, d[1] / ld, d[2] / ld), ld
    return best


#: How far Cap may give way to close an opening whose border is not quite
#: clean, in multiples of the tolerance: a scanned or traced model leaves
#: millimetre edges, corners a hair apart and borders a hair out of plane.
_CAP_GIVE = (1, 3, 10)


def cap_holes(shape, report: dict | None = None) -> TopoDS_Shape:
    """Close planar openings of a surface/shell and solidify if possible.

    The openings are first taken exactly as drawn. Where that closes
    nothing or would leave broken geometry, the shape is tidied within a
    few times the tolerance and tried again: slivers narrower than that and
    faces lying on another one go, edges that close are sewn, shorter edges
    of a border are dropped and a border that far out of its plane is laid
    in it. Faces hanging off the rest by one side, where the rest closes
    without them, are handed back loose rather than lost.

    `report`, when given, is filled with how far that had to go: "within"
    (the distance), "dropped" (faces tidied away), "loose" (faces taken
    off, for the caller to keep), "caps" (faces put in) and "curved" (how
    many of those are no plane)."""
    best, error = None, None
    # taking faces off is the last thing tried: a roof face whose eaves are
    # the open border hangs by its ridge too, and is no stray leaf
    tries = [(give, False) for give in (0, *_CAP_GIVE)]
    tries += [(give, True) for give in _CAP_GIVE]
    for give, flaps in tries:
        within = give * tol()
        try:
            # on a copy: sewing widens the tolerances of what it is given in
            # place, the object's own and every later try's included
            out, dropped, loose, caps = _capped(
                BRepBuilderAPI_Copy(shape).Shape(), within, flaps)
        except GeometryError as exc:
            error = error or exc
            continue
        why = defect(out)
        if why is not None:
            error = error or GeometryError(f"Cap would leave {why}")
            continue
        if not free_boundaries(out):
            best = (out, within, dropped, loose, caps)
            break
        best = best or (out, within, dropped, loose, caps)
    if best is None:
        raise error or GeometryError("No closable planar openings found")
    out, within, dropped, loose, caps = best
    if report is not None:
        curved = sum(1 for f in caps if not _is_plane(f))
        report.update(within=within, dropped=dropped, loose=loose,
                      caps=len(caps), curved=curved)
    return out


def _capped(shape, within: float, flaps: bool = False):
    """(shape capped, faces tidied away, faces taken off loose, the faces
    put in). Faces hanging off the rest are taken off only if `flaps`."""
    dropped = 0
    if _stretched(shape):
        shape = join_surfaces(_unstretched(faces_of(shape)), within or None)
    if within:
        kept = _tidy_faces(faces_of(shape), within)
        dropped = len(faces_of(shape)) - len(kept)
        shape = join_surfaces(kept, within)
        if dropped and not free_boundaries(shape):
            return shape, dropped, [], []    # tidying alone closed it
    try:
        out, caps = _cap_openings(shape, within)
    except GeometryError:
        if not flaps:
            raise
        out = None
    if not flaps or (out is not None and not free_boundaries(out)):
        return out, dropped, [], caps
    taken = _flaps(shape)
    if not taken:
        raise GeometryError("No closable planar openings found")
    rest = join_surfaces([f for f in faces_of(shape)
                          if not any(f.IsSame(x) for x in taken)], within)
    caps = []
    if free_boundaries(rest):
        rest, caps = _cap_openings(rest, within)
    if free_boundaries(rest):
        raise GeometryError("No closable planar openings found")
    return rest, dropped, taken, caps


def _cap_openings(shape, within: float):
    """(shape with its openings filled, the faces filling them)."""
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds

    # sewn within the distance already, so the borders are read as they are
    closed = ShapeAnalysis_FreeBounds(shape).GetClosedWires()
    lids = []
    existing = faces_of(shape)
    if closed is not None and not closed.IsNull():
        exp = TopExp_Explorer(closed, occ.WIRE)
        while exp.More():
            wire = occ.to_wire(exp.Current())
            exp.Next()
            # as drawn where that fills it, read within the distance only
            # where it does not
            for how in dict.fromkeys((0.0, within)):
                whole = _opening_faces(wire, how, existing)
                if any(_uncovered(f, existing, how) for f in whole):
                    lids = _even_odd(lids, _merged_pieces(whole, how),
                                     within or tight())
                    break
    # what lies in a lid is cut out only once the lids are all one: the
    # lintel over a window lies in the window's lid, and in the wall's
    # around it, which the window's takes out again
    caps = [part for lid in lids for part in _uncovered(lid, existing, within)]
    if not caps:
        raise GeometryError("No closable planar openings found")
    # Keep every component and only promote shells that are actually closed.
    sew = within or None
    sewn = join_surfaces([shape, *caps], sew)
    pieces = [join_surfaces([piece], sew) for piece in joined_pieces(sewn)]
    from OCP.BRepLib import BRepLib
    for piece in pieces:
        if piece.ShapeType() == occ.SOLID:
            BRepLib.OrientClosedSolid_s(occ.to_solid(piece))
    out = pieces[0] if len(pieces) == 1 else make_compound(pieces)
    return out, caps


def _overlapping(faces, within: float) -> bool:
    """Whether any two of the pieces of an opening cover the same ground,
    as a fan of chords across a twisted border can."""
    for i, a in enumerate(faces):
        for b in faces[i + 1:]:
            if _overlap_area(a, b, within) > within ** 2:
                return True
    return False


def _even_odd(caps, faces, within: float) -> list:
    """The lids so far and those of one more opening, where they overlap
    neither: an opening inside another one in its plane, such as a niche
    in a wall that is missing too, stays open in the lid of the larger."""
    if not caps:
        return list(faces)
    over = [c for c in caps if any(_overlap_area(c, f, within) > within ** 2
                                   for f in faces)]
    if not over:
        return caps + list(faces)
    rest = [c for c in caps if not any(c is o for o in over)]
    mine, theirs = make_compound(faces), make_compound(over)
    both = (faces_of(_fuzzy(BRepAlgoAPI_Cut, theirs, mine, within))
            + faces_of(_fuzzy(BRepAlgoAPI_Cut, mine, theirs, within)))
    return rest + [f for f in both if surface_area(f) > tight()]


def _overlap_area(a, b, within: float = 0.0) -> float:
    """The area two faces share, those up to `within` apart taken as one:
    two lids of one wall traced apart lie in planes a hair apart."""
    try:
        return surface_area(_fuzzy(BRepAlgoAPI_Common, a, b, within))
    except GeometryError:
        return 0.0


def _merged_pieces(faces, within: float) -> list:
    """The pieces of one opening with those in one plane made one face
    again, where that stays sound."""
    if len(faces) < 2:
        return faces
    try:
        merged = faces_of(unify_same_domain(
            join_surfaces(faces, within or None)))
    except Exception:                                       # noqa: BLE001
        return faces
    if merged and all(defect(f) is None for f in merged):
        return merged
    return faces


def _is_plane(face) -> bool:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType
    return (BRepAdaptor_Surface(occ.to_face(face)).GetType()
            == GeomAbs_SurfaceType.GeomAbs_Plane)


def _flaps(shape) -> list:
    """Faces most of whose border is free: they hang off the rest by a side
    at most, a fin or a loose leaf rather than part of a wall."""
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    from OCP.TopExp import TopExp
    owners = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, owners)
    out = []
    for face in faces_of(shape):
        edges = edges_of(face)
        around = sum(curve_length(e) for e in edges)
        free = sum(curve_length(e) for e in edges
                   if owners.FindFromKey(e).Size() < 2)
        if around > 0 and free > around / 2:
            out.append(face)
    return out


def _stretched(shape) -> bool:
    """Whether some edge reaches far past the tolerance: sewn over a gap
    it never closed, by an old Join or Cap that widened it in place."""
    from OCP.BRep import BRep_Tool
    most = tol() * _MOST_GIVE
    return any(BRep_Tool.Tolerance_s(e) > most for e in edges_of(shape))


def _unstretched(faces) -> list:
    """The faces each on its own again, at the tolerance, to be sewn anew:
    what the stretched edges seemed to join shows up as the gap it is."""
    from OCP.ShapeFix import ShapeFix_Face, ShapeFix_ShapeTolerance
    out = []
    for face in faces:
        try:
            own = _from_own_curves(face)
        except GeometryError:
            own = BRepBuilderAPI_Copy(face).Shape()
        ShapeFix_ShapeTolerance().SetTolerance(own, tight())
        mend = ShapeFix_Face(occ.to_face(own))
        mend.SetPrecision(tol())
        mend.SetMaxTolerance(tol())
        mend.Perform()
        out.append(mend.Face())
    return out


def _from_own_curves(face):
    """The face rebuilt from the curves on its own surface. An old sewing
    gave its edges the 3D curves and corners of the neighbours it was
    stretched to; only the curves on the surface still say where it ends."""
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d
    from OCP.BRepLib import BRepLib
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.TopAbs import TopAbs_Orientation

    forward = occ.to_face(face.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
    surface = BRep_Tool.Surface_s(forward)
    build = BRep_Builder()

    def rewired(wire):
        runs = []
        walk = BRepTools_WireExplorer(wire, forward)
        while walk.More():
            edge = walk.Current()
            walk.Next()
            if BRep_Tool.Degenerated_s(edge):
                continue
            ad = BRepAdaptor_Curve2d(edge, forward)
            ends = (ad.FirstParameter(), ad.LastParameter())
            if edge.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                ends = ends[::-1]
            corners = [surface.Value(*_uv(ad.Value(t))) for t in ends]
            runs.append((edge, ends, corners))
        if not runs:
            raise GeometryError("No edges")
        starts = [BRepBuilderAPI_MakeVertex(c[0]).Vertex()
                  for _, _, c in runs]
        mk = BRepBuilderAPI_MakeWire()
        for i, (edge, ends, corners) in enumerate(runs):
            v0, v1 = starts[i], starts[(i + 1) % len(runs)]
            gap = corners[1].Distance(BRep_Tool.Pnt_s(v1))
            if gap > tol():
                raise GeometryError("The face's own edges do not close")
            build.UpdateVertex(v1, max(BRep_Tool.Tolerance_s(v1), gap * 1.01,
                                       tight()))
            c2d = BRep_Tool.CurveOnSurface_s(edge, forward, 0.0, 0.0)
            if ends[0] > ends[1]:
                v0, v1, ends = v1, v0, ends[::-1]
            made = BRepBuilderAPI_MakeEdge(c2d, surface, v0, v1, *ends)
            if not made.IsDone():
                raise GeometryError("Could not rebuild an edge")
            new = made.Edge()
            BRepLib.BuildCurves3d_s(new)
            mk.Add(occ.to_edge(new.Oriented(edge.Orientation())))
        if not mk.IsDone():
            raise GeometryError("The face's own edges do not close")
        return mk.Wire()

    outer = BRepTools.OuterWire_s(forward)
    mk = BRepBuilderAPI_MakeFace(surface, rewired(outer), True)
    exp = TopExp_Explorer(forward, occ.WIRE)
    while exp.More():
        wire = occ.to_wire(exp.Current())
        exp.Next()
        if not wire.IsSame(outer):
            mk.Add(rewired(wire))
    if not mk.IsDone():
        raise GeometryError("Could not rebuild the face")
    return mk.Face().Oriented(face.Orientation())


def _uv(p2d):
    return p2d.X(), p2d.Y()


def _tidy_faces(faces, within: float) -> list:
    """The faces without slivers narrower than `within` and without those
    lying on a larger one: what a scan or a sloppy trace leaves behind, and
    what sewing within that distance would fold into a shell that cannot
    be turned all one way out."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    # in their own order: sewing goes by it, and smallest first once sewed
    # a tower's open side shut with edges stretched ten metres wide
    kept = [f for f in faces if _mean_width(f) > within]
    rank = sorted(range(len(kept)), key=lambda k: surface_area(kept[k]))
    boxes = [bbox(f) for f in kept]
    out = []
    for at, i in enumerate(rank):
        face = kept[i]
        area = surface_area(face)
        (lo, hi) = boxes[i]
        middle = BRepBuilderAPI_MakeVertex(_pnt(centroid(face))).Vertex()
        lying = False
        for j in rank[at + 1:]:
            other, (olo, ohi) = kept[j], boxes[j]
            # a face lying on another is all but inside its box, and its
            # middle on it, before the boolean is worth asking
            if any(lo[k] < olo[k] - within or hi[k] > ohi[k] + within
                   for k in range(3)):
                continue
            if BRepExtrema_DistShapeShape(middle, other).Value() > within:
                continue
            if _overlap_area(face, other, within) > area * 0.9:
                lying = True
                break
        if not lying:
            out.append(i)
    return [kept[i] for i in sorted(out)]


def _mean_width(face) -> float:
    """Twice the area over the perimeter: a strip's width, a disc's
    radius."""
    edges = edges_of(face)
    around = sum(curve_length(e) for e in edges)
    return 2.0 * surface_area(face) / around if around > 0 else 0.0


def _covered_share(face, existing) -> float:
    """How much of a face the existing ones already cover, 0 to 1."""
    area = surface_area(face)
    if area <= 0:
        return 1.0
    return min(1.0, sum(_overlap_area(face, f) for f in existing) / area)


def _uncovered(face, existing, within: float) -> list:
    """What of a lid is still open. None of it where faces there already
    cover most of it, as a flat wall's own outline is covered by the wall;
    where they cover a little, the lid with that cut out, as round a
    small face lying in a window."""
    area = surface_area(face)
    over, shared = [], 0.0
    for original in existing:
        a = _overlap_area(face, original, within)
        if a > max(tol() ** 2, area * 1e-9):
            over.append(original)
            shared += a
    if not over:
        return [face]
    if shared > area / 2:
        return []
    rest = _fuzzy(BRepAlgoAPI_Cut, face, make_compound(over),
                  within or tight())
    return [f for f in faces_of(rest) if surface_area(f) > tight()]


def _opening_faces(wire, within: float, existing=()) -> list:
    """The flat faces filling one opening. Exactly, a border that is no
    plane fills nothing. Within a distance, edges shorter than it go, a
    border that runs through one corner twice is split into its loops
    there (where they overlap was already covered, so the opening is what
    an odd number of them enclose), and a loop that is no plane is cut
    along straight chords into pieces that are."""
    if not within:
        mk = BRepBuilderAPI_MakeFace(wire, True)
        return [mk.Face()] if mk.IsDone() else []
    from OCP.BRepTools import BRepTools_WireExplorer
    edges = []
    walk = BRepTools_WireExplorer(wire)
    while walk.More():
        edges.append(walk.Current())
        walk.Next()
    kept = [e for e in edges if curve_length(e) > within]
    loops, path = [], []
    for e in kept:
        start = _pnt(_oriented_ends(e)[0])
        for j, (_, earlier) in enumerate(path):
            if start.Distance(earlier) <= within:
                loops.append([edge for edge, _ in path[j:]])
                del path[j:]
                break
        path.append((e, start))
    if path:
        loops.append([edge for edge, _ in path])
    region = []
    for loop in loops:
        faces = []
        for cut in (_plane_pieces, _flat_pieces, _chord_pieces):
            faces = [_loop_face(part, plane, within)
                     for part, plane in cut(loop, within)]
            # in pieces, none may lie on what is there already: that is a
            # cut across the model, not a lid
            if (faces and all(f is not None for f in faces)
                    and not _overlapping(faces, within)
                    and (len(faces) == 1 or not any(
                        _covered_share(f, existing) > 0.1 for f in faces))):
                break
            faces = []
        if not faces:
            continue
        if not region:
            region = faces
            continue
        others, mine = make_compound(region), make_compound(faces)
        region = (faces_of(_fuzzy(BRepAlgoAPI_Cut, others, mine, within))
                  + faces_of(_fuzzy(BRepAlgoAPI_Cut, mine, others, within)))
    return [f for f in region if surface_area(f) > tight()]


def _flat_pieces(edges, within: float) -> list:
    """[(edges, plane)] covering a closed loop of edges: the loop itself
    when it lies in a plane within `within`, else the plane most of its
    corners lie in, bounded by them, and what stands out of it between two
    of them cut off along a straight chord and taken apart the same way.
    So a crown of gables comes apart into the flat ring and its gable
    triangles. What no plane fits, such as a piece with a bowed edge, comes
    back with None for its plane, to be filled with a curved patch."""
    import numpy as np
    from OCP.gp import gp_Pln
    samples = [np.array(_edge_samples(e)) for e in edges]
    pts = np.vstack(samples)
    centre = pts.mean(axis=0)
    _, _, axes = np.linalg.svd(pts - centre)
    if np.abs((pts - centre) @ axes[-1]).max() <= within:
        return [(edges, gp_Pln(_pnt(tuple(centre)), _dir(tuple(axes[-1]))))]
    n = len(edges)
    corners = np.array([_oriented_ends(e)[0] for e in edges])
    best = None
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                normal = np.cross(corners[j] - corners[i],
                                  corners[k] - corners[i])
                size = np.linalg.norm(normal)
                if size <= within * max(np.ptp(corners, axis=0).max(), 1.0):
                    continue
                normal /= size
                near = np.abs((corners - corners[i]) @ normal) <= within
                score = (int(near.sum()), size)
                if best is None or score > best[0]:
                    best = (score, corners[i], normal, near)
    if best is None or best[0][0] < 3:
        return [(edges, None)]
    _, origin, normal, near = best
    on = [i for i in range(n) if near[i]]

    def lies(e_index):
        return bool(np.abs((samples[e_index] - origin) @ normal).max()
                    <= within)

    def chord(a, b):
        return BRepBuilderAPI_MakeEdge(_pnt(tuple(corners[a])),
                                       _pnt(tuple(corners[b]))).Edge()

    main, pieces = [], []
    for at, a in enumerate(on):
        b = on[(at + 1) % len(on)]
        if (a + 1) % n == b and lies(a):
            main.append(edges[a])
            continue
        run = [edges[k % n] for k in range(a, a + ((b - a) % n or n))]
        if len(on) == 1:
            return [(edges, None)]
        main.append(chord(a, b))
        if len(run) == len(edges):
            return [(edges, None)]          # it would only go round again
        pieces += _flat_pieces(run + [chord(b, a)], within)
    plane = gp_Pln(_pnt(tuple(origin)), _dir(tuple(normal)))
    return [(main, plane)] + pieces


def _plane_pieces(edges, within: float) -> list:
    """[(edges, plane)] like _flat_pieces, for a border that runs through a
    few planes in turn, as the open side and bottom of a tower do: each
    run of edges in one plane becomes a wall, closed along the lines where
    the planes meet and, for three or more, at the point they all meet in,
    the corner the model never had. Empty where the border is not made so."""
    import numpy as np
    from OCP.gp import gp_Pln
    n = len(edges)
    samples = [np.array(_edge_samples(e)) for e in edges]
    corners = [np.array(_oriented_ends(e)[0]) for e in edges]

    def flat(first, count):
        """(point, normal) of edges first.. first+count-1 round the loop
        when they span one plane, else None."""
        pts = np.vstack([samples[(first + k) % n] for k in range(count)])
        centre = pts.mean(axis=0)
        _, spread, axes = np.linalg.svd(pts - centre)
        if spread[1] <= within or np.abs(
                (pts - centre) @ axes[-1]).max() > within:
            return None
        return centre, axes[-1]

    # the fewest runs, each of edges in one plane, the border falls into
    best = None
    for start in range(n):
        reach = {0: []}                 # edges covered -> runs so far
        for done in range(n):
            if done not in reach:
                continue
            for count in range(2, n - done + 1):
                found = flat(start + done, count)
                if found is None:
                    continue
                runs = reach[done] + [(found, [(start + done + k) % n
                                                for k in range(count)])]
                if done + count not in reach or len(runs) < len(
                        reach[done + count]):
                    reach[done + count] = runs
        if n in reach and (best is None or len(reach[n]) < len(best)):
            best = reach[n]
    if best is None or len(best) < 2:
        return []
    planes = [plane for plane, _ in best]
    runs = [(k, run) for k, (_, run) in enumerate(best)]
    joints = [corners[r[1][0]] for r in runs]   # where each run begins
    meet = None
    if len(runs) > 2:
        # the one point on every plane: the corner they all close on
        normals = np.array([planes[r[0]][1] for r in runs])
        offsets = np.array([planes[r[0]][1] @ planes[r[0]][0] for r in runs])
        meet, *_ = np.linalg.lstsq(normals, offsets, rcond=None)
        if np.abs(normals @ meet - offsets).max() > within:
            return []

    def line(a, b):
        if np.linalg.norm(a - b) <= within:
            return []
        return [BRepBuilderAPI_MakeEdge(_pnt(tuple(a)), _pnt(tuple(b))).Edge()]

    out = []
    for k, (plane_index, run) in enumerate(runs):
        begin = joints[k]
        end = joints[(k + 1) % len(runs)]
        closing = (line(end, begin) if meet is None
                   else line(end, meet) + line(meet, begin))
        if not closing:
            return []
        origin, normal = planes[plane_index]
        out.append(([edges[i] for i in run] + closing,
                    gp_Pln(_pnt(tuple(origin)), _dir(tuple(normal)))))
    return out


def _chord_pieces(edges, within: float) -> list:
    """[(edges, plane)] like _flat_pieces, cut one chord at a time: each
    takes the flat piece that leaves the rest nearest to a plane. For a
    border too twisted for one plane to hold most of its corners."""
    import numpy as np
    from OCP.gp import gp_Pln
    samples = [np.array(_edge_samples(e)) for e in edges]
    corners = [np.array(_oriented_ends(e)[0]) for e in edges]

    def fit(parts):
        pts = np.vstack(parts)
        centre = pts.mean(axis=0)
        _, spread, axes = np.linalg.svd(pts - centre)
        off = np.abs((pts - centre) @ axes[-1]).max()
        return centre, axes[-1], off, spread[1] if len(spread) > 1 else 0.0

    def plane(centre, normal):
        return gp_Pln(_pnt(tuple(centre)), _dir(tuple(normal)))

    centre, normal, off, _ = fit(samples)
    if off <= within:
        return [(edges, plane(centre, normal))]
    n = len(edges)
    best = None
    for i in range(n):
        for j in range(i + 2, n if i else n - 1):
            if np.linalg.norm(corners[i] - corners[j]) <= within:
                continue
            a = samples[i:j]
            b = samples[j:] + samples[:i]
            for flat, rest, side in ((a, b, 0), (b, a, 1)):
                c, nrm, off, wide = fit(flat)
                if off > within or wide <= within:
                    continue
                left = fit(rest + [corners[i][None], corners[j][None]])[2]
                score = (left, -len(flat))
                if best is None or score < best[0]:
                    best = (score, i, j, side, c, nrm)
    if best is None:
        return [(edges, None)]
    _, i, j, side, c, nrm = best
    there = BRepBuilderAPI_MakeEdge(_pnt(tuple(corners[j])),
                                    _pnt(tuple(corners[i]))).Edge()
    back = BRepBuilderAPI_MakeEdge(_pnt(tuple(corners[i])),
                                   _pnt(tuple(corners[j]))).Edge()
    a = edges[i:j] + [there]
    b = edges[j:] + edges[:i] + [back]
    flat, rest = (a, b) if side == 0 else (b, a)
    return [(flat, plane(c, nrm))] + _chord_pieces(rest, within)


def _edge_samples(edge, n: int = 8) -> list:
    ad = occ.edge_adaptor(occ.to_edge(edge))
    t0, t1 = ad.FirstParameter(), ad.LastParameter()
    return [pnt_tuple(ad.Value(t0 + (t1 - t0) * i / n)) for i in range(n + 1)]


def _vertices_of(edge) -> tuple:
    from OCP.TopExp import TopExp
    e = occ.to_edge(edge)
    return TopExp.FirstVertex_s(e, True), TopExp.LastVertex_s(e, True)


def _oriented_ends(edge) -> tuple[Point, Point]:
    """(start, end) of an edge as its orientation runs it."""
    from OCP.BRep import BRep_Tool
    from OCP.TopExp import TopExp
    first = TopExp.FirstVertex_s(occ.to_edge(edge), True)
    last = TopExp.LastVertex_s(occ.to_edge(edge), True)
    return (pnt_tuple(BRep_Tool.Pnt_s(first)),
            pnt_tuple(BRep_Tool.Pnt_s(last)))


def _loop_face(edges, plane, within: float):
    """A flat face on `plane` bounded by `edges`, gaps and tolerances up to
    `within` mended; None where they enclose nothing. With no plane, the
    smoothest patch through the edges instead."""
    from OCP.ShapeExtend import ShapeExtend_WireData
    from OCP.ShapeFix import ShapeFix_Face, ShapeFix_Wire
    if plane is None:
        return _patch_face(edges, within)
    data = ShapeExtend_WireData()
    for e in edges:
        data.Add(e)
    fix = ShapeFix_Wire()
    fix.Load(data)
    fix.SetFace(BRepBuilderAPI_MakeFace(plane).Face())
    fix.SetPrecision(within)
    fix.SetMaxTolerance(within)
    fix.ClosedWireMode = True
    fix.Perform()
    mk = BRepBuilderAPI_MakeFace(plane, fix.Wire(), True)
    if not mk.IsDone():
        return None
    mend = ShapeFix_Face(mk.Face())
    mend.SetPrecision(within)
    mend.SetMaxTolerance(within)
    mend.Perform()
    face = occ.to_face(mend.Face()) if mend.Face().ShapeType() == occ.FACE \
        else None
    if face is None or surface_area(face) <= tight():
        return None
    # a border standing off the plane is only bridged by stretching its
    # edges: that lid would not lie on the opening
    from OCP.BRep import BRep_Tool
    if any(BRep_Tool.Tolerance_s(e) > 2 * within for e in edges_of(face)):
        return None
    return face


def _patch_face(edges, within: float):
    """A curved face spanning a closed loop of edges, touching each; None
    where it cannot be made or would stray from them."""
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
    from OCP.GeomAbs import GeomAbs_Shape
    fill = BRepOffsetAPI_MakeFilling()
    for e in edges:
        fill.Add(occ.to_edge(e), GeomAbs_Shape.GeomAbs_C0)
    try:
        fill.Build()
    except Exception:                                       # noqa: BLE001
        return None
    if not fill.IsDone() or fill.G0Error() > within:
        return None
    face = fill.Shape()
    if face.ShapeType() != occ.FACE or not is_valid(face) \
            or surface_area(face) <= tight():
        return None
    return occ.to_face(face)


def _fuzzy(op, a, b, within: float):
    """Boolean `op` of a by b, edges within `within` taken as touching."""
    from OCP.TopTools import TopTools_ListOfShape
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(a)
    tools.Append(b)
    run = op()
    run.SetArguments(args)
    run.SetTools(tools)
    run.SetFuzzyValue(within)
    # left alone, it widens the tolerances of a and b in place
    run.SetNonDestructive(True)
    run.Build()
    if not run.IsDone():
        raise GeometryError("Could not close the opening")
    return run.Shape()


#: How far past the tolerance an edge may be taken to reach before it counts
#: as broken: sewing widens what it has to, and a wide edge "closes" a gap
#: metres across that is in truth still open.
_MOST_GIVE = 100


def defect(shape) -> str | None:
    """What makes a shape unfit for the drawing, or None when it is sound:
    anything BRepCheck refuses, an edge of no length, a solid without
    volume, a surface without area. Meshes, pictures and the like are not
    B-reps and pass."""
    if not isinstance(shape, TopoDS_Shape) or shape.IsNull():
        return None
    from OCP.BRep import BRep_Tool
    stretched = tol() * _MOST_GIVE
    for edge in edges_of(shape):
        if BRep_Tool.Tolerance_s(edge) > stretched:
            return "an edge stretched far beyond the tolerance"
        if BRep_Tool.Degenerated_s(edge):
            continue
        if any(v.IsNull() for v in _vertices_of(edge)):
            return "an edge without its end points"
        p0, p1 = _oriented_ends(edge)
        if math.dist(p0, p1) <= tight() and curve_length(edge) <= tight():
            return "an edge of zero length"
    if not faces_of(shape):
        return None
    if not is_valid(shape):
        return "invalid geometry"
    # by thickness and width rather than by volume and area, which say
    # nothing without a size to go with them: a small screw in a drawing in
    # metres has hardly any volume, and is not flat
    kind = shape_kind(shape)
    area = surface_area(shape)
    if kind == "solid" and abs(_rough_volume(shape)) <= tight() * area:
        return "a solid without volume"
    if kind == "surface" and area <= tight() * sum(
            curve_length(e) for e in edges_of(shape)):
        return "a surface without area"
    return None


def intersect_shapes(a, b) -> list:
    """Intersection curves between two shapes (surface/solid)."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    sec = BRepAlgoAPI_Section(a, b)
    sec.Build()
    if not sec.IsDone():
        raise GeometryError("Intersection failed")
    edges = edges_of(sec.Shape())
    if not edges:
        raise GeometryError("The objects do not intersect")
    return _curve_pieces([_lean_edge(e) for e in edges], [])


#: A walked intersection with no more control points than this is kept.
_LEAN_POLES = 8


def _lean_edge(edge):
    """A walked intersection, a polyline of every step OCCT took, redrawn
    as a line or a smooth curve of few control points within the
    tolerance; anything exact, or that no lean curve fits, as it was."""
    from OCP.GeomAbs import GeomAbs_CurveType, GeomAbs_Shape
    ad = occ.edge_adaptor(edge)
    if ad.GetType() != GeomAbs_CurveType.GeomAbs_BSplineCurve:
        return edge
    poles = ad.BSpline().NbPoles()
    if poles <= _LEAN_POLES:
        return edge
    t0, t1 = ad.FirstParameter(), ad.LastParameter()
    n = max(4 * poles, 64)
    params = [t0 + (t1 - t0) * i / (n - 1) for i in range(n)]
    pts = [ad.Value(t) for t in params]
    limit = tol()
    try:
        first, last = pts[0], pts[-1]
        if first.Distance(last) > limit and all(
                _off_segment(p, first, last) <= limit for p in pts):
            return BRepBuilderAPI_MakeEdge(first, last).Edge()
        arr = TColgp_Array1OfPnt(1, n)
        for i, p in enumerate(pts, start=1):
            arr.SetValue(i, p)
        fit = GeomAPI_PointsToBSpline(arr, 3, 8, GeomAbs_Shape.GeomAbs_C2,
                                      limit / 2)
        if not fit.IsDone() or fit.Curve().NbPoles() >= poles:
            return edge
        lean = BRepBuilderAPI_MakeEdge(fit.Curve()).Edge()
        between = [ad.Value((a + b) / 2) for a, b in zip(params, params[1:])]
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape
        for p in between[::max(1, len(between) // 32)]:
            v = BRepBuilderAPI_MakeVertex(p).Vertex()
            if BRepExtrema_DistShapeShape(v, lean).Value() > limit:
                return edge
        return lean
    except Exception:                                       # noqa: BLE001
        return edge


def _off_segment(p, a, b) -> float:
    """How far `p` lies from the segment a-b."""
    ab = gp_Vec(a, b)
    ap = gp_Vec(a, p)
    t = max(0.0, min(1.0, ap.Dot(ab) / ab.SquareMagnitude()))
    return p.Distance(a.Translated(ab.Multiplied(t)))


def _plane_extent(shape, point: Point) -> float:
    """How far a cutting plane must reach to pass right through a shape.

    Measured from the plane's own point, because a plane placed off to
    one side still has to span back across the object.
    """
    (mn, mx) = bbox(shape)
    far = max(math.dist((x, y, z), point)
              for x in (mn[0], mx[0])
              for y in (mn[1], mx[1])
              for z in (mn[2], mx[2]))
    return far * 1.5 or 1.0


def section_curves(shape, point: Point, normal: Point) -> list:
    """The curves where an unbounded plane crosses a shape.

    A plane that misses comes back empty rather than raising. A section
    is normally asked of several objects at once, and the ones the plane
    sails past are not an error: only the caller knows whether missing
    everything is worth complaining about.
    """
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from .occ import gp_Pln
    sec = BRepAlgoAPI_Section(shape, gp_Pln(_pnt(point), _dir(normal)))
    sec.Build()
    if not sec.IsDone():
        raise GeometryError("Section failed")
    edges = edges_of(sec.Shape())
    return _curve_pieces(edges, []) if edges else []


def section_regions(shape, point: Point, normal: Point) -> list:
    """The filled faces a plane cuts out of a solid.

    The cut itself rather than its outline, which is what a section
    drawing shows and what a hatch needs. An outline cannot say which
    side of it is material, so a pipe cut across reads as two unrelated
    circles instead of a ring of wall with a bore down the middle.

    A surface has no inside and so gives back nothing here. Ask
    `section_curves` for that, and for a plane that misses.
    """
    from .occ import gp_Pln
    reach = _plane_extent(shape, point)
    mk = BRepBuilderAPI_MakeFace(gp_Pln(_pnt(point), _dir(normal)),
                                 -reach, reach, -reach, reach)
    if not mk.IsDone():
        raise GeometryError("Section failed")
    try:
        common = boolean_intersection(shape, mk.Face())
    except GeometryError:
        return []
    return faces_of(common)


def face_loops(face, count: int = 96) -> list:
    """A face's rings as point loops, the ring around the outside first.

    Everything that draws or fills a cut face wants the same two things
    from it: which ring to run a line around, and which rings to leave
    empty.

    Walked edge by edge, so every corner is a point of the loop: a ring
    sampled evenly along its length cut each corner off, and a section's
    cut line drew the chamfer. A straight edge is its two ends; a curved
    one is followed to within a hundred-thousandth of the face's size, or
    `count` points round a whole circle where that is finer.
    """
    import math
    import numpy as np
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    from OCP.TopAbs import TopAbs_REVERSED
    f = occ.to_face(face)
    outer = BRepTools.OuterWire_s(f)
    lo, hi = bbox(f)
    size = float(np.linalg.norm(np.subtract(hi, lo))) or 1.0
    rings, holes = [], []
    exp = TopExp_Explorer(f, occ.WIRE)
    while exp.More():
        wire = occ.to_wire(exp.Current())
        exp.Next()
        pts = []
        walk = BRepTools_WireExplorer(wire, f)
        while walk.More():
            edge = walk.Current()
            walk.Next()
            ad = BRepAdaptor_Curve(edge)
            a, b = ad.FirstParameter(), ad.LastParameter()
            if ad.GetType() == GeomAbs_Line:
                seq = [ad.Value(a), ad.Value(b)]
            else:
                deflection = max(size * 1e-5, 1e-9)
                try:
                    radius = ad.Circle().Radius() \
                        if ad.GetType() == GeomAbs_Circle else None
                except Exception:                          # noqa: BLE001
                    radius = None
                if radius:
                    deflection = min(deflection, radius * (
                        1 - math.cos(math.pi / max(count, 8))))
                sample = GCPnts_QuasiUniformDeflection(ad, deflection, a, b)
                seq = ([sample.Value(i)
                        for i in range(1, sample.NbPoints() + 1)]
                       if sample.IsDone() and sample.NbPoints() >= 2
                       else [ad.Value(a), ad.Value(b)])
            if edge.Orientation() == TopAbs_REVERSED:
                seq.reverse()
            for p in seq:
                q = (p.X(), p.Y(), p.Z())
                if not pts or math.dist(pts[-1], q) > size * 1e-9:
                    pts.append(q)
        if len(pts) > 1 and math.dist(pts[0], pts[-1]) <= size * 1e-9:
            pts.pop()
        if len(pts) < 3:
            pts = sample_curve(wire, count)
        (rings if wire.IsSame(outer) else holes).append(pts)
    return rings + holes


def contour(shape, direction: Point = (0, 0, 1),
            spacing: float = 10.0) -> list[tuple[float, list]]:
    """Slice a shape into section curves at regular intervals.

    Returns [(offset_along_direction, [curves]), ...]."""
    import numpy as np
    if spacing <= 0:
        raise GeometryError("Spacing must be positive")
    d = np.asarray(direction, float)
    d = d / np.linalg.norm(d)
    (mn, mx) = bbox(shape)
    corners = [np.array([x, y, z]) for x in (mn[0], mx[0])
               for y in (mn[1], mx[1]) for z in (mn[2], mx[2])]
    lo = min(float(np.dot(c, d)) for c in corners)
    hi = max(float(np.dot(c, d)) for c in corners)
    out = []
    level = lo + spacing
    while level < hi - 1e-6:
        try:
            curves = section_curves(shape, tuple(d * level), tuple(d))
        except GeometryError:
            curves = []      # one sour level must not lose the others
        if curves:
            out.append((level - lo, curves))
        level += spacing
    if not out:
        raise GeometryError("No contours produced (check the spacing)")
    return out


def offset_surface(shape, distance: float) -> TopoDS_Shape:
    """Offset a surface/shell by a distance along its normals.

    Corners stay sharp: the faces are extended until they meet rather than
    rounded off (the kernel's default), so a box offsets to a bigger box.
    Rounding them is a fillet, done afterwards if wanted. Where the kernel
    can't carry the faces on until they meet, as where an arc closed by a
    flat side was extruded, it gives up, and the edges are rounded as they
    were before rather than the offset failing.
    """
    from OCP.GeomAbs import GeomAbs_JoinType
    for join in (GeomAbs_JoinType.GeomAbs_Intersection,
                 GeomAbs_JoinType.GeomAbs_Arc):
        made = _offset_shape(shape, distance, join)
        if made is not None:
            return made
    raise GeometryError("Offset surface failed")


def _offset_shape(shape, distance: float, join):
    """The kernel's offset of a surface or solid with edges joined by
    `join`, or None where it gave up."""
    from OCP.BRepOffset import BRepOffset_Mode
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
    from OCP.GeomAbs import GeomAbs_JoinType
    mk = BRepOffsetAPI_MakeOffsetShape()
    try:
        mk.PerformByJoin(shape, float(distance), tol(),
                         BRepOffset_Mode.BRepOffset_Skin, False, False, join)
    except Exception:                     # noqa: BLE001 - the kernel's own
        return None
    if not mk.IsDone() or mk.Shape().IsNull():
        return None
    made = mk.Shape()
    # the round join is what this did before, unchecked; a sharp one that
    # comes back broken is no better than none
    if join == GeomAbs_JoinType.GeomAbs_Intersection and not is_valid(made):
        return None
    return made


def face_index_near(shape, point: Point) -> int:
    """Index into faces_of(shape) of the face closest to a point — the face
    a click on the solid landed on."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    v = BRepBuilderAPI_MakeVertex(_pnt(point)).Vertex()
    best = None
    for i, face in enumerate(faces_of(shape)):
        dist = BRepExtrema_DistShapeShape(v, face)
        if dist.IsDone() and (best is None or dist.Value() < best[0]):
            best = (dist.Value(), i)
    if best is None:
        raise GeometryError("No face there")
    return best[1]


def shell_solid(shape, thickness: float,
                open_faces=()) -> TopoDS_Shape:
    """Hollow a solid with a uniform wall thickness, grown inward.

    `open_faces` are indices into faces_of(shape): those faces are taken
    away, so the shell is open there — a box with its top picked becomes a
    tray. With none, the solid stays closed around a sealed void, which
    looks no different from outside.

    Corners stay sharp: the walls are extended until they meet rather than
    rounded off (the kernel's default), so a star shells to a star. Rounding
    them is a fillet, done afterwards if wanted.

    The kernel can report success and hand the solid back unhollowed: every
    face of an arc closed by a flat edge, the inner walls of a U, a flat
    running tangent into a curve. Whatever it returns is therefore measured,
    and when nothing was taken away the cavity is cut out instead.

    With no face to open it is no use at all: it hands back the solid moved
    in by the wall, which is the inside of the shell and not the shell, and
    measures as hollowed, so a closed shell is always cut out (#121).
    """
    if shape_kind(shape) != "solid":
        raise GeometryError("Shell needs a closed solid")
    t = abs(float(thickness))
    faces = faces_of(shape)
    picked = []
    for idx in sorted(set(open_faces)):
        if not 0 <= idx < len(faces):
            raise GeometryError("That face is not on the solid")
        picked.append(faces[idx])
    if picked:
        result = _thick_solid(shape, picked, t)
        if result is not None and _is_hollowed(shape, result):
            return result
    return _carved_shell(shape, picked, t)


def _is_hollowed(shape, result) -> bool:
    """Whether a shell really took material away and is a sound solid."""
    return (is_valid(result)
            and 0 < volume(result) < volume(shape) * (1 - 1e-6))


def _thick_solid(shape, picked: list, thickness: float):
    """The kernel's own shell, or None when it could not make one."""
    from OCP.BRepOffset import BRepOffset_Mode
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
    from OCP.GeomAbs import GeomAbs_JoinType
    from OCP.TopTools import TopTools_ListOfShape
    removed = TopTools_ListOfShape()
    for face in picked:
        removed.Append(face)
    mk = BRepOffsetAPI_MakeThickSolid()
    try:
        mk.MakeThickSolidByJoin(shape, removed, -thickness, tol(),
                                BRepOffset_Mode.BRepOffset_Skin, False, False,
                                GeomAbs_JoinType.GeomAbs_Intersection)
    except Exception:
        return None
    # a null shape must stop here: measuring one kills the process
    if not mk.IsDone() or mk.Shape().IsNull():
        return None
    return mk.Shape()


def _inward_offset(shape, thickness: float):
    """The solid shrunk by a distance, and the builder that made it.

    Intersection keeps inside corners sharp but gives up on most curved
    faces; arcs only round the corners that point into the solid, so a
    profile with none loses nothing by falling back to them.
    """
    from OCP.BRepOffset import BRepOffset_Mode
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
    from OCP.GeomAbs import GeomAbs_JoinType
    for join, inter in ((GeomAbs_JoinType.GeomAbs_Intersection, False),
                        (GeomAbs_JoinType.GeomAbs_Arc, False),
                        (GeomAbs_JoinType.GeomAbs_Arc, True)):
        mk = BRepOffsetAPI_MakeOffsetShape()
        try:
            mk.PerformByJoin(shape, -thickness, tol(),
                             BRepOffset_Mode.BRepOffset_Skin, inter, False,
                             join)
        except Exception:
            continue
        if not mk.IsDone() or mk.Shape().IsNull():
            continue
        if _is_hollowed(shape, mk.Shape()):
            return mk.Shape(), mk
    raise GeometryError("Shell failed (thickness may exceed the solid's "
                        "smallest feature)")


def _thicken_face(face, distance: float) -> TopoDS_Shape:
    """A solid swept from a face along its own normals."""
    from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Mode
    from OCP.GeomAbs import GeomAbs_JoinType
    mk = BRepOffset_MakeOffset()
    try:
        mk.Initialize(face, distance, tol(), BRepOffset_Mode.BRepOffset_Skin,
                      False, False, GeomAbs_JoinType.GeomAbs_Intersection,
                      True)
        mk.MakeOffsetShape()
    except Exception as exc:
        raise GeometryError("Shell failed at the opening") from exc
    if not mk.IsDone() or mk.Shape().IsNull():
        raise GeometryError("Shell failed at the opening")
    return mk.Shape()


def _carved_shell(shape, picked: list, thickness: float) -> TopoDS_Shape:
    """Shell by subtraction: take away the solid shrunk by the wall, then a
    plug through the wall at each open face.

    The plug is what lies both under the open face and over its image on
    the shrunken solid, so the opening stops at the walls either side, and
    a wall meeting it at an inside corner keeps its full thickness.
    """
    inner, offset = _inward_offset(shape, thickness)
    past = thickness * 1.01
    result = boolean_difference(shape, inner)
    for face in picked:
        images = list(offset.Modified(face)) or list(offset.Generated(face))
        if not images:
            raise GeometryError("Shell failed (thickness may exceed the "
                                "solid's smallest feature)")
        under = _thicken_face(face, -past)
        for image in images:
            plug = boolean_intersection(under, _thicken_face(image, past))
            result = boolean_difference(result, plug)
    result = merge_coplanar_faces(result)
    if not _is_hollowed(shape, result):
        raise GeometryError("Shell failed (thickness may exceed the "
                            "solid's smallest feature)")
    return result


def patch_surface(curves: list, continuity: int = 0) -> TopoDS_Shape:
    """Patch/network surface filling the given boundary curves."""
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
    from OCP.GeomAbs import GeomAbs_Shape
    cont = (GeomAbs_Shape.GeomAbs_C0 if continuity == 0
            else GeomAbs_Shape.GeomAbs_C1)
    mk = BRepOffsetAPI_MakeFilling()
    n = 0
    for c in curves:
        for e in edges_of(c):
            mk.Add(e, cont, True)
            n += 1
    if n < 2:
        raise GeometryError("Patch needs at least 2 boundary edges")
    try:
        mk.Build()
    except Exception as exc:
        raise GeometryError(f"Patch failed: {exc}") from exc
    if not mk.IsDone():
        raise GeometryError("Patch failed — check that the curves form "
                            "a reasonable boundary")
    return unwrap_compound(mk.Shape())


def blend_curves(a, b, continuity: str = "tangent") -> TopoDS_Shape:
    """Blend curve between the nearest ends of two curves."""
    import numpy as np
    ends = []
    for shape in (a, b):
        edges = edges_of(shape)
        if not edges:
            raise GeometryError("Blend needs curves")
        ad0 = occ.edge_adaptor(edges[0])
        adN = occ.edge_adaptor(edges[-1])
        for ad, t in ((ad0, ad0.FirstParameter()),
                      (adN, adN.LastParameter())):
            p = ad.Value(t)
            v = gp_Vec()
            pnt = gp_Pnt()
            ad.D1(t, pnt, v)
            ends.append((np.array([p.X(), p.Y(), p.Z()]),
                         np.array([v.X(), v.Y(), v.Z()]),
                         t == ad.FirstParameter()))
    best = None
    for ea in ends[:2]:
        for eb in ends[2:]:
            d = float(np.linalg.norm(ea[0] - eb[0]))
            if best is None or d < best[0]:
                best = (d, ea, eb)
    _, (pa, ta, a_start), (pb, tb, b_start) = best
    # outgoing tangents: leaving curve a, entering curve b
    ta = -ta if a_start else ta
    tb = tb if b_start else -tb
    dist = float(np.linalg.norm(pb - pa))
    if dist < 1e-9:
        raise GeometryError("Curve ends coincide — nothing to blend")
    from OCP.Geom import Geom_BezierCurve
    if continuity == "position":
        return make_line(tuple(pa), tuple(pb))
    na = ta / (np.linalg.norm(ta) or 1.0)
    nb = tb / (np.linalg.norm(tb) or 1.0)
    poles = TColgp_Array1OfPnt(1, 4)
    poles.SetValue(1, _pnt(tuple(pa)))
    poles.SetValue(2, _pnt(tuple(pa + na * dist / 3)))
    poles.SetValue(3, _pnt(tuple(pb - nb * dist / 3)))
    poles.SetValue(4, _pnt(tuple(pb)))
    return BRepBuilderAPI_MakeEdge(Geom_BezierCurve(poles)).Edge()


def project_curve(curve, target, direction: Point) -> list:
    """Project a curve onto a surface along a direction."""
    from OCP.BRepProj import BRepProj_Projection
    wire = occ.to_wire(to_wire(curve))
    proj = BRepProj_Projection(wire, target, _dir(direction))
    out = []
    while proj.More():
        out.append(proj.Current())
        proj.Next()
    if not out:
        raise GeometryError("Projection missed the surface")
    return out


def pull_curve(curve, target) -> list:
    """Pull a curve onto a surface along the surface normals."""
    from OCP.BRepOffsetAPI import BRepOffsetAPI_NormalProjection
    proj = BRepOffsetAPI_NormalProjection(target)
    proj.Add(occ.to_wire(to_wire(curve)))
    proj.Build()
    if not proj.IsDone():
        raise GeometryError("Pull failed")
    edges = edges_of(proj.Projection())
    if not edges:
        raise GeometryError("Pull produced nothing (curve may not face "
                            "the surface)")
    return _curve_pieces(edges, [])


def make_helix(center: Point, radius: float, pitch: float, turns: float,
               ccw: bool = True, axis: Point = (0, 0, 1)) -> TopoDS_Shape:
    """Helical curve winding up `axis` through `center`."""
    if radius <= 0 or pitch <= 0 or turns <= 0:
        raise GeometryError("Helix needs positive radius, pitch and turns")
    from OCP.Geom import Geom_CylindricalSurface
    from OCP.Geom2d import Geom2d_Line
    from OCP.gp import gp_Ax3, gp_Dir2d, gp_Pnt2d
    from OCP.BRepLib import BRepLib
    ax = gp_Ax3(_pnt(center), _dir(axis))
    surf = Geom_CylindricalSurface(ax, float(radius))
    sign = 1.0 if ccw else -1.0
    line2d = Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(sign * 2 * math.pi,
                                                  float(pitch)))
    length = math.hypot(2 * math.pi, pitch) * turns
    edge = BRepBuilderAPI_MakeEdge(line2d, surf, 0.0, length).Edge()
    BRepLib.BuildCurves3d_s(edge)
    return edge


def unroll_face(face) -> list:
    """Develop a planar/cylindrical/conical face flat onto world XY.

    Returns the developed boundary as curves (arc-length preserving)."""
    import numpy as np
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType

    faces = faces_of(face)
    if len(faces) != 1:
        raise GeometryError("Unroll one face at a time (explode first)")
    f = faces[0]
    surf = BRepAdaptor_Surface(f)
    kind = surf.GetType()

    if kind == GeomAbs_SurfaceType.GeomAbs_Plane:
        def dev(u, v):
            return (u, v)
    elif kind == GeomAbs_SurfaceType.GeomAbs_Cylinder:
        r = surf.Cylinder().Radius()

        def dev(u, v):
            return (u * r, v)
    elif kind == GeomAbs_SurfaceType.GeomAbs_Cone:
        cone = surf.Cone()
        half = cone.SemiAngle()
        r_ref = cone.RefRadius()
        sin_h = math.sin(half)
        if abs(sin_h) < 1e-12:
            raise GeometryError("Degenerate cone")

        def dev(u, v):
            # slant distance from apex; flat angle compresses by sin(half)
            s = r_ref / sin_h + v
            theta = u * sin_h
            return (s * math.sin(theta), -s * math.cos(theta))
    else:
        raise GeometryError(
            "Only planar, cylindrical and conical faces can be unrolled "
            "exactly (this face is freeform)")

    out = []
    for edge in edges_of(f):
        try:
            c2d = BRepAdaptor_Curve2d(occ.to_edge(edge), f)
        except Exception:
            continue
        t0, t1 = c2d.FirstParameter(), c2d.LastParameter()
        pts = []
        for i in range(65):
            t = t0 + (t1 - t0) * i / 64
            uv = c2d.Value(t)
            x, y = dev(uv.X(), uv.Y())
            pts.append((x, y, 0.0))
        # drop duplicate consecutive points
        clean = [pts[0]]
        for p in pts[1:]:
            if math.dist(p, clean[-1]) > 1e-9:
                clean.append(p)
        if len(clean) >= 2:
            out.append(make_polyline(clean))
    if not out:
        raise GeometryError("Unroll produced no boundary curves")
    return out


def extend_curve(shape, length: float, end: str = "end") -> TopoDS_Shape:
    """Extend a curve tangentially past its start or end (line extension)."""
    import numpy as np
    if length <= 0:
        raise GeometryError("Extension length must be positive")
    edges = edges_of(shape)
    if not edges:
        raise GeometryError("Not a curve")
    edge = edges[-1] if end != "start" else edges[0]
    ad = occ.edge_adaptor(edge)
    t = ad.LastParameter() if end != "start" else ad.FirstParameter()
    p = gp_Pnt()
    v = gp_Vec()
    ad.D1(t, p, v)
    tangent = np.array([v.X(), v.Y(), v.Z()])
    n = np.linalg.norm(tangent)
    if n < 1e-12:
        raise GeometryError("Degenerate tangent at the curve end")
    tangent = tangent / n * float(length)
    if end == "start":
        tangent = -tangent
    start_pt = (p.X(), p.Y(), p.Z())
    tip = (p.X() + tangent[0], p.Y() + tangent[1], p.Z() + tangent[2])
    ext = make_line(start_pt, tip)
    return join_curves([shape, ext])


def match_curve(a, b, continuity: str = "tangent") -> TopoDS_Shape:
    """Move the end of curve `a` to meet the nearest end of curve `b`
    with position (G0) or tangent (G1) continuity. Returns the new a."""
    import numpy as np
    bs = _edge_bspline(a)
    ends_a = []
    for t, is_start in ((bs.FirstParameter(), True),
                        (bs.LastParameter(), False)):
        p = gp_Pnt()
        v = gp_Vec()
        bs.D1(t, p, v)
        ends_a.append((np.array([p.X(), p.Y(), p.Z()]), is_start))
    bsb = _edge_bspline(b)
    ends_b = []
    for t, is_start in ((bsb.FirstParameter(), True),
                        (bsb.LastParameter(), False)):
        p = gp_Pnt()
        v = gp_Vec()
        bsb.D1(t, p, v)
        ends_b.append((np.array([p.X(), p.Y(), p.Z()]),
                       np.array([v.X(), v.Y(), v.Z()]), is_start))
    best = None
    for (pa, a_start) in ends_a:
        for (pb, tb, b_start) in ends_b:
            d = float(np.linalg.norm(pa - pb))
            if best is None or d < best[0]:
                best = (d, a_start, pb, tb, b_start)
    _, a_start, pb, tb, b_start = best
    n = bs.NbPoles()
    if n < 2:
        raise GeometryError("Curve has too few control points")
    end_i = 1 if a_start else n
    next_i = 2 if a_start else n - 1
    bs.SetPole(end_i, _pnt(tuple(pb)))
    if continuity == "tangent":
        # direction of travel continuing out of b through the joint
        t_join = tb / (np.linalg.norm(tb) or 1.0)
        if b_start:
            t_join = -t_join
        cur = bs.Pole(next_i)
        dist = float(np.linalg.norm(
            np.array([cur.X(), cur.Y(), cur.Z()]) - pb)) or 1.0
        if a_start:      # a leaves the joint along t_join
            bs.SetPole(next_i, _pnt(tuple(pb + t_join * dist)))
        else:            # a arrives at the joint along t_join
            bs.SetPole(next_i, _pnt(tuple(pb - t_join * dist)))
    return BRepBuilderAPI_MakeEdge(bs).Edge()


def sweep2(profile, rail1, rail2) -> TopoDS_Shape:
    """Sweep a profile along rail1, scaled/guided by rail2 (two-rail sweep)."""
    from .occ import BRepOffsetAPI_MakePipeShell
    spine = occ.to_wire(to_wire(rail1))
    aux = occ.to_wire(to_wire(rail2))
    ps = BRepOffsetAPI_MakePipeShell(spine)
    ps.SetMode(aux, True)          # curvilinear equivalence with aux rail
    ps.Add(occ.to_wire(to_wire(profile)))
    ps.Build()
    if not ps.IsDone():
        raise GeometryError("Two-rail sweep failed (check that rails run "
                            "the same direction and the profile touches "
                            "the first rail)")
    return ps.Shape()


def _curve_pieces(edges: list, cutters: list) -> list:
    """Group split edges into pieces, breaking chains at cut vertices."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    def on_cutter(p: gp_Pnt) -> bool:
        v = BRepBuilderAPI_MakeVertex(p).Vertex()
        for c in cutters:
            if BRepExtrema_DistShapeShape(v, c).Value() < tol():
                return True
        return False

    # vertex key -> list of edge indices, skipping vertices on a cutter
    def vkey(p: gp_Pnt):
        return (round(p.X(), 6), round(p.Y(), 6), round(p.Z(), 6))

    links: dict = {}
    ends: list[list] = []
    for i, e in enumerate(edges):
        ad = occ.edge_adaptor(e)
        pts = [ad.Value(ad.FirstParameter()), ad.Value(ad.LastParameter())]
        ends.append(pts)
        for p in pts:
            if not on_cutter(p):
                links.setdefault(vkey(p), []).append(i)

    # union-find over edges connected through non-cut vertices
    parent = list(range(len(edges)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for idxs in links.values():
        for other in idxs[1:]:
            ra, rb = find(idxs[0]), find(other)
            if ra != rb:
                parent[rb] = ra

    groups: dict = {}
    for i in range(len(edges)):
        groups.setdefault(find(i), []).append(edges[i])
    out = []
    for group in groups.values():
        out.append(group[0] if len(group) == 1 else join_curves(group))
    return out


def _reach_along(shape, direction) -> tuple:
    """How far a shape stretches along a direction: (nearest, furthest).

    The bounding box is read rather than the geometry, so this is generous
    on anything at an angle to the world axes. A cutter only has to reach
    clear through what it is cutting, so generous is the safe way to be
    wrong.
    """
    (mn, mx) = bbox(shape)
    reach = [x * direction[0] + y * direction[1] + z * direction[2]
             for x in (mn[0], mx[0])
             for y in (mn[1], mx[1])
             for z in (mn[2], mx[2])]
    return min(reach), max(reach)


def _reaching_cutter(curve, target):
    """The cutter stretched a little past both ends before it is swept.

    A curve snapped so its ends sit on the surface's edges lands a micron
    to a fraction of a millimetre inside them, and the splitter then finds
    no crossing at all: only a cutter that overlapped the edges would work
    (issue #22). Rhino counts a curve that gets to the edge within tolerance
    as reaching it, and stretching the tool is harmless: past the edge there
    is nothing left to cut, and a cutter that stops well short still fails
    the way it should.
    """
    if is_closed_curve(curve):
        return curve
    lo, hi = bbox(target)
    reach = max(100.0 * tol(), 1e-3 * math.dist(lo, hi))
    try:
        runs = _wire_bsplines(to_wire(curve))
    except Exception:            # OCCT raises its own types for a bad wire
        return curve
    if not runs:
        return curve
    pieces = [curve]
    for bs, t, sign in ((runs[0], runs[0].FirstParameter(), -1.0),
                        (runs[-1], runs[-1].LastParameter(), 1.0)):
        p = gp_Pnt()
        v = gp_Vec()
        bs.D1(t, p, v)
        n = v.Magnitude()
        if n < 1e-12:
            continue
        tip = (p.X() + sign * reach * v.X() / n,
               p.Y() + sign * reach * v.Y() / n,
               p.Z() + sign * reach * v.Z() / n)
        pieces.append(make_line((p.X(), p.Y(), p.Z()), tip))
    try:
        return join_curves(pieces)
    except GeometryError:
        return curve


def split_shape(target, cutters: list, direction=(0.0, 0.0, 1.0),
                _as_drawn: bool = True) -> list:
    """Split a curve or surface by cutting objects; returns the pieces.

    Curves are cut by anything they intersect. Surfaces and solids cut by
    an open curve use the curve swept into a surface as the cutting tool,
    and `direction` is the way it sweeps: the normal of the plane the
    command is drawing on, so that a line drawn across a box in a Front
    pane cuts it the way it looked like it would. World Z, the plane a Top
    pane draws on, is what you get if nobody says otherwise.
    """
    from .picture import PictureShape
    if isinstance(target, PictureShape):
        return [target.with_region(face) for face in
                split_shape(target.face(), cutters, direction)]
    from .hatch import HatchShape
    if isinstance(target, HatchShape):
        # Cut the region it fills, not the compound: the pattern's lines
        # are drawn from the region and would otherwise be cut as loose
        # linework, leaving a heap of segments where a hatch was (#45).
        return [target.with_region(face) for face in
                split_shape(target.region, cutters, direction)]
    from .occ import BRepAlgoAPI_Splitter, TopTools_ListOfShape
    kind = shape_kind(target)
    length = math.sqrt(sum(float(v) ** 2 for v in direction))
    d = ((0.0, 0.0, 1.0) if length < 1e-9
         else tuple(float(v) / length for v in direction))

    tools = TopTools_ListOfShape()
    reaching = []               # the cutters as the splitter is shown them
    cutting = []
    for c in cutters:
        if isinstance(c, PictureShape):
            c = c.face()
        elif shape_kind(c) in ("mesh", "pointcloud"):
            raise GeometryError("Use curves, surfaces or pictures as cutting objects")
        tool = c
        if (kind in ("surface", "solid") and shape_kind(c) == "curve"
                and not (_as_drawn and _lies_on(c, target))):
            # sweep the cutter clear through the target, starting a little
            # behind whichever of the two comes first along the sweep
            c = _reaching_cutter(c, target)
            tmn, tmx = _reach_along(target, d)
            cmn, cmx = _reach_along(c, d)
            t0, t1 = min(tmn, cmn) - 1.0, max(tmx, cmx) + 1.0
            moved = translate(c, tuple((t0 - cmn) * v for v in d))
            tool = extrude(moved, d, (t1 - t0) + (cmx - cmn))
        elif kind == "curve" and shape_kind(c) == "curve":
            # a cutter stopping a whisker short of the curve is reaching it
            # too, and the stretch is the whole fix here (issue #32)
            tool = c = _reaching_cutter(c, target)
        reaching.append(c)
        cutting.append(tool)
        tools.Append(tool)

    args = TopTools_ListOfShape()
    args.Append(target)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(args)
    splitter.SetTools(tools)
    splitter.Build()
    if not splitter.IsDone():
        raise GeometryError("Split failed")
    result = splitter.Shape()

    if kind == "curve":
        # the stretched cutters, or a cut vertex sitting in the gap would
        # measure as off the cutter and be threaded back into a join
        pieces = _curve_pieces(edges_of(result), reaching)
    elif kind in ("surface", "solid"):
        if kind == "solid":
            pieces = []
            exp = TopExp_Explorer(result, occ.SOLID)
            while exp.More():
                pieces.append(exp.Current())
                exp.Next()
            if not pieces:
                pieces = faces_of(result)
        elif len(faces_of(target)) > 1:
            pieces = _uncut_regions(result, cutting)
        else:
            pieces = faces_of(result)
    else:
        raise GeometryError("Can only split curves and surfaces")
    if len(pieces) < 2:
        if _as_drawn and kind in ("surface", "solid") and any(
                shape_kind(c) == "curve" and _lies_on(c, target)
                for c in cutters if not isinstance(c, PictureShape)):
            # one that stops short of the edges still cuts by its sweep
            return split_shape(target, cutters, direction, _as_drawn=False)
        raise GeometryError("Objects do not intersect — nothing to split")
    return pieces


def is_sliver(shape, width: float | None = None) -> bool:
    """Whether a surface or solid is thinner on average than `width`, ten
    tolerances unless given: what a cutter grazing it leaves behind."""
    if width is None:
        width = tol() * 10
    kind = shape_kind(shape)
    try:
        if kind == "surface":
            rim = curve_length(shape)
            return rim > 0 and 2 * surface_area(shape) / rim < width
        if kind == "solid":
            skin = surface_area(shape)
            return skin > 0 and 3 * volume(shape) / skin < width
    except Exception:                                       # noqa: BLE001
        pass
    return False


def _lies_on(curve, target) -> bool:
    """Whether the curve runs along the target's skin, as an intersection
    curve does: it cuts there as it is, with nothing to sweep."""
    skin = (make_compound(faces_of(target)) if shape_kind(target) == "solid"
            else target)
    try:
        points = sample_curve(curve, 12)
        return all(distance_point_to_shape(skin, p) <= tol() * 10
                   for p in points)
    except GeometryError:
        return False


def _uncut_regions(result, tools: list) -> list:
    """A split polysurface's faces grouped into the parts the cut made.

    Faces stay together across every edge they share unless that edge lies
    on a cutter, so a column cut by a slab comes apart above and below it
    rather than into each of its walls.
    """
    from OCP.BRep import BRep_Builder
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS_Shell
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    # a solid's inside measures as touching it, so only its skin counts
    tools = [make_compound(faces_of(t)) if shape_kind(t) == "solid" else t
             for t in tools]
    faces = faces_of(result)
    fmap = occ.TopTools_IndexedMapOfShape()
    for f in faces:
        fmap.Add(f)
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(result, occ.EDGE, occ.FACE, amap)
    parent = list(range(len(faces)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for k in range(1, amap.Extent() + 1):
        owners = {fmap.FindIndex(f) - 1 for f in amap.FindFromIndex(k)}
        owners.discard(-1)
        if len(owners) < 2:
            continue
        ad = occ.edge_adaptor(occ.to_edge(amap.FindKey(k)))
        mid = ad.Value((ad.FirstParameter() + ad.LastParameter()) / 2)
        at = (mid.X(), mid.Y(), mid.Z())
        if any(distance_point_to_shape(t, at) <= tol() * 10 for t in tools):
            continue
        first, *rest = owners
        for o in rest:
            parent[root(o)] = root(first)
    groups: dict = {}
    for i, f in enumerate(faces):
        groups.setdefault(root(i), []).append(f)
    builder = BRep_Builder()
    pieces = []
    for group in groups.values():
        if len(group) == 1:
            pieces.append(group[0])
            continue
        shell = TopoDS_Shell()
        builder.MakeShell(shell)
        for f in group:
            builder.Add(shell, f)
        pieces.append(shell)
    return pieces


# --- control points ---------------------------------------------------------

def _adaptor_with_a_3d_curve(edge):
    """An adaptor whose Curve() is safe to read.

    Make2D leaves its curves as pcurves on the projection plane with no 3D
    curve of their own, and OCCT answers `Curve()` on one of those with a
    null handle that segfaults the moment anything trims or copies it.
    BuildCurve3d computes the missing curve from the pcurve, in place.
    """
    from OCP.BRepLib import BRepLib
    from OCP.GeomAbs import GeomAbs_CurveType
    ad = occ.edge_adaptor(edge)
    if ad.GetType() == GeomAbs_CurveType.GeomAbs_BSplineCurve:
        return ad
    if ad.Curve().Curve() is None:
        BRepLib.BuildCurve3d_s(edge)
        ad = occ.edge_adaptor(edge)
        if (ad.GetType() != GeomAbs_CurveType.GeomAbs_BSplineCurve
                and ad.Curve().Curve() is None):
            raise GeometryError("This curve has no 3D geometry to read.")
    return ad


def _edge_bspline(shape):
    """The (single) edge's curve as a fresh Geom_BSplineCurve in world frame."""
    edges = edges_of(shape)
    if shape_kind(shape) != "curve" or len(edges) != 1:
        raise GeometryError("This works on single curves "
                            "(explode polylines first)")
    return _bspline_of_edge(edges[0])


def _bspline_of_edge(edge):
    """One edge's curve as a fresh Geom_BSplineCurve in the world frame."""
    from .occ import GeomConvert
    from OCP.Geom import Geom_TrimmedCurve
    from OCP.GeomAbs import GeomAbs_CurveType
    ad = _adaptor_with_a_3d_curve(edge)
    if ad.GetType() == GeomAbs_CurveType.GeomAbs_BSplineCurve:
        bs = ad.BSpline().Copy()      # OCP returns the derived type directly
    else:
        trimmed = Geom_TrimmedCurve(_curve_in_place(ad), ad.FirstParameter(),
                                    ad.LastParameter())
        bs = GeomConvert.CurveToBSplineCurve_s(trimmed)
    return bs


def _wire_runs(shape) -> list:
    """The wire's edges, each with its curve as a b-spline, in the order
    and the direction you walk the wire. An edge stored back to front is
    reversed, so every one of them starts where the one before it finished
    and the poles read along the curve rather than in whatever order the
    file happened to hold."""
    from OCP.BRepTools import BRepTools_WireExplorer
    out = []
    exp = BRepTools_WireExplorer(occ.to_wire(shape))
    while exp.More():
        edge = occ.to_edge(exp.Current())
        bs = _bspline_of_edge(edge)
        here = pnt_tuple(occ.point_of_vertex(exp.CurrentVertex()))
        if (_d3(pnt_tuple(bs.StartPoint()), here)
                > _d3(pnt_tuple(bs.EndPoint()), here)):
            bs.Reverse()
        out.append((edge, bs))
        exp.Next()
    if not out:
        raise GeometryError("Not a curve")
    return out


def _wire_bsplines(shape) -> list:
    """The wire's edges as b-splines, in walking order (see _wire_runs)."""
    return [bs for _edge, bs in _wire_runs(shape)]


def transform_segments(shape, indices, fn, vertices=()) -> TopoDS_Shape:
    """The curve with the segments at `indices` (in edges_of order) and the
    corners at `vertices` (in vertices_of order) put through the point map
    `fn`, and the segments beside them stretched so the curve stays in one
    piece. A held corner takes the ends of both segments meeting there and
    nothing else of them.

    Rhino's sub-object gumball on a polycurve: drag one side of a rectangle
    and the rectangle resizes, because the two sides it meets follow their
    shared corners. A neighbour that is not held keeps every pole but the
    one at the corner it shares, so a straight neighbour stays straight
    and an arc keeps its far end and its shape. A curve of one segment is
    simply moved whole.
    """
    import numpy as np
    edges = edges_of(shape)
    held = sorted(set(int(i) for i in indices))
    corners = curve_points(shape)
    held_v = sorted(set(int(i) for i in vertices))
    if not held and not held_v:
        raise GeometryError("Nothing held to move")
    if any(not (0 <= i < len(edges)) for i in held):
        raise GeometryError("Segment index out of range")
    if any(not (0 <= i < len(corners)) for i in held_v):
        raise GeometryError("Point index out of range")
    runs = _wire_runs(to_wire(shape))
    n = len(runs)
    at = []                                    # walking position of each held edge
    for i in held:
        pos = next((k for k, (e, _bs) in enumerate(runs)
                    if e.IsSame(edges[i])), None)
        if pos is None:
            raise GeometryError("Segment is not part of the curve")
        at.append(pos)
    held_pos = set(at)

    def moved(p):
        q = fn(np.array([p.X(), p.Y(), p.Z()], float))
        return gp_Pnt(float(q[0]), float(q[1]), float(q[2]))

    splines = [bs for _e, bs in runs]
    ends = [(pnt_tuple(bs.StartPoint()), pnt_tuple(bs.EndPoint()))
            for bs in splines]
    for k in held_pos:
        bs = splines[k]
        for j in range(1, bs.NbPoles() + 1):
            bs.SetPole(j, moved(bs.Pole(j)))
    if n > 1:
        closed = is_closed_curve(shape)
        for k in held_pos:
            before = k - 1 if k > 0 else (n - 1 if closed else None)
            after = k + 1 if k < n - 1 else (0 if closed else None)
            if before is not None and before not in held_pos:
                nb = splines[before]
                nb.SetPole(nb.NbPoles(), splines[k].StartPoint())
            if after is not None and after not in held_pos:
                nb = splines[after]
                nb.SetPole(1, splines[k].EndPoint())
    targets = [corners[i] for i in held_v]
    for k, bs in enumerate(splines):
        if k in held_pos:
            continue                      # moved whole, its ends with it
        start, end = ends[k]
        if any(_d3(start, t) <= tol() for t in targets):
            bs.SetPole(1, moved(gp_Pnt(*start)))
        if any(_d3(end, t) <= tol() for t in targets):
            bs.SetPole(bs.NbPoles(), moved(gp_Pnt(*end)))
        if bs.Degree() == 1:
            for j in range(2, bs.NbPoles()):
                p = pnt_tuple(bs.Pole(j))
                if any(_d3(p, t) <= tol() for t in targets):
                    bs.SetPole(j, moved(gp_Pnt(*p)))
    out = _curve_from_splines(splines)
    refuse_collapse(shape, out)
    return out


def move_segments(shape, indices, delta: Point) -> TopoDS_Shape:
    """`transform_segments` by a plain shift."""
    import numpy as np
    d = np.asarray(delta, float)
    return transform_segments(shape, indices, lambda p: p + d)


def remove_segments(shape, indices) -> list:
    """What is left of the curve without the segments at `indices`.

    Taking a side out of a closed curve opens it, and taking a middle
    segment out of an open one leaves the runs either side with nothing
    between them, so they come back as separate curves. An empty list
    means every segment went and there is no curve left.
    """
    edges = edges_of(shape)
    drop = set(int(i) for i in indices)
    if any(not (0 <= i < len(edges)) for i in drop):
        raise GeometryError("Segment index out of range")
    if not drop:
        return [copy_shape(shape)]
    runs = _wire_runs(to_wire(shape))
    n = len(runs)
    gone = set()
    for i in drop:
        pos = next((k for k, (e, _bs) in enumerate(runs)
                    if e.IsSame(edges[i])), None)
        if pos is None:
            raise GeometryError("Segment is not part of the curve")
        gone.add(pos)
    kept = [k for k in range(n) if k not in gone]
    if not kept:
        return []
    groups = [[kept[0]]]
    for k in kept[1:]:
        if k == groups[-1][-1] + 1:
            groups[-1].append(k)
        else:
            groups.append([k])
    if (len(groups) > 1 and is_closed_curve(shape)
            and groups[0][0] == 0 and groups[-1][-1] == n - 1):
        # the curve ran on round the loop, so the last run and the first
        # are one run with the join in the middle of it
        groups[0] = groups.pop() + groups[0]
    return [_curve_from_splines([runs[k][1] for k in group])
            for group in groups]


def curve_degree(shape) -> int:
    """The degree of a curve. A wire of mixed degree reports its highest,
    which is the one that decides what the whole thing can represent."""
    if len(edges_of(shape)) == 1:
        return _bspline_of_edge(edges_of(shape)[0]).Degree()
    return max(bs.Degree() for bs in _wire_bsplines(shape))


def closest_point_on(shape, point: Point) -> Point:
    """The point of `shape` nearest to `point`."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    v = BRepBuilderAPI_MakeVertex(_pnt(point)).Vertex()
    dist = BRepExtrema_DistShapeShape(v, shape)
    if not dist.IsDone() or dist.NbSolution() == 0:
        raise GeometryError("Could not measure to that shape")
    p = dist.PointOnShape2(1)
    return (p.X(), p.Y(), p.Z())


def split_curve_at_points(curve, points: list) -> list:
    """Split a curve at the points of it nearest to `points`."""
    if shape_kind(curve) != "curve":
        raise GeometryError("Only curves can be split at points")
    on = [make_point(closest_point_on(curve, p)) for p in points]
    if not on:
        raise GeometryError("No points to split at")
    return split_shape(curve, on)


def shapes_touch(a, b) -> bool:
    """Whether the two shapes meet anywhere, within tolerance."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    dist = BRepExtrema_DistShapeShape(a, b)
    return dist.IsDone() and dist.Value() <= tol()


def distance_point_to_shape(shape, point: Point) -> float:
    """Shortest distance from a point to anything with an edge or a face."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    v = BRepBuilderAPI_MakeVertex(_pnt(point)).Vertex()
    dist = BRepExtrema_DistShapeShape(v, shape)
    if not dist.IsDone():
        raise GeometryError("Could not measure to that shape")
    return dist.Value()


def _control_point_map(shape) -> tuple:
    """(splines, points, owners) — every control point on the curve, and the
    (spline, pole) places each one lives in.

    A polyline is a segment per corner, so the corner between two of them is
    one point to the eye and to the hand but two poles underneath. It is
    listed once and owns both, because dragging half a corner would pull the
    curve apart at the seam.
    """
    if shape_kind(shape) != "curve":
        raise GeometryError("Not a curve")
    edges = edges_of(shape)
    if len(edges) == 1:
        bs = _bspline_of_edge(edges[0])
        pts = [pnt_tuple(bs.Pole(i)) for i in range(1, bs.NbPoles() + 1)]
        return [bs], pts, [[(0, i)] for i in range(1, len(pts) + 1)]
    splines = _wire_bsplines(shape)
    pts: list = []
    owners: list = []
    for k, bs in enumerate(splines):
        for i in range(1, bs.NbPoles() + 1):
            p = pnt_tuple(bs.Pole(i))
            if i == 1 and pts and _d3(p, pts[-1]) < 1e-7:
                owners[-1].append((k, i))           # the joint, shared
            else:
                pts.append(p)
                owners.append([(k, i)])
    if len(pts) > 1 and _d3(pts[0], pts[-1]) < 1e-7:
        owners[0].extend(owners.pop())              # closed: one start point
        pts.pop()
    return splines, pts, owners


def _require_curve_points(shape):
    """Refuse, as a GeometryError, a shape whose points are not a curve's
    to delete or add to: OCCT's own error was not one, and took the click
    or the command down with it."""
    if not has_control_points(shape):
        raise GeometryError("This object's points cannot be edited that way")


def has_control_points(shape) -> bool:
    """Whether a shape has control points of the curve kind, the ones a
    click on a curve shows and knots can be put in among. False for what is
    drawn rather than modelled: text or a hatch, and a dimension, whose
    three points F10 shows (DimensionShape.control_points) but a click
    does not."""
    from .dimension import DimensionShape
    from .hatch import HatchShape
    from .level import LevelShape
    from .text_object import TextShape
    return not isinstance(shape, (DimensionShape, HatchShape, TextShape,
                                  LevelShape))


def get_control_points(shape) -> list[Point]:
    from .mesh import MeshShape
    if isinstance(shape, MeshShape):
        # a mesh's are its corners, each place counted once
        return [tuple(float(c) for c in p) for p in shape.points()]
    from .dimension import DimensionShape
    from .level import LevelShape
    if isinstance(shape, (DimensionShape, LevelShape)):
        return shape.control_points()
    if not has_control_points(shape):
        raise GeometryError("This object has no control points")
    try:
        return _control_point_map(shape)[1]
    except GeometryError:
        raise
    except Exception as exc:          # noqa: BLE001 - OCCT's own failures
        raise GeometryError(f"No control points: {exc}") from exc


def _face_bspline_surface(shape):
    """The (single) face's surface as Geom_BSplineSurface in world frame."""
    from .occ import BRep_Tool, GeomConvert
    faces = faces_of(shape)
    if len(faces) != 1:
        raise GeometryError("Control points work on single-face surfaces "
                            "(explode polysurfaces first)")
    face = faces[0]
    surf = BRep_Tool.Surface_s(face)
    from OCP.Geom import Geom_BSplineSurface
    if isinstance(surf, Geom_BSplineSurface):
        return surf.Copy(), face
    try:
        return GeomConvert.SurfaceToBSplineSurface_s(surf), face
    except Exception:
        # infinite analytic surfaces (planes...) need bounding first
        try:
            from OCP.BRepAdaptor import BRepAdaptor_Surface
            from OCP.Geom import Geom_RectangularTrimmedSurface
            ba = BRepAdaptor_Surface(face)
            trimmed = Geom_RectangularTrimmedSurface(
                surf, ba.FirstUParameter(), ba.LastUParameter(),
                ba.FirstVParameter(), ba.LastVParameter())
            return GeomConvert.SurfaceToBSplineSurface_s(trimmed), face
        except Exception as exc:
            raise GeometryError(
                f"Surface cannot be converted to NURBS: {exc}") from exc


def _trimmed_corners(shape):
    """For a single face cut out of a bigger surface (a trim, or holes):
    its corners in the order its boundary runs, outer loop first, and how
    many of them make the outer loop. None for a face that is its whole
    surface, whose control points are the ones to show."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    faces = faces_of(shape)
    if len(faces) != 1:
        return None
    face = faces[0]
    wires = []
    exp = TopExp_Explorer(face, occ.WIRE)
    while exp.More():
        wires.append(occ.to_wire(exp.Current()))
        exp.Next()
    if len(wires) == 1:
        if BRep_Tool.NaturalRestriction_s(face):
            return None
        try:
            bs, _ = _face_bspline_surface(shape)
            whole = BRepBuilderAPI_MakeFace(bs, tol()).Face()
            u0, u1, v0, v1 = bs.Bounds()
            ends = [pnt_tuple(bs.Value(u, v)) for u in (u0, u1)
                    for v in (v0, v1)]
            at_ends = all(min(math.dist(pnt_tuple(occ.point_of_vertex(v)), e)
                              for e in ends) <= tol()
                          for v in vertices_of(face))
            if at_ends and abs(surface_area(whole) - abs(surface_area(face)))                     <= max(tol() ** 2, 1e-6 * surface_area(whole)):
                # the whole surface: corners only where the surface's are
                return None
        except GeometryError:
            return None
    outer = BRepTools.OuterWire_s(face)
    loops = [outer] + [w for w in wires if not w.IsSame(outer)]
    corners, seen, outer_count = [], set(), 0
    for n, wire in enumerate(loops):
        walk = BRepTools_WireExplorer(wire, face)
        while walk.More():
            v = walk.CurrentVertex()
            if hash(v) not in seen:
                seen.add(hash(v))
                corners.append(v)
            walk.Next()
        if n == 0:
            outer_count = len(corners)
    return corners, outer_count


def surface_control_points(shape) -> tuple[list[Point], tuple]:
    """Control points of a single-face surface, row-major (u, then v).

    A face cut out of a bigger surface shows its corners instead, in the
    order its boundary runs, with ("ring", n) for the n of them that make
    the outer loop: the four points of the plane it was cut from say
    nothing about its shape, and moving one would lose the cut."""
    trimmed = _trimmed_corners(shape)
    if trimmed is not None:
        corners, outer = trimmed
        return ([pnt_tuple(occ.point_of_vertex(v)) for v in corners],
                ("ring", outer))
    bs, _ = _face_bspline_surface(shape)
    nu, nv = bs.NbUPoles(), bs.NbVPoles()
    pts = []
    for i in range(1, nu + 1):
        for j in range(1, nv + 1):
            pts.append(pnt_tuple(bs.Pole(i, j)))
    return pts, (nu, nv)


def move_surface_control_point(shape, flat_index: int,
                               new_point: Point) -> TopoDS_Shape:
    """New surface with control point `flat_index` (u-major) moved.

    On a face cut out of a bigger surface the points are its corners
    (surface_control_points), and the corner moves with the face keeping
    its cut, the edges either side following."""
    trimmed = _trimmed_corners(shape)
    if trimmed is not None:
        import numpy as np
        corners, _outer = trimmed
        if not 0 <= flat_index < len(corners):
            raise GeometryError("Control point index out of range")
        vertex = corners[flat_index]
        every = vertices_of(shape)
        index = next(i for i, v in enumerate(every) if v.IsSame(vertex))
        shift = np.subtract(new_point, pnt_tuple(occ.point_of_vertex(vertex)))
        matrix = np.column_stack((np.eye(3), shift))
        return deform_parts(shape, [], [], [index], matrix)
    bs, _ = _face_bspline_surface(shape)
    nu, nv = bs.NbUPoles(), bs.NbVPoles()
    if not (0 <= flat_index < nu * nv):
        raise GeometryError("Control point index out of range")
    i, j = divmod(flat_index, nv)
    bs.SetPole(i + 1, j + 1, _pnt(new_point))
    mk = BRepBuilderAPI_MakeFace(bs, tol())
    if not mk.IsDone():
        raise GeometryError("Surface rebuild failed")
    return mk.Face()


def _splines_of(shape) -> list:
    """A curve's pieces as b-splines, in the order you walk the curve."""
    if shape_kind(shape) != "curve":
        raise GeometryError("Not a curve")
    edges = edges_of(shape)
    if len(edges) == 1:
        return [_bspline_of_edge(edges[0])]
    return _wire_bsplines(shape)


def _curve_from_splines(splines) -> TopoDS_Shape:
    """The edge one spline makes, or the wire several make in order."""
    if len(splines) == 1:
        return BRepBuilderAPI_MakeEdge(splines[0]).Edge()
    mk = BRepBuilderAPI_MakeWire()
    for bs in splines:
        mk.Add(BRepBuilderAPI_MakeEdge(bs).Edge())
    if not mk.IsDone():
        raise GeometryError("Could not put the curve back together")
    return mk.Wire()


def move_control_point(shape, index: int, new_point: Point) -> TopoDS_Shape:
    """Return a new curve with control point `index` (0-based) moved; a
    mesh with that corner moved."""
    from .mesh import MeshShape
    if isinstance(shape, MeshShape):
        if not 0 <= index < len(shape.points()):
            raise GeometryError(f"Control point index {index} out of range")
        return shape.points_moved([index], lambda _p: new_point)
    from .dimension import DimensionShape
    from .level import LevelShape
    if isinstance(shape, (DimensionShape, LevelShape)):
        return shape.with_control_point(index, new_point)
    _require_curve_points(shape)
    splines, pts, owners = _control_point_map(shape)
    if not (0 <= index < len(pts)):
        raise GeometryError(f"Control point index {index} out of range")
    for k, i in owners[index]:
        splines[k].SetPole(i, _pnt(new_point))
    return _curve_from_splines(splines)


def _collapsed_spans(shape) -> int:
    """How many stretches of a curve have no length left."""
    if not isinstance(shape, TopoDS_Shape) or shape.ShapeType() not in (
            occ.EDGE, occ.WIRE):
        return 0
    count = 0
    for bs in _control_point_map(shape)[0]:
        poles = [pnt_tuple(bs.Pole(i)) for i in range(1, bs.NbPoles() + 1)]
        same = [math.dist(a, b) < tight() for a, b in zip(poles, poles[1:])]
        count += sum(same) if bs.Degree() == 1 else all(same)
    return count


def refuse_collapse(before, after):
    """Raise when moving control points took the last length out of a
    segment, as one dropped on its neighbour does."""
    if _collapsed_spans(after) > _collapsed_spans(before):
        raise GeometryError("Two neighbouring points can't share one place")


def delete_control_points(shape, indices: list[int]):
    """What is left of a curve once the given control points (0-based) go.

    A polyline closes over the gap with a straight segment; a NURBS curve
    is rebuilt from its remaining poles at the same degree. Below that the
    curve gives up one piece of structure at a time rather than refusing
    the delete: a loop down to two points straightens out, a single point
    is returned as a point object, and nothing left returns None — the
    caller's cue to take the object out of the scene. Joined wires of
    mixed degree still have no one honest answer for a shared corner,
    while enough curve survives to need one.
    """
    _require_curve_points(shape)
    splines, pts, _owners = _control_point_map(shape)
    drop = set(indices)
    bad = [i for i in drop if not (0 <= i < len(pts))]
    if bad:
        raise GeometryError(f"Control point index {bad[0]} out of range")
    keep = [p for i, p in enumerate(pts) if i not in drop]
    if not keep:
        return None
    if len(keep) == 1:
        return make_point(keep[0])
    # two points cannot bound an area, so the loop opens instead
    closed = is_closed_curve(shape) and len(keep) >= 3
    degrees = {bs.Degree() for bs in splines}
    if degrees == {1}:
        return make_polyline(keep, closed=closed)
    if len(splines) == 1:
        return make_control_curve(keep, degree=splines[0].Degree(),
                                  closed=closed)
    raise GeometryError("Control points of joined curves cannot be "
                        "deleted — explode the curve first")


# --- knots ------------------------------------------------------------------

def _nearest_place_on(splines, point) -> tuple[int, float]:
    """(which spline, at what parameter) is closest to `point`.

    You aim a click at a curve rather than hitting it, so every pick has to
    come back down onto the curve before it means anything.
    """
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
    p = _pnt(point)
    best = None
    for k, bs in enumerate(splines):
        params = [bs.FirstParameter(), bs.LastParameter()]
        proj = GeomAPI_ProjectPointOnCurve(p, bs)
        if proj.NbPoints() > 0:
            params.append(proj.LowerDistanceParameter())
        for u in params:
            d = p.Distance(bs.Value(u))
            if best is None or d < best[0]:
                best = (d, k, u)
    if best is None:
        raise GeometryError("Not a curve")
    return best[1], best[2]


def _removable_knots(bs) -> list[int]:
    """The knot indices worth offering. The first and last are left out:
    they are what holds a curve onto its end poles, and pulling one is not
    an edit to the curve so much as an end to it."""
    return list(range(2, bs.NbKnots()))


def curve_knot_points(shape) -> list[Point]:
    """Where the curve's spans meet, in order along it — the knots you can
    take out. A curve of a single span has none."""
    out: list[Point] = []
    for bs in _splines_of(shape):
        for i in _removable_knots(bs):
            out.append(pnt_tuple(bs.Value(bs.Knot(i))))
    return out


def insert_knot(shape, point) -> TopoDS_Shape:
    """A copy of the curve with a knot added where `point` falls on it.

    The curve does not move by so much as a tolerance: this is the one edit
    that hands you a control point for free, which is why it is how you get
    a handle where you want to pull from rather than making do with the
    ones the curve was built with.
    """
    _require_curve_points(shape)
    return insert_knot_at(shape, *_nearest_place_on(_splines_of(shape),
                                                    point))


def insert_knot_at(shape, k: int, u: float) -> TopoDS_Shape:
    """`insert_knot` at parameter `u` of the curve's `k`th piece."""
    _require_curve_points(shape)
    splines = _splines_of(shape)
    bs = splines[k]
    span = bs.LastParameter() - bs.FirstParameter()
    eps = max(abs(span), 1.0) * 1e-9
    if min(abs(u - bs.FirstParameter()), abs(u - bs.LastParameter())) < eps:
        raise GeometryError("That is the end of the curve — pick a point "
                            "along it")
    try:
        bs.InsertKnot(u)
    except Exception as exc:                                   # noqa: BLE001
        raise GeometryError(f"Could not add a knot there: {exc}") from exc
    return _curve_from_splines(splines)


def insert_knots_at_spans(shape) -> TopoDS_Shape:
    """A knot in the middle of every span, the way Rhino's Automatic does.
    Doubles what you have to pull on and still leaves the curve alone."""
    _require_curve_points(shape)
    splines = _splines_of(shape)
    for bs in splines:
        knots = [bs.Knot(i) for i in range(1, bs.NbKnots() + 1)]
        for a, b in zip(knots[:-1], knots[1:]):
            bs.InsertKnot((a + b) / 2.0)
    return _curve_from_splines(splines)


def remove_knot(shape, point) -> TopoDS_Shape:
    """A copy of the curve with the knot nearest `point` taken out.

    Unlike putting one in, this changes the shape: with a span fewer the
    curve has to give up whatever that knot was holding. OCCT asks first
    how far the curve may move, and asking for the knot out is the answer,
    so there is no limit here. What it actually cost is worth measuring
    afterwards (`max_deviation`) rather than forbidding in advance.
    """
    from OCP.Precision import Precision
    splines = _splines_of(shape)
    k, u = _nearest_place_on(splines, point)
    bs = splines[k]
    candidates = _removable_knots(bs)
    if not candidates:
        raise GeometryError("This curve has no knots to remove — it is a "
                            "single span already")
    i = min(candidates, key=lambda j: abs(bs.Knot(j) - u))
    if not bs.RemoveKnot(i, bs.Multiplicity(i) - 1, Precision.Infinite_s()):
        raise GeometryError("That knot cannot come out without tearing the "
                            "curve")
    return _curve_from_splines(splines)


def max_deviation(a, b, count: int = 64) -> float:
    """How far apart two curves run, sampled along both by arc length.

    Point n of one against point n of the other, which is not quite the
    distance between the curves but is the number that answers "did that
    edit move anything I care about".
    """
    return max(_d3(x, y) for x, y in
               zip(sample_curve(a, count), sample_curve(b, count)))


# --- direction ---

def _ordered_edges(shape) -> list:
    """A curve's edges in the order and the direction you walk them."""
    st = shape.ShapeType()
    if st == occ.EDGE:
        return [occ.to_edge(shape)]
    if st != occ.WIRE:
        raise GeometryError("Not a curve")
    from OCP.BRepTools import BRepTools_WireExplorer
    out = []
    exp = BRepTools_WireExplorer(occ.to_wire(shape))
    while exp.More():
        out.append(occ.to_edge(exp.Current()))
        exp.Next()
    if not out:
        raise GeometryError("Not a curve")
    return out


def _reversed_edge(edge):
    """One edge running the other way, still the curve it was.

    Reversing the topology alone would not do: an edge marked REVERSED is
    read forwards by everything that asks it for a point, and only a wire
    walking it takes the mark into account. This turns the geometry round
    instead, so a circle stays a circle rather than becoming the b-spline
    a conversion would leave.
    """
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    curve = BRep_Tool.Curve_s(edge, 0.0, 0.0)
    if curve is None:
        raise GeometryError("That curve has no 3D geometry to reverse")
    ad = BRepAdaptor_Curve(edge)
    first, last = ad.FirstParameter(), ad.LastParameter()
    mk = BRepBuilderAPI_MakeEdge(curve.Reversed(),
                                 curve.ReversedParameter(last),
                                 curve.ReversedParameter(first))
    if not mk.IsDone():
        raise GeometryError("Could not reverse that curve")
    return mk.Edge()


def reverse_curve(shape) -> TopoDS_Shape:
    """The same curve, running the other way.

    Which way a curve runs decides which end an offset comes out on, which
    way a sweep travels along its rail and which side a shell thickens, so
    it is worth being able to turn round without redrawing.
    """
    if shape_kind(shape) != "curve":
        raise GeometryError("Not a curve")
    edges = [_reversed_edge(e) for e in reversed(_ordered_edges(shape))]
    if len(edges) == 1:
        return edges[0]
    mk = BRepBuilderAPI_MakeWire()
    for e in edges:
        mk.Add(e)
    if not mk.IsDone():
        raise GeometryError("Could not put the curve back together")
    return mk.Wire()


def flip_surface(shape) -> TopoDS_Shape:
    """The same surface with its normal pointing the other way.

    Nothing about the shape changes, only which side of it is the outside.
    That is a topological mark rather than new geometry, which is why it is
    exact and why doing it twice leaves no trace.
    """
    if not faces_of(shape):
        raise GeometryError("Not a surface")
    return shape.Reversed()


def direction_arrows(shape, count: int = 8) -> list:
    """Where to stand an arrow on a shape and which way it should point.

    A curve's arrows run along it the way it is parameterised. A surface's
    stand off each face along its normal, kept off the trimmed-away parts
    where an arrow would float beside the surface rather than on it. Both
    come back as (point, unit direction) pairs for the viewport to draw.
    """
    if shape_kind(shape) == "curve":
        return _curve_arrows(shape, count)
    if faces_of(shape):
        return _surface_arrows(shape, count)
    raise GeometryError("Nothing here has a direction to show")


def _curve_arrows(shape, count: int) -> list:
    from OCP.BRepAdaptor import BRepAdaptor_CompCurve
    from OCP.GCPnts import GCPnts_UniformAbscissa
    from OCP.gp import gp_Pnt, gp_Vec
    st = shape.ShapeType()
    if st == occ.WIRE:
        ad = BRepAdaptor_CompCurve(occ.to_wire(shape))
    elif st == occ.EDGE:
        ad = occ.edge_adaptor(occ.to_edge(shape))
    else:
        raise GeometryError("Not a curve")
    n = max(int(count), 1)
    # n + 2 samples and the two ends dropped: an arrow standing on the last
    # point of the curve has its head off the end of it.
    ua = GCPnts_UniformAbscissa(ad, n + 2)
    if not ua.IsDone():
        raise GeometryError("Could not sample curve")
    out = []
    for i in range(2, ua.NbPoints()):
        p, v = gp_Pnt(), gp_Vec()
        ad.D1(ua.Parameter(i), p, v)
        if v.Magnitude() < 1e-12:
            continue
        v.Normalize()
        out.append(((p.X(), p.Y(), p.Z()), (v.X(), v.Y(), v.Z())))
    return out


def _surface_arrows(shape, count: int) -> list:
    import math
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_Orientation, TopAbs_State
    faces = faces_of(shape)
    k = max(1, int(round(math.sqrt(max(int(count), 1)))))
    out = []
    for face in faces:
        surf = BRepAdaptor_Surface(face)
        u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
        v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
        inside = BRepTopAdaptor_FClass2d(face, 1e-6)
        flipped = face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
        for i in range(k):
            for j in range(k):
                u = u0 + (u1 - u0) * (i + 0.5) / k
                v = v0 + (v1 - v0) * (j + 0.5) / k
                if inside.Perform(gp_Pnt2d(u, v)) == TopAbs_State.TopAbs_OUT:
                    continue
                props = BRepLProp_SLProps(surf, u, v, 1, 1e-7)
                if not props.IsNormalDefined():
                    continue
                p, n = props.Value(), props.Normal()
                d = (n.X(), n.Y(), n.Z())
                if flipped:
                    d = (-d[0], -d[1], -d[2])
                out.append(((p.X(), p.Y(), p.Z()), d))
    if not out:
        # every sample fell in a trimmed-away part, so fall back to the one
        # point each face is sure to have: a surface with no arrow at all
        # looks like a surface with no direction.
        out = [face_point_normal(f) for f in faces]
    return out


def sample_curve(shape, count: int) -> list[Point]:
    """`count` points spaced uniformly by arc length along a curve/wire."""
    from OCP.BRepAdaptor import BRepAdaptor_CompCurve
    from OCP.GCPnts import GCPnts_UniformAbscissa
    if count < 2:
        raise GeometryError("Need at least 2 sample points")
    st = shape.ShapeType()
    if st == occ.WIRE:
        adaptor = BRepAdaptor_CompCurve(occ.to_wire(shape))
    elif st == occ.EDGE:
        adaptor = occ.edge_adaptor(occ.to_edge(shape))
    else:
        raise GeometryError("Not a curve")
    ua = GCPnts_UniformAbscissa(adaptor, int(count))
    if not ua.IsDone():
        raise GeometryError("Could not sample curve")
    pts = []
    for i in range(1, ua.NbPoints() + 1):
        p = adaptor.Value(ua.Parameter(i))
        pts.append((p.X(), p.Y(), p.Z()))
    return pts


def sample_curve_frames(shape, count: int) -> list[tuple]:
    """`count` frames spaced uniformly by arc length: (origin, tangent, up).

    The obvious frame to hand back is the Frenet one, and it is the wrong
    one. Frenet's normal points wherever the curve is bending, so on a
    straight stretch it is undefined and at an inflection it flips end over
    end; anything carried along the curve somersaults at that point. This is
    a rotation-minimising frame instead (Wang's double reflection): each
    frame is the previous one carried forward by the smallest rotation that
    lines up the tangents, so it only ever turns as much as the curve does.

    `up` is perpendicular to `tangent`, and the third axis is their cross
    product. Where the curve is flat the seed is chosen to be world up, so a
    path drawn on the ground gives frames a person would have drawn.
    """
    import numpy as np
    from OCP.BRepAdaptor import BRepAdaptor_CompCurve
    from OCP.GCPnts import GCPnts_UniformAbscissa
    from OCP.gp import gp_Pnt, gp_Vec
    if count < 2:
        raise GeometryError("Need at least 2 sample points")
    st = shape.ShapeType()
    if st == occ.WIRE:
        adaptor = BRepAdaptor_CompCurve(occ.to_wire(shape))
    elif st == occ.EDGE:
        adaptor = occ.edge_adaptor(occ.to_edge(shape))
    else:
        raise GeometryError("Not a curve")
    ua = GCPnts_UniformAbscissa(adaptor, int(count))
    if not ua.IsDone():
        raise GeometryError("Could not sample curve")

    origins, tangents = [], []
    for i in range(1, ua.NbPoints() + 1):
        p, d = gp_Pnt(), gp_Vec()
        adaptor.D1(ua.Parameter(i), p, d)
        t = np.array([d.X(), d.Y(), d.Z()], float)
        n = np.linalg.norm(t)
        # A zero derivative happens at a cusp or a degenerate segment. The
        # direction to the next sample is the honest answer there.
        if n < 1e-12:
            t = np.array([1.0, 0.0, 0.0]) if not tangents else tangents[-1]
        else:
            t = t / n
        origins.append(np.array([p.X(), p.Y(), p.Z()], float))
        tangents.append(t)

    up = _seed_up(tangents[0])
    ups = [up]
    for i in range(len(origins) - 1):
        ups.append(_carry_up(origins[i], tangents[i], ups[i],
                             origins[i + 1], tangents[i + 1]))
    return [(tuple(o), tuple(t), tuple(u))
            for o, t, u in zip(origins, tangents, ups)]


def _seed_up(tangent):
    """World up, leaned off the tangent so it is perpendicular to it. If the
    curve starts pointing straight up there is no such lean, so use world X
    instead — any perpendicular will do, and the frame carries on from
    whichever one it is given."""
    import numpy as np
    for world in ([0.0, 0.0, 1.0], [1.0, 0.0, 0.0]):
        u = np.asarray(world) - float(np.dot(world, tangent)) * tangent
        n = np.linalg.norm(u)
        if n > 1e-9:
            return u / n
    return np.array([0.0, 1.0, 0.0])


def _carry_up(p0, t0, u0, p1, t1):
    """One step of the double reflection: reflect the frame through the plane
    between the two points, then through the plane between the two tangents.
    Two reflections make a rotation, and this is the one that carries t0 onto
    t1 without spinning anything about it."""
    import numpy as np
    v1 = p1 - p0
    c1 = float(np.dot(v1, v1))
    u, t = u0, t0
    if c1 > 1e-24:                       # coincident samples: nothing to do
        u = u - (2.0 / c1) * float(np.dot(v1, u)) * v1
        t = t - (2.0 / c1) * float(np.dot(v1, t)) * v1
    v2 = t1 - t
    c2 = float(np.dot(v2, v2))
    if c2 > 1e-24:
        u = u - (2.0 / c2) * float(np.dot(v2, u)) * v2
    # Rounding drifts it off the tangent over a long curve; put it back.
    u = u - float(np.dot(u, t1)) * t1
    n = np.linalg.norm(u)
    return _seed_up(t1) if n < 1e-9 else u / n


def rebuild_curve(shape, point_count: int = 10,
                  degree: int = 3) -> TopoDS_Shape:
    """Rebuild a curve through `point_count` arc-length samples.

    Degree 3 interpolates through the samples; other degrees fit a
    least-squares approximation of that degree.
    """
    closed = is_closed_curve(shape)
    n = max(int(point_count), 3 if closed else 2)
    pts = sample_curve(shape, n + 1 if closed else n)
    if closed:
        pts = pts[:-1]
        return make_interp_curve(pts, closed=True)
    if degree == 3:
        return make_interp_curve(pts)
    from OCP.GeomAPI import GeomAPI_PointsToBSpline
    from OCP.GeomAbs import GeomAbs_Shape
    arr = TColgp_Array1OfPnt(1, len(pts))
    for i, p in enumerate(pts, start=1):
        arr.SetValue(i, _pnt(p))
    cont = (GeomAbs_Shape.GeomAbs_C0 if degree < 2
            else GeomAbs_Shape.GeomAbs_C1)
    fit = GeomAPI_PointsToBSpline(arr, degree, degree, cont, 1e-4)
    if not fit.IsDone():
        raise GeometryError("Rebuild failed")
    return BRepBuilderAPI_MakeEdge(fit.Curve()).Edge()


def curvature_at(shape, near_point: Point) -> dict:
    """Curvature of a curve at the point closest to `near_point`."""
    from OCP.BRepLProp import BRepLProp_CLProps
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    edges = edges_of(shape)
    if not edges:
        raise GeometryError("Not a curve")
    v = BRepBuilderAPI_MakeVertex(_pnt(near_point)).Vertex()
    best = None
    for edge in edges:
        dist = BRepExtrema_DistShapeShape(v, edge)
        if dist.IsDone() and (best is None or dist.Value() < best[0]):
            best = (dist.Value(), edge, dist.PointOnShape2(1))
    _, edge, pt = best
    ad = occ.edge_adaptor(edge)
    # locate the parameter of the closest point by dense sampling refinement
    t0, t1 = ad.FirstParameter(), ad.LastParameter()
    samples = 256
    best_t, best_d = t0, float("inf")
    for i in range(samples + 1):
        t = t0 + (t1 - t0) * i / samples
        d = ad.Value(t).Distance(pt)
        if d < best_d:
            best_d, best_t = d, t
    props = BRepLProp_CLProps(ad, best_t, 2, 1e-9)
    k = props.Curvature()
    return {
        "point": pnt_tuple(ad.Value(best_t)),
        "curvature": k,
        "radius": (1.0 / k) if k > 1e-12 else float("inf"),
    }


def circle_at(shape, near_point: Point) -> dict:
    """The circle a curve follows at the point closest to `near_point`:
    its own for a circle or an arc, the circle of curvature for any other
    curve. Its center, radius, plane normal and the point on the curve."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepLProp import BRepLProp_CLProps
    from OCP.GeomAbs import GeomAbs_CurveType
    edges = edges_of(shape)
    if not edges:
        raise GeometryError("Not a curve")
    v = BRepBuilderAPI_MakeVertex(_pnt(near_point)).Vertex()
    best = None
    for edge in edges:
        dist = BRepExtrema_DistShapeShape(v, edge)
        if dist.IsDone() and (best is None or dist.Value() < best[0]):
            best = (dist.Value(), edge, dist.PointOnShape2(1),
                    dist.ParOnEdgeS2(1)
                    if dist.SupportTypeShape2(1).value == 1 else None)
    if best is None:
        raise GeometryError("Not a curve")
    _, edge, pt, t = best
    ad = occ.edge_adaptor(edge)
    if ad.GetType() == GeomAbs_CurveType.GeomAbs_Circle:
        circ = ad.Circle()
        axis = circ.Axis().Direction()
        return {"center": pnt_tuple(circ.Location()),
                "radius": circ.Radius(),
                "normal": (axis.X(), axis.Y(), axis.Z()),
                "point": pnt_tuple(pt)}
    if t is None:
        t = ad.FirstParameter() if pt.Distance(ad.Value(
            ad.FirstParameter())) < pt.Distance(ad.Value(
                ad.LastParameter())) else ad.LastParameter()
    props = BRepLProp_CLProps(ad, t, 2, 1e-9)
    k = props.Curvature()
    if not props.IsTangentDefined() or k < 1e-12:
        raise GeometryError("The curve is straight there")
    centre, tangent, normal = gp_Pnt(), gp_Dir(), gp_Dir()
    props.CentreOfCurvature(centre)
    props.Tangent(tangent)
    props.Normal(normal)
    axis = tangent.Crossed(normal)
    return {"center": pnt_tuple(centre), "radius": 1.0 / k,
            "normal": (axis.X(), axis.Y(), axis.Z()),
            "point": pnt_tuple(ad.Value(t))}


def explode(shape) -> list:
    """Decompose: wires -> edges, shells/solids -> faces, compounds -> parts.

    Compounds are asked what they hold before anything else asks what they
    are. shape_kind() classifies a compound by its contents, so a compound
    of solids reports "solid", and going by that gave the faces of every
    lump at once: a bar cut in half exploded into twelve faces rather than
    the two bars. A compound holding one thing has nothing to come apart
    at, so the thing itself is what gets exploded.
    """
    if shape.ShapeType() == occ.COMPOUND:
        from .occ import TopoDS_Iterator
        out = []
        it = TopoDS_Iterator(shape)
        while it.More():
            out.append(it.Value())
            it.Next()
        if len(out) > 1:
            return out
        return explode(out[0]) if out else []
    kind = shape_kind(shape)
    if kind == "curve" and shape.ShapeType() == occ.WIRE:
        return [e for e in edges_of(shape)]
    if kind in ("surface", "solid"):
        parts = faces_of(shape)
        if len(parts) > 1:
            return parts
        return []
    return []


def remove_faces(shape, indices) -> TopoDS_Shape | None:
    """Everything but those faces, sewn back up. None if nothing is left.

    Taking a face off a solid opens it, so what comes back is a shell,
    not a solid: the hole is the point. Sewing is what keeps the rest
    one object rather than a loose pile, and a single survivor is
    handed back on its own because there is nothing to sew it to.
    """
    from .occ import BRepBuilderAPI_Sewing
    drop = set(int(i) for i in indices)
    keep = [f for i, f in enumerate(faces_of(shape)) if i not in drop]
    if not keep:
        return None
    if len(keep) == 1:
        return copy_shape(keep[0])
    sew = BRepBuilderAPI_Sewing(tol())
    for f in keep:
        sew.Add(f)
    sew.Perform()
    sewn = sew.SewedShape()
    if sewn is None or sewn.IsNull():
        raise GeometryError("Could not rejoin the remaining faces")
    return unwrap_compound(sewn)


# --- solids -----------------------------------------------------------------

def make_box(corner: Point, dx: float, dy: float, dz: float) -> TopoDS_Shape:
    if min(abs(dx), abs(dy), abs(dz)) < 1e-9:
        raise GeometryError("Degenerate box")
    x, y, z = corner
    x, dx = (x + dx, -dx) if dx < 0 else (x, dx)
    y, dy = (y + dy, -dy) if dy < 0 else (y, dy)
    z, dz = (z + dz, -dz) if dz < 0 else (z, dz)
    return BRepPrimAPI_MakeBox(_pnt((x, y, z)), dx, dy, dz).Shape()


def make_sphere(center: Point, radius: float) -> TopoDS_Shape:
    if radius <= 0:
        raise GeometryError("Sphere radius must be positive")
    return BRepPrimAPI_MakeSphere(_pnt(center), float(radius)).Shape()


def make_cylinder(base: Point, radius: float, height: float,
                  axis: Point = (0, 0, 1)) -> TopoDS_Shape:
    if radius <= 0 or height == 0:
        raise GeometryError("Cylinder needs positive radius and height")
    ax = gp_Ax2(_pnt(base), _dir(axis))
    return BRepPrimAPI_MakeCylinder(ax, float(radius), abs(float(height))).Shape()


def make_cone(base: Point, radius1: float, radius2: float, height: float,
              axis: Point = (0, 0, 1)) -> TopoDS_Shape:
    ax = gp_Ax2(_pnt(base), _dir(axis))
    return BRepPrimAPI_MakeCone(ax, float(radius1), float(radius2),
                                abs(float(height))).Shape()


def make_torus(center: Point, major_radius: float, minor_radius: float,
               axis: Point = (0, 0, 1)) -> TopoDS_Shape:
    ax = gp_Ax2(_pnt(center), _dir(axis))
    return BRepPrimAPI_MakeTorus(ax, float(major_radius),
                                 float(minor_radius)).Shape()


# --- booleans ---------------------------------------------------------------

def _boolean(op_cls, a, b, name: str, reach: float = 0.0) -> TopoDS_Shape:
    from OCP.TopTools import TopTools_ListOfShape
    op = op_cls()
    for shape, hand in ((a, op.SetArguments), (b, op.SetTools)):
        one = TopTools_ListOfShape()
        one.Append(shape)
        hand(one)
    # or the kernel widens the tolerances of the shapes in the drawing
    op.SetNonDestructive(True)
    if reach:
        op.SetFuzzyValue(reach)
    op.Build()
    if not op.IsDone():
        raise GeometryError(f"Boolean {name} failed")
    result = op.Shape()
    if result.IsNull():
        raise GeometryError(f"Boolean {name} produced no geometry")
    return result


def boolean_union(a, b, reach: float = 0.0) -> TopoDS_Shape:
    """`a` and `b` as one, sides no further than `reach` apart as touching."""
    return _boolean(BRepAlgoAPI_Fuse, a, b, "union", reach)


def union_all(shapes: list) -> TopoDS_Shape:
    """Everything in `shapes` as one. Solids are only handed back whole and
    sound: the kernel can lose most of them and still call the rest valid."""
    from functools import reduce
    shapes = list(shapes)
    if len(shapes) < 2:
        return shapes[0]
    if any(shape_kind(s) != "solid" for s in shapes):
        return reduce(boolean_union, shapes)
    sizes = [abs(volume(s)) for s in shapes]
    sound = all(is_valid(s) for s in shapes)
    # an edge may be called met by a tolerance half a metre wide, and the
    # next cut through it falls apart
    loose = 100 * max([tol()] + [_widest_tolerance(s) for s in shapes])

    def _whole(shape, loose=loose):
        return (max(sizes) * (1 - 1e-4) <= volume(shape)
                <= sum(sizes) * (1 + 1e-4)
                and _widest_tolerance(shape) <= loose
                and (is_valid(shape) or not sound))

    # sides within the tolerance of each other count as touching, or a
    # step or crack of that hair stays in the solid
    for reach in (tol(), 0.0):
        try:
            out = reduce(lambda a, b: boolean_union(a, b, reach), shapes)
        except GeometryError:
            out = None
        if out is not None and _whole(out):
            return unwrap_compound(out)
    try:
        sewn = _touching_union(shapes, sum(sizes))
    except Exception:                                      # noqa: BLE001
        sewn = None
    if sewn is not None and _whole(sewn):
        return sewn
    if out is not None:
        # with nothing better, a gap small beside the whole will do
        lo, hi = bbox(out)
        if _whole(out, max(loose, 1e-4 * math.dist(lo, hi))):
            return unwrap_compound(out)
    raise GeometryError("Boolean union failed")


def _widest_tolerance(shape) -> float:
    from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance
    return ShapeAnalysis_ShapeTolerance().Tolerance(shape, 1)


def _touching_union(solids: list, want: float):
    """Solids that only stand against each other with flat walls, as one,
    or None when any two of them might share more than a wall. Uniting
    them fails where curved faces run into those walls at a tangent."""
    import numpy as np
    from itertools import combinations

    from .coplanar import _flat_side
    flats = [[s for s in (_flat_side(f, tol()) for f in faces_of(solid))
              if s is not None] for solid in solids]
    boxes = [np.array(bbox(solid)) for solid in solids]
    planes = []
    for i, j in combinations(range(len(solids)), 2):
        if (np.any(boxes[i][0] > boxes[j][1] + tol())
                or np.any(boxes[j][0] > boxes[i][1] + tol())):
            continue
        for k, other, wall in ([(i, j, w) for w in flats[i]]
                               + [(j, i, w) for w in flats[j]]):
            if (_reach(solids[k], wall.origin, wall.normal) <= tol()
                    and _reach(solids[other], wall.origin, -wall.normal)
                    <= tol()):
                break
        else:
            return None
        if not any(abs(wall.normal @ n) > 1 - 1e-6
                   and abs((wall.origin - o) @ n) <= tol()
                   for o, n in planes):
            planes.append((wall.origin, wall.normal))
    sewn = _sewn_across(planes, [f for s in solids for f in faces_of(s)],
                        want)
    return None if sewn is None or sewn[1] else sewn[0]


def _reach(shape, origin, normal) -> float:
    """How far `shape` goes beyond the plane through `origin`, along its
    normal."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.gp import gp_Ax3, gp_Trsf
    from OCP.TopLoc import TopLoc_Location
    turn = gp_Trsf()
    turn.SetTransformation(gp_Ax3(occ.gp_Pnt(*origin.tolist()),
                                  occ.gp_Dir(*normal.tolist())))
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.Moved(TopLoc_Location(turn)), box,
                            False, False)
    return box.CornerMax().Z()


def swallowed_by(surface, solids: list) -> bool:
    """Is a surface left standing where `solids` grew beside it used up:
    part of their sides, or flat between two that meet across it?"""
    from itertools import product

    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    from .coplanar import _flat_side

    def _touch(a, b):
        near = BRepExtrema_DistShapeShape(a, b)
        return near.IsDone() and near.Value() <= tol()

    solids = [s for s in solids if _touch(surface, s)]
    if not solids:
        return False
    faces = faces_of(surface)
    wall = _flat_side(faces[0], tol()) if len(faces) == 1 else None
    if wall is not None:
        behind, front = ([s for s in solids
                          if _reach(s, wall.origin, n) <= tol()]
                         for n in (wall.normal, -wall.normal))
        if any(_touch(a, b) for a, b in product(behind, front)):
            return True
    return _lies_in_sides(surface, solids)


def _lies_in_sides(surface, solids: list) -> bool:
    import numpy as np
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    skin = make_compound([f for s in solids for f in faces_of(s)])
    points = []
    for edge in edges_of(surface):
        curve = occ.edge_adaptor(edge)
        points += [curve.Value(t) for t in np.linspace(
            curve.FirstParameter(), curve.LastParameter(), 7).tolist()]
    for face in faces_of(surface):
        points += _points_within(face)
    for p in points:
        near = BRepExtrema_DistShapeShape(
            occ.BRepBuilderAPI_MakeVertex(p).Vertex(), skin)
        if not near.IsDone() or near.Value() > tol():
            return False
    return bool(points)


def _points_within(face) -> list:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_State
    surf = BRepAdaptor_Surface(face)
    trim = BRepTopAdaptor_FClass2d(face, 1e-9)
    u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
    v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
    spots = [(u0 + a * (u1 - u0), v0 + b * (v1 - v0))
             for a in (0.1, 0.3, 0.5, 0.7, 0.9)
             for b in (0.1, 0.3, 0.5, 0.7, 0.9)]
    return [surf.Value(u, v) for u, v in spots
            if trim.Perform(gp_Pnt2d(u, v)) == TopAbs_State.TopAbs_IN]


def boolean_difference(a, b) -> TopoDS_Shape:
    return _boolean(BRepAlgoAPI_Cut, a, b, "difference")


def boolean_intersection(a, b) -> TopoDS_Shape:
    return _boolean(BRepAlgoAPI_Common, a, b, "intersection")


def curve_regions(curves: list) -> list:
    """The atomic regions a set of planar closed curves divides the plane into.

    Every curve bounds a face, and every face is cut at the places the
    others cross it, so what comes back is a set of faces that tile the
    area the curves cover: no two interiors overlap, and the edge of one
    is exactly the edge of its neighbour. That is what makes each face a
    thing a CurveBoolean user can point at — a click lands in one region
    and in no other.

    Booleans between faces that merely touch along an edge can fail, so
    every operation is attempted and its failure read as "no common
    material" rather than as an error.
    """
    faces = []
    for shape in curves:
        face = planar_face(shape)
        area = surface_area(face)
        c = centroid(face)
        # A curve drawn over another describes the same region twice, and a
        # doubled region would come back doubled.
        if any(math.isclose(surface_area(f), area, rel_tol=1e-7)
               and math.dist(centroid(f), c) < tol() for f in faces):
            continue
        faces.append(face)
    if not faces:
        return []
    regions = [faces[0]]
    for face in faces[1:]:
        pieces = []
        for region in regions:
            for op in (boolean_difference, boolean_intersection):
                try:
                    pieces.extend(faces_of(op(region, face)))
                except GeometryError:
                    pass
        # The part of the new face no region placed earlier already covers.
        outside = face
        for region in regions:
            try:
                outside = boolean_difference(outside, region)
            except GeometryError:
                outside = None
                break
        if outside is not None:
            pieces.extend(faces_of(outside))
        regions = [f for f in pieces if surface_area(f) > tol() ** 2]
    # Reconciliation: the regions must tile exactly the area the curves
    # cover. A shortfall means a cut silently lost material, and the pick
    # would be lying about what a click keeps.
    try:
        total = faces[0]
        for f in faces[1:]:
            total = boolean_union(total, f)
        union_area = surface_area(total)
        covered = sum(surface_area(r) for r in regions)
    except GeometryError:
        union_area = covered = None
    if (union_area is not None and covered is not None
            and covered < union_area - max(10 * tol() ** 2,
                                           1e-6 * union_area)):
        warnings.warn(
            "CurveBoolean: some regions could not be computed — "
            "the result may be incomplete.", stacklevel=2)
    return regions


def region_containing(regions, point: Point, plane_point: Point,
                      plane_normal: Point) -> tuple[int | None, str]:
    """Where a picked point falls: the region it is in, or why it is not.

    Returns ``(index, "in")`` when the click is inside a region, and
    ``(None, "on")`` / ``(None, "out")`` when it lands on a boundary
    curve or outside everything. The click comes from the CPlane, which
    is not always the plane the curves lie in, so it is dropped onto the
    curves' plane first. The classifier reads the trimmed face itself, so
    a hole is outside and a boundary curve is "on" — a click on a curve
    is never read as being inside the region the curve bounds. Being
    inside beats being on a boundary: a boundary is shared, so "on" is
    only the answer when no region claims the point.
    """
    from OCP.TopAbs import TopAbs_State

    along = sum((a - b) * n for a, b, n in
                zip(point, plane_point, plane_normal))
    p = tuple(a - along * n for a, n in zip(point, plane_normal))
    for index, region in enumerate(regions):
        if _region_state(region, p) == TopAbs_State.TopAbs_IN:
            return index, "in"
    for region in regions:
        if _region_state(region, p) == TopAbs_State.TopAbs_ON:
            return None, "on"
    return None, "out"


def _region_state(face, p: Point):
    """IN/ON/OUT for a point already lying in the face's plane.

    A failed classification is read as "outside" — the pick loop treats
    it as a miss and asks again, which is the safe answer.
    """
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.TopAbs import TopAbs_State

    try:
        cls = BRepClass_FaceClassifier()
        cls.Perform(face, _pnt(p), tol())
        return cls.State()
    except Exception:                       # noqa: BLE001
        return TopAbs_State.TopAbs_OUT


def merge_planar_regions(faces: list) -> TopoDS_Shape:
    """One shape from coplanar region faces, their shared edges fused.

    Kept regions that share an edge belong to one outline, the way Rhino's
    CurveBoolean combines regions: sewing stitches the faces and unifying
    same-domain faces lifts the seams, so the boundaries read as a single
    loop. The area has to survive the merge — if neither path hands back
    the full area it was given, the untouched faces are returned instead,
    and their boundaries still come back as separate loops.
    """
    if len(faces) == 1:
        return faces[0]
    total = sum(surface_area(f) for f in faces)

    def _intact(shape):
        return (shape is not None and not shape.IsNull()
                and math.isclose(surface_area(shape), total,
                                 rel_tol=1e-3, abs_tol=tol() ** 2))

    try:
        joined = join_surfaces(faces)
        merged = merge_coplanar_faces(joined)
        if _intact(merged):
            return merged
    except GeometryError:
        pass
    # Sewing cannot stitch faces that only touch at a vertex; a union
    # fold can still succeed there.
    try:
        fused = faces[0]
        for f in faces[1:]:
            fused = boolean_union(fused, f)
        if _intact(fused):
            return fused
    except GeometryError:
        pass
    return make_compound(faces)


# --- transforms -------------------------------------------------------------

_SELF_TRANSFORMING = None


def _self_transforming() -> tuple:
    """(every shape type that transforms itself, those of them that are not
    meshes), imported once: imported on every call they were a fifth of
    moving sixteen thousand curves."""
    global _SELF_TRANSFORMING
    if _SELF_TRANSFORMING is None:
        from .mesh import MeshShape
        from .pointcloud import PointCloudShape
        from .text_object import TextShape
        from .hatch import HatchShape
        from .dimension import DimensionShape
        from .level import LevelShape
        drawn = (TextShape, HatchShape, DimensionShape, LevelShape)
        _SELF_TRANSFORMING = ((MeshShape, PointCloudShape) + drawn, drawn)
    return _SELF_TRANSFORMING


def made_from(source, matrix):
    """(a weak reference to `source`, `matrix`'s top three rows as twelve
    numbers), for a shape to say it is `source` transformed, without
    holding every shape it ever was: the journal writes such a move as its
    matrix (journal._moved_by). None if `source` cannot be referred to."""
    import weakref
    import numpy as np
    try:
        ref = weakref.ref(source)
    except TypeError:
        return None
    return ref, np.asarray(matrix, float)[:3].ravel().tolist()


_LAST_SIMILARITY = (None, None)
# the curve types a move may come across, as kernel objects of their own
_OCC_SHAPES = frozenset((occ.TopoDS_Shape, occ.TopoDS_Edge, occ.TopoDS_Wire))


def _similarity_of(m):
    """(the gp_Trsf, whether it only turns and moves) of a 4x4 matrix that
    is a similarity, else None; the last one kept, since a move hands the
    same matrix to every object."""
    global _LAST_SIMILARITY
    key = m.tobytes()
    if _LAST_SIMILARITY[0] == key:
        return _LAST_SIMILARITY[1]
    a = m[:3, :3]
    # a similarity is a rotation times a single scale, so A@A.T is that
    # scale squared on the diagonal and nothing anywhere else
    found = None
    if _is_similarity((a @ a.T).tolist()):
        trsf = gp_Trsf()
        trsf.SetValues(*m[0].tolist(), *m[1].tolist(), *m[2].tolist())
        rigid = blocks.keeps_sharing(trsf)
        # one location for every object a move takes along, made once
        found = (trsf, rigid, blocks.location_of(trsf) if rigid else None)
    _LAST_SIMILARITY = (key, found)
    return found


def _is_similarity(square) -> bool:
    """Whether A@A.T, as nested lists, is one scale on the diagonal and
    nothing anywhere else: np.allclose's test, without its overhead."""
    k = square[0][0]
    for r in range(3):
        for c in range(3):
            want = k if r == c else 0.0
            if abs(square[r][c] - want) > 1e-9 + 1e-5 * abs(want):
                return False
    return True


def _apply_trsf(shape, trsf: gp_Trsf, copy: bool = True,
                rigid: bool | None = None, location=None) -> TopoDS_Shape:
    """`shape` transformed by `trsf`; `rigid` says, when the caller knows,
    whether `trsf` only turns and moves, and `location` may carry its
    TopLoc_Location, made once for many."""
    if isinstance(shape, _self_transforming()[1]):
        return shape.transformed(_transform_matrix(trsf))
    if rigid is None:
        rigid = blocks.keeps_sharing(trsf)
    if rigid and (
            blocks.is_shared(shape)
            or (blocks.shareable(shape)
                and shape.ShapeType() in (occ.EDGE, occ.WIRE))):
        # A curve turned or moved keeps its geometry under a new location:
        # copying it was most of moving a floor plan of sixteen thousand.
        return blocks.moved(shape, trsf, location)
    return BRepBuilderAPI_Transform(shape, trsf, copy).Shape()


def _transform_matrix(trsf):
    return [[trsf.Value(row, col) for col in range(1, 5)]
            for row in range(1, 4)] + [[0., 0., 0., 1.]]


def translate(shape, offset: Point) -> TopoDS_Shape:
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, (MeshShape, PointCloudShape)):
        return shape.translated(offset)
    t = gp_Trsf()
    t.SetTranslation(_vec(offset))
    return _apply_trsf(shape, t)


def rotate(shape, axis_point: Point, axis_dir: Point,
           angle_deg: float) -> TopoDS_Shape:
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, (MeshShape, PointCloudShape)):
        import numpy as np
        a = np.asarray(axis_dir, float)
        a = a / np.linalg.norm(a)
        ang = math.radians(float(angle_deg))
        K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]],
                      [-a[1], a[0], 0]])
        R = np.eye(3) + math.sin(ang) * K + (1 - math.cos(ang)) * (K @ K)
        o = np.asarray(axis_point, float)
        m = np.eye(4)
        m[:3, :3] = R
        m[:3, 3] = o - R @ o
        return shape.transformed(m)
    t = gp_Trsf()
    t.SetRotation(gp_Ax1(_pnt(axis_point), _dir(axis_dir)),
                  math.radians(float(angle_deg)))
    return _apply_trsf(shape, t)


def _gtransform(shape, gtrsf) -> TopoDS_Shape:
    """Non-uniform (gp_GTrsf) transform, made safe against a known OCCT
    crash: BRepBuilderAPI_GTransform on a shape that already carries a
    triangulation (from a prior tessellation) silently produces faces
    with NULL surfaces, and any later OCCT call on them segfaults.
    Strip the triangulation first, then reject a degenerate result."""
    from .text_object import TextShape
    from .hatch import HatchShape
    from .dimension import DimensionShape
    from .level import LevelShape
    if isinstance(shape, (TextShape, HatchShape, DimensionShape, LevelShape)):
        return shape.transformed(_transform_matrix(gtrsf))
    from OCP.BRepTools import BRepTools
    BRepTools.Clean_s(shape)
    flat = _gtransform_flat_face(shape, gtrsf)
    if flat is not None:
        return flat
    result = BRepBuilderAPI_GTransform(shape, gtrsf, True)
    if not result.IsDone():
        raise GeometryError("Non-uniform transform failed")
    out = result.Shape()
    if _has_null_surface(out):
        raise GeometryError("Non-uniform transform produced degenerate "
                            "geometry")
    return out


def _gtransform_flat_face(shape, gtrsf):
    """A single plane face under a linear map, kept a true plane; None for
    anything else.

    BRepBuilderAPI_GTransform turns every surface into NURBS. A plane comes
    out still flat but no longer a plane to anything that asks for one: a
    clipping plane stretched along one axis stopped cutting and lost its
    arrow, and the normal read off the NURBS surface cannot be trusted
    either, since a plane that has been mirrored to flip it keeps the old
    parameter directions and would quietly turn back round. So the outline
    alone is mapped, and laid back on a plane whose normal is carried across
    the way a plane's normal is, by the inverse transpose, sense and all.
    One hole or more and it is left to the general transform.
    """
    import numpy as np
    from OCP.BRepTools import BRepTools
    if shape.IsNull() or shape.ShapeType() != occ.FACE:
        return None
    face = occ.to_face(shape)
    try:
        normal = np.asarray(face_normal(face), float)
    except GeometryError:
        return None                       # not a plane: nothing to keep
    wires = TopExp_Explorer(face, occ.WIRE)
    count = 0
    while wires.More():
        count += 1
        wires.Next()
    if count != 1:
        return None
    m = np.array([[gtrsf.Value(r, c) for c in (1, 2, 3)] for r in (1, 2, 3)],
                 float)
    if abs(np.linalg.det(m)) < 1e-12:
        return None
    turned = np.linalg.inv(m).T @ normal
    turned /= np.linalg.norm(turned)
    moved = BRepBuilderAPI_GTransform(BRepTools.OuterWire_s(face), gtrsf,
                                      True)
    if not moved.IsDone():
        return None
    wire = occ.to_wire(moved.Shape())
    origin = np.asarray(centroid(face), float)
    t = np.array([gtrsf.Value(r, 4) for r in (1, 2, 3)], float)
    at = m @ origin + t
    from OCP.gp import gp_Pln
    built = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(*at), gp_Dir(*turned)), wire, True)
    if not built.IsDone():
        return None
    out = built.Face()
    if float(np.dot(face_normal(out), turned)) < 0:
        out = occ.to_face(out.Reversed())
    return out


def _has_null_surface(shape) -> bool:
    from OCP.BRep import BRep_Tool
    exp = TopExp_Explorer(shape, occ.FACE)
    while exp.More():
        if BRep_Tool.Surface_s(occ.to_face(exp.Current())) is None:
            return True
        exp.Next()
    return False


def scale(shape, center: Point, factor: float,
          factors: Point | None = None) -> TopoDS_Shape:
    """Uniform scale, or non-uniform when `factors=(sx,sy,sz)` given."""
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, (MeshShape, PointCloudShape)):
        import numpy as np
        f = np.asarray(factors if factors is not None
                       else (factor, factor, factor), float)
        if np.any(np.abs(f) < 1e-12):
            raise GeometryError("Scale factor cannot be zero")
        c = np.asarray(center, float)
        m = np.eye(4)
        m[:3, :3] = np.diag(f)
        m[:3, 3] = c - f * c
        return shape.transformed(m)
    if factors is None:
        if factor == 0:
            raise GeometryError("Scale factor cannot be zero")
        t = gp_Trsf()
        t.SetScale(_pnt(center), float(factor))
        return _apply_trsf(shape, t)
    sx, sy, sz = (float(f) for f in factors)
    if 0 in (sx, sy, sz):
        raise GeometryError("Scale factors cannot be zero")
    cx, cy, cz = center
    gt = gp_GTrsf()
    gt.SetVectorialPart(gp_Mat(sx, 0, 0, 0, sy, 0, 0, 0, sz))
    gt.SetTranslationPart(gp_XYZ(cx - sx * cx, cy - sy * cy, cz - sz * cz))
    return _gtransform(shape, gt)


def scale_along_axis(shape, center: Point, axis: Point,
                     factor: float) -> TopoDS_Shape:
    """Non-uniform scale by `factor` along an arbitrary unit axis."""
    import numpy as np
    if abs(factor) < 1e-9:
        raise GeometryError("Scale factor cannot be zero")
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    m = np.eye(3) + (float(factor) - 1.0) * np.outer(a, a)
    c = np.asarray(center, float)
    t = c - m @ c
    gt = gp_GTrsf()
    gt.SetVectorialPart(gp_Mat(*m.flatten()))
    gt.SetTranslationPart(gp_XYZ(*t))
    return _gtransform(shape, gt)


def mirror(shape, plane_point: Point, plane_normal: Point) -> TopoDS_Shape:
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, (MeshShape, PointCloudShape)):
        import numpy as np
        n = np.asarray(plane_normal, float)
        n = n / np.linalg.norm(n)
        o = np.asarray(plane_point, float)
        R = np.eye(3) - 2 * np.outer(n, n)
        m = np.eye(4)
        m[:3, :3] = R
        m[:3, 3] = o - R @ o
        return shape.transformed(m)
    t = gp_Trsf()
    t.SetMirror(gp_Ax2(_pnt(plane_point), _dir(plane_normal)))
    return _apply_trsf(shape, t)


def copy_shape(shape) -> TopoDS_Shape:
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    from .text_object import TextShape
    from .hatch import HatchShape
    from .dimension import DimensionShape
    from .level import LevelShape
    if isinstance(shape, (MeshShape, PointCloudShape, TextShape, HatchShape,
                          DimensionShape, LevelShape)):
        return shape.copy()
    return BRepBuilderAPI_Copy(shape).Shape()


# --- interrogation ----------------------------------------------------------

_KIND_OF_TYPE = {
    occ.EDGE: "curve", occ.WIRE: "curve", occ.FACE: "surface",
    occ.SHELL: "surface", occ.SOLID: "solid", occ.COMPSOLID: "solid",
    occ.VERTEX: "point",
}


def shape_kind(shape) -> str:
    """Classify as 'curve' | 'surface' | 'solid' | 'mesh' | 'pointcloud' |
    'point' | 'compound'.

    Compounds are classified by their contents when uniform: a compound of
    solids behaves as a solid, of curves as a curve, and so on."""
    # a plain OCC shape at once, with no imports: it is asked of thousands
    # of points at a time (a hatch is a compound, so it goes the long way)
    if isinstance(shape, TopoDS_Shape):
        kind = _KIND_OF_TYPE.get(shape.ShapeType())
        if kind is not None:
            return kind
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    from .picture import PictureShape
    from .hatch import HatchShape
    if isinstance(shape, PictureShape):
        return "picture"
    if isinstance(shape, HatchShape):
        return "hatch"
    if isinstance(shape, MeshShape):
        return "mesh"
    if isinstance(shape, PointCloudShape):
        return "pointcloud"
    st = shape.ShapeType()
    if st in (occ.EDGE, occ.WIRE):
        return "curve"
    if st in (occ.FACE, occ.SHELL):
        return "surface"
    if st in (occ.SOLID, occ.COMPSOLID):
        return "solid"
    if st == occ.VERTEX:
        return "point"
    kinds = set()
    from .occ import TopoDS_Iterator
    it = TopoDS_Iterator(shape)
    while it.More():
        kinds.add(shape_kind(it.Value()))
        it.Next()
    if len(kinds) == 1:
        return kinds.pop()
    return "compound"


def unwrap_compound(shape) -> TopoDS_Shape:
    """Strip single-child compound wrappers (some OCCT ops add them)."""
    from .occ import TopoDS_Iterator
    while shape.ShapeType() == occ.COMPOUND:
        it = TopoDS_Iterator(shape)
        children = []
        while it.More():
            children.append(it.Value())
            it.Next()
        if len(children) != 1:
            break
        shape = children[0]
    return shape


def bbox(shape) -> tuple[Point, Point]:
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if shape is None:
        # The kernel answers this with a TypeError about argument types,
        # which reads like a version mismatch and sends you looking in the
        # wrong place. It is only ever a shape that never arrived.
        raise GeometryError("This object has no geometry to measure")
    from .text_object import TextShape
    if isinstance(shape, (MeshShape, PointCloudShape, TextShape)):
        return shape.bbox()
    box = Bnd_Box()
    occ.bbox_add(shape, box)
    if box.IsVoid():
        return ((0, 0, 0), (0, 0, 0))
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    return ((xmin, ymin, zmin), (xmax, ymax, zmax))


def curve_length(shape) -> float:
    return occ.linear_properties(shape).Mass()


# Areas known without integrating, from whoever built the shape: a mesh
# turned into a Brep is a hundred thousand faces, and its area is the sum of
# its triangles it was made from. Weak, so a shape takes its entry with it.
_KNOWN_AREAS = weakref.WeakKeyDictionary()


def know_area(shape, area: float):
    try:
        _KNOWN_AREAS[shape] = float(area)
    except TypeError:
        pass


def known_area(shape) -> float | None:
    try:
        return _KNOWN_AREAS.get(shape)
    except TypeError:
        return None


def surface_area(shape) -> float:
    known = known_area(shape)
    if known is not None:
        return known
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, MeshShape):
        return shape.area()
    if isinstance(shape, PointCloudShape):
        return 0.0                    # points have no surface
    from .hatch import HatchShape
    if isinstance(shape, HatchShape):
        shape = shape.region          # the area it covers, not its lines
    return occ.surface_properties(shape).Mass()


def volume(shape) -> float:
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, MeshShape):
        return shape.volume()
    if isinstance(shape, PointCloudShape):
        return 0.0
    return occ.volume_properties(shape).Mass()


def centroid(shape) -> Point:
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, (MeshShape, PointCloudShape)):
        return shape.centroid()
    from .hatch import HatchShape
    if isinstance(shape, HatchShape):
        shape = shape.region          # the middle of what it covers
    kind = shape_kind(shape)
    if kind == "solid":
        props = occ.volume_properties(shape)
    elif kind == "surface":
        props = occ.surface_properties(shape)
    else:
        props = occ.linear_properties(shape)
    return pnt_tuple(props.CentreOfMass())


def is_valid(shape) -> bool:
    return BRepCheck_Analyzer(shape).IsValid()


# --- serialization ----------------------------------------------------------

# An imported mesh is geometry, and BREP has nowhere to put it. Rather
# than let every caller learn that, the bytes carry their own kind: a
# mesh is tagged, anything else is the BREP it always was.
_MESH_TAG = b"SMSH\x01"
# Version 2 of it: a float64 origin, then the vertices as float32 offsets
# from it. float32 steps 6cm at a million units, so a survey mesh written
# absolute was rounded onto that grid every time it went through undo or
# the clipboard. Offsets are good to a micron wherever the mesh stands and
# cost the same bytes. A mesh near the origin is still written as \x01.
_MESH_ORIGIN_TAG = b"SMSH\x02"
# A point cloud the same way, for the clipboard, the journal and undo: the
# .byrd file itself keeps clouds as raw blobs (fileio/native.py), not this.
_CLOUD_TAG = b"SPCL\x01"


def shape_to_bytes(shape, triangles: bool = True) -> bytes:
    from .text_object import TextShape
    from .hatch import HatchShape
    from .dimension import DimensionShape
    from .level import LevelShape
    if isinstance(shape, (TextShape, HatchShape, DimensionShape, LevelShape)):
        return shape.to_bytes()
    from .picture import PictureShape
    if isinstance(shape, PictureShape):
        return shape.to_bytes()
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    if isinstance(shape, PointCloudShape):
        return _CLOUD_TAG + _cloud_pack(shape)
    if isinstance(shape, MeshShape):
        import numpy as np
        from ..utils.math3d import offsets_from, origin_for
        t = np.ascontiguousarray(shape.triangles, "<u4")
        origin = origin_for(shape.vertices)
        if origin is None:
            v = np.ascontiguousarray(shape.vertices, "<f4")
            return (_MESH_TAG + struct.pack("<II", len(v), len(t))
                    + v.tobytes() + t.tobytes())
        v = np.ascontiguousarray(offsets_from(shape.vertices, origin), "<f4")
        return (_MESH_ORIGIN_TAG + struct.pack("<II", len(v), len(t))
                + np.ascontiguousarray(origin, "<f8").tobytes()
                + v.tobytes() + t.tobytes())
    return occ.brep_to_bytes(shape, triangles)


def _cloud_pack(cloud) -> bytes:
    import numpy as np
    parts = [struct.pack("<I", cloud.count)]
    flags = ((1 if cloud.rgb is not None else 0)
             | (2 if cloud.conf is not None else 0)
             | (4 if cloud.level is not None else 0)
             # Bit 8: the float32 points are offsets from a float64 origin
             # written after them, as the .byrd container stores a scan far
             # from the world's origin. Records written before this have
             # the bit clear and their points are absolute.
             | (8 if cloud.far else 0))
    parts.append(struct.pack("<I", flags))
    parts.append(np.ascontiguousarray(cloud.local, "<f4").tobytes())
    if cloud.rgb is not None:
        parts.append(np.ascontiguousarray(cloud.rgb, np.uint8).tobytes())
    if cloud.conf is not None:
        parts.append(np.ascontiguousarray(cloud.conf, "<f4").tobytes())
    if cloud.level is not None:
        parts.append(np.ascontiguousarray(cloud.level, np.uint8).tobytes())
    if cloud.far:
        parts.append(np.ascontiguousarray(cloud.origin, "<f8").tobytes())
    return b"".join(parts)


def _cloud_unpack(data: bytes, offset: int):
    import numpy as np
    from .pointcloud import PointCloudShape
    n, flags = struct.unpack("<II", data[offset:offset + 8])
    at = offset + 8
    xyz = np.frombuffer(data, "<f4", count=n * 3, offset=at).reshape(-1, 3)
    at += n * 12
    rgb = conf = level = None
    if flags & 1:
        rgb = np.frombuffer(data, np.uint8, count=n * 3,
                            offset=at).reshape(-1, 3)
        at += n * 3
    if flags & 2:
        conf = np.frombuffer(data, "<f4", count=n, offset=at)
        at += n * 4
    if flags & 4:
        level = np.frombuffer(data, np.uint8, count=n, offset=at)
        at += n
    origin = None
    if flags & 8:
        origin = np.frombuffer(data, "<f8", count=3, offset=at)
    return PointCloudShape(xyz, rgb, conf, level, origin=origin)


def shape_from_bytes(data: bytes):
    from .text_object import TEXT_TAG, TextShape
    if data.startswith(TEXT_TAG):
        return TextShape.from_bytes(data)
    from .hatch import HATCH_TAG, HatchShape
    if data.startswith(HATCH_TAG):
        return HatchShape.from_bytes(data)
    from .dimension import (ANGULAR_TAG, DIMENSION_TAG, RADIAL_TAG,
                            AngularDimensionShape, DimensionShape,
                            RadialDimensionShape)
    if data.startswith(ANGULAR_TAG):
        return AngularDimensionShape.from_bytes(data)
    if data.startswith(RADIAL_TAG):
        return RadialDimensionShape.from_bytes(data)
    if data.startswith(DIMENSION_TAG):
        return DimensionShape.from_bytes(data)
    from .level import LEVEL_TAG, LevelShape
    if data.startswith(LEVEL_TAG):
        return LevelShape.from_bytes(data)
    from .picture import PICTURE_TAG, PictureShape
    if data.startswith(PICTURE_TAG):
        return PictureShape.from_bytes(data)
    if data[:len(_CLOUD_TAG)] == _CLOUD_TAG:
        return _cloud_unpack(data, len(_CLOUD_TAG))
    if data[:len(_MESH_TAG)] in (_MESH_TAG, _MESH_ORIGIN_TAG):
        import numpy as np
        from .mesh import MeshShape
        rebased = data[:len(_MESH_TAG)] == _MESH_ORIGIN_TAG
        head = len(_MESH_TAG) + 8
        nv, nt = struct.unpack("<II", data[len(_MESH_TAG):head])
        origin = np.zeros(3)
        if rebased:
            origin = np.frombuffer(data, "<f8", count=3, offset=head)
            head += 24
        cut = head + nv * 12
        return MeshShape(
            np.frombuffer(data, "<f4", count=nv * 3,
                          offset=head).reshape(-1, 3).astype(float) + origin,
            np.frombuffer(data, "<u4", count=nt * 3,
                          offset=cut).reshape(-1, 3))
    return occ.brep_from_bytes(data)


def make_compound(shapes: list) -> TopoDS_Shape:
    builder = BRep_Builder()
    comp = TopoDS_Compound()
    builder.MakeCompound(comp)
    for s in shapes:
        builder.Add(comp, s)
    return comp


# --- daily-driver batch: points, pipe, borders, untrim, edgesrf, isocurves ---

def make_point(p: Point) -> TopoDS_Shape:
    """A point object (vertex)."""
    from .occ import BRepBuilderAPI_MakeVertex
    return BRepBuilderAPI_MakeVertex(_pnt(p)).Vertex()


def point_coords(shape) -> Point:
    from OCP.BRep import BRep_Tool
    p = BRep_Tool.Pnt_s(occ.to_vertex(shape))
    return (p.X(), p.Y(), p.Z())


def transform_points(points, fn) -> list:
    """Where `fn`, a transform written for shapes, leaves bare positions.

    A control point is a position and nothing else, so there is no shape to
    hand to a shape transform. Each one goes through as a vertex and comes
    back as a position, which is what lets a command move the points it is
    holding by the very rule it moves whole objects by: neither can be given
    a scale, a mirror or an angle the other did not get.
    """
    return [point_coords(fn(make_point(tuple(float(v) for v in p))))
            for p in points]


def free_points(shape) -> list:
    """The vertices in a shape that no edge already draws.

    A point object is a vertex, and a vertex is the one thing in a shape with
    nothing to walk along: whatever draws a shape by its edges draws none of it.
    The corners of a curve are left out, since the curve is already there — what
    comes back is what would otherwise not be seen at all.
    """
    if shape is None:
        return []
    if shape.ShapeType() == occ.VERTEX:
        return [point_coords(shape)]
    if shape.ShapeType() != occ.COMPOUND:
        return []
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    owners = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.VERTEX, occ.EDGE, owners)
    exp = TopExp_Explorer(shape, occ.VERTEX)
    out, seen = [], set()
    while exp.More():
        v = occ.to_vertex(exp.Current())
        exp.Next()
        key = hash(v)                     # the shape's own hash, not a
        if key in seen:                   # wrapper's address (see edges_of)
            continue
        seen.add(key)
        idx = owners.FindIndex(v)
        if idx == 0 or owners.FindFromIndex(idx).Size() == 0:
            out.append(point_coords(v))
    return out


def pipe(rail, radius: float, cap: bool = True) -> TopoDS_Shape:
    """Tube of the given radius around a rail curve."""
    if radius <= 0:
        raise GeometryError("Pipe radius must be positive")
    from OCP.BRepAdaptor import BRepAdaptor_CompCurve
    from OCP.BRepBuilderAPI import BRepBuilderAPI_TransitionMode
    from .occ import BRepOffsetAPI_MakePipeShell, gp_Vec

    wire = occ.to_wire(to_wire(rail))
    ad = BRepAdaptor_CompCurve(wire)
    p0, tan = gp_Pnt(), gp_Vec()
    ad.D1(ad.FirstParameter(), p0, tan)
    if tan.Magnitude() < 1e-12:
        raise GeometryError("Cannot find rail direction")
    profile = make_circle((p0.X(), p0.Y(), p0.Z()), radius,
                          (tan.X(), tan.Y(), tan.Z()))
    ps = BRepOffsetAPI_MakePipeShell(wire)
    ps.SetTransitionMode(
        BRepBuilderAPI_TransitionMode.BRepBuilderAPI_RoundCorner)
    ps.Add(occ.to_wire(to_wire(profile)), False, False)
    ps.Build()
    if not ps.IsDone():
        raise GeometryError("Pipe failed on this rail")
    if cap:
        ps.MakeSolid()  # caps planar ends; harmless no-op when impossible
    return ps.Shape()


def free_boundaries(shape) -> list:
    """Naked boundary wires of a surface/polysurface (empty for solids)."""
    from .occ import ShapeAnalysis_FreeBounds
    fb = ShapeAnalysis_FreeBounds(shape)
    wires = []
    for comp in (fb.GetClosedWires(), fb.GetOpenWires()):
        if comp is None or comp.IsNull():
            continue
        exp = TopExp_Explorer(comp, occ.WIRE)
        while exp.More():
            wires.append(occ.to_wire(exp.Current()))
            exp.Next()
    return wires


def faces_border(shape, indices) -> list:
    """Outer border wires of a set of faces of ``shape``, as if they were
    cut out on their own: edges shared between two picked faces drop out."""
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Shell
    faces = faces_of(shape)
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for i in sorted(set(indices)):
        if 0 <= i < len(faces):
            builder.Add(shell, faces[i])
    return free_boundaries(shell)


def naked_edges(shape) -> list:
    """Edges that border only one face: the open seams of a surface or
    polysurface. A closed solid has none."""
    if not isinstance(shape, TopoDS_Shape):
        return []
    from OCP.BRep import BRep_Tool
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, amap)
    out = []
    for i in range(1, amap.Extent() + 1):
        edge = occ.to_edge(amap.FindKey(i))
        if BRep_Tool.Degenerated_s(edge):
            continue
        faces = amap.FindFromIndex(i)
        # a seam edge is listed twice by the one face it closes
        distinct = []
        for f in faces:
            if not any(f.IsSame(d) for d in distinct):
                distinct.append(f)
        if len(distinct) == 1 and not BRep_Tool.IsClosed_s(
                edge, occ.to_face(distinct[0])):
            out.append(edge)
    return out


def untrim(shape, holes_only: bool = True) -> TopoDS_Shape:
    """Remove trims from a single face.

    holes_only keeps the outer boundary and drops interior holes; otherwise
    the face is rebuilt over the surface's natural bounds (infinite
    directions clamped to the current trimmed range)."""
    return untrim_loops(shape, "holes" if holes_only else "all")


def trim_loops(shape) -> tuple:
    """(outer wire, [inner wires]) of a single face."""
    from OCP.BRepTools import BRepTools
    faces = faces_of(shape)
    if len(faces) != 1:
        raise GeometryError("Untrim works on a single face")
    face = faces[0]
    outer = BRepTools.OuterWire_s(face)
    inner = []
    exp = TopExp_Explorer(face, occ.WIRE)
    while exp.More():
        w = occ.to_wire(exp.Current())
        if not w.IsSame(outer):
            inner.append(w)
        exp.Next()
    return outer, inner


def loops_of_edges(shape, edges) -> list:
    """The trim loops of a single face that hold any of `edges`."""
    outer, inner = trim_loops(shape)
    hit = []
    for w in [outer] + inner:
        exp = TopExp_Explorer(w, occ.EDGE)
        while exp.More():
            if any(exp.Current().IsSame(e) for e in edges):
                hit.append(w)
                break
            exp.Next()
    return hit


def untrim_loops(shape, mode="holes", loops=()) -> TopoDS_Shape:
    """Rebuild a single face without some of its trim loops.

    mode "holes" drops every inner loop, "border" only the outer one,
    "all" both; "picked" drops the wires in `loops`. A dropped outer loop
    falls back to the surface's natural bounds (infinite directions
    clamped to the current trimmed range)."""
    outer, inner = trim_loops(shape)
    if mode == "picked":
        drop_outer = any(outer.IsSame(w) for w in loops)
        keep = [w for w in inner if not any(w.IsSame(x) for x in loops)]
    else:
        drop_outer = mode in ("border", "all")
        keep = inner if mode == "border" else []
    face = faces_of(shape)[0]
    from OCP.BRep import BRep_Tool
    surf = BRep_Tool.Surface_s(face)
    if not drop_outer:
        mk = BRepBuilderAPI_MakeFace(surf, outer)
    else:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.GeomAdaptor import GeomAdaptor_Surface
        ga = GeomAdaptor_Surface(surf)
        ba = BRepAdaptor_Surface(face)

        def _rng(nat_lo, nat_hi, trim_lo, trim_hi):
            big = 1e50
            return (nat_lo if abs(nat_lo) < big else trim_lo,
                    nat_hi if abs(nat_hi) < big else trim_hi)

        u1, u2 = _rng(ga.FirstUParameter(), ga.LastUParameter(),
                      ba.FirstUParameter(), ba.LastUParameter())
        v1, v2 = _rng(ga.FirstVParameter(), ga.LastVParameter(),
                      ba.FirstVParameter(), ba.LastVParameter())
        mk = BRepBuilderAPI_MakeFace(surf, u1, u2, v1, v2, 1e-7)
    if not mk.IsDone():
        raise GeometryError("Untrim failed")
    if keep:
        base = mk.Face()
        mk = BRepBuilderAPI_MakeFace(base)
        for w in keep:
            mk.Add(w)
        if not mk.IsDone():
            raise GeometryError("Untrim failed")
        from OCP.ShapeFix import ShapeFix_Face
        fix = ShapeFix_Face(mk.Face())
        fix.FixOrientation()
        fix.Perform()
        return fix.Face()
    return mk.Face()


def _inner_loops_holding(face, edges) -> list:
    _outer, inner = trim_loops(face)
    return [w for w in inner
            if any(e.IsSame(x) for e in edges_of(w) for x in edges)]


def close_holes(shape, edges=None) -> tuple:
    """Remove the features behind hole loops of a polysurface or solid:
    a hole is filled, a boss or pocket sitting in the loop goes, and the
    faces around it are extended to close the gap.

    `edges` picks the loops by an edge of each; None takes every inner
    loop. Returns (new shape, [removed loops])."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    faces = faces_of(shape)
    amap = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, occ.EDGE, occ.FACE, amap)

    def neighbours(edge):
        return list(amap.FindFromKey(edge)) if amap.Contains(edge) else []

    loops = []
    for f in faces:
        hit = (trim_loops(f)[1] if edges is None
               else _inner_loops_holding(f, edges))
        loops += [(f, w) for w in hit]
    if not loops:
        raise GeometryError("No hole found" if edges is None
                            else "Click an edge of a hole")
    feature = []
    for host, loop in loops:
        todo = [n for e in edges_of(loop) for n in neighbours(e)
                if not n.IsSame(host)]
        while todo:
            f = todo.pop()
            if any(f.IsSame(x) for x in feature):
                continue
            feature.append(f)
            for e in edges_of(f):
                for n in neighbours(e):
                    if (n.IsSame(f) or n.IsSame(host)
                            or _inner_loops_holding(n, [e])):
                        continue
                    todo.append(n)
    if not feature or len(feature) >= len(faces) - 1:
        raise GeometryError("The hole could not be told from the rest")
    d = BRepAlgoAPI_Defeaturing()
    d.SetShape(shape)
    for f in feature:
        d.AddFaceToRemove(f)
    d.SetRunParallel(True)
    d.Build()
    if not d.IsDone():
        raise GeometryError("Closing the hole failed")
    return d.Shape(), [w for _h, w in loops]


def hole_loop(shape, edge_index: int) -> list:
    """Indices of the edges of the hole loop that holds edge `edge_index`,
    or just that edge when it is on no hole."""
    edges = edges_of(shape)
    edge = edges[edge_index]
    for f in faces_of(shape):
        for w in _inner_loops_holding(f, [edge]):
            return [i for i, e in enumerate(edges)
                    if any(e.IsSame(x) for x in edges_of(w))]
    return [edge_index]


def hole_feature(shape, edges) -> tuple:
    """(closed shape, cut volume, added volume) of the holes, bosses or
    pockets whose loops hold `edges`, for MoveHole and CopyHole.

    The cut volume is what the hole takes out of the closed shape, the
    added one what a boss puts on it; either is None when there is none."""
    closed, _loops = close_holes(shape, edges)

    def _part(a, b):
        try:
            part = boolean_difference(a, b)
        except GeometryError:
            return None
        if volume(part) < 1e-9:
            return None
        return part

    cut, added = _part(closed, shape), _part(shape, closed)
    if cut is None and added is None:
        raise GeometryError("The hole could not be told from the rest")
    return closed, cut, added


def place_hole(base, cut, added, offset: Point):
    """`base` with a hole_feature's volumes put at `offset`, or None when
    they do not reach it there."""
    def _near(a, b):
        (alo, ahi), (blo, bhi) = bbox(a), bbox(b)
        return all(alo[i] <= bhi[i] + 1e-6 and blo[i] <= ahi[i] + 1e-6
                   for i in range(3))

    changed = False
    if cut is not None:
        moved = translate(cut, offset)
        if _near(base, moved):
            out = boolean_difference(base, moved)
            if volume(base) - volume(out) > 1e-9:
                base, changed = out, True
    if added is not None:
        moved = translate(added, offset)
        if _near(base, moved) and shapes_touch(base, moved):
            base, changed = boolean_union(base, moved), True
    return unify_same_domain(base) if changed else None


def _order_loop(curves: list) -> list:
    """Order and orient single-edge curves head-to-tail (greedy chaining)."""
    bs = [_edge_bspline(c) for c in curves]
    ends = []
    for b in bs:
        p0, p1 = b.StartPoint(), b.EndPoint()
        ends.append(((p0.X(), p0.Y(), p0.Z()), (p1.X(), p1.Y(), p1.Z())))
    diag = 0.0
    for (s, e) in ends:
        diag = max(diag, abs(s[0]) + abs(s[1]) + abs(s[2]),
                   abs(e[0]) + abs(e[1]) + abs(e[2]))
    tol = max(diag * 1e-6, 1e-7)

    def _d(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5

    ordered = [bs[0]]
    tail = ends[0][1]
    remaining = list(range(1, len(bs)))
    while remaining:
        found = None
        for i in remaining:
            s, e = ends[i]
            if _d(tail, s) < tol:
                found, rev = i, False
                break
            if _d(tail, e) < tol:
                found, rev = i, True
                break
        if found is None:
            raise GeometryError("Curves do not connect end-to-end")
        b = bs[found]
        if rev:
            b.Reverse()
        s, e = ends[found]
        tail = s if rev else e
        ordered.append(b)
        remaining.remove(found)
    return ordered


def edge_surface(curves: list) -> TopoDS_Shape:
    """Coons-style surface from 2, 3 or 4 connected boundary curves."""
    from OCP.GeomFill import GeomFill_BSplineCurves, GeomFill_FillingStyle
    n = len(curves)
    if n not in (2, 3, 4):
        raise GeometryError("EdgeSrf needs 2, 3 or 4 curves")
    style = GeomFill_FillingStyle.GeomFill_CoonsStyle
    if n == 2:
        b1, b2 = _edge_bspline(curves[0]), _edge_bspline(curves[1])
        s10, s20 = b1.StartPoint(), b2.StartPoint()
        e1, e2 = b1.EndPoint(), b2.EndPoint()
        if (s10.Distance(s20) + e1.Distance(e2)
                > s10.Distance(e2) + e1.Distance(s20)):
            b2.Reverse()
        fill = GeomFill_BSplineCurves(b1, b2, style)
    else:
        bs = _order_loop(curves)
        tail = bs[-1].EndPoint()
        head = bs[0].StartPoint()
        if tail.Distance(head) > 1e-5 * max(1.0, tail.XYZ().Modulus()):
            raise GeometryError("Curves do not form a closed loop")
        for b in bs:  # Coons fill needs degree >= 2
            if b.Degree() < 3:
                b.IncreaseDegree(3)
        fill = GeomFill_BSplineCurves(*bs, style)
    surf = fill.Surface()
    mk = BRepBuilderAPI_MakeFace(surf, 1e-6)
    if not mk.IsDone():
        raise GeometryError("EdgeSrf failed to build the surface")
    return mk.Face()


def iso_curve(shape, point: Point, along: str = "u") -> TopoDS_Shape:
    """Isoparametric curve through `point`, running along U or V."""
    faces = faces_of(shape)
    if len(faces) != 1:
        raise GeometryError("Pick a single surface")
    face = faces[0]
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface
    surf = BRep_Tool.Surface_s(face)
    uv = ShapeAnalysis_Surface(surf).ValueOfUV(_pnt(point), 1e-6)
    ba = BRepAdaptor_Surface(face)
    if along.lower() == "u":
        curve = surf.VIso(uv.Y())
        lo, hi = ba.FirstUParameter(), ba.LastUParameter()
    else:
        curve = surf.UIso(uv.X())
        lo, hi = ba.FirstVParameter(), ba.LastVParameter()
    if curve is None:
        raise GeometryError("No isocurve at this point")
    return BRepBuilderAPI_MakeEdge(curve, lo, hi).Edge()


def tween_curves(curve_a, curve_b, count: int = 1,
                 samples: int = 64) -> list:
    """`count` intermediate curves blended between two curves."""
    if count < 1:
        raise GeometryError("Tween needs at least 1 intermediate curve")
    pa = sample_curve(curve_a, samples)
    pb = sample_curve(curve_b, samples)

    def _d(p, q):
        return sum((x - y) ** 2 for x, y in zip(p, q)) ** 0.5

    # orient b to run the same way as a
    if (_d(pa[0], pb[0]) + _d(pa[-1], pb[-1])
            > _d(pa[0], pb[-1]) + _d(pa[-1], pb[0])):
        pb = pb[::-1]
    closed = is_closed_curve(curve_a) and is_closed_curve(curve_b)
    out = []
    for i in range(1, count + 1):
        t = i / (count + 1)
        pts = [tuple(a + (b - a) * t for a, b in zip(p, q))
               for p, q in zip(pa, pb)]
        if closed:
            out.append(make_interp_curve(pts[:-1], closed=True))
        else:
            out.append(make_interp_curve(pts))
    return out


def smooth_curve(shape, strength: float = 0.2, iterations: int = 5):
    """Laplacian-smooth a curve's control points (endpoints stay put)."""
    strength = min(max(float(strength), 0.0), 1.0)
    if shape.ShapeType() == occ.WIRE:
        # polylines: relax the vertices themselves, stay a polyline
        pts, closed = _wire_points(shape)
        if closed:
            pts = pts + []
        n = len(pts)
        for _ in range(max(1, int(iterations))):
            ref = list(pts)
            rng = range(n) if closed else range(1, n - 1)
            for i in rng:
                p, a, b = ref[i], ref[(i - 1) % n], ref[(i + 1) % n]
                pts[i] = tuple(
                    c + ((x + y) / 2 - c) * strength
                    for c, x, y in zip(p, a, b))
        return make_polyline(pts, closed=closed)
    bs = _edge_bspline(shape)
    n = bs.NbPoles()
    if n < 3:
        return copy_shape(shape)
    periodic = bs.IsPeriodic()
    seam = (not periodic
            and bs.StartPoint().Distance(bs.EndPoint()) < 1e-9)

    def _blend(p, a, b):
        return gp_Pnt(p.X() + ((a.X() + b.X()) / 2 - p.X()) * strength,
                      p.Y() + ((a.Y() + b.Y()) / 2 - p.Y()) * strength,
                      p.Z() + ((a.Z() + b.Z()) / 2 - p.Z()) * strength)

    for _ in range(max(1, int(iterations))):
        poles = [bs.Pole(i) for i in range(1, n + 1)]
        if periodic:
            for i in range(n):
                bs.SetPole(i + 1, _blend(poles[i], poles[(i - 1) % n],
                                         poles[(i + 1) % n]))
        else:
            for i in range(1, n - 1):
                bs.SetPole(i + 1, _blend(poles[i], poles[i - 1],
                                         poles[i + 1]))
            if seam:
                # coincident end poles move together across the seam
                p = _blend(poles[0], poles[n - 2], poles[1])
                bs.SetPole(1, p)
                bs.SetPole(n, p)
    return BRepBuilderAPI_MakeEdge(bs).Edge()


def _wire_points(shape) -> tuple[list[Point], bool]:
    """Ordered vertex points of a wire of straight segments, plus closed?"""
    from OCP.BRepTools import BRepTools_WireExplorer
    wire = occ.to_wire(shape)
    pts = []
    exp = BRepTools_WireExplorer(wire)
    last_edge = None
    while exp.More():
        edge = exp.Current()
        if not _is_straight(edge):
            raise GeometryError("Only straight-segment polylines supported "
                                "here (explode curves first)")
        pts.append(pnt_tuple(occ.point_of_vertex(exp.CurrentVertex())))
        last_edge = edge
        exp.Next()
    if last_edge is None:
        raise GeometryError("Empty wire")
    closed = wire.Closed()
    if not closed:
        ad = occ.edge_adaptor(last_edge)
        p_end = ad.Value(ad.LastParameter())
        end = (p_end.X(), p_end.Y(), p_end.Z())
        if _d3(end, pts[-1]) < 1e-9:   # reversed final edge
            p_end = ad.Value(ad.FirstParameter())
            end = (p_end.X(), p_end.Y(), p_end.Z())
        pts.append(end)
    return pts, closed


def _d3(a: Point, b: Point) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def _map_points(shape, fn, verb: str = "This operation"):
    """New shape with every control point / vertex passed through fn."""
    kind = shape_kind(shape)
    if kind == "point":
        return make_point(fn(point_coords(shape)))
    if kind == "curve":
        if shape.ShapeType() == occ.WIRE:
            if all(map(_is_straight, edges_of(shape))):
                pts, closed = _wire_points(shape)
                return make_polyline([fn(p) for p in pts], closed=closed)
            splines = []
            for _edge, bs in _wire_runs(shape):
                poles = [fn(pnt_tuple(bs.Pole(i)))
                         for i in range(1, bs.NbPoles() + 1)]
                if all(_d3(p, poles[0]) < tight() for p in poles):
                    continue            # a segment pressed to a point
                for i, p in enumerate(poles, 1):
                    bs.SetPole(i, _pnt(p))
                splines.append(bs)
            if not splines:
                raise GeometryError(f"{verb} would leave nothing of this "
                                    "curve")
            return _curve_from_splines(splines)
        bs = _edge_bspline(shape)
        for i in range(1, bs.NbPoles() + 1):
            bs.SetPole(i, _pnt(fn(pnt_tuple(bs.Pole(i)))))
        return BRepBuilderAPI_MakeEdge(bs).Edge()
    if kind == "surface":
        bs, _ = _face_bspline_surface(shape)
        for i in range(1, bs.NbUPoles() + 1):
            for j in range(1, bs.NbVPoles() + 1):
                bs.SetPole(i, j, _pnt(fn(pnt_tuple(bs.Pole(i, j)))))
        mk = BRepBuilderAPI_MakeFace(bs, tol())
        if not mk.IsDone():
            raise GeometryError(f"{verb} failed on this surface")
        return mk.Face()
    raise GeometryError(f"{verb} does not support {kind}s")


def _set_circular_cap_points(shape, flist, elist, held_f, held_e, target, axes):
    """A full circular cap is translated along its axis, without changing
    its analytic boundary or the curved walls that meet it. Return None
    when the held parts need the corner-mapping path instead.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_CurveType, GeomAbs_SurfaceType

    if sum(axes) != 1:
        return None
    axis = axes.index(True)
    caps, covered_edges = {}, set()
    for index, face in enumerate(flist):
        try:
            normal = face_normal(face)
        except GeometryError:
            continue
        if abs(normal[axis]) < 1 - 1e-9:
            continue
        boundary = edges_of(face)
        if not boundary:
            continue
        for edge in boundary:
            curve = occ.edge_adaptor(edge)
            if (curve.GetType() != GeomAbs_CurveType.GeomAbs_Circle
                    or abs(curve.LastParameter() - curve.FirstParameter()
                           - 2 * math.pi) > 1e-9):
                break
        else:
            ring = {i for i, edge in enumerate(elist)
                    if any(edge.IsSame(e) for e in boundary)}
            if index in held_f or ring <= held_e:
                caps[index] = (normal, centroid(face))
                covered_edges.update(ring)
    if not caps or not held_f <= caps.keys() or not held_e <= covered_edges:
        return None
    offsets = {index: (float(target[axis]) - point[axis]) * normal[axis]
               for index, (normal, point) in caps.items()
               if abs(float(target[axis]) - point[axis]) >= tight()}
    if not offsets:
        return shape
    rim_edges = [elist[i] for i in covered_edges]
    for index, face in enumerate(flist):
        if index in caps or not any(
                edge.IsSame(rim) for edge in edges_of(face) for rim in rim_edges):
            continue
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_SurfaceType.GeomAbs_Cylinder:
            return None
        direction = pnt_tuple(surface.Cylinder().Axis().Direction())
        if abs(direction[axis]) < 1 - 1e-9:
            return None
    out = offset_faces(shape, offsets)
    # The offset kernel can return a closed shell for an annular cap.
    # Sewing its exact faces back into a solid keeps both circular loops.
    if shape_kind(out) != "solid":
        out = join_surfaces(faces_of(out))
    if (shape_kind(out) != "solid" or not is_valid(out)
            or abs(volume(out)) < tight() or free_boundaries(out)):
        raise GeometryError("SetPt would collapse or break the solid")
    if volume(out) < 0:
        out = out.Reversed()
    return out


def _trimmed_flat(face, within: float | None = None) -> bool:
    """Whether the part of a face inside its boundary lies in one plane,
    even when the surface it is cut from bends beyond that boundary."""
    import numpy as np
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.gp import gp_Pnt2d
    from OCP.TopAbs import TopAbs_State

    points = []
    for edge in edges_of(face):
        curve = occ.edge_adaptor(edge)
        t0, t1 = curve.FirstParameter(), curve.LastParameter()
        points += [pnt_tuple(curve.Value(t0 + (t1 - t0) * k / 8))
                   for k in range(9)]
    surf = BRepAdaptor_Surface(face)
    u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
    v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
    for i in range(1, 8):
        for j in range(1, 8):
            uv = gp_Pnt2d(u0 + (u1 - u0) * i / 8, v0 + (v1 - v0) * j / 8)
            if (BRepClass_FaceClassifier(face, uv, tol()).State()
                    == TopAbs_State.TopAbs_IN):
                points.append(pnt_tuple(surf.Value(uv.X(), uv.Y())))
    pts = np.asarray(points, float)
    if len(pts) < 3:
        return False
    centered = pts - pts.mean(axis=0)
    normal = np.linalg.svd(centered)[2][-1]
    return float(np.max(np.abs(centered @ normal))) <= (within or tol())


def _is_straight(edge) -> bool:
    """A line, or a spline (as Rhino files carry them) that runs straight."""
    from OCP.GeomAbs import GeomAbs_CurveType
    curve = occ.edge_adaptor(edge)
    if curve.GetType() == GeomAbs_CurveType.GeomAbs_Line:
        return True
    if curve.GetType() not in (GeomAbs_CurveType.GeomAbs_BSplineCurve,
                               GeomAbs_CurveType.GeomAbs_BezierCurve):
        return False
    t0, t1 = curve.FirstParameter(), curve.LastParameter()
    a, b = pnt_tuple(curve.Value(t0)), pnt_tuple(curve.Value(t1))
    span = math.dist(a, b)
    if span < tight():
        return False
    for k in range(1, 8):
        p = pnt_tuple(curve.Value(t0 + (t1 - t0) * k / 8))
        along = sum((pi - ai) * (bi - ai) for pi, ai, bi in zip(p, a, b)) / span
        foot = tuple(ai + (bi - ai) * along / span for ai, bi in zip(a, b))
        if math.dist(p, foot) > tol():
            return False
    return True


class _CurvedParts(GeometryError):
    """The exact SetPt rebuild cannot take these parts; the freeform one may."""


def set_part_points(shape, faces, edges, target: Point,
                    axes: tuple[bool, bool, bool] = (False, False, True),
                    vertices=()):
    """Set the chosen coordinates of held faces, edges and corners,
    exactly where the faces are planar and through their control points
    where they are curved."""
    if isinstance(shape, TopoDS_Shape) and shape.ShapeType() == occ.COMPOUND:
        # bodies beside each other that a common level makes one
        level = _levelled_column(shape, faces, edges, vertices, target, axes)
        if level is not None:
            return level
    split = _each_body(shape, faces, edges, vertices,
                       lambda c, f, e, v: set_part_points(c, f, e, target, axes,
                                                          vertices=v))
    if split is not None:
        return split
    refused = None
    if not vertices:
        try:
            return _set_part_points_exact(shape, faces, edges, target, axes)
        except _CurvedParts:
            pass
        except GeometryError as exc:
            refused = exc
    if not any(axes):
        raise GeometryError("Pick at least one axis to set")
    level = _levelled_column(shape, faces, edges, vertices, target, axes)
    if level is not None:
        return level
    if refused is not None:
        raise refused
    return deform_parts(shape, faces, edges, vertices,
                        setting_matrix(target, axes))


# The last column _levelled_column pulled up: a preview asks again at every
# cursor position.
_COLUMNS: list = []


def _levelled_column(shape, faces, edges, vertices, target, axes):
    """A solid with straight sides whose whole end, made of several faces,
    is held and set to one level, or None for anything else.

    Steps between the faces of the end vanish in it, which no moving of
    corners can do, so the other end is swept past the level and cut off
    there.
    """
    import numpy as np
    if shape_kind(shape) != "solid" or sum(map(bool, axes)) != 1:
        return None
    axis = np.array([1.0 if on else 0.0 for on in axes])
    flist, elist = faces_of(shape), edges_of(shape)
    held = [flist[int(i)] for i in faces] + [elist[int(i)] for i in edges]
    if not held:
        return None
    moving = {hash(v) for sub in held for v in _corners_of(sub)}
    corners = vertices_of(shape)
    moving |= {hash(corners[int(i)]) for i in vertices}
    whole = {hash(s) for s in held}
    end, rest = [], []
    for face in flist:
        side = _sweep_side(face, axis)
        if side != 0:
            own = (hash(face) in whole
                   or all(hash(e) in whole for e in edges_of(face)))
            (end if own else rest).append((face, side))
    # at a step the two ends may share a corner, but nothing else of the
    # other one is held
    ours = {hash(v) for f, _side in end for v in _corners_of(f)}
    if any(hash(v) in moving - ours for f, _side in rest
           for v in _corners_of(f)):
        return None
    ways = {side for _f, side in end}
    if len(end) < 2 or len(ways) != 1 \
            or {side for _f, side in rest} != {-side for side in ways}:
        return None
    way = axis * ways.pop()
    at = np.where(axis > 0, np.asarray(target, float),
                  np.asarray(bbox(shape)[0], float))
    base = make_compound([f for f, _side in rest])
    if _reach(base, at, way) > -tol():
        raise GeometryError("SetPt would push this end through the other")

    height = _reach(base, at, -way)          # down to the far side of it
    entry = next((c for c in _COLUMNS if c[0].IsSame(shape)
                  and np.allclose(c[1], way) and c[2] > height + tol()), None)
    if entry is None:
        lo, hi = (np.asarray(c, float) for c in bbox(shape))
        length = 2.0 * max(height, float((hi - lo) @ axis))
        try:
            pieces = joined_pieces(join_surfaces([f for f, _side in rest]))
            parts = [extrude(p, tuple(way.tolist()), length) for p in pieces]
            column = parts[0] if len(parts) == 1 else None
            if column is None:
                # sooner than the kernel's own union where that struggles
                try:
                    column = _touching_union(
                        parts, sum(map(_rough_volume, parts)))
                except Exception:                          # noqa: BLE001
                    column = None
            entry = (shape, way, length, column or union_all(parts))
        except GeometryError:
            return None
        _COLUMNS[:] = [entry]
    _shape, _way, length, column = entry
    lo, hi = (np.asarray(c, float) for c in bbox(column))
    pad = 0.1 * float(np.linalg.norm(hi - lo)) + 1.0
    lo, hi = lo - pad, hi + pad
    i = int(np.argmax(axis))
    (lo if way[i] > 0 else hi)[i] = at[i]
    out = unwrap_compound(merge_coplanar_faces(boolean_difference(
        column, make_box(tuple(lo.tolist()), *(hi - lo).tolist()))))
    # the level end is as large as the column is across, or a piece is lost
    flat = sum(surface_area(f) for f in faces_of(out)
               if _sweep_side(f, way) == 1
               and abs(float((np.asarray(centroid(f)) - at) @ way)) <= tol())
    if (shape_kind(out) != "solid" or not is_valid(out)
            or not math.isclose(flat, volume(column) / length,
                                rel_tol=1e-4)):
        raise GeometryError("SetPt would collapse or break the solid")
    return out


def setting_matrix(target: Point, axes):
    """The affine map, as a 3x4 matrix, that SetPt is: the chosen
    coordinates replaced by the target's, the others kept."""
    import numpy as np
    m = np.zeros((3, 4))
    for i, on in enumerate(axes):
        if on:
            m[i, 3] = float(target[i])
        else:
            m[i, i] = 1.0
    return m


def affine_of(fn, near: Point = (0.0, 0.0, 0.0)):
    """The affine map a shape transform `fn` makes, as a 3x4 matrix, read
    off what it does to four points around `near` (taken near the work, so
    a map far from the origin keeps its digits)."""
    import numpy as np
    base = np.asarray(near, float)
    probes = [tuple(base)] + [tuple(base + np.eye(3)[i]) for i in range(3)]
    moved = np.asarray(transform_points(probes, fn), float)
    linear = _cleaned_similarity(
        np.column_stack([moved[i + 1] - moved[0] for i in range(3)]))
    return np.column_stack((linear, moved[0] - linear @ base))


def _cleaned_similarity(linear):
    """`linear` as the exact rotation times scale it stands for, when it is
    one but for rounding. Read off points millions of units out it is
    askew by a billionth, the kernel straightens that on its own, and a
    mesh turned by the askew one lands millimetres from its solid."""
    import numpy as np
    u, s, vt = np.linalg.svd(linear)
    if s[0] <= 0 or s[0] - s[2] > 1e-7 * s[0]:
        return linear
    scale = float(s.mean())
    if abs(scale - 1.0) < 1e-9:
        scale = 1.0
    return scale * (u @ vt)


def applied_matrix(matrix):
    """The 4x4 the kernel applies when `mover(matrix)` moves a shape, so
    a mesh carried along goes exactly where its shape goes."""
    import numpy as np
    m = np.asarray(matrix, float)
    found = _similarity_of(m)
    if found is None:
        return m
    return np.array(_transform_matrix(found[0]), float)


# What a held-parts SetPt needs that does not depend on the target, kept
# for the last few shapes: a preview asks again at every cursor position.
_FREEFORM_PLANS: list = []


def _freeform_plan(shape, faces, edges, vertices=()):
    """Everything about a held-parts deformation that the map does not
    change."""
    key = (hash(shape), tuple(sorted(int(i) for i in faces)),
           tuple(sorted(int(i) for i in edges)),
           tuple(sorted(int(i) for i in vertices)))
    for entry in _FREEFORM_PLANS:
        if (entry["key"] == key and entry["shape"].IsSame(shape)
                and entry["shape"].Orientation() == shape.Orientation()):
            return entry
    entry = _make_freeform_plan(shape, faces, edges, vertices)
    entry["key"] = key
    entry["shape"] = shape
    _FREEFORM_PLANS.insert(0, entry)
    del _FREEFORM_PLANS[3:]
    return entry


def _corners_of(sub) -> list:
    out = []
    exp = TopExp_Explorer(sub, occ.VERTEX)
    while exp.More():
        out.append(exp.Current())
        exp.Next()
    return out


def _pointlike(edge) -> bool:
    """Whether an edge is only a surface's side shrunk to a point: it has
    no curve in space, just its one corner."""
    from OCP.BRep import BRep_Tool
    return BRep_Tool.Degenerated_s(occ.to_edge(edge))


def _setpt_reach(shape, faces, edges, vertices=()):
    """Which corners a held-parts transform moves, how a point between
    moving and fixed boundaries follows them, and whether evenly.

    How is a function giving, for (N, 3) points, the share of the move each
    takes and the place whose move that is. Where one even slope runs from
    the fixed boundaries to the moving ones, as from one end of a beam or
    an arch to the other, the share is that slope and the place is across
    on the moving end, so what lies between is truly stretched. Elsewhere
    it is the share a point lies nearer the moving boundary than the fixed
    one, of its own move."""
    import numpy as np
    from OCP.BRep import BRep_Tool
    flist, elist = faces_of(shape), edges_of(shape)
    corners_all = vertices_of(shape)
    if any(not 0 <= int(i) < len(flist) for i in faces):
        raise GeometryError("Face index out of range")
    if any(not 0 <= int(i) < len(elist) for i in edges):
        raise GeometryError("Edge index out of range")
    if any(not 0 <= int(i) < len(corners_all) for i in vertices):
        raise GeometryError("Point index out of range")
    moving = {hash(corners_all[int(i)]) for i in vertices}
    for sub in ([flist[int(i)] for i in faces]
                + [elist[int(i)] for i in edges]):
        moving.update(hash(v) for v in _corners_of(sub))
    moving_pts, fixed_pts = [], []
    moving_runs, fixed_runs = [], []        # from one point to the next
    for edge in elist:
        corners = _corners_of(edge)
        ends = {hash(v) for v in corners}
        if not _pointlike(edge) and (ends <= moving or not ends & moving):
            curve = occ.edge_adaptor(edge)
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            along = [pnt_tuple(curve.Value(t0 + (t1 - t0) * k / 24))
                     for k in range(25)]
            (moving_pts if ends <= moving else fixed_pts).extend(along)
            (moving_runs if ends <= moving else fixed_runs).extend(
                zip(along, along[1:]))
        for v in corners:
            at = pnt_tuple(BRep_Tool.Pnt_s(occ.to_vertex(v)))
            (moving_pts if hash(v) in moving else fixed_pts).append(at)
            (moving_runs if hash(v) in moving else fixed_runs).append((at, at))
    mov = np.asarray(moving_pts, float)
    fix = np.asarray(fixed_pts, float) if fixed_pts else None

    moving_runs = np.asarray(moving_runs, float).reshape(-1, 2, 3)
    fixed_runs = np.asarray(fixed_runs, float).reshape(-1, 2, 3)

    def _nearest(points, runs):
        best = np.full(len(points), np.inf)
        for start in range(0, len(runs), 512):
            a = runs[start:start + 512, 0]
            run = runs[start:start + 512, 1] - a
            off = points[:, None, :] - a[None, :, :]
            length = np.einsum("jk,jk->j", run, run)
            share = np.clip(np.einsum("ijk,jk->ij", off, run)
                            / np.where(length > 0, length, 1.0), 0.0, 1.0)
            d = np.linalg.norm(off - share[:, :, None] * run, axis=2)
            best = np.minimum(best, d.min(axis=1))
        return best

    slope = None
    if fix is not None and len(mov):
        ends = np.vstack([mov, fix])
        middle = ends.mean(axis=0)
        wanted = np.concatenate([np.ones(len(mov)), np.zeros(len(fix))])
        system = np.column_stack([ends - middle, np.ones(len(ends))])
        found = np.linalg.lstsq(system, wanted, rcond=1e-9)[0]
        rise = float(np.linalg.norm(found[:3]))
        if rise > 0 and (np.abs(system @ found - wanted).max()
                         <= tol() / 10 * rise):
            slope = found

    def shares_at(points):
        points = np.asarray(points, float).reshape(-1, 3)
        if fix is None or not len(points):
            return np.ones(len(points)), points
        dm, df = _nearest(points, moving_runs), _nearest(points, fixed_runs)
        if slope is not None:
            out = (points - middle) @ slope[:3] + slope[3]
            out[df < tight()] = 0.0
            out[dm < tight()] = 1.0
            across = slope[:3] / float(slope[:3] @ slope[:3])
            return out, points + (1.0 - out)[:, None] * across
        total = dm + df
        out = np.ones(len(points))
        apart = total >= tight()
        out[apart] = df[apart] / total[apart]
        return out, points

    return moving, shares_at, slope is not None


def setpt_moving_corners(shape, faces, edges, vertices=()):
    """The corners a held-parts transform moves, as an (N, 3) array."""
    import numpy as np
    from OCP.BRep import BRep_Tool
    moving, _shares, _even = _setpt_reach(shape, faces, edges, vertices)
    seen, out = set(), []
    for edge in edges_of(shape):
        for v in _corners_of(edge):
            if hash(v) in moving and hash(v) not in seen:
                seen.add(hash(v))
                out.append(pnt_tuple(BRep_Tool.Pnt_s(occ.to_vertex(v))))
    return np.asarray(out, float).reshape(-1, 3)


def setpt_edge_shares(shape, faces, edges, points, point_edges,
                      vertices=()):
    """For a SetPt draft drawn as edges alone: how far each point of the
    edge polylines follows the target, 1 on edges whose corners all move,
    0 on edges none of whose corners do, and in between where a moving
    corner pulls an edge from a fixed one; and the place whose move each
    takes that share of. `points` is (..., 3) and `point_edges` gives each
    point's edge index."""
    import numpy as np
    moving, shares_at, _even = _setpt_reach(shape, faces, edges, vertices)
    points = np.asarray(points, float)
    flat = points.reshape(-1, 3)
    owner = np.asarray(point_edges).reshape(-1)
    out, places = np.zeros(len(flat)), flat.copy()
    for index, edge in enumerate(edges_of(shape)):
        ends = {hash(v) for v in _corners_of(edge)}
        if not ends & moving:
            continue
        mask = owner == index
        if ends <= moving:
            out[mask] = 1.0
        elif mask.any():
            out[mask], places[mask] = shares_at(flat[mask])
    return out.reshape(points.shape[:-1]), places.reshape(points.shape)


def _make_freeform_plan(shape, faces, edges, vertices=()):
    from functools import cache, partial

    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.GeomAbs import GeomAbs_CurveType
    from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS_Vertex

    forward_of = TopAbs_Orientation.TopAbs_FORWARD
    flist = faces_of(shape)
    nedges = edges_of(shape)
    held_f = {int(i) for i in faces}

    def _vertices(sub):
        out = []
        exp = TopExp_Explorer(sub, occ.VERTEX)
        while exp.More():
            out.append(exp.Current())
            exp.Next()
        return out

    moving, shares_at, even = _setpt_reach(shape, faces, edges, vertices)

    def _follows(pole, on, full):
        """The share a control point takes of a move, and of which place's;
        `on` is where on its curve or surface it has most say."""
        if full:
            return 1.0, pnt_tuple(pole)
        if even:
            share, place = shares_at([pnt_tuple(pole)])
            return float(share[0]), tuple(place[0].tolist())
        return float(shares_at([pnt_tuple(on)])[0][0]), pnt_tuple(pole)

    def _greville(seq, degree, count):
        knots = [seq.Value(i) for i in range(seq.Lower(), seq.Upper() + 1)]
        return [sum(knots[i + 1:i + degree + 1]) / degree if degree
                else knots[i] for i in range(count)]

    def _pole_shares(bs, full):
        us = _greville(bs.UKnotSequence(), bs.UDegree(), bs.NbUPoles())
        vs = _greville(bs.VKnotSequence(), bs.VDegree(), bs.NbVPoles())
        return {(i, j): _follows(bs.Pole(i, j),
                                 bs.Value(us[i - 1], vs[j - 1]), full)
                for i in range(1, bs.NbUPoles() + 1)
                for j in range(1, bs.NbVPoles() + 1)}

    def _kinked(bs, loops):
        """`bs` free to fold along a line through each corner, for a move
        that puts a kink in a side, and the shares of its poles."""
        folding = _foldable(bs, [[corners[v][1] for _e, _o, v in loop]
                                 for loop in loops])
        return folding, _pole_shares(folding, False)

    corners = {}
    for edge in nedges:
        for v in _vertices(edge):
            if hash(v) not in corners:
                corners[hash(v)] = (
                    hash(v) in moving,
                    pnt_tuple(BRep_Tool.Pnt_s(occ.to_vertex(v))),
                    occ.to_vertex(v.Oriented(forward_of)))

    # A side shrunk to a point stays out of the rebuild: a plane has no use
    # for it, and ShapeFix puts it back on a surface that does.
    edge_plans = {}
    for edge in nedges:
        if _pointlike(edge):
            continue
        ends = {hash(v) for v in _vertices(edge)}
        if not ends & moving:
            edge_plans[hash(edge)] = {"keep": edge}
            continue
        span = occ.edge_adaptor(edge)
        bs = _bspline_of_edge(edge)
        if span.GetType() == GeomAbs_CurveType.GeomAbs_BSplineCurve:
            first, last = span.FirstParameter(), span.LastParameter()
            if (first > bs.FirstParameter() + 1e-12
                    or last < bs.LastParameter() - 1e-12):
                # an edge on part of its curve: cut the curve to it so
                # the edge's ends are poles and move exactly
                bs.Segment(first, last)
        full = ends <= moving
        at = _greville(bs.KnotSequence(), bs.Degree(), bs.NbPoles())
        start, end = TopoDS_Vertex(), TopoDS_Vertex()
        TopExp.Vertices_s(occ.to_edge(edge.Oriented(forward_of)), start, end)
        edge_plans[hash(edge)] = {
            "curve": bs,
            "first": bs.FirstParameter(), "last": bs.LastParameter(),
            "shares": [_follows(bs.Pole(i), bs.Value(t), full)
                       for i, t in enumerate(at, start=1)],
            "start": hash(start), "end": hash(end),
            "old": edge,
        }

    face_plans = []
    for index, face in enumerate(flist):
        if not {hash(v) for v in _vertices(face)} & moving:
            face_plans.append({"keep": face})
            continue
        forward = occ.to_face(face.Oriented(forward_of))
        if BRep_Tool.Surface_s(forward) is None:
            raise GeometryError("Reshaping needs faces with surfaces")
        bs, _ = _face_bspline_surface(forward)
        full = index in held_f
        shares = _pole_shares(bs, full)
        outer = BRepTools.OuterWire_s(forward)
        wires = [outer]
        exp = TopExp_Explorer(forward, occ.WIRE)
        while exp.More():
            wire = occ.to_wire(exp.Current())
            if not wire.IsSame(outer):
                wires.append(wire)
            exp.Next()
        loops = []
        for wire in wires:
            loop = []
            walk = BRepTools_WireExplorer(wire, forward)
            while walk.More():
                current = walk.Current()
                if not _pointlike(current):
                    loop.append((hash(current.Oriented(forward_of)),
                                 current.Orientation(),
                                 hash(walk.CurrentVertex())))
                walk.Next()
            loops.append(loop)
        own = {kind: ShapeAnalysis_ShapeTolerance().Tolerance(face, 1, kind)
               for kind in (occ.FACE, occ.EDGE, occ.VERTEX)}
        flat = (flat_normal(face) is not None
                or _trimmed_flat(face, max(tol(), own[occ.EDGE])))
        # modelled flat but a little off, as imported faces often are
        nearly = flat or (not full and _trimmed_flat(face, tol() * 20))
        try:
            was = face_point_normal(face)[1]
        except GeometryError:
            was = None
        frame = None
        if nearly:
            ring = np.asarray([corners[v][1] for loop in loops
                               for _e, _o, v in loop], float)
            if len(ring) >= 3:
                axes_ = np.linalg.svd(ring - ring.mean(axis=0))[2]
                frame = (ring.mean(axis=0), axes_[0], axes_[1])
        face_plans.append({
            "frame": frame,
            "index": index, "face": face, "forward": forward, "full": full,
            "surface": bs, "shares": shares, "loops": loops, "own": own,
            "flat": flat, "nearly": nearly, "was": was,
            "kinked": cache(partial(_kinked, bs, loops)),
            "bent": None if full else _bent_plan(
                forward, nearly, edge_plans),
            "triangles": (_triangle_plan(forward, loops, corners)
                          if not full and nearly else None),
        })
    return {"edges": edge_plans, "faces": face_plans, "corners": corners,
            "kind": shape_kind(shape)}


def _foldable(surface, loops):
    """`surface` unchanged, with a line it may fold along wherever a corner
    of `loops` sits partway along a side."""
    import numpy as np
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface
    out = surface.Copy()
    on_surface = ShapeAnalysis_Surface(surface)
    u0, u1, v0, v1 = surface.Bounds()
    low, size = np.array([u0, v0]), np.array([u1 - u0, v1 - v0])
    folds = ([], [])
    for loop in loops:
        at = np.array([(uv.X(), uv.Y()) for uv in (
            on_surface.ValueOfUV(_pnt(tuple(p)), tol()) for p in loop)])
        at = (at - low) / size
        for before, here, after in zip(np.roll(at, 1, axis=0), at,
                                       np.roll(at, -1, axis=0)):
            for k in (0, 1):
                if (abs(before[1 - k] - here[1 - k]) < 0.01
                        and abs(after[1 - k] - here[1 - k]) < 0.01
                        and (before[k] - here[k]) * (after[k] - here[k]) < 0):
                    folds[k].append(here[k])
    for k, insert, degree in ((0, out.InsertUKnot, out.UDegree()),
                              (1, out.InsertVKnot, out.VDegree())):
        last = 0.0
        for value in sorted(folds[k]):
            if last + 0.001 < value < 0.999:
                insert(float(low[k] + value * size[k]), degree,
                       float(size[k]) * 1e-6)
                last = value
    return out


def _smooth_pieces(face) -> list:
    """A face that folds along lines as faces smooth in themselves."""
    from OCP.BRepLib import BRepLib
    from OCP.GeomAbs import GeomAbs_Shape
    from OCP.ShapeUpgrade import ShapeUpgrade_ShapeDivideContinuity
    divide = ShapeUpgrade_ShapeDivideContinuity(face)
    divide.SetTolerance(tight())
    divide.SetSurfaceCriterion(GeomAbs_Shape.GeomAbs_C1)
    divide.Perform()
    pieces = faces_of(divide.Result()) or [face]
    for piece in pieces:
        BRepLib.SameParameter_s(piece, tight(), True)
    return pieces


def _tps_kernel(r):
    import numpy as np
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(r > 0, r * r * np.log(r), 0.0)


_BENT_GRID = 32
_BENT_STEPS = 40


def _bent_plan(near, flat, edge_plans):
    """The fixed half of spreading a boundary's displacement across a face:
    where the boundary is sampled, the face's base grid, and the linear map
    from boundary shifts to grid shifts (a thin-plate spline)."""
    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface
    from OCP.TopAbs import TopAbs_Orientation

    forward_of = TopAbs_Orientation.TopAbs_FORWARD
    keys, before = [], []
    walk = TopExp_Explorer(near, occ.EDGE)
    while walk.More():
        edge = occ.to_edge(walk.Current())
        if _pointlike(edge):
            walk.Next()
            continue
        keys.append(hash(edge.Oriented(forward_of)))
        curve = occ.edge_adaptor(edge)
        t0, t1 = curve.FirstParameter(), curve.LastParameter()
        before += [pnt_tuple(curve.Value(t0 + (t1 - t0) * k / _BENT_STEPS))
                   for k in range(_BENT_STEPS + 1)]
        walk.Next()
    old_pts = np.asarray(before, float)
    if flat:
        origin = old_pts.mean(axis=0)
        frame = np.linalg.svd(old_pts - origin)[2]
        e1, e2 = frame[0], frame[1]
        xy = np.column_stack(((old_pts - origin) @ e1, (old_pts - origin) @ e2))
        low = xy.min(axis=0)
        span = np.maximum(xy.max(axis=0) - low, tight())

        def _base(q):
            x, y = low + q * span
            return origin + x * e1 + y * e2
    else:
        old_surface = BRep_Tool.Surface_s(near)
        on_surface = ShapeAnalysis_Surface(old_surface)
        xy = np.asarray([(lambda uv: (uv.X(), uv.Y()))(
            on_surface.ValueOfUV(_pnt(tuple(p)), tol())) for p in old_pts])
        u0, u1, v0, v1 = BRepTools.UVBounds_s(near)
        low = np.array([u0, v0])
        span = np.maximum(np.array([u1 - u0, v1 - v0]), tight())

        def _base(q):
            u, v = low + q * span
            return np.asarray(pnt_tuple(old_surface.Value(u, v)))
    uv = (xy - low) / span
    keep = np.unique(np.round(uv, 9), axis=0, return_index=True)[1]
    uv = uv[keep]
    n = len(uv)
    system = np.zeros((n + 3, n + 3))
    system[:n, :n] = _tps_kernel(
        np.linalg.norm(uv[:, None, :] - uv[None, :, :], axis=2))
    system[:n, n] = 1.0
    system[:n, n + 1:] = uv
    system[n, :n] = 1.0
    system[n + 1:, :n] = uv.T
    solve = np.linalg.pinv(system)[:, :n]
    steps = np.linspace(-0.02, 1.02, _BENT_GRID)
    grid_q = np.array([(a, b) for a in steps for b in steps])
    rows = np.hstack((
        _tps_kernel(np.linalg.norm(grid_q[:, None, :] - uv[None, :, :], axis=2)),
        np.ones((len(grid_q), 1)), grid_q))
    return {"keys": keys, "keep": keep, "old": old_pts,
            "map": rows @ solve,
            "base": np.asarray([_base(q) for q in grid_q], float)}


def _triangle_plan(near, loops, corners):
    """Ear-clipped triangles of a flat, straight-edged single-loop face, by
    corner, laid out on the face as it was."""
    import numpy as np
    if len(loops) != 1 or not all(_is_straight(e) for e in edges_of(near)):
        return None
    order_keys = [vertex for _edge, _o, vertex in loops[0]]
    if len(order_keys) < 4:
        return None
    a = np.asarray([corners[k][1] for k in order_keys], float)
    frame = np.linalg.svd(a - a.mean(axis=0))[2]
    xy = np.column_stack(((a - a.mean(axis=0)) @ frame[0],
                          (a - a.mean(axis=0)) @ frame[1]))
    x, y = xy[:, 0], xy[:, 1]
    order = list(range(len(xy)))
    if float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y)) < 0:
        order.reverse()

    def _cross(o, p, q):
        return ((xy[p][0] - xy[o][0]) * (xy[q][1] - xy[o][1])
                - (xy[p][1] - xy[o][1]) * (xy[q][0] - xy[o][0]))

    tris = []
    while len(order) > 3:
        for k in range(len(order)):
            o, p, q = order[k - 1], order[k], order[(k + 1) % len(order)]
            if _cross(o, p, q) <= 0:
                continue
            if any(_cross(o, p, r) >= 0 and _cross(p, q, r) >= 0
                   and _cross(q, o, r) >= 0
                   for r in order if r not in (o, p, q)):
                continue
            tris.append((o, p, q))
            order.pop(k)
            break
        else:
            return None
    tris.append(tuple(order))
    return [tuple(order_keys[i] for i in tri) for tri in tris]


def _folds(step, new_edges) -> bool:
    """Whether a flat face's new boundary, seen in the face's old plane,
    crosses itself: the face would fold over, and no rebuild is worth
    attempting (a repair can search for seconds before giving up)."""
    import numpy as np
    from OCP.TopAbs import TopAbs_Orientation
    origin, e1, e2 = step["frame"]
    segments = []
    for loop in step["loops"]:
        ring = []
        for key, orientation, _vertex in loop:
            curve = occ.edge_adaptor(new_edges[key])
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            pts = [pnt_tuple(curve.Value(t0 + (t1 - t0) * k / 4))
                   for k in range(4)]
            if orientation == TopAbs_Orientation.TopAbs_REVERSED:
                pts = [pnt_tuple(curve.Value(t1 - (t1 - t0) * k / 4))
                       for k in range(4)]
            ring += pts
        flat = [((np.asarray(p) - origin) @ e1, (np.asarray(p) - origin) @ e2)
                for p in ring]
        segments += [(flat[i], flat[(i + 1) % len(flat)])
                     for i in range(len(flat))]

    def _side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    eps = tight()
    for i, (a, b) in enumerate(segments):
        for c, d in segments[i + 2:]:
            if (c is b or d is a or
                    (abs(c[0] - b[0]) < eps and abs(c[1] - b[1]) < eps) or
                    (abs(d[0] - a[0]) < eps and abs(d[1] - a[1]) < eps)):
                continue
            if (_side(a, b, c) * _side(a, b, d) < -eps * eps
                    and _side(c, d, a) * _side(c, d, b) < -eps * eps):
                return True
    return False


def deform_parts(shape, faces, edges, vertices, matrix):
    """Put held faces, edges and corners of a surface or solid through an
    affine map (a 3x4 matrix), the rest of it following.

    A held face has every control point mapped, which is exact since the
    map is affine, so a curved face is carried as well as a flat one. A
    neighbour meeting both moving and fixed boundaries is stretched between
    them, each control point following as _setpt_reach says. Where that
    cannot meet the new boundary, the boundary's displacement is spread
    smoothly across the face, and a flat straight-edged face can fall back
    to planar triangles. Works the same however far from the origin.
    """
    split = _each_body(shape, faces, edges, vertices,
                       lambda c, f, e, v: deform_parts(c, f, e, v, matrix))
    if split is not None:
        return split
    import numpy as np
    kind = shape_kind(shape)
    if kind not in ("solid", "surface"):
        raise GeometryError("Only parts of surfaces and solids can be reshaped")
    if not len(faces) and not len(edges) and not len(vertices):
        raise GeometryError("Nothing held to reshape")
    matrix = np.asarray(matrix, float).reshape(3, 4)
    # Each face and edge is copied on its own: converting the whole shape
    # can leave a face without a surface, and the scene's shape must never
    # be changed in place, not even by a preview.
    plan = _freeform_plan(shape, faces, edges, vertices)
    # The click that accepts a preview asks for the same map again.
    asked = tuple(round(float(c), 12) for c in matrix.ravel())
    last = plan.get("last")
    if last is not None and last[0] == asked:
        if isinstance(last[1], GeometryError):
            raise last[1]
        return last[1]
    try:
        out = _apply_freeform_plan(plan, kind, matrix)
    except GeometryError as exc:
        plan["last"] = (asked, exc)
        raise
    plan["last"] = (asked, out)
    return out


def _apply_freeform_plan(plan, kind, matrix):
    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakeVertex, BRepBuilderAPI_MakeWire)
    from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
    from OCP.GeomAbs import GeomAbs_Shape
    from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
    from OCP.ShapeAnalysis import ShapeAnalysis_ShapeTolerance
    from OCP.ShapeFix import ShapeFix_Shape
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TopAbs import TopAbs_State

    linear, shift = matrix[:, :3], matrix[:, 3]

    def _set(p):
        return tuple(float(c) for c in linear @ np.asarray(p, float) + shift)

    def _moved(pole, follows):
        share, place = follows
        return _pnt(tuple(a + share * (c - b) for a, b, c in zip(
            pnt_tuple(pole), place, _set(place))))

    # Edges meet at shared corners, as in the original, so every wire stays
    # closed in either orientation of its face.
    corners = {}

    def _corner(key):
        if key not in corners:
            moving, point, vertex = plan["corners"][key]
            corners[key] = (BRepBuilderAPI_MakeVertex(_pnt(_set(point))).Vertex()
                            if moving else vertex)
        return corners[key]

    new_edges = {}
    for key, step in plan["edges"].items():
        if "keep" in step:
            new_edges[key] = step["keep"]
            continue
        bs = step["curve"].Copy()
        for i, share in enumerate(step["shares"], start=1):
            bs.SetPole(i, _moved(bs.Pole(i), share))
        spread = [pnt_tuple(bs.Pole(i)) for i in range(1, bs.NbPoles() + 1)]
        if max(math.dist(spread[0], p) for p in spread) < tight():
            raise GeometryError("This would collapse an edge")
        # imported edges stop a hair short of their corners, more than the
        # kernel lets a new edge do
        for key_, i in ((step["start"], 1), (step["end"], bs.NbPoles())):
            at = BRep_Tool.Pnt_s(_corner(key_))
            if tight() / 1000 < bs.Pole(i).Distance(at) <= tol():
                bs.SetPole(i, at)
        mk = BRepBuilderAPI_MakeEdge(bs, _corner(step["start"]),
                                     _corner(step["end"]),
                                     step["first"], step["last"])
        if not mk.IsDone():
            raise GeometryError("Could not rebuild an edge")
        if curve_length(mk.Edge()) < tight():
            raise GeometryError("This would collapse an edge")
        new_edges[key] = mk.Edge()

    def _made(mk, inner):
        if not mk.IsDone():
            return None
        for wire in inner:
            mk.Add(wire)
        if not mk.IsDone():
            return None
        fixer = ShapeFix_Shape(mk.Face())
        fixer.Perform()
        fixed = faces_of(fixer.Shape())
        return fixed[0] if len(fixed) == 1 else None

    def _bent(step, wires):
        bent = step["bent"]
        after = []
        for key in bent["keys"]:
            curve = occ.edge_adaptor(new_edges[key])
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            after += [pnt_tuple(curve.Value(t0 + (t1 - t0) * k / _BENT_STEPS))
                      for k in range(_BENT_STEPS + 1)]
        shifts = (np.asarray(after, float) - bent["old"])[bent["keep"]]
        points = bent["base"] + bent["map"] @ shifts
        grid = TColgp_Array2OfPnt(1, _BENT_GRID, 1, _BENT_GRID)
        for n, p in enumerate(points):
            grid.SetValue(n // _BENT_GRID + 1, n % _BENT_GRID + 1,
                          _pnt((float(p[0]), float(p[1]), float(p[2]))))
        surface = GeomAPI_PointsToBSplineSurface(
            grid, 3, 8, GeomAbs_Shape.GeomAbs_C2, tol() / 2).Surface()
        return _made(BRepBuilderAPI_MakeFace(surface, wires[0], True), wires[1:])

    def _triangles(step):
        # Last resort for a flat, straight-edged face pulled out of its
        # plane: planar triangles meet every new corner exactly.
        pieces = []
        for tri in step["triangles"] or ():
            points = [pnt_tuple(BRep_Tool.Pnt_s(_corner(k))) for k in tri]
            if np.linalg.norm(np.cross(np.subtract(points[1], points[0]),
                                       np.subtract(points[2], points[0]))) < tight():
                return None
            made = BRepBuilderAPI_MakeFace(occ.to_wire(
                make_polyline(points, closed=True)), True)
            if not made.IsDone():
                return None
            piece = made.Face()
            if step["was"] is not None and sum(
                    a * b for a, b in zip(face_normal(piece), step["was"])) < 0:
                piece = occ.to_face(piece.Reversed())
            pieces.append(piece)
        return pieces or None

    def _meets(face, within, allowed):
        return face is not None and is_valid(face) and all(
            ShapeAnalysis_ShapeTolerance().Tolerance(face, 1, kind_)
            <= 1.001 * max(within, most) for kind_, most in allowed.items())

    rebuilt = []
    for step in plan["faces"]:
        if "keep" in step:
            rebuilt.append(step["keep"])
            continue
        bs = step["surface"].Copy()
        for (i, j), share in step["shares"].items():
            bs.SetPole(i, j, _moved(bs.Pole(i, j), share))
        new_wires = []
        for loop in step["loops"]:
            mk = BRepBuilderAPI_MakeWire()
            for key, orientation, _vertex in loop:
                mk.Add(occ.to_edge(new_edges[key].Oriented(orientation)))
            if not mk.IsDone():
                raise GeometryError("Could not rebuild a boundary")
            new_wires.append(mk.Wire())
        full = step["full"]
        if step["frame"] is not None and _folds(step, new_edges):
            raise GeometryError("This would fold a face")

        # Every attempt works on its own copy of the boundary: a repair
        # loosens edge tolerances in place, which would spoil the next
        # attempt, the next face and the scene's own shape.
        def _copies():
            return [occ.to_wire(BRepBuilderAPI_Copy(w).Shape())
                    for w in new_wires]

        def _on_plane():
            wires = _copies()
            return _made(BRepBuilderAPI_MakeFace(wires[0], True), wires[1:])

        def _on_surface():
            wires = _copies()
            return _made(BRepBuilderAPI_MakeFace(bs, wires[0], True),
                         wires[1:])

        def _kinked():
            surface, shares = step["kinked"]()
            surface = surface.Copy()
            for (i, j), share in shares.items():
                surface.SetPole(i, j, _moved(surface.Pole(i, j), share))
            wires = _copies()
            return _made(BRepBuilderAPI_MakeFace(surface, wires[0], True),
                         wires[1:])

        # a rebuild that had to loosen the tolerance to close the face has
        # bent it out of shape; a twisting neighbour gets a little leeway
        exact, loose = tol(), tol() if full else tol() * 10
        builds = []
        if not full and step["flat"]:
            # a flat neighbour stays flat when its new boundary allows it,
            # and a plane always reaches the whole of that boundary
            builds.append((_on_plane, loose))
        if not full:
            # its own surface, stretched, where that meets the boundary: a
            # vault stays the vault it was, which the fitted one only nears
            builds.append((_on_surface, exact))
            builds.append((lambda: _bent(step, _copies()), loose))
        builds.append((_on_surface, loose))
        if not full:
            builds.append((_kinked, exact))
        # an imported corner may be loose by far more than its edges, which is
        # leave to pull those off the face only when nothing else works
        own = step["own"]
        tries = [(build, within, own) for build, within in builds]
        widest = max(own.values())
        if widest > 1.001 * max(tol(), own[occ.EDGE]):
            tries += [(build, within, dict.fromkeys(own, widest))
                      for build, within in builds]
        new_face = None
        for build, within, allowed in tries:
            try:
                made = build()
            except Exception:                      # noqa: BLE001
                continue
            if not _meets(made, within, allowed):
                continue
            if build is _kinked:
                smooth = _smooth_pieces(made)
                if not all(_meets(p, within, allowed) for p in smooth):
                    continue
            new_face = made
            break
        if new_face is None:
            pieces = _triangles(step) if not full and step["nearly"] else None
            if not pieces:
                raise GeometryError("Could not rebuild a face")
            rebuilt.extend(pieces)
            continue
        # a boundary running the wrong way round makes the face its outside
        if (BRepTopAdaptor_FClass2d(new_face, tight()).PerformInfinitePoint()
                == TopAbs_State.TopAbs_IN):
            new_face = occ.to_face(new_face.Reversed())
        if step["was"] is not None:
            try:
                now = face_point_normal(new_face)[1]
                if sum(a * b for a, b in zip(step["was"], now)) < 0:
                    new_face = occ.to_face(new_face.Reversed())
            except GeometryError:
                pass
        if build is not _kinked:
            rebuilt.append(new_face)
            continue
        turned = new_face.Orientation() != made.Orientation()
        rebuilt.extend(occ.to_face(p.Reversed()) if turned else p
                       for p in smooth)
    out = join_surfaces(rebuilt)
    if shape_kind(out) != kind or not is_valid(out):
        raise GeometryError(f"This would collapse or break the {kind}")
    if kind == "solid":
        size = _rough_volume(out)
        if abs(size) < tight() or free_boundaries(out):
            raise GeometryError("This would collapse or break the solid")
        if size < 0:
            out = out.Reversed()
    elif surface_area(out) < tight():
        raise GeometryError("This would collapse or break the surface")
    return out


def _set_part_points_exact(shape, faces, edges, target: Point,
                           axes: tuple[bool, bool, bool] = (False, False, True)):
    """Set the chosen coordinates of held faces and their boundaries.

    Shared corners are mapped once, including on their unheld neighbours.
    Planar boundaries are rebuilt from those corners; complete circular
    caps and untrimmed single-face NURBS surfaces retain their native
    geometry. A projection that collapses an edge, bends a planar face,
    or opens a solid is refused before the original shape is replaced.
    """
    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer

    kind = shape_kind(shape)
    if kind not in ("solid", "surface"):
        raise GeometryError("SetPt on held faces or edges needs a surface or solid")
    if not any(axes):
        raise GeometryError("Pick at least one axis to set")
    flist, elist = faces_of(shape), edges_of(shape)
    held_f, held_e = set(map(int, faces)), set(map(int, edges))
    if any(not (0 <= i < len(flist)) for i in held_f):
        raise GeometryError("Face index out of range")
    if any(not (0 <= i < len(elist)) for i in held_e):
        raise GeometryError("Edge index out of range")
    if not held_f and not held_e:
        raise GeometryError("Nothing held to set")

    if kind == "surface" and len(flist) == 1 and held_f == {0}:
        from OCP.Geom import Geom_BSplineSurface, Geom_BezierSurface
        face = flist[0]
        surface = BRep_Tool.Surface_s(face)
        if isinstance(surface, (Geom_BSplineSurface, Geom_BezierSurface)):
            wires = TopExp_Explorer(face, occ.WIRE)
            wires.Next()
            if not BRep_Tool.NaturalRestriction_s(face) or wires.More():
                raise _CurvedParts("SetPt on a curved face needs an untrimmed surface")
            out = set_points(shape, target, axes)
            if not is_valid(out) or surface_area(out) < tight():
                raise GeometryError("SetPt would collapse or break the surface")
            return out
    if kind == "solid":
        out = _set_circular_cap_points(
            shape, flist, elist, held_f, held_e, target, axes)
        if out is not None:
            return out

    moving = set()
    for sub in ([flist[i] for i in held_f] + [elist[i] for i in held_e]):
        exp = TopExp_Explorer(sub, occ.VERTEX)
        while exp.More():
            moving.add(hash(exp.Current()))
            exp.Next()

    rebuilt = []
    for face in flist:
        exp = TopExp_Explorer(face, occ.VERTEX)
        affected = False
        while exp.More():
            affected |= hash(exp.Current()) in moving
            exp.Next()
        if not affected:
            rebuilt.append(face)
            continue
        if flat_normal(face) is None and not _trimmed_flat(face):
            raise _CurvedParts("SetPt on these parts needs planar faces")
        normal = face_point_normal(face)[1]
        outer = BRepTools.OuterWire_s(face)
        wires = [outer]
        exp = TopExp_Explorer(face, occ.WIRE)
        while exp.More():
            wire = occ.to_wire(exp.Current())
            if not wire.IsSame(outer):
                wires.append(wire)
            exp.Next()
        loops = []
        for wire in wires:
            pts = []
            walk = BRepTools_WireExplorer(wire)
            while walk.More():
                if not _is_straight(walk.Current()):
                    raise _CurvedParts(
                        "SetPt on these parts needs straight face boundaries")
                vertex = walk.CurrentVertex()
                p = pnt_tuple(BRep_Tool.Pnt_s(vertex))
                if hash(vertex) in moving:
                    p = tuple(float(t) if on else c
                              for c, t, on in zip(p, target, axes))
                pts.append(p)
                walk.Next()
            if len(pts) < 3:
                raise GeometryError("SetPt would collapse a face")
            if any(math.dist(a, b) < tight()
                   for a, b in zip(pts, pts[1:] + pts[:1])):
                raise GeometryError("SetPt would collapse an edge")
            loops.append(pts)
        points = np.asarray([p for loop in loops for p in loop], float)
        _, sv, _ = np.linalg.svd(points - points.mean(axis=0))
        if sv[1] < tight():
            raise GeometryError("SetPt would collapse a face")
        if sv[-1] > tol() * 10:
            raise _CurvedParts("SetPt would bend a face beside the held parts")
        mk = BRepBuilderAPI_MakeFace(
            occ.to_wire(make_polyline(loops[0], closed=True)), True)
        for loop in loops[1:]:
            mk.Add(occ.to_wire(make_polyline(loop, closed=True)))
        if not mk.IsDone():
            raise _CurvedParts("SetPt could not rebuild a face")
        new_face = mk.Face()
        if sum(a * b for a, b in zip(face_normal(new_face), normal)) < 0:
            new_face = occ.to_face(new_face.Reversed())
        rebuilt.append(new_face)
    out = join_surfaces(rebuilt)
    if shape_kind(out) != kind or not is_valid(out):
        raise GeometryError(f"SetPt would collapse or break the {kind}")
    size = _rough_volume(out) if kind == "solid" else None
    if kind == "solid" and abs(size) < tight():
        raise GeometryError("SetPt would collapse or break the solid")
    if kind == "surface" and surface_area(out) < tight():
        raise GeometryError("SetPt would collapse or break the surface")
    if kind == "solid" and size < 0:
        out = out.Reversed()
    return out


def set_points(shape, target: Point,
               axes: tuple[bool, bool, bool] = (False, False, True)):
    """Rhino SetPt: force chosen coordinates of every control point /
    vertex to the target's value (default: flatten Z)."""
    if not any(axes):
        raise GeometryError("Pick at least one axis to set")

    def _snap(p: Point) -> Point:
        return tuple(t if on else c for c, t, on in zip(p, target, axes))

    return _map_points(shape, _snap, "SetPt")


def project_to_plane(shape, origin: Point, normal: Point):
    """Flatten a curve/surface/point onto the plane through origin."""
    import numpy as np
    o = np.asarray(origin, float)
    n = np.asarray(normal, float)
    n = n / np.linalg.norm(n)

    def _proj(p: Point) -> Point:
        v = np.asarray(p, float)
        return tuple(v - float(np.dot(v - o, n)) * n)

    return _map_points(shape, _proj, "ProjectToCPlane")


def _point_at_distance(edge, corner: Point, dist: float) -> Point:
    """Point along `edge` at arc-length `dist` from `corner` (or far end if full)."""
    import numpy as np
    from OCP.GCPnts import GCPnts_AbscissaPoint
    far = _far_end(edge, corner)
    total = curve_length(edge)
    if dist >= total - tol():
        if dist > total + tol():
            raise GeometryError("Chamfer produced no result")
        return far
    ad = occ.edge_adaptor(edge)
    p0 = _curve_ends(edge)[0]
    at_start = float(np.linalg.norm(np.asarray(p0) - np.asarray(corner))) <= tol()
    u0 = ad.FirstParameter() if at_start else ad.LastParameter()
    signed = float(dist) if at_start else -float(dist)
    ab = GCPnts_AbscissaPoint(ad, signed, u0)
    if not ab.IsDone():
        raise GeometryError("Chamfer produced no result")
    return pnt_tuple(ad.Value(ab.Parameter()))


def chamfer_curves(edge_a, edge_b, d1: float, d2: float | None = None,
                   near_a: Point | None = None,
                   near_b: Point | None = None):
    """Chamfer two coplanar line/arc edges: returns (trimmed_a, bevel, trimmed_b).

    A trimmed curve is None where the chamfer distance used all of it.
    """
    from OCP.BRep import BRep_Tool
    from OCP.ChFi2d import ChFi2d_ChamferAPI
    if d1 <= 0:
        raise GeometryError("Chamfer distance must be positive")
    if d2 is None:
        d2 = d1
    elif d2 <= 0:
        raise GeometryError("Chamfer distance must be positive")
    edges_a = edges_of(edge_a)
    edges_b = edges_of(edge_b)
    if not edges_a or not edges_b:
        raise GeometryError("Chamfer requires curve edges")
    ea = occ.to_edge(edge_near(edge_a, near_a)
                     if (len(edges_a) > 1 and near_a is not None) else edges_a[0])
    eb = occ.to_edge(edge_near(edge_b, near_b)
                     if (len(edges_b) > 1 and near_b is not None) else edges_b[0])
    whole_a, whole_b = edge_a, edge_b
    between = (tuple((p + q) / 2 for p, q in zip(near_a, near_b))
               if near_a is not None and near_b is not None else None)
    at = _shared_end(ea, eb, between)
    if at is None and (near_a is not None or near_b is not None):
        pa = near_a if near_a is not None else curve_endpoints(ea)[1]
        pb = near_b if near_b is not None else curve_endpoints(eb)[0]
        whole_a, whole_b = corner_curves(edge_a, edge_b, pa, pb)
        at = _shared_end(whole_a, whole_b, between)
        if at is not None:
            ea = occ.to_edge(edge_near(whole_a, at))
            eb = occ.to_edge(edge_near(whole_b, at))
    ka, kb = ((_half_to(ea, at), _half_to(eb, at))
              if (at is not None and len(_shared_ends(ea, eb)) > 1)
              else (ea, eb))
    api = ChFi2d_ChamferAPI(ka, kb)
    if not api.Perform():
        raise GeometryError("Chamfer failed (curves may not meet)")
    ea_out = occ.TopoDS_Edge()
    eb_out = occ.TopoDS_Edge()
    try:
        bevel = api.Result(ea_out, eb_out, float(d1), float(d2))
    except Exception:                                     # noqa: BLE001
        bevel = occ.TopoDS_Edge()
    if bevel.IsNull():
        if at is None:
            raise GeometryError("Chamfer produced no result")
        for_a = _point_at_distance(ea, at, float(d1))
        for_b = _point_at_distance(eb, at, float(d2))
        bevel = make_line(for_a, for_b)
    elif at is not None:
        for_a, for_b = (_arc_ends_on(bevel, ea_out, eb_out)
                        or _nearest_each(_curve_ends(bevel),
                                         *_away_from(at, ka, kb)))
    if at is not None:
        ea_cut = _cut_back_to(ea, BRep_Tool.Curve_s(ea, 0.0, 0.0), for_a, at)
        eb_cut = _cut_back_to(eb, BRep_Tool.Curve_s(eb, 0.0, 0.0), for_b, at)
        if ea_cut is None or eb_cut is None:
            if ea_cut is None:
                for_a = _far_end(ea, at)
            if eb_cut is None:
                for_b = _far_end(eb, at)
            bevel = make_line(for_a, for_b)
    else:
        ea_cut, eb_cut = ea_out, eb_out
        for_a = _shared_end(bevel, ea_cut)
        for_b = _shared_end(bevel, eb_cut)
    res_a = (_with_the_rest(whole_a, ea, ea_cut, for_a)
             if (len(edges_of(whole_a)) > 1 and for_a is not None) else ea_cut)
    res_b = (_with_the_rest(whole_b, eb, eb_cut, for_b)
             if (len(edges_of(whole_b)) > 1 and for_b is not None) else eb_cut)
    return res_a, bevel, res_b


def _same_curve_corner_edges(curve, near_a: Point | None,
                             near_b: Point | None, verb: str) -> tuple:
    """Resolve two adjacent segments clicked on the same polyline curve."""
    edges = edges_of(curve)
    if near_a is None or near_b is None or len(edges) < 2:
        raise GeometryError(f"A curve cannot be {verb} with itself.")
    ea = occ.to_edge(edge_near(curve, near_a))
    eb = occ.to_edge(edge_near(curve, near_b))
    if ea.IsSame(eb):
        raise GeometryError(f"A curve cannot be {verb} with itself.")
    between = tuple((p + q) / 2 for p, q in zip(near_a, near_b))
    shared = _shared_end(ea, eb, between)
    if shared is None:
        raise GeometryError("Those segments do not meet at a corner.")
    rest = [e for e in edges if not e.IsSame(ea) and not e.IsSame(eb)]
    return ea, eb, rest, shared


def chamfer_polyline_corner(curve, d1: float, d2: float | None = None,
                            near_a: Point | None = None,
                            near_b: Point | None = None) -> tuple:
    """Chamfer the corner between two meeting segments of the same curve.

    Returns (joined_curve, bevel) so the caller can either replace the curve
    in place (Trim=Yes) or add the standalone bevel segment (Trim=No).
    """
    ea, eb, rest, _ = _same_curve_corner_edges(
        curve, near_a, near_b, "chamfered")
    ea_cut, bevel, eb_cut = chamfer_curves(
        ea, eb, d1, d2, near_a=near_a, near_b=near_b)
    pieces = [p for p in (ea_cut, bevel, eb_cut) if p is not None]
    return join_curves(pieces + rest), bevel


def chamfer_corners(curve, distance: float) -> TopoDS_Shape:
    """Bevel every sharp corner of an open or closed polyline with `distance`."""
    import numpy as np
    from OCP.GeomAbs import GeomAbs_CurveType

    if distance <= 0:
        raise GeometryError("Chamfer distance must be positive")
    edges = _pieces_in_order(curve)
    line_t = GeomAbs_CurveType.GeomAbs_Line
    arc_t = GeomAbs_CurveType.GeomAbs_Circle
    for k, e in enumerate(edges):
        kind = occ.edge_adaptor(e).GetType()
        if kind not in (line_t, arc_t):
            raise GeometryError(
                "chamfercorners bevels straight and arc pieces, piece "
                f"{k + 1} is neither")
    closed = is_closed_curve(curve)
    n = len(edges)
    ends = [curve_endpoints(e) for e in edges]
    corner_at = {}             # joint k -> (ta, bevel, tb)
    met = set()                # (piece, at its start) ends already joined
    met_out = set()            # the ones a piece leaves by, to the next

    for k in range(n if closed else n - 1):
        j2 = (k + 1) % n
        a_start, a_end = ends[k]
        b_start, b_end = ends[j2]
        best = None
        # end to start is tried first and kept on a tie: two pieces closing
        # on each other meet at both ends
        for a_at_start in (False, True):
            if (k, a_at_start) in met:
                continue
            p = a_start if a_at_start else a_end
            for b_at_start in (True, False):
                if (j2, b_at_start) in met:
                    continue
                q = b_start if b_at_start else b_end
                d2 = sum((x - y) ** 2 for x, y in zip(p, q))
                if best is None or d2 < best[0] - tol() ** 2:
                    best = (d2, p, a_at_start, b_at_start)
        d2, near, a_at_start, b_at_start = best
        if d2 > tol() ** 2:
            continue
        met |= {(k, a_at_start), (j2, b_at_start)}
        met_out.add((k, a_at_start))
        din = _piece_end_tangent(edges[k], at_start=a_at_start)
        dout = _piece_end_tangent(edges[j2], at_start=b_at_start)
        dot = float(np.dot(din, dout))
        if dot < -1 + 1e-9 or dot > 1 - 1e-9:
            continue
        try:
            corner_at[k] = chamfer_curves(edges[k], edges[j2], distance,
                                          near_a=near, near_b=near)
        except GeometryError as exc:
            raise GeometryError(
                f"Chamfer distance {distance:g} is too large at the joint "
                f"after piece {k + 1}: {exc}")

    out = []
    for j in range(n):
        prev = (j - 1) % n
        chamfered_in = j in corner_at
        chamfered_out = (closed or j > 0) and prev in corner_at
        entry = corner_at[j] if chamfered_in else None
        exit_ = corner_at[prev] if chamfered_out else None
        if not chamfered_in and not chamfered_out:
            out.append(edges[j])
        elif not chamfered_out:
            if entry[0] is not None:
                out.append(entry[0])
        elif not chamfered_in:
            if exit_[2] is not None:
                out.append(exit_[2])
        elif entry[0] is None or exit_[2] is None:
            raise GeometryError(
                f"Chamfer distance {distance:g} is too large: the "
                f"chamfers overlap on piece {j + 1} of the polyline")
        else:
            out.append(_piece_between_corners(
                edges[j], exit_, entry, (j, True) in met_out, j, distance,
                "Chamfer distance", "chamfers"))
        if entry is not None:
            out.append(entry[1])
    return join_curves(out)


def _strip_from_rows(anchor_row, tangent_row, length, v_knots, v_mults,
                     v_degree, weights_row=None):
    """Degree-1-by-N ruled strip from a pole row along unit tangents."""
    import numpy as np
    from OCP.Geom import Geom_BSplineSurface
    n = len(anchor_row)
    poles = TColgp_Array1OfPnt(1, 2 * n)
    # build a 2 x n grid: row 1 = anchor, row 2 = anchor + L * unit tangent
    grid = []
    for q, d in zip(anchor_row, tangent_row):
        dv = np.asarray(d, float)
        norm = float(np.linalg.norm(dv))
        if norm < 1e-12:
            dv = np.zeros(3)
        else:
            dv = dv / norm * float(length)
        grid.append((tuple(q), tuple(np.asarray(q, float) + dv)))
    u_knots = TColStd_Array1OfReal(1, 2)
    u_knots.SetValue(1, 0.0)
    u_knots.SetValue(2, 1.0)
    u_mults = TColStd_Array1OfInteger(1, 2)
    u_mults.SetValue(1, 2)
    u_mults.SetValue(2, 2)
    vk = TColStd_Array1OfReal(1, len(v_knots))
    vm = TColStd_Array1OfInteger(1, len(v_mults))
    for i, (k, m) in enumerate(zip(v_knots, v_mults), start=1):
        vk.SetValue(i, float(k))
        vm.SetValue(i, int(m))
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TColStd import TColStd_Array2OfReal
    poles2 = TColgp_Array2OfPnt(1, 2, 1, n)
    w2 = TColStd_Array2OfReal(1, 2, 1, n)
    for j in range(n):
        a, b = grid[j]
        poles2.SetValue(1, j + 1, _pnt(a))
        poles2.SetValue(2, j + 1, _pnt(b))
        w = weights_row[j] if weights_row else 1.0
        w2.SetValue(1, j + 1, float(w))
        w2.SetValue(2, j + 1, float(w))
    surf = Geom_BSplineSurface(poles2, w2, u_knots, vk, u_mults, vm,
                               1, v_degree, False, False)
    mk = BRepBuilderAPI_MakeFace(surf, tol())
    if not mk.IsDone():
        raise GeometryError("Extension strip failed")
    return mk.Face()


def extend_surface(shape, edge_index: int, length: float) -> TopoDS_Shape:
    """Extend a single-face surface past one boundary edge by a tangent
    ruled strip, sewn with the base into one shell."""
    if length <= 0:
        raise GeometryError("Extension length must be positive")
    faces = faces_of(shape)
    if len(faces) != 1:
        raise GeometryError("ExtendSrf works on single surfaces")
    face = faces[0]
    edges = edges_of(face)
    if not (0 <= edge_index < len(edges)):
        raise GeometryError("Edge index out of range")
    edge = edges[edge_index]
    ad = occ.edge_adaptor(edge)
    mid = ad.Value((ad.FirstParameter() + ad.LastParameter()) / 2)

    bs, _ = _face_bspline_surface(face)
    nu, nv = bs.NbUPoles(), bs.NbVPoles()
    if nu < 2 or nv < 2:
        raise GeometryError("Surface too simple to extend")
    rational = bs.IsURational() or bs.IsVRational()

    def pole(i, j):
        return pnt_tuple(bs.Pole(i, j))

    def weight(i, j):
        return bs.Weight(i, j)

    # candidate boundaries: (anchor_row, inner_row, along-V?)
    candidates = {
        "u0": ([pole(1, j) for j in range(1, nv + 1)],
               [pole(2, j) for j in range(1, nv + 1)],
               [weight(1, j) for j in range(1, nv + 1)], True),
        "u1": ([pole(nu, j) for j in range(1, nv + 1)],
               [pole(nu - 1, j) for j in range(1, nv + 1)],
               [weight(nu, j) for j in range(1, nv + 1)], True),
        "v0": ([pole(i, 1) for i in range(1, nu + 1)],
               [pole(i, 2) for i in range(1, nu + 1)],
               [weight(i, 1) for i in range(1, nu + 1)], False),
        "v1": ([pole(i, nv) for i in range(1, nu + 1)],
               [pole(i, nv - 1) for i in range(1, nu + 1)],
               [weight(i, nv) for i in range(1, nu + 1)], False),
    }

    def row_dist(row):
        import numpy as np
        c = np.mean(np.asarray(row, float), axis=0)
        return float(np.linalg.norm(c - (mid.X(), mid.Y(), mid.Z())))

    key = min(candidates, key=lambda k: row_dist(candidates[k][0]))
    anchor, inner, weights_row, along_v = candidates[key]
    tangents = [tuple(a - b for a, b in zip(p, q))
                for p, q in zip(anchor, inner)]
    if along_v:
        n_knots = bs.NbVKnots()
        knots = [bs.VKnot(i) for i in range(1, n_knots + 1)]
        mults = [bs.VMultiplicity(i) for i in range(1, n_knots + 1)]
        degree = bs.VDegree()
    else:
        n_knots = bs.NbUKnots()
        knots = [bs.UKnot(i) for i in range(1, n_knots + 1)]
        mults = [bs.UMultiplicity(i) for i in range(1, n_knots + 1)]
        degree = bs.UDegree()
    strip = _strip_from_rows(anchor, tangents, length, knots, mults, degree,
                             weights_row if rational else None)

    from .occ import BRepBuilderAPI_Sewing
    sew = BRepBuilderAPI_Sewing(tol())
    sew.Add(face)
    sew.Add(strip)
    sew.Perform()
    out = sew.SewedShape()
    if out.IsNull():
        raise GeometryError("Extension could not be joined to the surface")
    return out


def blend_surfaces(face_a, edge_a, face_b, edge_b) -> TopoDS_Shape:
    """G1 blend surface between two surface edges (straight side rails)."""
    import math
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
    from OCP.GeomAbs import GeomAbs_Shape
    (a0, a1) = curve_endpoints(edge_a)
    (b0, b1) = curve_endpoints(edge_b)
    if (math.dist(a0, b0) + math.dist(a1, b1)
            > math.dist(a0, b1) + math.dist(a1, b0)):
        b0, b1 = b1, b0
    fill = BRepOffsetAPI_MakeFilling()
    fill.Add(occ.to_edge(edge_a), occ.to_face(face_a),
             GeomAbs_Shape.GeomAbs_G1, True)
    fill.Add(occ.to_edge(edge_b), occ.to_face(face_b),
             GeomAbs_Shape.GeomAbs_G1, True)
    if math.dist(a0, b0) > 1e-9:
        fill.Add(occ.to_edge(make_line(a0, b0)),
                 GeomAbs_Shape.GeomAbs_C0, True)
    if math.dist(a1, b1) > 1e-9:
        fill.Add(occ.to_edge(make_line(a1, b1)),
                 GeomAbs_Shape.GeomAbs_C0, True)
    fill.Build()
    if not fill.IsDone():
        raise GeometryError("Blend failed between these edges")
    result = fill.Shape()
    if result.IsNull():
        raise GeometryError("Blend produced no surface")
    return result
