"""Surfaces and solids written as the Rhino breps they are.

rhino3dm can make a brep of a box or of one untrimmed surface, not of
trimmed faces joined at their edges, so a brep is written in the layout
ON_Brep::Write gives it and decoded (see rhino_write). The shape is put
on NURBS first, its trimming curves with it, so every surface, edge and
trim is a NURBS Rhino keeps as it is, and the topology is copied across:
vertices, edges, then per face its loops of trims, each trim saying
which edge it runs along and which way.
"""

from __future__ import annotations

import uuid

import numpy as np
import rhino3dm as r3

from ..core import occ
from .rhino_write import (ANONYMOUS, Nested, anonymous, chunk, decoded,
                          doubles, encoded, integer, obj, _nurbs)

_BREP_CLASS = bytes.fromhex("c5dbb56060e6d311bfe40010830122f0")

# ON_BrepTrim::TYPE
_BOUNDARY, _MATED, _SEAM, _SINGULAR = 1, 2, 3, 4
# ON_BrepLoop::TYPE
_OUTER, _INNER = 1, 2
# ON_Surface::ISO: not, x = constant inside, y = constant inside, then the
# west, south, east and north sides
_NOT_ISO, _X_ISO, _Y_ISO, _W_ISO, _S_ISO, _E_ISO, _N_ISO = range(7)


def _ints(values) -> bytes:
    values = list(values)
    return integer(len(values)) + b"".join(integer(v) for v in values)


def _array(*parts) -> Nested:
    """An ON_Brep...Array or ON_CurveArray: version 1.0 in one byte."""
    return chunk(ANONYMOUS, b"\x10", *parts)


def _objects(items) -> Nested:
    parts = [integer(len(items))]
    for item in items:
        parts += [integer(1), encoded(item)]
    return _array(*parts)


def _surface(bs) -> r3.NurbsSurface:
    """A Geom_BSplineSurface as Rhino's NURBS surface."""
    from .rhino import _occ_knots_to_rhino
    bs = bs.Copy()
    if bs.IsUPeriodic():
        bs.SetUNotPeriodic()
    if bs.IsVPeriodic():
        bs.SetVNotPeriodic()
    nu, nv = bs.NbUPoles(), bs.NbVPoles()
    rational = bs.IsURational() or bs.IsVRational()
    ns = r3.NurbsSurface.Create(3, rational, bs.UDegree() + 1,
                                bs.VDegree() + 1, nu, nv)
    for i in range(nu):
        for j in range(nv):
            p, w = bs.Pole(i + 1, j + 1), bs.Weight(i + 1, j + 1)
            ns.Points[i, j] = r3.Point4d(p.X() * w, p.Y() * w, p.Z() * w, w)
    for knots, count, mult, n, target in (
            (bs.UKnot, bs.NbUKnots(), bs.UMultiplicity, nu, ns.KnotsU),
            (bs.VKnot, bs.NbVKnots(), bs.VMultiplicity, nv, ns.KnotsV)):
        flat = _occ_knots_to_rhino([knots(i + 1) for i in range(count)],
                                   [mult(i + 1) for i in range(count)])
        if len(flat) != len(target):
            raise ValueError("a periodic surface")
        for i, k in enumerate(flat):
            target[i] = k
    return ns


def _curve2d(bs2d) -> r3.NurbsCurve:
    """A Geom2d_BSplineCurve as a flat NURBS curve."""
    from .rhino import _occ_knots_to_rhino
    n = bs2d.NbPoles()
    nc = r3.NurbsCurve(2, True, bs2d.Degree() + 1, n)
    for i in range(n):
        p, w = bs2d.Pole(i + 1), bs2d.Weight(i + 1)
        nc.Points[i] = r3.Point4d(p.X() * w, p.Y() * w, 0.0, w)
    knots = _occ_knots_to_rhino(
        [bs2d.Knot(i + 1) for i in range(bs2d.NbKnots())],
        [bs2d.Multiplicity(i + 1) for i in range(bs2d.NbKnots())])
    if len(knots) != len(nc.Knots):
        raise ValueError("a periodic trim")
    for i, k in enumerate(knots):
        nc.Knots[i] = k
    return nc


