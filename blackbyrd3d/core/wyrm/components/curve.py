"""Line, Contour, Point On Curve, Divide Curve and Curve Corners."""

from __future__ import annotations

import numpy as np

from ... import geometry as g
from ...mesh import MeshShape
from . import COMPONENTS, Component
from ..kinds import GeometryGroup, WyrmError, Port, Vector, coordinates

MOST_CONTOURS = 2000        # the most levels one shape is cut at
KEEP_CUTS_OF = 4            # meshes whose cuts are kept, the latest ones

# A mesh's cuts by level, so a slider that only changes which levels are
# drawn hands on the same curves again: (mesh, {(direction, level): curves})
_CUTS: dict[int, tuple] = {}


def _line(A, B):
    start, end = coordinates(A), coordinates(B)
    if np.linalg.norm(np.subtract(end, start)) < g.tight():
        raise WyrmError("A and B are the same point")
    return g.make_line(start, end)


COMPONENTS["line"] = Component(
    "line", "Line", "Curve",
    inputs=(Port("A", "point", label="Start",
                 description="Where the line starts"),
            Port("B", "point", label="End",
                 description="Where the line ends")),
    outputs=(Port("L", "curve", label="Line",
                  description="The line from A to B"),),
    icon="line", solve=_line,
    description="The straight line between point A and point B")


def _contour(G, D, N, S=0.0):
    if D <= 0:
        raise WyrmError("Distance must be more than 0")
    direction = np.asarray(N.components, float)
    if np.linalg.norm(direction) < 1e-12:
        raise WyrmError("Direction has no length")
    direction /= np.linalg.norm(direction)
    if isinstance(G, GeometryGroup):
        raise WyrmError("Contour cuts one shape at a time: ungroup it first")
    kind = g.shape_kind(G)
    if kind not in ("surface", "solid", "mesh"):
        raise WyrmError("Contour cuts surfaces, solids and meshes, not "
                         f"{kind}s")
    low, high = G.bbox() if isinstance(G, MeshShape) else g.bbox(G)
    corners = np.array([[x, y, z] for x in (low[0], high[0])
                        for y in (low[1], high[1])
                        for z in (low[2], high[2])])
    along = corners @ direction
    if (along.max() - along.min()) / D > MOST_CONTOURS:
        raise WyrmError(f"That makes more than {MOST_CONTOURS:,} contours: "
                         "take a larger distance")
    # at whole steps from the origin, as a map's contours are at round
    # heights, not from wherever the geometry happens to start
    first = np.floor(along.min() / D) * D
    levels = [level for level in np.arange(first, along.max() + D, D)
              if along.min() + 1e-6 < level < along.max() - 1e-6
              and not _skipped(level, S)]
    curves = []
    for level in levels:
        if isinstance(G, MeshShape):
            curves.extend(_mesh_cut(G, direction, level))
            continue
        try:
            curves.extend(g.section_curves(G, tuple(direction * level),
                                           tuple(direction)))
        except g.GeometryError:
            pass             # one sour level must not lose the others
    if not curves:
        raise WyrmError("The distance is larger than the geometry: no "
                         "contour fits in it")
    return curves


def _skipped(level, every):
    """Whether a level is one Skip every leaves out: a whole multiple of
    it, as the major contours another Contour draws; none for 0."""
    if every <= 0:
        return False
    times = level / every
    return abs(times - round(times)) < 1e-6


def _mesh_cut(mesh, direction, level):
    """A triangle mesh cut by the plane `level` along `direction`, as
    polylines, closed where they meet themselves again."""
    kept = _CUTS.get(id(mesh))
    if kept is None or kept[0] is not mesh:
        kept = (mesh, {})
        _CUTS[id(mesh)] = kept
        while len(_CUTS) > KEEP_CUTS_OF:
            del _CUTS[next(iter(_CUTS))]
    key = (tuple(np.round(direction, 12)), round(float(level), 9))
    if key not in kept[1]:
        kept[1][key] = _cut_mesh(mesh, direction, level)
    return list(kept[1][key])


def _cut_mesh(mesh, direction, level):
    side = mesh.vertices @ direction - level
    # a corner lying on the plane counts as just above it, so every
    # triangle the plane cuts has exactly two edges crossing it
    side[np.abs(side) < 1e-12] = 1e-12
    return _cut(mesh.vertices, mesh.triangles.astype(np.int64), side)


