"""Shape tessellation: TopoDS_Shape -> numpy arrays for the GL viewport."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field, replace

import numpy as np
from OCP.GeomAbs import GeomAbs_CurveType

from ..utils.math3d import ANCHOR_NEAR, offsets_from, origin_between
from . import occ, geometry
from .occ import (
    BRepMesh_IncrementalMesh, TopExp_Explorer, TopLoc_Location,
    GCPnts_TangentialDeflection, TopAbs_Orientation,
)
from .spatial import MIN_PRIMITIVES, build_index

_UNINDEXED = object()

_LOCALS = ("local", "local_edges", "local_isos", "local_points")


def _extent(*arrays) -> tuple:
    """(lo, hi) over every point in `arrays`, without joining them."""
    lows, highs = [], []
    for a in arrays:
        if len(a):
            flat = a.reshape(-1, 3)
            lows.append(np.asarray(flat.min(axis=0), np.float64))
            highs.append(np.asarray(flat.max(axis=0), np.float64))
    if not lows:
        return None, None
    return np.min(lows, axis=0), np.max(highs, axis=0)

# Serial numbers for display meshes; see DisplayMesh.uid. next() on a count
# is a single bytecode, so the tessellation workers can share one.
_uids = itertools.count(1)


@dataclass
class DisplayMesh:
    """GPU-ready geometry for one scene object.

    Coordinates are kept as float32 offsets from `origin`, the point this
    mesh sits at. Four bytes hold a offset of a few hundred units to a
    fraction of a micron, so a survey mesh is drawn as exactly as one at
    home and costs no more memory than it: a million vertices are 12MB
    either way, where keeping doubles for the far one made it 24.

    The arrays a caller sees, `vertices` and the rest, are the world's own
    coordinates, worked out on the way out. Anything asking for them by
    the frame or by the click asks `local` and `origin` instead and does
    its arithmetic there, where the numbers are small: the viewport
    uploads offsets and folds the origin into the matrix, and a pick
    moves the ray rather than the mesh.
    """
    origin: np.ndarray = field(
        default_factory=lambda: np.zeros(3), compare=False)
    local: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 3), np.float32))
    normals: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 3), np.float32))
    triangles: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 3), np.uint32))
    # edge polylines flattened to GL_LINES segment pairs: (K, 2, 3)
    local_edges: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 2, 3), np.float32))
    # isoparametric curves on curved faces (display only, not pickable)
    local_isos: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 2, 3), np.float32))
    # signed mean curvature per vertex (for curvature analysis display)
    curvature: np.ndarray = field(
        default_factory=lambda: np.zeros(0, np.float32))
    # sub-object topology maps: segment -> edge index, triangle -> face index
    edge_of_segment: np.ndarray = field(
        default_factory=lambda: np.zeros(0, np.int32))
    face_of_triangle: np.ndarray = field(
        default_factory=lambda: np.zeros(0, np.int32))
    # free-standing point objects (vertex shapes): (N, 3)
    local_points: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 3), np.float32))
    # A point cloud (core/pointcloud.py) shows as vertices with no faces:
    # the same bounds, culling and box-picking as everything else, and a
    # points draw of its own. cloud_colors is (N, 3) uint8 or None;
    # cloud_levels the cumulative point counts per LOD level, or None.
    is_cloud: bool = False
    cloud_colors: object = field(default=None, repr=False, compare=False)
    cloud_levels: tuple | None = field(default=None, repr=False,
                                       compare=False)

    has_curvature: bool = False
    # A serial number for this mesh, for caches that have to answer "is this
    # still the mesh I was given?" after the mesh in question may be gone.
    # id() cannot answer that: it is an address, and a freed one is handed
    # straight back out — a new mesh lands on a dead one's address 49 times
    # out of 50 — so a cache keyed on it goes on serving what it built from
    # geometry that no longer exists. Never reused, and out of the equality
    # comparison, since two meshes of the same geometry are still equal.
    uid: int = field(default_factory=lambda: next(_uids),
                     repr=False, compare=False)
    # Set on a shifted() copy: the uid of the mesh whose arrays it shares,
    # so the card's copy of them can be shared too.
    data_uid: int = field(default=0, repr=False, compare=False)
    # how far turned() has stretched this one way against another since it
    # was meshed: a curve's chords grow coarser with it
    stretched: float = field(default=1.0, repr=False, compare=False)
    _far: bool = field(default=False, repr=False, compare=False)
    _bounds: tuple | None = field(default=None, repr=False, compare=False)
    # spatial indexes for picking, built on first click and kept: None means
    # "not looked at yet", _UNINDEXED means "looked at, not worth indexing"
    _tri_index: object = field(default=None, repr=False, compare=False)
    _seg_index: object = field(default=None, repr=False, compare=False)

    # -- the world's coordinates, and this mesh's own ---------------------

    def to_world(self, local) -> np.ndarray:
        """Offsets from this mesh's origin, as world coordinates."""
        if not self.far:
            return np.asarray(local)
        return np.asarray(local, np.float64) + self.origin

    def place(self, *, vertices=None, edge_segments=None, iso_segments=None,
              points=None) -> None:
        """Store world coordinates, deciding once where the mesh sits.

        The origin is chosen from everything the mesh holds, what it is
        given here and what it was given before, so faces at home and a
        stray point far out share one origin rather than the faces being
        measured from where the point is.
        """
        given = {name: np.asarray(pts) for name, pts in (
            ("local", vertices), ("local_edges", edge_segments),
            ("local_isos", iso_segments), ("local_points", points))
            if pts is not None}
        if not self.far:
            held = {name: getattr(self, name) for name in _LOCALS
                    if name not in given and len(getattr(self, name))}
            found = origin_between(*_extent(
                *given.values(), *held.values()))
            if found is not None:
                self.origin = found
                self._far = True
                given.update(held)
                self._bounds = self._tri_index = self._seg_index = None
        for name, pts in given.items():
            setattr(self, name, self._offsets(pts))

    def _offsets(self, pts) -> np.ndarray:
        if not len(pts) or not self.far:
            return np.ascontiguousarray(pts, np.float32)
        flat = offsets_from(pts.reshape(-1, 3), self.origin)
        return flat.reshape(pts.shape)

    @property
    def far(self) -> bool:
        """Whether this mesh keeps its coordinates relative to an origin."""
        return self._far

    @property
    def vertices(self) -> np.ndarray:
        return self.to_world(self.local)

    @vertices.setter
    def vertices(self, points):
        self.place(vertices=points)

    @property
    def edge_segments(self) -> np.ndarray:
        return self.to_world(self.local_edges)

    @edge_segments.setter
    def edge_segments(self, points):
        self.place(edge_segments=points)

    @property
    def iso_segments(self) -> np.ndarray:
        return self.to_world(self.local_isos)

    @iso_segments.setter
    def iso_segments(self, points):
        self.place(iso_segments=points)

    @property
    def points(self) -> np.ndarray:
        return self.to_world(self.local_points)

    @points.setter
    def points(self, points):
        self.place(points=points)

    @property
    def has_faces(self) -> bool:
        return len(self.triangles) > 0

    def triangle_index(self):
        """Spatial index over the triangles, or None to test them all.

        Built lazily: a mesh only pays for this if it is ever picked in,
        and most objects in a drawing never are. In the mesh's own
        coordinates, like everything else about picking: a ray is three
        numbers and a mesh is millions, so the ray is the one that moves.
        """
        if self._tri_index is None:
            self._tri_index = (build_index(self.local[self.triangles])
                               or _UNINDEXED)
        return None if self._tri_index is _UNINDEXED else self._tri_index

    def segment_index(self):
        """Spatial index over the edge segments, in the mesh's own
        coordinates; see triangle_index."""
        if self._seg_index is None:
            self._seg_index = build_index(self.local_edges) or _UNINDEXED
        return None if self._seg_index is _UNINDEXED else self._seg_index

    def drawn_edges(self) -> np.ndarray:
        """The edge segments to draw: for faces, no finer than the faces
        are meshed (see thinned_edges)."""
        if (not self.has_faces or len(self.local_edges) < 2
                or getattr(self, "edges_drawn", False)):
            return self.local_edges
        box = self.bounds()
        if box is None:
            return self.local_edges
        return thinned_edges(self.local_edges, self.edge_of_segment,
                             deflection_for_box(box))

    def bounds(self) -> tuple | None:
        """Cached (min_xyz, max_xyz) over vertices, edge and point data.

        Reduced source by source rather than over one concatenation of them
        all: concatenating copies every vertex in the mesh to read six
        numbers off it, and on a scanned survey the vertices are the file.
        Read off the offsets and moved out to the world at the end, so a
        far mesh is not built in doubles just to be measured.
        """
        if self._bounds is None:
            los, his = [], []
            for p in (self.local, self.local_edges.reshape(-1, 3),
                      self.local_points):
                if len(p):
                    los.append(p.min(axis=0))
                    his.append(p.max(axis=0))
            if not los:
                return None
            self._bounds = (np.min(los, axis=0) + self.origin,
                            np.max(his, axis=0) + self.origin)
        return self._bounds

    def emptied(self) -> "DisplayMesh":
        """A mesh that says where this one is and how far it reaches, and
        holds nothing."""
        out = DisplayMesh()
        out.origin, out._far, out._bounds = (self.origin, self._far,
                                             self.bounds())
        return out

    def shifted(self, move) -> "DisplayMesh":
        """This mesh moved by `move`, sharing its arrays and its picking
        indexes: only the origin is new, so nothing is measured, indexed
        or copied again."""
        move = np.asarray(move, np.float64)
        # an index below the size worth one is no index, and asking for it
        # still gathers every primitive: only a big mesh is indexed here
        if len(self.triangles) >= MIN_PRIMITIVES:
            self.triangle_index()
        if len(self.local_edges) >= MIN_PRIMITIVES:
            self.segment_index()
        bounds = self.bounds()
        # replace() without __init__: a plan of sixteen thousand curves is
        # moved a mesh at a time
        out = object.__new__(DisplayMesh)
        out.__dict__.update(self.__dict__)
        out.origin = np.asarray(self.origin, np.float64) + move
        out._far = True
        out.uid = next(_uids)
        out.data_uid = self.data_uid or self.uid
        out._bounds = (None if bounds is None
                       else (bounds[0] + move, bounds[1] + move))
        # which mesh this is and how far it went, so whatever was built from
        # the old one can be carried over (the viewport's batches)
        out.moved_from = (self.uid, tuple(move.tolist()))
        return out


    def turned(self, matrix, stretch=1.0) -> "DisplayMesh":
        """This mesh put through the 4x4 `matrix`, a turn, a scale, a
        mirror or a stretch: its coordinates mapped once, rather than the
        shape meshed again, which rotating a plan of sixteen thousand curves
        did. `stretch` is the matrix's `stretch_of`."""
        m = np.asarray(matrix, np.float64)
        rot, move = m[:3, :3], m[:3, 3]
        out = object.__new__(DisplayMesh)
        out.__dict__.update(self.__dict__)
        out.__dict__.pop("moved_from", None)
        out.uid = next(_uids)
        out.data_uid = 0
        out._bounds = out._tri_index = out._seg_index = None
        out.stretched = self.stretched * stretch
        if self.far:
            out.origin = rot @ np.asarray(self.origin, np.float64) + move
        for name in _LOCALS:
            pts = getattr(self, name)
            if len(pts):
                flat = pts.reshape(-1, 3).astype(np.float64) @ rot.T
                if not self.far:
                    flat += move
                    if np.abs(flat).max() > ANCHOR_NEAR:
                        return self._turned_far(out, rot, move)
                setattr(out, name, np.ascontiguousarray(
                    flat.reshape(pts.shape), np.float32))
        self._face_turned(out, rot)
        return out

    def _turned_far(self, out, rot, move) -> "DisplayMesh":
        """turned() taking a mesh from near home to far out, where it needs
        an origin of its own to keep its digits."""
        for name in _LOCALS:
            setattr(out, name, np.zeros((0, *getattr(self, name).shape[1:]),
                                        np.float32))
        out.place(**{given: (pts.reshape(-1, 3).astype(np.float64) @ rot.T
                             + move).reshape(pts.shape)
                     for given, pts in (
                         ("vertices", self.local),
                         ("edge_segments", self.local_edges),
                         ("iso_segments", self.local_isos),
                         ("points", self.local_points))})
        self._face_turned(out, rot)
        return out

    def _face_turned(self, out, rot):
        """Give `out` this mesh's normals and triangles put through `rot`:
        a mirror turns the triangles' winding round."""
        if len(self.normals):
            across = np.linalg.inv(rot)
            normals = self.normals @ across
            size = np.linalg.norm(normals, axis=1, keepdims=True)
            out.normals = np.ascontiguousarray(
                normals / np.where(size > 0, size, 1.0), np.float32)
        if len(self.triangles) and np.linalg.det(rot) < 0:
            out.triangles = np.ascontiguousarray(self.triangles[:, ::-1])


