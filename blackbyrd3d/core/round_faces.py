"""Faceted round and extruded faces of a converted mesh made exact.

A mesh turned into a Brep and merged keeps every round hole, countersink,
dome and fillet as a ring of narrow flat facets. Facets whose neighbours
turn only a little are grown into regions, and a region is tried whole as:

- an extrusion, when all its normals lie square to one axis. Across the
  axis the facets then trace its profile, however the mesh runs along it:
  runs of the profile on one circle are cylinders, and the stretches
  between them that bend on are each one spline swept along the axis;
- a cone, when its normals all make one angle with an axis and its corners'
  distance from the axis grows evenly along it;
- a sphere, when its corners all lie at one distance from a centre;
- a torus, when every facet's normal meets one axis and its corners lie on
  a circle swept round it.

Where a fillet runs tangent into its neighbours, one region holds several
of them. Walls in it that stand square to a wide flat face are read as
extrusions first, and the fillet along a spline wall's edge as a ball
rolled along it; the rest is taken apart from small seeds of facets, each
grown for as long as the facets fit the shape the seed did.

A match is rebuilt as one exact face, and the flat faces round it get real
circles and arcs where they had the polygon. A match is only kept when all
its borders can be rebuilt with it; the caller checks the whole result
against the mesh and keeps the facets when that check fails.
"""

from __future__ import annotations

import math

import numpy as np

# Neighbouring facets of one round face turn by less than this, in degrees;
# a 16-sided prism (22.5) stays a prism.
MAX_TURN = 20.0
MIN_FACES = 3
SEED_FACES = 12
# A CAD export puts its corners on the surface to the float it stores;
# small facets lie within the drawing tolerance of almost any smooth
# surface, so they have to fit far closer than that to count
FIT_TOLERANCE = 2e-4
# seeds tried per conversion, so a scan with no round shapes stays quick
SEED_BUDGET = 2000
# how close the corners of an extrusion's profile have to lie on one circle
# for it to be an arc rather than a piece of a spline
ARC_TOLERANCE = 5e-5
_SQUARE = math.sin(math.radians(1.0))
_TILT = math.sin(math.radians(MAX_TURN))
_TWO_PI = 2 * math.pi