def _cut(vertices, triangles, side):
    above = side[triangles] > 0
    cut = triangles[above.any(axis=1) & ~above.all(axis=1)]
    if not len(cut):
        return []
    # each cut triangle gives one piece, between the two edges the plane
    # crosses; an edge is named by its two corners, so neighbours share it
    n = len(vertices)
    lo = np.minimum(cut, np.roll(cut, -1, axis=1))
    hi = np.maximum(cut, np.roll(cut, -1, axis=1))
    crossing = (side[lo] > 0) != (side[hi] > 0)
    names = (lo * n + hi)[crossing].reshape(-1, 2)
    edges, piece_ends = np.unique(names, return_inverse=True)
    piece_ends = piece_ends.reshape(-1, 2)
    i, j = edges // n, edges % n
    t = (side[i] / (side[i] - side[j]))[:, None]
    where = (vertices[i] + t * (vertices[j] - vertices[i])).tolist()
    at = [[] for _ in range(len(edges))]
    for k, (e, f) in enumerate(piece_ends.tolist()):
        at[e].append(k)
        at[f].append(k)
    ends = piece_ends.tolist()
    used = [False] * len(ends)
    curves = []
    # chains that end at the mesh's border first, so they are walked from
    # one end; the rest are rings
    order = sorted(range(len(ends)), key=lambda k: min(
        len(at[ends[k][0]]), len(at[ends[k][1]])))
    for first in order:
        if used[first]:
            continue
        used[first] = True
        e, f = ends[first]
        if len(at[f]) == 1:
            e, f = f, e                   # start from the border end
        chain = [e, f]
        while True:
            nxt = [k for k in at[chain[-1]] if not used[k]]
            if not nxt:
                break
            used[nxt[0]] = True
            a, b = ends[nxt[0]]
            chain.append(b if a == chain[-1] else a)
        points = [where[chain[0]]]
        for e in chain[1:]:
            p = where[e]
            q = points[-1]
            if abs(p[0] - q[0]) + abs(p[1] - q[1]) + abs(p[2] - q[2]) > 1e-9:
                points.append(p)
        if len(points) >= 2:
            # one curve of degree 1, as Rhino keeps a polyline: much quicker
            # to make and to draw than an edge for every piece
            curves.append(g.make_control_curve(points, degree=1))
    return curves