# A curve's mesh is carried through a stretch up to this much, all told.
MAX_STRETCH = 4.0


def stretch_of(linear) -> float:
    """How much more the 3x3 `linear` scales one way than another."""
    sizes = np.linalg.svd(linear,
                          compute_uv=False)
    return float(sizes[0] / max(sizes[2], 1e-300))


# Raise whenever a shape is meshed differently, here or in a text, hatch,
# dimension or level of its own, so meshes a file carries from before are
# made afresh rather than shown as they were. A new release alone keeps them.
MESH_CACHE_VERSION = 5

_STORED = ("local", "normals", "triangles", "local_edges", "local_isos",
           "edge_of_segment", "face_of_triangle", "local_points")


def mesh_cache_key() -> str:
    """What a stored mesh must have been made by to be used as it is."""
    return str(MESH_CACHE_VERSION)


def mesh_cache_fits(key) -> bool:
    """Whether meshes stored under `key` are drawn as this release draws
    them. Files up to 0.17.0 wrote "release/version"; the release is no
    reason to mesh a drawing again."""
    return str(key or "").rsplit("/", 1)[-1] == mesh_cache_key()


def mesh_to_arrays(mesh: DisplayMesh) -> dict:
    """A mesh as plain arrays, to store or to send to another process."""
    arrays = {name: getattr(mesh, name) for name in _STORED}
    arrays["origin"] = np.asarray(mesh.origin, np.float64)
    arrays["far"] = np.array(mesh.far)
    # measured where the mesh is made, often a worker: the first box pick
    # of a forty thousand object file spent a second measuring them all
    bounds = mesh.bounds()
    if bounds is not None:
        arrays["bounds"] = np.array(bounds, np.float64)
    if mesh.has_curvature:
        arrays["curvature"] = mesh.curvature
    return arrays


def mesh_from_arrays(stored) -> DisplayMesh:
    names = stored.files if hasattr(stored, "files") else stored.keys()
    arrays = {name: stored[name] for name in _STORED}
    curvature = (stored["curvature"] if "curvature" in names
                 else np.zeros(len(arrays["local"]), np.float32))
    mesh = DisplayMesh(origin=stored["origin"], curvature=curvature,
                       has_curvature="curvature" in names,
                       _far=bool(stored["far"]), **arrays)
    if "bounds" in names:
        lo, hi = np.array(stored["bounds"], np.float64)
        mesh._bounds = (lo, hi)
    return mesh


def mesh_to_bytes(mesh: DisplayMesh) -> bytes:
    return npz_bytes(mesh_to_arrays(mesh))


