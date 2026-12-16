"""What a part offers to be put against another by, and the move that does it.

An offer is (kind, point, direction):
  plane   a flat face: a point on it and its outward normal
  axis    a cylinder or cone: a point on its axis and the way that runs
  circle  a round edge round a flat face: its centre and that face's normal
  ring    a round edge with no flat face to say which way is out
  point   a corner, or an end or the middle of an edge; no direction
"""

from __future__ import annotations

import numpy as np

from . import geometry as g
from .tolerance import tol

ROUND = ("circle", "ring")


def offers(shape, kind: str, index: int) -> list:
    """Everything a face, an edge or a corner (`kind` "face", "edge" or
    "vertex") offers. More than one only for an edge that is not round: its
    ends and its middle."""
    if kind == "face":
        frame = g.mate_frame(g.faces_of(shape)[index])
        return [frame] if frame is not None else []
    if kind == "vertex":
        return [("point", tuple(g.vertex_points(shape)[index]), None)]
    if kind != "edge":
        return []
    edge = g.edges_of(shape)[index]
    circle = _circle_of(edge)
    if circle is None:
        return [("point", p, None) for p in _stops(edge)]
    centre, axis = circle
    out = _outward(shape, edge, axis)
    return [("ring", centre, axis) if out is None else ("circle", centre, out)]