def _poles(bs2d) -> np.ndarray:
    return np.array([(bs2d.Pole(i + 1).X(), bs2d.Pole(i + 1).Y())
                     for i in range(bs2d.NbPoles())])


def _slack(lo: float, hi: float) -> float:
    """ON_GetParameterTolerance: how far off a line Rhino still has a
    parameter on it."""
    eps = 2.220446049250313e-16
    return (hi - lo) * 8 * eps ** 0.5 + (abs(lo) + abs(hi)) * eps


def _straight(poles: np.ndarray, tol: float) -> bool:
    """ON_NurbsCurve::IsLinear: the poles on the line from the first to the
    last within tol, and never turning back along it."""
    a, b = poles[0], poles[-1]
    d = b - a
    length2 = float(d @ d)
    if not length2 > 0.0:
        return False
    d = d / length2
    t0 = 0.0
    for p in poles[1:-1]:
        if (p - a) @ (p - a) <= (p - b) @ (p - b):
            t = float((p - a) @ d)
            if t < -0.01:
                return False
        else:
            t = 1.0 + float((p - b) @ d)
            if t > 1.01:
                return False
        q = (1 - t) * a + t * b
        if np.linalg.norm(p - q) > tol:
            return False
        if t > t0 and t0 < 1.0:
            t0 = min(t, 1.0)
        if not t0 <= t <= 1.0 and \
                np.linalg.norm(q - ((1 - t0) * a + t0 * b)) > tol:
            return False
    return True


def _iso(bs2d, bounds) -> int:
    """Which side of the surface, or which line across it, a trim runs
    along, as ON_Surface::IsIsoparametric tells it: a brep whose trims say
    otherwise is not valid. Rhino counts only a straight trim, one whose
    poles never turn back."""
    poles = _poles(bs2d)
    (u0, u1, v0, v1), (du, dv) = bounds, np.ptp(poles, axis=0)
    along_v = du * (v1 - v0) < dv * (u1 - u0)
    axis, lo, hi = (0, u0, u1) if along_v else (1, v0, v1)
    least, most = poles[:, axis].min(), poles[:, axis].max()
    slack = _slack(lo, hi)
    width, length = (du, dv) if along_v else (dv, du)
    zero = 2.3283064365386963e-10       # ON_ZERO_TOLERANCE
    tol = zero if width < zero and 1024 * zero <= length else width
    for at, iso in ((lo, _W_ISO if along_v else _S_ISO),
                    (hi, _E_ISO if along_v else _N_ISO),
                    ((least + most) / 2, _X_ISO if along_v else _Y_ISO)):
        if at - slack < least and most < at + slack:
            return iso if _straight(poles, tol) else _NOT_ISO
    return _NOT_ISO


def _close_gaps(trims: list, bounds) -> None:
    """Have each trim of a loop start exactly where the one before it ends.
    The kernel lets them miss each other by the vertex's tolerance, Rhino
    does not. Where one runs along a line of the surface it stays on it."""
    from OCP.gp import gp_Pnt2d
    spans = np.array([bounds[1] - bounds[0], bounds[3] - bounds[2]])
    slack = np.array([_slack(*bounds[:2]), _slack(*bounds[2:])])
    level = []
    for c in trims:
        poles = _poles(c)
        flat = np.ptp(poles, axis=0) < slack
        for axis in np.nonzero(flat)[0].tolist():
            # right on the side it runs along, not a hair outside
            lo, hi = bounds[2 * axis:2 * axis + 2]
            at = poles[:, axis].mean()
            poles[:, axis] = next(
                (side for side in (lo, hi) if abs(at - side) < slack[axis]),
                at)
        if flat.any():
            for k, uv in enumerate(poles.tolist()):
                c.SetPole(k + 1, gp_Pnt2d(*uv))
        level.append(flat)
    for i, after in enumerate(trims):
        before = trims[i - 1]
        last = before.NbPoles()
        a, b = _poles(before)[-1], _poles(after)[0]
        if (np.abs(a - b) > 0.01 * spans).any():
            continue                    # a jump, not a gap
        meet = np.where(level[i - 1] == level[i], (a + b) / 2,
                        np.where(level[i - 1], a, b))
        before.SetPole(last, gp_Pnt2d(*meet.tolist()))
        after.SetPole(1, gp_Pnt2d(*meet.tolist()))