def rebuild_round_faces(shape, tolerance: float, progress=None):
    """`shape` (planar faces, straight edges) with its faceted round faces
    made exact, as a new shell, or None when none was found or the rebuild
    failed. `progress`, a Progress, is told along the way, so the window
    stays alive through the seconds a large part takes."""
    from . import occ
    from .occ import TopAbs_Orientation

    fmap = occ.map_shapes(shape, occ.FACE)
    emap = occ.map_shapes(shape, occ.EDGE)
    nf = fmap.Extent()
    if nf < MIN_FACES + 1:
        return None
    faces = [occ.to_face(fmap.FindKey(i + 1)) for i in range(nf)]
    normals = np.zeros((nf, 3))
    loops = []          # per face: [(outer?, [(edge index, start point)])]
    for i, f in enumerate(faces):
        n = _plane_normal(f)
        if n is None:
            return None
        if f.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
            n = -n
        normals[i] = n
        loops.append(_face_loops(f, emap))

    # OCCT's own edge-to-face map takes most of a minute to walk from Python
    edge_faces = [[] for _ in range(emap.Extent())]
    for i, face_loops in enumerate(loops):
        for _outer, loop in face_loops:
            for e, _p in loop:
                if i not in edge_faces[e]:
                    edge_faces[e].append(i)

    ends = np.zeros((emap.Extent(), 2, 3))
    for e in range(emap.Extent()):
        ends[e] = _edge_ends(occ.to_edge(emap.FindKey(e + 1)))

    parent = list(range(nf))

    def root(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    lo = math.cos(math.radians(MAX_TURN))
    for fs in edge_faces:
        if len(fs) != 2:
            continue
        a, b = fs
        if lo < float(normals[a] @ normals[b]) < 1.0 - 1e-9:
            parent[root(a)] = root(b)
    groups = {}
    for i in range(nf):
        groups.setdefault(root(i), []).append(i)

    report = progress or (lambda *_a: None)
    region = _Region(normals, loops, ends, edge_faces, tolerance)
    rounds = []
    seen = 0
    for members in groups.values():
        if len(members) >= MIN_FACES:
            at = 0.6 * seen / nf
            region.tick = lambda at=at: report(at)
            region.tick()
            rounds.extend(region.rounds_in(members))
        seen += len(members)
    _take_islands(rounds, region)
    rounds = _rebuildable(rounds, normals, edge_faces)
    # a round whose faces cannot be built goes back to its facets, and
    # with it any round that leaned on it
    memo = {}
    for attempt in range(8):
        if not rounds:
            return None
        at = 0.6 + 0.4 * (1 - 0.5 ** attempt)
        made, failed = _assembled(faces, normals, loops, rounds, region,
                                  tolerance, memo, lambda at=at: report(at))
        if made is not None or not failed:
            return made
        rounds = _rebuildable([rnd for r, rnd in enumerate(rounds)
                               if r not in failed], normals, edge_faces)
    return None


def _take_islands(rounds, region):
    """A facet left out of a round but bordered by it all round, without a
    crease or as a needle, is a sliver the round's fit just missed, as
    where the CAD traced a cut: it joins the round rather than leave a hole
    of next to no area."""
    lo = math.cos(math.radians(MAX_TURN))
    owner = {f: r for r, rnd in enumerate(rounds) for f in rnd["faces"]}
    for f in range(len(region.normals)):
        if f in owner:
            continue
        edges = [e for _o, loop in region.loops[f] for e, _p in loop]
        # a needle may fold any way: it is too narrow to matter
        longest = max(float(np.linalg.norm(region.ends[e][1]
                                           - region.ends[e][0]))
                      for e in edges)
        needle = 2 * region._area(f) <= 10 * region.tol * longest
        across = set()
        for e in edges:
            others = [g for g in region.edge_faces[e] if g != f]
            if len(others) != 1 or others[0] not in owner or (
                    not needle and float(region.normals[f]
                                         @ region.normals[others[0]]) < lo):
                break
            across.add(owner[others[0]])
        else:
            if len(across) != 1:
                continue
            r = across.pop()
            rnd = rounds[r]
            if float(rnd["off"](region.corners([f])).max()) > 2 * rnd["tol"]:
                continue
            rnd["faces"] = list(rnd["faces"]) + [f]
            owner[f] = r
            for e in edges:
                rnd["caps"].pop(e, None)
                rnd["cuts"].pop(e, None)
                if e in rnd["sides"]:
                    rnd["sides"].remove(e)


def _assembled(faces, normals, loops, rounds, region, tolerance, memo,
               tick):
    """(the shell, set()) with the rounds made exact and the flat faces
    round them rebuilt, or (None, the rounds whose faces failed). `memo`
    keeps each face built across attempts, as long as its border stays."""
    from . import occ
    from .occ import BRep_Tool, BRepBuilderAPI_Sewing
    owner = {}
    border = {}
    for r, rnd in enumerate(rounds):
        owner.update((f, r) for f in rnd["faces"])
        for e, (h, radius) in rnd["caps"].items():
            border.setdefault(e, ("cap", r, h, radius))
        for e in rnd["cuts"]:
            border.setdefault(e, ("cut", r))
    curves = _Curves(rounds, faces, region, tolerance)
    curves.corners = _meeting_corners(faces, loops, rounds, owner, curves,
                                      tolerance)
    failed = set()
    built = []          # (a face made new, the rounds it depends on)
    sew = BRepBuilderAPI_Sewing(tolerance)
    for i, f in enumerate(faces):
        tick()
        if i in owner:
            continue
        mine = [border[e] for _outer, loop in loops[i] for e, _p in loop
                if e in border]
        if not mine:
            sew.Add(f)
            continue

        def curve_of(key, pts, i=i):
            if key[0] == "cap":
                return curves.circle(*key[1:])
            return curves.cut(key[1], ("face", i), pts)

        sig = ("plane", i) + tuple(
            (e,) + (border[e][0], id(rounds[border[e][1]]))
            + tuple(border[e][2:])
            for _outer, loop in loops[i] for e, _p in loop if e in border) \
            + curves.moved([p for _o, loop in loops[i] for _e, p in loop])
        if sig not in memo:
            def plane_of(e, i=i):
                across = [g for g in region.edge_faces[e] if g != i]
                if len(across) != 1 or across[0] in owner:
                    return None
                return BRep_Tool.Surface_s(faces[across[0]])

            moved = [(o, [(e, curves.at(p)) for e, p in loop])
                     for o, loop in loops[i]]
            memo[sig] = _safely(_rebuilt_plane, f, normals[i], moved,
                                border, curve_of, plane_of)
        made = memo[sig]
        if made is None:
            failed.update(key[1] for key in mine)
        else:
            sew.Add(made)
            built.append((made, {key[1] for key in mine}))
    for r, rnd in enumerate(rounds):
        tick()
        sig = ("round", id(rnd), tuple(sorted(rnd["caps"].items())),
               tuple(sorted(rnd["sides"]))) + curves.moved(
                   [p for e in list(rnd["caps"]) + list(rnd["sides"])
                    + list(rnd["cuts"]) for p in region.ends[e]])
        for e, f in sorted(rnd["cuts"].items()):
            other = rounds[owner[f]] if f in owner else None
            sig += ((e, f, None) if other is None else
                    (e, f, id(other), other["caps"].get(e),
                     e in other["sides"]),)
        if sig not in memo:
            if rnd["cuts"] or rnd["kind"] == "roll":
                memo[sig] = _safely(_wired_round_face, r, rnd, curves,
                                    region, owner)
            else:
                memo[sig] = _safely(_round_face, rnd, normals, loops)
        made = memo[sig]
        if made is None:
            failed.add(r)
        else:
            sew.Add(made)
            built.append((made, {r}))
    if failed:
        return None, failed
    sew.Perform()
    sewn = sew.SewedShape()
    if sewn is None or sewn.IsNull():
        return None, set()
    if sew.NbFreeEdges():
        return None, _left_open(sew, built, tolerance)
    if sewn.ShapeType() == occ.FACE:
        # a ball is one face, which sewing hands back on its own
        from .occ import BRep_Builder, TopoDS_Shell
        shell = TopoDS_Shell()
        builder = BRep_Builder()
        builder.MakeShell(shell)
        builder.Add(shell, sewn)
        shell.Closed(True)
        return shell, set()
    if sewn.ShapeType() != occ.SHELL:
        return None, set()
    _widen_cusps(sewn, tolerance)
    from OCP.BRepCheck import BRepCheck_Analyzer
    for made, rs in built:
        out = sew.Modified(made) if sew.IsModified(made) else made
        if not BRepCheck_Analyzer(out).IsValid():
            failed.update(rs)
    if failed:
        return None, failed
    return occ.to_shell(sewn), set()


def _left_open(sew, built, tolerance):
    """The rounds whose faces, or the flat faces rebuilt round them, hold
    an edge sewing found nothing to join to."""
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from . import occ
    from .occ import BRepAdaptor_Curve, BRepBuilderAPI_MakeVertex
    spots = []
    for k in range(1, sew.NbFreeEdges() + 1):
        curve = BRepAdaptor_Curve(occ.to_edge(sew.FreeEdge(k)))
        spots.append(BRepBuilderAPI_MakeVertex(curve.Value(
            0.5 * (curve.FirstParameter() + curve.LastParameter())))
            .Vertex())
    out = set()
    for made, rs in built:
        if rs <= out:
            continue
        for spot in spots:
            gap = BRepExtrema_DistShapeShape(spot, made)
            if gap.IsDone() and gap.Value() <= tolerance:
                out.update(rs)
                break
    return out


def _safely(build, *args):
    """The face `build` makes, or None when the kernel gives up on it."""
    try:
        return build(*args)
    except Exception:                                     # noqa: BLE001
        return None


def _widen_cusps(shape, tolerance):
    """Where a round face runs tangent into a flat neighbour, the face
    across both ends in a point with no angle at all, and its two edges
    there read as crossing. The corner they share is widened, step by step
    up to the tolerance, until they no longer do."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeAnalysis import ShapeAnalysis_Wire
    from . import occ
    from .occ import BRep_Builder, TopExp, TopoDS_Vertex
    builder = BRep_Builder()
    fmap = occ.map_shapes(shape, occ.FACE)
    for i in range(fmap.Extent()):
        face = occ.to_face(fmap.FindKey(i + 1))
        if BRepCheck_Analyzer(face).IsValid():
            continue
        wmap = occ.map_shapes(face, occ.WIRE)
        for j in range(wmap.Extent()):
            check = ShapeAnalysis_Wire(occ.to_wire(wmap.FindKey(j + 1)),
                                       face, 1e-7)
            edges = check.WireData()
            n = edges.NbEdges()
            for k in range(1, n + 1):
                if not check.CheckIntersectingEdges(k):
                    continue
                corner = TopoDS_Vertex()
                if not TopExp.CommonVertex_s(edges.Edge(k - 1 if k > 1
                                                        else n),
                                             edges.Edge(k), corner):
                    continue
                for wider in (1e-6, 1e-5, 1e-4, tolerance):
                    builder.UpdateVertex(corner, wider)
                    if not check.CheckIntersectingEdges(k):
                        break


def _rebuildable(rounds, normals, edge_faces):
    """The rounds whose every border can be rebuilt: a cap meets a flat
    face square to the axis or another round's border, and a torus's
    curved side meets another round's cap. Dropping one can strand a
    neighbour, so it runs until nothing more goes."""
    rounds = list(rounds)
    while True:
        owner = {}
        for r, rnd in enumerate(rounds):
            for f in rnd["faces"]:
                owner[f] = r
        _agree(rounds, owner, normals, edge_faces)
        keep = []
        for rnd in rounds:
            ok = True
            mine = set(rnd["faces"])
            borders = [(e, True) for e in rnd["caps"]] + \
                [(e, False) for e in rnd["sides"]]
            for e, is_cap in borders:
                others = [f for f in edge_faces[e] if f not in mine]
                if len(others) != 1:
                    ok = False
                    break
                f = others[0]
                if f in owner:
                    other = rounds[owner[f]]
                    if e not in other["cuts"] and e not in other["caps"] \
                            and e not in other["sides"]:
                        ok = False
                elif is_cap:
                    if abs(float(normals[f] @ rnd["axis"])) < 1 - 1e-6:
                        ok = False
                elif rnd["kind"] in ("torus", "sphere", "roll"):
                    ok = False
                if not ok:
                    break
            for e in rnd["cuts"] if ok else ():
                # a cut meets a flat face, or another round along a cut,
                # circle or side of its own
                others = [f for f in edge_faces[e] if f not in mine]
                if len(others) != 1:
                    ok = False
                    break
                if others[0] in owner:
                    other = rounds[owner[others[0]]]
                    if e not in other["cuts"] and e not in other["caps"] \
                            and e not in other["sides"]:
                        ok = False
                        break
            keep.append(ok)
        if all(keep):
            return rounds
        rounds = [rnd for rnd, ok in zip(rounds, keep) if ok]


def _agree(rounds, owner, normals, edge_faces):
    """An edge one round is cut along is a cut for the round across it
    too, though it may happen to lie on one of that round's circles or
    sides; and a torus or sphere ending on a flat face along a meridian is
    cut by it, so the flat face gets the meridian's arc; and where a
    fillet rolled along a wall meets another, the seam is a cut for both.
    Only across a crease: where two faces run tangent, there is nothing to
    cut, and the circle or side the one has is the edge for both."""
    lo = math.cos(math.radians(MAX_TURN))
    for r, rnd in enumerate(rounds):
        mine = set(rnd["faces"])
        for e in list(rnd["caps"]) + list(rnd["sides"]):
            across = [f for f in edge_faces[e] if f not in mine]
            if len(across) != 1:
                continue
            f = across[0]
            if f in owner:
                inner = next(g for g in edge_faces[e] if g in mine)
                other = rounds[owner[f]]
                # a fillet rolled along a wall meets another in a mitre:
                # the circles either has there are not the seam
                mitre = "roll" in (rnd["kind"], other["kind"])
                if float(normals[inner] @ normals[f]) >= lo \
                        or (e not in other["cuts"] and not mitre):
                    continue
                if e not in other["cuts"]:
                    other["caps"].pop(e, None)
                    if e in other["sides"]:
                        other["sides"].remove(e)
                    other["cuts"][e] = inner
            elif e in rnd["caps"]:
                # a circle on a face across it at a slant is that face's cut
                if abs(float(normals[f] @ rnd["axis"])) >= 1 - 1e-6:
                    continue
            elif rnd["kind"] not in ("torus", "sphere", "roll"):
                continue
            rnd["caps"].pop(e, None)
            if e in rnd["sides"]:
                rnd["sides"].remove(e)
            rnd["cuts"][e] = f


def _plane_normal(face):
    from .occ import BRepAdaptor_Surface, GeomAbs_SurfaceType
    s = BRepAdaptor_Surface(face)
    if s.GetType() != GeomAbs_SurfaceType.GeomAbs_Plane:
        return None
    d = s.Plane().Axis().Direction()
    return np.array([d.X(), d.Y(), d.Z()])


def _face_loops(face, emap):
    """The face's wires in order: (is outer, [(edge index, start point)])."""
    from OCP.BRepTools import BRepTools_WireExplorer
    from . import occ
    from .occ import BRep_Tool, BRepTools, TopExp_Explorer
    outer = BRepTools.OuterWire_s(face)
    out = []
    ex = TopExp_Explorer(face, occ.WIRE)
    while ex.More():
        wire = occ.to_wire(ex.Current())
        walk = BRepTools_WireExplorer(wire, face)
        loop = []
        while walk.More():
            p = BRep_Tool.Pnt_s(walk.CurrentVertex())
            loop.append((emap.FindIndex(walk.Current()) - 1,
                         np.array([p.X(), p.Y(), p.Z()])))
            walk.Next()
        out.append((wire.IsSame(outer), loop))
        ex.Next()
    return out


def _edge_ends(edge):
    from .occ import BRep_Tool, TopExp
    a, b = TopExp.FirstVertex_s(edge), TopExp.LastVertex_s(edge)
    pa, pb = BRep_Tool.Pnt_s(a), BRep_Tool.Pnt_s(b)
    return [[pa.X(), pa.Y(), pa.Z()], [pb.X(), pb.Y(), pb.Z()]]


def _across(axis):
    u = np.cross(axis, [1.0, 0, 0])
    if np.linalg.norm(u) < 0.5:
        u = np.cross(axis, [0, 1.0, 0])
    u /= np.linalg.norm(u)
    return u, np.cross(axis, u)


def _square(normals, axis):
    """Whether the facets could lie round a cylinder: strips face square
    to its axis, but triangles that fan from one ring to another lean.
    The corners then tell it from a cone."""
    return float(np.abs(normals @ axis).max()) <= _TILT


def _smallest(m):
    _w, v = np.linalg.eigh(m)
    return v[:, 0]


def _distinct(points, tolerance):
    return len(np.unique(np.round(points / max(tolerance, 1e-9)), axis=0))


def _circle(xy, tolerance):
    """(cx, cy, radius, largest deviation) of the circle through `xy`."""
    if _distinct(xy, tolerance) < 4:
        return None
    # fitted about their own middle: far from the origin the squares
    # swamp a small circle
    mid = xy.mean(axis=0)
    local = xy - mid
    a = np.column_stack([2 * local, np.ones(len(local))])
    sol, *_ = np.linalg.lstsq(a, (local ** 2).sum(1), rcond=None)
    r2 = sol[2] + sol[0] ** 2 + sol[1] ** 2
    if r2 <= 0:
        return None
    radius = math.sqrt(r2)
    cx, cy = sol[0] + mid[0], sol[1] + mid[1]
    dev = float(np.abs(np.linalg.norm(xy - (cx, cy), axis=1) - radius).max())
    return cx, cy, radius, dev


def _axial(points, axis, centre):
    """Height along the axis and distance from it."""
    d = points - centre
    h = d @ axis
    q = d - h[:, None] * axis
    # plain sqrt: norm's checks cost more than the sum on a few points
    return h, np.sqrt(np.einsum("ij,ij->i", q, q))


# -- the shapes, each a dict: kind, axis, centre (on the axis), the off
# distance of points from it, and the radius of its circle at a height

def _cylinder(axis, centre, radius):
    def off(p):
        _h, rho = _axial(p, axis, centre)
        return np.abs(rho - radius)
    return {"kind": "cylinder", "axis": axis, "centre": centre, "off": off,
            "radius_for": lambda h, rho, tol=0.0: radius, "radius": radius}


def _cone(axis, centre, r0, k):
    """Radius r0 + k·h at height h above `centre`."""
    def off(p):
        h, rho = _axial(p, axis, centre)
        return np.abs(rho - (r0 + k * h)) / math.sqrt(1 + k * k)
    return {"kind": "cone", "axis": axis, "centre": centre, "off": off,
            "radius_for": lambda h, rho, tol=0.0: r0 + k * h, "r0": r0,
            "k": k}


def _sphere(axis, centre, radius):
    def off(p):
        return np.abs(np.linalg.norm(p - centre, axis=1) - radius)

    def radius_for(h, rho, tol=0.0):
        return math.sqrt(max(radius * radius - h * h, 0.0))
    return {"kind": "sphere", "axis": axis, "centre": centre, "off": off,
            "radius_for": radius_for, "radius": radius}


def _torus(axis, centre, major, minor):
    def off(p):
        h, rho = _axial(p, axis, centre)
        return np.abs(np.hypot(rho - major, h) - minor)

    def radius_for(h, rho, tol=0.0):
        # at the tube's top or bottom the root is all rounding error
        if minor - abs(h) <= tol:
            return major
        across = math.sqrt(max(minor * minor - h * h, 0.0))
        return major + across if rho >= major else major - across
    return {"kind": "torus", "axis": axis, "centre": centre, "off": off,
            "radius_for": radius_for, "major": major, "minor": minor}


def _extrusion(axis, u, v, xy, periodic):
    """A spline through the profile points `xy` across the axis, swept
    along it; None when no spline holds them."""
    from OCP.GeomAPI import GeomAPI_Interpolate, GeomAPI_PointsToBSpline
    from OCP.GeomAbs import GeomAbs_Shape
    from OCP.TColgp import TColgp_Array1OfPnt, TColgp_HArray1OfPnt
    from .occ import gp_Pnt
    pts = [x * u + y * v for x, y in xy]
    if len(pts) < 4:
        return None

    def smooth():
        # few poles where the points allow, a fair curve to work with on
        arr = TColgp_Array1OfPnt(1, len(pts))
        for k, p in enumerate(pts):
            arr.SetValue(k + 1, gp_Pnt(*p))
        fit = GeomAPI_PointsToBSpline(arr, 3, 5, GeomAbs_Shape.GeomAbs_C2,
                                      0.5 * FIT_TOLERANCE)
        return fit.Curve() if fit.IsDone() else None

    def through():
        arr = TColgp_HArray1OfPnt(1, len(pts))
        for k, p in enumerate(pts):
            arr.SetValue(k + 1, gp_Pnt(*p))
        fit = GeomAPI_Interpolate(arr, periodic, 1e-9)
        fit.Perform()
        return fit.Curve() if fit.IsDone() else None

    curve = None
    for make in (through,) if periodic else (smooth, through):
        try:
            curve = make()
        except Exception:                                 # noqa: BLE001
            curve = None
        if curve is not None and _holds(curve, pts, periodic):
            break
        curve = None
    if curve is None:
        return None
    across = _across_profile(curve, axis, 40 * len(pts))

    def off(p):
        return np.abs(across(p)[0])

    return {"kind": "extrusion", "axis": axis, "centre": np.zeros(3),
            "off": off, "radius_for": lambda h, rho, tol=0.0: 0.0,
            "profile": curve, "periodic": periodic, "across": across}


def _across_profile(curve, axis, count):
    """For points, (their signed distance across the axis from the profile
    curve, whether their foot falls past its ends); positive the way
    Geom_OffsetCurve with the axis offsets the curve."""
    t0, t1 = curve.FirstParameter(), curve.LastParameter()
    samples = np.array([[q.X(), q.Y(), q.Z()] for q in (
        curve.Value(t) for t in np.linspace(t0, t1, count))])
    a, d = samples[:-1], np.diff(samples, axis=0)
    dd = np.maximum(np.einsum("ij,ij->i", d, d), 1e-30)
    side = np.cross(d, axis)
    side /= np.maximum(np.linalg.norm(side, axis=1), 1e-30)[:, None]
    closed = curve.IsClosed()
    longest = float(np.sqrt(dd.max()))
    square = np.einsum("ij,ij->i", samples, samples)
    few = min(8, len(samples))

    def on(flat, segs):
        """Per point, the closest of its candidate segments (rows of
        indices), as (index, gap, raw parameter)."""
        start, step = a[segs], d[segs]
        raw = np.einsum("pkj,pkj->pk", flat[:, None] - start, step) \
            / dd[segs]
        gap = flat[:, None] - (start + np.clip(raw, 0, 1)[..., None] * step)
        size = np.einsum("pkj,pkj->pk", gap, gap)
        pick = size.argmin(axis=1)
        rows = np.arange(len(flat))
        return (segs[rows, pick], gap[rows, pick], raw[rows, pick],
                size[rows, pick])

    def nearest(p):
        flat = p - np.outer(p @ axis, axis)
        reach = square - 2 * flat @ samples.T \
            + np.einsum("ij,ij->i", flat, flat)[:, None]
        close = np.argpartition(reach, few - 1, axis=1)[:, :few]
        segs = np.clip(np.concatenate([close - 1, close], axis=1), 0,
                       len(a) - 1)
        k, gap, raw, size = on(flat, segs)
        # a segment with both ends beyond the few closest corners comes no
        # nearer than its half length lets it dip below them
        bound = np.take_along_axis(reach, close, axis=1).max(axis=1) \
            - longest ** 2 / 4
        unsure = (bound < size) & (few < len(samples))
        if unsure.any():
            every = np.broadcast_to(np.arange(len(a)),
                                    (int(unsure.sum()), len(a)))
            k[unsure], gap[unsure], raw[unsure], _ = on(flat[unsure], every)
        signed = np.einsum("pj,pj->p", gap, side[k])
        size = np.linalg.norm(gap, axis=1)
        signed = np.where(signed < 0, -size, size)
        past = ((k == 0) & (raw < 0)) | ((k == len(a) - 1) & (raw > 1))
        return signed, past, k

    def across(p, facing=False):
        p = np.asarray(p, float).reshape(-1, 3)
        parts = [nearest(p[i:i + 512]) for i in range(0, len(p), 512)] \
            or [nearest(p)]
        signed, past, k = (np.concatenate(x) for x in zip(*parts))
        if closed:
            past[:] = False
        if facing:
            return side[k]
        return signed, past
    return across


def _roll(wall, level, bend):
    """A fillet along an extrusion's edge: a ball of radius |bend| rolled
    along the wall with its centre at height `level`, `bend` across the
    profile from it (the sign saying which way)."""
    axis = wall["axis"]
    radius = abs(bend)
    profile = wall["profile"] if wall["periodic"] else \
        _extended(wall["profile"], 3 * radius)
    across = _across_profile(profile, axis, 2000)

    def where(p):
        p = np.asarray(p, float).reshape(-1, 3)
        d, past = across(p)
        return d, p @ axis - level, past

    def off(p):
        d, h, past = where(p)
        return np.where(past, np.inf, np.abs(np.hypot(d - bend, h) - radius))

    return {"kind": "roll", "axis": axis, "centre": np.zeros(3), "off": off,
            "radius_for": lambda h, rho, tol=0.0: 0.0, "where": where,
            "profile": profile, "level": level, "bend": bend,
            "radius": radius, "periodic": wall["periodic"]}


def _extended(curve, by):
    """The curve run on straight along its tangent at both ends: a fillet
    cut off by a face at a slant reaches past the end of its wall."""
    from OCP.GeomConvert import GeomConvert_CompCurveToBSplineCurve
    from OCP.Geom import Geom_TrimmedCurve, Geom_Line
    from .occ import gp_Dir, gp_Pnt, gp_Vec
    t0, t1 = curve.FirstParameter(), curve.LastParameter()
    joined = GeomConvert_CompCurveToBSplineCurve(curve)
    for t, sign, after in ((t1, 1.0, True), (t0, -1.0, False)):
        p, d = gp_Pnt(), gp_Vec()
        curve.D1(t, p, d)
        if d.Magnitude() < 1e-12:
            return curve
        line = Geom_Line(p, gp_Dir(d))
        piece = Geom_TrimmedCurve(line, 0.0, by) if after else \
            Geom_TrimmedCurve(line, -by, 0.0)
        if not joined.Add(piece, 1e-7, after):
            return curve
    return joined.BSplineCurve()


def _roll_offset(rnd, h):
    """How far across the profile a roll's line at height h lies."""
    bend, r = rnd["bend"], rnd["radius"]
    up = min(abs(h - rnd["level"]), r)
    return bend - math.copysign(math.sqrt(max(r * r - up * up, 0.0)), bend)


def _profile_at(rnd, h, offset=0.0):
    """The profile at height h, offset across the axis."""
    from OCP.Geom import Geom_OffsetCurve
    from .occ import gp_Dir, gp_Vec
    curve = rnd["profile"]
    if abs(offset) > 1e-12:
        curve = Geom_OffsetCurve(curve, offset, gp_Dir(*rnd["axis"]))
    return curve.Translated(gp_Vec(*(h * rnd["axis"])))


def _along_curve(spots):
    """The spots, which lie on one curve, in order along it; None when they
    do not line up. The shortest links that join them all run from each to
    the next; where a few hang off that chain, as where the corners of two
    rows of facets interleave, they are put in where they fall along it."""
    m = len(spots)
    if m > 4000:
        return None
    far = np.linalg.norm(spots[:, None] - spots[None], axis=2)
    nbrs = [[] for _ in range(m)]
    best = far[0].copy()
    near = np.zeros(m, int)
    done = np.zeros(m, bool)
    done[0] = True
    best[0] = np.inf
    for _ in range(m - 1):
        k = int(np.argmin(best))
        nbrs[k].append(int(near[k]))
        nbrs[int(near[k])].append(k)
        done[k] = True
        best[k] = np.inf
        closer = ~done & (far[k] < best)
        best[closer] = far[k][closer]
        near[closer] = k

    def farthest(start):
        seen = {start: None}
        queue = [start]
        for a in queue:
            for b in nbrs[a]:
                if b not in seen:
                    seen[b] = a
                    queue.append(b)
        end = queue[-1]
        path = [end]
        while seen[path[-1]] is not None:
            path.append(seen[path[-1]])
        return path

    path = farthest(farthest(0)[0])
    if len(path) == m:
        return path
    chain = spots[path]
    seg = np.diff(chain, axis=0)
    lengths = np.linalg.norm(seg, axis=1)
    if (lengths < 1e-12).any():
        return None
    start = np.concatenate([[0.0], np.cumsum(lengths)])
    on = set(path)
    place = {k: start[i] for i, k in enumerate(path)}
    for k in range(m):
        if k in on:
            continue
        t = np.clip(np.einsum("ij,ij->i", spots[k] - chain[:-1], seg)
                    / lengths ** 2, 0.0, 1.0)
        gap = np.linalg.norm(chain[:-1] + t[:, None] * seg - spots[k], axis=1)
        i = int(gap.argmin())
        # a spot off the chain sits in the sag of the segment it falls on
        if gap[i] > 0.25 * lengths[i]:
            return None
        place[k] = start[i] + t[i] * lengths[i]
    return sorted(range(m), key=place.get)


def _holds(curve, pts, periodic):
    """Whether the curve passes the points in order and keeps close to the
    chord between each two: a facet that turns less than MAX_TURN sags off
    its curve by a small part of its length, a curve that wiggles more."""
    feet = []
    for p in pts:
        t, d = _foot(curve, p)
        if t is None or d > FIT_TOLERANCE:
            return False
        feet.append(t)
    if periodic:
        feet.append(curve.LastParameter() if feet[0] <= curve.FirstParameter()
                    + 1e-12 else feet[0] + curve.Period())
        pts = list(pts) + [pts[0]]
    if not periodic and any(b < a for a, b in zip(feet, feet[1:])):
        return False
    room = 0.5 * math.tan(math.radians(MAX_TURN) / 2)
    for (ta, tb), a, b in zip(zip(feet, feet[1:]), pts, pts[1:]):
        chord = b - a
        size = float(np.linalg.norm(chord))
        if size < 1e-12:
            continue
        for t in np.linspace(ta, tb, 7)[1:-1]:
            q = curve.Value(t)
            d = np.array([q.X(), q.Y(), q.Z()]) - a
            off = float(np.linalg.norm(d - (d @ chord) / size ** 2 * chord))
            if off > room * size + FIT_TOLERANCE:
                return False
    return True


class _Region:
    """What the faces hold, and the tests a region of them is put to."""

    def __init__(self, normals, loops, ends, edge_faces, tolerance):
        self.normals = normals
        self.loops = loops
        self.ends = ends
        self.edge_faces = edge_faces
        self.tol = tolerance
        self.budget = SEED_BUDGET
        self.tick = lambda: None
        self._corners = {}
        self._centroids = {}
        self._reaches = {}

    def corners(self, faces):
        out = []
        for f in faces:
            if f not in self._corners:
                self._corners[f] = np.array(
                    [p for _o, loop in self.loops[f] for _e, p in loop])
            out.append(self._corners[f])
        return np.vstack(out)

    def centroid(self, f):
        if f not in self._centroids:
            self._centroids[f] = self.corners([f]).mean(axis=0)
        return self._centroids[f]

    def neighbours(self, f):
        out = []
        for _o, loop in self.loops[f]:
            for e, _p in loop:
                for g in self.edge_faces[e]:
                    if g != f and g not in out:
                        out.append(g)
        return out

    def fits(self, shape, faces):
        if shape is None:
            return False
        off = shape["off"](self.corners(faces))
        # corners on a line where the CAD cut two faces sit only as close
        # as its curve was traced: those few may be off up to the tolerance
        if float(off.max()) > self.tol or (len(off) >= 9 and float(
                np.quantile(off, 0.9)) > FIT_TOLERANCE):
            return False
        # long facets have all their corners far away, at the ends: their
        # middles have to hug the surface too, within the sag of a facet
        # that turns less than MAX_TURN
        mids = np.array([self.centroid(f) for f in faces])
        reach = np.array([self._reach(f) for f in faces])
        return bool((shape["off"](mids) <= 0.05 * reach + self.tol).all())

    def fitting_each(self, shape, faces):
        """The faces that fit the shape on their own, as fits() would say
        for each, in one go."""
        faces = list(faces)
        if shape is None or not faces:
            return set()
        groups = [self.corners([f]) for f in faces]
        off = shape["off"](np.vstack(groups))
        mid_off = shape["off"](np.array([self.centroid(f) for f in faces]))
        out, i = set(), 0
        for f, c, mo in zip(faces, groups, mid_off):
            o, i = off[i:i + len(c)], i + len(c)
            if float(o.max()) > self.tol or (len(o) >= 9 and float(
                    np.quantile(o, 0.9)) > FIT_TOLERANCE):
                continue
            if mo <= 0.05 * self._reach(f) + self.tol:
                out.add(f)
        return out

    def _reach(self, f):
        if f not in self._reaches:
            self._reaches[f] = 2 * float(np.linalg.norm(
                self.corners([f]) - self.centroid(f), axis=1).max())
        return self._reaches[f]

    def rounds_in(self, members):
        ns = self.normals[members]
        axis = _smallest(ns.T @ ns)
        if _square(ns, axis):
            found = self.cylinders_in(members, axis)
            if found:
                return found
        for fit in (self.cone, self.sphere, self.torus):
            shape = fit(members)
            if self.fits(shape, members):
                found = self.bounded(members, shape)
                return [found] if found else []
        walls = self.walls_in(members)
        if not walls:
            return self.taken_apart(members)
        taken = {f for rnd in walls for f in rnd["faces"]}
        rest = [f for f in members if f not in taken]
        return walls + (self.taken_apart(rest) if len(rest) >= MIN_FACES
                        else [])

    # -- extruded walls among other faces, and the fillets along them

    def walls_in(self, members):
        """Spline walls a region holds beside other faces, as where a
        fillet runs tangent off a wall's top, each with the fillets rolled
        along its edges. A wall stands square to the normal of a wide flat
        face, in the region or bordering it."""
        inside = set(members)
        area = {f: self._area(f) for f in members}
        flats = sorted(members, key=area.get, reverse=True)[:8] + [
            g for e in self.boundary(members) for g in self.edge_faces[e]
            if g not in inside]
        axes = []
        for f in flats:
            n = self.normals[f]
            if all(abs(float(n @ a)) < 1 - 1e-6 for a in axes):
                axes.append(n)
        left = set(members)
        out = []
        for axis in axes:
            square = {f for f in left
                      if abs(float(self.normals[f] @ axis)) <= _SQUARE}
            # a facet of the wall meshed in rows leans a little, but its
            # corners stand on the lines along the axis the upright ones do
            u, v = _across(axis)

            def spots(f):
                c = self.corners([f])
                return {tuple(k) for k in np.round(np.stack(
                    [c @ u, c @ v], 1) / self.tol).astype(int)}

            on = set().union(*(spots(f) for f in square)) if square \
                else set()
            lo = math.cos(math.radians(MAX_TURN))
            square |= {f for f in left - square
                       if abs(float(self.normals[f] @ axis)) <= _TILT
                       and spots(f) <= on and any(
                           g in square and float(self.normals[f]
                                                 @ self.normals[g]) >= lo
                           for g in self.neighbours(f))}
            for part in self._pieces(square):
                if len(part) < MIN_FACES + 1:
                    continue
                for wall in self.cylinders_in(part, axis, set(left)):
                    if wall["kind"] == "extrusion":
                        wall = self._trimmed(wall, left)
                    if wall is None or wall["kind"] != "extrusion" or \
                            not self._stands_on(wall):
                        continue
                    out.append(wall)
                    left -= set(wall["faces"])
                    for roll in self.rolls_along(wall, left):
                        out.append(roll)
                        left -= set(roll["faces"])
        return out

    def _trimmed(self, wall, left):
        """The wall without the facets reaching past its lowest and highest
        edge across the axis, its profile traced again from the rest:
        where a fillet runs into a corner, its first facets stand as
        upright as the wall and lie on it within the tolerance, and their
        corners would bend the profile's end."""
        if not wall["caps"]:
            return wall
        levels = [h for h, _r in wall["caps"].values()]
        low, high = min(levels) - self.tol, max(levels) + self.tol
        keep = [f for f in wall["faces"]
                if low <= float((self.corners([f]) @ wall["axis"]).min())
                and float((self.corners([f]) @ wall["axis"]).max()) <= high]
        if len(keep) == len(wall["faces"]):
            return wall
        if len(keep) < MIN_FACES + 1:
            return None
        again = [w for w in self.cylinders_in(keep, wall["axis"],
                                              set(left) - set(wall["faces"])
                                              | set(keep))
                 if w["kind"] == "extrusion"]
        return max(again, key=lambda w: len(w["faces"])) if again else None

    def _stands_on(self, wall):
        """Whether the wall ends on a flat face square to its axis: facets
        of a round only trace a curve when seen along the wrong axis."""
        inside = set(wall["faces"])
        for e in wall["caps"]:
            for g in self.edge_faces[e]:
                if g not in inside and abs(float(
                        self.normals[g] @ wall["axis"])) >= 1 - 1e-6:
                    return True
        return False

    def _pieces(self, faces):
        """The faces in groups that touch without a crease."""
        lo = math.cos(math.radians(MAX_TURN))
        faces = set(faces)
        out = []
        while faces:
            seed = faces.pop()
            part, queue = [seed], [seed]
            while queue:
                f = queue.pop()
                for g in self.neighbours(f):
                    if g in faces and \
                            float(self.normals[f] @ self.normals[g]) > lo:
                        faces.discard(g)
                        part.append(g)
                        queue.append(g)
            out.append(part)
        return out

    def rolls_along(self, wall, left):
        """The fillets rolled along the wall's edges at either end: the
        facets across each, grown while they fit one ball."""
        out = []
        inside = set(wall["faces"])
        levels = {}
        for e, (h, _r) in wall["caps"].items():
            across = [g for g in self.edge_faces[e] if g not in inside]
            if len(across) == 1 and across[0] in left:
                levels.setdefault(round(h / self.tol), (h, []))[1].append(
                    across[0])
        for h, seed in levels.values():
            seed = list(dict.fromkeys(seed))
            bend = self._bend(wall, h, seed)
            if bend is None:
                continue
            shape = _roll(wall, h, bend)
            # facets across the wall's ends may belong to what cuts the
            # fillet off rather than to it
            part = [f for f in seed if self.fits(shape, [f])]
            for _ in range(4):
                if len(part) < MIN_FACES or not self.fits(shape, part):
                    part = None
                    break
                grown = self._grow(shape, part, left)
                bend = self._bend(wall, h, grown)
                if bend is None:
                    part = None
                    break
                shape = _roll(wall, h, bend)
                if len(grown) == len(part):
                    break
                part = grown
            if part is None or len(part) < MIN_FACES or \
                    not self.fits(shape, part):
                continue
            found = self.bounded(part, shape)
            if found is not None:
                out.append(found)
                left -= set(part)
        return out

    def _bend(self, wall, level, faces):
        """The offset of a ball's centre from the wall at height `level`
        that the facets' corners lie round, or None. A corner at (d, h)
        across the wall and above the level lies on the ball when
        d² - 2·bend·d + h² = 0."""
        p = self.corners(faces)
        d, past = wall["across"](p)
        h = p @ wall["axis"] - level
        # corners on the wall, or level with the centre off it as where a
        # face across the fillet's end comes in, tell nothing
        use = ~past & (np.abs(d) > 10 * self.tol) \
            & (np.abs(h) > 10 * self.tol)
        if use.sum() < 3:
            return None
        bend = float(np.median((d[use] ** 2 + h[use] ** 2) / (2 * d[use])))
        return bend if abs(bend) > 10 * self.tol else None

    # -- a region of several shapes, from seeds

    def taken_apart(self, members):
        inside = set(members)
        area = {f: self._area(f) for f in members}
        left = set(members)
        tried = set()
        out = self._strip_cylinders(members, left)
        for f in sorted(members, key=area.get):
            if f not in left or f in tried or self.budget <= 0:
                continue
            tried.add(f)
            self.budget -= 1
            self.tick()
            seed = self._seed(f, left, area)
            if len(seed) < MIN_FACES + 1:
                continue
            shape = None
            for fit in (self.cylinder, self.cone, self.sphere, self.torus):
                shape = fit(seed)
                if self.fits(shape, seed):
                    break
                shape = None
            if shape is None:
                continue
            fit = {"cylinder": self.cylinder, "cone": self.cone,
                   "sphere": self.sphere, "torus": self.torus}[shape["kind"]]
            # a seed's fit is a little off far from it: grow, fit what
            # grew, and grow again until nothing more joins
            grown = seed
            for _ in range(6):
                more = self._grow(shape, grown, left & inside)
                refit = fit(more)
                if self.fits(refit, more):
                    shape = refit
                if len(more) == len(grown):
                    break
                grown = more
            # its facets would only seed the same shape again
            tried.update(grown)
            grown, found = self._peeled(grown, shape)
            if found is not None:
                out.append(found)
                left -= set(grown)
        return out

    def _strip_cylinders(self, members, left):
        """Cylinders meshed as strips, found by the edges between them:
        neighbouring strips meet along lines parallel to the axis. Facets
        that run from one end of a fillet to the other leave a seed no
        room to stay on one fillet, but this finds them whole."""
        inside = set(members)
        found = []
        for e in {e for f in members for _o, loop in self.loops[f]
                  for e, _p in loop}:
            faces = self.edge_faces[e]
            if len(faces) == 2 and faces[0] in inside and faces[1] in inside:
                d = self.ends[e][1] - self.ends[e][0]
                size = float(np.linalg.norm(d))
                if size > 10 * self.tol:
                    found.append((e, d / size))
        if not found:
            return []
        dirs = np.array([d for _e, d in found])
        free = np.ones(len(found), bool)
        lo = math.cos(math.radians(8.0))
        out = []
        while free.any():
            i = int(np.nonzero(free)[0][0])
            along = free & (np.abs(dirs @ dirs[i]) >= lo)
            free &= ~along
            if along.sum() < MIN_FACES - 1:
                continue
            parent = {}

            def root(a):
                parent.setdefault(a, a)
                while parent[a] != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                return a

            def width(f, d=dirs[i]):
                c = self.corners([f])
                c = c - np.outer(c @ d, d)
                return float(np.ptp(c, axis=0).max())

            # strips of one round are about as wide as each other, a flat
            # face running off it far wider
            for k in np.nonzero(along)[0]:
                a, b = self.edge_faces[found[k][0]]
                if a in left and b in left:
                    wa, wb = width(a), width(b)
                    if max(wa, wb) <= 3 * min(wa, wb):
                        parent[root(a)] = root(b)
            parts = {}
            for f in parent:
                parts.setdefault(root(f), []).append(f)
            for part in parts.values():
                self.tick()
                # a flat face running tangent off the cylinder joins along
                # an edge too: the worst fitting facet goes until it fits
                shape = None
                part = [f for f in part if f in left]
                while len(part) >= MIN_FACES:
                    shape = self.cylinder(part)
                    if self.fits(shape, part):
                        break
                    if shape is None:
                        part.remove(max(part, key=self._area))
                    else:
                        part.remove(max(part, key=lambda f: float(
                            shape["off"](self.corners([f])).max())))
                    shape = None
                if shape is None:
                    continue
                # leaning facets join their neighbours along slanted
                # edges, which may fall in another bundle; a needle at a
                # tangent seam may fit too and leave a border it cannot have
                rnd = None
                more = self._grow(shape, part, left & inside)
                if len(more) > len(part):
                    refit = self.cylinder(more)
                    if self.fits(refit, more):
                        rnd = self.bounded(more, refit)
                        if rnd is not None:
                            part = more
                if rnd is None:
                    part, rnd = self._peeled(part, shape)
                if rnd is not None:
                    out.append(rnd)
                    left -= set(part)
        return out

    def _peeled(self, part, shape):
        """The part and its round, bounded. Near a tangent seam a
        neighbour's facets can lie within the tolerance too and fray the
        border: they are peeled off and it is tried again."""
        found = self.bounded(part, shape)
        for _ in range(4):
            if found is not None or shape["kind"] == "sphere":
                break
            frayed = self._frayed(part, shape)
            if not frayed or len(frayed) * 2 > len(part):
                break
            part = [f for f in part if f not in frayed]
            found = self.bounded(part, shape)
        return part, found

    def _frayed(self, part, shape):
        """The facets with a border edge that is neither a circle square to
        the axis nor a side along it."""
        tol = self.tol
        axis, centre = shape["axis"], shape["centre"]
        inside = set(part)
        out = set()
        for e in self.boundary(part):
            h, rho = _axial(self.ends[e], axis, centre)
            if abs(h[0] - h[1]) <= tol:
                radius = shape["radius_for"](float(h.mean()),
                                             float(rho.mean()), tol)
                if np.abs(rho - radius).max() <= tol:
                    continue
            else:
                a, b = self.ends[e]
                ra = a - centre - ((a - centre) @ axis) * axis
                off = np.cross(axis, ra / max(np.linalg.norm(ra), 1e-12))
                if abs(float((b - centre) @ off)) <= tol:
                    continue
            out.update(f for f in self.edge_faces[e] if f in inside)
        return out

    def _area(self, f):
        """The facet's area, holes left out."""
        # plain floats: numpy costs more than the sum on three corners
        nx, ny, nz = self.normals[f].tolist()
        total = 0.0
        for outer, loop in self.loops[f]:
            pts = [q.tolist() for _e, q in loop]
            sx = sy = sz = 0.0
            for (ax, ay, az), (bx, by, bz) in zip(pts, pts[1:] + pts[:1]):
                sx += ay * bz - az * by
                sy += az * bx - ax * bz
                sz += ax * by - ay * bx
            size = 0.5 * abs(sx * nx + sy * ny + sz * nz)
            total += size if outer else -size
        return total

    def _seed(self, f, left, area):
        """f and the facets of about its size round it."""
        seed, queue = [f], [f]
        low, high = area[f] / 4, 4 * area[f]
        while queue and len(seed) < SEED_FACES:
            g = queue.pop(0)
            for n in self.neighbours(g):
                if n in left and n not in seed                         and low <= area.get(n, -1.0) <= high:
                    seed.append(n)
                    queue.append(n)
                    if len(seed) >= SEED_FACES:
                        break
        return seed

    def _grow(self, shape, seed, allowed):
        grown = list(seed)
        have = set(seed)
        queue = list(seed)
        ok = self.fitting_each(shape, set(allowed) - have)
        while queue:
            g = queue.pop()
            for n in self.neighbours(g):
                if n in ok and n not in have:
                    have.add(n)
                    grown.append(n)
                    queue.append(n)
        return grown

    # -- cylinders

    def cylinder(self, faces):
        ns = self.normals[faces]
        axis = _smallest(ns.T @ ns)
        if not _square(ns, axis):
            return None
        u, v = _across(axis)
        c = self.corners(faces)
        fit = _circle(np.stack([c @ u, c @ v], 1), self.tol)
        if fit is None:
            return None
        cx, cy, radius, dev = fit
        centre = cx * u + cy * v
        if dev > FIT_TOLERANCE and dev <= self.tol:
            # only worth settling where fits() would turn it down
            off = np.abs(np.hypot(c @ u - cx, c @ v - cy) - radius)
            if len(off) < 9 or float(np.quantile(off, 0.9)) <= FIT_TOLERANCE:
                dev = 0.0
        if dev > FIT_TOLERANCE and (np.abs(ns @ axis).max() > _SQUARE
                                    or dev <= 50 * self.tol):
            # twisted triangles leave the axis from their normals a little
            # off, as do long ones tipped a hair: the corners say where it
            # is
            settled = _settle_cylinder(c, axis, centre, radius)
            if settled is None:
                return None
            axis, centre, radius = settled
        return _cylinder(axis, centre, radius)

    def cylinders_in(self, members, axis, more=None):
        """Across the axis the faces trace an extrusion's profile: runs of
        it that lie on one circle are cylinders, and the stretches between
        them that bend on are each one spline swept along the axis. A face
        on its own stays flat. A spline grows into the faces `more`
        whose corners lie on it too, as leaning facets of a wall meshed in
        rows."""
        axis = self._along(members, axis)
        u, v = _across(axis)
        profile = self._profile(members, u, v)
        if profile is not None:
            return self._profile_rounds(members, profile, axis, u, v,
                                        more or set())
        chain, cyclic = self.chain(members)
        if chain is None:
            return []
        return self._circle_runs(chain, cyclic, axis, u, v)

    def _along(self, members, axis):
        """The axis exactly: the normal of a flat face the extrusion ends
        on, or failing one, as the edges running along it point. Leaning
        facets tip the one their normals give, and facets that hardly bend
        hold it only loosely."""
        inside = set(members)
        lo = math.cos(math.radians(MAX_TURN))
        caps = []
        for e in self.boundary(members):
            for f in self.edge_faces[e]:
                if f not in inside and \
                        abs(float(self.normals[f] @ axis)) >= lo:
                    a, b = self.ends[e]
                    # the edge lies in the cap: square to its normal
                    if abs(float((b - a) @ self.normals[f])) <= self.tol:
                        caps.append(self.normals[f])
        if caps:
            best = max(caps, key=lambda n: abs(float(n @ axis)))
            return best if best @ axis > 0 else -best
        lo = math.cos(math.radians(5.0))
        total = np.zeros(3)
        for e in {e for f in members for _o, loop in self.loops[f]
                  for e, _p in loop}:
            d = self.ends[e][1] - self.ends[e][0]
            size = float(np.linalg.norm(d))
            if size > 10 * self.tol and abs(float(d @ axis)) >= lo * size:
                total += d if d @ axis > 0 else -d
        size = float(np.linalg.norm(total))
        return total / size if size > 0 else axis

    def _profile(self, members, u, v):
        """The profile the faces trace across the axis, however they are
        meshed along it: (its points in order, whether it closes, each
        face's run of segments as (first, count)); None when the corners
        do not line up on one curve."""
        tol = self.tol
        corners = {f: self.corners([f]) for f in members}
        flat = np.vstack([np.stack([c @ u, c @ v], 1)
                          for c in corners.values()])
        # one point per spot on the profile, however many corners sit on
        # the line along the axis there
        cells = {}
        ids = np.empty(len(flat), int)
        spots = []
        for k, p in enumerate(flat):
            key = tuple(np.floor(p / tol).astype(int))
            hit = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for s in cells.get((key[0] + dx, key[1] + dy), ()):
                        if np.linalg.norm(spots[s] - p) <= tol:
                            hit = s
                            break
                    if hit is not None:
                        break
                if hit is not None:
                    break
            if hit is None:
                hit = len(spots)
                spots.append(p)
                cells.setdefault(key, []).append(hit)
            ids[k] = hit
        m = len(spots)
        if m < 4:
            return None
        spots = np.array(spots)
        # spots only cut edges of the region reach: neither across the
        # axis nor along it
        axis = np.cross(u, v)
        cut = set()
        for e in self.boundary(members):
            a, b = self.ends[e]
            if abs(float((b - a) @ axis)) > tol and \
                    np.linalg.norm(np.cross(b - a, axis)) > tol:
                cut.update(tuple(np.round(p / tol).astype(int))
                           for p in (a, b))
        traced = np.ones(m, bool)
        allc = np.vstack(list(corners.values()))
        for k, p in enumerate(allc):
            if tuple(np.round(p / tol).astype(int)) not in cut:
                traced[ids[k]] = False
        at, face_ids = 0, {}
        for f in members:
            face_ids[f] = set(ids[at:at + len(corners[f])].tolist())
            at += len(corners[f])
        order = _along_curve(spots)
        if order is None:
            return None
        # a face whose spots sit closer together round the join of the
        # order than along it spans the join of a profile that closes
        index = np.empty(m, int)
        index[order] = np.arange(m)

        def across_join(mine):
            at = sorted(int(index[s]) for s in mine)
            if len(at) < 2:
                return False
            widest = max(b - a for a, b in zip(at, at[1:]))
            return m - widest < at[-1] - at[0]

        ordered = spots[order]
        step = float(np.linalg.norm(np.diff(ordered, axis=0), axis=1).max())
        cyclic = float(np.linalg.norm(ordered[-1] - ordered[0])) \
            <= 1.5 * step and any(across_join(mine)
                                  for mine in face_ids.values())
        index = np.empty(m, int)
        index[order] = np.arange(m)
        runs = {}
        for f, mine in face_ids.items():
            at = sorted(int(index[s]) for s in mine)
            first, last = at[0], at[-1]
            if cyclic:
                # the run may wrap past the start: it begins after the
                # widest gap between its spots
                gaps = [(at[(k + 1) % len(at)] - at[k]) % m
                        for k in range(len(at))]
                k = int(np.argmax(gaps))
                if gaps[k] > 1:
                    first, last = at[(k + 1) % len(at)], at[k]
                runs[f] = (first, (last - first) % m)
            else:
                runs[f] = (first, last - first)
            if runs[f][1] < 1:
                return None
        return spots[order], cyclic, runs, traced[order]

    def _profile_rounds(self, members, profile, axis, u, v, more):
        pts, cyclic, faces, traced = profile
        m = len(pts)
        n = m if cyclic else m - 1          # segments
        size = max(float(np.abs(pts).max()), 1.0)
        # an arc a CAD export samples sits on its circle to the float it
        # stores; a few points off a spline only come near one
        snug = max(ARC_TOLERANCE, 4e-7 * size)
        width = [float(np.linalg.norm(pts[(k + 1) % m] - pts[k]))
                 for k in range(n)]

        def points(i, j):
            return np.array([pts[k % m] for k in range(i, j + 1)])

        long = 2 * MIN_FACES
        # a corner on a cut the CAD traced sits only as close as its curve
        # was traced, up to the drawing tolerance
        slack = np.where(traced, self.tol, snug)

        def arc(i, j):
            xy = points(i, j)
            room = np.array([slack[k % m] for k in range(i, j + 1)])
            exact = room <= snug
            # the circle is the one the exact corners lie on, when they
            # alone hold one
            fit = _circle(xy[exact] if exact.sum() >= 4 else xy, self.tol)
            if fit is None:
                return None
            cx, cy, radius, _dev = fit
            off = np.abs(np.hypot(*(xy - (cx, cy)).T) - radius)
            return fit if (off <= room).all() else None

        runs = []           # segments (first, past the last), in order
        if cyclic and arc(0, n) is not None:
            runs = [(0, n)]
        else:
            i = 0
            while i + MIN_FACES <= n:
                j = i + MIN_FACES
                if arc(i, j) is None:
                    i += 1
                    continue
                while j < n and arc(i, j + 1) is not None:
                    j += 1
                runs.append((i, j))
                i = j
            if cyclic and len(runs) > 1 and runs[0][0] == 0 \
                    and runs[-1][1] == n \
                    and arc(runs[-1][0], n + runs[0][1]) is not None:
                runs = [(runs[-1][0], n + runs[0][1])] + runs[1:-1]

        def in_run(k, but=None):
            return any(a <= k < b or a <= k + n < b
                       for a, b in runs if (a, b) != but)

        # a short run among the narrow segments of a spline happens to fit
        # a circle; a fillet's few run between wide flat faces or arcs
        def narrow_beside(i, j):
            widest = max(width[k % n] for k in range(i, j))
            for k in (i - 1, j):
                if not cyclic and not 0 <= k < n:
                    continue
                if not in_run(k % n, (i, j)) and \
                        width[k % n] <= 3 * widest:
                    return True
            return False

        # a CAD export cuts an arc into equal chords; a few of a spline's
        # come near a circle too, but their lengths follow its bends
        def even(i, j):
            chords = [width[k % n] for k in range(i, j)]
            return j - i >= long or \
                max(chords) <= 1.02 * min(chords) + self.tol

        runs = [(i, j) for i, j in runs if even(i, j)
                and (j - i > MIN_FACES or not narrow_beside(i, j))]

        # the segments left, in stretches; one face alone across a segment
        # many times wider than its neighbours is a flat face, which a
        # spline would bulge across
        alone = {}
        for f, (a, c) in faces.items():
            for k in range(a, a + c):
                alone[k % n] = f if k % n not in alone and c == 1 else None

        def flat(k):
            near = [width[q % n] for q in (k - 1, k + 1)
                    if (cyclic or 0 <= q < n) and not in_run(q % n)]
            return alone.get(k) is not None and bool(near) \
                and width[k] > 4 * max(near)

        start = 0
        if cyclic:
            start = runs[0][1] % n if runs else next(
                ((k + 1) % n for k in range(n) if flat(k)), 0)
        stretches, now = [], []
        for k in [(start + q) % n for q in range(n)]:
            if in_run(k) or flat(k):
                if now:
                    stretches.append(now)
                now = []
            else:
                now.append(k)
        if now:
            stretches.append(now)

        def faces_on(first, count):
            """The faces whose segments all lie in this run of them."""
            if count >= n:
                return list(faces)
            return [f for f, (a, c) in faces.items()
                    if (a - first) % m + c <= count
                    and (cyclic or a >= first)]

        out = []
        for i, j in runs:
            part = faces_on(i % m, j - i)
            cx, cy, radius, _dev = arc(i, j)
            if part:
                found = self.bounded(part, _cylinder(
                    axis, cx * u + cy * v, radius))
                if found is not None:
                    out.append(found)
        for stretch in stretches:
            if len(stretch) < MIN_FACES + 1:
                continue
            whole = cyclic and not runs and len(stretch) == n
            if whole:
                xy, part = pts, list(faces)
            else:
                xy = np.array([pts[stretch[0]]]
                              + [pts[(k + 1) % m] for k in stretch])
                part = faces_on(stretch[0], len(stretch))
            shape = _extrusion(axis, u, v, xy, whole) if part else None
            if shape is not None and more:
                # a facet of a fillet running into the wall's corner may
                # touch the wall with all its corners, but faces elsewhere
                # and a fillet's first facets off the wall's top lie on it
                # within the tolerance, but above it
                lo = math.cos(math.radians(MAX_TURN))
                heights = self.corners(part) @ axis
                low, high = heights.min() - self.tol, heights.max() + self.tol
                within = [f for f in more
                          if low <= float((self.corners([f]) @ axis).min())
                          and float((self.corners([f]) @ axis).max()) <= high]
                sides = shape["across"](
                    [self.centroid(f) for f in within], facing=True) \
                    if within else []
                facing = {f for f, s in zip(within, sides)
                          if abs(float(self.normals[f] @ s)) >= lo}
                part = self._grow(shape, part, facing | set(part))
                found = self.bounded(part, shape)
                if found is not None:
                    out.append(found)
        return out

    def _circle_runs(self, chain, cyclic, axis, u, v):
        flat = {}
        for m in chain:
            c = self.corners([m])
            flat[m] = np.stack([c @ u, c @ v], 1)

        def fits(run):
            fit = _circle(np.vstack([flat[m] for m in run]), self.tol)
            return fit if fit is not None and fit[3] <= self.tol else None

        runs = []
        if cyclic and fits(chain):
            runs = [chain]
        else:
            if cyclic:
                # start on the widest face, a flat side rather than a strip
                widest = max(range(len(chain)), key=lambda i: np.ptp(
                    flat[chain[i]], axis=0).max())
                chain = chain[widest:] + chain[:widest]
            i = 0
            while i + MIN_FACES <= len(chain):
                j = i + MIN_FACES
                if fits(chain[i:j]) is None:
                    i += 1
                    continue
                while j < len(chain) and fits(chain[i:j + 1]) is not None:
                    j += 1
                runs.append(chain[i:j])
                i = j
            # with no flat side the start fell inside an arc, split in two
            if cyclic and len(runs) > 1 and runs[0][0] == chain[0] \
                    and runs[-1][-1] == chain[-1] \
                    and fits(runs[-1] + runs[0]) is not None:
                runs = [runs[-1] + runs[0]] + runs[1:-1]
        out = []
        for run in runs:
            cx, cy, radius, _dev = fits(run)
            found = self.bounded(run, _cylinder(axis, cx * u + cy * v,
                                                radius))
            if found is not None:
                out.append(found)
        return out

    def chain(self, members):
        """The members in order face to face, and whether the chain closes;
        (None, False) when they branch."""
        inside = set(members)
        nbrs = {m: [g for g in self.neighbours(m) if g in inside]
                for m in members}
        if any(len(n) > 2 for n in nbrs.values()):
            return None, False
        ends = [m for m, n in nbrs.items() if len(n) < 2]
        start = ends[0] if ends else members[0]
        chain, prev, cur = [start], None, start
        while True:
            nxt = [g for g in nbrs[cur] if g != prev]
            if not nxt or nxt[0] == start:
                break
            prev, cur = cur, nxt[0]
            chain.append(cur)
        if len(chain) != len(members):
            return None, False
        return chain, not ends

    # -- cones

    def cone(self, faces):
        ns = self.normals[faces]
        spread = ns - ns.mean(axis=0)
        axis = _smallest(spread.T @ spread)
        dots = ns @ axis
        if np.ptp(dots) > 2 * _SQUARE or abs(dots.mean()) <= _SQUARE:
            return None
        pts = self.corners(faces)
        if _distinct(pts, self.tol) < 6:
            return None
        u, v = _across(axis)
        mid = pts.mean(axis=0)
        x, y, h = (pts - mid) @ u, (pts - mid) @ v, (pts - mid) @ axis
        # x² + y² = 2cx·x + 2cy·y + a + b·h + c·h², the squared radius
        # growing as (r0 + k·h)²
        a = np.column_stack([2 * x, 2 * y, np.ones_like(x), h, h * h])
        sol, *_ = np.linalg.lstsq(a, x * x + y * y, rcond=None)
        cx, cy = sol[0], sol[1]

        def radius_sq(z):
            return sol[2] + cx * cx + cy * cy + sol[3] * z + sol[4] * z * z

        h_lo, h_hi = float(h.min()), float(h.max())
        if h_hi - h_lo <= self.tol:
            return None
        r_lo = math.sqrt(max(radius_sq(h_lo), 0.0))
        r_hi = math.sqrt(max(radius_sq(h_hi), 0.0))
        k = (r_hi - r_lo) / (h_hi - h_lo)
        # the facets' tilt has to be the cone's
        if abs(math.atan(abs(k)) - math.asin(min(1.0, abs(dots.mean())))) \
                > math.radians(2.0):
            return None
        # back from the middle: the axis passes there, heights from it
        centre = mid + cx * u + cy * v
        rough = _cone(axis, centre, r_lo - k * h_lo, k)
        if float(rough["off"](pts).max()) > 20 * self.tol:
            return None
        settled = _settle_cone(pts, axis, centre, r_lo - k * h_lo, k)
        if settled is None:
            return None
        return _cone(*settled)

    # -- spheres

    def sphere(self, faces):
        pts = self.corners(faces)
        if _distinct(pts, self.tol) < 6:
            return None
        mid = pts.mean(axis=0)
        local = pts - mid
        a = np.column_stack([2 * local, np.ones(len(local))])
        sol, *_ = np.linalg.lstsq(a, (local ** 2).sum(1), rcond=None)
        r2 = sol[3] + sol[:3] @ sol[:3]
        centre = sol[:3] + mid
        if r2 <= 0:
            return None
        # two circles on one axis always lie on some sphere, a cone's
        # among them: a sphere's facets face its centre
        out = np.array([self.centroid(f) for f in faces]) - centre
        out /= np.maximum(np.linalg.norm(out, axis=1), 1e-12)[:, None]
        if np.abs(np.einsum("ij,ij->i", out, self.normals[faces])).min()                 < math.cos(math.radians(MAX_TURN)):
            return None
        boundary = self.boundary(faces)
        if boundary:
            dirs = self.ends[boundary, 1] - self.ends[boundary, 0]
            dirs /= np.linalg.norm(dirs, axis=1)[:, None]
            axis = _smallest(dirs.T @ dirs)
        else:
            axis = np.array([0.0, 0.0, 1.0])
        return _sphere(axis, centre, math.sqrt(r2))

    # -- tori

    def torus(self, faces):
        """Every normal of a surface turned round an axis meets the axis:
        a·(n × p) + n·m = 0 for the axis's direction a and moment m, one
        linear equation per facet. A circle across the axis then gives the
        tube, and a few Gauss-Newton steps on the corners settle it."""
        if len(faces) < 6:
            return None
        ns = self.normals[faces]
        cs = np.array([self.centroid(f) for f in faces])
        shift = cs.mean(axis=0)
        cs = cs - shift
        rows = np.hstack([np.cross(ns, cs), ns])
        _u, sv, vt = np.linalg.svd(rows, full_matrices=False)
        # normals that miss every axis: no surface of revolution, and no
        # need for the costly settling below
        if sv[-1] > 0.1 * sv[-2]:
            return None
        a = vt[-1, :3]
        size = np.linalg.norm(a)
        if size < 1e-9:
            return None
        axis = a / size
        on_axis = np.cross(vt[-1, 3:] / size, axis) + shift
        pts = self.corners(faces)
        h, rho = _axial(pts, axis, on_axis)
        fit = _circle(np.stack([rho, h], 1), self.tol)
        if fit is None:
            return None
        major, lift, minor, _dev = fit
        centre = on_axis + lift * axis
        params = _settle_torus(pts, axis, centre, major, minor)
        if params is None:
            return None
        axis, centre, major, minor = params
        if major <= self.tol or minor <= self.tol:
            return None
        if major <= minor + self.tol:
            # a corner rounded no wider than its edges: only the outer side
            # of the tube is clear of where the torus runs through itself
            _h, rho = _axial(pts, axis, centre)
            if rho.min() < major - self.tol:
                return None
        return _torus(axis, centre, major, minor)

    # -- the shared part

    def boundary(self, part):
        inside = set(part)
        out = []
        for f in part:
            for _o, loop in self.loops[f]:
                for e, _p in loop:
                    if sum(g in inside for g in self.edge_faces[e]) == 1:
                        out.append(e)
        return out

    def _sphere_axes(self, part, shape):
        """The axis the boundary's chords lie square to, then the normal of
        each plane through the centre that boundary edges lie in."""
        yield shape["axis"]
        centre = shape["centre"]
        seen = [shape["axis"]]
        for e in self.boundary(part):
            a, b = self.ends[e] - centre
            n = np.cross(a, b)
            size = np.linalg.norm(n)
            if size < 1e-12:
                continue
            n = n / size
            if all(abs(float(n @ s)) < 1 - 1e-6 for s in seen):
                seen.append(n)
                yield n

    def bounded(self, part, shape):
        """The round face when its boundary is circles square to the axis
        and, for part of a turn, two sides along it; else None."""
        tol = self.tol
        kind = shape["kind"]
        if kind == "sphere" and not shape.get("settled"):
            # a corner of a rounded box is bounded by three arcs: one of
            # them has to be the equator for the rest to be meridians
            for axis in self._sphere_axes(part, shape):
                found = self.bounded(part, dict(shape, axis=axis,
                                                settled=True))
                if found is not None:
                    return found
            return None
        axis, centre = shape["axis"], shape["centre"]
        u, v = _across(axis)
        caps, sides, other = {}, [], []
        for e in self.boundary(part):
            ends = self.ends[e]
            h, rho = _axial(ends, axis, centre)
            if kind == "roll":
                # a line round the wall at one height, or a cross-section
                # of the ball's path
                d, hh, past = shape["where"](ends)
                if abs(h[0] - h[1]) <= tol and not past.any() and \
                        float(shape["off"](ends).max()) <= tol:
                    caps[e] = (0.5 * float(h[0] + h[1]), 0.0)
                    continue
                feet = []
                for q in ends:
                    flat = q - (q @ axis) * axis
                    t, _dist = _foot(shape["profile"], flat)
                    feet.append(None if t is None else shape["profile"]
                                .Value(t))
                if all(f is not None for f in feet) and \
                        feet[0].Distance(feet[1]) <= tol:
                    sides.append(e)
                else:
                    other.append(e)
                continue
            if kind == "extrusion":
                # across the axis on the profile, or straight along it
                d = ends[1] - ends[0]
                if abs(h[0] - h[1]) <= tol and \
                        float(shape["off"](ends).max()) <= tol:
                    caps[e] = (0.5 * float(h[0] + h[1]), 0.0)
                elif float(np.linalg.norm(np.cross(d, axis))) <= tol:
                    sides.append(e)
                else:
                    other.append(e)
                continue
            if abs(h[0] - h[1]) <= tol:
                level = 0.5 * float(h[0] + h[1])
                radius = shape["radius_for"](level, float(rho.mean()), tol)
                if np.abs(rho - radius).max() <= tol:
                    caps[e] = (level, radius)
                    continue
            else:
                # a side runs along the surface at one angle round the axis;
                # its angle is read off the end away from the axis, since a
                # sphere's sides meet at the pole
                a, b = ends if rho[0] >= rho[1] else ends[::-1]
                ra = a - centre - ((a - centre) @ axis) * axis
                off = np.cross(axis, ra / max(np.linalg.norm(ra), 1e-12))
                if abs(float((b - centre) @ off)) <= tol:
                    sides.append(e)
                    continue
            other.append(e)
        cuts = self._cuts(part, other, caps, sides, kind == "roll")
        if cuts is None:
            return None
        circles = _circles(caps, tol)
        for e, (h, r) in caps.items():
            caps[e] = min(circles, key=lambda c: abs(c[0] - h) + abs(c[1] - r))
        if cuts:
            # the face is bounded by its edges then, not by heights and
            # angles on the surface
            found = dict(shape)
            found.update({"faces": part, "u": u, "v": v, "ends": None,
                          "span": None, "caps": caps, "sides": sides,
                          "cuts": cuts, "tol": tol})
            return found
        mids = np.array([self.centroid(f) for f in part])
        mh, mrho = _axial(mids, axis, centre)
        heights = sorted({c[0] for c in circles})
        if kind in ("cylinder", "extrusion", "roll"):
            if len(circles) != 2 or len(heights) != 2:
                return None
            ends = (heights[0], heights[1])
        elif kind == "cone":
            k = shape["k"]
            apex = -shape["r0"] / k if abs(k) > 1e-12 else None
            if len(heights) == 2 and len(circles) == 2:
                ends = (heights[0], heights[1])
            elif len(circles) == 1 and apex is not None:
                ends = tuple(sorted((heights[0], apex)))
            else:
                return None
        elif kind == "sphere":
            radius = shape["radius"]
            if len(circles) == 2 and len(heights) == 2:
                ends = (heights[0], heights[1])
            elif len(circles) == 1:
                ends = (heights[0], radius) if mh.mean() > heights[0] \
                    else (-radius, heights[0])
            elif not circles:
                ends = (-radius, radius)
            else:
                return None
        else:
            major = shape["major"]
            # round the tube: the angle of each circle, and of the facets
            turn = [math.atan2(h, r - major) for h, r in circles]
            inner = np.arctan2(mh, mrho - major)
            if not circles:
                ends = (0.0, _TWO_PI)
            elif len(circles) == 2:
                ends = _arc_between(turn[0], turn[1], inner)
                if ends is None:
                    return None
            else:
                return None
        if kind != "torus" and not (ends[0] - tol <= mh.mean()
                                    <= ends[1] + tol):
            return None
        span = None
        if sides and kind not in ("extrusion", "roll"):
            angles = []
            for e in sides:
                # the end off the axis: at a pole the angle is anything
                p = max(self.ends[e] - centre, key=lambda q: np.linalg.norm(
                    q - (q @ axis) * axis))
                rho = np.linalg.norm(p - (p @ axis) * axis)
                angles.append((math.atan2(float(p @ v), float(p @ u)),
                               tol / max(rho, tol)))
            angles = _two_angles(angles)
            if angles is None:
                return None
            around = np.arctan2((mids - centre) @ v, (mids - centre) @ u)
            span = _arc_between(angles[0], angles[1], around)
            if span is None:
                return None
        found = dict(shape)
        found.update({"faces": part, "u": u, "v": v, "ends": ends,
                      "span": span, "caps": caps, "sides": sides,
                      "cuts": {}, "tol": tol})
        return found

    def _cuts(self, part, other, caps, sides, mitred=False):
        """The border where another face cuts across the round, {edge: the
        face across}, or None when the odd edges are only a frayed seam:
        a cut creases somewhere along its run, a seam stays tangent.
        Caps and sides on a face that cuts are part of the cut. Two
        fillets `mitred` where they meet at a corner run tangent at their
        top, so most of that seam may be smooth."""
        if not other:
            return {}
        inside = set(part)
        across = {}
        for e in other:
            faces = self.edge_faces[e]
            if len(faces) != 2:
                return None
            across[e] = faces[1] if faces[0] in inside else faces[0]
        lo = math.cos(math.radians(MAX_TURN))
        # runs of odd edges, joined where they share a corner
        parent = {e: e for e in other}

        def root(e):
            while parent[e] != e:
                parent[e] = parent[parent[e]]
                e = parent[e]
            return e

        at = {}
        for e in other:
            for p in self.ends[e]:
                key = tuple(np.round(p / self.tol).astype(int))
                if key in at:
                    parent[root(e)] = root(at[key])
                else:
                    at[key] = e
        creased = set()
        for e in other:
            mine = next(f for f in self.edge_faces[e] if f in inside)
            if float(self.normals[mine] @ self.normals[across[e]]) < lo:
                creased.add(root(e))
        if any(root(e) not in creased for e in other):
            return None
        # a patch off a larger round fits a smaller shape well enough, but
        # its odd edges run on smoothly into the rest of that round
        smooth = sum(float(self.normals[next(
            f for f in self.edge_faces[e] if f in inside)]
            @ self.normals[across[e]]) >= lo for e in other)
        if smooth * 2 > len(other) and not mitred:
            return None
        cutting = set(across.values())
        for e in list(caps) + list(sides):
            faces = self.edge_faces[e]
            if len(faces) == 2:
                mine, f = faces if faces[0] in inside else faces[::-1]
                if f in cutting and \
                        float(self.normals[mine] @ self.normals[f]) < lo:
                    across[e] = f
        for e in across:
            caps.pop(e, None)
            if e in sides:
                sides.remove(e)
        return across


def _circles(caps, tol):
    """The distinct (height, radius) circles the cap edges lie on, edges
    within the tolerance of one another taken as one."""
    if not caps:
        return []
    keys = np.array(list(caps.values()))
    near = (np.abs(keys[:, None, 0] - keys[None, :, 0]) <= tol)         & (np.abs(keys[:, None, 1] - keys[None, :, 1]) <= tol)
    group = -np.ones(len(keys), int)
    for i in range(len(keys)):
        if group[i] >= 0:
            continue
        group[i] = i
        stack = [i]
        while stack:
            j = stack.pop()
            for k in np.nonzero(near[j] & (group < 0))[0]:
                group[k] = i
                stack.append(k)
    return [tuple(keys[group == g].mean(axis=0)) for g in np.unique(group)]


def _two_angles(angles):
    """The two angles round the axis that (angle, slack) pairs gather at,
    or None when there are more or fewer."""
    groups = []
    for a, slack in sorted(angles):
        for g in groups:
            gap = abs((a - g[0] + math.pi) % _TWO_PI - math.pi)
            if gap <= max(slack, g[1]):
                break
        else:
            groups.append((a, slack))
    if len(groups) != 2:
        return None
    return sorted(g[0] for g in groups)


def _arc_between(a0, a1, inside):
    """The arc from a0 to a1, either way round, that holds every angle in
    `inside`, as (start, end) with end > start; None when neither does."""
    first = (inside - a0) % _TWO_PI <= (a1 - a0) % _TWO_PI
    if first.all():
        return a0, a0 + (a1 - a0) % _TWO_PI
    if not first.any():
        return a1, a1 + (a0 - a1) % _TWO_PI
    return None


def _settle(residual, x, scale, steps: int = 20):
    """Levenberg-Marquardt on `residual(x)`, x[3:6] the axis kept a unit
    vector. A step is only taken when it brings the corners closer, so a
    shape that can slide along its axis cannot run off to infinity."""
    n = len(x)
    r = residual(x)
    cost = float(r @ r)
    damping = None
    for _ in range(steps):
        jac = np.empty((len(r), n))
        step = 1e-7 * scale
        for i in range(n):
            dx = np.zeros(n)
            dx[i] = step
            jac[:, i] = (residual(x + dx) - r) / step
        normal = jac.T @ jac
        if damping is None:
            damping = 1e-3 * float(np.mean(np.diag(normal))) + 1e-30
        moved = done = False
        for _try in range(10):
            delta = np.linalg.lstsq(normal + damping * np.eye(n),
                                    -jac.T @ r, rcond=None)[0]
            trial = x + delta
            trial[3:6] /= np.linalg.norm(trial[3:6])
            tr = residual(trial)
            trial_cost = float(tr @ tr)
            if np.isfinite(trial_cost) and trial_cost < cost:
                # a step that hardly helps means it has settled
                done = trial_cost > (1 - 1e-4) * cost
                x, r, cost = trial, tr, trial_cost
                damping /= 3
                moved = True
                break
            damping *= 4
        if not moved or done or np.abs(delta).max() < 1e-10 * scale:
            break
    return x if np.all(np.isfinite(x)) else None


def _settle_cylinder(pts, axis, centre, radius):
    """The corners' distance from the cylinder, made least."""
    def residual(x):
        _h, rho = _axial(pts, x[3:6] / math.sqrt(x[3:6] @ x[3:6]), x[:3])
        return rho - x[6]

    x = _settle(residual, np.concatenate([centre, axis, [radius]]),
                max(radius, 1.0))
    if x is None:
        return None
    return x[3:6], x[:3], float(x[6])


def _settle_torus(pts, axis, centre, major, minor):
    """The corners' distance from the tube, made least."""
    def residual(x):
        h, rho = _axial(pts, x[3:6] / math.sqrt(x[3:6] @ x[3:6]), x[:3])
        return np.hypot(rho - x[6], h) - x[7]

    x = _settle(residual, np.concatenate([centre, axis, [major, minor]]),
                max(major, 1.0))
    if x is None:
        return None
    return x[3:6], x[:3], float(x[6]), float(x[7])


def _settle_cone(pts, axis, centre, r0, k):
    """The corners' distance from the cone, made least: the axis from the
    facets' normals alone is off by enough to tilt its circles."""
    def residual(x):
        h, rho = _axial(pts, x[3:6] / math.sqrt(x[3:6] @ x[3:6]), x[:3])
        return (rho - (x[6] + x[7] * h)) / math.sqrt(1 + x[7] * x[7])

    x = _settle(residual, np.concatenate([centre, axis, [r0, k]]),
                max(abs(r0), 1.0))
    if x is None:
        return None
    return x[3:6], x[:3], float(x[6]), float(x[7])


def _frame(rnd, height):
    from .occ import gp_Ax2, gp_Dir, gp_Pnt
    origin = rnd["centre"] + height * rnd["axis"]
    return gp_Ax2(gp_Pnt(*origin), gp_Dir(*rnd["axis"]), gp_Dir(*rnd["u"]))


def _surface(rnd, corners=None):
    """The round's exact surface; a cone is placed at its wide end, where
    the radius is safely above zero."""
    from OCP.Geom import (Geom_ConicalSurface, Geom_CylindricalSurface,
                          Geom_SphericalSurface, Geom_ToroidalSurface)
    from .occ import gp_Ax3
    kind = rnd["kind"]
    if kind == "roll":
        return _roll_surface(rnd)
    if kind == "extrusion":
        from OCP.Geom import Geom_SurfaceOfLinearExtrusion
        from .occ import gp_Dir
        return Geom_SurfaceOfLinearExtrusion(rnd["profile"],
                                             gp_Dir(*rnd["axis"]))
    if kind == "cylinder":
        return Geom_CylindricalSurface(gp_Ax3(_frame(rnd, 0.0)),
                                       rnd["radius"])
    if kind == "cone":
        if rnd["ends"] is not None:
            heights = rnd["ends"]
        else:
            heights, _rho = _axial(corners, rnd["axis"], rnd["centre"])
        ref = max(heights, key=lambda h: rnd["radius_for"](h, 0))
        return Geom_ConicalSurface(gp_Ax3(_frame(rnd, ref)),
                                   math.atan(rnd["k"]),
                                   max(rnd["radius_for"](ref, 0), 0.0))
    if kind == "sphere":
        return Geom_SphericalSurface(gp_Ax3(_frame(rnd, 0.0)), rnd["radius"])
    return Geom_ToroidalSurface(gp_Ax3(_frame(rnd, 0.0)), rnd["major"],
                                rnd["minor"])


def _roll_surface(rnd):
    """The ball's sweep between the line it touches the wall along and
    the one it leaves the far face along."""
    from OCP.GeomFill import GeomFill_Pipe
    lo, hi = rnd["ends"] if rnd.get("ends") else (
        rnd["level"], rnd["level"] + rnd["radius"])
    far = hi if abs(hi - rnd["level"]) > abs(lo - rnd["level"]) else lo
    path = _profile_at(rnd, rnd["level"], rnd["bend"])
    wall = _profile_at(rnd, rnd["level"])
    face = _profile_at(rnd, far, rnd["bend"])
    pipe = GeomFill_Pipe(path, wall, face, rnd["radius"])
    pipe.Perform(1e-6, False)
    if not pipe.IsDone():
        return None
    return pipe.Surface()


def _round_face(rnd, normals, loops):
    """The exact face, turned the way the facets it replaces faced."""
    from .occ import BRepBuilderAPI_MakeFace
    a0, a1 = rnd["span"] or (0.0, _TWO_PI)
    h0, h1 = rnd["ends"]
    kind = rnd["kind"]
    surf = _surface(rnd)
    if kind == "extrusion":
        a0 = rnd["profile"].FirstParameter()
        a1 = rnd["profile"].LastParameter()
        v0, v1 = h0, h1
    elif kind == "cone":
        angle = math.atan(rnd["k"])
        r0, r1 = rnd["radius_for"](h0, 0), rnd["radius_for"](h1, 0)
        ref, other = (h0, h1) if r0 >= r1 else (h1, h0)
        v0, v1 = sorted((0.0, (other - ref) / math.cos(angle)))
    elif kind == "sphere":
        radius = rnd["radius"]

        def lat(z):
            # a pole a hair short would leave a pinhole there
            if abs(abs(z) - radius) <= rnd["tol"]:
                return math.copysign(math.pi / 2, z)
            return math.asin(max(-1.0, min(1.0, z / radius)))
        v0, v1 = lat(h0), lat(h1)
    else:
        v0, v1 = h0, h1
    made = BRepBuilderAPI_MakeFace(surf, a0, a1, v0, v1, 1e-7)
    if not made.IsDone():
        return None
    face = made.Face()
    point, normal = _face_normal(face, 0.5 * (a0 + a1), 0.5 * (v0 + v1))
    if normal is None:
        return None
    near = min(rnd["faces"], key=lambda f: np.linalg.norm(
        np.mean([p for _o, loop in loops[f] for _e, p in loop], axis=0)
        - point))
    if normal @ normals[near] < 0:
        face.Reverse()
    return face


def _face_normal(face, u, v):
    from .occ import BRepGProp_Face, gp_Pnt, gp_Vec
    prop = BRepGProp_Face(face)
    p, n = gp_Pnt(), gp_Vec()
    prop.Normal(u, v, p, n)
    if n.Magnitude() < 1e-12:
        return None, None
    n.Normalize()
    return np.array([p.X(), p.Y(), p.Z()]), np.array([n.X(), n.Y(), n.Z()])


class _Curves:
    """The exact curves the rebuilt faces are bounded by, each worked out
    once: circles across a round's axis, and where two faces cut."""

    def __init__(self, rounds, faces, region, tolerance):
        self.corners = {}
        self.rounds = rounds
        self.faces = faces
        self.region = region
        self.tol = tolerance
        self._surfaces = {}
        self._meets = {}

    def at(self, p):
        """The corner as all its faces take it."""
        return self.corners.get(_corner_key(p, self.tol), p)

    def moved(self, points):
        """The settled corners among the points, for a face's signature."""
        return tuple(sorted({tuple(np.round(self.corners[k], 9))
                             for k in (_corner_key(p, self.tol)
                                       for p in points)
                             if k in self.corners}))

    def surface(self, r):
        if r not in self._surfaces:
            rnd = self.rounds[r]
            corners = self.region.corners(rnd["faces"])
            if rnd["cuts"]:
                # the seam where the surface's angle wraps round goes
                # opposite the face, so no edge of it has to cross it
                d = corners - rnd["centre"]
                d = d - np.outer(d @ rnd["axis"], rnd["axis"])
                d /= np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
                mean = d.mean(axis=0)
                if np.linalg.norm(mean) > 1e-3:
                    u = -mean / np.linalg.norm(mean)
                    rnd = dict(rnd, u=u, v=np.cross(rnd["axis"], u))
            self._surfaces[r] = _surface(rnd, corners)
        return self._surfaces[r]

    def near(self, r):
        """The round's surface cut down along its length to about where
        its facets are: two endless cylinders or cones take the kernel
        seconds to intersect."""
        from OCP.Geom import Geom_RectangularTrimmedSurface
        from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
        from .occ import gp_Pnt
        surface = self.surface(r)
        rnd = self.rounds[r]
        if rnd["kind"] not in ("cylinder", "cone"):
            return surface
        if ("near", r) not in self._surfaces:
            corners = self.region.corners(rnd["faces"])
            step = max(1, len(corners) // 64)
            vs = []
            for p in corners[::step]:
                proj = GeomAPI_ProjectPointOnSurf(gp_Pnt(*p), surface)
                if proj.NbPoints():
                    vs.append(proj.LowerDistanceParameters()[1])
            near = surface
            if vs:
                lo, hi = min(vs), max(vs)
                margin = 0.5 * (hi - lo) + 10 * self.tol
                try:
                    near = Geom_RectangularTrimmedSurface(
                        surface, lo - margin, hi + margin, False)
                except Exception:                         # noqa: BLE001
                    near = surface
            self._surfaces["near", r] = near
        return self._surfaces["near", r]

    def circle(self, r, h, radius):
        """The round's circle at height h, or an extrusion's profile."""
        from OCP.Geom import Geom_Circle
        rnd = self.rounds[r]
        if rnd["kind"] == "extrusion":
            return _profile_at(rnd, h)
        if rnd["kind"] == "roll":
            return _profile_at(rnd, h, _roll_offset(rnd, h))
        if radius <= 1e-9:
            return None
        return Geom_Circle(_frame(self.rounds[r], h), radius)

    def cut(self, r, other, points):
        """Where round r meets `other`, ("face", i) or ("round", r2): the
        branch of the intersection that runs through `points`; or, when
        the intersection comes in pieces, one per edge between the points,
        None where none fits."""
        from OCP.GeomAPI import GeomAPI_IntSS
        from .occ import BRep_Tool
        kind, i = other
        # both rounds of a cut have to get the same curves
        key = (kind, i, r) if kind == "face" else ("rounds",) + \
            tuple(sorted((r, i)))
        if key not in self._meets:
            if kind == "face":
                s1, s2 = self.near(r), BRep_Tool.Surface_s(self.faces[i])
            else:
                s1, s2 = self.near(key[1]), self.near(key[2])
            found = []
            try:
                meet = GeomAPI_IntSS(s1, s2, 1e-7)
                if meet.IsDone():
                    found = [_untrimmed(meet.Line(k + 1))
                             for k in range(meet.NbLines())]
            except Exception:                             # noqa: BLE001
                found = []
            self._meets[key] = found
        meets = self._meets[key]
        if meets:
            feet = [[_foot(c, p) for p in points] for c in meets]
            offs = np.array([[d for _t, d in row] for row in feet])
            # a curve can pass every point yet run off between them, as
            # round the far loop of a graze
            hugs = np.array([[_hugs(c, row[j][0], row[j + 1][0],
                                    points[j], points[j + 1])
                              for j in range(len(points) - 1)]
                             for c, row in zip(meets, feet)])
            whole = np.where(hugs.all(axis=1), offs.max(axis=1), math.inf)
            if whole.min() <= self.tol:
                return meets[int(whole.argmin())]
        pieces = []
        for j in range(len(points) - 1):
            if meets:
                both = np.where(hugs[:, j], np.maximum(offs[:, j],
                                                       offs[:, j + 1]),
                                math.inf)
                if both.min() <= self.tol:
                    pieces.append(meets[int(both.argmin())])
                    continue
            pieces.append(self._traced(key, points[j], points[j + 1]))
        return pieces if any(c is not None for c in pieces) else None

    def _traced(self, key, a, b):
        """Where the kernel's curve misses, as where two faces meet at a
        graze: the meeting traced along the edge from a to b, points
        settled onto both faces in turn, a curve laid through them."""
        from OCP.GeomAPI import GeomAPI_Interpolate, GeomAPI_ProjectPointOnSurf
        from OCP.TColgp import TColgp_HArray1OfPnt
        from .occ import BRep_Tool, gp_Pnt
        ends = tuple(sorted(tuple(np.round(np.asarray(p) / self.tol)
                                  .astype(int)) for p in (a, b)))
        if (key, ends) in self._meets:
            return self._meets[key, ends]
        kind, i, j = key
        if kind == "face":
            surfaces = (self.surface(j), BRep_Tool.Surface_s(self.faces[i]))
        else:
            surfaces = (self.surface(i), self.surface(j))
        if tuple(np.round(np.asarray(a) / self.tol).astype(int)) != ends[0]:
            a, b = b, a
        out = []
        for t in np.linspace(0.0, 1.0, 5):
            p = (1 - t) * np.asarray(a) + t * np.asarray(b)
            gap = math.inf
            for _ in range(30):
                feet = []
                for surface in surfaces:
                    proj = GeomAPI_ProjectPointOnSurf(gp_Pnt(*p), surface)
                    if not proj.NbPoints():
                        break
                    q = proj.NearestPoint()
                    feet.append(np.array([q.X(), q.Y(), q.Z()]))
                    p = feet[-1]
                if len(feet) < 2:
                    break
                gap = float(np.linalg.norm(feet[1] - feet[0]))
                if gap <= 1e-7:
                    break
            if len(feet) == 2:
                # near a graze the steps get short: halfway will do
                p = 0.5 * (feet[0] + feet[1])
            if gap > 0.2 * self.tol or \
                    np.linalg.norm(p - ((1 - t) * a + t * b)) > 0.25 * \
                    max(np.linalg.norm(b - a), self.tol):
                self._meets[key, ends] = None
                return None
            out.append(p)
        # the mesh's corners on such a line sit up to the tolerance off it
        if np.linalg.norm(out[0] - a) > 2 * self.tol or \
                np.linalg.norm(out[-1] - b) > 2 * self.tol:
            self._meets[key, ends] = None
            return None
        arr = TColgp_HArray1OfPnt(1, len(out))
        for k, q in enumerate(out):
            arr.SetValue(k + 1, gp_Pnt(*q))
        curve = None
        try:
            fit = GeomAPI_Interpolate(arr, False, 1e-9)
            fit.Perform()
            if fit.IsDone():
                curve = fit.Curve()
        except Exception:                                 # noqa: BLE001
            curve = None
        self._meets[key, ends] = curve
        return curve


def _untrimmed(curve):
    """A circle or ellipse whole: the kernel hands back a piece of one,
    which the edges of a face may run past."""
    from OCP.Geom import Geom_TrimmedCurve
    if isinstance(curve, Geom_TrimmedCurve):
        basis = curve.BasisCurve()
        if basis.IsPeriodic():
            return basis
    return curve


def _hugs(curve, ta, tb, a, b):
    """Whether the curve from parameter ta to tb runs about as long as the
    straight edge from a to b it stands for."""
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.GeomAdaptor import GeomAdaptor_Curve
    if ta is None or tb is None:
        return False
    chord = float(np.linalg.norm(np.asarray(b) - np.asarray(a)))
    lo, hi = min(ta, tb), max(ta, tb)
    try:
        if curve.IsPeriodic():
            period = curve.Period()
            turn = (hi - lo) % period
            if turn > 0.5 * period:
                lo, turn = hi, period - turn
            hi = lo + turn
        if hi - lo <= 1e-12:
            return chord <= 1e-6
        size = GCPnts_AbscissaPoint.Length_s(GeomAdaptor_Curve(curve, lo,
                                                               hi))
    except Exception:                                     # noqa: BLE001
        return False
    return size <= 1.5 * chord + 1e-6


def _foot(curve, point):
    """(parameter, distance) of the point's foot on the curve."""
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
    from .occ import gp_Pnt
    p = gp_Pnt(*point)
    proj = GeomAPI_ProjectPointOnCurve(p, curve)
    best = (None, math.inf)
    if proj.NbPoints():
        best = (proj.LowerDistanceParameter(), proj.LowerDistance())
    if not curve.IsPeriodic():
        # off the end of a bounded curve the foot is its end
        for t in (curve.FirstParameter(), curve.LastParameter()):
            if abs(t) < 1e6:
                try:
                    d = curve.Value(t).Distance(p)
                except Exception:                         # noqa: BLE001
                    continue
                if d < best[1]:
                    best = (t, d)
    return best


def _corner(curves, point):
    """One vertex where runs on these curves meet, halfway between the
    corner's spots on each and wide enough to hold them all."""
    from .occ import BRep_Builder, BRepBuilderAPI_MakeVertex, gp_Pnt
    spots = []
    for curve in curves:
        t, _d = _foot(curve, point)
        if t is None:
            return None
        q = curve.Value(t)
        spots.append(np.array([q.X(), q.Y(), q.Z()]))
    mid = np.mean(spots, axis=0)
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*mid)).Vertex()
    wide = max(float(np.linalg.norm(s - mid)) for s in spots)
    BRep_Builder().UpdateVertex(vertex, max(2 * wide, 1e-7))
    return vertex