# What each stored array is made of past its first axis, so many meshes
# go into one array per name, end to end.
_PACKED = {"local": ("<f4", (3,)), "normals": ("<f4", (3,)),
           "triangles": ("<u4", (3,)), "local_edges": ("<f4", (2, 3)),
           "local_isos": ("<f4", (2, 3)), "edge_of_segment": ("<i4", ()),
           "face_of_triangle": ("<i4", ()), "local_points": ("<f4", (3,)),
           "curvature": ("<f4", ())}


_PLANES = "_planes"


def _to_planes(values: np.ndarray) -> np.ndarray:
    """Each value as its step from the one before, all first bytes, then
    all second ones: the same numbers, a third to a half smaller once
    deflated. Whole numbers wrap round, so nothing is rounded."""
    width = int(np.prod(values.shape[1:], dtype=int))
    steps = values.reshape(len(values), width).view("<i4").copy()
    steps[1:] -= steps[:-1].copy()
    return steps.reshape(-1, 1).view(np.uint8).T.ravel()


def _from_planes(planes: np.ndarray, dtype: str, tail: tuple) -> np.ndarray:
    steps = np.ascontiguousarray(planes.reshape(4, -1).T).view("<i4")
    steps = steps.reshape(-1, int(np.prod(tail, dtype=int)))
    np.cumsum(steps, axis=0, dtype="<i4", out=steps)
    return steps.view(dtype).reshape(-1, *tail)


def pack_meshes(meshes: list) -> bytes:
    """Many meshes as one npz: each array end to end, with how long every
    mesh's part is. Sixteen thousand npz of their own were a third of a
    floor plan's file and three seconds of opening it."""
    n = len(meshes)
    lengths = np.zeros((n, len(_PACKED)), np.int64)
    parts = {name: [] for name in _PACKED}
    origin = np.zeros((n, 3), np.float64)
    far = np.zeros(n, bool)
    bounds = np.zeros((n, 2, 3), np.float64)
    has_bounds = np.zeros(n, bool)
    has_curvature = np.zeros(n, bool)
    for i, mesh in enumerate(meshes):
        for j, (name, (dtype, tail)) in enumerate(_PACKED.items()):
            if name == "curvature" and not mesh.has_curvature:
                arr = np.zeros(0, dtype)      # zeros, made again on reading
            else:
                arr = np.asarray(getattr(mesh, name), dtype).reshape(-1, *tail)
            parts[name].append(arr)
            lengths[i, j] = len(arr)
        origin[i] = mesh.origin
        far[i] = mesh.far
        box = mesh.bounds()
        if box is not None:
            bounds[i] = box
            has_bounds[i] = True
        has_curvature[i] = mesh.has_curvature
    arrays = {name + _PLANES: _to_planes(
                  np.concatenate(parts[name]) if parts[name]
                  else np.zeros((0, *tail), dtype))
              for name, (dtype, tail) in _PACKED.items()}
    arrays.update(lengths=lengths, origin=origin, far=far, bounds=bounds,
                  has_bounds=has_bounds, has_curvature=has_curvature)
    return npz_bytes(arrays)


def unpack_meshes(data: bytes) -> list:
    """The meshes `pack_meshes` put together, each array a view of one
    buffer read once."""
    arrays = npz_arrays(data)
    if arrays is None:
        import io
        with np.load(io.BytesIO(data), allow_pickle=False) as stored:
            arrays = {name: stored[name] for name in stored.files}
    for name, (dtype, tail) in _PACKED.items():
        if name + _PLANES in arrays:        # files up to 0.23.0 have none
            arrays[name] = _from_planes(arrays[name + _PLANES], dtype, tail)
    lengths = arrays["lengths"]
    ends = np.cumsum(lengths, axis=0)
    starts = ends - lengths
    names = list(_PACKED)
    meshes = []
    for i in range(len(lengths)):
        own = {name: arrays[name][starts[i, j]:ends[i, j]]
               for j, name in enumerate(names)}
        if not arrays["has_curvature"][i]:
            own["curvature"] = np.zeros(len(own["local"]), np.float32)
        mesh = DisplayMesh(origin=arrays["origin"][i],
                           has_curvature=bool(arrays["has_curvature"][i]),
                           _far=bool(arrays["far"][i]), **own)
        if arrays["has_bounds"][i]:
            lo, hi = arrays["bounds"][i]
            mesh._bounds = (lo, hi)
        meshes.append(mesh)
    return meshes


def npz_bytes(arrays: dict) -> bytes:
    """What `np.savez` writes for `arrays`, an uncompressed zip of .npy
    files, put together directly: through zipfile and numpy's header code
    it took half a millisecond a mesh, and a save of forty thousand
    objects spent twenty seconds on it."""
    import struct
    import zlib
    parts, central = [], []
    offset = 0
    for key, value in arrays.items():
        # not ascontiguousarray, which makes a single value a 1-array
        arr = np.asarray(value)
        if not arr.flags.c_contiguous:
            arr = arr.copy(order="C")
        header = ("{'descr': %r, 'fortran_order': False, 'shape': %r, }"
                  % (arr.dtype.str, arr.shape))
        # magic, version 1.0, the header's length, then the header padded
        # with spaces so the data starts on a multiple of 64, and a newline
        pad = -(10 + len(header) + 1) % 64
        header = (header + " " * pad + "\n").encode("latin1")
        body = (b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header))
                + header + arr.tobytes())
        name = (key + ".npy").encode("utf-8")
        crc = zlib.crc32(body)
        local = struct.pack("<4s5H3L2H", b"PK\x03\x04", 20, 0, 0, 0, 0x21,
                            crc, len(body), len(body), len(name), 0)
        parts += [local, name, body]
        central.append(struct.pack(
            "<4s6H3L5H2L", b"PK\x01\x02", 20, 20, 0, 0, 0, 0x21, crc,
            len(body), len(body), len(name), 0, 0, 0, 0, 0o600 << 16,
            offset) + name)
        offset += len(local) + len(name) + len(body)
    directory = b"".join(central)
    end = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, len(central),
                      len(central), len(directory), offset, 0)
    return b"".join(parts) + directory + end

def mesh_from_bytes(data: bytes) -> DisplayMesh:
    arrays = npz_arrays(data)
    if arrays is not None:
        return mesh_from_arrays(arrays)
    import io
    with np.load(io.BytesIO(data), allow_pickle=False) as stored:
        return mesh_from_arrays(stored)


_NPY_HEADER = None


def npz_arrays(data: bytes) -> dict | None:
    """The arrays of an uncompressed npz as `npz_bytes` writes it, read
    straight off the bytes, or None for anything else (np.load reads that).

    np.load opens a zip and parses each header with ast: eighteen seconds
    of opening a floor plan of sixteen thousand objects went there."""
    import re
    import struct
    global _NPY_HEADER
    if _NPY_HEADER is None:
        _NPY_HEADER = re.compile(
            rb"'descr':\s*'([^']+)',\s*'fortran_order':\s*(True|False),"
            rb"\s*'shape':\s*\(([^)]*)\)")
    buf = bytearray(data)
    out = {}
    pos = 0
    while buf[pos:pos + 4] == b"PK\x03\x04":
        (_, _, flags, method, _, _, _, size, _, nlen, xlen) = \
            struct.unpack_from("<4s5H3L2H", buf, pos)
        if method != 0 or flags & 0x08 or size == 0xFFFFFFFF:
            return None
        name = bytes(buf[pos + 30:pos + 30 + nlen]).decode("utf-8")
        start = pos + 30 + nlen + xlen
        pos = start + size
        if not name.endswith(".npy") or buf[start:start + 6] != b"\x93NUMPY":
            return None
        if buf[start + 6] == 1:
            hlen, hstart = struct.unpack_from("<H", buf, start + 8)[0], 10
        else:
            hlen, hstart = struct.unpack_from("<I", buf, start + 8)[0], 12
        head = _NPY_HEADER.search(bytes(buf[start + hstart:
                                            start + hstart + hlen]))
        if head is None or head.group(2) == b"True":
            return None
        dtype = np.dtype(head.group(1).decode("latin1"))
        if dtype.hasobject:
            return None
        shape = tuple(int(n) for n in head.group(3).split(b",") if n.strip())
        count = int(np.prod(shape)) if shape else 1
        out[name[:-4]] = np.frombuffer(
            buf, dtype, count, start + hstart + hlen).reshape(shape)
    return out if out else None


