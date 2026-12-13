"""Block instances that share their definition's geometry.

An instance is its definition's shape moved into place by an OCCT location,
which keeps the geometry itself shared: three chairs are one chair in
memory, in the file and in the time it takes to mesh. Only a placement a
location can hold is shared, a rotation and a move. A scaled or mirrored
instance stays a copy of its own, as every instance used to be.
"""

from __future__ import annotations

import threading

import numpy as np

_DOWNCAST = None


def _downcasts() -> dict:
    from . import occ
    return {occ.VERTEX: occ.to_vertex, occ.EDGE: occ.to_edge,
            occ.WIRE: occ.to_wire, occ.FACE: occ.to_face,
            occ.SHELL: occ.to_shell, occ.SOLID: occ.to_solid,
            occ.COMPOUND: occ.to_compound}


def shareable(shape) -> bool:
    """Whether `shape` is plain kernel geometry a location can place.

    Text, hatches, dimensions and the like are compounds with a meaning of
    their own on top, which a location would not carry along."""
    return (shape is not None and type(shape).__module__.startswith("OCP")
            and not shape.IsNull())


def rigid(matrix) -> bool:
    """Whether a 4x4 matrix only turns and moves."""
    m = np.asarray(matrix, float)
    if m.shape != (4, 4) or not np.allclose(m[3], (0, 0, 0, 1), atol=1e-12):
        return False
    a = m[:3, :3]
    return (np.allclose(a @ a.T, np.eye(3), atol=1e-9)
            and np.linalg.det(a) > 0)


def _trsf(matrix):
    from OCP.gp import gp_Trsf
    m = np.asarray(matrix, float)
    trsf = gp_Trsf()
    trsf.SetValues(m[0, 0], m[0, 1], m[0, 2], m[0, 3],
                   m[1, 0], m[1, 1], m[1, 2], m[1, 3],
                   m[2, 0], m[2, 1], m[2, 2], m[2, 3])
    return trsf


# The geometry definitions share out, by kernel identity: what moves it
# keeps sharing it (geometry._apply_trsf asks), so a moved or turned chair
# is still one of the three. Each entry holds its geometry, so the address
# its identity hashes cannot be freed and handed to an unrelated shape.
_SHARED: dict = {}


def place(base, matrix):
    """`base` moved by `matrix`, sharing its geometry, or None when the
    matrix is more than a location can hold or `base` is not plain
    geometry."""
    if not shareable(base) or not rigid(matrix):
        return None
    _SHARED[_identity(base)] = base
    return moved(base, _trsf(matrix))


def _identity(shape) -> int:
    """The kernel geometry under `shape`, wherever it is placed.

    Hashed through a shape rather than through TShape() itself: that hands
    back a fresh Python wrapper each time, whose hash is its address, and
    a freed one's address is soon handed to the next."""
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.TopLoc import TopLoc_Location
    return hash(shape.Located(TopLoc_Location())
                .Oriented(TopAbs_Orientation.TopAbs_FORWARD))


_LOCATION = None


def moved(shape, trsf, location=None):
    """`shape` moved by the rigid `trsf`, its geometry shared. A caller
    moving thousands by one `trsf` hands its `location()` along."""
    out = shape.Moved(location if location is not None else location_of(trsf))
    global _DOWNCAST
    if _DOWNCAST is None:
        _DOWNCAST = _downcasts()
    cast = _DOWNCAST.get(out.ShapeType())
    return cast(out) if cast is not None else out


def location_of(trsf):
    """The TopLoc_Location placing by the rigid `trsf`."""
    global _LOCATION
    if _LOCATION is None:
        # imported once: through PySide's import hook, a fifth of a move
        from OCP.TopLoc import TopLoc_Location
        _LOCATION = TopLoc_Location
    return _LOCATION(trsf)


def is_shared(shape) -> bool:
    """Whether `shape` places geometry a block definition shares out."""
    return (bool(_SHARED) and shareable(shape)
            and _identity(shape) in _SHARED)


def keeps_sharing(trsf) -> bool:
    """Whether a location can hold `trsf`: a turn and a move, no more."""
    return abs(trsf.ScaleFactor() - 1.0) < 1e-12 and not trsf.IsNegative()


def matrix_of(shape, base) -> np.ndarray | None:
    """Where `shape` places `base`, as a 4x4 matrix, or None when it is not
    `base` placed at all but geometry of its own."""
    if not shareable(shape) or not shareable(base) or not shape.IsPartner(base):
        return None
    loc = shape.Location().Multiplied(base.Location().Inverted())
    trsf = loc.Transformation()
    m = np.eye(4)
    for r in range(3):
        for c in range(4):
            m[r, c] = trsf.Value(r + 1, c + 1)
    return m


