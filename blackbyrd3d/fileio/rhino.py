"""Rhino .3dm import/export via rhino3dm.

Import: NURBS curves are converted exactly (poles/weights/knots); breps,
extrusions and NURBS surfaces come in as untrimmed NURBS faces; meshes are
sewn into shells. Layers (names/colors) and each object's Attribute User
Text are preserved both ways.

Export: curves as exact NURBS; hatches and texts as Rhino hatches and
texts (rhino_write); surfaces and solids as meshes (render meshes; exact
BREP export goes via STEP).
"""

from __future__ import annotations

import base64
import math
import os
import struct
import sys
import threading

import numpy as np
import rhino3dm as r3
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf

from ..core import blocks as shared, geometry, occ, user_text
from ..core.deferred import DeferredShape
from ..core.layers import PATH_SEPARATOR
from ..core.scene import GROUP_SEP, group_chain
from ..core.occ import (
    BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, Geom_BSplineCurve,
    TColStd_Array1OfInteger, TColStd_Array1OfReal, TColgp_Array1OfPnt,
    gp_Pnt,
)
from ..core.tessellate import tessellate
from ..utils.units import TO_MM, converted_note, rescale
from .obj import _shell_from_triangles
from .progress import Cancelled, Progress
# Safe to import at module level: the parallel importer only reaches back
# into this module from inside its functions.
from .rhino_hatch import read_hatch_patterns, system_pattern
from . import rhino_brep, rhino_write
from ..core.dimension import DimensionShape
from ..core.hatch import HatchShape
from ..core.text_object import TextShape
from . import rhino_parallel as _parallel
from .rhino_parallel import (MIN_PARALLEL_BYTES, _spawn_executable,
                             import_3dm_parallel, worker_count)

# Rhino's own numbering, read once here rather than looked up per object:
# 11759 objects is 11759 enum constructions otherwise.
_COLOR_FROM_OBJECT = int(r3.ObjectColorSource.ColorFromObject)
_COLOR_FROM_MATERIAL = int(r3.ObjectColorSource.ColorFromMaterial)
_COLOR_FROM_PARENT = int(r3.ObjectColorSource.ColorFromParent)
_MATERIAL_FROM_OBJECT = int(r3.ObjectMaterialSource.MaterialFromObject)
# Rhino's shine is 0..255, where 255 is a mirror.
MAX_SHINE = 255.0
# Our document units by the name of Rhino's unit system, both ways.
_OUR_UNITS = {"Millimeters": "mm", "Centimeters": "cm", "Meters": "m",
              "Inches": "in", "Feet": "ft"}
_RHINO_UNITS = {ours: getattr(r3.UnitSystem, theirs)
                for theirs, ours in _OUR_UNITS.items()}


# ------------------------------------------------------------------ knots

def _rhino_knots_to_occ(knots: list[float]):
    """Rhino knot list -> (distinct knots, multiplicities) with clamped ends."""
    distinct, mults = [], []
    for k in knots:
        if distinct and abs(k - distinct[-1]) < 1e-12:
            mults[-1] += 1
        else:
            distinct.append(k)
            mults.append(1)
    mults[0] += 1        # Rhino omits the superfluous end knots
    mults[-1] += 1
    return distinct, mults


def _occ_knots_to_rhino(distinct: list[float], mults: list[int]) -> list[float]:
    out = []
    for i, (k, m) in enumerate(zip(distinct, mults)):
        count = m - 1 if i in (0, len(distinct) - 1) else m
        out.extend([k] * count)
    return out


# ------------------------------------------------------------------ curves

def _r3_curve_to_shape(curve: r3.Curve):
    nc = curve if isinstance(curve, r3.NurbsCurve) else curve.ToNurbsCurve()
    n = len(nc.Points)
    degree = nc.Degree
    knots = [nc.Knots[i] for i in range(len(nc.Knots))]
    distinct, mults = _rhino_knots_to_occ(knots)

    clamped = (sum(mults) == n + degree + 1
               and mults[0] == degree + 1 and mults[-1] == degree + 1)
    if not clamped:
        # periodic or exotic curve: sample and interpolate
        t0, t1 = nc.Domain.T0, nc.Domain.T1
        samples = max(32, n * 4)
        pts = []
        for i in range(samples + 1):
            p = nc.PointAt(t0 + (t1 - t0) * i / samples)
            pts.append((p.X, p.Y, p.Z))
        if nc.IsClosed:
            return geometry.make_interp_curve(pts[:-1], closed=True)
        return geometry.make_interp_curve(pts)

    poles = TColgp_Array1OfPnt(1, n)
    weights = TColStd_Array1OfReal(1, n)
    rational = nc.IsRational
    for i in range(n):
        cp = nc.Points[i]     # rhino stores homogeneous (premultiplied) coords
        w = cp.W if rational and cp.W > 1e-12 else 1.0
        poles.SetValue(i + 1, gp_Pnt(cp.X / w, cp.Y / w, cp.Z / w))
        weights.SetValue(i + 1, w)
    k_arr = TColStd_Array1OfReal(1, len(distinct))
    m_arr = TColStd_Array1OfInteger(1, len(distinct))
    for i, (k, m) in enumerate(zip(distinct, mults), start=1):
        k_arr.SetValue(i, float(k))
        m_arr.SetValue(i, int(m))
    bs = Geom_BSplineCurve(poles, weights, k_arr, m_arr, degree, False)
    return BRepBuilderAPI_MakeEdge(bs).Edge()


def _shape_to_r3_curve(shape) -> r3.NurbsCurve | None:
    try:
        bs = geometry._edge_bspline(shape)
    except geometry.GeometryError:
        return None
    n = bs.NbPoles()
    degree = bs.Degree()
    # (dimension, rational, order, count) — the 2-arg ctor is non-rational
    nc = r3.NurbsCurve(3, True, degree + 1, n)
    for i in range(n):
        p = bs.Pole(i + 1)
        w = bs.Weight(i + 1)
        nc.Points[i] = r3.Point4d(p.X() * w, p.Y() * w, p.Z() * w, w)
    distinct = [bs.Knot(i + 1) for i in range(bs.NbKnots())]
    mults = [bs.Multiplicity(i + 1) for i in range(bs.NbKnots())]
    rhino_knots = _occ_knots_to_rhino(distinct, mults)
    if len(rhino_knots) != len(nc.Knots):
        return None
    for i, k in enumerate(rhino_knots):
        nc.Knots[i] = k
    return nc


# ---------------------------------------------------------------- surfaces

def _r3_surface_to_face(srf: r3.Surface):
    ns = srf if isinstance(srf, r3.NurbsSurface) else srf.ToNurbsSurface()
    from OCP.Geom import Geom_BSplineSurface
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TColStd import TColStd_Array2OfReal

    cu, cv = ns.Points.CountU, ns.Points.CountV
    du, dv = ns.Degree(0), ns.Degree(1)
    ku = [ns.KnotsU[i] for i in range(len(ns.KnotsU))]
    kv = [ns.KnotsV[i] for i in range(len(ns.KnotsV))]
    u_distinct, u_mults = _rhino_knots_to_occ(ku)
    v_distinct, v_mults = _rhino_knots_to_occ(kv)
    if (sum(u_mults) != cu + du + 1 or sum(v_mults) != cv + dv + 1):
        return None    # periodic surface; skip exact conversion

    poles = TColgp_Array2OfPnt(1, cu, 1, cv)
    weights = TColStd_Array2OfReal(1, cu, 1, cv)
    for i in range(cu):
        for j in range(cv):
            cp = ns.Points.GetControlPoint(i, j)   # homogeneous coords
            w = cp.W if cp.W > 1e-12 else 1.0
            poles.SetValue(i + 1, j + 1,
                           gp_Pnt(cp.X / w, cp.Y / w, cp.Z / w))
            weights.SetValue(i + 1, j + 1, w)

    def arr1(vals, integer=False):
        a = (TColStd_Array1OfInteger if integer
             else TColStd_Array1OfReal)(1, len(vals))
        for i, v in enumerate(vals, start=1):
            a.SetValue(i, int(v) if integer else float(v))
        return a

    surf = Geom_BSplineSurface(
        poles, weights, arr1(u_distinct), arr1(v_distinct),
        arr1(u_mults, True), arr1(v_mults, True), du, dv, False, False)
    return BRepBuilderAPI_MakeFace(surf, 1e-6).Face()


_MESH_CHUNK = 2048