def thinned_edges(segments, edge_ids, min_len: float) -> np.ndarray:
    """`segments` (n, 2, 3) with the points of each run of joined ones of
    one edge kept only where its length since the run began passes another
    `min_len`: a curved edge is sampled by angle, so a bolt hole of four
    millimetres had as many segments as a flange, and drawing a robot's
    edges was most of every frame. The ends of every run stay."""
    segments = np.asarray(segments)
    n = len(segments)
    if n < 2 or min_len <= 0:
        return segments
    a = segments[:, 0].astype(np.float64)
    b = segments[:, 1].astype(np.float64)
    ids = np.asarray(edge_ids)
    begins = np.ones(n, bool)
    begins[1:] = ((ids[1:] != ids[:-1]) if len(ids) == n else True) | (
        np.abs(a[1:] - b[:-1]).max(axis=1) > 1e-9 * (1.0 + np.abs(b).max()))
    run = np.cumsum(begins) - 1
    length = np.linalg.norm(b - a, axis=1)
    done = np.cumsum(length)
    since = done - (done - length)[begins][run]
    ends = np.ones(n, bool)
    ends[:-1] = begins[1:]
    step = np.floor(since / min_len)
    keep = ends.copy()
    keep[:-1] |= step[:-1] != step[1:]
    kept = np.flatnonzero(keep)
    before = np.concatenate([[0], kept[:-1]])
    fresh = np.ones(len(kept), bool)
    fresh[1:] = run[kept[1:]] != run[kept[:-1]]
    first = np.flatnonzero(begins)[run[kept]]
    start = np.where(fresh[:, None], a[first], b[before])
    return np.stack([start, b[kept]], axis=1).astype(segments.dtype)


def deflection_for_box(box) -> float:
    (mn, mx) = box
    diag = float(np.linalg.norm(np.subtract(mx, mn)))
    return max(diag * 0.002, 1e-4)


def _deflection_for(shape) -> float:
    return deflection_for_box(_rough_box(shape))


def _rough_box(shape):
    """The box round `shape` near enough to size a mesh by: the exact one
    took half a second a part on dense freeform faces."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from .mesh import MeshShape
    from .pointcloud import PointCloudShape
    from .text_object import TextShape
    if (not isinstance(shape, occ.TopoDS_Shape)
            or isinstance(shape, (MeshShape, PointCloudShape, TextShape))):
        return geometry.bbox(shape)
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    if box.IsVoid():
        return geometry.bbox(shape)
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    return (xmin, ymin, zmin), (xmax, ymax, zmax)


def default_deflection(shape) -> float:
    """The adaptive mesh deflection tessellate() uses when none is given —
    exposed so callers (e.g. STL export) can scale off it for quality presets."""
    return _deflection_for(shape)


def span_along(meshes, axes) -> tuple | None:
    """(lo, hi) of everything `meshes` draw along each of `axes`, or None
    when they draw nothing."""
    parts = [(m.origin, pts) for m in meshes
             for pts in (m.local, m.local_edges.reshape(-1, 3),
                         m.local_points) if len(pts)]
    if not parts:
        return None
    axes = np.asarray(axes, float)
    along = (np.concatenate([pts for _o, pts in parts]).astype(np.float64)
             @ axes.T)
    along += np.repeat(np.array([o for o, _pts in parts], float) @ axes.T,
                       [len(pts) for _o, pts in parts], axis=0)
    return along.min(axis=0), along.max(axis=0)


def merged(meshes, origin=None) -> DisplayMesh:
    """One mesh holding all of `meshes`, to be drawn in a single call.

    Offsets are measured from `origin`, or are world coordinates when it
    is None, as they are for meshes near home. A far mesh's own offsets
    are from an origin of its own, so they are moved across in float64:
    meshes near one another share an origin and still draw true. Only
    what a draw reads comes across, so nothing is picked or measured on
    the result.
    """
    mesh = DisplayMesh()
    if origin is not None:
        mesh.origin = np.asarray(origin, np.float64)
        mesh._far = True

    def moved(m, pts):
        held = np.asarray(m.origin, np.float64) if m.far else 0.0
        target = mesh.origin if origin is not None else 0.0
        if not m.far and origin is None:
            return pts
        shift = held - target
        return (np.asarray(pts, np.float64) + shift).astype(np.float32)

    faced = [m for m in meshes if m.has_faces]
    if faced:
        starts = np.cumsum([0] + [len(m.local) for m in faced[:-1]],
                           dtype=np.uint32)
        mesh.local = np.concatenate([moved(m, m.local) for m in faced])
        mesh.normals = np.concatenate(
            [np.asarray(m.normals, np.float32) for m in faced])
        mesh.triangles = np.concatenate(
            [m.triangles.astype(np.uint32) + start
             for m, start in zip(faced, starts)])
        mesh.curvature = np.concatenate(
            [m.curvature if len(m.curvature) == len(m.local)
             else np.zeros(len(m.local), np.float32) for m in faced])
    for name in ("local_edges", "local_isos"):
        parts = [moved(m, m.drawn_edges() if name == "local_edges"
                       else getattr(m, name)) for m in meshes
                 if len(getattr(m, name))]
        if parts:
            setattr(mesh, name, np.concatenate(parts))
    mesh.edges_drawn = True             # each thinned by its own size
    return mesh


GHOST_BUDGET = 500_000
"""The most triangles, lines and points the copies in a ghost carry.