def brep_object(shape):
    """A face, shell, solid or compound of them as a Rhino brep, or None
    when it does not come out valid."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_Copy,
                                    BRepBuilderAPI_NurbsConvert)
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.Geom import Geom_TrimmedCurve
    from OCP.Geom2d import Geom2d_TrimmedCurve
    from OCP.Geom2dConvert import Geom2dConvert
    from OCP.GeomConvert import GeomConvert
    from OCP.TopAbs import (TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD,
                            TopAbs_REVERSED, TopAbs_VERTEX, TopAbs_WIRE)
    from OCP.TopExp import TopExp, TopExp_Explorer

    # without its display mesh: a face that is NURBS already and has one
    # comes out of the conversion with no surface, and reading it crashes
    bare = BRepBuilderAPI_Copy(shape, False, False).Shape()
    shape = BRepBuilderAPI_NurbsConvert(bare, True).Shape()
    vmap = occ.map_shapes(shape, TopAbs_VERTEX)
    emap = occ.map_shapes(shape, TopAbs_EDGE)

    vertices = []                       # [point, edges, tolerance]
    for i in range(1, vmap.Extent() + 1):
        v = occ.to_vertex(vmap.FindKey(i))
        p = BRep_Tool.Pnt_s(v)
        vertices.append([(p.X(), p.Y(), p.Z()), [], BRep_Tool.Tolerance_s(v)])

    curves3d, edges, edge_of = [], [], {}
    for i in range(1, emap.Extent() + 1):
        e = occ.to_edge(occ.to_edge(emap.FindKey(i)).Oriented(TopAbs_FORWARD))
        if BRep_Tool.Degenerated_s(e):
            continue
        first, last = BRep_Tool.Range_s(e)
        curve = BRep_Tool.Curve_s(e, first, last)
        if curve is None:
            return None
        bs = GeomConvert.CurveToBSplineCurve_s(
            Geom_TrimmedCurve(curve, first, last))
        if bs.IsPeriodic():
            bs.SetNotPeriodic()
        nc = _nurbs(bs)
        if nc is None:
            return None
        vi = (vmap.FindIndex(TopExp.FirstVertex_s(e)) - 1,
              vmap.FindIndex(TopExp.LastVertex_s(e)) - 1)
        index = len(edges)
        edge_of[i] = index
        for v in vi:
            vertices[v][1].append(index)
        domain = nc.Domain
        edges.append(dict(c3=len(curves3d), domain=(domain.T0, domain.T1),
                          vi=vi, ti=[], tol=BRep_Tool.Tolerance_s(e),
                          tips=(bs.StartPoint(), bs.EndPoint())))
        curves3d.append(nc)

    surfaces, curves2d, trims, loops, faces = [], [], [], [], []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = occ.to_face(exp.Current())
        exp.Next()
        flipped = face.Orientation() == TopAbs_REVERSED
        fwd = occ.to_face(face.Oriented(TopAbs_FORWARD))
        surface = BRep_Tool.Surface_s(fwd)
        if surface is None:
            return None
        bs = GeomConvert.SurfaceToBSplineSurface_s(surface)
        ns = _surface(bs)
        bounds = bs.Bounds()
        fi = len(faces)
        outer = BRepTools.OuterWire_s(fwd)
        wires = []
        wexp = TopExp_Explorer(fwd, TopAbs_WIRE)
        while wexp.More():
            wire = occ.to_wire(wexp.Current())
            wires.append((0 if wire.IsSame(outer) else 1, wire))
            wexp.Next()
        wires.sort(key=lambda w: w[0])
        li_of_face = []
        for inner, wire in wires:
            li = len(loops)
            loop_trims, along = [], []
            walk = BRepTools_WireExplorer(wire, fwd)
            while walk.More():
                e = walk.Current()
                walk.Next()
                reversed_ = e.Orientation() == TopAbs_REVERSED
                first, last = BRep_Tool.Range_s(e, fwd)
                pc = BRep_Tool.CurveOnSurface_s(e, fwd, first, last)
                if pc is None:
                    return None
                bs2d = Geom2dConvert.CurveToBSplineCurve_s(
                    Geom2d_TrimmedCurve(pc, first, last))
                if reversed_:
                    bs2d.Reverse()
                if bs2d.IsPeriodic():
                    bs2d.SetNotPeriodic()
                along.append((e, reversed_, bs2d))
            _close_gaps([bs2d for _, _, bs2d in along], bounds)
            for e, reversed_, bs2d in along:
                c2 = _curve2d(bs2d)
                domain = c2.Domain
                start = vmap.FindIndex(TopExp.FirstVertex_s(e, True)) - 1
                end = vmap.FindIndex(TopExp.LastVertex_s(e, True)) - 1
                ei = edge_of.get(emap.FindIndex(e))
                ti = len(trims)
                if ei is None:
                    kind = _SINGULAR
                    ei = -1
                else:
                    kind = (_SEAM if BRep_Tool.IsClosed_s(e, fwd)
                            else None)
                    edges[ei]["ti"].append(ti)
                    # an edge is only as good as its trims' ends: Rhino
                    # refuses a gap wider than the tolerance it is told
                    tips = edges[ei]["tips"][::-1 if reversed_ else 1]
                    edges[ei]["tol"] = max(edges[ei]["tol"], *(
                        1.01 * bs.Value(uv.X(), uv.Y()).Distance(tip)
                        for uv, tip in zip(
                            (bs2d.StartPoint(), bs2d.EndPoint()), tips)))
                trims.append(dict(c2=len(curves2d),
                                  domain=(domain.T0, domain.T1), ei=ei,
                                  vi=(start, end), rev=int(reversed_),
                                  kind=kind, iso=_iso(bs2d, bounds), li=li))
                curves2d.append(c2)
                loop_trims.append(ti)
            if not loop_trims:
                return None
            loops.append(dict(ti=loop_trims, kind=_INNER if inner else _OUTER,
                              fi=fi))
            li_of_face.append(li)
        faces.append(dict(li=li_of_face, si=len(surfaces), rev=int(flipped)))
        surfaces.append(ns)
    if not faces:
        return None
    for trim in trims:
        if trim["kind"] is None:
            trim["kind"] = (_MATED if len(edges[trim["ei"]]["ti"]) > 1
                            else _BOUNDARY)

    from OCP.Bnd import Bnd_Box
    box = Bnd_Box()
    occ.bbox_add(shape, box)
    lo_hi = box.Get()

    blob = obj(
        _BREP_CLASS, b"\x33",
        _objects(curves2d), _objects(curves3d), _objects(surfaces),
        _array(integer(len(vertices)), *(
            integer(i) + doubles(*p) + _ints(ei) + doubles(tol)
            for i, (p, ei, tol) in enumerate(vertices))),
        _array(integer(len(edges)), *(
            integer(i) + integer(e["c3"]) + integer(0) + doubles(*e["domain"])
            + integer(e["vi"][0]) + integer(e["vi"][1]) + _ints(e["ti"])
            + doubles(e["tol"]) + doubles(*e["domain"])
            for i, e in enumerate(edges))),
        _array(integer(len(trims)), *(
            integer(i) + integer(t["c2"]) + doubles(*t["domain"])
            + integer(t["ei"]) + integer(t["vi"][0]) + integer(t["vi"][1])
            + integer(t["rev"]) + integer(t["kind"]) + integer(t["iso"])
            + integer(t["li"]) + doubles(0.0, 0.0) + doubles(*t["domain"])
            + bytes(32) + doubles(0.0, 0.0)
            for i, t in enumerate(trims))),
        _array(integer(len(loops)), *(
            integer(i) + _ints(lp["ti"]) + integer(lp["kind"])
            + integer(lp["fi"]) for i, lp in enumerate(loops))),
        chunk(ANONYMOUS, b"\x11", integer(len(faces)), *(
            integer(i) + _ints(f["li"]) + integer(f["si"]) + integer(f["rev"])
            + integer(0) for i, f in enumerate(faces)),
            *(uuid.uuid4().bytes_le for _ in faces)),
        doubles(*lo_hi[:3]), doubles(*lo_hi[3:]),
        chunk(ANONYMOUS, bytes(len(faces))),
        chunk(ANONYMOUS, bytes(len(faces))),
        integer(0),
        anonymous(1, b"\x00"))
    geo = decoded(blob)
    if not isinstance(geo, r3.Brep) or not geo.IsValid:
        return None
    return geo