def _reporting(items, report, lo: float, hi: float):
    """`items`, reporting progress across `lo`..`hi` as they go past.

    Wraps the iterator instead of indexing it: rhino3dm's vertex list is nearly
    twice as slow to index as to iterate, so the progress must not cost more
    than it is worth. The chunk grows with the mesh, keeping the number of
    updates bounded — reporting per face would outweigh the conversion.
    """
    total = len(items) or 1
    step = max(_MESH_CHUNK, total // 64)
    for i, item in enumerate(items):
        if i % step == 0:
            report(lo + (hi - lo) * i / total)
        yield item


def _r3_mesh_to_shape(mesh: r3.Mesh, as_mesh: bool = True, report=None,
                      arrays=None):
    """A Rhino mesh as a MeshShape (or a sewn shell).

    rhino3dm exposes no bulk accessor, so vertices and faces are both read one
    at a time in Python. The fence file's biggest mesh is 1.6 million faces —
    21 seconds in what was a single opaque call, with a frozen bar and a dead
    Cancel button. Vertices take roughly three times as long as faces, hence
    the lopsided split of the progress range.

    Iterate both lists; don't index them. `mesh.Faces[i]` re-resolves the
    `.Faces` property every time round, building a fresh list wrapper per face,
    and the vertex list is nearly twice as slow to index as to iterate. Doing
    it this way is about a fifth quicker than the version with no progress in
    it at all, so the bar costs nothing.
    """
    report = report or Progress()
    if arrays is not None and len(arrays[0]) == len(mesh.Vertices) \
            and len(arrays[1]) == len(mesh.Faces):
        # read from the file in one go (rhino_mesh_records); counts that
        # disagree mean they are some other mesh's, and are not used
        if as_mesh:
            return _mesh_shape(*arrays)
        verts, tris = arrays[0], _split_quads(arrays[1])
    else:
        verts = np.array([[v.X, v.Y, v.Z] for v in
                          _reporting(mesh.Vertices, report, 0.0, 0.7)], float)
        tris = []
        for f in _reporting(mesh.Faces, report, 0.7, 0.95):
            a, b, c, d = f
            tris.append((a, b, c))
            if d != c:
                tris.append((a, c, d))
    if as_mesh:
        from ..core.mesh import MeshShape
        # The file carries Rhino's own vertex normals, smoothed to whatever
        # weld angle the modeller chose, and they are not read. rhino3dm hands
        # them over one attribute at a time like everything else: 36us each,
        # 239 seconds for the 6.6 million of one survey object, on top of the
        # 313 the same object's vertices already cost. That is most of an
        # import spent on shading. They are worked out from the geometry
        # instead — see mesh_to_display, which welds by position and keeps the
        # edges the modeller made hard.
        return MeshShape(verts, np.asarray(tris, np.uint32), faceted=True)
    return _shell_from_triangles(verts, tris)


def _mesh_shape(verts: np.ndarray, quads: np.ndarray):
    """A MeshShape from a mesh's vertices and its (M, 4) faces, drawn
    faceted: a Rhino mesh is a modelled or measured surface whose every
    triangle is meant, not a smooth one approximated."""
    from ..core.mesh import MeshShape
    return MeshShape(verts, _split_quads(quads).astype(np.uint32),
                     faceted=True)


def _split_quads(quads: np.ndarray) -> np.ndarray:
    """(M, 4) faces as triangles: each as (a, b, c), and a quad's other
    half (a, c, d) straight after it, the order the face loop gives."""
    second = quads[:, 3] != quads[:, 2]
    rows = np.arange(len(quads)) + np.concatenate(
        ([0], np.cumsum(second)[:-1])).astype(np.int64)
    tris = np.empty((len(quads) + int(second.sum()), 3), np.int64)
    tris[rows] = quads[:, :3]
    tris[rows[second] + 1] = quads[second][:, [0, 2, 3]]
    return tris


# -------------------------------------------------------------------- breps

def _brep_edge_table(brep) -> dict:
    """{edge index: shape} for the brep's edges.

    Keyed by index rather than packed into a list because a face's trims
    name the edges they run along by index, and an edge that fails to
    convert must not shift the ones after it.
    """
    table = {}
    for i in range(len(brep.Edges)):
        try:
            table[i] = _r3_curve_to_shape(brep.Edges[i].ToNurbsCurve())
        except Exception:                                       # noqa: BLE001
            continue
    return table


def _brep_edge_context(brep):
    """(edges, boxes, table) shared by every face of one brep."""
    table = _brep_edge_table(brep)
    edges = [table[i] for i in sorted(table)]
    return edges, _edge_boxes(edges), table


def _face_from_loops(rface, surf, table: dict, vertices=None):
    """The face trimmed by the loops the file itself carries, or None.

    A loop that runs to a pole or walks a seam cannot be rebuilt from its
    3D edges alone (issue #34), so with the brep's vertices to hand those
    are built from their trims in the surface's own (u, v) instead. Every
    other face keeps the path it always had.
    """
    if vertices is not None and _loops_need_trims(rface):
        face = _face_from_trims(rface, surf, table, vertices)
        if face is not None:
            return face
    return _face_from_edge_loops(rface, surf, table)


def _loops_need_trims(rface) -> bool:
    """Does a loop run to a pole or walk a seam?

    A pole has no 3D edge, and the file marks its trim with edge index -1.
    A seam is one edge a loop walks twice, once on each side of it.
    """
    for li in range(len(rface.Loops)):
        loop = rface.Loops[li]
        seen = set()
        for ti in range(loop.TrimCount):
            ei = loop.Trims[ti].EdgeIndex
            if ei == -1 or ei in seen:
                return True
            seen.add(ei)
    return False


_TRIM_SAMPLES = 33
_TRIM_FIT = 1e-5          # how far a rebuilt trim may stray from its edge


def _face_from_trims(rface, surf, table: dict, vertices, tol=1e-6):
    """The face built from its trims in (u, v), or None.

    rhino3dm gives a face its surface, its trims in loop order, and each
    trim's 3D edge and direction, but not the 2D trim curves the file keeps.
    So the trims are rebuilt: each edge placed on the surface, and each
    loop's ambiguities settled by the loop itself.

    On a closed surface a point on the seam is two places in (u, v), one
    each side. An edge whose inside lies within the surface has one place
    only, and it anchors the loop. An edge on the seam, or one hugging it
    beside a pole, where either side fits the 3D edge, takes whichever side
    its anchored neighbour is on. A pole becomes an edge of no length that
    runs along the pinched side between the trims either side of it.

    Rhino writes outer loops anticlockwise in (u, v) and holes clockwise,
    so the face so built already knows which side of its boundary it is.
    """
    try:
        return _build_from_trims(rface, surf, table, vertices, tol)
    except Exception:                                       # noqa: BLE001
        return None


def _free_parameter(surf, uv, step=1e-3) -> int:
    """At a pole one parameter moves nothing: 0 for u, 1 for v."""
    u, v = uv
    u0, u1, v0, v1 = surf.Bounds()
    here = surf.Value(u, v)
    dv, du = (v1 - v0) * step, (u1 - u0) * step
    along_v = here.Distance(surf.Value(u, v + dv if v + dv <= v1 else v - dv))
    along_u = here.Distance(surf.Value(u + du if u + du <= u1 else u - du, v))
    return 1 if along_v < along_u else 0


def _place_trim(sas, surf, pts, closed, at_pole, tol, seed=None) -> list:
    """(u, v) of each 3D sample of one edge, by continuity from its middle.

    Where a sample lies exactly on the seam the projector ignores the hint
    and answers one side, so it takes its neighbour's side instead; where a
    sample sits on a pole, its free parameter comes from its neighbour, so
    the pole's own edge spans the pinched side properly.
    """
    from OCP.gp import gp_Pnt2d
    n = len(pts)
    mid = n // 2
    uv = [None] * n
    q = (sas.NextValueOfUV(seed, pts[mid], tol, 1e-3) if seed is not None
         else sas.ValueOfUV(pts[mid], tol))
    uv[mid] = (q.X(), q.Y())
    outward = ((range(mid + 1, n), -1), (range(mid - 1, -1, -1), 1))
    for rng, step in outward:
        for k in rng:
            q = sas.NextValueOfUV(gp_Pnt2d(*uv[k + step]), pts[k], tol, 1e-3)
            uv[k] = (q.X(), q.Y())
    for d, lo, hi in closed:
        half = (hi - lo) / 2
        for rng, step in outward:
            for k in rng:
                here, there = uv[k][d], uv[k + step][d]
                on_line = min(abs(here - lo), abs(here - hi)) < 1e-6 * (hi - lo) + 1e-9
                if on_line and abs(here - there) > half:
                    side = hi if there > lo + half else lo
                    uv[k] = tuple(side if j == d else uv[k][j] for j in (0, 1))
    for k, nb in ((0, 1), (n - 1, n - 2)):
        if at_pole[k == n - 1] or sas.IsDegenerated(pts[k], tol * 10):
            free = _free_parameter(surf, uv[k])
            fixed = list(uv[k])
            fixed[free] = uv[nb][free]
            uv[k] = tuple(fixed)
    return uv


def _trim_placements(sas, surf, pts, closed, at_pole, walked_twice, tol) -> list:
    """Every place this edge could lie in (u, v), first the likeliest.

    One, for an edge whose inside lies within the surface. Two, one each
    side, for an edge on the seam: judged in 3D, because beside a pole the
    seam parameter stops meaning anything, and taken as said for an edge
    the loop walks twice, which is a seam whatever its samples show. Two as
    well for an edge that fits either side of the seam as closely.
    """
    from OCP.gp import gp_Pnt2d
    n = len(pts)
    base = _place_trim(sas, surf, pts, closed, at_pole, tol)

    def off_line(d, lo):
        worst = 0.0
        for k in range(n):
            q = list(base[k])
            q[d] = lo
            worst = max(worst, pts[k].Distance(surf.Value(*q)))
        return worst

    seam = [d for d, lo, hi in closed if off_line(d, lo) < 1e-6]
    if not seam and walked_twice and closed:
        seam = [min(closed, key=lambda c: off_line(c[0], c[1]))[0]]
    if seam:
        # wholly on one side or wholly on the other: the sampler flips
        # between them along a seam, the two being one place
        out = []
        for d in seam:
            lo, hi = next((c[1], c[2]) for c in closed if c[0] == d)
            for side in (lo, hi):
                out.append([tuple(side if j == d else p[j] for j in (0, 1))
                            for p in base])
        return out

    def stray(uv):
        return max(pts[k].Distance(surf.Value(*uv[k])) for k in range(1, n - 1))

    fit = stray(base)
    out = [base]
    for d, lo, hi in closed:
        for side in (lo, hi):
            seed = list(base[n // 2])
            seed[d] = side
            alt = _place_trim(sas, surf, pts, closed, at_pole, tol, gp_Pnt2d(*seed))
            same = any(max(abs(a[0] - b[0]) + abs(a[1] - b[1])
                           for a, b in zip(alt, k)) < 1e-6 for k in out)
            if not same and stray(alt) <= max(fit * 10, 1e-6):
                out.append(alt)
    return out


def _settle_sides(items) -> None:
    """Give every edge in doubt the side its settled neighbour is on.

    A seam the loop walks twice lies on opposite sides on its two walks,
    which is what walking it twice means. A loop of nothing but seams and
    poles, a whole sphere say, has no neighbour settled to begin from, so
    one seam is put on one side and marked as chosen rather than known;
    `_loop_turns_rightly` swaps the choice if the loop comes out backwards.
    """
    n = len(items)
    for it in items:
        if "edge" in it:
            it["uv"] = it["places"][0]
            it["settled"] = len(it["places"]) == 1
            it["chosen"] = False

    def twin_of(k):
        ei = items[k]["edge"]
        return next((j for j, o in enumerate(items)
                     if j != k and o.get("edge") == ei and o["settled"]), None)

    todo = [k for k, it in enumerate(items) if "edge" in it and not it["settled"]]
    while todo:
        left = []
        for k in todo:
            it, before, after = items[k], items[(k - 1) % n], items[(k + 1) % n]
            twin = twin_of(k)
            if twin is not None:
                other = items[twin]["uv"][len(it["uv"]) // 2]
                it["uv"] = max(it["places"], key=lambda uv: float(
                    np.hypot(*np.subtract(uv[len(uv) // 2], other))))
                it["chosen"] = items[twin]["chosen"]
            elif "edge" in before and before["settled"]:
                want = _trim_ends(before, before["uv"])[1]
                it["uv"] = min(it["places"], key=lambda uv: float(
                    np.hypot(*np.subtract(_trim_ends(it, uv)[0], want))))
            elif "edge" in after and after["settled"]:
                want = _trim_ends(after, after["uv"])[0]
                it["uv"] = min(it["places"], key=lambda uv: float(
                    np.hypot(*np.subtract(_trim_ends(it, uv)[1], want))))
            else:
                left.append(k)
                continue
            it["settled"] = True
        if len(left) == len(todo):
            # nothing settled in reach: choose for the first, and go on
            first = items[left[0]]
            first["uv"], first["settled"], first["chosen"] = first["places"][0], True, True
            left = left[1:]
        todo = left
    _record_ends(items)


def _trim_ends(it, uv):
    """(start, end) in (u, v) in the direction the loop walks the trim."""
    return (uv[-1], uv[0]) if it["rev"] else (uv[0], uv[-1])


def _record_ends(items) -> None:
    for it in items:
        if "edge" in it:
            it["start"], it["end"] = _trim_ends(it, it["uv"])


def _loop_turns_rightly(items, outer: bool) -> None:
    """Rhino writes an outer loop anticlockwise in (u, v) and a hole
    clockwise. Where the sides were chosen rather than known, and the loop
    turns the wrong way, the choice was the other one: swap it."""
    if not any(it.get("chosen") for it in items if "edge" in it):
        return
    ring = []
    for it in items:
        if "edge" in it:
            uv = it["uv"][::-1] if it["rev"] else it["uv"]
            ring.extend(uv)
    xs, ys = np.array([p[0] for p in ring]), np.array([p[1] for p in ring])
    signed = 0.5 * float(np.sum(xs * np.roll(ys, -1) - np.roll(xs, -1) * ys))
    if (signed > 0) == outer:
        return
    for it in items:
        if "edge" in it and it.get("chosen"):
            other = [uv for uv in it["places"] if uv is not it["uv"]]
            if other:
                it["uv"] = other[0]
    _record_ends(items)


def _fit_trim(it, sas, surf, closed, tol, rounds=4):
    """The trim's curve on the surface through its samples, with more
    samples wherever it strays from the edge: an edge that skims the seam
    swings quickly in (u, v), and too few samples overshoot across it."""
    from OCP.Geom2dAPI import Geom2dAPI_Interpolate
    from OCP.gp import gp_Pnt2d
    from OCP.TColgp import TColgp_HArray1OfPnt2d
    from OCP.TColStd import TColStd_HArray1OfReal
    ad, ts, uv = it["curve"], list(it["ts"]), list(it["uv"])
    curve = None
    for _ in range(rounds + 1):
        n = len(ts)
        pts2 = TColgp_HArray1OfPnt2d(1, n)
        pars = TColStd_HArray1OfReal(1, n)
        for i in range(n):
            pts2.SetValue(i + 1, gp_Pnt2d(*uv[i]))
            pars.SetValue(i + 1, float(ts[i]))
        fit = Geom2dAPI_Interpolate(pts2, pars, False, 1e-9)
        fit.Perform()
        if not fit.IsDone():
            return None
        curve = fit.Curve()
        strays = []
        for i in range(n - 1):
            tm = 0.5 * (ts[i] + ts[i + 1])
            q = curve.Value(tm)
            if ad.Value(tm).Distance(surf.Value(q.X(), q.Y())) > _TRIM_FIT:
                strays.append(i)
        if not strays:
            return curve
        for i in reversed(strays):
            tm = 0.5 * (ts[i] + ts[i + 1])
            q = sas.NextValueOfUV(gp_Pnt2d(*uv[i]), ad.Value(tm), tol, 1e-3)
            m = [q.X(), q.Y()]
            for d, lo, hi in closed:
                if abs(m[d] - uv[i][d]) > (hi - lo) / 2:
                    m[d] = hi if uv[i][d] > lo + (hi - lo) / 2 else lo
            ts.insert(i + 1, tm)
            uv.insert(i + 1, tuple(m))
    return curve


def _build_from_trims(rface, surf, table, vertices, tol):
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepLib import BRepLib
    from OCP.Geom2d import Geom2d_Line, Geom2d_TrimmedCurve
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface
    from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import (TopoDS, TopoDS_Edge, TopoDS_Face,
                            TopoDS_Vertex, TopoDS_Wire)
    from OCP.gp import gp_Dir2d, gp_Pnt, gp_Pnt2d

    sas = ShapeAnalysis_Surface(surf)
    bb = BRep_Builder()
    loc = TopLoc_Location()
    u0, u1, v0, v1 = surf.Bounds()
    closed = [c for c in ((0, u0, u1) if surf.IsUClosed() else None,
                          (1, v0, v1) if surf.IsVClosed() else None) if c]
    made = {}

    def vertex(i):
        if i not in made:
            p = vertices[i].Location
            v = TopoDS_Vertex()
            bb.MakeVertex(v, gp_Pnt(p.X, p.Y, p.Z), tol)
            made[i] = v
        return made[i]

    face = TopoDS_Face()
    bb.MakeFace(face, surf, loc, tol)
    for li in range(len(rface.Loops)):
        loop = rface.Loops[li]
        trims = [loop.Trims[ti] for ti in range(loop.TrimCount)]
        # the file names its poles: every trim along one starts and ends there
        poles = {t.StartVertexIndex for t in trims if t.EdgeIndex == -1}
        walked = {}
        for t in trims:
            walked[t.EdgeIndex] = walked.get(t.EdgeIndex, 0) + 1
        items = []
        for t in trims:
            if t.EdgeIndex == -1:
                items.append({"pole": t.StartVertexIndex})
                continue
            src = table.get(t.EdgeIndex)
            if src is None:
                return None
            ad = BRepAdaptor_Curve(TopoDS.Edge_s(src))
            a, b = ad.FirstParameter(), ad.LastParameter()
            ts = np.linspace(a, b, _TRIM_SAMPLES)
            pts = [ad.Value(x) for x in ts]
            # the edge's own start and end, whichever way the loop walks it
            first, last = ((t.EndVertexIndex, t.StartVertexIndex) if t.IsReversed
                           else (t.StartVertexIndex, t.EndVertexIndex))
            items.append({
                "edge": t.EdgeIndex, "rev": t.IsReversed, "src": src,
                "curve": ad, "range": (a, b), "ts": ts,
                "first": first, "last": last,
                "places": _trim_placements(
                    sas, surf, pts, closed, (first in poles, last in poles),
                    walked[t.EdgeIndex] > 1, tol)})
        _settle_sides(items)
        _loop_turns_rightly(items, "Outer" in str(loop.LoopType))

        wire = TopoDS_Wire()
        bb.MakeWire(wire)
        built = {}
        n = len(items)
        for k, it in enumerate(items):
            if "pole" in it:
                before = next((items[(k - j) % n] for j in range(1, n)
                               if "edge" in items[(k - j) % n]), None)
                after = next((items[(k + j) % n] for j in range(1, n)
                              if "edge" in items[(k + j) % n]), None)
                if before is None or after is None:
                    continue
                p, q = np.array(before["end"]), np.array(after["start"])
                span = float(np.linalg.norm(q - p))
                if span < 1e-12:
                    continue
                line = Geom2d_Line(gp_Pnt2d(*p), gp_Dir2d(*(q - p)))
                e = TopoDS_Edge()
                bb.MakeEdge(e)
                bb.UpdateEdge(e, Geom2d_TrimmedCurve(line, 0.0, span), surf, loc, tol)
                bb.Range(e, 0.0, span)
                bb.Degenerated(e, True)
                pole = vertex(it["pole"])
                bb.Add(e, pole.Oriented(TopAbs_FORWARD))
                bb.Add(e, pole.Oriented(TopAbs_REVERSED))
                bb.Add(wire, e)
                continue
            curve = _fit_trim(it, sas, surf, closed, tol)
            if curve is None:
                return None
            ei = it["edge"]
            if ei not in built:
                a, b = it["range"]
                e = TopoDS_Edge()
                bb.MakeEdge(e, BRep_Tool.Curve_s(TopoDS.Edge_s(it["src"]), 0.0, 0.0), tol)
                bb.Range(e, a, b)
                bb.Add(e, vertex(it["first"]).Oriented(TopAbs_FORWARD))
                bb.Add(e, vertex(it["last"]).Oriented(TopAbs_REVERSED))
                built[ei] = (e, {}, (a, b))
            e, curves, _ = built[ei]
            curves["R" if it["rev"] else "F"] = curve
            bb.Add(wire, TopoDS.Edge_s(e.Reversed()) if it["rev"] else e)
        for e, curves, (a, b) in built.values():
            if "F" in curves and "R" in curves:
                # a seam: one curve for each side, as OpenCascade keeps one
                bb.UpdateEdge(e, curves["F"], curves["R"], surf, loc, tol)
            else:
                bb.UpdateEdge(e, next(iter(curves.values())), surf, loc, tol)
            bb.Range(e, a, b)
        bb.Add(face, wire)
    BRepLib.SameParameter_s(face, tol, True)
    area = geometry.surface_area(face)
    if not (geometry.is_valid(face) and np.isfinite(area) and area > 0):
        return None
    return face


def _face_from_edge_loops(rface, surf, table: dict):
    """The face trimmed by the loops the file itself carries, or None.

    `BrepFace.Loops` gives each boundary as trims in order, and every trim
    names the edge it runs along and whether the loop runs backwards along
    it. That is the trim the file meant, so there is nothing to work out:
    no searching for edges near the face, no projecting them onto the
    surface to see which stuck, and no splitting the untrimmed surface
    when the guess came up short.

    A seam is why the guessing could not be made to work. The loop walks
    the seam edge twice, once each way, so the boundary is not a set of
    distinct edges at all, and no amount of joining them end to end closes
    it. Only the trim's own direction tells the two passes apart.
    """
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    from OCP.TopoDS import TopoDS

    loops = rface.Loops
    if loops is None or len(loops) == 0:
        return None
    outer = None
    inner = []
    for li in range(len(loops)):
        loop = loops[li]
        mk = BRepBuilderAPI_MakeWire()
        walk = []
        for ti in range(loop.TrimCount):
            trim = loop.Trims[ti]
            edge = table.get(trim.EdgeIndex)
            if edge is None:
                return None                 # a trim we cannot follow
            occ_edge = geometry.occ.to_edge(edge)
            walk.append(TopoDS.Edge_s(occ_edge.Reversed()) if trim.IsReversed
                        else occ_edge)
            mk.Add(walk[-1])
        # MakeWire drops an edge it cannot reach and still says it is done
        whole = mk.IsDone() and len(geometry.edges_of(mk.Wire())) == len(walk)
        wire = mk.Wire() if whole else _wire_across_gaps(walk)
        if wire is None:
            return None
        if "Outer" in str(loop.LoopType):
            if outer is not None:
                return None                 # two outers is not one face
            outer = wire
        else:
            inner.append(wire)
    if outer is None:
        return None

    # Which side of the boundary the surface keeps is not written down, and
    # the wrong choice is the rest of the surface, which is valid and finite
    # when the surface is bounded. The patch's own extent is its boundary's;
    # the complement runs on to the surface's natural edge.
    lo, hi = geometry.bbox(outer)
    want = float(np.linalg.norm(np.subtract(hi, lo)))
    best = _trim_by_loops(surf, outer, inner, want)
    if best is None:
        # A flat face Rhino keeps as a surface measured in survey
        # coordinates has parameters in the millions, where its edges no
        # longer project onto it cleanly. Its plane takes the same trim.
        plane = _plane_of(surf)
        if plane is not None:
            best = _trim_by_loops(plane, outer, inner, want)
    return best


def _wire_across_gaps(edges):
    """The closed wire of `edges`, in loop order, whose ends miss each other
    by more than the kernel joins by itself, or None when they are further
    apart than a thousandth of the loop. Rhino joins edges across a gap as
    wide as their tolerance, which rhino3dm does not tell."""
    from OCP.ShapeExtend import ShapeExtend_WireData
    from OCP.ShapeFix import ShapeFix_Wire
    from OCP.TopAbs import TopAbs_REVERSED
    ends = [geometry.curve_endpoints(e) for e in edges]
    ends = [(b, a) if e.Orientation() == TopAbs_REVERSED
            else (a, b) for e, (a, b) in zip(edges, ends)]
    gap = max(float(np.linalg.norm(np.subtract(ends[i - 1][1], ends[i][0])))
              for i in range(len(ends)))
    lo, hi = geometry.bbox(geometry.make_compound(edges))
    if gap > 1e-3 * float(np.linalg.norm(np.subtract(hi, lo))):
        return None
    data = ShapeExtend_WireData()
    for e in edges:
        data.Add(e)
    fix = ShapeFix_Wire()
    fix.Load(data)
    fix.ClosedWireMode = True
    fix.FixConnected(1.01 * gap + 1e-7)
    wire = fix.Wire()
    wire.Closed(True)
    return wire


def _plane_of(surf):
    """The exact plane of a flat surface that is not one already, or None."""
    from OCP.Geom import Geom_Plane
    from OCP.GeomLib import GeomLib_IsPlanarSurface
    if isinstance(surf, Geom_Plane):
        return None
    try:
        flat = GeomLib_IsPlanarSurface(surf, 1e-7)
        return Geom_Plane(flat.Plan()) if flat.IsPlanar() else None
    except Exception:                                           # noqa: BLE001
        return None


def _trim_by_loops(surf, outer, inner, want):
    """`surf` trimmed by an outer wire and holes, on whichever side of the
    outer gives a face as wide as `want`, or None."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TopoDS import TopoDS
    best = None
    for flip in (False, True):
        try:
            rim = TopoDS.Wire_s(outer.Reversed()) if flip else outer
            mk = BRepBuilderAPI_MakeFace(surf, rim, True)
            if not mk.IsDone():
                continue
            for wire in inner:
                mk.Add(wire if flip else TopoDS.Wire_s(wire.Reversed()))
            fix = ShapeFix_Face(geometry.occ.to_face(mk.Face()))
            fix.Perform()
            face = fix.Face()
            if face is None or face.IsNull() or not geometry.is_valid(face):
                continue
            area = geometry.surface_area(face)
            if not (np.isfinite(area) and area > 1e-9):
                continue
            flo, fhi = geometry.bbox(face)
            off = abs(float(np.linalg.norm(np.subtract(fhi, flo))) - want)
        except Exception:                                       # noqa: BLE001
            continue
        if best is None or off < best[1]:
            best = (face, off)
    return best[0] if best is not None else None


def _split_face_by_edges(face, edges: list) -> list:
    """Split an untrimmed face with on-surface edges; [] if nothing cut."""
    from ..core.occ import BRepAlgoAPI_Splitter, TopTools_ListOfShape
    if not edges:
        return []
    args = TopTools_ListOfShape()
    args.Append(face)
    tools = TopTools_ListOfShape()
    for e in edges:
        tools.Append(e)
    sp = BRepAlgoAPI_Splitter()
    sp.SetArguments(args)
    sp.SetTools(tools)
    sp.SetFuzzyValue(1e-6)
    sp.Build()
    if not sp.IsDone():
        return []
    pieces = geometry.faces_of(sp.Shape())
    return pieces if len(pieces) > 1 else []


def _classify_by_mesh(pieces: list, mesh_shape, tol: float) -> list:
    """Keep split pieces whose centroid lies on the reference mesh."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from ..core.occ import BRepBuilderAPI_MakeVertex, gp_Pnt
    kept = []
    for piece in pieces:
        try:
            cx, cy, cz = geometry.centroid(piece)
            v = BRepBuilderAPI_MakeVertex(gp_Pnt(cx, cy, cz)).Vertex()
            d = BRepExtrema_DistShapeShape(v, mesh_shape)
            if d.IsDone() and d.Value() < tol:
                kept.append(piece)
        except Exception:
            continue
    return kept


def _group_closed_wires(edges: list) -> list:
    """Greedily join edges end-to-end into closed wires."""
    wires = []
    remaining = list(edges)
    while remaining:
        wire = geometry.join_curves([remaining.pop(0)])
        grown = True
        while grown:
            grown = False
            for e in list(remaining):
                try:
                    wire = geometry.join_curves([wire, e])
                    remaining.remove(e)
                    grown = True
                except geometry.GeometryError:
                    continue
        if geometry.is_closed_curve(wire):
            wires.append(wire)
    return wires


def _shape_box(shape, tol: float = 0.0):
    """(min, max) corners of a shape's bounding box, grown by `tol`. None if
    the box comes back void."""
    from OCP.Bnd import Bnd_Box
    box = Bnd_Box()
    try:
        geometry.occ.bbox_add(shape, box)
        if box.IsVoid():
            return None
        xn, yn, zn, xx, yx, zx = box.Get()
    except Exception:
        return None
    return (np.array([xn - tol, yn - tol, zn - tol]),
            np.array([xx + tol, yx + tol, zx + tol]))


class _EdgeBoxes:
    """Bounding boxes of a brep's edges, with a sorted view for containment.

    Unpacks like the `(los, his)` pair it used to be. The extra machinery
    exists because even the vectorised sweep is paid once per face: on a
    19105-face cab the compare over 48k boxes plus rebuilding the survivor
    list cost ~2 ms per face, 40% of converting one. `contained` instead
    binary-searches boxes sorted by their least x — a contained box starts
    inside the target's x-span, so only that slice is compared — and hands
    back original-order indices so the caller's edge list stays aligned.
    """

    def __init__(self, los, his):
        self.los = los
        self.his = his
        self._order = None      # built on first containment query

    def __iter__(self):
        return iter((self.los, self.his))

    def __getitem__(self, i):
        return (self.los, self.his)[i]

    def contained(self, lo, hi) -> np.ndarray:
        """Indices of boxes lying wholly inside [lo, hi], ascending.

        An unmeasurable (infinite) box is never contained — same answer the
        full sweep gave, since -inf sits below any target corner.
        """
        if self._order is None:
            self._order = np.argsort(self.los[:, 0], kind="stable")
            self._slos = self.los[self._order]
            self._shis = self.his[self._order]
        # A contained box has lo[0] <= slos_x and shis_x <= hi[0], and
        # slos_x <= shis_x ties both to the target's x-span.
        i0 = np.searchsorted(self._slos[:, 0], lo[0], "left")
        i1 = np.searchsorted(self._slos[:, 0], hi[0], "right")
        sub = slice(i0, i1)
        keep = (np.all(self._slos[sub] >= lo, axis=1)
                & np.all(self._shis[sub] <= hi, axis=1))
        found = self._order[sub][keep]
        found.sort()
        return found


def _edge_boxes(edges: list) -> _EdgeBoxes:
    """Bounding boxes of `edges` as one (min, max) pair of (N, 3) arrays.

    Arrays rather than N small boxes because the prune below runs once per
    face: at fence scale — 7921 faces, 12688 edges — a per-edge comparison in
    Python is a hundred million calls, which is its own hang. An edge whose
    box can't be measured gets an infinite one, so it overlaps everything and
    is never pruned; a prefilter may only discard what it is sure about.
    """
    los, his = [], []
    for e in edges:
        box = _shape_box(e)
        if box is None:
            los.append([-np.inf] * 3)
            his.append([np.inf] * 3)
        else:
            los.append(box[0])
            his.append(box[1])
    return _EdgeBoxes(np.array(los, float).reshape(-1, 3),
                      np.array(his, float).reshape(-1, 3))


def _edges_near(face, edges: list, boxes, tol: float) -> list:
    """The edges whose bounding box comes within `tol` of `face`'s.

    Both ways of trimming a face — projecting edges onto its surface, and
    splitting it with them — cost time per edge, and each runs once per face,
    so handing them the whole brep's edge list makes import quadratic. That is
    fatal on set-design polysurfaces: one 7921-face fence in a 921 MB file
    meant about 1.1 billion surface projections.

    Discarding by box is sound for both. An edge every sample of which
    projects onto the surface within `tol` lies inside the surface's box grown
    by `tol`; and an edge whose box misses the face's cannot cut it. `boxes`
    comes from `_edge_boxes`, computed once per brep.
    """
    target = _shape_box(face, tol)
    if target is None or not edges:
        return edges                      # can't prune; test everything
    lo, hi = target
    los, his = boxes
    keep = np.all((los <= hi) & (his >= lo), axis=1)
    # Indexing the few survivors beats walking all N edges in a zip.
    return [edges[i] for i in np.flatnonzero(keep)]


def _edges_bounding(face, edges: list, boxes, tol: float) -> list:
    """The edges that could be trims of `face` — box contained in its own.

    Stronger than `_edges_near`, and sound for this use: a trim loop lies
    within the surface it bounds, so an edge running past the surface's extent
    bounds something else. On the fence that is most of them — a rail spanning
    the run overlaps every panel's box but belongs to none.
    """
    target = _shape_box(face, tol)
    if target is None or not edges:
        return edges
    lo, hi = target
    return [edges[i] for i in boxes.contained(lo, hi)]


def _edges_cutting(face, surf, edges: list, boxes, tol: float) -> list:
    """The edges that could split `face` — reaching it, and lying on it.

    `_split_face_by_edges` wants on-surface edges, but was handed the brep's
    whole list: a single boolean against ~2900 unrelated edges took 62 seconds,
    which across the fence is most of a working day. Looser than
    `_edges_bounding` on purpose — an edge that overruns the surface's extent
    is no trim of it but does still cut it.
    """
    return _edges_on_surface(surf, _edges_near(face, edges, boxes, tol), tol)


def _edges_on_surface(surf, edges: list, tol: float) -> list:
    """The subset of edges lying on `surf` (sampled projection test).

    Costs a handful of projections per edge, so callers pass only the edges
    that could bound the face — see `_edges_bounding`. The projector is built
    once and re-aimed per sample: constructing the extrema solver is the
    expensive part, and it depends only on the surface.
    """
    on = []
    projector = None
    for e in edges:
        try:
            ad = geometry.occ.edge_adaptor(geometry.occ.to_edge(e))
        except Exception:
            continue
        t0, t1 = ad.FirstParameter(), ad.LastParameter()
        hit = True
        for i in range(6):
            p = ad.Value(t0 + (t1 - t0) * i / 5)
            if projector is None:
                projector = GeomAPI_ProjectPointOnSurf(p, surf)
            else:
                projector.Perform(p)
            if projector.NbPoints() == 0 or projector.LowerDistance() > tol:
                hit = False
                break
        if hit:
            on.append(e)
    return on


def _trimmed_face(surf, edges: list):
    """Build an exactly trimmed face from a surface and its boundary edges.

    Rhino .3dm keeps 2D trim pcurves, but rhino3dm does not expose them, so
    the loops are rebuilt from the brep's 3D edges and OCCT projects them
    back onto the surface. Periodic surfaces (cylinders/cones) treat extra
    loops as further boundaries; bounded surfaces treat them as holes.
    """
    import numpy as np
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.GeomAdaptor import GeomAdaptor_Surface
    from OCP.ShapeFix import ShapeFix_Face

    wires = _group_closed_wires(edges)
    if not wires:
        return None
    try:
        ga = GeomAdaptor_Surface(surf)
        periodic = ga.IsUPeriodic() or ga.IsVPeriodic()

        def diag(w):
            (mn, mx) = geometry.bbox(w)
            return float(np.linalg.norm(np.subtract(mx, mn)))

        wires.sort(key=diag, reverse=True)

        def attempt(flip_outer):
            outer = geometry.occ.to_wire(geometry.to_wire(wires[0]))
            if flip_outer:
                outer = geometry.occ.to_wire(outer.Reversed())
            mk = BRepBuilderAPI_MakeFace(surf, outer, True)
            if not mk.IsDone():
                return None
            # On a bounded surface the extra loops are holes and run
            # opposite the outer; on a periodic surface they are further
            # boundary loops of the band and keep their orientation.
            for w in wires[1:]:
                wire = geometry.occ.to_wire(geometry.to_wire(w))
                if not periodic:
                    wire = geometry.occ.to_wire(wire.Reversed())
                if flip_outer:
                    wire = geometry.occ.to_wire(wire.Reversed())
                mk.Add(wire)
            fix = ShapeFix_Face(geometry.occ.to_face(mk.Face()))
            fix.Perform()
            face = fix.Face()
            if face is None or face.IsNull() or not geometry.is_valid(face):
                return None
            area = geometry.surface_area(face)
            if not np.isfinite(area) or area <= 1e-9:
                return None
            return face

        # The loop's winding relative to the surface UV is unknown, so the
        # trimmed region may come out as the infinite complement (reversed
        # normal, invalid). Retry with the outer boundary reversed.
        return attempt(False) or attempt(True)
    except Exception:
        return None


def _face_shapes(brep, fi: int, occ_edges: list, edge_boxes,
                 edge_table: dict | None = None) -> list:
    """One face of a Rhino brep as [shapes] — exactly trimmed when the trim
    can be rebuilt, its render mesh when it cannot.

    The loop body of `_import_brep`, split out so the parallel importer can
    convert a face range with a shared edge table: a 19105-face unioned
    polysurface is otherwise one worker's problem for two minutes while the
    rest of the pool watches (GitHub #5).
    """
    from OCP.BRep import BRep_Tool
    rface = brep.Faces[fi]
    try:
        face = _r3_surface_to_face(rface.ToNurbsSurface())
    except Exception:
        face = None
    if face is None:
        mesh = _face_mesh_shape(rface)
        return [mesh] if mesh is not None else []

    (mn, mx) = geometry.bbox(face)
    span = float(np.linalg.norm(np.subtract(mx, mn)))
    tol = max(span * 0.02, 1e-4)

    # Only edges that can reach this face can bound or cut it, and both
    # ways of trimming below cost time per edge. Prune once, use twice.
    etol = max(span * 1e-4, 1e-6)

    surf = BRep_Tool.Surface_s(geometry.occ.to_face(face))

    # Best path: the trim the file already describes. Everything below it
    # is here for the faces whose loops cannot be followed.
    if edge_table:
        from_loops = _face_from_loops(brep.Faces[fi], surf, edge_table,
                                      brep.Vertices)
        if from_loops is not None:
            return [from_loops]

    # Next best: rebuild the exact trim from the brep's 3D edges
    # that lie on this face's surface. Works with no render mesh and
    # for any face count, unlike the split-and-classify fallback.
    boundary = _edges_on_surface(
        surf, _edges_bounding(face, occ_edges, edge_boxes, etol), etol)
    exact = _trimmed_face(surf, boundary) if boundary else None
    if exact is not None:
        return [exact]

    pieces = _split_face_by_edges(
        face, _edges_cutting(face, surf, occ_edges, edge_boxes, etol))
    if not pieces:
        return [face]
    # trimmed face: resolve which pieces are real
    resolved = None
    mesh = _face_mesh_shape(rface)
    if mesh is not None:
        kept = _classify_by_mesh(pieces, mesh, tol)
        if kept:
            resolved = kept
    if resolved is None:
        resolved = [mesh] if mesh is not None else [face]
    return resolved


def _import_brep(brep, report=None) -> list:
    """Faces of a Rhino brep as OCC faces, recovering trims when possible."""
    report = report or Progress()
    occ_edges, edge_boxes, edge_table = _brep_edge_context(brep)
    faces = []
    total = len(brep.Faces)
    # A handful of faces goes by too fast to read; naming them just makes the
    # label flicker. On a polysurface that *is* the import, it's the only sign
    # anything is happening.
    detail = total >= 25
    for fi in range(total):
        # per face, not per object: one polysurface can be the whole import
        report(fi / total,
               f"{report.label} — face {fi + 1} of {total}" if detail else "")
        faces.extend(_face_shapes(brep, fi, occ_edges, edge_boxes,
                                  edge_table))

    return _assemble_faces(faces)


def _assemble_faces(faces) -> list:
    """Turn one brep's converted faces into scene shapes.

    A face that can't be rebuilt exactly falls back to its render mesh, and a
    MeshShape is not a TopoDS_Shape — OCC won't sew one or even put it in a
    compound. So keep the two apart rather than letting a single unconvertible
    face crash the whole brep: sew the real faces, and return the mesh
    fallbacks beside them as one mesh object (a brep is one Rhino object)."""
    from ..core.mesh import MeshShape, merge
    faces = [f for f in faces if f is not None and not f.IsNull()]
    meshes = [f for f in faces if isinstance(f, MeshShape)]
    brep_faces = [f for f in faces if not isinstance(f, MeshShape)]

    out = []
    if len(brep_faces) == 1:
        # a face can close on itself, a sphere's round its seam and poles,
        # and that is a solid as surely as a sewn shell is (#34)
        from OCP.BRep import BRep_Builder
        from OCP.TopoDS import TopoDS_Shell
        shell = TopoDS_Shell()
        builder = BRep_Builder()
        builder.MakeShell(shell)
        builder.Add(shell, brep_faces[0])
        solid = _shell_to_solid(shell)
        out.append(solid if geometry.shape_kind(solid) == "solid"
                   else brep_faces[0])
    elif brep_faces:
        from ..core.occ import BRepBuilderAPI_Sewing
        import numpy as np
        # sew tolerance scaled to model size: NURBS-approximated shared edges
        # rarely match to 1e-6, which would leave watertight shells open
        box = geometry.make_compound(brep_faces)
        (mn, mx) = geometry.bbox(box)
        span = float(np.linalg.norm(np.subtract(mx, mn)))
        sew = BRepBuilderAPI_Sewing(max(span * 1e-5, 1e-6))
        for f in brep_faces:
            sew.Add(f)
        sew.Perform()
        out.append(_shell_to_solid(sew.SewedShape()))
    if meshes:
        out.append(meshes[0] if len(meshes) == 1 else merge(meshes))
    return out


def _shell_to_solid(shape):
    """Promote a closed shell to a solid; return `shape` unchanged if open
    or already a solid.

    The solid is turned the right way out before it is handed back. Faces
    are rebuilt one at a time and each is oriented on its own evidence, so
    a whole sewn shell can come out consistently inside in, and OpenCascade
    reports that as a negative volume. It showed up in Properties as
    `Volume: -0.041 mm³`, but outward is also what booleans, offsets and
    shading read to tell inside from outside, so it is not only a display
    fault. 58 of the 61 solids in one openNURBS sample arrived inverted.
    """
    if shape is None or shape.IsNull():
        return shape
    if shape.ShapeType() == geometry.occ.SHELL:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.TopAbs import TopAbs_State
        from OCP.TopoDS import TopoDS
        shell = geometry.occ.to_shell(shape)
        # measured, not read off the shell's flag: sewing does not always
        # set it, and a watertight import then stayed open (#34)
        from OCP.BRep import BRep_Tool
        if BRep_Tool.IsClosed_s(shell):
            try:
                mk = BRepBuilderAPI_MakeSolid(shell)
                if mk.IsDone():
                    solid = mk.Solid()
                    # A point infinitely far away is outside anything. When
                    # the solid says it is inside, the solid is inside out.
                    # Cheaper than integrating the volume to find out, which
                    # on a real NURBS solid costs a few hundred milliseconds.
                    where = BRepClass3d_SolidClassifier(solid)
                    where.PerformInfinitePoint(1e-7)
                    if where.State() == TopAbs_State.TopAbs_IN:
                        solid = TopoDS.Solid_s(solid.Reversed())
                    if geometry.is_valid(solid):
                        return solid
            except Exception:
                pass
    return shape


def _face_mesh_shape(rface):
    """The face's render mesh as a sewn OCC shell (None if absent)."""
    try:
        mesh = rface.GetMesh(r3.MeshType.Any)
        if mesh is None or len(mesh.Vertices) == 0:
            return None
        return _r3_mesh_to_shape(mesh)
    except Exception:
        return None


# ------------------------------------------------------------------- import

def _worth_parallelising(path: str) -> bool:
    """Spawning a reader costs a couple of seconds; a small file does not."""
    if worker_count() < 2 or _spawn_executable() is None:
        return False
    try:
        return os.path.getsize(path) >= MIN_PARALLEL_BYTES
    except OSError:
        return False


# What the appearance of one layer amounts to, and all a reader needs to
# make it: everything in a row bar the working out about the branch.
_APPEARANCE = ("name", "path", "color", "visible", "locked", "print_width",
               "print_color")


def read_layers(model) -> dict:
    """{layer index: {name, path, color, material, visible, locked, chain}} —
    plain data, so it can cross a pipe.

    Visible and Locked ride along because a working Rhino file keeps its
    reference and construction layers switched off; ignoring the flags put
    everything on show (GitHub #5). They are each layer's *own* switch,
    not the one it is currently showing: Rhino switches a parent off by
    switching its children off with it and keeps what each layer would be
    on its own, and it is that which has to come back, or switching the
    parent on again leaves its children off.

    `path` is what the file really calls a layer, "Walls::Interior", and
    `chain` is that path as appearances, the top of the branch first and
    the layer itself last. A name on its own cannot say which layer is
    meant, because two branches may each hold an Interior (#6), and the
    chain is what lets a reader make a parent that carries no objects of
    its own and so would never otherwise be mentioned.
    """
    layers = {}
    index_of = {}
    parent_of = {}
    for i in range(len(model.Layers)):
        layer = model.Layers[i]
        c = layer.Color
        layers[layer.Index] = {
            "name": layer.Name,
            "color": (c[0] / 255.0, c[1] / 255.0, c[2] / 255.0),
            "material": layer.RenderMaterialIndex,
            "visible": bool(layer.GetPersistentVisibility()),
            "locked": bool(layer.GetPersistentLocking()),
            # Rhino's PlotWeight is mm; 0 is the device default and a negative
            # is a pen that does not plot, neither of which we carry, so both
            # land on our own default of 0.
            "print_width": max(0.0, float(layer.PlotWeight)),
            # what Rhino prints the layer in, black unless it was set
            "print_color": tuple(v / 255.0 for v in layer.PlotColor[:3]),
        }
        index_of[str(layer.Id)] = layer.Index
        parent_of[layer.Index] = str(layer.ParentLayerId)

    branches = {}
    for index in layers:
        branch = [index]
        up = index_of.get(parent_of[index])
        # `not in branch` rather than trusting the file: a parent chain
        # that comes round on itself would hang the read, and a short
        # answer is a better one than none.
        while up is not None and up not in branch:
            branch.append(up)
            up = index_of.get(parent_of[up])
        branch.reverse()
        branches[index] = branch
        layers[index]["path"] = PATH_SEPARATOR.join(
            layers[i]["name"] for i in branch)
    for index, branch in branches.items():
        layers[index]["chain"] = tuple(
            {k: layers[i][k] for k in _APPEARANCE} for i in branch)
    return layers


def layer_chains(layers: dict) -> list:
    """Every layer of read_layers as its chain, in the file's order."""
    return [layers[index]["chain"] for index in sorted(layers)]


def read_materials(model) -> dict:
    """{material index: {color, opacity, roughness, metallic}}.

    Rendered mode has always read opacity, gloss and metal off an object's
    material; no import ever gave it one, so a file that carries its colour on
    its materials — which is how you would colour anything meant to be
    rendered — arrived with every object the colour of its layer (#4).

    Plain data, like the layers, so it can cross the pipe once instead of
    riding along with every object that uses it.
    """
    materials = {}
    for i in range(len(model.Materials)):
        mat = model.Materials[i]
        c = mat.DiffuseColor
        materials[i] = {
            "color": (c[0] / 255.0, c[1] / 255.0, c[2] / 255.0),
            "opacity": 1.0 - _clamp(mat.Transparency),
            # Rhino's shine runs to 255 and means the opposite of roughness.
            "roughness": 1.0 - _clamp(mat.Shine / MAX_SHINE),
            "metallic": _clamp(mat.Reflectivity),
        }
    return materials


def _clamp(value: float) -> float:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def _plot_pen(attrs, layer: dict, color, parent: dict | None) -> tuple:
    """(print colour, print width in mm) an object plots with in Rhino."""
    layer_color = layer.get("print_color", (0.0, 0.0, 0.0))
    layer_width = layer.get("print_width", 0.0)
    source = str(attrs.PlotColorSource).rsplit(".", 1)[-1]
    if source == "PlotColorFromObject":
        plot_color = tuple(v / 255.0 for v in attrs.PlotColor[:3])
    elif source == "PlotColorFromDisplay":
        plot_color = tuple(color or layer.get("color") or layer_color)
    elif source == "PlotColorFromParent" and parent is not None:
        plot_color = parent.get("print_color", layer_color)
    else:
        plot_color = layer_color
    source = str(attrs.PlotWeightSource).rsplit(".", 1)[-1]
    if source == "PlotWeightFromObject":
        plot_width = max(0.0, float(attrs.PlotWeight))
    elif source == "PlotWeightFromParent" and parent is not None:
        plot_width = parent.get("print_width", layer_width)
    else:
        plot_width = layer_width
    return tuple(float(v) for v in plot_color), float(plot_width)


def object_appearance(attrs, layers: dict, materials: dict,
                      parent: dict | None = None) -> dict:
    """How one object should look: {layer, layer_color, color, material}.

    `color` is an override and is None when the layer decides, which is the
    common case and keeps a drawing's objects following their layer the way
    they do in Rhino. Shared with the parallel importer, which resolves this
    in the worker: the two paths disagreeing would be worse than either being
    wrong.

    `parent` is the appearance of the block instance this object was placed
    by, if any. Inside a block a member can say its colour comes from its
    parent, which is how one definition gets placed in several colours; with
    no parent to ask, that source used to read as "no override" and the
    instance's colour was thrown away.
    """
    layer = layers.get(attrs.LayerIndex, {})
    index = attrs.MaterialIndex \
        if int(attrs.MaterialSource) == _MATERIAL_FROM_OBJECT \
        else layer.get("material", -1)
    material = materials.get(index)

    source = int(attrs.ColorSource)
    color = None
    if source == _COLOR_FROM_OBJECT:
        c = attrs.ObjectColor
        color = (c[0] / 255.0, c[1] / 255.0, c[2] / 255.0)
    elif source == _COLOR_FROM_MATERIAL and material is not None:
        color = material["color"]
    elif source == _COLOR_FROM_PARENT and parent is not None:
        # the instance's own colour, or its layer's if it has none — either
        # way the member follows the instance and not its own layer
        color = parent["color"] or parent["layer_color"]

    # A member of a hidden instance is hidden with it, however the member's
    # own flag reads inside the definition.
    visible = bool(attrs.Visible)
    if parent is not None:
        visible = visible and parent.get("visible", True)

    plot_color, plot_width = _plot_pen(attrs, layer, color, parent)
    return {"layer": layer.get("name"), "layer_color": layer.get("color"),
            # what it prints with: Rhino resolves these on their own,
            # from the layer, the object, its display colour or its block
            "print_color": plot_color, "print_width": plot_width,
            # The branch the layer sits in, so a reader can make the whole
            # of it. Two layers may share a name (#6); only the path says
            # which one an object is on.
            "layer_chain": layer.get("chain", ()),
            "layer_visible": layer.get("visible", True),
            "layer_locked": layer.get("locked", False),
            "layer_print_width": layer.get("print_width", 0.0),
            "color": color, "material": _shading(material),
            "visible": visible,
            # the object's own; a piece of a block is given its block's
            # as well by instance_to_objects
            "user_text": user_text_of(attrs),
            "group": group_of(attrs)}


# The file's groups (read_groups): each as the outermost group it sits in,
# and how many objects each holds, which is how nesting is read.
_GROUPS: dict = {}
_GROUP_SIZES: dict = {}


def read_groups(model) -> dict:
    """{group index: the outermost group holding it}, as a key.

    A click in Rhino selects a nested group's outermost one, so every group
    that shares an object with another goes under one outermost group: in
    a file whose groups nest, that is the outermost. The groups an object
    sits in within it come after, the largest first (group_of).
    """
    parent = {}
    _GROUP_SIZES.clear()

    def root(g):
        while parent.setdefault(g, g) != g:
            parent[g] = parent[parent[g]]
            g = parent[g]
        return g

    for obj in model.Objects:
        groups = list(obj.Attributes.GetGroupList() or [])
        for g in groups:
            _GROUP_SIZES[g] = _GROUP_SIZES.get(g, 0) + 1
        for g in groups[1:]:
            a, b = root(groups[0]), root(g)
            if a != b:
                parent[max(a, b)] = min(a, b)
        if groups:
            root(groups[0])
    return {g: f"3dm-group-{root(g)}" for g in parent}


def group_of(attrs) -> str | None:
    """The groups an object sits in, outermost first, as its group_id."""
    groups = list(attrs.GetGroupList() or [])
    if not groups or not _GROUPS:
        return None
    outer = _GROUPS.get(groups[0])
    if outer is None:
        return None
    inner = sorted(groups, key=lambda g: (-_GROUP_SIZES.get(g, 0), g))
    chain = [outer] + [f"3dm-group-{g}" for g in inner]
    return GROUP_SEP.join(dict.fromkeys(chain))


def fresh_groups(items: list) -> list:
    """`items` with the file's group keys swapped for ids of this import's
    own, so the same file brought in twice does not merge its groups."""
    import uuid
    fresh = {}
    for _name, _shape, meta in items:
        key = meta.get("group")
        if key is not None:
            parts = []
            for part in group_chain(key):
                if part not in fresh:
                    fresh[part] = uuid.uuid4().hex[:12]
                parts.append(fresh[part])
            meta["group"] = GROUP_SEP.join(parts)
    return items


def user_text_of(attrs) -> dict:
    """An object's Attribute User Text as {key: value}, in the file's order.

    Read off the attributes, which is where Rhino's Properties panel keeps
    it; the geometry can carry text of its own, which almost nobody sets.
    """
    try:
        return dict(attrs.GetUserStrings())
    except Exception:                                           # noqa: BLE001
        return {}


def _shading(material: dict | None) -> dict | None:
    """The part of a material the viewport can actually draw.

    Colour included: an object whose colour source is its layer can still have
    a material, and Rendered mode is meant to show the material's colour while
    shaded mode shows the layer's. That is the ordinary way to set a drawing up
    for rendering, and it was the half of #4 that reading `attrs.ColorSource`
    alone never reached.
    """
    if material is None:
        return None
    return {k: material[k]
            for k in ("color", "opacity", "roughness", "metallic")}


# A definition that contains itself would otherwise place forever. Rhino will
# not let you build one, but a file can arrive with one in it.
MAX_BLOCK_DEPTH = 16


def read_blocks(model) -> dict:
    """{definition id: {"name", "members": [(geometry, attributes), ...]}}.

    Read once per file, like the layer and material tables: a drawing has a
    handful of definitions and can have thousands of instances of them.
    """
    blocks = {}
    for idef in model.InstanceDefinitions:
        members = []
        for member_id in idef.GetObjectIds():
            obj = model.Objects.FindId(member_id)
            if obj is not None:
                members.append((obj.Geometry, obj.Attributes))
        blocks[str(idef.Id)] = {"name": (idef.Name or "").strip(),
                                "members": members}
    return blocks


def _xform_matrix(xform):
    """A rhino3dm Transform as a 4x4 numpy matrix."""
    return np.array(
        [[xform.M00, xform.M01, xform.M02, xform.M03],
         [xform.M10, xform.M11, xform.M12, xform.M13],
         [xform.M20, xform.M21, xform.M22, xform.M23],
         [xform.M30, xform.M31, xform.M32, xform.M33]], float)


def flatten_instance(geo, blocks: dict, depth: int = 0) -> list:
    """An instance as [(member geometry, member attributes, 4x4, text)].

    A definition can hold instances of other definitions, and each level's
    transform applies to everything below it, so this walks down composing
    them.

    `text` is the user text of the instances inside this one that the
    member sits in, outermost first, which the member's own attributes
    cannot say; None when it sits in none or they carry none.
    """
    return [leaf[:4] for leaf in flatten_members(geo, blocks, depth)]


def flatten_members(geo, blocks: dict, depth: int = 0) -> list:
    """flatten_instance, each piece also saying where in the file it is
    defined: (definition id, index among that definition's members)."""
    if depth >= MAX_BLOCK_DEPTH:
        return []
    here = _xform_matrix(geo.Xform)
    definition_id = str(geo.ParentIdefId)
    definition = blocks.get(definition_id) or {}
    out = []
    for index, (member_geo, member_attrs) in enumerate(
            definition.get("members", ())):
        if isinstance(member_geo, r3.InstanceReference):
            nested = user_text_of(member_attrs)
            for inner_geo, inner_attrs, inner, text, source in flatten_members(
                    member_geo, blocks, depth + 1):
                out.append((inner_geo, inner_attrs, here @ inner,
                            user_text.merged(nested, text), source))
        else:
            out.append((member_geo, member_attrs, here, None,
                        (definition_id, index)))
    return out


def placed_block_name(attrs, geo, blocks: dict, index: int) -> str:
    """What a placed block is called before its parts are named.

    An unnamed instance falls back to its definition's name rather than to a
    running count of what has been imported so far: the parallel importer
    sees the file in strided pieces across several processes and has no such
    count to keep, and the two paths naming the same object differently
    would be worse than either name being poor.
    """
    definition = blocks.get(str(geo.ParentIdefId)) or {}
    return (attrs.Name or definition.get("name")
            or f"3dm block {index + 1:02d}")


def _part_name(instance_name: str, member_attrs, index: int,
               total: int) -> str:
    """What one piece of a placed block is called in the object list.

    A block is one object in Rhino and several here, so the pieces are named
    after the instance that placed them or they cannot be found again.
    """
    if total == 1:
        return instance_name
    member = (member_attrs.Name or "").strip()
    return f"{instance_name}: {member or f'part {index + 1}'}"


def instance_parts(geo, instance_name: str, instance_meta: dict,
                   blocks: dict, layers: dict, materials: dict,
                   key: str) -> list:
    """One placed block as [(name, meta, (definition id, member), 4x4)],
    a piece for each member it places, none of them converted yet.

    A piece keeps its own user text, as Rhino's Explode leaves it, and
    takes any key it lacks from the blocks it sits in: a door's room is
    said once, on the door, and is no less true of its handle. The pieces
    are grouped, so a click picks the whole block as it does in Rhino;
    `key` names the instance that group is made for.
    """
    leaves = flatten_members(geo, blocks)
    together = GROUP_SEP.join(
        [*group_chain(instance_meta.get("group")), f"3dm-instance-{key}"])
    out = []
    for index, (_geo, member_attrs, matrix, text, source) in enumerate(leaves):
        meta = object_appearance(member_attrs, layers, materials,
                                 parent=instance_meta)
        meta["user_text"] = user_text.merged(
            instance_meta.get("user_text"), text, meta["user_text"]) or {}
        meta["group"] = GROUP_SEP.join(
            [*group_chain(together), *group_chain(meta.get("group"))])
        out.append((_part_name(instance_name, member_attrs, index,
                               len(leaves)), meta, source, matrix))
    return out


class Definitions:
    """The file's block definitions, each converted once, however many
    instances place it.

    A definition is the flat list of the shapes its own members convert
    to, in member order; an instance then places them where it stands.
    Each gets an id of this import's own, so bringing the same file in
    twice does not mix the two drawings' blocks.
    """

    def __init__(self, blocks: dict):
        self.blocks = blocks
        self._made: dict = {}

    def add(self, definition_id: str, members: dict,
            name: str | None = None) -> dict:
        """Take a definition converted elsewhere: {member index: [shapes]}."""
        import uuid
        shapes, at = [], {}
        for index in sorted(members):
            at[index] = []
            for shape in members[index]:
                if shape is None or shape.IsNull():
                    continue
                at[index].append(len(shapes))
                shapes.append(shape)
        definition = self.blocks.get(definition_id) or {}
        entry = {"id": uuid.uuid4().hex[:8],
                 "name": name or definition.get("name") or "Block",
                 "shapes": shapes, "at": at}
        self._made[definition_id] = entry
        return entry

    def entry(self, definition_id: str, report=None) -> dict:
        found = self._made.get(definition_id)
        if found is not None:
            return found
        return self.add(definition_id,
                        convert_definition(self.blocks, definition_id, report))

    def place(self, name: str, meta: dict, source: tuple, matrix,
              report=None) -> list:
        """The [(name, shape, meta)] one instance's member brings in."""
        entry = self.entry(source[0], report)
        out = []
        for at in entry["at"].get(source[1], ()):
            base = entry["shapes"][at]
            shape = shared.place(base, matrix)
            member = at
            if shape is None:
                # Scaled or mirrored, or not plain geometry: a copy of its
                # own, as every instance used to come in.
                member = None
                try:
                    shape = _says_what_it_said(
                        base, geometry.apply_matrix(base, matrix))
                except Exception:                           # noqa: BLE001
                    # A transform OCCT will not perform is better skipped
                    # than allowed to put the piece in the wrong place.
                    continue
                _parallel.premesh_placed(base, shape, matrix)
            own = dict(meta)
            own["block"] = {"id": entry["id"], "name": entry["name"],
                            "shapes": entry["shapes"], "member": member,
                            "matrix": np.asarray(matrix, float)}
            out.append((name, shape, own))
        return out


def convert_definition(blocks: dict, definition_id: str,
                       report=None) -> dict:
    """{member index: [shapes]} for the members a definition holds itself;
    the instances it holds of others are theirs to convert."""
    step = report or Progress()
    out = {}
    definition = blocks.get(definition_id) or {}
    for index, (member_geo, _attrs) in enumerate(
            definition.get("members", ())):
        if isinstance(member_geo, r3.InstanceReference):
            continue
        out[index] = object_to_shapes(member_geo, step)
    return out


def instance_to_objects(geo, instance_name: str, instance_meta: dict,
                        blocks: dict, layers: dict, materials: dict,
                        report=None, definitions: Definitions | None = None,
                        key: str = "") -> list:
    """One placed block as the [(name, shape, meta)] it brings with it,
    each piece sharing its definition's geometry where it can."""
    definitions = definitions or Definitions(blocks)
    out = []
    for name, meta, source, matrix in instance_parts(
            geo, instance_name, instance_meta, blocks, layers, materials,
            key or instance_name):
        out.extend(definitions.place(name, meta, source, matrix, report))
    return out


def _says_what_it_said(shape, placed):
    """`placed`, and for a dimension, still saying what it said in its
    block. Rhino shows a dimension in a block with the block's own
    measurement however the block is scaled, so a sheet placed at 1/25
    reads 910 rather than 36.4."""
    from ..core.dimension import DimensionShape
    if not isinstance(placed, DimensionShape) or not placed.measured:
        return placed
    return placed.edited(length_factor=placed.length_factor
                         * shape.measured / placed.measured)


# The hatch pattern table of the file being read, by pattern index, for the
# hatches in it; set where a file is opened (see rhino_hatch).
_HATCH_PATTERNS: dict = {}


def object_to_shapes(geo, report=None, patterns=None, source=None) -> list:
    """The shapes one .3dm object converts to, by geometry type.

    Split out of the import loop so the parallel importer converts objects by
    exactly the same rules — the two paths disagreeing would be worse than
    either being wrong. `patterns` is the file's hatch pattern table, the
    one being read if not given. `source`, the file's path and the
    object's index, lets a mesh be read from its record, in double
    precision where Rhino kept it.
    """
    step = report or Progress()
    shapes = []
    if isinstance(geo, r3.Dimension):
        styles = _DIM_STYLES
        if source is not None:
            own = (text_overrides(source[0]).get(source[1]) or {}).get(
                "dimension")
            if own:
                # a dimension set apart from its style: the style it
                # rides on, with its own look over it
                styles = {**styles, str(geo.DimensionStyleId): {
                    **styles.get(str(geo.DimensionStyleId), {}), **own}}
        dim = dimension_to_shape(geo, styles)
        return [dim] if dim is not None else []
    if isinstance(geo, r3.Hatch):
        return hatch_to_shapes(geo, _HATCH_PATTERNS if patterns is None
                               else patterns)
    if isinstance(geo, r3.Text):
        if source is None:
            styles, override = _TEXT_STYLES, None
        else:
            styles = _TEXT_STYLES_BY_FILE.get(_file_key(source[0]),
                                              _TEXT_STYLES)
            override = text_overrides(source[0]).get(source[1])
        text = text_to_shape(geo, styles, override)
        return [text] if text is not None else []
    if isinstance(geo, r3.Point):
        # A point is an object in Rhino and an object here, so it has to
        # convert to something. With no branch at all it converted to
        # nothing, which dropped a visible point in silence and left a
        # hidden one as a promise that could never be kept (#10).
        try:
            loc = geo.Location
            return [geometry.make_point((loc.X, loc.Y, loc.Z))]
        except Exception:                                       # noqa: BLE001
            return []
    if isinstance(geo, r3.Curve):
        try:
            shapes = [_r3_curve_to_shape(geo)]
        except Exception:
            shapes = []
    elif isinstance(geo, r3.Extrusion):
        brep = geo.ToBrep(True)
        if brep:
            geo = brep
    if isinstance(geo, r3.Brep):
        shapes = _import_brep(geo, step)
    elif isinstance(geo, (r3.NurbsSurface, r3.Surface)) \
            and not isinstance(geo, r3.Brep):
        try:
            face = _r3_surface_to_face(geo)
            shapes = [face] if face is not None else []
        except Exception:
            shapes = []
    elif isinstance(geo, r3.Mesh):
        arrays = None
        if source is not None:
            from .rhino_mesh_records import mesh_arrays_at
            arrays = mesh_arrays_at(*source)
        shape = _r3_mesh_to_shape(geo, report=step, arrays=arrays)
        shapes = [shape] if shape is not None else []
    return shapes


# The file's dimension styles by id, read with the file as its hatch
# patterns are.
_DIM_STYLES: dict = {}
# How the file's dimension styles letter text by id (`read_text_styles`).
_TEXT_STYLES: dict = {}
# The file's clipping planes by object id (`read_clipping_planes`).
_CLIPPING: dict = {}

# Rhino's four standard views by name, as the panes here are keyed.
_VIEW_KEYS = {"perspective": "perspective", "top": "top",
              "front": "front", "right": "right"}


def read_clipping_planes(model, path: str) -> dict:
    """{object id: (origin, normal Rhino keeps, clip_plane setting)}.

    Rhino names the views a plane cuts by viewport id; each is matched to
    the pane of the same name. A view this app has no pane for is dropped.
    """
    from .rhino_clipping import clipping_planes
    found = clipping_planes(path)
    if not found:
        return {}
    keys = {}
    for view in model.Views:
        key = _VIEW_KEYS.get((view.Name or "").strip().lower())
        if key:
            keys[str(view.Viewport.Id)] = key
    out = {}
    for number, (object_id, plane) in enumerate(found.items(), 1):
        on_in = []
        for vid in plane["viewports"]:
            key = keys.get(vid)
            if key and key not in on_in:
                on_in.append(key)
        out[object_id] = (plane["origin"], plane["normal"],
                          {"enabled": plane["enabled"], "on_in": on_in},
                          f"Clipping Plane {number:02d}")
    return out


def clipping_plane(attrs, geo, meta: dict):
    """(name, face) for a Rhino clipping plane, its setting put in `meta`;
    None for anything else.

    The face lies on the plane Rhino cuts with and faces the side it cuts
    away, as a plane drawn here does; Rhino's own normal points at the
    side it keeps.
    """
    found = _CLIPPING.get(str(attrs.Id))
    if found is None or not isinstance(geo, r3.Surface):
        return None
    origin, keep, setting, name = found
    n = np.asarray(keep, float)
    n /= np.linalg.norm(n) or 1.0
    o = np.asarray(origin, float)
    try:
        u, v = geo.Domain(0), geo.Domain(1)
        corners = []
        for a, b in ((u.T0, v.T0), (u.T1, v.T0), (u.T1, v.T1), (u.T0, v.T1)):
            p = geo.PointAt(a, b)
            p = np.array([p.X, p.Y, p.Z])
            corners.append(tuple(p - np.dot(p - o, n) * n))
        face = geometry.planar_face(geometry.make_polyline(corners,
                                                           closed=True))
        if np.dot(geometry.face_normal(face), n) > 0:
            face = face.Reversed()
    except Exception:                                           # noqa: BLE001
        return None
    meta["clip_plane"] = setting
    return attrs.Name or name, face


def text_dot(attrs, geo, meta: dict):
    """(name, point) for a Rhino text dot, its words put in `meta` as the
    point's label; None for anything else."""
    if not isinstance(geo, r3.TextDot):
        return None
    loc = geo.Point
    meta["annotation"] = {"text": str(geo.Text)}
    return attrs.Name or "", geometry.make_point((loc.X, loc.Y, loc.Z))


# Image bytes by texture path, read once however many frames show them.
_IMAGES: dict = {}


def picture_frame(attrs, geo, model):
    """A PictureShape for a Rhino picture frame, or None.

    Rhino's Picture command makes a one-face rectangular brep wearing a
    material whose bitmap is the image, kept embedded in the file as well
    as named by path. The image maps across the face's parameters, its
    bottom left at the surface's start.
    """
    if not isinstance(geo, r3.Brep) or len(geo.Faces) != 1 \
            or len(geo.Edges) != 4:
        return None
    path = _texture_path(attrs, model)
    if not path:
        return None
    try:
        srf = geo.Surfaces[0]
        if not srf.IsPlanar():
            return None
        u, v = srf.Domain(0), srf.Domain(1)
        corner = [srf.PointAt(a, b) for a, b in
                  ((u.T0, v.T0), (u.T1, v.T0), (u.T0, v.T1), (u.T1, v.T1))]
        o, pu, pv, far = (np.array([p.X, p.Y, p.Z]) for p in corner)
    except Exception:                                           # noqa: BLE001
        return None
    if not np.allclose(o + (pu - o) + (pv - o), far,
                       atol=1e-6 * (np.linalg.norm(pu - o) + 1.0)):
        return None                    # not a parallelogram: not a frame
    data = _image_bytes(path, model)
    if data is None:
        return None
    from ..core.picture import PictureShape
    return PictureShape({"path": path, "origin": o.tolist(),
                         "u": (pu - o).tolist(), "v": (pv - o).tolist(),
                         "alpha": 1.0, "image_data": data})


def _texture_path(attrs, model) -> str | None:
    if int(attrs.MaterialSource) != _MATERIAL_FROM_OBJECT:
        return None
    index = attrs.MaterialIndex
    if not 0 <= index < len(model.Materials):
        return None
    texture = model.Materials[index].GetBitmapTexture()
    return texture.FileName if texture is not None and texture.FileName \
        else None


def _image_bytes(path: str, model) -> bytes | None:
    """The image as the file embeds it, or from disk if it does not."""
    if path in _IMAGES:
        return _IMAGES[path]
    data = None
    want = os.path.normcase(os.path.normpath(path))
    for embedded in model.EmbeddedFiles:
        name = embedded.Filename or ""
        if os.path.normcase(os.path.normpath(name)) != want:
            continue
        import tempfile
        fd, temp = tempfile.mkstemp(suffix=os.path.splitext(path)[1])
        os.close(fd)
        try:
            if embedded.Write(temp):
                with open(temp, "rb") as f:
                    data = f.read() or None
        except OSError:
            data = None
        finally:
            try:
                os.remove(temp)
            except OSError:
                pass
        break
    if data is None:
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            data = None
    _IMAGES[path] = data
    return data


def read_dim_styles(model) -> dict:
    """{style id: what a dimension drawn in it looks like}."""
    out = {}
    for style in model.DimStyles:
        try:
            out[str(style.Id)] = _dimension_look(style)
        except Exception:                                       # noqa: BLE001
            continue
    return out


def _dimension_look(style) -> dict:
    arrow = str(style.ArrowType1).rsplit(".", 1)[-1].lower()
    return {
        "text_height": float(style.TextHeight),
        "arrow_size": float(style.ArrowLength),
        "arrow": "tick" if "tick" in arrow else "arrow",
        "length_factor": float(style.LengthFactor) or 1.0,
        "extension_offset": float(style.ExtensionLineOffset),
        "extension_beyond": float(style.ExtensionLineExtension),
        "text_gap": float(style.TextGap),
        "font_family": _font_name(style),
    }


def _lettering(style) -> dict:
    return {
        "font_family": _font_name(style),
        "bold": bool(style.Font.Bold),
        "italic": bool(style.Font.Italic),
        "mask": bool(style.DrawTextMask),
        "text_height": float(style.TextHeight),
    }


def read_text_styles(model) -> dict:
    """{style id: how text drawn in it is lettered}: its font, bold and
    italic, and whether it hides what lies behind it."""
    out = {}
    for style in model.DimStyles:
        try:
            out[str(style.Id)] = _lettering(style)
        except Exception:                                       # noqa: BLE001
            continue
    return out


# Each by _file_key, read once per file and process: {style id: lettering}
# and {object index: lettering}. An import converts in other processes
# and its hidden objects later, so a file's own are kept with it.
_TEXT_STYLES_BY_FILE: dict = {}
_TEXT_OVERRIDES: dict = {}
# openNURBS chunk codes: an object table record, and a class's whole
# encoding inside one
_OBJECT_RECORD = 0x20008070
_OPENNURBS_CLASS = 0x27FFA


def text_overrides(path: str) -> dict:
    """{object index: lettering} for each object carrying a style of its
    own, as Rhino's Properties panel sets a text's height or font.

    rhino3dm reads such an object as if it used its style unchanged and
    measures it so too: Petersbergkirche's levels are 0.12 m high in Rhino
    and came in at the style's 1 m. The override is in the object's record,
    a whole dimension style, and is handed to rhino3dm to decode."""
    key = _file_key(path)
    if key not in _TEXT_OVERRIDES:
        try:
            _TEXT_OVERRIDES[key] = _read_text_overrides(path)
        except (OSError, ValueError, struct.error):
            _TEXT_OVERRIDES[key] = {}
    return _TEXT_OVERRIDES[key]


def _file_key(path: str) -> tuple:
    """A file as it is now: saved again in Rhino, it is another file."""
    try:
        st = os.stat(path)
        return (os.path.abspath(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (os.path.abspath(path), None, None)


def keep_text_styles(path: str, model) -> dict:
    """The file's text styles, kept for objects converted from it later."""
    styles = read_text_styles(model)
    _TEXT_STYLES_BY_FILE[_file_key(path)] = styles
    return styles


def _read_text_overrides(path: str) -> dict:
    from .rhino_pages import _OBJECT_TABLE, _SHORT
    template = r3.DimensionStyle().Encode()
    own = base64.b64decode(template["data"])
    style_class = own[24:40]
    out = {}
    with open(path, "rb") as f:
        head = f.read(32)
        if not head.startswith(b"3D Geometry File Format "):
            return out
        while True:
            hdr = f.read(12)
            if len(hdr) < 12:
                return out
            code, value = struct.unpack("<IQ", hdr)
            if code == _OBJECT_TABLE:
                break
            if not code & _SHORT:
                f.seek(value, 1)
        end = f.tell() + value
        index = -1
        while f.tell() + 12 <= end:
            code, value = struct.unpack("<IQ", f.read(12))
            if code & _SHORT:
                continue
            if code != _OBJECT_RECORD:
                f.seek(value, 1)
                continue
            index += 1
            record = f.read(value)
            at = record.find(style_class)
            if at < 24 or struct.unpack_from("<I", record, at - 24)[0] \
                    != _OPENNURBS_CLASS:
                continue
            size = struct.unpack_from("<Q", record, at - 20)[0]
            blob = record[at - 24:at - 12 + size]
            try:
                style = r3.DimensionStyle.Decode(dict(
                    template, data=base64.b64encode(blob).decode()))
                lettering = _lettering(style)
                lettering["dimension"] = _dimension_look(style)
                field = r3.DimensionStyle.Field
                if not style.IsFieldOverridden(field.TextHeight):
                    del lettering["text_height"]
                elif style.IsFieldOverridden(field.DimensionScale):
                    lettering["text_height"] *= style_dim_scale(blob, style)
            except Exception:                                   # noqa: BLE001
                continue
            lettering.update(style_justification(blob))
            out[index] = lettering
    return out


# openNURBS's ON::TextVerticalAlignment, as text here stands on its origin:
# Top, MiddleOfTop, BottomOfTop (the first baseline, how text here was
# set before there was a choice), Middle, MiddleOfBottom, Bottom and
# BottomOfBoundingBox
_RHINO_VERTICAL = ("top", "middle", None, "middle", "middle", "bottom",
                   "bottom")
# ON::TextHorizontalAlignment: Left, Center, Right and Auto
_RHINO_HORIZONTAL = ("left", "center", "right", "left")
# openNURBS writes them near the end of the style's own chunk, where the
# writer patches them (rhino_write._FROM_END). Petersbergkirche's title
# block bears it out: Februar 2026 hangs from its origin (0, Top), its
# label stands on its own (5, Bottom) and the Comune's name ends at the
# paper's right (2, Right); Moroderhof's Rhino 8 labels stand on their
# origin (5, Bottom). The bytes before them belong to the font's PANOSE
# and differ from font to font, so they cannot mark the place.


def style_dim_scale(blob: bytes, style) -> float:
    """The model space scale of an encoded dimension style, 1 when it
    cannot be read: rhino3dm does not offer it, and Rhino draws text in
    model space at its height times this. openNURBS writes it after the
    baseline spacing, a 5 byte gap and the mask color. Moroderhof's PDF
    imported labels are 17920.9 high at 0.001, 17.9 cm in Rhino."""
    at = blob.find(struct.pack("<d", float(style.BaselineSpacing)))
    if at < 0 or at + 25 > len(blob):
        return 1.0
    scale = struct.unpack_from("<d", blob, at + 17)[0]
    return scale if math.isfinite(scale) and 1e-9 < scale < 1e9 else 1.0


def style_justification(blob: bytes) -> dict:
    """{"vertical", "alignment"} of text in an encoded dimension style,
    empty when they cannot be read: rhino3dm does not offer them, and
    anything but the layout seen is not trusted."""
    from .rhino_write import _FROM_END, _nested_spans, _style_body
    try:
        start, end = _style_body(blob)
        _nested_spans(blob, start, end)
        vertical, horizontal = (
            struct.unpack_from("<I", blob, end - _FROM_END[name])[0]
            for name in ("vertical", "horizontal"))
    except (ValueError, struct.error):
        return {}
    if vertical >= len(_RHINO_VERTICAL) \
            or horizontal >= len(_RHINO_HORIZONTAL):
        return {}
    return {"vertical": _RHINO_VERTICAL[vertical],
            "alignment": _RHINO_HORIZONTAL[horizontal]}


def rtf_font_family(rich: str) -> str:
    """The font the first letter of Rhino's rich text is set in, "" when
    it names none. Not simply the first in the font table: Rhino lists
    the style's font there and sets the text itself in another."""
    import re
    fonts = dict(re.findall(r"\{\\f(\d+)[^ ;]*\s+([^;}]+);\}", rich))
    body = re.sub(r"\{\\fonttbl(?:\{[^}]*\}|[^{}])*\}", "", rich, count=1)
    current = re.search(r"\\deff(\d+)", rich)
    current = current.group(1) if current else None
    for word, number, letter in re.findall(
            r"\\([a-z]+)(-?\d*) ?|([^\\{}\s])", body):
        if word == "f":
            current = number
        elif letter:
            break
    return fonts.get(current, "").strip()


def _font_style(family: str, bold: bool, italic: bool) -> str:
    """The installed style of `family` nearest bold and italic, "" for the
    family's own when it has none of them. A family not installed here
    keeps the style asked for, so the text is still bold where it is."""
    from PySide6.QtGui import QFontDatabase
    from ..core.text import ensure_font_app
    # Without an application Qt aborts the process, which in a parallel
    # import worker left the pool waiting on it forever.
    ensure_font_app()
    styles = QFontDatabase.styles(family)
    want = ("Bold Italic" if bold and italic else "Bold" if bold
            else "Italic" if italic else "Regular")
    if not styles:
        return "" if want == "Regular" else want
    for name in (want, want.replace("Italic", "Oblique"), "Regular",
                 "Normal", "Book"):
        if name in styles:
            return name
    return ""


def text_to_shape(geo, styles: dict, override: dict | None = None):
    """A Rhino text object as editable text, or None.

    rhino3dm gives what the text says, its plane and its style, but not its
    justification, nor the height or font the object sets for itself, which
    `override` brings (text_overrides). What it does give is where the
    lettering is, measured in the style: the text is set in its font here,
    at the object's own height or else scaled to Rhino's width, and moved
    onto Rhino's box, on its plane."""
    import re
    from ..core.text_object import TextShape
    said = str(geo.PlainText or "").replace("\r\n", "\n").replace("\r", "\n")
    # Rhino draws nothing for control characters, which PDF imports leave
    said = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", said)
    if not said.strip():
        return None
    base = styles.get(str(geo.DimensionStyleId), {})
    style = {**base, **(override or {})}
    rich = str(geo.RichText or "")
    slash = re.escape(chr(92))                 # an RTF control word's mark

    def control(word):
        return re.search(slash + word + r"1?(?=[\s{}]|" + slash + ")", rich)

    family = rtf_font_family(rich) or style.get("font_family", "sans")
    bold = style.get("bold", False) or bool(control("b"))
    italic = style.get("italic", False) or bool(control("i"))
    alignment = ("center" if control("qc") else "right" if control("qr")
                 else "left")
    plane = geo.Plane
    axes = np.eye(4)
    for column, v in enumerate((plane.XAxis, plane.YAxis, plane.ZAxis,
                                plane.Origin)):
        axes[:3, column] = (v.X, v.Y, v.Z)
    own = (override or {}).get("text_height", 0.0)
    if own > 0 and "vertical" in override:
        # Rhino's own height and how it stands on its origin: set here as
        # Rhino sets it, with nothing measured in a style it does not use
        try:
            text = TextShape(said, own, family,
                             font_style=_font_style(family, bold, italic),
                             alignment=override.get("alignment", alignment),
                             vertical=override["vertical"])
        except Exception:                                       # noqa: BLE001
            return None
        text = geometry.apply_matrix(text, axes)
        return text.with_background(True) if style.get("mask") else text
    try:
        flat = geo.Duplicate()
        flat.Transform(r3.Transform.PlaneToPlane(plane, r3.Plane.WorldXY()))
        box = flat.GetBoundingBox()
        lo, hi = (box.Min.X, box.Min.Y), (box.Max.X, box.Max.Y)
        text = TextShape(said, 1.0, family,
                         font_style=_font_style(family, bold, italic),
                         alignment=alignment)
    except Exception:                                           # noqa: BLE001
        return None
    corners = text._local_box()
    (x0, y0), (x1, y1) = corners[0][:2], corners[2][:2]
    measured = base.get("text_height", 0.0)
    if own > 0 and measured > 0 and hi[0] - lo[0] > 1e-9:
        # rhino3dm laid it out at the style's height, about the plane's
        # origin, and the object's own height scales that layout
        k = own / measured
        lo, hi = (lo[0] * k, lo[1] * k), (hi[0] * k, hi[1] * k)
        size = own
    elif hi[0] - lo[0] > 1e-9 and x1 - x0 > 1e-9:
        size = (hi[0] - lo[0]) / (x1 - x0)
    elif hi[1] - lo[1] > 1e-9 and y1 - y0 > 1e-9:
        size = (hi[1] - lo[1]) / (y1 - y0)
    else:
        # rhino3dm measures text with the system's fonts, and on Linux it
        # has none and returns an empty box: Rhino's own size and placement
        # are out of reach, so the style's size, hung from the plane's
        # origin as Rhino places new text.
        size = style.get("text_height", 1.0) or 1.0
        lo = (0., -(y1 - y0) * size)
    onto = np.eye(4)
    onto[:3, :3] *= size
    onto[:2, 3] = (lo[0] - x0 * size, lo[1] - y0 * size)
    text = geometry.apply_matrix(text, axes @ onto)
    if style.get("mask"):
        text = text.with_background(True)
    return text


def _font_name(style) -> str:
    try:
        name = str(style.Font.FamilyName or "")
    except Exception:                                           # noqa: BLE001
        name = ""
    return name or "sans"


# What closes an object written by openNURBS: its class's end chunk, a
# typecode and a zero length.
_CLASS_END = bytes.fromhex("ff7f0280") + bytes(8)


def _linear_points(geo):
    """(second point, dimension line point) of a linear dimension, on its
    plane, whose origin is its first point.

    rhino3dm gives a dimension's plane and text but not the points it
    measures, so they are read from the object as openNURBS writes it: an
    ON_DimLinear ends with those two 2D points, then the CRCs of its two
    chunks and its class's end chunk."""
    import base64
    import struct
    data = base64.b64decode(geo.Encode()["data"])
    if len(data) < 52 or data[-12:] != _CLASS_END:
        return None
    x2, y2, xl, yl = struct.unpack_from("<4d", data, len(data) - 52)
    values = (x2, y2, xl, yl)
    if not all(np.isfinite(v) and abs(v) < 1e12 for v in values):
        return None
    return (x2, y2), (xl, yl)


def dimension_to_shape(geo, styles: dict):
    """A Rhino linear (rotated or aligned) dimension as a model dimension,
    in its style's look, saying what it said in Rhino; None for any other
    kind, which is left out as it always was."""
    from ..core.dimension import DimensionShape
    kind = str(geo.AnnotationType).rsplit(".", 1)[-1]
    if kind in ("Radius", "Diameter", "Angular", "Angular3pt"):
        return _round_dimension_to_shape(geo, kind, styles)
    if kind not in ("Rotated", "Aligned"):
        return None
    points = _linear_points(geo)
    if points is None:
        return None
    (x2, y2), (xl, yl) = points
    plane = geo.Plane
    o = np.array([plane.Origin.X, plane.Origin.Y, plane.Origin.Z])
    x = np.array([plane.XAxis.X, plane.XAxis.Y, plane.XAxis.Z])
    y = np.array([plane.YAxis.X, plane.YAxis.Y, plane.YAxis.Z])
    style = dict(styles.get(str(geo.DimensionStyleId), {}))
    measured = abs(x2) * style.get("length_factor", 1.0)
    style.update(_written_look(str(geo.PlainText or ""), measured))
    try:
        return DimensionShape(tuple(o), tuple(o + x * x2 + y * y2),
                              tuple(o + x * xl + y * yl), direction=tuple(x),
                              normal=tuple(np.cross(x, y)), **style)
    except geometry.GeometryError:
        return None


def _round_dimension_to_shape(geo, kind: str, styles: dict):
    """A Rhino radius, diameter or angle dimension as a model one, from
    the points rhino3dm gives in the world: the centre, the point on the
    circle and the knee of the leader, or the vertex, a point on each side
    and where the arc passes."""
    from ..core.dimension import (AngularDimensionShape,
                                  DiameterDimensionShape,
                                  RadialDimensionShape)
    try:
        points = {k: (p.X, p.Y, p.Z) for k, p in geo.Points.items()}
    except Exception:                                      # noqa: BLE001
        return None
    plane = geo.Plane
    normal = np.cross([plane.XAxis.X, plane.XAxis.Y, plane.XAxis.Z],
                      [plane.YAxis.X, plane.YAxis.Y, plane.YAxis.Z])
    style = dict(styles.get(str(geo.DimensionStyleId), {}))
    # the R, Ø or ° is the dimension's own; only the number tells the look
    said = str(geo.PlainText or "").strip()
    number = said.lstrip("RrØø⌀ ").rstrip("° ")
    try:
        if kind in ("Radius", "Diameter"):
            shape_kind = (DiameterDimensionShape if kind == "Diameter"
                          else RadialDimensionShape)
            shape = shape_kind(points["centerpt"], points["radiuspt"],
                               points.get("kneept", points["dimlinept"]),
                               normal=tuple(normal), **style)
        else:
            shape = AngularDimensionShape(
                points["centerpt"], points["defpt1"], points["defpt2"],
                points["dimlinept"], normal=tuple(normal), **style)
        look = _written_look(number, shape.measured)
        if kind.startswith("Angular"):
            look.pop("suffix", None)
        return shape.edited(**look)
    except (KeyError, TypeError, geometry.GeometryError):
        return None


def _written_look(said: str, measured: float) -> dict:
    """What a dimension's text, as Rhino wrote it, says about its look: the
    decimals and suffix the number was written with, words typed around it,
    and the alternate units Rhino added in brackets, below the line or
    beside it. Text that is not the measurement is kept as typed."""
    import re
    said = said.replace("\r\n", "\n").strip()
    look = {}
    main, alternate = said, ""
    bracketed = re.match(r"(?s)^(.*?)(\s*)(\[[^\[\]]*\])\s*$", said)
    if bracketed and bracketed.group(1).strip():
        main = bracketed.group(1).strip()
        alternate = ("\n" if "\n" in bracketed.group(2) else " ") \
            + bracketed.group(3)
    for match in re.finditer(r"-?\d+(?:[.,](\d+))?", main):
        if abs(float(match.group(0).replace(",", ".")) - measured) <= \
                0.5 * 10 ** -len(match.group(1) or ""):
            look["decimals"] = len(match.group(1) or "")
            before, after = main[:match.start()], main[match.end():]
            if before:
                look["text"] = before + "<>" + after
            else:
                look["suffix"] = after
            if alternate:
                look["alternate"] = alternate
                look["alternate_for"] = measured
            return look
    if said:
        look["text"] = said
    return look


def _hatch_faces(brep, plane) -> list | None:
    """A hatch's regions as flat faces on its plane, or None to fall back.

    A hatch is flat by definition, so each region is built straight on the
    plane from its loops: no surface to trim and no ShapeFix_Face, which
    never returned on one hatch of a survey drawing.
    """
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeFace,
                                    BRepBuilderAPI_MakeWire)
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from OCP.TopoDS import TopoDS

    o, z = plane.Origin, plane.ZAxis
    pln = gp_Pln(gp_Pnt(o.X, o.Y, o.Z), gp_Dir(z.X, z.Y, z.Z))
    table = _brep_edge_table(brep)
    faces = []
    try:
        for fi in range(len(brep.Faces)):
            outer, holes = None, []
            for loop in brep.Faces[fi].Loops:
                mk = BRepBuilderAPI_MakeWire()
                for ti in range(loop.TrimCount):
                    edge = table.get(loop.Trims[ti].EdgeIndex)
                    if edge is None:
                        return None
                    mk.Add(geometry.occ.to_edge(edge))
                if not mk.IsDone():
                    return None
                region = BRepBuilderAPI_MakeFace(pln, mk.Wire(), True)
                if not region.IsDone():
                    return None
                if "Outer" in str(loop.LoopType):
                    if outer is not None:
                        return None
                    outer = region.Face()
                else:
                    holes.append(region.Face())
            if outer is None:
                return None
            if not holes:
                faces.append(outer)
                continue
            mk = BRepBuilderAPI_MakeFace(outer)
            for hole in holes:
                mk.Add(TopoDS.Wire_s(BRepTools.OuterWire_s(hole).Reversed()))
            if not mk.IsDone():
                return None
            faces.append(mk.Face())
    except Exception:                                           # noqa: BLE001
        return None
    return faces


def hatch_to_shapes(geo, patterns: dict) -> list:
    """A Rhino hatch as hatch objects, drawn with the lines Rhino draws it
    with (#92): one for each piece of region its boundary makes.

    The region is the hatch's own Brep form, holes and all. Rhino lays the
    pattern in the hatch's plane with its origin at the base point, turned
    by the hatch's rotation and scaled by its scale, which is the frame a
    hatch here draws its pattern in. A pattern that draws like one of the
    app's own is that one; any other comes in under its own name.
    """
    import math
    from ..core.hatch import HatchShape
    from ..core.hatch_patterns import import_name
    brep = r3.Brep.TryConvertBrep(geo)
    if brep is None:
        return []
    plane = geo.Plane
    faces = _hatch_faces(brep, plane)
    if faces is None:
        faces = []
        for shape in _import_brep(brep):
            if hasattr(shape, "ShapeType"):
                faces.extend(geometry.faces_of(shape))
    pattern = patterns.get(geo.PatternIndex)
    if pattern is None:
        pattern = system_pattern(geo.PatternIndex)
    frame = np.eye(4)
    frame[:3, 0] = (plane.XAxis.X, plane.XAxis.Y, plane.XAxis.Z)
    frame[:3, 1] = (plane.YAxis.X, plane.YAxis.Y, plane.YAxis.Z)
    frame[:3, 2] = (plane.ZAxis.X, plane.ZAxis.Y, plane.ZAxis.Z)
    base = geo.BasePoint
    frame[:3, 3] = (base.X, base.Y, base.Z)
    scale = float(geo.PatternScale) or 1.0
    angle = math.degrees(float(geo.PatternRotation))
    if pattern is None:
        name, definition, spacing = "lines", None, scale
    else:
        name, definition = import_name(pattern, "3dm")
        spacing = 1.0 if pattern.solid else scale * pattern.row_spacing
    out = []
    for face in faces:
        try:
            out.append(HatchShape._from_parts(face, name, angle, spacing,
                                              frame, definition))
        except geometry.GeometryError:
            continue
    return out


# --------------------------------------------------- what to put off doing

def on_a_page(attrs) -> bool:
    """Whether an object is on one of the file's layout pages rather than
    in the model: a title block, a note, a detail viewport, in paper
    millimetres. Those come in as sheets (`read_pages`), never into the
    model, where they would sit at paper coordinates."""
    # rhino3dm 9 renamed ObjectAttributes.ActiveSpace to Space
    space = getattr(attrs, "Space", None)
    if space is None:
        space = getattr(attrs, "ActiveSpace", None)
    return space == r3.ActiveSpace.PageSpace


def worth_deferring(geo, meta: dict) -> bool:
    """Whether this object can be read now and converted later (#5).

    A working drawing keeps its reference and survey layers switched off,
    and converting them costs a quarter of the import while drawing none
    of it. So anything the file says is out of sight is left as a promise.

    Block instances are not, however hidden they are. One instance is as
    many objects as its definition has members, and a placeholder that
    turns into an unknown number of objects is a harder thing to own than
    the saving is worth.
    """
    if isinstance(geo, r3.InstanceReference):
        return False
    return not meta.get("layer_visible", True) or not meta.get("visible", True)


def file_kind(geo) -> str:
    """What the file says this object is, in the scene's vocabulary.

    A guess, and knowingly so: whether a brep closes into a solid is a
    question the geometry answers and this is the answer that avoids
    asking it. `Scene.realise` corrects it once the shape exists.
    """
    if isinstance(geo, (r3.Brep, r3.Extrusion)):
        try:
            return "solid" if geo.IsSolid else "surface"
        except Exception:                                       # noqa: BLE001
            return "surface"
    if isinstance(geo, r3.Mesh):
        return "mesh"
    if isinstance(geo, r3.Point):
        return "point"
    if isinstance(geo, r3.Hatch):
        return "hatch"
    return "curve"


class PendingFile:
    """A .3dm reopened for the objects an import chose not to convert.

    The pool converts in other processes and cannot send back geometry it
    never converted, so its placeholders hold an object index and this,
    which reads the file the first time one of them is asked.

    The model is dropped as soon as the last object it owed has been
    converted, so ticking a hidden layer on costs the file being read once
    and then nothing. An object deferred and then deleted never asks, so a
    drawing that is closed with some of it still owed holds the model until
    the scene goes; that is the same memory the eager import held all along.
    """

    def __init__(self, path: str, owed: int, objects: int | None = None):
        self.path = path
        # how many objects the import counted in the file, which a mesh's
        # own record is only trusted to agree with by index if the file
        # still holds that many (`_deferred_from_file`)
        self.objects = objects
        self._owed = owed
        self._model = None
        self._patterns = None
        self._lock = threading.Lock()

    def hatch_patterns(self) -> dict:
        """The file's hatch pattern table, read once for every hatch owed
        rather than the whole file again for each."""
        with self._lock:
            if self._patterns is None:
                self._patterns = read_hatch_patterns(self.path)
            return self._patterns

    def settled(self):
        """One object owed has been read without the model."""
        with self._lock:
            self._owed -= 1
            if self._owed <= 0:
                self._model = None

    def geometry(self, index: int):
        """The object at `index`, reading the file if this is the first ask.

        The geometry outlives the model it came from, so it is taken under
        the lock and converted outside it: two layers switched on together
        should not queue behind each other's conversion.
        """
        with self._lock:
            if self._model is None:
                self._model = r3.File3dm.Read(self.path)
                if self._model is None:
                    return None
                if _file_key(self.path) not in _TEXT_STYLES_BY_FILE:
                    keep_text_styles(self.path, self._model)
            geo = self._model.Objects[index].Geometry
            self._owed -= 1
            if self._owed <= 0:
                self._model = None      # the last one; let the file go
        return geo


def _put_off(geo, patterns, path: str, index: int) -> list:
    """What an object an import put off converts to, now something asks,
    typically a first save. A mesh is read from the file in one go rather
    than a vertex at a time: 13 million of them took two minutes."""
    if isinstance(geo, r3.Mesh):
        from .rhino_mesh_records import mesh_arrays_at
        return [_r3_mesh_to_shape(geo, arrays=mesh_arrays_at(path, index))]
    return object_to_shapes(geo, patterns=patterns, source=(path, index))


def _deferred_from_file(pending: PendingFile, index: int, kind: str):
    def build():
        if kind == "mesh" and pending.objects is not None:
            # its own record is all a mesh needs, not the whole file read
            # again by rhino3dm: nine seconds of a film set's first save
            from .rhino_mesh_records import mesh_arrays_at, object_count
            if object_count(pending.path) == pending.objects:
                arrays = mesh_arrays_at(pending.path, index)
                if arrays is not None:
                    pending.settled()
                    return [_mesh_shape(*arrays)]
        geo = pending.geometry(index)
        if geo is None:
            return []
        patterns = (pending.hatch_patterns()
                    if isinstance(geo, r3.Hatch) else None)
        return _put_off(geo, patterns, pending.path, index)

    return DeferredShape(build, kind=kind)


def adopted_units(file_units: str | None, units: str,
                  adopt: dict | None) -> str:
    """The units the import comes in at: the file's own when `adopt` is
    given and the drawing has a name for them, said in `adopt["units"]`,
    and `units` otherwise."""
    if adopt is None:
        return units
    ours = _OUR_UNITS.get(file_units or "")
    if ours is None:
        return units
    adopt["units"] = ours
    return ours


def unit_factor(file_units: str | None, units: str) -> float | None:
    """What a length in the file's unit system is multiplied by to be in
    `units`; None when nothing needs scaling."""
    if file_units in (None, "None", "Unset", "CustomUnits"):
        return None
    system = getattr(r3.UnitSystem, file_units)
    factor = (r3.UnitSystem.UnitScale(system, r3.UnitSystem.Millimeters)
              / TO_MM[units])
    if not np.isfinite(factor) or factor <= 0 or np.isclose(factor, 1.0,
                                                           rtol=1e-12):
        return None
    return factor


def read_cameras(model) -> dict:
    """{pane key: camera state} for Rhino's Perspective, Top, Front and
    Right views, in the file's units (`scaled_cameras`).

    A parallel view keeps how much it shows: Rhino's frustum height is the
    height of the view, which a parallel pane here gets from its distance.
    """
    import math

    from ..ui.camera import Camera
    default_fov = Camera().fov
    out = {}
    for view in model.Views:
        key = _VIEW_KEYS.get((view.Name or "").strip().lower())
        if key is None or key in out:
            continue
        try:
            state = _camera_state(view.Viewport, default_fov, math)
        except Exception:                                       # noqa: BLE001
            state = None
        if state is not None:
            out[key] = state
    return out


def _camera_state(vp, default_fov: float, math):
    loc = vp.CameraLocation
    loc = np.array([loc.X, loc.Y, loc.Z], float)
    d = vp.CameraDirection
    d = np.array([d.X, d.Y, d.Z], float)
    if np.linalg.norm(d) < 1e-12:
        return None
    d /= np.linalg.norm(d)
    up = vp.CameraUp
    up = np.array([up.X, up.Y, up.Z], float)
    t = vp.TargetPoint
    along = float(np.dot(np.array([t.X, t.Y, t.Z]) - loc, d))
    frustum = vp.GetFrustum()
    parallel = bool(vp.IsParallelProjection)
    if parallel:
        fov = default_fov
        half_h = abs(frustum["top"] - frustum["bottom"]) / 2.0
        distance = half_h / math.tan(math.radians(fov) / 2.0)
        if along <= 0:
            along = distance
        target = loc + d * along
    else:
        near = frustum["near"]
        if near <= 0:
            return None
        fov = math.degrees(2.0 * math.atan(
            abs(frustum["top"] - frustum["bottom"]) / 2.0 / near))
        if along <= 1e-9:
            along = float(vp.TargetDistance(True)) if hasattr(
                vp, "TargetDistance") else 0.0
        if along <= 1e-9:
            return None
        target = loc + d * along
        distance = along
    azimuth, elevation = camera_angles(d, up)
    return {"target": target.tolist(), "distance": float(distance),
            "azimuth": float(azimuth), "elevation": float(elevation),
            "fov": float(fov),
            "projection": "parallel" if parallel else "perspective"}


def camera_angles(direction, up) -> tuple:
    """(azimuth, elevation) of a Rhino camera looking along `direction`
    with `up` at the top of its window, as our views have them.

    Our views keep world Z up and cannot roll. Looking straight up or
    down, the azimuth is what puts Rhino's up at the top. A camera a few
    degrees off the vertical whose up points back past the pole, as Rhino
    leaves a Perspective turned to look down, would otherwise come in
    upside down: there too the up vector decides, and the view leans the
    few degrees the other way rather than turning half round."""
    import math
    d = np.asarray(direction, float)
    d = d / np.linalg.norm(d)
    up = np.asarray(up, float)
    back = -d                                  # target to eye
    elevation = math.asin(float(np.clip(back[2], -1.0, 1.0)))
    sign = 1.0 if back[2] > 0 else -1.0
    from_up = math.atan2(-up[1] * sign, -up[0] * sign)
    if abs(math.cos(elevation)) < 1e-3 or np.linalg.norm(up[:2]) < 1e-12:
        return (from_up if np.linalg.norm(up[:2]) >= 1e-12
                else math.atan2(back[1], back[0])), elevation
    natural = np.array([0.0, 0.0, 1.0]) - d * d[2]
    if abs(math.cos(elevation)) < 0.1 and float(np.dot(up, natural)) < 0:
        return from_up, elevation
    return math.atan2(back[1], back[0]), elevation


def scaled_cameras(cameras: dict, file_units: str | None,
                   units: str) -> dict:
    """`read_cameras`' answer in the drawing's `units`."""
    factor = unit_factor(file_units, units)
    if factor is None:
        return cameras
    return {key: {**state,
                  "target": [c * factor for c in state["target"]],
                  "distance": state["distance"] * factor}
            for key, state in cameras.items()}


def in_units(items: list, file_units: str | None, units: str,
              notes: list | None = None) -> list:
    """Importer `items` with their shapes scaled from the file's unit system,
    named as rhino3dm names it, into the drawing's `units`.

    A file with no unit, or one only Rhino knows how big (custom), is
    taken to be in the drawing's own.
    """
    factor = unit_factor(file_units, units)
    if factor is None:
        return items
    if notes is not None:
        notes.append(converted_note(_OUR_UNITS.get(file_units,
                                                   file_units.lower()),
                                    units))
    out, definitions = [], {}
    for name, shape, meta in items:
        block = meta.get("block")
        if block is None:
            out.append((name, rescale(shape, factor), meta))
            continue
        # A definition is scaled once, and what shares it placed again,
        # or scaling would give every instance its own copy after all.
        scaled = definitions.get(id(block["shapes"]))
        if scaled is None:
            scaled = definitions[id(block["shapes"])] = (
                block["shapes"], [rescale(s, factor) for s in block["shapes"]])
        matrix = shared.rescaled(block["matrix"], factor)
        placed = (shared.place(scaled[1][block["member"]], matrix)
                  if block["member"] is not None else None)
        if placed is None:
            placed = rescale(shape, factor)
        meta["block"] = {**block, "shapes": scaled[1], "matrix": matrix}
        out.append((name, placed, meta))
    return out


def import_3dm(path: str, progress=None, units: str = "mm",
               notes: list | None = None, pages: list | None = None,
               cameras: dict | None = None, adopt: dict | None = None,
               layer_table: list | None = None
               ) -> list[tuple[str, object, dict]]:
    """Returns [(name, shape, {layer, color})], scaled into `units`.

    `layer_table`, when given, hears every layer of the file as its chain
    (see read_layers), in the file's order, empty ones too.

    A shape is either geometry or, for an object the file keeps out of
    sight, a `DeferredShape` that will convert it if anything asks.
    The file's own unit system decides its size: an inch drawing came into
    a millimetre one 25.4 times too small (#101).
    """
    report = progress or Progress()
    if _worth_parallelising(path):
        try:
            return fresh_groups(import_3dm_parallel(
                path, report, units=units, notes=notes, pages=pages,
                cameras=cameras, adopt=adopt, layer_table=layer_table))
        except Cancelled:
            raise
        except Exception as exc:                                # noqa: BLE001
            # Starting processes can fail in ways opening a file should not
            # (a frozen build, a locked-down sandbox). Slow beats refusing.
            print(f"parallel import unavailable ({exc}); "
                  f"converting in one process", file=sys.stderr)

    report(0.0, f"Reading {os.path.basename(path)}…")
    model = r3.File3dm.Read(path)
    if model is None:
        raise IOError(f"Could not read 3dm file: {path}")
    global _HATCH_PATTERNS, _DIM_STYLES, _TEXT_STYLES, _CLIPPING, _GROUPS
    _HATCH_PATTERNS = patterns = read_hatch_patterns(path)
    _DIM_STYLES = read_dim_styles(model)
    _TEXT_STYLES = keep_text_styles(path, model)
    _CLIPPING = read_clipping_planes(model, path)
    _GROUPS = read_groups(model)
    _IMAGES.clear()

    layers = read_layers(model)
    if layer_table is not None:
        layer_table.extend(layer_chains(layers))
    materials = read_materials(model)
    blocks = read_blocks(model)
    definitions = Definitions(blocks)
    units = adopted_units(model.Settings.ModelUnitSystem.name, units, adopt)
    if pages is not None:
        from .rhino_pages import read_pages
        pages.extend(read_pages(model, units, path))

    out = []
    counter = 0
    total = len(model.Objects) or 1
    for index, obj in enumerate(model.Objects):
        # Reading the file is a fraction of the work; converting is the rest,
        # so the bar covers the object loop and each object owns a slice of it.
        step = report.part(index / total, (index + 1) / total,
                           f"Converting object {index + 1} of {total}")
        step(0.0)
        attrs = obj.Attributes
        if attrs.IsInstanceDefinitionObject:
            # A definition's content is not in the drawing; only the
            # instances that place it are. Importing it too put a ghost copy
            # of every block at the origin.
            continue
        if on_a_page(attrs):
            continue
        meta = object_appearance(attrs, layers, materials)
        if isinstance(obj.Geometry, r3.InstanceReference):
            name = placed_block_name(attrs, obj.Geometry, blocks, index)
            for part in instance_to_objects(obj.Geometry, name, meta, blocks,
                                            layers, materials, step,
                                            definitions, str(attrs.Id)):
                counter += 1
                out.append(part)
            continue
        geo = obj.Geometry
        clip = clipping_plane(attrs, geo, meta)
        if clip is not None:
            counter += 1
            out.append((*clip, meta))
            continue
        dot = text_dot(attrs, geo, meta)
        if dot is not None:
            counter += 1
            out.append((dot[0] or f"3dm object {counter:02d}", dot[1], meta))
            continue
        picture = picture_frame(attrs, geo, model)
        if picture is not None:
            counter += 1
            out.append((attrs.Name or f"3dm object {counter:02d}", picture,
                        meta))
            continue
        if worth_deferring(geo, meta):
            # Held by the geometry rather than the model: rhino3dm hands
            # out an object that outlives the file it was read from, so
            # putting one aside does not keep the whole drawing open.
            counter += 1
            name = attrs.Name or f"3dm object {counter:02d}"
            out.append((name, DeferredShape(
                lambda g=geo, p=patterns, i=index:
                    _put_off(g, p, path, i),
                kind=file_kind(geo)), meta))
            continue
        for shape in object_to_shapes(geo, step, source=(path, index)):
            if shape is None or shape.IsNull():
                continue
            counter += 1
            name = attrs.Name or f"3dm object {counter:02d}"
            out.append((name, shape, meta))
    file_units = model.Settings.ModelUnitSystem.name
    if cameras is not None:
        cameras.update(scaled_cameras(read_cameras(model), file_units,
                                      units))
    return fresh_groups(in_units(out, file_units, units, notes))


# ------------------------------------------------------------------- export

def _write_material(model, seen: dict, material: dict) -> int:
    """Add a material to the file, or reuse one already written.

    A drawing has a few materials and thousands of objects using them, so
    identical ones are shared rather than written out per object.
    """
    color = material.get("color") or (0.5, 0.5, 0.5)
    key = (tuple(color), material.get("opacity", 1.0),
           material.get("roughness", 0.55), material.get("metallic", 0.0))
    if key in seen:
        return seen[key]

    mat = r3.Material()
    mat.DiffuseColor = (int(color[0] * 255), int(color[1] * 255),
                        int(color[2] * 255), 255)
    mat.Transparency = 1.0 - _clamp(key[1])
    mat.Shine = (1.0 - _clamp(key[2])) * MAX_SHINE
    mat.Reflectivity = _clamp(key[3])
    seen[key] = model.Materials.Add(mat)
    return seen[key]


def _parents_first(layers) -> list:
    """The layers, every parent ahead of the children under it.

    Layers come back in the order they were made, and moving one under a
    layer made after it does not change that. Writing a child first would
    leave it pointing at a parent that has no guid yet, and the branch
    would come out flat.
    """
    out, seen = [], set()
    for layer in layers.all():
        for la in [*reversed(layers.ancestors(layer.id)), layer]:
            if la.id not in seen:
                seen.add(la.id)
                out.append(la)
    return out


def export_3dm(scene, path: str, only_ids: list | None = None,
               version: int = 8, progress=None) -> float:
    """Write the file. Returns how far from the origin a mesh in it
    reaches, 0 without any: only those are in single precision."""
    model = r3.File3dm()
    # A new file says millimetres whatever it holds.
    model.Settings.ModelUnitSystem = _RHINO_UNITS[scene.units]
    layer_index = {}
    layer_guid = {}
    from . import layers_in_use
    kept = layers_in_use(scene, only_ids)
    for layer in _parents_first(scene.layers):
        if kept is not None and layer.id not in kept:
            continue
        rl = r3.Layer()
        rl.Name = layer.name
        rl.Color = (int(layer.color[0] * 255), int(layer.color[1] * 255),
                    int(layer.color[2] * 255), 255)
        # The layer's own switch, and the one it is showing with its
        # parents counted. Rhino reads Visible as the second and keeps the
        # first on the side, which is how switching a parent back on knows
        # what to leave off.
        rl.Visible = bool(scene.layers.is_visible(layer.id))
        rl.SetPersistentVisibility(bool(layer.visible))
        rl.Locked = bool(scene.layers.is_locked(layer.id))
        rl.SetPersistentLocking(bool(layer.locked))
        rl.PlotWeight = float(layer.print_width)   # mm; 0 = device default
        rl.PlotColor = (*(int(round(c * 255)) for c in layer.print_color), 255)
        if layer.parent in layer_guid:
            rl.ParentLayerId = layer_guid[layer.parent]
        idx = model.Layers.Add(rl)
        layer_index[layer.id] = idx
        # Add is what gives a layer its guid, and a child needs its
        # parent's, which is why the parents go in first.
        layer_guid[layer.id] = model.Layers[idx].Id

    objs = scene.all()
    if only_ids:
        objs = [o for o in objs if o.id in only_ids]
    out = _Out(scene, model, int(version), layer_index)
    # each group an object sits in one of the file's, outermost first: Rhino
    # keeps an object in all of them, and nests them by what they hold
    for obj in objs:
        for gid in group_chain(obj.group_id):
            out.group(gid)
    if any(o.clip_plane for o in objs):
        lo, hi = _extent(objs)
        out.view_ids = rhino_write.standard_views(model, lo, hi)
    instances, loose = _instances(scene, objs)
    for n, obj in enumerate(loose):
        if progress is not None:
            progress(n / max(1, len(loose) + len(instances)))
        out.add(obj)
    for n, (bid, members, matrix) in enumerate(instances):
        if progress is not None:
            progress((len(loose) + n) / (len(loose) + len(instances)))
        out.place(bid, members, matrix)

    if not model.Write(path, int(version)):
        raise IOError(f"Could not write 3dm file: {path}")
    rhino_write.write_pattern_table(path, out.patterns.table)
    return out.mesh_reach


def _extent(objs) -> tuple:
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for obj in objs:
        try:
            a, b = geometry.bbox(obj.shape)
        except Exception:                                       # noqa: BLE001
            continue
        lo, hi = np.minimum(lo, a), np.maximum(hi, b)
    if not np.isfinite(lo).all():
        return (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    return tuple(lo), tuple(hi)


def _instances(scene, objs) -> tuple:
    """([(block id, members, placement)], the rest): the objects that
    together place one block whole and untouched, as Rhino places a
    block, and every other object on its own."""
    found, loose = {}, []
    for obj in objs:
        chain = group_chain(obj.group_id)
        base = scene.instance_base(obj)
        if obj.block_id not in scene.block_defs or not chain \
                or base is None:
            loose.append(obj)
            continue
        found.setdefault((obj.block_id, chain[-1]), []).append(
            (obj, base[1]))
    instances = []
    for (bid, _group), placed in found.items():
        members = [o for o, _m in placed]
        shapes = scene.block_defs[bid].get("shapes", ())
        matrix = placed[0][1]
        whole = (sorted(o.block_member for o in members)
                 == list(range(len(shapes))))
        if whole and all(np.allclose(m, matrix, atol=1e-9)
                         for _o, m in placed):
            instances.append((bid, members, matrix))
        else:
            loose.extend(members)
    return instances, loose


class _Out:
    """Everything going into one .3dm: what each object is written as,
    and the patterns, looks, materials, groups and blocks they share."""

    def __init__(self, scene, model, version: int, layer_index: dict):
        self.scene, self.model, self.version = scene, model, version
        self.layer_index = layer_index
        self.patterns = rhino_write.Patterns()
        self.looks = rhino_write.Looks()
        self.materials = {}
        self.groups = {}
        self.definitions = {}
        self.view_ids = {}
        self.pictures = {}
        self.mesh_reach = 0.0

    def group(self, gid=None) -> int:
        """The file's group for `gid`, or a new one of its own."""
        if gid is None or gid not in self.groups:
            self.model.Groups.Add(r3.Group())
            index = len(self.model.Groups) - 1
            if gid is None:
                return index
            self.groups[gid] = index
        return self.groups[gid]

    def attributes(self, obj, groups=True) -> r3.ObjectAttributes:
        attrs = r3.ObjectAttributes()
        attrs.Name = obj.name
        attrs.LayerIndex = self.layer_index.get(obj.layer_id, 0)
        # Hidden goes with the object: a file saved mid-work should open
        # elsewhere looking the way it was left (GitHub #5).
        attrs.Visible = bool(obj.visible)
        # An object that overrides its layer has to say so, or opening a
        # file and saving it flattens every object onto its layer's colour.
        if obj.color is not None:
            _colour(attrs, obj.color)
        if obj.material:
            attrs.MaterialIndex = _write_material(self.model, self.materials,
                                                  obj.material)
            attrs.MaterialSource = r3.ObjectMaterialSource.MaterialFromObject
        for key, value in (obj.user_text or {}).items():
            attrs.SetUserString(key, value)
        if groups:
            for gid in group_chain(obj.group_id):
                attrs.AddToGroup(self.group(gid))
        if obj.draw_order:
            attrs.DisplayOrder = int(obj.draw_order)
        return attrs

    def add(self, obj):
        items = self.geometries(obj, obj.shape)
        own = self.group() if len(items) > 1 and _of_parts(obj.shape) \
            else None
        for geo, tweak in items:
            attrs = self.attributes(obj)
            if own is not None:
                attrs.AddToGroup(own)
            if tweak is not None:
                tweak(attrs)
            self.model.Objects.Add(geo, attrs)

    def place(self, bid, members, matrix):
        """A block instance: its definition written once, then placed."""
        if bid not in self.definitions:
            geos, attrs = [], []
            for obj in sorted(members, key=lambda o: o.block_member):
                base = self.scene.block_defs[bid]["shapes"][obj.block_member]
                for geo, tweak in self.geometries(obj, base):
                    a = self.attributes(obj, groups=False)
                    a.Name = _member_name(obj.name, len(members))
                    if tweak is not None:
                        tweak(a)
                    geos.append(geo)
                    attrs.append(a)
            name = self.scene.block_defs[bid].get("name") or "Block"
            index = self.model.InstanceDefinitions.Add(
                name, "", "", "", r3.Point3d(0, 0, 0), tuple(geos),
                tuple(attrs))
            self.definitions[bid] = self.model.InstanceDefinitions[index].Id
        xform = r3.Transform(1.0)
        for r in range(4):
            for c in range(4):
                setattr(xform, f"M{r}{c}", float(matrix[r, c]))
        first = members[0]
        attrs = self.attributes(first, groups=False)
        attrs.Name = _instance_name(first.name, len(members))
        attrs.ColorSource = r3.ObjectColorSource.ColorFromLayer
        for gid in group_chain(first.group_id)[:-1]:
            attrs.AddToGroup(self.group(gid))
        self.model.Objects.AddInstanceObject(
            r3.InstanceReference(self.definitions[bid], xform), attrs)

    # ------------------------------------------------ one shape, as Rhino's

    def geometries(self, obj, shape) -> list:
        """[(Rhino geometry, attribute tweak or None)] for one shape."""
        from ..core.hatch import HatchGroup
        from ..core.level import LevelShape
        from ..core.mesh import MeshShape
        from ..core.picture import PictureShape
        rw = rhino_write
        if isinstance(shape, TextShape):
            text = rw.text_of(shape, self.looks)
            return [(text, None)] if text is not None else \
                self._curves(shape)
        if isinstance(shape, DimensionShape):
            dim = rw.dimension_of(shape, self.looks)
            return [(dim, None)] if dim is not None else self._curves(shape)
        if isinstance(shape, LevelShape):
            curves, hatches, texts = shape.cast()
            return [item for part in (*curves, *hatches, *texts)
                    for item in self.geometries(obj, part)]
        if isinstance(shape, HatchGroup):
            return [item for part in _children(shape)
                    for item in self.geometries(obj, part)]
        if isinstance(shape, HatchShape):
            return self._hatch(obj, shape)
        if isinstance(shape, PictureShape):
            return self._picture(obj, shape)
        if isinstance(shape, MeshShape):
            return self._mesh(shape)
        kind = geometry.shape_kind(shape)
        if kind == "pointcloud":
            return []
        if kind == "point" and shape.ShapeType() != occ.VERTEX:
            return [item for part in _children(shape)
                    for item in self.geometries(obj, part)]
        if kind == "point":
            p = r3.Point3d(*geometry.point_coords(shape))
            text = (obj.annotation or {}).get("text")
            return [(r3.TextDot(text, p) if text else r3.Point(p), None)]
        if kind == "curve":
            curves = rw.curves_of(shape)
            if curves:
                return [(c, None) for c in curves]
            return self._curves(shape)
        if kind in ("surface", "solid"):
            if obj.clip_plane and kind == "surface":
                clip = self._clipping(obj, shape)
                if clip:
                    return clip
            brep = rhino_brep.brep_object(shape)
            if brep is not None:
                return [(brep, None)]
        if kind == "compound":
            parts = _children(shape)
            if len(parts) > 1:
                return [item for part in parts
                        for item in self.geometries(obj, part)]
        return self._mesh(shape)

    def _curves(self, shape) -> list:
        """Its edges as NURBS curves, what anything drawn in lines falls
        back to."""
        out = []
        for edge in geometry.edges_of(shape):
            nc = _shape_to_r3_curve(edge)
            if nc is not None:
                out.append((nc, None))
        return out

    def _mesh(self, shape) -> list:
        mesh = tessellate(shape)
        if not mesh.has_faces:
            return []
        self.mesh_reach = max(self.mesh_reach,
                              float(np.abs(mesh.vertices).max()))
        rm = r3.Mesh()
        for v in mesh.vertices:
            rm.Vertices.Add(float(v[0]), float(v[1]), float(v[2]))
        for t in mesh.triangles:
            rm.Faces.AddFace(int(t[0]), int(t[1]), int(t[2]))
        rm.Normals.ComputeNormals()
        return [(rm, None)]

    def _hatch(self, obj, shape) -> list:
        """A Rhino hatch in the colour it is filled with here: Rhino fills
        a hatch in the object's. Rhino 5 knows no system patterns, so a
        line hatch goes to it as the lines it is drawn with, and a solid
        one as its filled mesh (#33)."""
        if self.version >= 6:
            index, scale = self.patterns.index_and_scale(shape)
            hatch = rhino_write.hatch_object(shape.region, shape.frame, index,
                                             scale, math.radians(shape.angle))
            if hatch is not None:
                tweak = None
                if str((obj.hatch_style or {}).get("color", "")
                       ).startswith("#"):
                    color, _ground = self.scene.hatch_look_of(obj)
                    if color is not None:
                        def tweak(attrs, color=color):
                            _colour(attrs, color)
                return [(hatch, tweak)]
        if not shape.solid:
            return self._curves(shape)
        return self._mesh(shape)

    def _clipping(self, obj, shape) -> list:
        import uuid
        from ..core import clipping
        if len(geometry.faces_of(shape)) != 1:
            return []
        faces = [shape]
        # Rhino 7 has no depth: a slab is two planes facing away from it.
        half = clipping.thickness(obj.clip_plane) / 2.0
        if half:
            n = np.asarray(geometry.face_normal(geometry.faces_of(shape)[0]))
            faces = [geometry.translate(shape, tuple(n * half)),
                     geometry.flip_surface(
                         geometry.translate(shape, tuple(-n * half)))]
        out = []
        for part in faces:
            object_id = uuid.uuid4()
            geo = rhino_write.clipping_object(
                geometry.faces_of(part)[0], obj.clip_plane, self.view_ids,
                object_id)
            if geo is None:
                return []

            def tweak(attrs, object_id=object_id):
                attrs.Id = object_id
            out.append((geo, tweak))
        return out

    def _picture(self, obj, shape) -> list:
        """A picture frame as Rhino's Picture makes one: a rectangle
        wearing a material whose bitmap is the image, the image embedded
        in the file."""
        data = shape.plane.get("image_data")
        if not data or shape.plane.get("region_brep"):
            return self._mesh(shape)
        path = self._embedded(shape.plane.get("path") or "picture.png", data)
        if path is None:
            return self._mesh(shape)
        material = r3.Material()
        material.Name = os.path.basename(path)
        material.SetBitmapTexture(path)
        index = self.model.Materials.Add(material)

        def tweak(attrs):
            attrs.MaterialIndex = index
            attrs.MaterialSource = r3.ObjectMaterialSource.MaterialFromObject
        return [(rhino_write.picture_object(shape), tweak)]

    def _embedded(self, name: str, data: bytes) -> str | None:
        """The path a picture's image is embedded in the file under."""
        import hashlib
        import tempfile
        key = hashlib.sha1(data).hexdigest()
        if key in self.pictures:
            return self.pictures[key]
        folder = os.path.join(tempfile.gettempdir(), "blackbyrd3d-pictures",
                              key[:12])
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, os.path.basename(name) or "picture.png")
        with open(path, "wb") as fh:
            fh.write(data)
        embedded = r3.EmbeddedFile.Read(path)
        if embedded is None:
            return None
        self.model.EmbeddedFiles.Add(embedded)
        self.pictures[key] = path
        return path


def _instance_name(name: str, total: int) -> str:
    """The instance a piece of a block was named after on the way in."""
    return name if total == 1 else name.rsplit(": ", 1)[0]


def _member_name(name: str, total: int) -> str:
    """The piece's own name, without the instance's in front."""
    return "" if total == 1 else name.rsplit(": ", 1)[-1]


def _colour(attrs, color):
    attrs.ObjectColor = (*(int(round(c * 255)) for c in color[:3]), 255)
    attrs.ColorSource = r3.ObjectColorSource.ColorFromObject


def _children(shape) -> list:
    from OCP.TopoDS import TopoDS_Iterator
    out, it = [], TopoDS_Iterator(shape)
    while it.More():
        out.append(it.Value())
        it.Next()
    return out


def _of_parts(shape) -> bool:
    """Whether a shape is one object here and several in Rhino, which a
    group of its own keeps together."""
    from ..core.hatch import HatchGroup
    from ..core.level import LevelShape
    return isinstance(shape, (LevelShape, HatchGroup))