Building a ghost and turning it into corners costs about 0.14 us a
triangle (qa/pr-triage-2026-11-14/155/probe_cap_cost.py), so this is
about 70 ms a move of the mouse and 18 MB a pane sends the card on each
paint. A 5 x 5 array of a filleted plate is under half of it; a scan
copied a few times is well past it."""


def _weight(dm) -> int:
    return len(dm.triangles) + len(dm.local_edges) + len(dm.local_points)


def box_segments(mn, mx) -> np.ndarray:
    """12 AABB edges as GL_LINES vertices (24, 3), in doubles so a box far
    from home lands where its object is."""
    xs = (mn[0], mx[0])
    ys = (mn[1], mx[1])
    zs = (mn[2], mx[2])
    c = [(x, y, z) for x in xs for y in ys for z in zs]
    pairs = [(0, 1), (2, 3), (4, 5), (6, 7),      # z edges
             (0, 2), (1, 3), (4, 6), (5, 7),      # y edges
             (0, 4), (1, 5), (2, 6), (3, 7)]      # x edges
    return np.asarray([c[i] for pair in pairs for i in pair], np.float64)


def copies_of(meshes, offsets, budget=None) -> DisplayMesh | None:
    """`meshes` repeated at every offset, as one mesh for a ghost to draw.

    A copy that has only moved is the same triangles somewhere else, and
    the original's are already here. Tessellating 24 copies to show them is
    seconds of work a frame, and a ghost is built again each time the mouse
    moves; adding an offset to arrays that exist takes about a millisecond.

    Only what a ghost draws comes across: positions, triangles, edges and
    free points. None if there are no offsets to put anything at.

    Copies past `budget` (GHOST_BUDGET unless given) are the box each one
    fills instead, the heaviest meshes first: a scan copied 24 times over
    is gigabytes, rebuilt with every move of the mouse.
    """
    shifts = np.asarray(offsets, np.float64).reshape(-1, 1, 3)
    if not len(shifts):
        return None
    budget = GHOST_BUDGET if budget is None else budget
    whole, boxed = [], []
    for dm in sorted(meshes, key=_weight):
        budget -= _weight(dm) * len(shifts)
        (whole if budget >= 0 else boxed).append(dm)
    verts, tris, edges, points = [], [], [], []
    base = 0
    for dm in whole:
        if dm.has_faces:
            n = len(dm.local)
            verts.append((dm.vertices + shifts).reshape(-1, 3))
            starts = base + n * np.arange(len(shifts), dtype=np.uint32)
            tris.append((dm.triangles + starts[:, None, None]).reshape(-1, 3))
            base += n * len(shifts)
        if len(dm.local_edges):
            edges.append((dm.edge_segments.reshape(-1, 3) + shifts)
                         .reshape(-1, 2, 3))
        if len(dm.local_points):
            points.append((dm.points + shifts).reshape(-1, 3))
    for dm in boxed:
        if dm.bounds() is not None:
            edges.append((box_segments(*dm.bounds()) + shifts)
                         .reshape(-1, 2, 3))
    mesh = DisplayMesh()
    mesh.place(
        vertices=np.concatenate(verts) if verts else None,
        edge_segments=np.concatenate(edges) if edges else None,
        points=np.concatenate(points) if points else None)
    if tris:
        mesh.triangles = np.concatenate(tris)
    return mesh


def _face_mesh(face) -> tuple | None:
    loc = TopLoc_Location()
    tri = occ.triangulation(face, loc)
    if tri is None:
        return None
    n = tri.NbNodes()
    # One call per node and per triangle: each crossing into OCCT costs
    # more than the work it does, and a face has thousands of them.
    node = tri.Node
    verts = np.array([node(i).Coord() for i in range(1, n + 1)],
                     np.float64).reshape(-1, 3)
    if not loc.IsIdentity():
        trsf = loc.Transformation()
        m = np.array([[trsf.Value(r, c) for c in range(1, 5)]
                      for r in range(1, 4)])
        verts = verts @ m[:, :3].T + m[:, 3]
    triangle = tri.Triangle
    idx = (np.array([triangle(i).Get()
                     for i in range(1, tri.NbTriangles() + 1)], np.int64)
           .reshape(-1, 3) - 1).astype(np.uint32)
    reversed_face = (face.Orientation()
                     == TopAbs_Orientation.TopAbs_REVERSED)
    if reversed_face:
        idx = idx[:, ::-1].copy()
    normals = _smooth_normals(verts, idx)
    exact = _surface_normals(face, tri, n, loc)
    if exact is not None:
        # The surface's own normals: averaged over long thin triangles,
        # as a variable fillet is meshed, the light comes out blotchy.
        # Where the surface has none to give, at a pole or a fillet's
        # vanishing end, the averaged one stays.
        if float(np.einsum("ij,ij->", exact, normals)) < 0:
            exact = -exact
        agree = np.einsum("ij,ij->i", exact, normals) > 0.5
        normals = np.where(agree[:, None], exact, normals).astype(np.float32)
    # the per-vertex curvature loop is pure Python (~17% of tessellation)
    # and only the curvature display mode reads it — skip unless latched
    if _CURVATURE:
        curv = _vertex_curvature(face, tri, n, reversed_face)
    else:
        curv = np.zeros(n, np.float32)
    return verts, normals, idx, curv


_CURVATURE = False      # latched on by the first curvature-mode viewport


def set_curvature_enabled(on: bool):
    global _CURVATURE
    _CURVATURE = bool(on)


def curvature_enabled() -> bool:
    return _CURVATURE


def _vertex_curvature(face, tri, n: int, reversed_face: bool) -> np.ndarray:
    """Signed mean curvature at each triangulation vertex (0 on failure)."""
    curv = np.zeros(n, np.float32)
    if not tri.HasUVNodes():
        return curv
    try:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepLProp import BRepLProp_SLProps
        surf = BRepAdaptor_Surface(face)
        props = BRepLProp_SLProps(surf, 2, 1e-6)
        sign = -1.0 if reversed_face else 1.0
        for i in range(1, n + 1):
            uv = tri.UVNode(i)
            props.SetParameters(uv.X(), uv.Y())
            if props.IsCurvatureDefined():
                curv[i - 1] = sign * props.MeanCurvature()
    except Exception:
        pass
    return curv


def _surface_normals(face, tri, n: int, loc) -> np.ndarray | None:
    """Unit normals of the surface itself at the mesh's nodes, or None."""
    if not tri.HasUVNodes():
        return None
    try:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.GeomAbs import GeomAbs_SurfaceType
        if (BRepAdaptor_Surface(face, False).GetType()
                == GeomAbs_SurfaceType.GeomAbs_Plane):
            return None                 # averaging a plane is exact already
        from OCP.BRepLib import BRepLib_ToolTriangulatedShape
        BRepLib_ToolTriangulatedShape.ComputeNormals_s(face, tri)
        normal = tri.Normal
        out = np.array([normal(i).Coord() for i in range(1, n + 1)],
                       np.float64).reshape(-1, 3)
    except Exception:                                   # noqa: BLE001
        return None
    if not loc.IsIdentity():
        trsf = loc.Transformation()
        rot = np.array([[trsf.Value(r, c) for c in range(1, 4)]
                        for r in range(1, 4)])
        out = out @ rot.T
    lens = np.linalg.norm(out, axis=1, keepdims=True)
    if not np.all(np.isfinite(out)) or np.any(lens < 1e-9):
        return None
    return out / lens


