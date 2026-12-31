"""Object snaps: end, mid, center, quad, intersection, perpendicular, near.

Static candidates (end/mid/center/quad) are cached per object; intersections
are cached per scene revision; perpendicular and near are computed against
the cursor each query.
"""

from __future__ import annotations

import math
import threading
import time

import numpy as np

from . import geometry, occ
from .pointcloud import PointCloudShape

SNAP_TYPES = ("end", "point", "mid", "center", "quad", "int", "appint", "perp",
              "near")

# priority when several candidates fall inside the pick radius
class SnapHit(tuple):
    """(point, kind) as before, and `kinds`: every snap that lands on that
    same point, best first, as a midpoint that is also a perpendicular."""

    def __new__(cls, point, kind, kinds=None):
        hit = super().__new__(cls, (point, kind))
        hit.kinds = list(kinds or [kind])
        return hit


_PRIORITY = {"end": 0, "point": 0, "int": 1, "appint": 2, "quad": 3, "mid": 4,
             "center": 5, "perp": 6, "near": 7}

# What a step of priority is worth, in pixels of distance from the cursor.
# Priority used to decide outright: an end anywhere in the pick radius beat
# the midpoint right under the cursor, so on a short edge, or zoomed out,
# Mid never won. Now the nearest wins, and priority only settles what lies
# about as near: an end and a mid a few pixels apart still go to the end.
_PRIORITY_PX = 1.0

# How far from the cursor a snap is caught, in pixels.
SNAP_RADIUS_PX = 16.0

# A center sits in empty space with nothing on screen to aim at, so it
# reaches further.
_REACH = {"center": 1.75}

# How many screen segments near the cursor get paired up. Every pair is
# tried, so the cost is square, and a drawing dense enough to put more than
# this many edges under one pick radius is one where the answer would be a
# guess anyway.
_APPARENT_LIMIT = 160

# Two crossing segments this close along the line of sight are the same
# point in space, which means they really meet: that is `int`'s answer, and
# it is also what every corner of a polyline looks like from here.
_APPARENT_GAP = 1e-6

# How long one mouse move works on new outlines of cut objects.
_SECTION_BUDGET_S = 0.03

# Points of a scan the first step of a snap looks through.
_CLOUD_BATCH = 40_000

# A scan with more points than this is snapped to only once its index is
# there; a smaller one is indexed on the spot.
_CLOUD_WAITS_OVER = 2_000_000

# How close to a guide's line the cursor has to come to be drawn onto it.
# Tighter than the pick radius: a rail runs the whole width of the view, so
# a wide one would catch the cursor everywhere it went.
GUIDE_ALIGN_PX = 8.0


def _clip_slack(eq) -> float:
    """How far on the cut side a point may sit and still count as on the
    plane: a corner lying in it is kept, as the shader keeps it.

    Scale the world-distance tolerance by the normal, so translating a
    drawing to survey coordinates never widens the visible half-space.
    """
    return 1e-6 * float(np.linalg.norm(eq[:3]))


def in_sight(points, clip) -> np.ndarray:
    """Which points the clipping planes leave in sight, as a mask.

    `clip` holds the view's clip equations, each kept where it comes out
    positive (`clip_equation` in ui/viewport.py)."""
    pts = np.asarray(points, float).reshape(-1, 3)
    keep = np.ones(len(pts), bool)
    for eq in clip or ():
        eq = np.asarray(eq, float)
        keep &= pts @ eq[:3] + eq[3] >= -_clip_slack(eq)
    return keep


def _clipped_segments(a3, b3, clip):
    """Segments cut back to the part the clipping planes leave in sight.

    Returns the new ends and a mask of the segments with anything left."""
    a3, b3 = np.array(a3, float), np.array(b3, float)
    keep = np.ones(len(a3), bool)
    for eq in clip or ():
        eq = np.asarray(eq, float)
        slack = _clip_slack(eq)
        da = a3 @ eq[:3] + eq[3]
        db = b3 @ eq[:3] + eq[3]
        keep &= (da >= -slack) | (db >= -slack)
        cross = (da < -slack) != (db < -slack)
        t = np.where(cross, da / np.where(cross, da - db, 1.0), 0.0)
        hit = a3 + (b3 - a3) * t[:, None]
        a_out = cross & (da < -slack)
        b_out = cross & (db < -slack)
        a3[a_out] = hit[a_out]
        b3[b_out] = hit[b_out]
    return a3, b3, keep


def parallel_lift(eye) -> float:
    """How far a parallel view's eye plane has to move back to be in front
    of everything drawn, or 0 when it already is."""
    if getattr(eye, "projection", None) != "parallel":
        return 0.0
    planes = getattr(eye, "clip_planes", None)
    if planes is None:
        return 0.0
    near = float(planes()[0])
    return -near + 1.0 if near < 0 else 0.0


class LiftedEye:
    """An eye whose depths, and rays, start `lift` behind it."""

    def __init__(self, eye, lift: float):
        self._eye = eye
        self._lift = lift

    def __getattr__(self, name):
        return getattr(self._eye, name)

    def project(self, points, width, height, *args, **kwargs):
        out = self._eye.project(points, width, height, *args, **kwargs)
        out[:, 2] += self._lift
        return out

    def ray_through(self, px, py, width, height):
        origin, direction = self._eye.ray_through(px, py, width, height)
        return (np.asarray(origin, float)
                - np.asarray(direction, float) * self._lift, direction)


def lifted(eye):
    """`eye` as it sees what a parallel view draws. Zoomed in, or in a model
    far up the Z axis, a Top view's eye plane sinks into the model, and
    what is above it, though drawn, would count as behind the eye: not
    picked by a band and not snapped to."""
    if isinstance(eye, LiftedEye):
        return eye
    lift = parallel_lift(eye)
    return LiftedEye(eye, lift) if lift else eye


def ahead_of_eye(a3, b3, camera, width, height):
    """Segments (N, 3) to (N, 3) with an end behind a perspective eye cut
    back to just before it. Zoomed in on a long edge, one end is behind
    you while the rest is in plain view, and an end back there has no
    place on screen to measure from."""
    a3, b3 = np.array(a3, float), np.array(b3, float)
    if (not len(a3)
            or getattr(camera, "projection", "parallel") == "parallel"):
        return a3, b3
    za = np.asarray(camera.project(a3, width, height), float)[:, 2]
    zb = np.asarray(camera.project(b3, width, height), float)[:, 2]
    # depth runs evenly along the segment in space
    near = 1e-3 * np.maximum(za, zb)
    for end, z, other in ((a3, za, zb), (b3, zb, za)):
        out = (z < near) & (other > 0)
        if out.any():
            t = ((near - z)[out] / (other - z)[out])[:, None]
            end[out] += t * ((b3 if end is a3 else a3)[out] - end[out])
    return a3, b3


# Points along a curved cut, for Near to run along it.
_SECTION_SAMPLES = 48