def _curve_edge(curve, first, inner, last, start=None, end=None,
                span=None):
    """The piece of `curve` from `first` to `last` that passes `inner`,
    ending on the vertices `start` and `end` where given; the whole curve
    when it closes and first is last. None when that piece runs far longer
    than `span`, the polygon it stands for."""
    from .occ import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeVertex,
                      TopoDS)
    a, _da = _foot(curve, first)
    b, _db = _foot(curve, last)
    m, _dm = _foot(curve, inner)
    if a is None or b is None or m is None:
        return None
    if curve.IsPeriodic():
        period = curve.Period()
        turn = (b - a) % period
        if turn <= 1e-12 * period:
            turn = period
        if (m - a) % period <= turn:
            lo, hi, back = a, a + turn, False
        else:
            lo, hi, back = b, b + (a - b) % period, True
    elif abs(b - a) <= 1e-9 and curve.IsClosed():
        lo, hi, back = curve.FirstParameter(), curve.LastParameter(), False
    elif not (min(a, b) <= m <= max(a, b)) and curve.IsClosed():
        # a closed curve that is not periodic: where an end lies on its
        # join, the piece through `inner` starts at the join's other side
        f, l = curve.FirstParameter(), curve.LastParameter()
        swap = {f: l, l: f}
        for flip_a, flip_b in ((True, False), (False, True), (True, True)):
            na = swap.get(a, a) if flip_a else a
            nb = swap.get(b, b) if flip_b else b
            if (na, nb) != (a, b) and min(na, nb) <= m <= max(na, nb):
                a, b = na, nb
                break
        else:
            return None
        lo, hi, back = (a, b, False) if a <= b else (b, a, True)
    elif a <= b:
        lo, hi, back = a, b, False
    else:
        lo, hi, back = b, a, True
    if hi - lo <= 1e-12:
        return None
    if span is not None:
        from OCP.GCPnts import GCPnts_AbscissaPoint
        from OCP.GeomAdaptor import GeomAdaptor_Curve
        # a hyperbola cut almost through a cone's tip is two near lines:
        # both ends fit it, but on either arm, with the vertex between
        if GCPnts_AbscissaPoint.Length_s(
                GeomAdaptor_Curve(curve, lo, hi)) > 1.5 * span + 1e-6:
            return None

    def at(vertex, t):
        if vertex is not None:
            return vertex
        return BRepBuilderAPI_MakeVertex(curve.Value(t)).Vertex()

    if curve.Value(lo).Distance(curve.Value(hi)) <= 1e-9:
        # all the way round: one corner at both ends
        start = end = at(start if start is not None else end, lo)
    if back:
        made = BRepBuilderAPI_MakeEdge(curve, at(end, lo), at(start, hi),
                                       lo, hi)
    else:
        made = BRepBuilderAPI_MakeEdge(curve, at(start, lo), at(end, hi),
                                       lo, hi)
    if not made.IsDone():
        return None
    edge = made.Edge()
    return TopoDS.Edge_s(edge.Reversed()) if back else edge


