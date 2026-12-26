"""Paths: the lines a tool runs along, held at an angle to the parts, for
a robot arm or, later, a five-axis machine. A welding seam is one.

A path is an ordinary curve that carries the user text CAM=Path, so it is
saved, undone, flipped and exported like any other curve. It runs the way
the curve runs, and that is the way the tool travels.
"""

from __future__ import annotations

import math

import numpy as np

from . import geometry as g
from . import occ
from . import user_text
from .tolerance import tol

KEY, VALUE = "CAM", "Path"
LAYER, LAYER_COLOR = "Paths", (1.0, 0.4, 0.1)
GAP = 0.3                    # mm two parts may lie apart and still meet
FIT = 2.0                    # mm the rest of a path may stand off
REACH = 0.25                 # mm beside a path where its air is looked for


def is_path(obj) -> bool:
    return (obj.kind == "curve"
            and user_text.value_of(obj.user_text, KEY) == VALUE)


def paths(scene) -> list:
    return [o for o in scene.all() if is_path(o)]


def chains(edges: list) -> list:
    """Edges that meet end to end, joined into one curve each."""
    return g._curve_pieces([occ.to_edge(g.copy_shape(e)) for e in edges], [])


def _solid_or_none(shape):
    return shape if g.shape_kind(shape) == "solid" else None


_CONE = math.cos(math.radians(30))


# Odd directions, so a ray seldom runs along an edge or grazes a face.
_PROBES = tuple(np.asarray(d) / np.linalg.norm(d) for d in
                ((0.5377, 0.3133, 0.7832), (-0.6121, 0.7019, -0.3640),
                 (0.2297, -0.8811, -0.4134)))


def _inside(solid, p, far: float) -> bool:
    """Whether `p` lies inside `solid`: most rays from it cross its skin
    an odd number of times."""
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    hit = _intersector(solid)
    odd = even = 0
    for d in _PROBES:
        hit.Perform(gp_Lin(gp_Pnt(*map(float, p)), gp_Dir(*map(float, d))),
                    0.0, far)
        if hit.IsDone() and hit.NbPnt() % 2 == 1:
            odd += 1
        else:
            even += 1
        if odd == 2 or even == 2:
            break
    return odd >= 2


def _outside(solids, p, far: float) -> bool:
    return not any(_inside(s, p, far) for s in solids)


def _circle(frame):
    """The point of `frame` and the way at each angle round it, square to
    the path."""
    at, tangent, _up = (np.asarray(v, float) for v in frame)
    side = np.cross(tangent, np.eye(3)[int(np.argmin(np.abs(tangent)))])
    side /= np.linalg.norm(side)
    other = np.cross(tangent, side)

    def toward(a):
        return math.cos(a) * side + math.sin(a) * other

    def angle_of(v):
        return math.atan2(float(np.dot(v, other)), float(np.dot(v, side)))
    return at, toward, angle_of


def _air(frame, solids, reach: float, far: float):
    """The ways into the air around a point on a path, and their middle:
    ([unit vectors], unit vector or None, (first, last) way of the open
    arc or None). `frame` is (point, tangent, up) on the path; the ways
    run square to it. The middle is that of the widest open arc, its two
    ends found to a fraction of a degree, so a path between two faces
    points exactly half way."""
    at, toward, _angle_of = _circle(frame)

    def open_at(a):
        return _outside(solids, at + reach * toward(a), far)

    n = 24
    step = 2 * math.pi / n
    # half a step off, so no probe lies along a face square to the frame
    angles = [step * (k + 0.5) for k in range(n)]
    flags = [open_at(a) for a in angles]
    air = [toward(a) for a, f in zip(angles, flags) if f]
    if not air or all(flags):
        return air, None, None
    # the widest run of open probes, read round the circle
    starts = [k for k in range(n) if flags[k] and not flags[k - 1]]

    def run(k):
        length = 0
        while flags[(k + length) % n]:
            length += 1
        return length

    length, first = max((run(k), k) for k in starts)
    a_first = angles[first]
    a_last = a_first + (length - 1) * step
    lo = _edge_of(open_at, a_first - step, a_first)
    hi = _edge_of(open_at, a_last + step, a_last)
    return air, toward((lo + hi) / 2), (toward(lo), toward(hi))


