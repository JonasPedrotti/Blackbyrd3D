"""Faceted cylinders, cones, spheres and tori of a converted mesh made exact.

A mesh turned into a Brep and merged keeps every round hole, countersink,
dome and fillet as a ring of narrow flat facets. Facets whose neighbours
turn only a little are grown into regions, and a region is tried whole as:

- cylinders, when all its normals lie square to one axis. Across the axis
  the facets are then a chain, an extrusion's profile, and the runs along
  it whose corners lie on one circle are its cylinders;
- a cone, when its normals all make one angle with an axis and its corners'
  distance from the axis grows evenly along it;
- a sphere, when its corners all lie at one distance from a centre;
- a torus, when every facet's normal meets one axis and its corners lie on
  a circle swept round it.

Where a fillet runs tangent into its neighbours, one region holds several
of them; it is then taken apart from small seeds of facets, each grown for
as long as the facets fit the shape the seed did.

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
# seeds tried per conversion, so a scan with no round shapes stays quick
SEED_BUDGET = 2000
_SQUARE = math.sin(math.radians(1.0))
_TWO_PI = 2 * math.pi


def rebuild_round_faces(shape, tolerance: float):
    """`shape` (planar faces, straight edges) with its faceted round faces
    made exact, as a new shell, or None when none was found or the rebuild
    failed."""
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

    region = _Region(normals, loops, ends, edge_faces, tolerance)
    rounds = []
    for members in groups.values():
        if len(members) >= MIN_FACES:
            rounds.extend(region.rounds_in(members))
    rounds = _rebuildable(rounds, normals, edge_faces)
    if not rounds:
        return None

    caps = {}
    taken = set()
    for r, rnd in enumerate(rounds):
        taken.update(rnd["faces"])
        for e, (h, radius) in rnd["caps"].items():
            caps.setdefault(e, (r, h, radius))

    from .occ import BRepBuilderAPI_Sewing
    sew = BRepBuilderAPI_Sewing(tolerance)
    for i, f in enumerate(faces):
        if i in taken:
            continue
        if any(e in caps for _outer, loop in loops[i] for e, _p in loop):
            made = _rebuilt_plane(f, normals[i], loops[i], caps, rounds)
            if made is None:
                return None
            sew.Add(made)
        else:
            sew.Add(f)
    for rnd in rounds:
        made = _round_face(rnd, normals, loops)
        if made is None:
            return None
        sew.Add(made)
    sew.Perform()
    sewn = sew.SewedShape()
    if sewn is None or sewn.IsNull():
        return None
    if sewn.ShapeType() == occ.FACE:
        # a ball is one face, which sewing hands back on its own
        from .occ import BRep_Builder, TopoDS_Shell
        shell = TopoDS_Shell()
        builder = BRep_Builder()
        builder.MakeShell(shell)
        builder.Add(shell, sewn)
        shell.Closed(True)
        return shell
    if sewn.ShapeType() != occ.SHELL:
        return None
    return occ.to_shell(sewn)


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
                    if e not in other["caps"] and e not in other["sides"]:
                        ok = False
                    elif not is_cap and rnd["kind"] in ("torus", "sphere") \
                            and e not in other["caps"]:
                        ok = False
                elif is_cap:
                    if abs(float(normals[f] @ rnd["axis"])) < 1 - 1e-6:
                        ok = False
                elif rnd["kind"] in ("torus", "sphere"):
                    ok = False
                if not ok:
                    break
            keep.append(ok)
        if all(keep):
            return rounds
        rounds = [rnd for rnd, ok in zip(rounds, keep) if ok]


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
    rho = np.linalg.norm(d - h[:, None] * axis, axis=1)
    return h, rho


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


class _Region:
    """What the faces hold, and the tests a region of them is put to."""

    def __init__(self, normals, loops, ends, edge_faces, tolerance):
        self.normals = normals
        self.loops = loops
        self.ends = ends
        self.edge_faces = edge_faces
        self.tol = tolerance
        self.budget = SEED_BUDGET
        self._corners = {}
        self._centroids = {}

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
        return shape is not None and \
            float(shape["off"](self.corners(faces)).max()) <= self.tol

    def rounds_in(self, members):
        ns = self.normals[members]
        axis = _smallest(ns.T @ ns)
        if np.abs(ns @ axis).max() <= _SQUARE:
            found = self.cylinders_in(members, axis)
            if found:
                return found
        for fit in (self.cone, self.sphere, self.torus):
            shape = fit(members)
            if self.fits(shape, members):
                found = self.bounded(members, shape)
                return [found] if found else []
        return self.taken_apart(members)

    # -- a region of several shapes, from seeds

    def taken_apart(self, members):
        inside = set(members)
        area = {f: self._area(f) for f in members}
        left = set(members)
        tried = set()
        out = []
        for f in sorted(members, key=area.get):
            if f not in left or f in tried or self.budget <= 0:
                continue
            tried.add(f)
            self.budget -= 1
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
            found = self.bounded(grown, shape)
            # near a tangent seam a neighbour's facets can lie within the
            # tolerance too and fray the border: peel them off and retry
            for _ in range(4):
                if found is not None or shape["kind"] == "sphere":
                    break
                frayed = self._frayed(grown, shape)
                if not frayed or len(frayed) * 2 > len(grown):
                    break
                grown = [f for f in grown if f not in frayed]
                found = self.bounded(grown, shape)
            if found is not None:
                out.append(found)
                left -= set(grown)
        return out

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
        while queue:
            g = queue.pop()
            for n in self.neighbours(g):
                if n in allowed and n not in have \
                        and self.fits(shape, [n]):
                    have.add(n)
                    grown.append(n)
                    queue.append(n)
        return grown

    # -- cylinders

    def cylinder(self, faces):
        ns = self.normals[faces]
        axis = _smallest(ns.T @ ns)
        if np.abs(ns @ axis).max() > _SQUARE:
            return None
        u, v = _across(axis)
        c = self.corners(faces)
        fit = _circle(np.stack([c @ u, c @ v], 1), self.tol)
        if fit is None:
            return None
        cx, cy, radius, _dev = fit
        return _cylinder(axis, cx * u + cy * v, radius)

    def cylinders_in(self, members, axis):
        """Across the axis the faces are a chain; runs along it whose
        corners lie on one circle are cylinders, the rest stays flat."""
        chain, cyclic = self.chain(members)
        if chain is None:
            return []
        u, v = _across(axis)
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
        if sv[-1] > 0.05 * sv[-2]:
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
        if major <= minor + self.tol or minor <= self.tol:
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
        caps, sides = {}, []
        for e in self.boundary(part):
            ends = self.ends[e]
            h, rho = _axial(ends, axis, centre)
            if abs(h[0] - h[1]) <= tol:
                level = 0.5 * float(h[0] + h[1])
                radius = shape["radius_for"](level, float(rho.mean()), tol)
                if np.abs(rho - radius).max() > tol:
                    return None
                caps[e] = (level, radius)
                continue
            # a side runs along the surface at one angle round the axis
            a, b = ends
            ra = a - centre - ((a - centre) @ axis) * axis
            off = np.cross(axis, ra / max(np.linalg.norm(ra), 1e-12))
            if abs(float((b - centre) @ off)) > tol:
                return None
            sides.append(e)
        circles = _circles(caps, tol)
        for e, (h, r) in caps.items():
            caps[e] = min(circles, key=lambda c: abs(c[0] - h) + abs(c[1] - r))
        mids = np.array([self.centroid(f) for f in part])
        mh, mrho = _axial(mids, axis, centre)
        heights = sorted({c[0] for c in circles})
        if kind == "cylinder":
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
        if sides:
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
                      "tol": tol})
        return found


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
        moved = False
        for _try in range(10):
            delta = np.linalg.lstsq(normal + damping * np.eye(n),
                                    -jac.T @ r, rcond=None)[0]
            trial = x + delta
            trial[3:6] /= np.linalg.norm(trial[3:6])
            tr = residual(trial)
            trial_cost = float(tr @ tr)
            if np.isfinite(trial_cost) and trial_cost < cost:
                x, r, cost = trial, tr, trial_cost
                damping /= 3
                moved = True
                break
            damping *= 4
        if not moved or np.abs(delta).max() < 1e-10 * scale:
            break
    return x if np.all(np.isfinite(x)) else None


def _settle_torus(pts, axis, centre, major, minor):
    """The corners' distance from the tube, made least."""
    def residual(x):
        h, rho = _axial(pts, x[3:6] / np.linalg.norm(x[3:6]), x[:3])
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
        h, rho = _axial(pts, x[3:6] / np.linalg.norm(x[3:6]), x[:3])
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