def _span(pts):
    return float(np.linalg.norm(np.diff(np.asarray(pts), axis=0),
                                axis=1).sum())


def _runs(keys, same):
    """The loop's edges cut into runs of one key, as lists of indices,
    starting where a run begins so no run wraps past the end."""
    n = len(keys)
    start = next((i for i in range(n) if not same(keys[i], keys[i - 1])), 0)
    pieces, i = [], 0
    while i < n:
        j = (start + i) % n
        run = [j]
        if keys[j] is not None:
            while i + len(run) < n and \
                    same(keys[(start + i + len(run)) % n], keys[j]):
                run.append((start + i + len(run)) % n)
        pieces.append(run)
        i += len(run)
    return pieces


def _wire_of(pts, keys, curve_of, same=None, lines=None):
    """A closed wire round the loop `pts`: each run of edges with a key
    along the curve `curve_of` gives it, or along the pieces of curve it
    gives edge by edge; the rest straight, as the mesh had it."""
    from .occ import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeVertex,
                      BRepBuilderAPI_MakeWire, TopExp, gp_Pnt)
    same = same or (lambda a, b: a == b)
    n = len(pts)
    edges = []
    if keys[0] is not None and all(same(k, keys[0]) for k in keys):
        got = curve_of(keys[0], pts + [pts[0]])
        if got is not None and not isinstance(got, list):
            edge = _curve_edge(got, pts[0], 0.5 * (pts[0] + pts[1 % n]),
                               pts[0], span=_span(pts + [pts[0]]))
            if edge is not None:
                edges.append(edge)
    if not edges:
        runs = _runs(keys, same)
        if len(runs) == 1 and n > 1:
            # an open curve cannot close the loop alone: two halves, split
            # where the face across splits its side of the loop too
            i0 = min(range(n), key=lambda k: tuple(np.round(
                np.asarray(pts[k]) * 1e6).astype(np.int64)))
            i1 = max(range(n), key=lambda k: float(np.linalg.norm(
                np.asarray(pts[k]) - np.asarray(pts[i0]))))
            half = (i1 - i0) % n
            runs = [[(i0 + k) % n for k in range(half)],
                    [(i1 + k) % n for k in range(n - half)]]
        # segments: (first edge index, edge count, curve or None)
        segments = []
        for run in runs:
            got = None
            if keys[run[0]] is not None:
                got = curve_of(keys[run[0]], [pts[k] for k in run]
                               + [pts[(run[-1] + 1) % n]])
            if got is None:
                segments += [(k, 1, None) for k in run]
            elif isinstance(got, list):
                for k, curve in zip(run, got):
                    if curve is not None and segments and \
                            segments[-1][2] is curve and \
                            segments[-1][1] + 1 < n and \
                            (segments[-1][0] + segments[-1][1]) % n == k:
                        first, count, _c = segments[-1]
                        segments[-1] = (first, count + 1, curve)
                    else:
                        segments.append((k, 1, curve))
            else:
                segments.append((run[0], len(run), got))
        # where a curve runs into a straight edge between two flat faces,
        # the corner is where it meets the line those two meet along: the
        # mesh's corner there is only as close as the CAD traced it, and
        # the face across has to find the same one
        pts = [np.asarray(p, float) for p in pts]
        straight = {seg[0] for seg in segments if seg[2] is None}
        for first, count, curve in segments if lines else ():
            if curve is None:
                continue
            end = (first + count) % n
            for k, edge in ((first, (first - 1) % n), (end, end)):
                if edge in straight and lines[edge] is not None:
                    met = _meeting(curve, lines[edge], pts[k])
                    if met is not None:
                        pts[k] = met
        # two curves in a row share one corner between them
        shared = {}
        for s, seg in enumerate(segments):
            before = segments[s - 1]
            if seg[2] is not None and before[2] is not None and \
                    len(segments) > 1:
                shared[seg[0]] = _corner([before[2], seg[2]], pts[seg[0]])
        # curves first: the lines meet them at their exact ends
        corner, made = {}, {}
        for first, count, curve in segments:
            if curve is None:
                continue
            end = (first + count) % n
            edge = _curve_edge(curve, pts[first],
                               0.5 * (pts[first] + pts[(first + 1) % n]),
                               pts[end], shared.get(first), shared.get(end),
                               _span([pts[(first + k) % n]
                                      for k in range(count + 1)]))
            if edge is not None:
                made[first] = [edge]
            elif count > 1:
                # the run whole may not resolve on the curve, as where it
                # comes back near itself: then edge by edge
                made[first] = []
                start = shared.get(first)
                for k in range(count):
                    a, b = (first + k) % n, (first + k + 1) % n
                    piece = _curve_edge(curve, pts[a], 0.5 * (pts[a] + pts[b]),
                                        pts[b], start,
                                        shared.get(end) if k == count - 1
                                        else None, _span([pts[a], pts[b]]))
                    if piece is None:
                        return None
                    made[first].append(piece)
                    start = TopExp.LastVertex_s(piece, True)
            else:
                return None
            corner[first] = TopExp.FirstVertex_s(made[first][0], True)
            corner[end] = TopExp.LastVertex_s(made[first][-1], True)
        for first, count, curve in segments:
            if first in made:
                edges.extend(made[first])
                continue
            a, b = first, (first + 1) % n
            for k in (a, b):
                if k not in corner:
                    corner[k] = BRepBuilderAPI_MakeVertex(
                        gp_Pnt(*pts[k])).Vertex()
            edges.append(BRepBuilderAPI_MakeEdge(corner[a],
                                                 corner[b]).Edge())
    mk = BRepBuilderAPI_MakeWire()
    for e in edges:
        mk.Add(e)
        if not mk.IsDone():
            return None
    return mk.Wire()