def flat(matrix) -> list[float]:
    """The top three rows of a placement, as a file keeps it."""
    return [float(v) for v in np.asarray(matrix, float)[:3].ravel()]


def unflat(values) -> np.ndarray:
    m = np.eye(4)
    m[:3] = np.asarray(values, float).reshape(3, 4)
    return m


def rescaled(matrix, factor: float) -> np.ndarray:
    """The same placement in a drawing `factor` times the size: the turn
    stays, the move scales with everything else."""
    m = np.array(matrix, float)
    m[:3, 3] *= factor
    return m


# -------------------------------------------------------------- meshing

# Mesh arrays that describe the topology, which a placement leaves alone
_KEPT = ("triangles", "edge_of_segment", "face_of_triangle", "curvature",
         "has_curvature")


def uniform_scale(matrix) -> float | None:
    """The factor a 4x4 matrix that turns, moves and scales evenly scales
    by, or None for any other matrix."""
    m = np.asarray(matrix, float)
    if m.shape != (4, 4) or not np.allclose(m[3], (0, 0, 0, 1), atol=1e-12):
        return None
    a = m[:3, :3]
    det = float(np.linalg.det(a))
    if det <= 0:
        return None
    k = det ** (1.0 / 3.0)
    if not np.allclose(a @ a.T, k * k * np.eye(3), rtol=0.0,
                       atol=1e-9 * k * k):
        return None
    return k


def placed_mesh(mesh, matrix):
    """`mesh` moved by the `matrix`, which turns, moves and may scale
    evenly: the definition's mesh made once and handed to every instance
    of it. Its fineness scales with it, as meshing the scaled shape would
    choose it."""
    from .tessellate import DisplayMesh
    m = np.asarray(matrix, float)
    rot, move = m[:3, :3], m[:3, 3]
    if np.allclose(rot, np.eye(3), rtol=0.0, atol=1e-12):
        return mesh.shifted(move)
    k = uniform_scale(m) or 1.0

    def world(local):
        pts = np.asarray(mesh.to_world(local), np.float64)
        return pts.reshape(-1, 3) @ rot.T + move

    out = DisplayMesh()
    out.place(
        vertices=world(mesh.local) if len(mesh.local) else None,
        edge_segments=(world(mesh.local_edges).reshape(-1, 2, 3)
                       if len(mesh.local_edges) else None),
        iso_segments=(world(mesh.local_isos).reshape(-1, 2, 3)
                      if len(mesh.local_isos) else None),
        points=world(mesh.local_points) if len(mesh.local_points) else None)
    if len(mesh.normals):
        out.normals = (np.asarray(mesh.normals, np.float64) @ rot.T / k
                       ).astype(np.float32)
    for name in _KEPT:
        setattr(out, name, getattr(mesh, name))
    if k != 1.0 and mesh.has_curvature:
        out.curvature = (np.asarray(mesh.curvature) / k).astype(np.float32)
    return out


class DefinitionMeshes:
    """Each definition shape's mesh, made the first time an instance asks.

    Keyed on the shape itself rather than on the block and its index: a
    definition edited or replaced is a different shape and is meshed
    afresh, with nothing to forget to clear."""

    def __init__(self):
        self._meshes: dict = {}
        self._guard = threading.Lock()
        self._locks: dict = {}
        self._derived: dict = {}

    def derived(self, base, key, make):
        """`make()`, worked out once for `base` and `key`."""
        held = self._derived.get((id(base), key))
        if held is not None and held[0] is base:
            return held[1]
        value = make()
        self._derived[(id(base), key)] = (base, value)
        return value

    def get(self, base):
        held = self._meshes.get(id(base))
        if held is not None and held[0] is base:
            return held[1]
        return None

    def put(self, base, mesh):
        self._meshes[id(base)] = (base, mesh)

    def of(self, base, tessellate):
        mesh = self.get(base)
        if mesh is not None:
            return mesh
        with self._guard:
            lock = self._locks.setdefault(id(base), threading.Lock())
        with lock:
            mesh = self.get(base)
            if mesh is None:
                mesh = tessellate(base)
                self.put(base, mesh)
        return mesh

    def forget_all_but(self, bases):
        keep = {id(b) for b in bases}
        self._meshes = {k: v for k, v in self._meshes.items() if k in keep}
        self._locks = {k: v for k, v in self._locks.items() if k in keep}
        self._derived = {k: v for k, v in self._derived.items()
                         if k[0] in keep}