def _with_true_planes(shape) -> list:
    """The faces of a shape for cutting, the flat ones on a real plane.

    A Rhino file holds a flat face as a NURBS: cut as one it takes forty
    times as long, and gives a straight edge whose middle is not in the
    middle."""
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.Geom import Geom_Plane
    from OCP.GeomLib import GeomLib_IsPlanarSurface
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS_Face, TopoDS_Iterator
    from OCP.gp import gp_Ax3, gp_Vec
    from .occ import gp_Dir, gp_Pnt
    builder = BRep_Builder()
    out = []
    for face in geometry.faces_of(shape):
        flat = face
        surface = BRep_Tool.Surface_s(face)
        if not isinstance(surface, Geom_Plane):
            check = GeomLib_IsPlanarSurface(surface, 1e-7)
            if check.IsPlanar():
                u0, u1, v0, v1 = surface.Bounds()
                p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                surface.D1((u0 + u1) / 2, (v0 + v1) / 2, p, du, dv)
                normal = du.Crossed(dv)
                if normal.Magnitude() > 1e-14:
                    # facing as the surface does, or the wires turn inside out
                    frame = gp_Ax3(p, gp_Dir(normal),
                                   check.Plan().Position().XDirection())
                    flat = TopoDS_Face()
                    builder.MakeFace(flat, Geom_Plane(frame),
                                     TopLoc_Location(),
                                     BRep_Tool.Tolerance_s(face))
                    wires = TopoDS_Iterator(
                        face.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
                    while wires.More():
                        builder.Add(flat, wires.Value())
                        wires.Next()
        out.append(flat)
    return out


class _Section:
    """The outline a clipping plane cuts out of a solid or a surface, worked
    out a face at a time: a curved face takes 20 ms, a detailed solid at
    once held up the cursor for a second."""

    def __init__(self, shape, eq):
        from .occ import gp_Dir, gp_Pln, gp_Pnt
        eq = np.asarray(eq, float)
        n = -eq[:3]
        o = n * eq[3] / float(n @ n)
        self._plane = gp_Pln(gp_Pnt(*o), gp_Dir(*n))
        self._eq = eq
        try:
            self._faces = _with_true_planes(shape)[::-1]
        except Exception:                                  # noqa: BLE001
            self._faces = []
        self._edges: list = []
        self.found = None               # (points, segments) once done

    def work(self, budget_s: float) -> bool:
        """Go on for a moment; True once `found` is there."""
        start = time.perf_counter()
        while self._faces:
            self._cut(self._faces.pop())
            if self._faces and time.perf_counter() - start > budget_s:
                return False
        if self.found is None:
            try:
                self.found = _outline(self._edges)
            except Exception:                              # noqa: BLE001
                self.found = [], np.zeros((0, 2, 3))
        return True

    def _cut(self, face):
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
        from OCP.BRepBndLib import BRepBndLib
        from OCP.Bnd import Bnd_Box
        box = Bnd_Box()
        BRepBndLib.Add_s(face, box, False)
        if box.IsVoid():
            return
        lo, hi = np.array(box.Get()).reshape(2, 3)
        n, d = self._eq[:3], self._eq[3]
        slack = 1e-6 * float(np.linalg.norm(n))
        if (np.where(n > 0, hi, lo) @ n + d < -slack
                or np.where(n > 0, lo, hi) @ n + d > slack):
            return
        try:
            sec = BRepAlgoAPI_Section(face, self._plane)
            sec.Build()
            if sec.IsDone():
                self._edges.extend(geometry.edges_of(sec.Shape()))
        except Exception:                                  # noqa: BLE001
            pass


def _section_of(obj, eq) -> tuple:
    """The whole of a _Section: how the outline snaps, its mids, centres and
    quadrants (its corners are Int, see _plane_cuts_near), and its segments
    for Near."""
    section = _Section(obj.shape, eq)
    section.work(math.inf)
    return section.found


def _outline(edges) -> tuple:
    from OCP.GeomAbs import GeomAbs_CurveType
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TopTools import TopTools_HSequenceOfShape
    from .tolerance import tol
    single, segs, met = [], [], set()
    for e in edges:
        ad = occ.edge_adaptor(e)
        t0, t1 = ad.FirstParameter(), ad.LastParameter()
        count = (2 if ad.GetType() == GeomAbs_CurveType.GeomAbs_Line
                 else _SECTION_SAMPLES)
        run = [ad.Value(t) for t in np.linspace(t0, t1, count)]
        run = np.array([(q.X(), q.Y(), q.Z()) for q in run], float)
        # an edge lying in the plane comes from both faces it joins
        mid = ad.Value((t0 + t1) / 2)
        spots = [tuple(np.round(q, 5)) for q in (run[0], run[-1])]
        key = (*sorted(spots), tuple(np.round((mid.X(), mid.Y(), mid.Z()), 5)))
        if key in met:
            continue
        met.add(key)
        single.append(e)
        segs.append(np.stack([run[:-1], run[1:]], axis=1))
    if not segs:
        return [], np.zeros((0, 2, 3))

    def joined(edges):
        loose, wires = TopTools_HSequenceOfShape(), TopTools_HSequenceOfShape()
        for e in edges:
            loose.Append(e)
        ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(loose, tol(), False,
                                                       wires)
        return [wires.Value(i) for i in range(1, wires.Length() + 1)]

    wires = joined(single)
    if len(single) < len(edges) and not all(w.Closed() for w in wires):
        # an outline that runs out and back along an edge needs it twice
        wires = joined(edges)
    points = [(p, kind) for wire in wires
              for p, kind in _static_snap_points(wire)
              if kind != "end"]
    return points, np.concatenate(segs)


# A mesh offers its corners while it is small enough for that to stay
# quick. Not the middles of its edges, nor Near along them: a terrain or a
# scan is every one of its triangles, and those caught the cursor anywhere.
MESH_SNAPS_UP_TO = 200_000


def _static_snap_points(shape, mesh=None) -> list[tuple[tuple, str]]:
    """point / end / mid / center / quad candidates for one shape. `mesh`,
    its display mesh, gives the middles of its faces quickly."""
    # Cloud samples are queried spatially, never expanded into CAD features.
    if isinstance(shape, PointCloudShape):
        return []
    out = []
    seen = set()

    def add(x, y, z, kind):
        key = (round(x, 6), round(y, 6), round(z, 6), kind)
        if key not in seen:
            seen.add(key)
            out.append(((x, y, z), kind))

    from .picture import PictureShape
    if isinstance(shape, PictureShape):
        for a, b in shape.feature_edges().reshape(-1, 2, 3):
            add(*a, "end")
            add(*b, "end")
            add(*((a + b) / 2), "mid")
        add(*shape.centroid(), "center")
        return out

    from .text_object import TextShape
    from .hatch import HatchShape
    from .dimension import DimensionShape
    from .level import LevelShape
    if isinstance(shape, (TextShape, HatchShape, DimensionShape, LevelShape)):
        return shape.snap_points()
    # Any other mesh (an OBJ, an STL, a terrain) snaps at its corners, as
    # ends, and only there.
    from .mesh import MeshShape, _weld
    if isinstance(shape, MeshShape):
        if len(shape.vertices) > MESH_SNAPS_UP_TO:
            return []
        points = _weld(shape.vertices)[0]
        return [(tuple(float(c) for c in p), "end") for p in points]

    if shape.ShapeType() == occ.VERTEX:
        x, y, z = geometry.point_coords(shape)
        add(x, y, z, "point")
        return out

    from OCP.BRep import BRep_Tool
    from OCP.GeomAbs import GeomAbs_CurveType
    from .tolerance import tol
    for edge in geometry.edges_of(shape):
        try:
            if BRep_Tool.Degenerated_s(edge):
                continue                # a pole: no length to have a middle
            ad = occ.edge_adaptor(edge)
            t0, t1 = ad.FirstParameter(), ad.LastParameter()
            p0, p1 = ad.Value(t0), ad.Value(t1)
            closed = p0.Distance(p1) < 1e-9
            if (p0.Distance(p1) < tol()
                    and p0.Distance(ad.Value((t0 + t1) / 2)) < tol()):
                continue
            if not closed:
                add(p0.X(), p0.Y(), p0.Z(), "end")
                add(p1.X(), p1.Y(), p1.Z(), "end")
            pm = ad.Value((t0 + t1) / 2)
            add(pm.X(), pm.Y(), pm.Z(), "mid")

            ct = ad.GetType()
            circ = None
            if ct == GeomAbs_CurveType.GeomAbs_Circle:
                circ = ad.Circle()
            elif ct == GeomAbs_CurveType.GeomAbs_Ellipse:
                el = ad.Ellipse()
                c = el.Location()
                add(c.X(), c.Y(), c.Z(), "center")
            if circ is not None:
                c = circ.Location()
                add(c.X(), c.Y(), c.Z(), "center")
                if closed:
                    # quadrant points relative to the world axes projected
                    # onto the circle plane
                    n = np.array([circ.Axis().Direction().X(),
                                  circ.Axis().Direction().Y(),
                                  circ.Axis().Direction().Z()])
                    center = np.array([c.X(), c.Y(), c.Z()])
                    r = circ.Radius()
                    ref = np.array([1.0, 0.0, 0.0])
                    qx = ref - np.dot(ref, n) * n
                    if np.linalg.norm(qx) < 1e-9:
                        ref = np.array([0.0, 1.0, 0.0])
                        qx = ref - np.dot(ref, n) * n
                    qx /= np.linalg.norm(qx)
                    qy = np.cross(n, qx)
                    for d in (qx, -qx, qy, -qy):
                        q = center + r * d
                        add(q[0], q[1], q[2], "quad")
        except Exception:
            continue
    for c in _area_centers(shape, mesh):
        add(*c, "center")
    return out


# Every face of a surface or solid offers its middle to Cen, while there
# are few enough faces for that to stay quick.
FACE_CENTERS_UP_TO = 500


def _area_centers(shape, mesh=None) -> list[tuple]:
    """Cen on what encloses an area: the middle of each face, and of the
    region a closed planar curve bounds (a rectangle, a closed polyline)."""
    kind = geometry.shape_kind(shape)
    if kind == "curve":
        try:
            if not geometry.is_closed_curve(shape):
                return []
            region = geometry.planar_face(shape)
        except Exception:                                  # noqa: BLE001
            return []
        faces = [region]
    elif kind in ("surface", "solid"):
        faces = geometry.faces_of(shape)
        if len(faces) > FACE_CENTERS_UP_TO:
            return []
        found = _mesh_face_centers(mesh, len(faces))
        if found is not None:
            return found
    else:
        return []
    out = []
    for face in faces:
        try:
            out.append(geometry.pnt_tuple(
                occ.surface_properties(face).CentreOfMass()))
        except Exception:                                  # noqa: BLE001
            continue
    return out


def _mesh_face_centers(mesh, n_faces):
    """The middle of each of a shape's faces off its display mesh, or None
    when the mesh does not say which triangle is which face's. Integrating
    the faces took seconds on a solid with a few hundred freeform faces;
    the triangles give the same middle for a flat face and one within the
    meshing tolerance for a curved one."""
    if mesh is None or not n_faces or not len(mesh.triangles):
        return None
    owner = np.asarray(mesh.face_of_triangle)
    if len(owner) != len(mesh.triangles) or owner.max() >= n_faces             or owner.min() < 0:
        return None
    v = np.asarray(mesh.vertices, float)
    tri = np.asarray(mesh.triangles)
    a, b, c = v[tri[:, 0]], v[tri[:, 1]], v[tri[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    weight = np.bincount(owner, area, minlength=n_faces)
    sums = np.zeros((n_faces, 3))
    np.add.at(sums, owner, (a + b + c) / 3.0 * area[:, None])
    held = weight > 0
    return [tuple(float(x) for x in p)
            for p in sums[held] / weight[held, None]]


def _boxes_reaching(boxes, camera, px, py, width, height,
                    radius_px) -> np.ndarray:
    """Which boxes, seen on screen, come within `radius_px` of the cursor.
    One partly behind the eye counts: its box does not say where on
    screen it is, and nor does one that is not finite."""
    boxes = np.asarray(boxes, float)
    if not len(boxes):
        return np.zeros(0, bool)
    finite = np.isfinite(boxes).all(axis=(1, 2))
    safe = np.where(finite[:, None, None], boxes, 0.0)
    pick = np.array([[x, y, z] for x in (0, 1) for y in (0, 1)
                     for z in (0, 1)])
    corners = safe[:, pick, [0, 1, 2]]                           # (N, 8, 3)
    scr = np.asarray(camera.project(corners.reshape(-1, 3), width, height),
                     float).reshape(len(boxes), 8, 3)
    # A parallel view has no eye to be behind: its depth is measured from
    # a point that can sit inside the drawing, and x and y hold anyway.
    if getattr(camera, "projection", None) == "parallel":
        behind = np.zeros(len(boxes), bool)
    else:
        behind = (scr[:, :, 2] <= 0).any(axis=1)
    lo = scr[:, :, :2].min(axis=1) - radius_px
    hi = scr[:, :, :2].max(axis=1) + radius_px
    over = (lo[:, 0] <= px) & (px <= hi[:, 0]) \
        & (lo[:, 1] <= py) & (py <= hi[:, 1])
    return ~finite | behind | over


def _boxes_on_the_cursor(lo, hi, camera, px, py, width, height,
                         radius_px) -> np.ndarray:
    """Which boxes, given by their (N, 3) corners, the pick circle runs into,
    told in space rather than on screen: a box the eye stands beside covers
    the whole screen, and in a scan those are thousands."""
    origin, ray = (np.asarray(v, float) for v in
                   camera.ray_through(px, py, width, height))
    ray = ray / np.linalg.norm(ray)
    # how wide the circle is at the eye, and how much wider per unit ahead
    wide, spread = 0.0, 0.0
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        o, d = (np.asarray(v, float) for v in camera.ray_through(
            px + dx * radius_px, py + dy * radius_px, width, height))
        wide = max(wide, float(np.linalg.norm(o - origin)))
        spread = max(spread, float(np.linalg.norm(d / float(d @ ray) - ray)))
    ahead = np.maximum((np.where(ray > 0, hi, lo) - origin) @ ray, 0.0)
    pad = (1.1 * (wide + spread * ahead) + 1e-9)[:, None]
    lo = lo - pad - origin
    hi = hi + pad - origin
    safe = np.where(np.abs(ray) < 1e-12, 1e-12, ray)
    t0, t1 = lo / safe, hi / safe
    enter = np.minimum(t0, t1).max(axis=1)
    leave = np.maximum(t0, t1).min(axis=1)
    return leave >= enter


def _reaching(objects, camera, px, py, width, height, radius_px,
              boxes=None) -> list:
    """The objects whose box, seen on screen, comes within `radius_px` of
    the cursor. One that is partly behind the eye is kept: its box does
    not say where on screen it is. `boxes` are their boxes, if known."""
    objects = list(objects)
    if not objects:
        return objects
    if boxes is None:
        boxes = np.array([obj.bbox() for obj in objects], float)
    keep = _boxes_reaching(boxes, camera, px, py, width, height, radius_px)
    return [obj for obj, kept in zip(objects, keep) if kept]


def _edge_box(edge) -> list:
    """A box that holds the edge, from its polygon or its curve's poles."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    box = Bnd_Box()
    try:
        BRepBndLib.Add_s(edge, box, False)
        if not box.IsVoid():
            x0, y0, z0, x1, y1, z1 = box.Get()
            return [[x0, y0, z0], [x1, y1, z1]]
    except Exception:
        pass
    return [[-np.inf] * 3, [np.inf] * 3]


def _straight_feet(parts, base_point) -> list:
    """Feet on the straight edges of `parts`, all solved at once."""
    starts = [a for a, _b, _c, _x in parts if len(a)]
    if not starts:
        return []
    a = np.concatenate(starts)
    span = np.concatenate([b for _a, b, _c, _x in parts if len(b)]) - a
    length2 = np.einsum("ij,ij->i", span, span)
    real = length2 > 1e-24
    t = np.einsum("ij,ij->i", np.asarray(base_point, float) - a,
                  span) / np.where(real, length2, 1.0)
    on = real & (t >= 0.0) & (t <= 1.0)
    return list(map(tuple, (a[on] + t[on, None] * span[on]).tolist()))


def _feet_on(adaptor, base_point) -> list:
    """Feet of the perpendiculars from base_point onto one bent edge."""
    from OCP.Extrema import Extrema_ExtPC
    from .occ import gp_Pnt
    feet = []
    try:
        ext = Extrema_ExtPC(gp_Pnt(*[float(c) for c in base_point]), adaptor)
        if ext.IsDone():
            for s in range(1, ext.NbExt() + 1):
                p = ext.Point(s).Value()
                feet.append((p.X(), p.Y(), p.Z()))
    except Exception:
        pass
    return feet


def _intersections(objects) -> list[tuple]:
    """Pairwise curve-curve intersection points (bbox-filtered)."""
    curves = [(o, geometry.bbox(o.shape)) for o in objects
              if o.kind == "curve"]
    pts = []
    checked = 0
    for i in range(len(curves)):
        for j in range(i + 1, len(curves)):
            if checked > 400:
                return pts
            (oa, (amn, amx)), (ob, (bmn, bmx)) = curves[i], curves[j]
            if any(amn[k] > bmx[k] + 1e-6 or bmn[k] > amx[k] + 1e-6
                   for k in range(3)):
                continue
            checked += 1
            pts.extend(_meeting_points(oa.shape, ob.shape))
    return pts


def _meeting_points(a, b) -> list[tuple]:
    """Where two shapes touch, if they do."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    try:
        dist = BRepExtrema_DistShapeShape(a, b)
        if not dist.IsDone() or dist.Value() > 1e-6:
            return []
        return [(p.X(), p.Y(), p.Z()) for p in
                (dist.PointOnShape1(s) for s in range(1, dist.NbSolution() + 1))]
    except Exception:
        return []


def _crossings_of(shape, objects) -> list[tuple]:
    """Where `shape` crosses the curves of the drawing (bbox-filtered)."""
    mn, mx = geometry.bbox(shape)
    pts = []
    for o in objects:
        if o.kind != "curve":
            continue
        omn, omx = geometry.bbox(o.shape)
        if any(mn[k] > omx[k] + 1e-6 or omn[k] > mx[k] + 1e-6
               for k in range(3)):
            continue
        pts.extend(_meeting_points(shape, o.shape))
    return pts


def _world_param(s, da, db, parallel):
    """Where along a segment in space the screen fraction `s` landed.

    Under a parallel projection the two are the same number. A perspective
    one packs the far half of a segment into fewer pixels, so halfway across
    the screen is not halfway along the line, and reading the 3D point off
    `s` would put the snap somewhere the curve does not go.
    """
    if parallel:
        return s
    den = da * s + db * (1.0 - s)
    flat = np.abs(den) < 1e-12
    return np.where(flat, s, s * da / np.where(flat, 1.0, den))


def _misses_the_cursor(mesh, camera, cursor, width, height, pad) -> bool:
    """True if nothing in this mesh can reach the cursor, cheaply.

    Eight corners answered instead of every segment in the object. The
    projection of a box contains the projection of everything inside it, so
    a cursor outside the corners' screen bounds is outside the object. It
    reads the mesh's own cached bounds and never the B-rep, because a
    drawing read from a file holds its shapes unconverted and asking one
    for a bounding box on every mouse move would convert the lot.
    """
    bounds = mesh.bounds() if hasattr(mesh, "bounds") else None
    if bounds is None:
        return False
    lo, hi = np.asarray(bounds[0], float), np.asarray(bounds[1], float)
    corners = np.array([[x, y, z] for x in (lo[0], hi[0])
                        for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    scr = camera.project(corners, width, height)
    if not (scr[:, 2] > 0).all():
        # part of it is behind the eye, where a corner's pixel means
        # nothing; let the segments speak for themselves
        return False
    return bool(scr[:, 0].min() > cursor[0] + pad
                or scr[:, 0].max() < cursor[0] - pad
                or scr[:, 1].min() > cursor[1] + pad
                or scr[:, 1].max() < cursor[1] - pad)


class _EdgePool:
    """The edges of the objects near the cursor, gathered once for all that
    one mouse move asks of them: gathering, cutting and projecting them
    anew for each question was most of a move in a cut drawing.

    A mesh stays out, its edges being every triangle of a terrain."""

    def __init__(self, objects):
        self.objects = {obj.id: obj for obj in objects if obj.kind != "mesh"}
        self._uncut = None
        self._near: dict = {}

    def near(self, objects, view, clip) -> list:
        """_cursor_segments of these objects, all of them in the pool."""
        key = bool(len(clip or ()))
        if key not in self._near:
            if self._uncut is None:
                self._uncut = _edges_near(
                    _gathered_edges(self.objects.values()), *view)
            self._near[key] = _segments_near(self._uncut, *view, clip)
        return _as_segments(self._near[key], {obj.id for obj in objects})


def _gathered_edges(objects):
    """The edges of the objects in one go: starts, ends, which object each
    is of, its place in that object, and the objects' ids."""
    edges, owners, names, places = [], [], [], []
    for obj in objects:
        e = getattr(getattr(obj, "mesh", None), "edge_segments", None)
        if e is None or not len(e):
            continue
        edges.append(np.asarray(e, float))
        places.append(np.arange(len(e)))
        owners.append(np.full(len(e), len(names)))
        names.append(obj.id)
    if not edges:
        return None
    e = np.concatenate(edges)
    return (e[:, 0, :], e[:, 1, :], np.concatenate(owners),
            np.concatenate(places), names)


def _off_cursor(a3, b3, camera, px, py, width, height):
    """How far, in pixels squared, each segment passes from the cursor, and
    its ends on screen; behind the eye is infinitely far."""
    both = camera.project(np.concatenate([a3, b3]), width, height)
    sa, sb = both[:len(a3)], both[len(a3):]
    ax, ay = sa[:, 0] - px, sa[:, 1] - py
    dx, dy = sb[:, 0] - sa[:, 0], sb[:, 1] - sa[:, 1]
    t = np.clip(-(ax * dx + ay * dy)
                / np.maximum(dx * dx + dy * dy, 1e-12), 0.0, 1.0)
    d2 = (ax + dx * t) ** 2 + (ay + dy * t) ** 2
    d2[(sa[:, 2] <= 0) | (sb[:, 2] <= 0)] = np.inf
    return d2, sa, sb


def _edges_near(edges, camera, px, py, width, height, radius_px):
    """The gathered edges that can pass within the pick radius: the ones
    that do uncut, a cut only ever taking away from them, and the ones
    reaching behind the eye, whose pixels say nothing yet."""
    if edges is None:
        return None
    a3, b3, owner, place, names = edges
    d2, sa, sb = _off_cursor(a3, b3, camera, px, py, width, height)
    # a hair wider: an end cut or cut back is worked out anew
    keep = ((d2 <= (float(radius_px) + 0.01) ** 2)
            | ((sa[:, 2] <= 0) != (sb[:, 2] <= 0)))
    ahead, other = np.maximum(sa[:, 2], sb[:, 2]), np.minimum(sa[:, 2],
                                                              sb[:, 2])
    keep |= (ahead > 0) & (other < 2e-3 * ahead)
    i = np.flatnonzero(keep)
    return a3[i], b3[i], owner[i], place[i], names


def _segments_near(edges, camera, px, py, width, height, radius_px,
                   clip=()):
    """Those of the gathered edges passing within the pick radius: their
    ends, the ends on screen, the owners, the places and the ids."""
    if edges is None:
        return None
    a3, b3, owner, place, names = edges
    if clip:
        a3, b3, cut = _clipped_segments(a3, b3, clip)
        a3, b3, owner, place = a3[cut], b3[cut], owner[cut], place[cut]
    if not len(a3):
        return None
    a3, b3 = ahead_of_eye(a3, b3, camera, width, height)
    d2, sa, sb = _off_cursor(a3, b3, camera, px, py, width, height)
    i = np.flatnonzero(d2 <= float(radius_px) ** 2)
    return a3[i], b3[i], sa[i], sb[i], owner[i], place[i], names


def _as_segments(near, wanted=None) -> list:
    """What _segments_near found as one tuple each, the first so many, of
    the objects with a `wanted` id if given."""
    if near is None:
        return []
    a3, b3, sa, sb, owner, place, names = near
    if wanted is None:
        chosen = range(min(len(a3), _APPARENT_LIMIT))
    else:
        ours = np.array([name in wanted for name in names], bool)
        chosen = np.flatnonzero(ours[owner])[:_APPARENT_LIMIT]
    return [(a3[i], b3[i], sa[i], sb[i], names[owner[i]], int(place[i]))
            for i in chosen]


def _cursor_segments(objects, camera, px, py, width, height, radius_px,
                     clip=(), pool=None):
    """Edges of visible objects passing within the pick radius, on screen.

    Solids come too. The edge of a box is not a curve object and it is still
    a line you can see, so a rail passing over one crosses something. A
    clipping plane cuts them back to what it leaves in sight. `pool` is an
    _EdgePool to take them from.

    Every object's edges are projected in one go: one call per object was
    most of a mouse move on a drawing with hundreds near the cursor.
    """
    objects = list(objects)
    found = []
    if pool is not None:
        pooled = [obj for obj in objects if obj.id in pool.objects]
        if pooled:
            found = pool.near(pooled, (camera, px, py, width, height,
                                       radius_px), clip)
            objects = [obj for obj in objects if obj.id not in pool.objects]
        if not objects:
            return found
    cursor = np.array([float(px), float(py)])
    reaching = []
    for obj in objects:
        mesh = getattr(obj, "mesh", None)
        # eight corners to save projecting the segments is only a saving
        # when there are more than eight of them, and a drawing made of
        # single lines has one each
        if (len(getattr(mesh, "local_edges", ())) > 32
                and _misses_the_cursor(mesh, camera, cursor, width, height,
                                       radius_px)):
            continue
        reaching.append(obj)
    view = camera, px, py, width, height, radius_px
    found += _as_segments(_segments_near(
        _edges_near(_gathered_edges(reaching), *view), *view, clip))
    return found[:_APPARENT_LIMIT]


def _apparent_crossings(objects, camera, px, py, width, height,
                        radius_px, clip=(), pool=None) -> list[tuple]:
    """Where two edges cross on screen without meeting in space.

    A rafter passing over a wall never touches it, so `int` has nothing at
    the place the two cross in a Top view, and that place is often the one
    being pointed at. It is made by where the camera stands, so unlike a
    real intersection there is nothing to cache: turn the view and every one
    of these moves. It is worked out per query, over the handful of segments
    the cursor is already on top of.
    """
    segs = _cursor_segments(objects, camera, px, py, width, height,
                            radius_px, clip, pool)
    return _crossings_on_screen(segs, camera, touching=False)


def _crossings_along(along, objects, camera, px, py, width, height,
                     radius_px, clip=(), pool=None) -> list[tuple]:
    """Where the line a point is held to crosses the edges near the cursor,
    as seen: the points on that line.

    A stretch along one axis is picked on that axis, and the place it has
    to reach is mostly where the axis runs into something drawn: the side
    of a box, an edge of another part. Neither edge need touch the axis in
    space, nor need one end there, so `int` between edges has nothing to
    offer; this offers where the axis passes them on screen, and the point
    is on the axis, so where it lands is where the stretch goes."""
    base, axis = (np.asarray(v, float) for v in along)
    n = np.linalg.norm(axis)
    if n < 1e-12:
        return []
    unit = axis / n
    segs = _cursor_segments(objects, camera, px, py, width, height,
                            radius_px, clip, pool)
    if not segs:
        return []
    # a second point on the axis, a sensible way along it and in front of
    # the eye, so the two project to the axis as it is seen
    reach = max(float(np.linalg.norm(segs[0][0] - base)), 1.0)
    ends = None
    for sign in (1.0, -1.0):
        q = base + sign * reach * unit
        proj = camera.project(np.array([base, q]), width, height)
        if proj[0, 2] > 0 and proj[1, 2] > 0:
            ends = (base, q, proj[0], proj[1])
            break
    if ends is None:
        return []
    p3, q3, sp, sq = ends
    flat = getattr(camera, "projection", "") == "parallel"
    d = sq[:2] - sp[:2]
    out = []
    for _a3, _b3, sa, sb, *_ in segs:
        e = sb[:2] - sa[:2]
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-9 * (np.hypot(*d) * np.hypot(*e) + 1.0):
            continue                        # running along the axis
        w = sa[:2] - sp[:2]
        s_line = (w[0] * e[1] - w[1] * e[0]) / den
        s_seg = (w[0] * d[1] - w[1] * d[0]) / den
        if not 0.0 <= s_seg <= 1.0:
            continue
        t = float(_world_param(s_line, sp[2], sq[2], flat))
        if not np.isfinite(t):
            continue
        out.append(tuple(p3 + (q3 - p3) * t))
    return out


def _real_crossings(objects, camera, px, py, width, height, radius_px,
                    clip=(), pool=None) -> list[tuple]:
    """Where two curves meet in space, near the cursor: the crossings of
    their drawn segments that agree in depth too. Worked out over the
    segments under the cursor, not every pair of curves in the drawing."""
    curves = [obj for obj in objects if obj.kind == "curve"]
    segs = _cursor_segments(curves, camera, px, py, width, height,
                            radius_px, clip, pool)
    return _crossings_on_screen(segs, camera, touching=True)


def _plane_cuts_near(objects, camera, px, py, width, height, radius_px,
                     clip, pool=None) -> list[tuple]:
    """Where the clipping planes pass through the edges under the cursor:
    the corners of the section a solid shows, the points a curve pierces
    a plane at."""
    if not clip:
        return []
    cut = [obj for obj in objects if not obj.clip_plane
           and not isinstance(obj.shape, PointCloudShape)]
    segs = _cursor_segments(cut, camera, px, py, width, height, radius_px,
                            pool=pool)
    if not segs:
        return []
    a = np.array([s[0] for s in segs], float)
    b = np.array([s[1] for s in segs], float)
    out = []
    for eq in clip:
        eq = np.asarray(eq, float)
        da = a @ eq[:3] + eq[3]
        db = b @ eq[:3] + eq[3]
        cross = (da < 0) != (db < 0)
        if cross.any():
            t = da[cross] / (da[cross] - db[cross])
            out.extend(tuple(q) for q in
                       a[cross] + (b[cross] - a[cross]) * t[:, None])
    return out


def _line_pierces(obj, base, unit) -> list[tuple]:
    """Where the line through `base` along `unit` passes through the faces
    of a solid, a surface or a mesh, both ways along it."""
    if obj.kind in ("solid", "surface"):
        from OCP.BRepIntCurveSurface import BRepIntCurveSurface_Inter
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
        out = []
        try:
            inter = BRepIntCurveSurface_Inter()
            inter.Init(obj.shape, gp_Lin(gp_Pnt(*map(float, base)),
                                         gp_Dir(*map(float, unit))), 1e-7)
            while inter.More():
                p = inter.Pnt()
                out.append((p.X(), p.Y(), p.Z()))
                inter.Next()
        except Exception:
            return []
        return out
    mesh = getattr(obj, "mesh", None)
    if obj.kind != "mesh" or mesh is None or not mesh.has_faces:
        return []
    from ..utils.math3d import ray_triangle_hits
    tris = mesh.triangles
    v0, v1, v2 = (mesh.local[tris[:, k]].astype(float) for k in range(3))
    start = np.asarray(base, float) - mesh.origin
    out = []
    for sign in (1.0, -1.0):
        t = ray_triangle_hits(start, sign * unit, v0, v1, v2)
        out.extend(tuple(base + sign * unit * float(x))
                   for x in t[np.isfinite(t)])
    return out


# How many segment and triangle pairs one mouse move tests for edges going
# through faces, and how many of those it asks the kernel about. Zoomed out
# over a dense model there are more, and no telling which one is meant.
_PIERCE_PAIRS = 100_000
_PIERCE_SOLVES = 48


def _triangles_near(mesh, camera, px, py, width, height,
                    radius_px) -> np.ndarray:
    """Which of a mesh's triangles come within `radius_px` of the cursor
    on screen, going by their boxes."""
    index = mesh.triangle_index()
    if index is None:
        sub = np.arange(len(mesh.triangles))
    else:
        boxes = np.stack([index.mins, index.maxs], axis=1) + mesh.origin
        sub = np.asarray(index.gather(_boxes_reaching(
            boxes, camera, px, py, width, height, radius_px)))
    if not len(sub):
        return sub
    corners, back = np.unique(mesh.triangles[sub], return_inverse=True)
    scr = camera.project(mesh.to_world(mesh.local[corners]), width, height)
    scr = np.asarray(scr, float)[back.reshape(-1)].reshape(-1, 3, 3)
    behind = ((scr[:, :, 2] <= 0).any(axis=1)
              & (getattr(camera, "projection", None) != "parallel"))
    lo, hi = scr[:, :, :2].min(axis=1), scr[:, :, :2].max(axis=1)
    cursor = np.array([px, py], float)
    over = ((lo <= cursor + radius_px) & (hi >= cursor - radius_px)).all(axis=1)
    return sub[behind | over]


def _segments_through(a, b, v0, v1, v2, slack) -> tuple:
    """Every segment against every triangle: which pairs meet, as segment
    and triangle indices, and where. `slack` widens both, as a fraction."""
    e1, e2 = v1 - v0, v2 - v0
    n = np.cross(e1, e2)
    d = (b - a)[:, None, :]
    w = a[:, None, :] - v0[None, :, :]
    den = -np.einsum("skj,kj->sk", np.broadcast_to(d, w.shape), n)
    size = np.linalg.norm(b - a, axis=1)[:, None] * np.linalg.norm(n, axis=1)
    live = np.abs(den) > 1e-9 * size
    safe = np.where(live, den, 1.0)
    t = np.einsum("skj,kj->sk", w, n) / safe
    q = np.cross(w, d)
    u = np.einsum("skj,kj->sk", q, e2) / safe
    v = -np.einsum("skj,kj->sk", q, e1) / safe
    live &= ((t >= -slack) & (t <= 1 + slack) & (u >= -slack)
             & (v >= -slack) & (u + v <= 1 + slack))
    si, ti = np.nonzero(live)
    return si, ti, a[si] + (b[si] - a[si]) * t[si, ti][:, None]


def _edge_through_face(edge, face) -> list[tuple]:
    """Where an edge passes through or ends on a face, off the kernel."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepIntCurveSurface import BRepIntCurveSurface_Inter
    from OCP.GeomAdaptor import GeomAdaptor_Curve
    tol = 1e-6
    out = []
    try:
        ad = occ.edge_adaptor(edge)
        t0, t1 = ad.FirstParameter(), ad.LastParameter()
        inter = BRepIntCurveSurface_Inter()
        if ad.GetType() == occ.GeomAbs_CurveType.GeomAbs_Line:
            inter.Init(face, ad.Line(), tol)
        else:
            curve = BRep_Tool.Curve_s(edge, 0.0, 1.0)
            inter.Init(face, GeomAdaptor_Curve(curve, t0, t1), tol)
        while inter.More():
            if t0 - tol <= inter.W() <= t1 + tol:
                p = inter.Pnt()
                out.append((p.X(), p.Y(), p.Z()))
            inter.Next()
    except Exception:                                      # noqa: BLE001
        return []
    return out


def _crossings_on_screen(segs, camera, touching: bool) -> list[tuple]:
    """Where segments of different objects cross on screen: those that
    meet in depth as well when `touching`, those that pass apart if not."""
    if len(segs) < 2:
        return []
    flat = getattr(camera, "projection", "perspective") == "parallel"
    a3 = np.array([s[0] for s in segs])
    b3 = np.array([s[1] for s in segs])
    sa = np.array([s[2] for s in segs])
    sb = np.array([s[3] for s in segs])

    # every pair at once. A mat of rails over one spot fills the segment
    # budget, and a hundred and sixty of those is thirteen thousand pairs
    # per mouse move, which is a fifth of a second of arithmetic done one
    # pair at a time and under a millisecond done all at once.
    i, j = np.triu_indices(len(segs), k=1)
    if touching:
        # a polyline's own segments meet at every corner it has
        owner = np.array([s[4] for s in segs], object)
        apart = owner[i] != owner[j]
        i, j = i[apart], j[apart]
        if not len(i):
            return []
    p, r = sa[i, :2], sa[j, :2]
    u, v = sb[i, :2] - p, sb[j, :2] - r
    den = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    # running together on screen: either the same line drawn twice, or so
    # nearly so that where they meet is noise
    live = np.abs(den) >= 1e-6 * (np.hypot(u[:, 0], u[:, 1])
                                  * np.hypot(v[:, 0], v[:, 1]) + 1.0)
    safe = np.where(live, den, 1.0)
    w = r - p
    s1 = (w[:, 0] * v[:, 1] - w[:, 1] * v[:, 0]) / safe
    s2 = (w[:, 0] * u[:, 1] - w[:, 1] * u[:, 0]) / safe
    live &= (s1 >= 0.0) & (s1 <= 1.0) & (s2 >= 0.0) & (s2 <= 1.0)

    da1, db1, da2, db2 = sa[i, 2], sb[i, 2], sa[j, 2], sb[j, 2]
    t1 = _world_param(s1, da1, db1, flat)
    t2 = _world_param(s2, da2, db2, flat)
    d1 = da1 + (db1 - da1) * t1
    d2 = da2 + (db2 - da2) * t2
    # one pixel and one depth is one point in space, so the two agreeing on
    # depth means the curves genuinely touch
    if not touching:
        live &= np.abs(d1 - d2) > _APPARENT_GAP

    k = np.nonzero(live)[0]
    if not len(k):
        return []
    # the near one is the one you can see at that pixel; the far one is
    # behind something you are looking at
    first = d1[k] <= d2[k]
    ki, kj = i[k], j[k]
    on_i = a3[ki] + (b3[ki] - a3[ki]) * t1[k][:, None]
    on_j = a3[kj] + (b3[kj] - a3[kj]) * t2[k][:, None]
    if touching:
        # meeting in space, to the drawing's tolerance: a depth this far
        # out from home is too coarse to say it
        from .tolerance import tol
        met = np.linalg.norm(on_i - on_j, axis=1) <= tol()
        return [tuple((p + q) / 2) for p, q in zip(on_i[met], on_j[met])]
    return [tuple(q) for q in np.where(first[:, None], on_i, on_j)]


class SnapIndex:
    def _snappable(self):
        # a sheet's paper has no layers to superpose
        own = getattr(self.scene, "snappable_objects", None)
        return own() if own is not None else self.scene.visible_objects()

    def __init__(self, scene, config=None):
        self.scene = scene
        self._cache: dict[str, tuple[int, list]] = {}
        self._arrays: dict[str, tuple] = {}
        self._int_cache: tuple[int, list] | None = None
        self._on_cache: tuple | None = None
        self._cloud_cache = {}
        self._indexing: list = []       # clouds on a thread for their index
        self._cut_cache = {}
        self._pierce_cache: dict = {}
        self._through_cache: dict = {}
        self._topology_cache: dict = {}
        self._edge_parts: dict[str, tuple] = {}
        self._warm_queue = None
        self.enabled = True
        self.types = {t: t in ("end", "point", "mid", "center", "quad", "int")
                      for t in SNAP_TYPES}
        # Project, as in Rhino: every picked point lands at one height,
        # whatever it snapped to. Not dormant with the master switch. For
        # this session only: every launch starts with it off, at 0.
        self.project_enabled = False
        self.project_z = 0.0
        self.ortho = bool(config.get("ortho")) if config else False
        self.grid_snap = bool(config.get("grid_snap")) if config else False
        self.grid_snap_step = (float(config.get("grid_snap_step", default=1.0))
                               if config else 1.0)
        # Temporary points dropped with a tap of Ctrl while drawing, in world
        # coordinates. They are here because this index is the one thing
        # every pane shares, and a guide dropped in Top is wanted in Front.
        self.guides: list[tuple] = []
        if config is not None:
            osnaps = config.get("osnaps", default={}) or {}
            self.enabled = bool(osnaps.get("enabled", True))
            for t in SNAP_TYPES:
                if t in osnaps:
                    self.types[t] = bool(osnaps[t])
        if hasattr(scene, "add_listener"):
            scene.add_listener(self._warm_clouds, kinds=("objects",))
            self._warm_clouds()

    def _warm_clouds(self):
        """Index newly arrived scans in the background, so the first snap
        on a big cloud does not stall drawing for seconds. Not one that is
        hidden, nor with Point off: nothing would snap to it."""
        if not (self.enabled and self.types.get("point")):
            return
        objects = getattr(self.scene, "objects", None)
        if not isinstance(objects, dict):
            return
        clouds = [obj for obj in list(objects.values())
                  if obj.kind == "pointcloud" and obj.shape_ready
                  and isinstance(obj.shape, PointCloudShape)
                  and obj.shape._index is None]
        if clouds:
            shown = {obj.id for obj in self._snappable()}
            self._index_clouds([obj for obj in clouds if obj.id in shown])

    def _index_clouds(self, clouds):
        """Index these scans on a thread, those not on one already."""
        clouds = [obj for obj in clouds
                  if not any(obj.shape is s for s in self._indexing)]
        if not clouds:
            return
        self._indexing.extend(obj.shape for obj in clouds)

        def build():
            # a second thread for a cloud still building waits on its lock
            for obj in clouds:
                shape = obj.shape
                shape.chunk_index()
                obj.bbox()
                self._indexing[:] = [s for s in self._indexing
                                     if s is not shape]

        threading.Thread(target=build, daemon=True,
                         name="cloud-snap-index").start()

    def rewarm(self):
        """Start warm_step over, the objects having changed."""
        self._warm_queue = None

    def warm_step(self, budget_s: float = 0.008) -> bool:
        """Work out, for a moment at a time, what the first snap would
        otherwise stop for: boxes, the curves' and the texts' points and
        their edges. True once nothing is left.

        On a survey the first snap of a session waited two seconds for the
        lettering alone, and the first second point half a second for the
        contours' edges; done here while the window is idle, neither shows.
        """
        import collections
        import time
        start = time.perf_counter()
        if self._warm_queue is None:
            self._warm_queue = collections.deque(
                obj.id for obj in self._snappable()
                if not isinstance(obj.shape, PointCloudShape))
        queue = self._warm_queue
        while queue:
            if time.perf_counter() - start > budget_s:
                return False
            obj = self.scene.get(queue.popleft())
            if obj is None or not obj.shape_ready:
                continue
            try:
                _box(obj)
                if obj.kind == "curve":
                    self._points(obj)
                    self._edges_by_kind(obj)
            except Exception:
                pass
        return True

    def warm_all(self, progress=None):
        """All of warm_step at once, for an open to finish behind its card:
        a big drawing stuttered for seconds after it came up otherwise.
        `progress(fraction)` answering False stops it."""
        self.rewarm()
        self.warm_step(0.0)
        total = max(1, len(self._warm_queue))
        if progress is not None and progress(0.0) is False:
            return
        while not self.warm_step(0.05):
            if (progress is not None
                    and progress(1.0 - len(self._warm_queue) / total) is False):
                return

    def projected(self, point):
        """`point` at the Project height when Project is on."""
        if not self.project_enabled or point is None:
            return point
        return (float(point[0]), float(point[1]), float(self.project_z))

    # -- caches --

    def _block(self, objects) -> dict:
        """What the snaps need of these objects that a mouse move does not
        change: kept while the scene and the objects stay as they are.

        The points and boxes come from the shapes, which only change with
        the revision; which objects are in sight changes with it too, or
        with a layer switched, which the revision does not see. So the key
        is those and not every object in the list, which on a survey
        drawing was a millisecond of every mouse move."""
        layers = getattr(self.scene, "layers", None)
        if layers is None:
            # a sheet's stand-in replaces what it changes without counting
            # a revision, and holds few enough objects to name each one
            key = ("each", tuple(map(id, objects)),
                   id(getattr(self, "_features", None)))
        else:
            key = (self.scene.revision, len(objects),
                   objects[0].id if objects else None,
                   objects[-1].id if objects else None,
                   getattr(self.scene, "showing_only", None),
                   tuple((la.id, la.visible, la.parent)
                         for la in layers.all()))
        held = getattr(self, "_held_block", None)
        if held is not None and held["key"] == key:
            return held
        clouds = [o for o in objects if isinstance(o.shape, PointCloudShape)]
        # A curve's points are worked out up front: they are quick, and an
        # arc's centre can stand outside its box. The rest only once the
        # cursor comes near them: the middle of every face of every solid
        # held up the first snap after opening a file for ten seconds.
        points, kinds = [], []
        for obj in objects:
            if obj.kind == "curve" and not isinstance(obj.shape,
                                                      PointCloudShape):
                for p, kind in self._points(obj):
                    points.append(p)
                    kinds.append(kind)
        held = {"key": key, "clouds": clouds,
                "points": np.asarray(points, float).reshape(-1, 3),
                "kinds": np.array(kinds, object),
                "boxes": (np.array([_box(o) for o in objects], float)
                          if objects else np.zeros((0, 2, 3))),
                "by_types": None}
        self._held_block = held
        return held

    def _fixed_points(self, block, close):
        """The fixed points of the kinds switched on: every curve's, and
        those of the other objects in `close`."""
        on = tuple(sorted(k for k, v in self.types.items() if v))
        cached = block["by_types"]
        if cached is None or cached[0] != on:
            keep = np.isin(block["kinds"], list(on)) if len(block["kinds"]) \
                else np.zeros(0, bool)
            cached = (on, block["points"][keep], block["kinds"][keep], {})
            block["by_types"] = cached
        pts, kinds = [cached[1]], [cached[2]]
        for obj in close:
            if obj.kind == "curve" or isinstance(obj.shape, PointCloudShape):
                continue
            arr, arr_kinds = self._point_arrays(obj)
            if len(arr_kinds):
                held = cached[3].get(obj.id)
                if held is None or held[0] is not arr:
                    keep = np.isin(arr_kinds, list(on))
                    held = cached[3][obj.id] = (arr, arr[keep],
                                                arr_kinds[keep])
                pts.append(held[1])
                kinds.append(held[2])
        if len(pts) == 1:
            return cached[1], cached[2]
        return np.concatenate(pts), np.concatenate(kinds)

    def _point_arrays(self, obj) -> tuple:
        """An object's points as (N, 3) and their kinds, kept with them."""
        points = self._points(obj)
        held = self._arrays.get(obj.id)
        if held is None or held[0] is not points:
            held = (points,
                    np.asarray([p for p, _k in points], float).reshape(-1, 3),
                    np.array([k for _p, k in points], object))
            self._arrays[obj.id] = held
        return held[1], held[2]

    def _points(self, obj) -> list:
        entry = self._cache.get(obj.id)
        mesh_key = obj.mesh.uid
        if entry is None or entry[0] != mesh_key:
            entry = (mesh_key, self._shape_points(obj))
            self._cache[obj.id] = entry
        return entry[1]

    def _shape_points(self, obj) -> list:
        """A block instance moves the points of one standing elsewhere:
        the middle of every face was seconds of kernel work after each
        move of a detailed block."""
        derive = getattr(self.scene, "instance_derived", None)
        found = (derive(obj, "snaps",
                        lambda shape: _static_snap_points(shape, obj.mesh))
                 if derive is not None
                 and getattr(obj, "block_member", None) is not None
                 else None)
        if found is None:
            return _static_snap_points(obj.shape, obj.mesh)
        points, shift = found
        if not np.any(shift):
            return points
        return [(tuple(float(c) for c in np.add(p, shift)), kind)
                for p, kind in points]

    def _intersection_points(self, objects) -> list:
        key = (self.scene.revision, tuple(obj.id for obj in objects))
        if self._int_cache is None or self._int_cache[0] != key:
            self._int_cache = (key, _intersections(objects))
        return self._int_cache[1]

    def _crossings_of(self, curve, objects) -> list:
        rev = (self.scene.revision, tuple(obj.id for obj in objects))
        cached = self._on_cache
        if cached is None or cached[0] is not curve or cached[1] != rev:
            self._on_cache = cached = (curve, rev, _crossings_of(curve, objects))
        return cached[2]

    def _pierce_points(self, along, objects) -> list:
        """Where a held line passes through the faces near the cursor, kept
        per object while the line and the object stay as they are."""
        base, axis = (np.asarray(v, float) for v in along)
        n = np.linalg.norm(axis)
        if n < 1e-12:
            return []
        unit = axis / n
        line = tuple(np.round(np.concatenate([base, unit]), 9))
        if self._pierce_cache.get("line") != line:
            self._pierce_cache = {"line": line}
        pts = []
        for obj in objects:
            if obj.clip_plane or isinstance(obj.shape, PointCloudShape) \
                    or obj.kind not in ("solid", "surface", "mesh"):
                continue
            entry = self._pierce_cache.get(obj.id)
            if entry is None or entry[0] != obj.mesh.uid:
                entry = (obj.mesh.uid, _line_pierces(obj, base, unit))
                self._pierce_cache[obj.id] = entry
            pts.extend(entry[1])
        return pts

    def _edges_through_faces(self, objects, camera, px, py, width, height,
                             radius_px, clip=(), pool=None) -> list:
        """Where the edges under the cursor pass through the faces of
        another object: the corners of where two solids run into each
        other, the point a curve goes through a surface.

        The display meshes say which edge and which face, the kernel says
        where, and its answer is kept while both objects stay as they are."""
        from OCP.TopoDS import TopoDS_Shape
        objects = [obj for obj in objects if not obj.clip_plane]
        targets = [obj for obj in objects
                   if obj.kind in ("solid", "surface", "compound", "mesh")
                   and obj.mesh.has_faces]
        if not targets or len(objects) < 2:
            return []
        edged = {obj.id: obj for obj in objects
                 if obj.kind in ("curve", "solid", "surface", "compound")
                 and isinstance(obj.shape, TopoDS_Shape)}
        segs = _cursor_segments(edged.values(), camera, px, py, width,
                                height, radius_px, clip, pool)
        # with this many under the cursor there is no telling which is meant
        if not segs or len(segs) >= _APPARENT_LIMIT:
            return []
        a = np.array([s[0] for s in segs], float)
        b = np.array([s[1] for s in segs], float)
        owner = np.array([s[4] for s in segs], object)
        out, solves, pairs = [], 0, 0
        for obj in targets:
            mesh = obj.mesh
            mine = np.flatnonzero(owner != obj.id)
            low_high = _box(obj)
            if len(mine) and low_high is not None:
                lo, hi = (np.asarray(c, float) for c in low_high)
                pad = 1e-3 * float(np.linalg.norm(hi - lo)) + 1e-6
                mine = mine[((np.minimum(a[mine], b[mine]) <= hi + pad)
                             & (np.maximum(a[mine], b[mine]) >= lo - pad)
                             ).all(axis=1)]
            if not len(mine):
                continue
            tris = _triangles_near(mesh, camera, px, py, width, height,
                                   radius_px)
            pairs += len(mine) * len(tris)
            if pairs > _PIERCE_PAIRS:
                break
            if not len(tris):
                continue
            corners = mesh.local[mesh.triangles[tris]].astype(float)
            exact = isinstance(obj.shape, TopoDS_Shape)
            si, ti, at = _segments_through(
                a[mine] - mesh.origin, b[mine] - mesh.origin,
                corners[:, 0], corners[:, 1], corners[:, 2],
                0.02 if exact else 1e-6)
            if not exact:
                out.extend(map(tuple, at + mesh.origin))
                continue
            if not len(mesh.face_of_triangle):
                continue
            met = {(segs[mine[s]][4], segs[mine[s]][5],
                    int(mesh.face_of_triangle[tris[t]]))
                   for s, t in zip(si, ti)}
            for name, seg, face in met:
                other = edged[name]
                lines = other.mesh.edge_of_segment
                if seg >= len(lines):
                    continue
                edge = int(lines[seg])
                key = (name, other.mesh.uid, edge, obj.id, mesh.uid, face)
                found = self._through_cache.get(key)
                if found is None:
                    if solves >= _PIERCE_SOLVES:
                        continue
                    solves += 1
                    edges, faces = self._topology(other)[0], \
                        self._topology(obj)[1]
                    found = (_edge_through_face(edges[edge], faces[face])
                             if edge < len(edges) and face < len(faces)
                             else [])
                    if len(self._through_cache) > 4096:
                        self._through_cache.clear()
                    self._through_cache[key] = found
                out.extend(found)
        return out

    def _topology(self, obj) -> tuple:
        """The object's edges and faces, kept while its shape stays."""
        held = self._topology_cache.get(obj.id)
        if held is None or held[0] != obj.mesh.uid:
            if len(self._topology_cache) > 64:
                self._topology_cache.clear()
            held = (obj.mesh.uid, geometry.edges_of(obj.shape),
                    geometry.faces_of(obj.shape))
            self._topology_cache[obj.id] = held
        return held[1], held[2]

    def _sections(self, objects, clip) -> tuple:
        """The outlines the clipping planes cut out of the solids and
        surfaces near the cursor: their snap points and their segments,
        kept per object and plane until either changes. New ones only for
        a moment at a time: the rest come with the next moves."""
        points, segs = [], []
        left = _SECTION_BUDGET_S
        for obj in objects:
            if obj.clip_plane or obj.kind not in ("solid", "surface",
                                                  "compound") \
                    or isinstance(obj.shape, PointCloudShape):
                continue
            low_high = _box(obj)
            if low_high is None:
                continue
            corners = np.array([[x, y, z] for x in (low_high[0][0],
                                                    low_high[1][0])
                                for y in (low_high[0][1], low_high[1][1])
                                for z in (low_high[0][2], low_high[1][2])],
                               float)
            for eq in clip:
                eq = np.asarray(eq, float)
                side = corners @ eq[:3] + eq[3]
                if side.min() > 0 or side.max() < 0:
                    continue
                key = (obj.id, tuple(float(c) for c in eq))
                entry = self._cut_cache.get(key)
                if entry is None or entry[0] != obj.mesh.uid:
                    if left <= 0:
                        continue
                    if len(self._cut_cache) > 2048:
                        self._cut_cache.clear()
                    entry = (obj.mesh.uid, _Section(obj.shape, eq))
                    self._cut_cache[key] = entry
                section = entry[1]
                if section.found is None:
                    if left <= 0:
                        continue
                    start = time.perf_counter()
                    done = section.work(left)
                    left -= time.perf_counter() - start
                    if not done:
                        continue
                points.extend(section.found[0])
                if len(section.found[1]):
                    segs.append(section.found[1])
        return points, (np.concatenate(segs) if segs
                        else np.zeros((0, 2, 3)))

    def _cloud_point(self, obj, camera, px, py, width, height, radius_px,
                     clip=()):
        """Nearest full-resolution sample, narrowing large scans by chunks.

        Keep only world-space bounds in the cache: every camera pose, zoom,
        viewport size and layout detail projects them afresh. Shapes are
        immutable, so replacement also invalidates a transformed scan.
        """
        shape = obj.shape
        entry = self._cloud_cache.get(obj.id)
        if entry is None or entry[0] is not shape:
            if shape._index is None and shape.count > _CLOUD_WAITS_OVER:
                # many seconds of sorting: it snaps once that is done
                self._index_clouds([obj])
                return None
            # Indexed where the points are stored, which for a scan at
            # survey coordinates is about its own origin; only the chunk
            # corners come out into the world, and there are eight of them
            # per chunk rather than one per point.
            index = shape.chunk_index()
            corners = None
            if index is not None:
                axes = np.array([[x, y, z] for x in (0, 1)
                                 for y in (0, 1) for z in (0, 1)], bool)
                corners = shape.to_world(
                    np.where(axes[None, :, :], index.maxs[:, None, :],
                             index.mins[:, None, :]))
            entry = (shape, index, corners)
            self._cloud_cache[obj.id] = entry
        _, index, corners = entry
        xyz = shape.local
        if index is not None:
            # Detail-frame clipping belongs to samples, not chunk corners:
            # a box can enclose the whole frame with every corner outside.
            kept = np.flatnonzero(_boxes_on_the_cursor(
                corners[:, 0], corners[:, 7], camera, px, py, width, height,
                radius_px))
            for eq in clip or ():       # a chunk wholly cut away
                eq = np.asarray(eq, float)
                kept = kept[(corners[kept] @ eq[:3] + eq[3]
                             >= -_clip_slack(eq)).any(axis=1)]
            screen = camera.project(corners[kept].reshape(-1, 3), width,
                                    height, clipped=False).reshape(-1, 8, 3)
            front = screen[:, :, 2] > 0
            lo = screen[:, :, :2].min(axis=1)
            hi = screen[:, :, :2].max(axis=1)
            overlaps = ((lo[:, 0] < px + radius_px) &
                        (hi[:, 0] > px - radius_px) &
                        (lo[:, 1] < py + radius_px) &
                        (hi[:, 1] > py - radius_px))
            # A box crossing the eye plane can project beyond its corners.
            keep = front.any(axis=1) & (~front.all(axis=1) | overlaps)
            # how near the cursor a chunk's points can come at best
            ahead = front.all(axis=1)
            off = np.maximum(np.maximum(lo - (px, py), (px, py) - hi), 0.0)
            off = np.where(ahead, np.hypot(off[:, 0], off[:, 1]), 0.0)
            depth = np.where(ahead, screen[:, :, 2].min(axis=1), 0.0)
            batches = self._cloud_batches(index, kept[keep], off[keep],
                                          depth[keep])
        else:
            batches = [(None, 0.0)]
        best = None
        for chunks, nearest in batches:
            if best is not None and best[0] <= max(nearest, 1.0) ** 2:
                break           # nothing left is nearer, or tells apart
            some = xyz if chunks is None else xyz[index.gather(chunks)]
            if not len(some):
                continue
            some = shape.to_world(some)
            if clip:
                some = some[in_sight(some, clip)]
            screen = camera.project(some, width, height)
            d2 = (screen[:, 0] - px) ** 2 + (screen[:, 1] - py) ** 2
            valid = np.flatnonzero((screen[:, 2] > 0) & (d2 < radius_px ** 2))
            if not len(valid):
                continue
            # Pixel distance wins; stacked points then choose the nearest
            # eye depth.
            i = valid[np.lexsort((screen[valid, 2], d2[valid]))[0]]
            if best is None or d2[i] < best[0]:
                best = (d2[i], tuple(float(v) for v in some[i]))
        return None if best is None else best[1]

    @staticmethod
    def _cloud_batches(index, kept, off, depth) -> list:
        """The chunks `kept` to look through in turn, as (mask, how many
        pixels off the cursor it starts): those on the cursor first, front
        to back, twice as many points each time. A scan seen whole has
        millions under the cursor, and the first few mostly settle it."""
        off = np.floor(off)
        order = np.lexsort((depth, off))
        points = np.cumsum(np.diff(index.starts)[kept[order]])
        out, start = [], 0
        size, end = _CLOUD_BATCH, _CLOUD_BATCH
        while start < len(order):
            stop = max(int(np.searchsorted(points, end)), start) + 1
            mask = np.zeros(index.count, bool)
            mask[kept[order[start:stop]]] = True
            out.append((mask, float(off[order[start]])))
            start = stop
            size *= 2
            end = points[min(stop, len(points)) - 1] + size
        return out

    # -- query --

    @staticmethod
    def _pending_candidates(chain, picked=None) -> list[tuple[tuple, str]]:
        """Snap candidates on the geometry still being picked.

        `chain` is the run of points the command draws as a connected curve;
        `picked` is simply every point it has taken. Only the chain has
        midpoints worth offering — a box takes two corners in sequence, but
        the line between them is a diagonal and halfway along it is not a
        feature of anything.

        Either way the newest point is left out: it sits under the cursor the
        moment it is placed, so offering it would glue every new leg to zero
        length."""
        def clean(seq):
            return [tuple(float(c) for c in p) for p in (seq or [])]

        run, taken = clean(chain), clean(picked)
        out, seen = [], set()

        def add(p, kind):
            key = (round(p[0], 9), round(p[1], 9), round(p[2], 9), kind)
            if key not in seen:
                seen.add(key)
                out.append((p, kind))

        for p in run[:-1]:
            add(p, "end")
        for p in taken[:-1]:
            add(p, "end")
        for a, b in zip(run, run[1:]):
            add(tuple((x + y) / 2 for x, y in zip(a, b)), "mid")
        return out

    def find(self, camera, px: float, py: float, width: int, height: int,
             radius_px: float = SNAP_RADIUS_PX, base_point=None, pending_points=None,
             picked_points=None, clip=(), exclude_ids=None, extra_points=None,
             on_curve=None, hidden=None, along=None, shown_points=None):
        """Best snap near the pixel. Returns (point, kind) or None.

        `on_curve` is a curve the point being picked has to lie on, as the
        end of an arc lies on its circle. Its own crossings with the drawing
        are then the intersections that count, not those of the drawing.

        `clip` holds the clip equations of the planes cutting the view:
        what they take away is out of sight, so nothing on it snaps.
        `exclude_ids` leaves objects out, and `extra_points` puts (point,
        kind) candidates in: what a drag is moving cannot be snapped to where
        it is going, but the rest of the shape it was can.

        `hidden` says of a point whether something in front of it covers
        it on screen: what cannot be seen is not snapped to. The ids in its
        `seen` attribute are objects whose points snap even when covered,
        as the selected ones do.

        `along` is (base, direction), a line the point is held to: where it
        crosses the edges near the cursor counts as an intersection too.

        `shown_points` are control points on screen, as (N, 3). They are
        drawn over the model, so nothing covers them or clips them away."""
        if not self.enabled:
            return None
        camera = lifted(camera)
        objects = self._snappable()
        if exclude_ids:
            objects = [obj for obj in objects if obj.id not in exclude_ids]
        visible_ids = {obj.id for obj in objects}
        self._cloud_cache = {key: value for key, value in self._cloud_cache.items()
                             if key in visible_ids}
        pts, kinds = [], []

        # what you are drawing is not in the scene yet, but you still want to
        # close it back on its start or land a later pick on an earlier one
        for p, kind in self._pending_candidates(pending_points, picked_points):
            if self.types.get(kind):
                pts.append(p)
                kinds.append(kind)
        pending = len(pts)
        for p, kind in [*(extra_points or ()),
                        *self._guide_line_points(base_point)]:
            if self.types.get(kind):
                pts.append(p)
                kinds.append(kind)

        block = self._block(objects)
        for obj in block["clouds"]:
            if self.types.get("point"):
                p = self._cloud_point(obj, camera, px, py, width, height,
                                      radius_px, clip)
                if p is not None:
                    pts.append(p)
                    kinds.append("point")
        head, head_kinds = pts, kinds
        pts, kinds = [], []
        # Only what reaches the cursor can meet there or offer a point.
        # Working out every crossing in the drawing took 25 seconds after
        # each edit of a survey file, and a clipping plane's cuts through
        # it 9 more for every step of a drag.
        close = _reaching(objects, camera, px, py, width, height,
                          radius_px * max(_REACH.values(), default=1.0),
                          block["boxes"])
        pool = _EdgePool(close)
        if self.types.get("int"):
            for p in (_real_crossings(close, camera, px, py, width, height,
                                      radius_px, clip, pool)
                      if on_curve is None
                      else self._crossings_of(on_curve, close)):
                pts.append(p)
                kinds.append("int")
            if on_curve is None:
                for p in self._edges_through_faces(close, camera, px, py,
                                                   width, height, radius_px,
                                                   clip, pool):
                    pts.append(p)
                    kinds.append("int")
            if along is not None:
                for p in _crossings_along(along, close, camera, px, py, width,
                                          height, radius_px, clip, pool):
                    pts.append(p)
                    kinds.append("int")
                # and where it passes through a face, as a part moved
                # through a slab meets its top
                for p in self._pierce_points(along, close):
                    pts.append(p)
                    kinds.append("int")
            # a clipping plane is a surface too, and where it cuts through
            # a curve, a solid or a mesh is as much an intersection
            for p in _plane_cuts_near(close, camera, px, py, width, height,
                                      radius_px, clip, pool):
                pts.append(p)
                kinds.append("int")
        # in perspective where edges seem to cross depends on where the
        # eye stands, and stacked solids seem to cross almost everywhere
        if (self.types.get("appint")
                and getattr(camera, "projection", None) == "parallel"):
            for p in _apparent_crossings(close, camera, px, py, width,
                                         height, radius_px, clip, pool):
                pts.append(p)
                kinds.append("appint")
        # the outline a clipping plane cuts out of a solid snaps as a curve
        wanted = any(self.types.get(k)
                     for k in ("mid", "center", "quad", "near"))
        sections, section_segs = (self._sections(close, clip)
                                  if clip and wanted else ([], None))
        for p, kind in sections:
            if self.types.get(kind):
                pts.append(p)
                kinds.append(kind)
        if self.types.get("perp") and base_point is not None:
            # a solid's or a surface's edges only where they reach the
            # cursor: a foot far off is never picked, and a drawing full of
            # solids has thousands of them
            breps = [obj for obj in (close if close is not None else
                                     _reaching(objects, camera, px, py, width,
                                               height, radius_px,
                                               block["boxes"]))
                     if obj.kind in ("solid", "surface")]
            near = (close if close is not None else
                    _reaching(objects, camera, px, py, width, height,
                              radius_px, block["boxes"]))
            for p in [*self._curve_feet(block, objects, near, base_point,
                                        (camera, px, py, width, height,
                                         radius_px * max(_REACH.values(),
                                                         default=1.0))),
                      *self._perp_feet(breps, base_point)]:
                pts.append(p)
                kinds.append("perp")

        # the fixed points of every object, gathered once for as long as
        # the objects stay as they are, between what was picked and what
        # this move found
        fixed, fixed_kinds = self._fixed_points(block, close)
        arr = np.concatenate([np.asarray(head, float).reshape(-1, 3), fixed,
                              np.asarray(pts, float).reshape(-1, 3)])
        kinds = np.concatenate([np.array(head_kinds, object), fixed_kinds,
                                np.array(kinds, object)])
        model_end = len(arr)
        if (shown_points is not None and len(shown_points)
                and self.types.get("point")):
            # last, so an end at the same place still reads End first
            arr = np.concatenate([arr, shown_points])
            kinds = np.concatenate([kinds, np.full(len(shown_points), "point",
                                                   object)])
        seen = {obj.id for obj in objects
                if obj.id in getattr(hidden, "seen", ())}
        spared = []

        def covered(point) -> bool:
            if not hidden(point):
                return False
            if seen and not spared:
                spared.append({_point_key(p) for obj in objects
                               if obj.id in seen
                               for p, _kind in self._points(obj)})
            return not spared or _point_key(point) not in spared[0]

        best = None
        if len(arr):
            scr = camera.project(arr, width, height)
            d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
            d2[scr[:, 2] <= 0] = np.inf
            if clip:
                model = slice(pending, model_end)
                d2[model][~in_sight(arr[model], clip)] = np.inf
            reach = np.full(len(kinds), radius_px)
            for kind, factor in _REACH.items():
                reach[kinds == kind] *= factor
            in_range = np.nonzero(d2 < reach ** 2)[0]
            ranked = sorted(in_range, key=lambda i: (
                math.sqrt(d2[i]) + _PRIORITY_PX * _PRIORITY[kinds[i]],
                scr[i, 2]))
            ranked = _one_spot_first(ranked, scr, kinds)
            for i in ranked:
                # what is being drawn sits over the model, never behind it
                if (pending <= i < model_end and hidden is not None
                        and covered(arr[i])):
                    continue
                best = SnapHit(tuple(arr[i]), kinds[i],
                               _kinds_at(arr, kinds, ranked, i))
                break

        if best is None and self.types.get("near"):
            # what reaches the cursor: over empty space, which is when this
            # runs, every edge in the drawing was looked at on every move
            near = self._near(close, camera, px, py, width, height,
                              radius_px, clip, hidden, seen, section_segs)
            if near is not None:
                best = SnapHit(near, "near")
        return best

    def near_guide(self, camera, px: float, py: float, width: int,
                   height: int, radius_px: float = SNAP_RADIUS_PX):
        """Index of the guide under the pixel, or None.

        Apart from `find`, because a guide is something you put there for
        this drawing: it answers even with the object snaps switched off.
        """
        if not self.guides:
            return None
        scr = camera.project(np.asarray(self.guides, float), width, height)
        d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
        d2[scr[:, 2] <= 0] = np.inf
        i = int(np.argmin(d2))
        return i if d2[i] < radius_px ** 2 else None

    def align(self, cplane, camera, cursor, hit, px: float, py: float,
              width: int, height: int, axes=(True, True),
              radius_px: float = GUIDE_ALIGN_PX):
        """Line a free point up with the guides. Returns (point, rails).

        `cursor` is where the mouse really is and `hit` where the grid and
        ortho put it, so a grid step can't hide a rail the mouse is on. `axes`
        says which CPlane coordinates are still free to move: ortho has
        already spent one. Only those coordinates change, so the point stays
        at the height it was going to land at, and on a rail from each of two
        guides it lands where the rails cross. Each rail comes back as a
        (guide, point) pair for the viewport to draw.
        """
        if not self.guides:
            return hit, []
        ru, rv, rw = cplane.from_world(cursor)
        coords = [cplane.from_world(g) for g in self.guides]
        landed = list(cplane.from_world(hit))
        held = []
        for axis in (0, 1):
            if not axes[axis]:
                continue
            on_rail = [(c[0], rv, rw) if axis == 0 else (ru, c[1], rw)
                       for c in coords]
            scr = camera.project(
                np.array([cplane.to_world(*p) for p in on_rail], float),
                width, height)
            d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
            d2[scr[:, 2] <= 0] = np.inf
            i = int(np.argmin(d2))
            if d2[i] < radius_px ** 2:
                landed[axis] = coords[i][axis]
                held.append(i)
        if not held:
            return hit, []
        point = cplane.to_world(*landed)
        return point, [(self.guides[i], point) for i in held]

    def _guide_line_points(self, base_point) -> list:
        """Mid between every two guides, and the foot of the perpendicular
        from `base_point` on the line through them."""
        if len(self.guides) < 2:
            return []
        out = []
        pts = [np.asarray(g, float) for g in self.guides]
        base = None if base_point is None else np.asarray(base_point, float)
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                a, b = pts[i], pts[j]
                span = b - a
                length2 = float(span @ span)
                if length2 < 1e-24:
                    continue
                out.append((tuple(float(c) for c in (a + b) / 2), "mid"))
                if base is not None:
                    t = float((base - a) @ span) / length2
                    foot = a + t * span
                    if float(np.linalg.norm(foot - base)) > 1e-9:
                        out.append((tuple(float(c) for c in foot), "perp"))
        return out

    def guide_line_through(self, point):
        """The pair of guides whose line `point` lies on, or None."""
        if len(self.guides) < 2:
            return None
        p = np.asarray(point, float)
        for i in range(len(self.guides)):
            for j in range(i + 1, len(self.guides)):
                a = np.asarray(self.guides[i], float)
                b = np.asarray(self.guides[j], float)
                span = b - a
                length2 = float(span @ span)
                if length2 < 1e-24:
                    continue
                t = float((p - a) @ span) / length2
                if np.linalg.norm(a + t * span - p) < 1e-7:
                    return (self.guides[i], self.guides[j])
        return None

    def on_guide_line(self, camera, px: float, py: float, width: int,
                      height: int, radius_px: float = GUIDE_ALIGN_PX):
        """The point on a line through two guides under the pixel, as
        (point, (a, b)), or None. Every pair of guides makes a line, and
        it runs on past both of them."""
        if len(self.guides) < 2:
            return None
        from ..utils.math3d import ray_line_parameter
        origin, direction = camera.ray_through(px, py, width, height)
        origin = np.asarray(origin, float)
        direction = np.asarray(direction, float)
        pts = [np.asarray(g, float) for g in self.guides]
        best, best_d2 = None, radius_px ** 2
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                a, b = pts[i], pts[j]
                span = b - a
                length = float(np.linalg.norm(span))
                if length < 1e-12:
                    continue
                t = ray_line_parameter(origin, direction, a, span)
                if t is None:
                    continue
                p = a + span / length * t
                scr = camera.project(p[None, :], width, height)[0]
                if scr[2] <= 0:
                    continue
                d2 = (scr[0] - px) ** 2 + (scr[1] - py) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    best = (tuple(float(c) for c in p),
                            (self.guides[i], self.guides[j]))
        return best

    def rail_crossing(self, cplane, camera, px: float, py: float,
                      width: int, height: int, clip=(), exclude_ids=None,
                      hidden=None, radius_px: float = SNAP_RADIUS_PX):
        """Where an edge near the pixel draws level with a guide along a
        CPlane axis, as (snap, rail), or None. The point is on the edge, at
        the edge's own height."""
        if not (self.guides and self.enabled and self.types.get("int")):
            return None
        camera = lifted(camera)
        objects = [obj for obj in self._snappable()
                   if not exclude_ids or obj.id not in exclude_ids]
        close = _reaching(objects, camera, px, py, width, height, radius_px,
                          self._block(objects)["boxes"])
        # a mesh's edges are its triangles, as for Near
        segs = _cursor_segments([obj for obj in close if obj.kind != "mesh"],
                                camera, px, py, width, height, radius_px,
                                clip)
        if not segs:
            return None
        a = np.array([s[0] for s in segs], float)
        b = np.array([s[1] for s in segs], float)
        length = np.linalg.norm(b - a, axis=1)
        points, owners = [], []
        for guide in self.guides:
            for axis in (cplane.xdir, cplane.ydir):
                da = (a - np.asarray(guide, float)) @ axis
                db = (b - np.asarray(guide, float)) @ axis
                # an edge running along the rail crosses it nowhere
                cross = (((da < 0) != (db < 0))
                         & (np.abs(da - db) > 1e-6 * length))
                t = da[cross] / (da[cross] - db[cross])
                found = a[cross] + (b[cross] - a[cross]) * t[:, None]
                points.extend(found)
                owners.extend([guide] * len(found))
        if not points:
            return None
        scr = camera.project(np.array(points), width, height)
        d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
        d2[scr[:, 2] <= 0] = np.inf
        for i in np.argsort(d2):
            if d2[i] >= radius_px ** 2:
                break
            point = tuple(float(c) for c in points[i])
            if hidden is None or not hidden(point):
                return SnapHit(point, "int"), (owners[i], point)
        return None

    def align_on_axis(self, camera, cursor, base, unit, px: float, py: float,
                      width: int, height: int,
                      radius_px: float = GUIDE_ALIGN_PX):
        """Where a held direction draws level with a guide, or (None, []).

        A pick held to an axis can't go to a guide, so what's on offer is the
        spot on the axis square to it. `cursor` is the mouse on a plane the
        axis lies in, so the test is the mouse being on the guide's rail
        however far off the axis it has wandered. The answer is the distance
        along the axis, with the rail as `align` gives them.
        """
        if not self.guides:
            return None, []
        guides = np.asarray(self.guides, float)
        along = (guides - base) @ unit
        rail = cursor + (along - float((cursor - base) @ unit))[:, None] * unit
        scr = camera.project(rail, width, height)
        d2 = (scr[:, 0] - px) ** 2 + (scr[:, 1] - py) ** 2
        d2[scr[:, 2] <= 0] = np.inf
        i = int(np.argmin(d2))
        if d2[i] >= radius_px ** 2:
            return None, []
        point = tuple(float(c) for c in base + along[i] * unit)
        return float(along[i]), [(self.guides[i], point)]

    def _curve_feet(self, block, objects, near, base_point, view) -> list:
        """Curves' perpendicular feet from base_point.

        A straight edge's foot is cheap, so every one is worked out once
        for the base point and kept. A bent edge's costs a kernel call,
        and a survey's contours have tens of thousands of them: only the
        edges whose box reaches the cursor are asked, as a foot is only
        picked there, and what they give is kept for the base point too.
        """
        key = tuple(float(c) for c in base_point)
        held = block.get("perp_feet")
        if held is None or held[0] != key:
            curves = [obj for obj in objects if obj.kind == "curve"]
            held = (key, _straight_feet(
                [self._edges_by_kind(obj) for obj in curves], base_point), {})
            block["perp_feet"] = held
        feet = list(held[1])
        bent = held[2]
        owners, adaptors, boxes = [], [], []
        for obj in near:
            if obj.kind != "curve":
                continue
            _a, _b, curves, edge_boxes = self._edges_by_kind(obj)
            if curves:
                owners.extend((obj.id, i) for i in range(len(curves)))
                adaptors.extend(curves)
                boxes.append(edge_boxes)
        if boxes:
            for i in np.flatnonzero(_boxes_reaching(np.concatenate(boxes),
                                                    *view)):
                found = bent.get(owners[i])
                if found is None:
                    found = _feet_on(adaptors[i], base_point)
                    bent[owners[i]] = found
                feet.extend(found)
        return feet

    def _perp_feet(self, objects, base_point) -> list:
        """Feet of perpendiculars from base_point onto every edge of these
        curves, surfaces and solids.

        Every foot on every piece, not only the nearest one: a polyline's
        far sides and a circle's far side are as perpendicular, and the
        cursor picks among them."""
        parts = [self._edges_by_kind(obj) for obj in objects
                 if obj.kind in ("curve", "surface", "solid")]
        feet = _straight_feet(parts, base_point)
        for _a, _b, curves, _boxes in parts:
            for curve in curves:
                feet.extend(_feet_on(curve, base_point))
        return feet

    def _edges_by_kind(self, obj) -> tuple:
        """The object's straight edges as start and end points, and the
        curves of the rest with boxes around them, kept while its shape
        stays the same."""
        key = obj.mesh.uid
        held = self._edge_parts.get(obj.id)
        if held is not None and held[0] == key:
            return held[1]
        from .occ import GeomAbs_CurveType, edge_adaptor
        line = GeomAbs_CurveType.GeomAbs_Line
        starts, ends, curved, boxes = [], [], [], []
        for edge in geometry.edges_of(obj.shape):
            adaptor = edge_adaptor(edge)
            if adaptor.GetType() != line:
                curved.append(adaptor)
                boxes.append(_edge_box(edge))
                continue
            p = adaptor.Value(adaptor.FirstParameter())
            q = adaptor.Value(adaptor.LastParameter())
            starts.append((p.X(), p.Y(), p.Z()))
            ends.append((q.X(), q.Y(), q.Z()))
        parts = (np.asarray(starts, float).reshape(-1, 3),
                 np.asarray(ends, float).reshape(-1, 3), curved,
                 np.asarray(boxes, float).reshape(-1, 2, 3))
        self._edge_parts[obj.id] = (key, parts)
        return parts

    def _near(self, objects, camera, px, py, width, height, radius_px,
              clip=(), hidden=None, seen=(), sections=None):
        """Closest point on any curve's tessellation, in screen space, or
        on the `sections` a clipping plane cuts.

        Not on a mesh: its edges are every triangle of a terrain or a scan,
        and Near on them caught the cursor wherever it went."""
        found = []
        cursor = np.array([px, py])
        sources = [(obj.mesh.edge_segments, obj.id) for obj in objects
                   if obj.kind != "mesh" and len(obj.mesh.local_edges)]
        if sections is not None and len(sections):
            sources.append((sections, None))
        sources = [(seg, owner) for seg, owner in sources if len(seg)]
        if not sources:
            return None
        seg = np.concatenate([np.asarray(q, float) for q, _o in sources])
        source = np.repeat(np.arange(len(sources)),
                           [len(q) for q, _o in sources])
        a3, b3 = seg[:, 0, :], seg[:, 1, :]
        if clip:
            a3, b3, cut = _clipped_segments(a3, b3, clip)
            a3, b3, source = a3[cut], b3[cut], source[cut]
        a3, b3 = ahead_of_eye(a3, b3, camera, width, height)
        sa = camera.project(a3, width, height)
        sb = camera.project(b3, width, height)
        ab = sb[:, :2] - sa[:, :2]
        ap = cursor[None, :] - sa[:, :2]
        denom = np.einsum("ij,ij->i", ab, ab)
        denom[denom < 1e-12] = 1e-12
        t = np.clip(np.einsum("ij,ij->i", ap, ab) / denom, 0, 1)
        d = cursor[None, :] - (sa[:, :2] + ab * t[:, None])
        d2 = np.einsum("ij,ij->i", d, d)
        d2[(sa[:, 2] <= 0) | (sb[:, 2] <= 0)] = np.inf
        flat = getattr(camera, "projection", "") == "parallel"
        reached = np.flatnonzero(d2 < radius_px ** 2)
        tried = set()
        for i in reached[np.argsort(d2[reached], kind="stable")]:
            if source[i] in tried:          # each object's closest spot only
                continue
            tried.add(source[i])
            # how far along the screen is not how far along the edge
            # in perspective: a long edge running away is squeezed at
            # its far end, and the snap landed down the edge from the
            # cursor
            w = float(_world_param(t[i], sa[i, 2], sb[i, 2], flat))
            found.append((d2[i], tuple(a3[i] + (b3[i] - a3[i]) * w),
                          sources[source[i]][1] in seen))
        for _d2, world, spared in sorted(found, key=lambda f: f[0]):
            if spared or hidden is None or not hidden(world):
                return world
        return None


def _box(obj):
    """An object's box for telling whether it reaches the cursor: off its
    mesh, which is there already, rather than measured afresh."""
    if getattr(obj, "mesh_ready", False):
        b = obj.mesh.bounds()
        if b is not None:
            return b
    return obj.bbox()


def _point_key(p) -> tuple:
    return tuple(round(float(c), 6) for c in p)


# kept for backward compatibility with existing tests
def snap_points_for(shape) -> list[tuple[tuple, str]]:
    return [(p, k) for p, k in _static_snap_points(shape)
            if k in ("point", "end", "mid", "center")]


# How near on the screen two snaps are drawn to count as one spot.
_SAME_SPOT_PX = 2.0


def _one_spot_first(ranked, scr, kinds) -> list:
    """`ranked`, with the snaps drawn at the best one's spot first, by kind
    and then nearest the eye. Points one above the other in Top, or a few
    millimetres apart, are one spot on the screen: which of them the cursor
    is a fraction of a pixel nearer to must not decide what is taken."""
    if not ranked:
        return ranked
    spot = scr[ranked[0], :2]
    here = [i for i in ranked
            if math.hypot(*(scr[i, :2] - spot)) <= _SAME_SPOT_PX]
    taken = set(here)
    here.sort(key=lambda i: (_PRIORITY[kinds[i]], scr[i, 2]))
    return here + [i for i in ranked if i not in taken]


def _kinds_at(arr, kinds, ranked, best) -> list:
    """The kinds of every candidate in range that is the same point as
    the best one, the best's own kind first and the rest by priority."""
    from .tolerance import tol
    here = arr[best]
    same = [i for i in ranked
            if float(np.linalg.norm(arr[i] - here)) <= tol()]
    out = [kinds[best]]
    for i in sorted(same, key=lambda i: _PRIORITY.get(kinds[i], 99)):
        if kinds[i] not in out:
            out.append(kinds[i])
    return out