def _air_from(frame, solids, reach: float, far: float, ends):
    """The middle of the air as `_air` finds it, found quicker from the
    ends of the open arc at the point before: each end is looked for only
    close to where it was. (way, ends), or None where it is not there."""
    at, toward, angle_of = _circle(frame)

    def open_at(a):
        return _outside(solids, at + reach * toward(a), far)

    near = math.radians(7.5)

    def end(a, outward):
        if open_at(a):
            shut = a + outward * near
            return None if open_at(shut) else _edge_of(open_at, shut, a, 6)
        inner = a - outward * near
        return _edge_of(open_at, a, inner, 6) if open_at(inner) else None

    lo = end(angle_of(ends[0]), -1)
    if lo is None:
        return None
    hi = angle_of(ends[1])
    hi = lo + (hi - lo) % (2 * math.pi)
    hi = end(hi, 1)
    if hi is None:
        return None
    return toward((lo + hi) / 2), (toward(lo), toward(hi))


def _edge_of(open_at, shut: float, open_: float, rounds: int = 7) -> float:
    """Where between a shut angle and an open one the air begins."""
    for _ in range(rounds):
        mid = (shut + open_) / 2
        if open_at(mid):
            open_ = mid
        else:
            shut = mid
    return (shut + open_) / 2


def open_way(frame, solids, past, reach: float, far: float):
    """The way out into the open from a point on a path, between the parts
    in `solids`, or None. The way is the middle of the air around the
    point, and only counts if a third of the lines from there, within 30
    degrees of it, clear every part in `past`, as the tool has to come in
    that way: in a bore they run into the far wall, and one that leaves
    through a hole is outvoted."""
    air, way, _ends = _air(frame, solids, reach, far)
    if way is None:
        return None
    at = np.asarray(frame[0], float)
    rays = [way] + [d for d in air if np.dot(d, way) >= _CONE]
    free = sum(_clears(at + reach * d, at + far * d, past) for d in rays)
    return way if 3 * free >= len(rays) else None


def _clears(a, b, solids) -> bool:
    """Whether the line from `a` to `b` misses every solid."""
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    span = np.asarray(b, float) - np.asarray(a, float)
    length = float(np.linalg.norm(span))
    line = gp_Lin(gp_Pnt(*map(float, a)), gp_Dir(*map(float, span / length)))
    for s in solids:
        hit = _intersector(s)
        hit.Perform(line, 0.0, length)
        if hit.IsDone() and hit.NbPnt():
            return False
    return True


_INTERSECTORS: dict = {}


def _intersector(solid):
    """One line intersector per solid, built once: building it is the
    slow part, a line through it is quick."""
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    found = _INTERSECTORS.get(id(solid))
    if found is None or found[0] is not solid:
        if len(_INTERSECTORS) > 64:
            _INTERSECTORS.clear()
        hit = IntCurvesFace_ShapeIntersector()
        hit.Load(solid, tol())
        found = _INTERSECTORS[id(solid)] = (solid, hit)
    return found[1]


def _in_the_open(curve, solids, past, reach: float, far: float) -> bool:
    """Whether a tool can reach `curve` from outside: a path buried between
    two parts, or inside a bore, is no path. Asked at three places along
    it, so one line that happens to leave through a hole is outvoted."""
    if not solids:
        return True
    frames = g.sample_curve_frames(curve, 5)[1:4]
    found = sum(open_way(f, solids, past, reach, far) is not None
                for f in frames)
    return found >= 2