def _meeting(curve, line, near):
    """The point of the curve nearest the line, where that is near `near`:
    where the curve crosses the line, or touches it running tangent, which
    the kernel's extrema miss."""
    from .occ import gp_Pnt, gp_Vec
    t, gap = _foot(curve, near)
    if t is None or gap > 0.01:
        return None
    p, d = gp_Pnt(), gp_Vec()
    curve.D1(t, p, d)
    if d.Magnitude() < 1e-12:
        return None
    lin = line.Lin()
    o = lin.Location()
    o = np.array([o.X(), o.Y(), o.Z()])
    u = lin.Direction()
    u = np.array([u.X(), u.Y(), u.Z()])
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    reach = 0.02 / d.Magnitude()
    best = t
    for _ in range(3):
        ts = np.clip(np.linspace(best - reach, best + reach, 41), lo, hi)
        q = np.array([[c.X(), c.Y(), c.Z()] for c in map(curve.Value, ts)])
        w = q - o
        off = np.linalg.norm(w - np.outer(w @ u, u), axis=1)
        best = float(ts[int(off.argmin())])
        reach /= 10
    q = curve.Value(best)
    q = np.array([q.X(), q.Y(), q.Z()])
    w = q - o
    if np.linalg.norm(w - (w @ u) * u) > 1e-3 or \
            np.linalg.norm(q - near) > 0.01:
        return None
    return q