COMPONENTS["contour"] = Component(
    "contour", "Contour", "Curve",
    inputs=(Port("G", "geometry", label="Geometry",
                 description="The surfaces, solids or meshes to cut"),
            Port("D", "number", 1.0, label="Distance",
                 description="How far apart the contours are"),
            Port("N", "vector", Vector((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
                 label="Direction",
                 description="Which way the contours are spaced: square to "
                             "their planes, upwards (Z) unless set"),
            Port("S", "number", 0.0, label="Skip every",
                 description="Leaves out the heights that are a multiple of "
                             "it, such as every 5th, drawn by another "
                             "Contour; none unless set")),
    outputs=(Port("C", "curve", access="list", label="Curves",
                  description="The contour curves"),),
    icon="contour", solve=_contour,
    description="Cuts G, a Brep or a mesh, with planes D apart along N, as "
                "contour lines on a map: at whole steps of D from the "
                "origin, upwards (Z) by default")


def _point_on_curve(C, t):
    from OCP.BRepAdaptor import BRepAdaptor_CompCurve
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.gp import gp_Pnt, gp_Vec
    from ... import occ
    if not 0 <= t <= 1:
        raise WyrmError("t runs from 0, the start, to 1, the end")
    kind = C.ShapeType()
    if kind == occ.WIRE:
        adaptor = BRepAdaptor_CompCurve(occ.to_wire(C))
    elif kind == occ.EDGE:
        adaptor = occ.edge_adaptor(occ.to_edge(C))
    else:
        raise WyrmError("Point On Curve takes one curve at a time")
    # t is a share of the length, not of the curve's own parameter, so 0.5
    # is the middle however the curve was drawn
    length = GCPnts_AbscissaPoint.Length_s(adaptor)
    at = GCPnts_AbscissaPoint(adaptor, t * length,
                              adaptor.FirstParameter()).Parameter()
    point, tangent = gp_Pnt(), gp_Vec()
    adaptor.D1(at, point, tangent)
    where = (point.X(), point.Y(), point.Z())
    if tangent.Magnitude() < 1e-12:
        raise WyrmError("The curve has no direction there")
    tangent.Normalize()
    return (g.make_point(where),
            Vector(where, (where[0] + tangent.X(), where[1] + tangent.Y(),
                           where[2] + tangent.Z())))


COMPONENTS["point_on_curve"] = Component(
    "point_on_curve", "Point On Curve", "Curve",
    inputs=(Port("C", "curve", label="Curve",
                 description="The curve to find the point on"),
            Port("t", "number", 0.5, label="Where",
                 description="How far along: 0 the start, 1 the end, the "
                             "middle unless set")),
    outputs=(Port("P", "point", label="Point",
                  description="The point that far along"),
             Port("D", "vector", label="Direction",
                  description="Which way the curve runs there")),
    icon="pointoncurve", solve=_point_on_curve,
    description="The point t of the way along C, and the way the curve runs "
                "there: the middle unless set")


MOST_DIVISIONS = 10000      # the most points one curve is divided into

DIVIDE_MODES = {"count": "Count", "length": "Length, exact",
                "even": "Length, even"}


def _pieces(C, corners):
    """The curve to walk along, as (adaptor, start, sign, length): the
    whole curve, or with `corners` each of its edges in their order."""
    from OCP.BRepAdaptor import BRepAdaptor_CompCurve
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.TopAbs import TopAbs_Orientation
    from ... import occ
    kind = C.ShapeType()
    if kind == occ.WIRE and not corners:
        adaptors = [(BRepAdaptor_CompCurve(occ.to_wire(C)), False)]
    elif kind == occ.WIRE:
        adaptors = []
        walk = BRepTools_WireExplorer(occ.to_wire(C))
        while walk.More():
            reverse = walk.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
            adaptors.append((occ.edge_adaptor(walk.Current()), reverse))
            walk.Next()
    elif kind == occ.EDGE:
        edge = occ.to_edge(C)
        adaptors = [(occ.edge_adaptor(edge), edge.Orientation()
                     == TopAbs_Orientation.TopAbs_REVERSED)]
    else:
        raise WyrmError("Divide Curve takes one curve at a time")
    pieces = []
    for a, rev in adaptors:
        spans = _between_kinks(a) if corners else [
            (a.FirstParameter(), a.LastParameter())]
        if rev:
            spans = [(u1, u0) for u0, u1 in reversed(spans)]
        pieces.extend((a, u0, -1.0 if rev else 1.0,
                       GCPnts_AbscissaPoint.Length_s(a, min(u0, u1),
                                                     max(u0, u1)))
                      for u0, u1 in spans)
    return pieces


KINK_ANGLE = 1e-3           # radians a curve turns by at a corner, at least


def _between_kinks(adaptor) -> list:
    """The spans of one curve between the corners within it, as a polyline
    read from a Rhino file has them, in parameters."""
    from OCP.GeomAbs import GeomAbs_Shape
    from OCP.TColStd import TColStd_Array1OfReal
    from OCP.gp import gp_Pnt, gp_Vec
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    count = adaptor.NbIntervals(GeomAbs_Shape.GeomAbs_C1)
    if count < 2:
        return [(first, last)]
    breaks = TColStd_Array1OfReal(1, count + 1)
    adaptor.Intervals(breaks, GeomAbs_Shape.GeomAbs_C1)
    step = (last - first) * 1e-7
    cuts = [first]
    for i in range(2, count + 1):
        u = breaks.Value(i)
        before, after, p = gp_Vec(), gp_Vec(), gp_Pnt()
        adaptor.D1(u - step, p, before)
        adaptor.D1(u + step, p, after)
        if (before.Magnitude() > 1e-12 and after.Magnitude() > 1e-12
                and before.Angle(after) > KINK_ANGLE):
            cuts.append(u)
    cuts.append(last)
    return list(zip(cuts, cuts[1:]))


def _stations(length, N, L, mode) -> list:
    """How far along one piece its points lie."""
    if mode == "count":
        parts = int(round(N))
        if parts < 1:
            raise WyrmError("Count must be at least 1")
    else:
        if L <= 0:
            raise WyrmError("Length must be more than 0")
        if length / L > MOST_DIVISIONS:
            raise WyrmError(f"That makes more than {MOST_DIVISIONS:,} "
                             "points: take a larger length")
        if mode == "length":
            steps = int(np.floor(length / L + 1e-9))
            return [i * L for i in range(steps + 1)]
        parts = max(1, int(round(length / L)))
    if parts > MOST_DIVISIONS:
        raise WyrmError(f"Count can be at most {MOST_DIVISIONS:,}")
    return [length * i / parts for i in range(parts + 1)]


def _divide_curve(C, N, L, mode="count", corners=False):
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.gp import gp_Pnt, gp_Vec
    pieces = _pieces(C, corners)
    total = sum(p[3] for p in pieces)
    if total < 1e-12:
        raise WyrmError("The curve has no length")
    points, directions, shares = [], [], []
    walked, ended = 0.0, False
    for k, (adaptor, start, sign, length) in enumerate(pieces):
        for s in _stations(length, N, L, mode):
            if s == 0 and ended:
                continue            # the corner the last piece ended on
            at = GCPnts_AbscissaPoint(adaptor, sign * s, start).Parameter()
            point, tangent = gp_Pnt(), gp_Vec()
            adaptor.D1(at, point, tangent)
            where = (point.X(), point.Y(), point.Z())
            if tangent.Magnitude() > 1e-12:
                tangent.Normalize()
            tangent.Multiply(sign)
            points.append(g.make_point(where))
            directions.append(Vector(where, (where[0] + tangent.X(),
                                             where[1] + tangent.Y(),
                                             where[2] + tangent.Z())))
            shares.append((walked + s) / total)
        ended = abs(s - length) < 1e-9 * max(1.0, length)
        walked += length
    if ended and len(points) > 1 and _closed(pieces):
        del points[-1], directions[-1], shares[-1]
    return points, directions, shares


def _closed(pieces) -> bool:
    from OCP.GCPnts import GCPnts_AbscissaPoint
    ends = []
    for adaptor, start, sign, length in (pieces[0], pieces[-1]):
        ends.append([adaptor.Value(GCPnts_AbscissaPoint(
            adaptor, sign * s, start).Parameter()) for s in (0.0, length)])
    return ends[0][0].Distance(ends[1][1]) < 1e-7


def _shows_divide_input(graph, node, results):
    return ("N",) if node.params.get("mode", "count") == "count" else ("L",)


COMPONENTS["divide_curve"] = Component(
    "divide_curve", "Divide Curve", "Curve",
    inputs=(Port("C", "curve", label="Curve",
                 description="The curve to divide"),),
    extra=(Port("N", "number", 10, label="Count",
                description="How many equal parts it is divided into"),
           Port("L", "number", 10.0, label="Length",
                description="How far apart the points lie, along the "
                            "curve")),
    wants_extra=_shows_divide_input,
    outputs=(Port("P", "point", access="list", label="Points",
                  description="The points along the curve"),
             Port("T", "vector", access="list", label="Directions",
                  description="Which way the curve runs at each point",
                  previewed=False),
             Port("t", "number", access="list", label="Where",
                  description="How far along each point lies: 0 the "
                              "start, 1 the end")),
    params={"mode": "count", "corners": False},
    settings=("mode", "corners"),
    icon="dividecurve", solve=_divide_curve,
    description="Points along C. Right-click for the mode: Count parts, "
                "an exact Length with what is left at the end, or a "
                "Length evened out so every part is the same. Split at "
                "corners divides each segment on its own")


def _at(piece, s):
    """The point and the way the curve runs `s` along a piece."""
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.gp import gp_Pnt, gp_Vec
    adaptor, start, sign, _length = piece
    at = GCPnts_AbscissaPoint(adaptor, sign * s, start).Parameter()
    point, tangent = gp_Pnt(), gp_Vec()
    adaptor.D1(at, point, tangent)
    tangent.Multiply(sign)
    return point, tangent


def _corners(C):
    pieces = _pieces(C, True)
    total = sum(p[3] for p in pieces)
    if total < 1e-12:
        raise WyrmError("The curve has no length")
    closed = _closed(pieces)
    points, shares, walked = [], [], 0.0
    for k, piece in enumerate(pieces):
        point, _t = _at(piece, 0.0)
        if k or closed:
            # just either side, as right on a kink both sides read alike
            prev = pieces[k - 1]
            _p, before = _at(prev, prev[3] * (1 - 1e-6))
            _p, after = _at(piece, piece[3] * 1e-6)
            # edges that meet smoothly make no corner
            if (before.Magnitude() < 1e-12 or after.Magnitude() < 1e-12
                    or before.Angle(after) <= KINK_ANGLE):
                walked += piece[3]
                continue
        points.append(g.make_point((point.X(), point.Y(), point.Z())))
        shares.append(walked / total)
        walked += piece[3]
    if not closed:
        end, _t = _at(pieces[-1], pieces[-1][3])
        points.append(g.make_point((end.X(), end.Y(), end.Z())))
        shares.append(1.0)
    return points, shares


COMPONENTS["corners"] = Component(
    "corners", "Curve Corners", "Curve",
    inputs=(Port("C", "curve", label="Curve",
                 description="The curve to find the corners of"),),
    outputs=(Port("P", "point", access="list", label="Corners",
                  description="Where the curve turns sharply, with its "
                              "start and end when it is open"),
             Port("t", "number", access="list", label="Where",
                  description="How far along each corner lies: 0 the "
                              "start, 1 the end")),
    icon="corners", solve=_corners,
    description="The corners of C, as a polyline's vertices: where it "
                "turns sharply, and its ends when it is open. Where its "
                "pieces meet smoothly is no corner")