def _box(shape) -> tuple:
    """A quick, loose box: enough to tell what is nowhere near."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    x0, y0, z0, x1, y1, z1 = box.Get()
    return (x0, y0, z0), (x1, y1, z1)


def _apart(a, b, gap: float) -> bool:
    (alo, ahi), (blo, bhi) = _box(a), _box(b)
    return any(alo[i] > bhi[i] + gap or blo[i] > ahi[i] + gap
               for i in range(3))


def _edges_on(a, b) -> list:
    """Edges of `a` lying on `b`: in the middle to within GAP, so a part
    modelled a hair off the other still has its path there, and nowhere
    further off than FIT, as where a branch as wide as its pipe meets it
    almost side by side."""
    faces = [(f, _box(f)) for f in g.faces_of(b)]
    out = []
    for e in g.edges_of(a):
        (lo, hi) = _box(e)
        near = [f for f, (flo, fhi) in faces
                if not any(lo[i] > fhi[i] + FIT or flo[i] > hi[i] + FIT
                           for i in range(3))]
        if not near:
            continue
        near = g.make_compound(near)
        try:
            middle = g.sample_curve(e, 3)[1]
        except g.GeometryError:
            continue
        if (g.distance_point_to_shape(near, middle) <= GAP
                and lies_on(e, near, FIT)):
            out.append(e)
    return out


def _section(a, b) -> list:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    sec = BRepAlgoAPI_Section(a, b)
    sec.Build()
    return g.edges_of(sec.Shape()) if sec.IsDone() else []


def touching(a, b, others=()) -> list:
    """Curves where two parts meet and there is room to reach them. The
    tool has to come in past `others` as well, the rest of the assembly."""
    if _apart(a, b, GAP):
        return []
    (lo, hi) = _box(g.make_compound([a, b, *others]))
    size = math.dist(lo, hi) or 1.0
    # close beside the path, well inside the thinnest sheet, or a probe
    # through the wall finds the air in the bore
    reach, far = min(REACH, 0.01 * size), 2 * size
    solids = [s for s in (_solid_or_none(a), _solid_or_none(b)) if s]
    past = solids + [s for s in map(_solid_or_none, others) if s]
    found = []
    # the parts' own edges first, whole as they were drawn; the section
    # only for where surfaces cross with no edge there
    seen = []
    for e in _edges_on(a, b) + _edges_on(b, a) + _section(a, b):
        if seen and lies_on(e, g.make_compound(seen)):
            continue
        seen.append(e)
        if _in_the_open(e, solids, past, reach, far):
            found.append(e)
    return [c for run in _smooth_runs(found) for c in chains(run)]


def _ends(edge) -> list:
    """(point, unit tangent pointing out of the edge) at both ends."""
    from OCP.gp import gp_Pnt, gp_Vec
    ad = occ.edge_adaptor(occ.to_edge(edge))
    out = []
    for t, sign in ((ad.FirstParameter(), -1.0), (ad.LastParameter(), 1.0)):
        p, v = gp_Pnt(), gp_Vec()
        ad.D1(t, p, v)
        d = np.array([v.X(), v.Y(), v.Z()]) * sign
        n = np.linalg.norm(d)
        out.append((np.array([p.X(), p.Y(), p.Z()]),
                    d / n if n > 1e-12 else d))
    return out


def _smooth_runs(edges, corner: float = 45.0) -> list:
    """`edges` in groups that meet end to end without a corner sharper
    than `corner` degrees: round a corner the tool would have to swing
    round at once, so there one path ends and the next begins."""
    ends = [_ends(e) for e in edges]
    limit = -math.cos(math.radians(corner))
    group = list(range(len(edges)))

    def root(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    for i in range(len(edges)):
        for j in range(i + 1, len(edges)):
            if any(np.linalg.norm(p - q) <= GAP and np.dot(d, e) <= limit
                   for p, d in ends[i] for q, e in ends[j]):
                group[root(i)] = root(j)
    runs: dict = {}
    for i, e in enumerate(edges):
        runs.setdefault(root(i), []).append(e)
    return list(runs.values())


def lies_on(curve, other, gap: float = GAP) -> bool:
    """Whether `curve` runs along `other`, so it would be the same path."""
    try:
        points = g.sample_curve(curve, 5)
    except g.GeometryError:
        return False
    return all(g.distance_point_to_shape(other, p) <= gap
               for p in points)



# -- the tool along a path ---------------------------------------------------

LEAD_KEY, TILT_KEY = "LeadAngle", "TiltAngle"
LEAD, TILT = 0.0, 0.0       # degrees a new path's tool stands at
# how long a tool is drawn, the same on every path, until there is a model
TOOL_LENGTH = 15.0


def angles(obj) -> tuple:
    """(lead, tilt) in degrees the tool stands at on path `obj`."""
    def read(key, default):
        try:
            return float(user_text.value_of(obj.user_text, key))
        except (TypeError, ValueError):
            return default
    return read(LEAD_KEY, LEAD), read(TILT_KEY, TILT)


def with_angles(text, lead: float, tilt: float):
    text = user_text.with_value(text, LEAD_KEY, f"{lead:g}")
    return user_text.with_value(text, TILT_KEY, f"{tilt:g}")


def parts_at(scene, path) -> list:
    """The solids `path` runs along."""
    out = []
    try:
        points = g.sample_curve(path.shape, 5)
    except g.GeometryError:
        return out
    for o in scene.shown_objects():
        if o.kind != "solid" or _apart(o.shape, path.shape, FIT):
            continue
        if any(g.distance_point_to_shape(o.shape, p) <= FIT for p in points):
            out.append(o.shape)
    return out


_WAYS: dict = {}


def ways(curve, solids, step: float = 10.0) -> list:
    """(point, tangent, way) along `curve` about every `step`: `way` points
    from the path into its air, half way between the faces that meet there.
    Where there is no part beside it, it is the way the curve's own frame
    points up. Kept for the same curve between the same parts."""
    key = (id(curve), *map(id, solids))
    kept = _WAYS.get(key)
    if kept is not None and kept[0] is curve and all(
            a is b for a, b in zip(kept[1], solids)):
        return kept[2]
    n = max(3, min(60, int(g.curve_length(curve) / step) + 1))
    size = 1.0
    if solids:
        (lo, hi) = _box(g.make_compound(solids))
        size = math.dist(lo, hi) or 1.0
    reach, far = min(REACH, 0.01 * size), 2 * size
    out, last, ends = [], None, None
    frames = g.sample_curve_frames(curve, n)
    inset = 0.0 if g.is_closed_curve(curve) else min(
        0.5, 0.01 * g.curve_length(curve))
    for i, frame in enumerate(frames):
        at, tangent, up = (np.asarray(v, float) for v in frame)
        # at an open end the air is read a little way in: where the parts
        # end flush with it the probes would lie in their end faces
        probe = frame
        if i in (0, len(frames) - 1) and inset:
            probe = (at + (inset if i == 0 else -inset) * tangent,
                     tangent, up)
        way = None
        if solids:
            found = (_air_from(probe, solids, reach, far, ends)
                     if ends is not None else None)
            if found is None:
                _air_ways, way, ends = _air(probe, solids, reach, far)
            else:
                way, ends = found
        if way is None:
            way = last if last is not None else up
        out.append((at, tangent, way))
        last = way
    if len(_WAYS) > 256:
        _WAYS.clear()
    _WAYS[key] = (curve, list(solids), out)
    return out


def tool_axis(tangent, way, lead: float, tilt: float) -> np.ndarray:
    """The way from the path to the tool: `way` leant `tilt` degrees to
    the right of the travel and `lead` degrees back from it, so a
    positive lead angle pushes and a negative one drags."""
    t, u = np.asarray(tangent, float), np.asarray(way, float)
    right = np.cross(t, u)
    w = math.radians(tilt)
    u = math.cos(w) * u + math.sin(w) * right
    a = math.radians(lead)
    u = math.cos(a) * u - math.sin(a) * t
    return u / np.linalg.norm(u)


def tool_ghost(along, lead: float, tilt: float, length: float):
    """The tool drawn as a short line with a ring where it ends, at each
    point of `along` (from `ways`)."""
    lines = []
    for at, tangent, way in along:
        u = tool_axis(tangent, way, lead, tilt)
        end = at + length * u
        lines.append(g.make_line(tuple(at), tuple(end)))
        lines.append(g.make_circle(tuple(end), 0.15 * length, tuple(u)))
    return g.make_compound(lines)


def tool_segments(along, lead: float, tilt: float, length: float,
                  sides: int = 16) -> np.ndarray:
    """The tools of `tool_ghost` as line segments, (N*2, 3) end to end in
    pairs, for a view to draw without making shapes."""
    out = []
    for at, tangent, way in along:
        u = tool_axis(tangent, way, lead, tilt)
        end = at + length * u
        out += [at, end]
        a = np.cross(u, np.eye(3)[int(np.argmin(np.abs(u)))])
        a /= np.linalg.norm(a)
        b = np.cross(u, a)
        r = 0.15 * length
        ring = [end + r * (math.cos(k) * a + math.sin(k) * b)
                for k in np.linspace(0, 2 * math.pi, sides + 1)]
        for p, q in zip(ring, ring[1:]):
            out += [p, q]
    return np.asarray(out, float).reshape(-1, 3)


def tools_of(scene, obj) -> np.ndarray:
    """The tools along path `obj` as it stands, as line segments."""
    lead, tilt = angles(obj)
    along = ways(obj.shape, parts_at(scene, obj))
    return tool_segments(along, lead, tilt, TOOL_LENGTH)


# -- the tool and its centre point -------------------------------------------

TCP_VALUE = "TCP"
TOOLS_LAYER, TOOLS_COLOR = "Tools", (0.35, 0.75, 1.0)
# mm the marker runs back up the tool's axis: as long as the tools drawn
# along paths, so where the robot takes it onto one they lie as one
TCP_MARK = TOOL_LENGTH


def is_tcp(obj) -> bool:
    return (obj.kind == "curve"
            and user_text.value_of(obj.user_text, KEY) == TCP_VALUE)


def tcps(scene) -> list:
    return [o for o in scene.all() if is_tcp(o)]


def tcp_marker(tip, up, standoff: float = 0.0):
    """The marker of a tool centre point: a line from the point the tool
    works at, `standoff` beyond its `tip`, back up the axis through `up`.
    A line, so it turns and moves with the tool like any curve."""
    tip, up = np.asarray(tip, float), np.asarray(up, float)
    beam = tip - up
    length = float(np.linalg.norm(beam))
    if length < 1e-9:
        raise g.GeometryError("The two points are in one place.")
    beam /= length
    at = tip + standoff * beam
    return g.make_line(tuple(at), tuple(at - TCP_MARK * beam))


def beam_at(shapes, tip, near: float = 0.5):
    """The way a tool points out of `tip`, read off a round edge of its
    parts centred there, such as a nozzle's opening: that circle's axis,
    turned away from the middle of the tool. None where no circle is."""
    from OCP.GeomAbs import GeomAbs_CurveType
    tip = np.asarray(tip, float)
    best = None
    for shape in shapes:
        for e in g.edges_of(shape):
            ad = occ.edge_adaptor(occ.to_edge(e))
            if ad.GetType() != GeomAbs_CurveType.GeomAbs_Circle:
                continue
            c = ad.Circle()
            p, d = c.Location(), c.Axis().Direction()
            gap = float(np.linalg.norm(tip - (p.X(), p.Y(), p.Z())))
            if gap <= near and (best is None or gap < best[0]):
                best = (gap, np.array([d.X(), d.Y(), d.Z()], float))
    if best is None:
        return None
    lo, hi = _box(g.make_compound(list(shapes)))
    beam = best[1] / np.linalg.norm(best[1])
    middle = (np.asarray(lo, float) + np.asarray(hi, float)) / 2
    return beam if np.dot(beam, tip - middle) >= 0 else -beam


def tcp_of(obj) -> tuple:
    """(point, unit beam direction) of a tool centre point marker: where
    the tool works and the way it points, out of its tip."""
    start, end = g.sample_curve(obj.shape, 2)
    start, end = np.asarray(start, float), np.asarray(end, float)
    beam = start - end
    return start, beam / np.linalg.norm(beam)


def tcp_ring(obj, sides: int = 16) -> np.ndarray:
    """The ring at the top of a tool centre point's marker, square to the
    beam, where the tools along a path have theirs, as line segments end
    to end in pairs."""
    at, beam = tcp_of(obj)
    at = at - TCP_MARK * beam
    a = np.cross(beam, np.eye(3)[int(np.argmin(np.abs(beam)))])
    a /= np.linalg.norm(a)
    b = np.cross(beam, a)
    r = 0.15 * TOOL_LENGTH
    ring = [at + r * (math.cos(k) * a + math.sin(k) * b)
            for k in np.linspace(0, 2 * math.pi, sides + 1)]
    return np.asarray([p for pair in zip(ring, ring[1:]) for p in pair],
                      float)


# -- the workpiece frame -----------------------------------------------------

def frame_from(p1, p2, p3) -> tuple:
    """(origin, x, y, z) from three points the way a robot takes its user
    frame: the first is the origin, the second lies along x, the third on
    the plus y side of the xy plane."""
    o, a, b = (np.asarray(p, float) for p in (p1, p2, p3))
    x = a - o
    if np.linalg.norm(x) < 1e-6:
        raise g.GeometryError("Points 1 and 2 are in one place.")
    x /= np.linalg.norm(x)
    z = np.cross(x, b - o)
    if np.linalg.norm(z) < 1e-6 * max(1.0, float(np.linalg.norm(b - o))):
        raise g.GeometryError("The three points lie on one line.")
    z /= np.linalg.norm(z)
    return o, x, np.cross(z, x), z


def in_frame(frame, points) -> np.ndarray:
    """`points` as the robot reads them in the frame (origin, x, y, z)."""
    o, x, y, z = frame
    return (np.asarray(points, float).reshape(-1, 3) - o) @ np.stack(
        [x, y, z]).T