def _flat_meeting(surface, other):
    """The line two planes meet along, or None when they are parallel."""
    from OCP.GeomAPI import GeomAPI_IntSS
    try:
        meet = GeomAPI_IntSS(surface, other, 1e-7)
        if meet.IsDone() and meet.NbLines():
            return meet.Line(1)
    except Exception:                                     # noqa: BLE001
        pass
    return None


def _meeting_corners(faces, loops, rounds, owner, curves, tolerance):
    """{corner key: the point} for each corner where a fillet rolled along
    a wall meets two more faces: the mesh's corner there is only as close
    as the CAD traced it, so it is settled onto all of them, and every face
    takes the same one."""
    from .occ import BRep_Tool
    at = {}
    for i, face_loops in enumerate(loops):
        who = ("round", owner[i]) if i in owner else ("face", i)
        for _o, loop in face_loops:
            for _e, p in loop:
                spot = at.setdefault(_corner_key(p, tolerance), [p, set()])
                spot[1].add(who)
    out = {}
    for key, (p, who) in at.items():
        if len(who) < 3 or not any(
                w[0] == "round" and rounds[w[1]]["kind"] == "roll"
                for w in who):
            continue
        try:
            surfaces = [curves.surface(w[1]) if w[0] == "round"
                        else BRep_Tool.Surface_s(faces[w[1]]) for w in who]
        except Exception:                                 # noqa: BLE001
            continue
        q = _settled(p, surfaces)
        if q is None:
            q = _crossing_in_plane(p, who, rounds, faces, curves)
        if q is not None and np.linalg.norm(q - p) <= 10 * tolerance:
            out[key] = q
    return out