def _round_face(rnd, normals, loops):
    """The exact face, turned the way the facets it replaces faced."""
    from OCP.Geom import (Geom_ConicalSurface, Geom_CylindricalSurface,
                          Geom_SphericalSurface, Geom_ToroidalSurface)
    from .occ import BRepBuilderAPI_MakeFace, gp_Ax3
    a0, a1 = rnd["span"] or (0.0, _TWO_PI)
    h0, h1 = rnd["ends"]
    kind = rnd["kind"]
    if kind == "cylinder":
        surf = Geom_CylindricalSurface(gp_Ax3(_frame(rnd, 0.0)),
                                       rnd["radius"])
        v0, v1 = h0, h1
    elif kind == "cone":
        # placed at the wide end, where the radius is safely above zero
        r0, r1 = rnd["radius_for"](h0, 0), rnd["radius_for"](h1, 0)
        ref, other = (h0, h1) if r0 >= r1 else (h1, h0)
        angle = math.atan(rnd["k"])
        surf = Geom_ConicalSurface(gp_Ax3(_frame(rnd, ref)), angle,
                                   max(rnd["radius_for"](ref, 0), 0.0))
        v0, v1 = sorted((0.0, (other - ref) / math.cos(angle)))
    elif kind == "sphere":
        radius = rnd["radius"]
        surf = Geom_SphericalSurface(gp_Ax3(_frame(rnd, 0.0)), radius)

        def lat(z):
            # a pole a hair short would leave a pinhole there
            if abs(abs(z) - radius) <= rnd["tol"]:
                return math.copysign(math.pi / 2, z)
            return math.asin(max(-1.0, min(1.0, z / radius)))
        v0, v1 = lat(h0), lat(h1)
    else:
        surf = Geom_ToroidalSurface(gp_Ax3(_frame(rnd, 0.0)), rnd["major"],
                                    rnd["minor"])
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