def nearest(found: list, at):
    """The one of `found` closest to the point clicked; without one, the
    middle of an edge."""
    if not found:
        return None
    if at is None:
        return found[len(found) // 2]
    return min(found, key=lambda f: np.linalg.norm(np.subtract(f[1], at)))


def _stops(edge) -> list:
    """Start, middle and end of an edge, the middle by its length."""
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from . import occ
    curve = occ.edge_adaptor(edge)
    a, b = curve.FirstParameter(), curve.LastParameter()
    half = GCPnts_AbscissaPoint.Length_s(curve) / 2
    middle = GCPnts_AbscissaPoint(curve, half, a).Parameter()
    return [g.pnt_tuple(curve.Value(t)) for t in (a, middle, b)]


def _circle_of(edge):
    """(centre, axis) of a round edge, whatever curve carries it."""
    from OCP.GeomAbs import GeomAbs_CurveType as T
    from OCP.ShapeAnalysis import ShapeAnalysis_CanonicalRecognition
    from OCP.gp import gp_Circ
    from . import occ
    curve = occ.edge_adaptor(edge)
    kind = curve.GetType()
    home = (0.0, 0.0, 0.0)
    if kind == T.GeomAbs_Circle:
        circ = curve.Circle()
    elif kind in (T.GeomAbs_BSplineCurve, T.GeomAbs_BezierCurve):
        # fitted at the origin, see geometry._round_axis
        home = g.pnt_tuple(curve.Value(curve.FirstParameter()))
        near = g.edges_of(g.translate(edge, tuple(-c for c in home)))[0]
        circ = gp_Circ()
        if not ShapeAnalysis_CanonicalRecognition(near).IsCircle(tol(), circ):
            return None
    else:
        return None
    c, d = circ.Location(), circ.Axis().Direction()
    return (tuple(a + b for a, b in zip((c.X(), c.Y(), c.Z()), home)),
            (d.X(), d.Y(), d.Z()))


def _outward(shape, edge, axis):
    """The outward normal of the flat face a round edge runs round."""
    for face in g.faces_of(shape):
        if not any(e.IsSame(edge) for e in g.edges_of(face)):
            continue
        frame = g.mate_frame(face)
        if (frame is not None and frame[0] == "plane"
                and abs(float(np.dot(frame[2], axis))) > 1.0 - 1e-6):
            return frame[2]
    return None


def seams(shape) -> tuple:
    """(edges, corners) by index that are only where a round face closes on
    itself: there in the data, but nothing on the part."""
    from OCP.BRep import BRep_Tool
    from .occ import to_edge, to_face
    edges = g.edges_of(shape)
    number = {hash(e): i for i, e in enumerate(edges)}
    closing = set()
    for face in g.faces_of(shape):
        face = to_face(face)
        for e in g.edges_of(face):
            if BRep_Tool.IsClosed_s(to_edge(e), face):
                closing.add(number.get(hash(e)))
    closing.discard(None)
    real = set()
    corners = {hash(v): i for i, v in enumerate(g.vertices_of(shape))}
    for i, e in enumerate(edges):
        ends = [corners.get(hash(v)) for v in g.vertices_of(e)]
        if i not in closing and len(set(ends)) > 1:
            real.update(ends)
    return closing, set(corners.values()) - real


def mode(moving, target) -> str | None:
    """How two offers go together, or None if they do not:
    plane (lie on each other), axis (one line), seat (one axis and flush),
    point (slide there without turning)."""
    m, t = moving[0], target[0]
    if "point" in (m, t):
        return "point"
    if m in ROUND and t in ROUND:
        return "seat"
    flat, lines = ("plane", "circle"), ("axis", *ROUND)
    if "plane" in (m, t):
        return "plane" if m in flat and t in flat else None
    return "axis" if m in lines and t in lines else None


def matrix(moving, target, flip=False, offset=0.0, angle=0.0):
    """4x4 putting the part that offers `moving` against `target`, with as
    little movement as it takes. `offset` is how far out along the target
    it stays, `angle` how far it is turned about it, in degrees."""
    how = mode(moving, target)
    p1, p2 = np.asarray(moving[1], float), np.asarray(target[1], float)
    if how == "point":
        return _slide(p2 - p1, moving, target, offset)
    n1, n2 = np.asarray(moving[2], float), np.asarray(target[2], float)
    signed = how == "plane" or (moving[0] == target[0] == "circle")
    if signed:
        aim = n2 if flip else -n2
    else:
        aim = n2 if (float(np.dot(n1, n2)) >= 0) != flip else -n2
    turn = _rotation_between(n1, aim)
    if angle:
        turn = turned_about(n2, np.radians(angle)) @ turn
    way = p2 - p1
    if how == "plane":
        way = float(np.dot(way + offset * n2, n2)) * n2
    elif how == "axis":
        way = way - float(np.dot(way, n2)) * n2
    else:
        way = way + offset * n2
    return _rigid(turn, p1, p1 + way)


def _slide(way, moving, target, offset):
    """The shortest move that puts a point on a point, a plane or an axis."""
    other = target if moving[0] == "point" else moving
    if other[0] == "plane":
        n = np.asarray(other[2], float)
        out = offset if other is target else 0.0
        way = (float(np.dot(way, n)) + out) * n
    elif other[0] == "axis":
        n = np.asarray(other[2], float)
        way = way - float(np.dot(way, n)) * n
    return _rigid(np.eye(3), np.zeros(3), way)


def same_place(a, b) -> bool:
    return a[0] == b[0] and float(np.linalg.norm(np.subtract(
        a[1], b[1]))) <= max(tol(), 1e-9 * float(np.abs(a[1]).max()))


def _rigid(turn, start, end):
    m = np.eye(4)
    m[:3, :3] = turn
    m[:3, 3] = np.asarray(end, float) - turn @ np.asarray(start, float)
    return m


def turned_about(axis, angle):
    """3x3 turning by `angle` radians about `axis`."""
    k = np.asarray(axis, float) / np.linalg.norm(axis)
    kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(angle) * kx + (1 - np.cos(angle)) * (kx @ kx)


def _rotation_between(v1, v2):
    """3x3 turning direction `v1` to `v2` the short way."""
    a = np.asarray(v1, float) / np.linalg.norm(v1)
    b = np.asarray(v2, float) / np.linalg.norm(v2)
    axis = np.cross(a, b)
    size = float(np.linalg.norm(axis))
    if size > 1e-12:
        return turned_about(axis, float(np.arctan2(size, np.dot(a, b))))
    if np.dot(a, b) > 0:
        return np.eye(3)
    side = np.cross(a, np.eye(3)[int(np.argmin(np.abs(a)))])
    return turned_about(side, np.pi)