def _crossing_in_plane(p, who, rounds, faces, curves):
    """Where the rounds at a corner all run tangent into a flat face, the
    surfaces barely say where the corner is, but the lines they touch the
    face along cross there."""
    from OCP.Geom import Geom_Line
    from .occ import gp_Dir, gp_Pnt
    flats = [w[1] for w in who if w[0] == "face"]
    if len(flats) != 1:
        return None
    normal = _plane_normal(faces[flats[0]])
    if normal is None:
        return None
    lines = []
    for w in who:
        if w[0] != "round":
            continue
        rnd = rounds[w[1]]
        axis = rnd["axis"]
        if rnd["kind"] in ("roll", "extrusion") and \
                abs(float(normal @ axis)) >= 1 - 1e-6:
            lines.append(curves.circle(w[1], float(p @ axis), 0.0))
        elif rnd["kind"] == "cylinder" and abs(float(normal @ axis)) <= 1e-6:
            d = p - rnd["centre"]
            foot = rnd["centre"] + (d @ axis) * axis
            side = normal if normal @ d > 0 else -normal
            lines.append(Geom_Line(gp_Pnt(*(foot + rnd["radius"] * side)),
                                   gp_Dir(*axis)))
    if len(lines) != 2 or any(c is None for c in lines):
        return None
    a = _meeting(lines[0], lines[1], p) if isinstance(lines[1], Geom_Line) \
        else _meeting(lines[1], lines[0], p) if isinstance(
            lines[0], Geom_Line) else None
    return a


