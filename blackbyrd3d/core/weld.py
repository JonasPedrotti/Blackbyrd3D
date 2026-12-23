"""Weld seams: the lines a welding head on a robot arm runs along.

A seam is an ordinary curve that carries the user text Weld=Seam, so it is
saved, undone, flipped and exported like any other curve. It runs the way
the curve runs, and that is the way the head travels.
"""

from __future__ import annotations

import math

import numpy as np

from . import geometry as g
from . import occ
from . import user_text
from .tolerance import tol

KEY, VALUE = "Weld", "Seam"
LAYER, LAYER_COLOR = "Seams", (1.0, 0.4, 0.1)
GAP = 0.3                    # mm two parts may lie apart and still meet
FIT = 2.0                    # mm the rest of a seam may stand off
REACH = 0.25                 # mm beside a seam where its air is looked for


def is_seam(obj) -> bool:
    return (obj.kind == "curve"
            and user_text.value_of(obj.user_text, KEY) == VALUE)


def seams(scene) -> list:
    return [o for o in scene.all() if is_seam(o)]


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
    odd = 0
    for d in _PROBES:
        hit.Perform(gp_Lin(gp_Pnt(*map(float, p)), gp_Dir(*map(float, d))),
                    0.0, far)
        odd += hit.IsDone() and hit.NbPnt() % 2 == 1
    return odd >= 2


def _outside(solids, p, far: float) -> bool:
    return not any(_inside(s, p, far) for s in solids)


def open_way(frame, solids, past, reach: float, far: float):
    """The way out into the open from a point on a seam, between the parts
    in `solids`, or None. `frame` is (point, tangent, up) on the seam. The
    way is the middle of the air around the point, and only counts if
    a third of the lines from there, within 30 degrees of it, clear every
    part in `past`, as the head has to come in that way: in a bore they
    run into the far wall, and one that leaves through a hole is outvoted."""
    at, tangent, _up = (np.asarray(v, float) for v in frame)
    side = np.cross(tangent, np.eye(3)[int(np.argmin(np.abs(tangent)))])
    side /= np.linalg.norm(side)
    other = np.cross(tangent, side)
    air = []
    for k in range(24):
        a = 2 * math.pi * k / 24
        d = math.cos(a) * side + math.sin(a) * other
        if _outside(solids, at + reach * d, far):
            air.append(d)
    if not air:
        return None
    way = np.sum(air, axis=0)
    if np.linalg.norm(way) < 1e-9:
        return None
    way /= np.linalg.norm(way)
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
    """Whether a head can reach `curve` from outside: a seam buried between
    two parts, or inside a bore, is no seam. Asked at three places along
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
    modelled a hair off the other still has its seam there, and nowhere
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
    """Curves where two parts meet and there is room to weld them. The
    head has to come in past `others` as well, the rest of the assembly."""
    if _apart(a, b, GAP):
        return []
    (lo, hi) = _box(g.make_compound([a, b, *others]))
    size = math.dist(lo, hi) or 1.0
    # close beside the seam, well inside the thinnest sheet, or a probe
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
    return chains(found) if found else []


def lies_on(curve, other, gap: float = GAP) -> bool:
    """Whether `curve` runs along `other`, so it would be the same seam."""
    try:
        points = g.sample_curve(curve, 5)
    except g.GeometryError:
        return False
    return all(g.distance_point_to_shape(other, p) <= gap
               for p in points)