def _smooth_normals(verts: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Area-weighted per-vertex normals."""
    normals = np.zeros_like(verts)
    if len(tris):
        v0, v1, v2 = (verts[tris[:, k]] for k in range(3))
        face_n = np.cross(v1 - v0, v2 - v0)
        for k in range(3):
            np.add.at(normals, tris[:, k], face_n)
    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    lens[lens < 1e-12] = 1.0
    return (normals / lens).astype(np.float32)


# The most one drawn piece of a curve or edge turns from the next. At 14
# degrees (0.25 rad) a gentle curve showed its kinks (#168), and 4 or 2
# degrees still did when zoomed in. A curve is cheap to draw finely: a
# 48,000-edge polysurface goes from 67k to 173k segments with no change in
# the time to mesh it.
CURVE_ANGLE = math.radians(1.0)

# The same for the triangles of a curved face. At 20 degrees (0.35 rad) a
# shaded outline showed its corners past the smooth edge drawn round it;
# about 9 degrees hides them close up for 4 times the triangles on a
# filleted box, and 7 degrees looked no better for 6 times.
FACE_ANGLE = 0.15

_BSPLINE_CURVE = GeomAbs_CurveType.GeomAbs_BSplineCurve
_LINE = GeomAbs_CurveType.GeomAbs_Line


def _polyline_of_degree_one(adaptor, bs) -> np.ndarray | None:
    """An edge of degree 1 drawn as what it is, the polygon through its
    knots, or None for any other curve.

    Sampled by deflection, a long polyline kept as one edge, as Rhino
    keeps one, lost its kinks: the sampler stepped over them, and the
    line drawn ran metres from the points it was made of."""
    if bs is None or bs.Degree() != 1:
        return None
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    span = max(abs(last - first), 1e-12)
    params = [first]
    for k in range(1, bs.NbKnots() + 1):
        u = bs.Knot(k)
        if first + span * 1e-12 < u < last - span * 1e-12:
            params.append(u)
    params.append(last)
    value = adaptor.Value
    return np.array([value(u).Coord() for u in params], np.float64)


def _bspline_points(bs, params: np.ndarray) -> np.ndarray:
    """A non-periodic B-spline at `params`, all at once: its basis by the
    Cox-de Boor recursion, in homogeneous coordinates so rational curves
    come out exact too. Few, whole-array steps, since a curve from a .3dm
    is a couple of hundred points and numpy's cost is per step."""
    p = bs.Degree()
    n = bs.NbPoles()
    flat = bs.KnotSequence()
    knots = np.array([flat.Value(i)
                      for i in range(flat.Lower(), flat.Upper() + 1)])
    poles = np.array([bs.Pole(i).Coord() for i in range(1, n + 1)])
    weights = (np.array([bs.Weight(i) for i in range(1, n + 1)])
               if bs.IsRational() else np.ones(n))
    homogeneous = np.hstack([poles * weights[:, None], weights[:, None]])
    t = params[:, None]
    basis = ((knots[:-1] <= t) & (t < knots[1:])).astype(np.float64)
    # the end of the curve belongs to its last span, not past it
    end = params >= knots[n]
    basis[end] = 0.0
    basis[end, n - 1] = 1.0
    for k in range(1, p + 1):
        lo, hi = knots[:-k - 1], knots[k:-1]
        lo2, hi2 = knots[1:-k], knots[k + 1:]
        width, width2 = hi - lo, hi2 - lo2
        left = np.divide(1.0, width, out=np.zeros_like(width),
                         where=width != 0)
        right = np.divide(1.0, width2, out=np.zeros_like(width2),
                          where=width2 != 0)
        basis = ((t - lo) * left * basis[:, :-1]
                 + (hi2 - t) * right * basis[:, 1:])
    point = basis @ homogeneous
    return point[:, :3] / point[:, 3:]


def _edge_polyline(edge, deflection: float) -> np.ndarray | None:
    try:
        adaptor = occ.edge_adaptor(edge)
        bs = (adaptor.BSpline() if adaptor.GetType() == _BSPLINE_CURVE
              else None)
        exact = _polyline_of_degree_one(adaptor, bs)
        if exact is not None:
            return exact
        disc = GCPnts_TangentialDeflection(adaptor, CURVE_ANGLE, deflection,
                                           2)
        n = disc.NbPoints()
        if n < 2:
            return None
        if bs is not None and not bs.IsPeriodic():
            # The sampler's parameters, one call a point instead of two;
            # what a .3dm brings is almost all B-splines, and thousands.
            parameter = disc.Parameter
            try:
                pts = _bspline_points(bs, np.array(
                    [parameter(i) for i in range(1, n + 1)]))
                if np.isfinite(pts).all():
                    return pts
            except Exception:                              # noqa: BLE001
                pass
        value = disc.Value
        return np.array([value(i).Coord() for i in range(1, n + 1)],
                        np.float64)
    except Exception:
        return None


_ISO_SAMPLES = 48
_QUARTER = np.pi / 2


def _is_flat(face, surf) -> bool:
    """Is this face flat, whatever OCCT files its surface under?

    Cheap answer first: a surface built as a plane is one, and a
    cylinder, cone, sphere or torus never is. Only the free-form
    spellings are worth fitting a plane to, and those are exactly the
    ones that arrive flat in practice: a wall swept from a NURBS
    profile, or any extrusion read out of a .3dm, where every face
    comes in as a BSpline no matter how straight it is.
    """
    from OCP.BRepLib import BRepLib_FindSurface
    from OCP.GeomAbs import GeomAbs_SurfaceType as T

    kind = surf.GetType()
    if kind == T.GeomAbs_Plane:
        return True
    if kind not in (T.GeomAbs_BSplineSurface, T.GeomAbs_BezierSurface,
                    T.GeomAbs_SurfaceOfExtrusion,
                    T.GeomAbs_SurfaceOfRevolution,
                    T.GeomAbs_OffsetSurface, T.GeomAbs_OtherSurface):
        return False
    if not _normals_agree(surf):
        return False        # provably bent, and far cheaper to prove
    try:
        return bool(BRepLib_FindSurface(face, 1e-7, True).Found())
    except Exception:                                      # noqa: BLE001
        return False


#: Where the flatness sampler looks, in parametric fractions.
_FLAT_SAMPLES = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0), (0.5, 0.5))


def _normals_agree(surf, tol: float = 1e-6) -> bool:
    """Do a handful of sampled normals all point the same way?

    A fast reject, not a proof: normals that disagree mean the surface
    bends somewhere, which is enough to keep its isocurves without
    paying for a least-squares plane fit that was always going to
    fail. Normals that agree only earn the face the real test.

    Deliberately plain arithmetic. numpy on five three-vectors costs
    more than the plane fit this exists to avoid.
    """
    from ..core.occ import gp_Pnt, gp_Vec

    u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
    v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
    for t in (u0, u1, v0, v1):
        if t != t or t in (float("inf"), float("-inf")):
            return False
    p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()      # filled in place
    first = None
    for fu, fv in _FLAT_SAMPLES:
        try:
            surf.D1(u0 + (u1 - u0) * fu, v0 + (v1 - v0) * fv, p, du, dv)
        except Exception:                                  # noqa: BLE001
            return False
        ax, ay, az = du.X(), du.Y(), du.Z()
        bx, by, bz = dv.X(), dv.Y(), dv.Z()
        nx = ay * bz - az * by
        ny = az * bx - ax * bz
        nz = ax * by - ay * bx
        reach = (nx * nx + ny * ny + nz * nz) ** 0.5
        if reach < 1e-12:
            continue                      # degenerate corner, no opinion
        nx, ny, nz = nx / reach, ny / reach, nz / reach
        if first is None:
            first = (nx, ny, nz)
        else:
            fx, fy, fz = first
            if abs(abs(fx * nx + fy * ny + fz * nz) - 1.0) > tol:
                return False
    return first is not None


def _inside(values, lo, hi) -> list[float]:
    """The values strictly between lo and hi, near-duplicates once."""
    tol = (hi - lo) * 1e-6
    out = []
    for t in sorted(values):
        if lo + tol < t < hi - tol and (not out or t - out[-1] > tol):
            out.append(t)
    return out


def _quarters(lo, hi) -> list[float]:
    """Multiples of a quarter turn between lo and hi: where Rhino's
    rational circle has its knots."""
    first = int(np.floor(lo / _QUARTER)) - 1
    last = int(np.ceil(hi / _QUARTER)) + 1
    return _inside([k * _QUARTER for k in range(first, last + 1)], lo, hi)


def _curve_knots(curve) -> list[float]:
    from OCP.GeomAbs import GeomAbs_CurveType as C
    kind = curve.GetType()
    if kind == C.GeomAbs_BSplineCurve:
        b = curve.BSpline()
        return [b.Knot(i) for i in range(1, b.NbKnots() + 1)]
    if kind == C.GeomAbs_Circle:
        return _quarters(curve.FirstParameter(), curve.LastParameter())
    return []


def _iso_params(surf, u0, u1, v0, v1) -> tuple[list, list]:
    """Where Rhino draws a surface's isocurves at its default density:
    one at each interior knot, and one in the middle of a direction
    that is a single span."""
    from OCP.GeomAbs import GeomAbs_SurfaceType as T

    kind = surf.GetType()
    us, vs = [], []
    if kind == T.GeomAbs_BSplineSurface:
        b = surf.BSpline()
        us = [b.UKnot(i) for i in range(1, b.NbUKnots() + 1)]
        vs = [b.VKnot(i) for i in range(1, b.NbVKnots() + 1)]
    elif kind in (T.GeomAbs_Cylinder, T.GeomAbs_Cone):
        us = _quarters(u0, u1)
    elif kind in (T.GeomAbs_Sphere, T.GeomAbs_Torus):
        us, vs = _quarters(u0, u1), _quarters(v0, v1)
    elif kind == T.GeomAbs_SurfaceOfRevolution:
        us, vs = _quarters(u0, u1), _curve_knots(surf.BasisCurve())
    elif kind == T.GeomAbs_SurfaceOfExtrusion:
        us = _curve_knots(surf.BasisCurve())
    us, vs = _thinned(_inside(us, u0, u1)), _thinned(_inside(vs, v0, v1))
    return us or [(u0 + u1) / 2], vs or [(v0 + v1) / 2]