def _rebuilt_plane(face, normal, loops, caps, rounds):
    """A flat face again, with each run of its polygon along a round
    face's cap put back as the arc, or circle, it stood for."""
    from OCP.ShapeFix import ShapeFix_Face
    from .occ import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                      BRepBuilderAPI_MakeVertex, BRepBuilderAPI_MakeWire,
                      BRep_Tool, TopExp, gp_Circ, gp_Pnt)

    def circle(key):
        r, h, radius = key
        return gp_Circ(_frame(rounds[r], h), radius) if radius > 1e-9 \
            else None

    wires = []
    for outer, loop in loops:
        n = len(loop)
        pts = [p for _e, p in loop]
        keys = [caps.get(e) for e, _p in loop]
        edges = []
        if all(k is not None and k == keys[0] for k in keys):
            circ = circle(keys[0])
            if circ is None:
                return None
            edges.append(BRepBuilderAPI_MakeEdge(circ).Edge())
        else:
            # start where a run begins, so no run wraps past the end
            start = next((i for i in range(n)
                          if keys[i] != keys[i - 1]), 0)
            pieces, i = [], 0
            while i < n:
                j = (start + i) % n
                run = [j]
                if keys[j] is not None:
                    while i + len(run) < n \
                            and keys[(start + i + len(run)) % n] == keys[j]:
                        run.append((start + i + len(run)) % n)
                pieces.append(run)
                i += len(run)
            # arcs first: the lines meet them at their exact ends
            corner = {}
            arcs = {}
            for run in pieces:
                if keys[run[0]] is None:
                    continue
                circ = circle(keys[run[0]])
                if circ is None:
                    return None
                arc = _arc(circ, pts[run[0]], pts[(run[0] + 1) % n],
                           pts[(run[-1] + 1) % n])
                arcs[run[0]] = arc
                corner[run[0]] = TopExp.FirstVertex_s(arc, True)
                corner[(run[-1] + 1) % n] = TopExp.LastVertex_s(arc, True)
            for run in pieces:
                if run[0] in arcs:
                    edges.append(arcs[run[0]])
                    continue
                a, b = run[0], (run[0] + 1) % n
                for k in (a, b):
                    if k not in corner:
                        corner[k] = BRepBuilderAPI_MakeVertex(
                            gp_Pnt(*pts[k])).Vertex()
                edges.append(BRepBuilderAPI_MakeEdge(
                    corner[a], corner[b]).Edge())
        mk = BRepBuilderAPI_MakeWire()
        for e in edges:
            mk.Add(e)
            if not mk.IsDone():
                return None
        wires.append((outer, mk.Wire()))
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
    fix = ShapeFix_Face(made.Face())
    fix.FixOrientation()
    fix.Perform()
    new = fix.Face()
    if _normal_of(new) @ normal < 0:
        new.Reverse()
    return new


def _normal_of(face):
    from .occ import TopAbs_Orientation
    n = _plane_normal(face)
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        n = -n
    return n


def _arc(circ, first, second, last):
    """The arc of `circ` from `first` to `last` the way `second` lies."""
    from OCP.ElCLib import ElCLib
    from .occ import BRepBuilderAPI_MakeEdge, TopoDS, gp_Pnt
    a = ElCLib.Parameter_s(circ, gp_Pnt(*first))
    b = ElCLib.Parameter_s(circ, gp_Pnt(*last))
    m = ElCLib.Parameter_s(circ, gp_Pnt(*second))
    turn = (b - a) % _TWO_PI
    if (m - a) % _TWO_PI <= turn:
        return BRepBuilderAPI_MakeEdge(circ, a, a + turn).Edge()
    back = (a - b) % _TWO_PI
    return TopoDS.Edge_s(
        BRepBuilderAPI_MakeEdge(circ, b, b + back).Edge().Reversed())