def _corner_key(p, tolerance):
    return tuple(np.round(np.asarray(p) / tolerance).astype(int))


def _settled(p, surfaces, steps=60):
    """The point on all the surfaces near p, found by stepping onto each in
    turn; None when they do not meet there."""
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from .occ import gp_Pnt
    p = np.asarray(p, float)
    for _ in range(steps):
        start = p
        for surface in surfaces:
            proj = GeomAPI_ProjectPointOnSurf(gp_Pnt(*p), surface)
            if not proj.NbPoints():
                return None
            q = proj.NearestPoint()
            p = np.array([q.X(), q.Y(), q.Z()])
        if np.linalg.norm(p - start) <= 1e-9:
            break
    for surface in surfaces:
        proj = GeomAPI_ProjectPointOnSurf(gp_Pnt(*p), surface)
        if not proj.NbPoints() or proj.LowerDistance() > 1e-6:
            return None
    return p


def _rebuilt_plane(face, normal, loops, border, curve_of, plane_of=None):
    """A flat face again, with each run of its polygon along a round
    face's border put back as the arc, circle or cut it stood for."""
    from OCP.ShapeFix import ShapeFix_Face
    from .occ import BRepBuilderAPI_MakeFace, BRep_Tool

    wires = []
    for outer, loop in loops:
        lines = []
        for e, _p in loop:
            other = plane_of(e) if plane_of else None
            lines.append(None if other is None else _flat_meeting(
                BRep_Tool.Surface_s(face), other))
        wire = _wire_of([p for _e, p in loop],
                        [border.get(e) for e, _p in loop], curve_of,
                        lines=lines)
        if wire is None:
            return None
        wires.append((outer, wire))
    surface = BRep_Tool.Surface_s(face)
    outer = [w for o, w in wires if o]
    if len(outer) != 1:
        return None
    made = BRepBuilderAPI_MakeFace(surface, outer[0], True)
    for o, w in wires:
        if not o:
            made.Add(w)
    if not made.IsDone():
        return None
    _flat_pcurves(made.Face())
    fix = ShapeFix_Face(made.Face())
    fix.FixOrientation()
    fix.Perform()
    new = fix.Face()
    if _normal_of(new) @ normal < 0:
        new.Reverse()
    return new


def _flat_pcurves(face):
    """Each edge's curve laid into the plane as it is: projecting a long
    thin hyperbola instead can make a wire that crosses itself."""
    from OCP.GeomAPI import GeomAPI
    from . import occ
    from .occ import BRep_Builder, BRep_Tool, BRepAdaptor_Surface
    plane = BRepAdaptor_Surface(face).Plane()
    builder = BRep_Builder()
    emap = occ.map_shapes(face, occ.EDGE)
    for i in range(emap.Extent()):
        edge = occ.to_edge(emap.FindKey(i + 1))
        curve = BRep_Tool.Curve_s(edge, 0.0, 0.0)
        if curve is None:
            continue
        builder.UpdateEdge(edge, GeomAPI.To2d_s(curve, plane), face,
                           BRep_Tool.Tolerance_s(edge))


def _normal_of(face):
    from .occ import TopAbs_Orientation
    n = _plane_normal(face)
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        n = -n
    return n


def _boundary_loops(edges, ends, tolerance):
    """The edges chained end to end into closed loops of corner points,
    [(edge indices, points)], or None when they do not close."""
    at = {}

    def key(p):
        return tuple(np.round(np.asarray(p) / tolerance).astype(int))

    for e in edges:
        for p in ends[e]:
            at.setdefault(key(p), []).append(e)
    left = set(edges)
    loops = []
    while left:
        first = min(left)
        left.discard(first)
        chain, pts = [first], [np.asarray(ends[first][0])]
        here = np.asarray(ends[first][1])
        while key(here) != key(pts[0]):
            nxt = [e for e in at.get(key(here), ()) if e in left]
            if not nxt:
                return None
            e = nxt[0]
            left.discard(e)
            a, b = (np.asarray(p) for p in ends[e])
            pts.append(here)
            chain.append(e)
            here = b if key(a) == key(here) else a
        loops.append((chain, pts))
    return loops


def _roll_ring(rnd, point):
    """The roll's cross-section through the point: the circle the ball's
    edge draws there."""
    from OCP.Geom import Geom_Circle
    from .occ import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
    axis = rnd["axis"]
    t, _d = _foot(rnd["profile"], point - (point @ axis) * axis)
    if t is None:
        return None
    p, tangent = gp_Pnt(), gp_Vec()
    rnd["profile"].D1(t, p, tangent)
    tangent = np.array([tangent.X(), tangent.Y(), tangent.Z()])
    size = float(np.linalg.norm(tangent))
    if size < 1e-12:
        return None
    tangent /= size
    side = np.cross(tangent, axis)
    centre = np.array([p.X(), p.Y(), p.Z()]) + rnd["bend"] * side \
        + rnd["level"] * axis
    return Geom_Circle(gp_Ax2(gp_Pnt(*centre), gp_Dir(*tangent),
                              gp_Dir(*side)), rnd["radius"])


def _wired_round_face(r, rnd, curves, region, owner):
    """A round face cut across by other faces, built from its border:
    circles across the axis, sides along it, and the cuts."""
    from OCP.Geom import Geom_Circle, Geom_Line
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from .occ import (BRepBuilderAPI_MakeFace, BRepGProp_Face, TopoDS,
                      gp_Ax2, gp_Dir, gp_Pnt, gp_Vec)
    def side_key(ro, e):
        o = curves.rounds[ro]
        c, a = o["centre"], o["axis"]
        if o["kind"] == "extrusion":
            p = region.ends[e][0]
            p = p - (p @ a) * a
            return ("line", ro) + tuple(np.round(p / o["tol"]).astype(int))
        if o["kind"] == "roll":
            t, _d = _foot(o["profile"], region.ends[e][0]
                          - (region.ends[e][0] @ a) * a)
            return ("ring", ro, round(t / max(o["tol"], 1e-9)))
        p = max(region.ends[e], key=lambda q: np.linalg.norm(
            (q - c) - ((q - c) @ a) * a))
        d = (p - c) - ((p - c) @ a) * a
        return ("side", ro, math.atan2(float(d @ o["v"]), float(d @ o["u"])))

    keys = {}
    for e, (h, radius) in rnd["caps"].items():
        keys[e] = ("cap", r, h, radius)
    for e in rnd["sides"]:
        keys[e] = side_key(r, e)
    for e, f in rnd["cuts"].items():
        if f not in owner:
            keys[e] = ("cut", ("face", f))
            continue
        other = curves.rounds[owner[f]]
        # tangent to the round across, the edge is that round's own
        if e in other["caps"]:
            keys[e] = ("cap", owner[f]) + tuple(other["caps"][e])
        elif e in other["sides"]:
            keys[e] = side_key(owner[f], e)
        else:
            keys[e] = ("cut", ("round", owner[f]))
    loops = _boundary_loops(list(keys), region.ends, rnd["tol"])
    if not loops:
        return None
    loops = [(chain, [curves.at(p) for p in pts]) for chain, pts in loops]

    def same(a, b):
        if a is None or b is None or a[0] != b[0]:
            return False
        if a[0] == "side":
            return a[1] == b[1] and \
                abs((a[2] - b[2] + math.pi) % _TWO_PI - math.pi) < 1e-3
        return a == b

    def curve_of(key, pts):
        kind = key[0]
        if kind == "cap":
            return curves.circle(*key[1:])
        if kind == "cut":
            return curves.cut(r, key[1], pts)
        if kind == "ring":
            return _roll_ring(curves.rounds[key[1]], pts[0])
        if kind == "line":
            d = pts[-1] - pts[0]
            if np.linalg.norm(d) < 1e-12:
                return None
            return Geom_Line(gp_Pnt(*pts[0]), gp_Dir(*d))
        # a side: along a cylinder or cone straight, round a torus or
        # sphere a meridian
        o = curves.rounds[key[1]]
        a, b = pts[0], pts[-1]
        if o["kind"] in ("cylinder", "cone"):
            d = b - a
            if np.linalg.norm(d) < 1e-12:
                return None
            return Geom_Line(gp_Pnt(*a), gp_Dir(*d))
        out = math.cos(key[2]) * o["u"] + math.sin(key[2]) * o["v"]
        if o["kind"] == "sphere":
            middle, radius = o["centre"], o["radius"]
        else:
            middle, radius = o["centre"] + o["major"] * out, o["minor"]
        return Geom_Circle(gp_Ax2(gp_Pnt(*middle),
                                  gp_Dir(*np.cross(o["axis"], out)),
                                  gp_Dir(*out)), radius)

    wires = []
    for chain, pts in loops:
        wire = _wire_of(pts, [keys[e] for e in chain], curve_of, same)
        if wire is None:
            return None
        wires.append(wire)
    surface = curves.surface(r)
    face = None
    # on a surface that wraps round, which way a wire has to run is not
    # always found: the way that checks out is the one
    for turn in (False, True):
        use = [TopoDS.Wire_s(w.Reversed()) for w in wires] if turn \
            else wires
        made = BRepBuilderAPI_MakeFace(surface, use[0], True)
        for w in use[1:]:
            made.Add(w)
        if not made.IsDone():
            continue
        fix = ShapeFix_Face(made.Face())
        fix.FixOrientation()
        fix.Perform()
        if not BRepCheck_Analyzer(fix.Face()).IsValid():
            # edges running tangent into a corner read as crossing there
            _widen_cusps(fix.Face(), rnd["tol"])
        if BRepCheck_Analyzer(fix.Face()).IsValid():
            face = fix.Face()
            break
    if face is None:
        return None
    # turned the way the facets faced, measured at one of them
    f = rnd["faces"][0]
    p = region.centroid(f)
    proj = GeomAPI_ProjectPointOnSurf(gp_Pnt(*p), surface)
    if not proj.NbPoints():
        return None
    u, v = proj.LowerDistanceParameters()
    prop = BRepGProp_Face(face)
    q, n = gp_Pnt(), gp_Vec()
    prop.Normal(u, v, q, n)
    if n.Magnitude() < 1e-12:
        return None
    if np.array([n.X(), n.Y(), n.Z()]) @ region.normals[f] < 0:
        face.Reverse()
    return face