#: The most isocurves a face is drawn with each way. A freeform face from
#: a scan or another kernel can carry hundreds of knots: drawn at each one
#: it was a grey felt, and it took seconds a part to draw.
_ISO_MOST = 16


def _thinned(params: list) -> list:
    if len(params) <= _ISO_MOST:
        return params
    step = len(params) / _ISO_MOST
    return [params[int((i + 0.5) * step)] for i in range(_ISO_MOST)]


def _inside_mesh(face, uv: np.ndarray):
    """Which of the points `uv` lie on the face, read off its mesh: inside
    the outline its triangles leave in the surface's parameters. One test
    for them all; the kernel's own took a call a point. None when the
    mesh carries no parameters."""
    tri = occ.triangulation(face, TopLoc_Location())
    if tri is None or not tri.HasUVNodes() or not tri.NbTriangles():
        return None
    node = tri.UVNode
    nodes = np.array([node(i).Coord() for i in range(1, tri.NbNodes() + 1)],
                     float).reshape(-1, 2)
    triangle = tri.Triangle
    idx = np.array([triangle(i).Get()
                    for i in range(1, tri.NbTriangles() + 1)],
                   np.int64).reshape(-1, 3) - 1
    sides = np.sort(np.concatenate([idx[:, [0, 1]], idx[:, [1, 2]],
                                    idx[:, [2, 0]]]), axis=1)
    sides, count = np.unique(sides, axis=0, return_counts=True)
    rim = nodes[sides[count == 1]]                    # (m, 2, 2)
    if not len(rim):
        return None
    a, b = rim[:, 0], rim[:, 1]
    u, v = uv[:, 0:1], uv[:, 1:2]
    spans = (a[:, 1] > v) != (b[:, 1] > v)
    dv = np.where(b[:, 1] == a[:, 1], 1e-300, b[:, 1] - a[:, 1])
    cross = a[:, 0] + (v - a[:, 1]) * (b[:, 0] - a[:, 0]) / dv
    return (np.count_nonzero(spans & (u < cross), axis=1) % 2) == 1


def _face_isocurves(face) -> list[np.ndarray]:
    """Isoparametric polylines on a curved face, clipped to its trims.

    A flat face gets none. Its isocurves would be straight lines lying
    in the plane of the edges already drawn around them, so they add
    nothing to read and plenty to look at.
    """
    from ..core.occ import (
        BRepAdaptor_Surface, BRepTopAdaptor_FClass2d, TopAbs_State, gp_Pnt2d,
    )

    surf = BRepAdaptor_Surface(face)
    if _is_flat(face, surf):
        return []
    u0, u1 = surf.FirstUParameter(), surf.LastUParameter()
    v0, v1 = surf.FirstVParameter(), surf.LastVParameter()
    if not all(np.isfinite([u0, u1, v0, v1])):
        return []
    us, vs = _iso_params(surf, u0, u1, v0, v1)
    value = surf.Value
    steps = [i / _ISO_SAMPLES for i in range(_ISO_SAMPLES + 1)]
    lines = ([(u, None) for u in us] + [(None, v) for v in vs])
    samples = np.array([(fu if fu is not None else u0 + (u1 - u0) * t,
                         fv if fv is not None else v0 + (v1 - v0) * t)
                        for fu, fv in lines for t in steps], float)
    keep = _inside_mesh(face, samples)
    if keep is None:
        classifier = BRepTopAdaptor_FClass2d(face, 1e-9)
        inside = (TopAbs_State.TopAbs_IN, TopAbs_State.TopAbs_ON)
        keep = [classifier.Perform(gp_Pnt2d(u, v)) in inside
                for u, v in samples]

    polylines = []
    at = iter(zip(samples, keep))
    for _line in lines:
        run = []
        for _t in steps:
            (u, v), ok = next(at)
            if ok:
                run.append(value(u, v).Coord())
            else:
                if len(run) >= 2:
                    polylines.append(np.asarray(run, float))
                run = []
        if len(run) >= 2:
            polylines.append(np.asarray(run, float))
    return polylines


def _dimension_fill(shape):
    """A dimension's or level mark's figures as faces, when it has any to
    fill."""
    from .dimension import DimensionShape
    from .level import LevelShape
    return (shape.fill() if isinstance(shape, (DimensionShape, LevelShape))
            else None)


def _hatch_outline(shape):
    """The edges round a hatch's region, which are not drawn: a hatch is
    its fill, as in Rhino and AutoCAD, and its boundary is whatever curves
    were drawn round it (#92). Editable text is drawn the same way, as its
    filled glyphs, and so are a dimension's figures. None for anything
    else."""
    from .hatch import HatchShape
    from .text_object import TextShape
    if isinstance(shape, HatchShape):
        region = shape.region
    elif isinstance(shape, TextShape) and shape.fill() is not None:
        region = shape.fill()
    elif _dimension_fill(shape) is not None:
        region = _dimension_fill(shape)
    else:
        return None
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(region, occ.EDGE, edges)
    return edges


# The sides a hatch's dot is drawn with: round at any size it is ever seen at.
DOT_SIDES = 12


def _dot_discs(hatch, edge_count: int):
    """A dotted hatch's dots as filled discs and their rims, worked out at
    once rather than as a circle each: (vertices, normals, triangles, rim
    segments, the edge each rim segment is). A dot's edge is its circle's
    in the hatch, which come last in it."""
    centres = np.asarray([c for c, _r in hatch.dots()], float)
    radii = np.asarray([r for _c, r in hatch.dots()], float)
    frame = hatch.frame
    u, v, n = frame[:3, 0], frame[:3, 1], frame[:3, 2]
    a = np.linspace(0.0, 2 * np.pi, DOT_SIDES, endpoint=False)
    ring = np.cos(a)[:, None] * u + np.sin(a)[:, None] * v   # (sides, 3)
    rims = centres[:, None, :] + radii[:, None, None] * ring  # (k, s, 3)
    k = len(centres)
    verts = np.concatenate([centres[:, None, :], rims], axis=1).reshape(-1, 3)
    norms = np.broadcast_to(n, verts.shape).copy()
    base = (np.arange(k) * (DOT_SIDES + 1))[:, None]
    j = np.arange(DOT_SIDES)
    tris = np.stack([np.broadcast_to(base, (k, DOT_SIDES)),
                     base + 1 + j, base + 1 + (j + 1) % DOT_SIDES],
                    axis=2).reshape(-1, 3).astype(np.uint32)
    segs = np.stack([rims, np.roll(rims, -1, axis=1)], axis=2).reshape(-1, 2, 3)
    first = edge_count - k
    seg_ids = np.repeat(np.arange(first, first + k, dtype=np.int32), DOT_SIDES)
    return verts, norms, tris, segs, seg_ids


def _triangle_faces_mesh(shape) -> DisplayMesh | None:
    """The display mesh of a shape made only of flat, straight-edged
    triangles, read straight off its vertices, or None for anything else.

    A mesh turned into a Brep is a hundred thousand such faces, and
    meshing and measuring each on its own took half a minute. Edges are
    numbered in the order geometry.edges_of finds them, which walks the
    faces the same way."""
    from OCP.BRep import BRep_Tool
    from OCP.Geom import Geom_Plane
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape

    exp = TopExp_Explorer(shape, occ.FACE)
    if not exp.More():
        return None
    all_edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, occ.EDGE, all_edges)

    corners, normals, segments, seen = [], [], [], set()
    reversed_kind = TopAbs_Orientation.TopAbs_REVERSED
    pnt, first, last = BRep_Tool.Pnt_s, TopExp.FirstVertex_s, \
        TopExp.LastVertex_s
    while exp.More():
        face = occ.to_face(exp.Current())
        exp.Next()
        plane = BRep_Tool.Surface_s(face)
        if not isinstance(plane, Geom_Plane):
            return None
        points = []
        edges = TopExp_Explorer(face, occ.EDGE)
        while edges.More():
            edge = occ.to_edge(edges.Current())
            edges.Next()
            if len(points) == 3:
                return None
            a, b = pnt(first(edge)).Coord(), pnt(last(edge)).Coord()
            points.append(b if edge.Orientation() == reversed_kind else a)
            key = hash(edge)
            if key not in seen:
                if occ.edge_adaptor(edge).GetType() != _LINE:
                    return None
                seen.add(key)
                segments.append((a, b))
        if len(points) != 3:
            return None
        n = plane.Axis().Direction().Coord()
        if face.Orientation() == reversed_kind:
            n = (-n[0], -n[1], -n[2])
        corners.append(points)
        normals.append(n)
    if len(segments) != all_edges.Extent():
        return None       # loose edges as well, numbered differently

    verts = np.asarray(corners, np.float64)                  # (F, 3, 3)
    normals = np.asarray(normals, np.float64)
    wound = np.cross(verts[:, 1] - verts[:, 0], verts[:, 2] - verts[:, 0])
    backwards = np.einsum("ij,ij->i", wound, normals) < 0
    verts[backwards] = verts[backwards][:, ::-1]
    count = len(verts)
    seg_edge_ids = np.arange(len(segments))

    mesh = DisplayMesh()
    mesh.place(vertices=verts.reshape(-1, 3),
               edge_segments=np.asarray(segments, np.float64).reshape(-1, 2, 3)
               if segments else None,
               iso_segments=None, points=None)
    mesh.normals = np.repeat(normals, 3, axis=0).astype(np.float32)
    mesh.triangles = np.arange(count * 3, dtype=np.uint32).reshape(-1, 3)
    mesh.curvature = np.zeros(count * 3, np.float32)
    mesh.has_curvature = _CURVATURE
    mesh.face_of_triangle = np.arange(count, dtype=np.int32)
    if segments:
        mesh.edge_of_segment = np.asarray(seg_edge_ids, np.int32)
    return mesh


#: No triangle edge shorter than this many times the deflection: a small
#: rounding or lettering is otherwise cut into slivers by the angle alone,
#: as fine on a screw as on a whole housing.
MIN_SIZE = 1.0


def _mesh_shape(shape, deflection: float, angle: float):
    from OCP.IMeshTools import IMeshTools_Parameters
    params = IMeshTools_Parameters()
    params.Deflection = deflection
    params.Angle = angle
    params.Relative = False
    params.InParallel = True
    params.MinSize = deflection * MIN_SIZE
    BRepMesh_IncrementalMesh(shape, params)


#: A face meshed in no more triangles than this bends too little to be
#: dear to mesh finely, however far its few triangles stray.
NEAR_FLAT_TRIANGLES = 8


def _refine_near_flat(shape, deflection: float, angle: float):
    """Faces that are nearly flat meshed again close to the tolerance.

    The deflection grows with the whole shape, so a large twisted patch
    comes out as two triangles that stray centimetres from it, and what
    meets it seems to pass through or stop short. Such a face takes few
    triangles even meshed finely; a curved one is left as it was.
    """
    from .tolerance import tol
    fine = max(tol(), deflection / 50)
    if fine >= deflection:
        return
    loc = TopLoc_Location()
    for face in geometry.faces_of(shape):
        tri = occ.triangulation(face, loc)
        if (tri is not None and tri.NbTriangles() <= NEAR_FLAT_TRIANGLES
                and tri.Deflection() > fine):
            BRepMesh_IncrementalMesh(face, fine, False, angle, True)


def tessellate(shape, deflection: float | None = None,
               angle: float = FACE_ANGLE) -> DisplayMesh:
    from .mesh import MeshShape, mesh_to_display
    from .pointcloud import PointCloudShape, cloud_to_display
    if isinstance(shape, MeshShape):
        return mesh_to_display(shape)
    if isinstance(shape, PointCloudShape):
        return cloud_to_display(shape)
    from .text_object import TextShape
    from .level import LevelShape
    if deflection is None and isinstance(shape, (TextShape, LevelShape)):
        drawn = shape.display_mesh()
        if drawn is not None:
            return drawn
    if deflection is None:
        deflection = _deflection_for(shape)
    outline = _hatch_outline(shape)
    dots = None
    from .hatch import HatchShape
    if isinstance(shape, HatchShape) and shape.has_dots             and not shape.solid:
        dots = _dot_discs(shape, len(geometry.edges_of(shape)))
        shape = shape.without_dots()
    from .text_object import TextShape
    if isinstance(shape, TextShape) and outline is not None:
        shape = shape.fill()
    from .dimension import DimensionShape
    from .level import LevelShape
    if isinstance(shape, (DimensionShape, LevelShape)):
        # its lines as they are, its figures filled like text
        shape = shape.drawn()
    if outline is None and dots is None:
        quick = _triangle_faces_mesh(shape)
        if quick is not None:
            return quick
    if geometry.shape_kind(shape) != "curve":
        _mesh_shape(shape, deflection, angle)
        _refine_near_flat(shape, deflection, angle)

    all_verts, all_norms, all_tris, all_curv, isos = [], [], [], [], []
    tri_face_ids = []
    offset = 0
    face_index = -1
    exp = TopExp_Explorer(shape, occ.FACE)
    while exp.More():
        face = occ.to_face(exp.Current())
        face_index += 1
        fm = _face_mesh(face)
        exp.Next()
        if fm is None:
            continue
        verts, norms, tris, curv = fm
        all_verts.append(verts)
        all_norms.append(norms)
        all_tris.append(tris + offset)
        all_curv.append(curv)
        tri_face_ids.append(np.full(len(tris), face_index, np.int32))
        offset += len(verts)
        try:
            for pts in _face_isocurves(face):
                isos.append(np.stack([pts[:-1], pts[1:]], axis=1))
        except Exception:
            pass

    segments = []
    seg_edge_ids = []
    for edge_index, edge in enumerate(geometry.edges_of(shape)):
        if outline is not None and outline.Contains(edge):
            continue
        pts = _edge_polyline(edge, deflection)
        if pts is not None and len(pts) >= 2:
            seg = np.stack([pts[:-1], pts[1:]], axis=1)
            segments.append(seg)
            seg_edge_ids.append(np.full(len(seg), edge_index, np.int32))

    if dots is not None:
        verts, norms, tris, segs, seg_ids = dots
        start = sum(len(v) for v in all_verts)
        all_verts.append(verts)
        all_norms.append(norms)
        all_tris.append(tris + start)
        all_curv.append(np.zeros(len(verts)))
        # after the hatch's own face, which is face 0 (see the viewport)
        tri_face_ids.append(np.full(len(tris), face_index + 1, np.int32))
        segments.append(segs)
        seg_edge_ids.append(seg_ids)

    free_pts = geometry.free_points(shape)
    mesh = DisplayMesh()
    mesh.place(
        vertices=np.concatenate(all_verts) if all_verts else None,
        edge_segments=np.concatenate(segments) if segments else None,
        iso_segments=np.concatenate(isos) if isos else None,
        points=np.asarray(free_pts, float) if free_pts else None)
    if all_verts:
        mesh.normals = np.concatenate(all_norms)
        mesh.triangles = np.concatenate(all_tris)
        mesh.curvature = np.concatenate(all_curv).astype(np.float32)
        mesh.has_curvature = _CURVATURE
        mesh.face_of_triangle = np.concatenate(tri_face_ids)
    if segments:
        mesh.edge_of_segment = np.concatenate(seg_edge_ids)
    return mesh
